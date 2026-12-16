"""Pure AdaptiveSQM controller; no native I/O or privileged dependencies."""
from collections import deque
import math
import statistics

TECH_MAX = 2000.0  # conservative supported native range, not measured capacity
NO_GAIN_RETRY_INITIAL = 300
NO_GAIN_RETRY_MAX = 1800
RETRY_IDLE_SECONDS = 60
RETRY_DEMAND_SECONDS = 30
# The 32-bit dummynet ABI has a higher raw limit, but the CLI rounds
# Gbit/s output to three decimals. Raising TECH_MAX requires exact native
# observation and FreeBSD validation, not just a wider Python integer.
NAMES = ('down', 'up')



def round_rate(value, reference):
    # Retain the existing 100 Kbit/s granularity on normal links; slow links
    # require finer steps. The underlying write unit is 1 Kbit/s.
    return round(value, 1 if reference>=10 else 2 if reference>=1 else 3)



def observable_rate_kbit(rate):
    """Rates representable by the current ipfw text readback.

    ipfw formats Gbit/s with three decimals: 1 Mbit/s steps above 1 Gbit/s.
    Below that boundary the Mbit/s representation preserves Kbit/s.
    """
    return type(rate) is int and 1<=rate<=round(TECH_MAX*1000) and (
        rate<1000000 or rate%1000==0)


def observable_step(old,new,increasing):
    """Conservatively quantize a proposed rate, never extend its step."""
    if new>=1000000:
        new=(new//1000 if increasing else (new+999)//1000)*1000
    return new if (new>old if increasing else new<old) else old


def same_rates(a, b):
    return len(a)==len(b) and all(round(x*1000)==round(y*1000) for x,y in zip(a,b))


def spaced_anchors(rows):
    """Five chronological observations separated by at least 0.75 seconds."""
    if len(rows)<5:
        return []
    chosen=[rows[-1]]
    for row in reversed(rows[:-1]):
        if chosen[-1][0]-row[0]>=.75:
            chosen.append(row)
            if len(chosen)==5:
                return list(reversed(chosen))
    return []


class CapacityEvidence:
    """Passive sustained delivered-throughput evidence, not physical line capacity.

    Nonoverlapping time-spaced medians avoid treating individual bursts as
    capacity. No new system calls, and no rate decision depends on this class.
    """
    def __init__(self):
        self.pending=[[],[]]
        self.blocks=[deque(maxlen=180),deque(maxlen=180)]

    def interrupt(self):
        for row in self.pending: row.clear()

    def reset(self):
        self.interrupt()
        for row in self.blocks: row.clear()

    def observe(self, now, rates, traffic, eligible):
        for i in range(2):
            window=self.pending[i]
            if (not eligible or traffic[i] < (.90,.85)[i]*rates[i] or
                    traffic[1-i] >= .60*rates[1-i] or
                    not all(math.isfinite(v) and v>=0 for v in traffic)):
                window.clear()
                continue
            if window and (not 0 < now-window[-1][0] <= 2.5 or
                           not same_rates(rates,window[-1][1])):
                window.clear()
            window.append((now,tuple(rates),traffic[i]))
            # Keep memory and the measurement horizon bounded even if
            # observations arrive much faster than the normal control loop.
            window[:]=[row for row in window[-32:] if now-row[0]<=5.5]
            anchors=spaced_anchors(window)
            if anchors:
                self.blocks[i].append((now,statistics.median(v for _,_,v in anchors)))
                window.clear()

    def summary(self,now):
        latest=[]; peak=[]; age=[]; counts=[]
        for blocks in self.blocks:
            while blocks and now-blocks[0][0]>900: blocks.popleft()
            latest.append(round(blocks[-1][1],3) if blocks else None)
            peak.append(round(max(v for _,v in blocks),3) if blocks else None)
            age.append(round(now-blocks[-1][0],1) if blocks else None)
            counts.append(len(blocks))
        decline=[]
        for blocks in self.blocks:
            recent=[v for t,v in blocks if 0<=now-t<=60]
            prior=[v for t,v in blocks if 60<now-t<=900]
            decline.append(statistics.median(recent)<=.80*statistics.median(prior)
                           if len(recent)>=3 and len(prior)>=3 else None)
        return dict(sustained_latest_mbps=latest,sustained_peak_15m_mbps=peak,
                    sustained_age_seconds=age,sustained_windows_15m=counts,
                    sustained_decline=decline)


def rtt_window_metrics(telemetry,now,high):
    """One history traversal; preserve the original p90 and spike counts."""
    short,medium,long=[],[],[]
    short_spikes=medium_spikes=long_spikes=0
    for at,_,raw,_ in reversed(telemetry):
        age=now-at
        spike=raw>=high
        if age<=120:
            long.append(raw)
            long_spikes+=spike
        if age<=30:
            medium.append(raw)
            medium_spikes+=spike
        if age<=10:
            short.append(raw)
            short_spikes+=spike
    result={}
    for seconds,values,count in zip((10,30,120),(short,medium,long),
                                    (short_spikes,medium_spikes,long_spikes)):
        values.sort()
        result.update({f'rtt_p90_{seconds}s':round(values[math.ceil(.9*len(values))-1],2),
                       f'spikes_{seconds}s':count,f'samples_{seconds}s':len(values)})
    return result


class Controller:
    """One write at a time; independent retry timers and time-window evidence.

    All delay values are *excess* RTT, not absolute RTT. A single ICMP outlier
    never causes a reduction. Traffic is aggregate WAN throughput, not goodput.
    """
    def __init__(self, floors, caps, low=20, high=30, severe=50, *, diagnostic_history=True, adaptive_retry=False):
        if type(diagnostic_history) is not bool or type(adaptive_retry) is not bool:
            raise ValueError('Invalid controller diagnostics mode')
        self.diagnostic_history=diagnostic_history
        self.adaptive_retry=adaptive_retry
        self.retry_episode=None
        self.retry_rearms=[0,0]
        self.floors, self.caps = floors, caps
        self.low, self.high = low, high
        self.severe = (severe+10, severe)
        self.hist = deque(maxlen=120)
        self.increase_ready_samples=0
        self.telemetry = deque(maxlen=1800)
        self.capacity = [deque(maxlen=1800), deque(maxlen=1800)]
        self.capacity_evidence = CapacityEvidence()
        self.learned_hint = [None,None]
        self.retry_delay = [NO_GAIN_RETRY_INITIAL]*2
        self.increase_scale = [1.,1.]
        self.blocked_until = [0.,0.]
        self.down_until = [0.,0.]
        self.probe = None
        self.last_result = None
        self.reason = 'hold'
        self.metrics = {}
        self.feedback = None
        self.no_response = [0,0]
        self.feedback_result = None

    def reset(self):
        self.retry_episode=None
        self.retry_rearms=[0,0]
        self.learned_hint=[None,None]
        self.hist.clear()
        self.increase_ready_samples=0
        self.telemetry.clear()
        for window in self.capacity: window.clear()
        self.capacity_evidence.reset()
        self.retry_delay = [NO_GAIN_RETRY_INITIAL]*2
        self.increase_scale = [1.,1.]
        self.probe = None
        self.feedback = None
        self.blocked_until = [0.,0.]
        self.down_until = [0.,0.]
        self.no_response = [0,0]
        self.last_result = self.feedback_result = None
        self.metrics = {}

    def window(self, now, seconds):
        return [x for x in self.hist if now-x[0] <= seconds]

    def increase_window(self,now):
        """Five time-spaced anchors in the uninterrupted qualified suffix."""
        if self.increase_ready_samples<5:
            return [],[]
        rows=self.window(now,5.5)[-self.increase_ready_samples:]
        anchors=spaced_anchors(rows)
        if not anchors:
            return [],[]
        return anchors,[row for row in rows if row[0]>=anchors[0][0]]

    def observe_retry(self, now, rates, traffic, raw, delay, ready, quality, floor):
        """Experimental one-shot early retry; never a capacity estimate."""
        e=self.retry_episode
        if e is None:
            return
        i=e['direction']
        if (not self.adaptive_retry or self.probe is not None or self.feedback is not None or
                not same_rates(rates,e['rates']) or not 0<now-e['last']<=2.5 or
                now>=e['deadline'] or self.blocked_until[i]!=e['deadline'] or
                ready is not True or quality is not True or
                not all(type(v) in (int,float) and 0<=v<=self.low for v in (raw,delay)) or
                not all(type(v) in (int,float) and 0<=v<=100000 for v in traffic)):
            self.retry_episode=None
            return
        e['last']=now
        idle=all(v<.05*r for v,r in zip(traffic,rates))
        demand=traffic[i]>=(.90,.85)[i]*rates[i] and traffic[1-i]<.60*rates[1-i]
        if idle:
            if e['phase'] not in ('idle','idle_ready'):
                e.update(phase='idle',since=now)
            if now-e['since']>=RETRY_IDLE_SECONDS:
                e['phase']='idle_ready'
        elif demand and e['phase'] in ('idle_ready','demand'):
            if e['phase']=='idle_ready':
                e.update(phase='demand',since=now)
            if (now-e['since']>=RETRY_DEMAND_SECONDS and
                    now-e['failed_at']>=NO_GAIN_RETRY_INITIAL and now>=floor):
                # Only release this exact local no-gain deadline. The
                # normal clean-window, bounds and independent gain gates
                # are still required; no retry scale or backoff reset.
                self.blocked_until[i]=now
                self.retry_rearms[i]+=1
                self.retry_episode=None
        else:
            e.update(phase='waiting',since=now)

    def finish_probe(self, now, outcome, retry, rollback=True, *, retain_hint=False):
        p=self.probe; i=p['i']; self.probe=None
        if outcome == 'no_confirmed_gain':
            retry = self.retry_delay[i]
            self.retry_delay[i] = min(NO_GAIN_RETRY_MAX, retry*2)
        elif outcome == 'gain_observed':
            self.retry_delay[i] = NO_GAIN_RETRY_INITIAL
            # Only shorten a successful probe's normal cooldown while
            # retracing recently learned rates. Still require new demand,
            # fresh RTT and independent broker confirmation for every step.
            hint=self.learned_hint[i]
            if hint is not None and p['new']<hint and retry==20:
                retry=5
        if not retain_hint and outcome in ('congestion','no_confirmed_gain','unstable_probe_replies','missing_rtt','trusted_evidence_lost'):
            self.learned_hint[i]=None
        if outcome in ('congestion','no_confirmed_gain','unstable_probe_replies','trusted_evidence_lost'):
            self.increase_scale[i]=max(.25,self.increase_scale[i]*.5)
        elif outcome=='gain_observed':
            self.increase_scale[i]=min(1.,self.increase_scale[i]+.25)
        self.blocked_until[i]=now+retry
        after=statistics.median(p['samples']) if p['samples'] else None
        self.last_result={'direction':NAMES[i], 'outcome':outcome,
            'old_mbps':p['old'], 'tested_mbps':p['new'],
            'before_traffic_mbps':round(p['before'],3),
            'after_traffic_mbps':round(after,3) if after is not None else None,
            'valid_samples':len(p['samples']), 'retry_seconds':retry}
        self.reason=outcome
        self.metrics['increase_scale']=list(self.increase_scale)
        if rollback:
            return i,p['old'],'rollback_probe_'+outcome
        return None

    def loaded(self, row, i, rates):
        # Allow evidence below the configured shaper when physical capacity falls.
        # Low traffic by itself is never congestion evidence.
        return row[1][i] >= max(.05*rates[i], min(.60*rates[i], .50*self.floors[i]))

    def classify(self, now, rates, ready):
        """Attribute elevated RTT only to contemporaneous loaded directions."""
        recent=self.window(now,4.5)
        # Every existing trigger requires a currently loaded direction with
        # high raw RTT. Do not traverse old history when that gate is false.
        if not recent or not recent[-1][2]>=self.high:
            return []
        active=[i for i in range(2) if self.loaded(recent[-1],i,rates)]
        if not active:
            return []
        fast=recent[-3:]
        medium=long=extended=None
        out=[]
        for i in active:
            kind=None
            if sum(x[2]>=self.severe[i] and self.loaded(x,i,rates) for x in fast)>=2:
                kind='severe'
            elif ready:
                # Keep the exact trigger precedence and windows. Allocate
                # longer windows lazily only if earlier triggers fail.
                if medium is None:
                    medium=self.window(now,12.5)
                if sum(x[2]>=self.severe[i] and self.loaded(x,i,rates) for x in medium)>=3:
                    kind='repeated_spikes'
                elif sum(x[3] is not None and x[3]>=self.high and x[2]>=self.high and
                         self.loaded(x,i,rates) for x in recent)>=3:
                    kind='sustained'
                else:
                    if long is None:
                        long=self.window(now,30.)
                    chronic=sum(x[2]>=self.high and self.loaded(x,i,rates) for x in long)
                    if chronic>=6 and chronic>=.25*len(long):
                        kind='chronic'
                    else:
                        if extended is None:
                            extended=self.window(now,120.)
                        if len(extended)>=30:
                            prolonged=sum(x[2]>=self.high and self.loaded(x,i,rates) for x in extended)
                            if prolonged>=12 and prolonged>=.15*len(extended):
                                kind='chronic_long'
            if kind:
                if medium is None:
                    medium=self.window(now,12.5)
                relevant=[x for x in medium if x[2]>=self.high and self.loaded(x,i,rates)]
                score=statistics.median(x[1][i]/rates[i] for x in relevant)
                out.append((i,kind,score))
        return out

    def assess_feedback(self, now, traffic, raw, rates, *, eligible=True):
        p=self.feedback
        if p is None: return
        i=p['i']
        # Compare demand in both directions; otherwise falling opposite-side
        # traffic can masquerade as a successful reduction in this direction.
        other=p['other_traffic']
        comparable=abs(traffic[1-i]-other)<=.15*rates[1-i]
        if (eligible and now-p['start']>=.9 and comparable and
                traffic[i]>=.70*min(p['traffic'],rates[i])):
            p['delays'].append(raw)
        if now-p['start']<6: return
        self.feedback=None
        after=statistics.median(p['delays']) if len(p['delays'])>=3 else None
        improved=after is not None and (after<self.high or after<=.80*p['delay'])
        if after is None:
            outcome='inconclusive'
            if p['mixed']:
                self.down_until[i]=max(self.down_until[i],now+15)
        elif improved:
            outcome='delay_improved'; self.no_response[i]=0
        else:
            outcome='no_clear_delay_gain'; self.no_response[i]+=1
            if self.no_response[i]>=2:
                self.down_until[i]=max(self.down_until[i],now+30)
                self.no_response[i]=0
        self.feedback_result={'direction':NAMES[i], 'outcome':outcome,
            'before_excess_ms':round(p['delay'],2), 'after_excess_ms':round(after,2) if after is not None else None,
            'valid_samples':len(p['delays']), 'mixed_load':p['mixed']}

    def observe_diagnostics(self,now,rates,traffic,raw,delay,baseline_ready,probe_quality_ok):
        # Read-only statistics, not control evidence. The isolated worker's
        # results never feed broker telemetry; retain these for legacy/replay.
        self.telemetry.append((now,traffic,raw,delay))
        # Long-lived telemetry is intentionally independent of write epochs.
        # Control evidence remains epoch-local to avoid repeated stale cuts.
        while self.telemetry and now-self.telemetry[0][0]>120:
            self.telemetry.popleft()
        for i in range(2):
            w=self.capacity[i]
            while w and now-w[0][0]>900: w.popleft()
            if baseline_ready and raw<self.high and traffic[i]>=(.90,.85)[i]*rates[i] and traffic[1-i]<.60*rates[1-i]:
                w.append((now,traffic[i]))
        self.metrics.update(rtt_window_metrics(self.telemetry,now,self.high))
        self.capacity_evidence.observe(now,rates,traffic,baseline_ready and probe_quality_ok and
                                       raw<=self.low and delay is not None and delay<=self.low and
                                       self.probe is None and self.feedback is None)
        self.metrics.update(self.capacity_evidence.summary(now))
        self.metrics['increase_scale']=list(self.increase_scale)
        self.metrics['window_samples']=self.metrics['samples_30s']
        self.metrics['observed_capacity_p90_15m']=[round(sorted(v for _,v in w)[math.ceil(.9*len(w))-1],2) if len(w)>=5 else None for w in self.capacity]

    def step(self, now, rates, traffic, delay, baseline_ready=True, raw=None, probe_quality_ok=True, *, trusted_gain=None, trusted_hint_ceiling=False, retry_floor=0.):
        self.reason='hold'; self.last_result=self.feedback_result=None
        self.metrics={}
        if self.adaptive_retry and (type(retry_floor) not in (int,float) or not math.isfinite(retry_floor) or retry_floor<0):
            raise ValueError('Invalid trusted retry floor')
        if self.probe and trusted_gain=='hold':
            self.reason='trusted_write_cooldown'
            return None
        if self.probe and trusted_gain=='no_gain':
            return self.finish_probe(now,'no_confirmed_gain',300)
        if self.probe and trusted_gain=='rollback':
            # A clean disappearance of demand may retain a prior launch
            # hint in the broker. Do not irreversibly discard the worker
            # copy before the next trusted ceiling arrives. This changes
            # neither the required rollback, cooldown nor increase scale.
            # Only the channel with an independently supplied ceiling may
            # defer revocation; the next sample can only shrink that hint.
            i=self.probe['i']
            original=list(rates)
            original[i]=self.probe['old']
            keep=(trusted_hint_ceiling is True and self.learned_hint[i] is not None and
                  baseline_ready is True and probe_quality_ok is True and
                  all(type(v) in (int,float) and 0<=v<=self.low for v in (raw,delay)) and
                  all(0<=v<.50*r for v,r in zip(traffic,original)))
            return self.finish_probe(now,'trusted_evidence_lost',30,retain_hint=keep)
        raw=delay if raw is None else raw
        self.observe_retry(now,rates,traffic,raw,delay,baseline_ready,probe_quality_ok,retry_floor)
        if raw is None:
            self.increase_ready_samples=0
            if self.feedback is not None:
                self.feedback['delays'].clear()
            self.capacity_evidence.interrupt()
            self.reason='learning_or_probe_failure'; self.hist.clear()
            if self.probe and now-self.probe['start']>=8:
                return self.finish_probe(now,'missing_rtt',30)
            return None
        if self.hist and not 0<now-self.hist[-1][0]<=2.5:
            self.hist.clear()
            self.increase_ready_samples=0
            if self.feedback is not None:
                self.feedback['delays'].clear()
        qualified=baseline_ready is True and probe_quality_ok is True and delay is not None
        # Match the independent broker's clean pre-increase window.
        if qualified and max(raw,delay)<self.high:
            self.increase_ready_samples=min(32,self.increase_ready_samples+1)
        else:
            self.increase_ready_samples=0
        if not qualified and self.feedback is not None:
            self.feedback['delays'].clear()
        self.hist.append((now,traffic,raw,delay))
        if self.diagnostic_history:
            self.observe_diagnostics(now,rates,traffic,raw,delay,baseline_ready,probe_quality_ok)
        self.assess_feedback(now,traffic,raw,rates,
                             eligible=baseline_ready is True and probe_quality_ok is True and delay is not None)
        congested=self.classify(now,rates,baseline_ready)
        if self.probe:
            p=self.probe; i=p['i']; elapsed=now-p['start']
            # Even congestion attributed to the opposite direction preempts a
            # probe. The next samples can drive a reduction independently.
            if congested:
                return self.finish_probe(now,'congestion',120)
            if not probe_quality_ok:
                return self.finish_probe(now,'unstable_probe_replies',30)
            if elapsed>=.9:
                if traffic[i]>=.85*p['old'] and traffic[1-i]<.60*rates[1-i] and delay is not None:
                    p['samples'].append(traffic[i]); p['delays'].append(max(raw,delay)); p['low_load']=0
                else: p['low_load']+=1
            needed=max(min((.5,.20)[i],max(.001,.005*p['old'])),(p['new']-p['old'])*.40)
            n=len(p['samples']); gain=statistics.median(p['samples'])-p['before'] if n else 0
            local_gain=(n>=3 and elapsed>=3 and gain>=needed and
                    sum(v>=p['before']+needed for v in p['samples'])>=math.ceil(2*n/3) and
                    max(p['delays'])<self.high)
            if local_gain and trusted_gain in (None,'confirm'):
                return self.finish_probe(now,'gain_observed',20,False)
            if trusted_gain=='confirm':
                # Independent evidence is necessary, not sufficient to
                # override a disagreeing local controller. Roll back.
                return self.finish_probe(now,'trusted_evidence_lost',30)
            if p['low_load']>=2 or elapsed>=8:
                if n>=3 and gain<needed: return self.finish_probe(now,'no_confirmed_gain',300)
                if p['low_load']>=2: return self.finish_probe(now,'load_ended',20)
                return self.finish_probe(now,'insufficient_or_unstable_gain',20)
            self.reason='probe_in_progress'; return None
        if congested:
            # Shared RTT does not identify a one-way bottleneck. Only select
            # a clear dominant direction; never blindly reduce both.
            congested.sort(key=lambda x:x[2],reverse=True)
            if len(congested)>1 and congested[0][2]-congested[1][2]<.25:
                self.reason='congestion_direction_ambiguous'; return None
            i,kind,_=congested[0]
            if now<self.down_until[i] or self.feedback is not None: self.reason='decrease_cooldown'; return None
            if rates[i]<=self.floors[i]: self.reason='at_minimum'; return None
            fraction=((.10,.15) if kind=='severe' else (.03,.05))[i]
            new=max(self.floors[i],min(round_rate(rates[i]*(1-fraction),rates[i]),round(rates[i]-.001,3)))
            old_kbit=round(rates[i]*1000)
            # Round inward at the hard broker envelope even in legacy/replay.
            new_kbit=max(round(new*1000),old_kbit-max(1,old_kbit*15//100))
            new=observable_step(old_kbit,new_kbit,False)/1000
            if new<rates[i]:
                self.down_until[i]=now+6
                self.blocked_until[i]=now+120
                return i,new,'decrease_'+NAMES[i]+'_'+kind
            return None
        if not baseline_ready:
            self.reason='learning_baseline'; return None
        if not probe_quality_ok:
            self.reason='increase_blocked_probe_quality'; return None
        recent,span=self.increase_window(now)
        # Every intervening observation must qualify, even when it is
        # not selected as a time-spaced anchor.
        if len(recent)!=5 or delay is None: return None
        if self.feedback is not None: return None
        # Avoid increasing while the other direction may be generating RTT.
        candidates=[]
        for i in range(2):
            if now<self.blocked_until[i] or now<self.down_until[i]: continue
            threshold=(.90,.85)[i]*rates[i]
            def loaded(row):
                return row[1][i]>=threshold and row[1][1-i]<.60*rates[1-i]
            if (loaded(recent[-1]) and sum(loaded(x) for x in recent)>=4 and
                    5*sum(loaded(x) for x in span)>=4*len(span)):
                candidates.append(i)
        if len(candidates)!=1: return None
        i=candidates[0]
        factor=.03 if all(max(x[2],x[3])<=self.low for x in span) else .01
        cap=self.caps[i] if self.caps[i] is not None else TECH_MAX
        ceiling=(5.,5. if rates[i]>=1000. else .5)[i]
        hint=self.learned_hint[i]
        # A recent learned rate is advisory, not a direct restoration.
        # With sustained clean demand, retrace within the SAME broker
        # envelope (3%, max 5 Mbit/s) and never overshoot the learned target.
        warm=(type(hint) in (int,float) and math.isfinite(hint) and
              rates[i]<hint<=cap and factor==.03 and delay<=self.low)
        if warm:
            ceiling=5.
            cap=min(cap,hint)
        new=min(cap,max(round(rates[i]+.001,3),round_rate(rates[i]+min(rates[i]*factor,ceiling)*self.increase_scale[i],rates[i])))
        # Enforce the exact hard envelope for every proposal, not only
        # warm starts. The channel and independent broker still recheck.
        old_kbit=round(rates[i]*1000)
        new_kbit=min(round(new*1000),old_kbit+min(5000,max(1,old_kbit*3//100)))
        new=observable_step(old_kbit,new_kbit,True)/1000
        if new<=rates[i]: return None
        return i,new,'increase_'+NAMES[i]

    def applied(self, now, old, decision):
        i,new,reason=decision
        self.retry_episode=None
        if (self.adaptive_retry and reason=='rollback_probe_no_confirmed_gain' and
                self.last_result is not None and self.last_result['outcome']=='no_confirmed_gain' and
                self.last_result['direction']==NAMES[i] and self.last_result['old_mbps']==new and
                self.last_result['tested_mbps']==old[i] and
                self.blocked_until[i]>now+NO_GAIN_RETRY_INITIAL):
            rates=list(old)
            rates[i]=new
            self.retry_episode=dict(direction=i,rates=tuple(rates),failed_at=now,last=now,
                deadline=self.blocked_until[i],phase='waiting',since=now)
        if reason.startswith('increase_'):
            anchors,_=self.increase_window(now)
            samples=[x[1][i] for x in anchors if x[1][i]>=(.90,.85)[i]*old[i] and x[1][1-i]<.60*old[1-i]]
            if len(samples)<4:
                raise ValueError('Missing qualified increase baseline')
            self.probe={'i':i,'old':old[i],'new':new,'before':statistics.median(samples),
                        'start':now,'samples':[], 'delays':[], 'low_load':0}
        elif reason.startswith('decrease_'):
            self.learned_hint[i]=None
            rows=[x for x in self.window(now,5) if x[2]>=self.high and self.loaded(x,i,old)]
            if rows:
                other=statistics.median(x[1][1-i] for x in rows)
                self.feedback={'i':i,'start':now,'delay':statistics.median(x[2] for x in rows),
                               'traffic':statistics.median(x[1][i] for x in rows),'delays':[],
                               'other_traffic':other,'mixed':other>=.30*old[1-i]}
        # Never attribute pre-write traffic to a new rate. Main retains its
        # independent RTT filter; controller evidence starts fresh.
        self.hist.clear()
        self.increase_ready_samples=0
        self.capacity_evidence.interrupt()



"""Broker-only projection to existing overview field names, not live GUI wiring."""
from bisect import bisect_left,insort
from collections import deque
import math
import resource
import os
from pathlib import Path
import re
import time

import adaptive_sqm as sqm

KEYS={'sequence','observed_rates_kbit','verified_rates_kbit','traffic_mbps',
      'raw_excess_ms','excess_ms','baseline_ready','probe_quality','committed',
      'gain_confirmed'}


ALLOWED=KEYS|{'probe_replies_ms','verified_rollback','full_observation','low_demand_observation','learned_advice'}


def number(v,maximum):
    return type(v) in (int,float) and math.isfinite(v) and 0<=v<=maximum


MAX_RATE_KBIT=round(sqm.TECH_MAX*1000)


def rates(v):
    return (type(v) is list and len(v)==2 and
            type(v[0]) is int and 1<=v[0]<=MAX_RATE_KBIT and
            type(v[1]) is int and 1<=v[1]<=MAX_RATE_KBIT)


class PublicationProbeWindow:
    """Exact bounded publication statistics, not independent gain authority.

    Maintain the multiset of adjacent, same-target successful differences.
    Only one transition enters and at most one leaves per observation.
    Legacy ProbeTelemetry remains the reference and unchanged.
    """
    def __init__(self):
        # Store only a missing count per observation and the most recent
        # triplet. Edges share immutable numbers with the sorted multiset.
        # One byte per loss count. Cap length at 120 before append.
        self._rows=bytearray()
        self._edges=deque()
        self._last=None
        self._ordered=[]
        self._missing=0
        self._recent_masks=0

    @staticmethod
    def differences(a,b):
        # Most probe rounds have three successful replies. Avoid building
        # a zip iterator, generator frame and pairs twice per sample.
        if None not in a and None not in b:
            # Consecutive identical successful triplets have exactly
            # three zero differences. Keep their multiplicity without
            # retaining a new tuple and three floats for each sample.
            if a==b:
                return (0.,0.,0.)
            return (abs(b[0]-a[0]),abs(b[1]-a[1]),abs(b[2]-a[2]))
        return tuple(abs(y-x) for x,y in zip(a,b) if x is not None and y is not None)

    def add(self,replies):
        if (type(replies) not in (list,tuple) or len(replies)!=3 or
                any(v is not None and (type(v) not in (int,float) or not 0<=v<=60000)
                    for v in replies)):
            raise ValueError('Invalid local publication probe window')
        self._add_checked(replies)

    def _add_checked(self,replies):
        # Publisher already validated the triplet through Projector.
        row=tuple(replies)
        edge=self.differences(self._last,row) if self._last is not None else None
        expired=None
        if len(self._rows)==120:
            self._missing-=self._rows.pop(0)
            expired=self._edges.popleft()
        if edge is not None:
            # Reuse an equal immutable edge. Keep one slot per sample and
            # preserve multiplicity in the sorted window, including zeros.
            if expired==edge:
                edge=expired
            elif self._edges and self._edges[-1]==edge:
                edge=self._edges[-1]
            self._edges.append(edge)
        # Identical incoming and expired differences leave the median
        # multiset unchanged. Still advance loss masks and edge ordering.
        if expired!=edge:
            if expired:
                for delta in expired:
                    i=bisect_left(self._ordered,delta)
                    if i==len(self._ordered) or self._ordered[i]!=delta:
                        raise ValueError('Probe variation window inconsistent')
                    self._ordered.pop(i)
            for delta in edge:
                insort(self._ordered,delta)
        self._last=row
        # Three adjacent successful pairs imply a complete new row.
        # Expired losses were already removed. Age out any previous masks.
        if edge is not None and len(edge)==3:
            if self._recent_masks:
                self._recent_masks=(self._recent_masks<<3)&0x7fff
            self._rows.append(0)
            return
        # A bit per missing target. The five-cycle guard permits misses
        # only for a single target, even across different observations.
        mask=(row[0] is None) | ((row[1] is None)<<1) | ((row[2] is None)<<2)
        # Five three-bit masks, newest in the low bits.
        self._recent_masks=((self._recent_masks<<3)|mask)&0x7fff
        missed=mask.bit_count()
        self._rows.append(missed)
        self._missing+=missed

    def increase_allowed(self):
        if len(self._rows)<5:
            return False
        missing=self._recent_masks
        missing|=missing>>6
        missing|=missing>>6
        return ((missing|(missing>>3))&7).bit_count()<=1

    def summary(self,*,quality=None):
        # The collector can reset its five-cycle guard independently of
        # this rolling diagnostic window. Never infer live eligibility here.
        if quality is not None and type(quality) is not bool:
            raise ValueError('Invalid collector quality')
        total=len(self._rows)*3
        ordered=self._ordered
        n=len(ordered)
        variation=None if not n else ordered[n//2] if n%2 else (
            ordered[n//2-1]+ordered[n//2])/2
        return dict(probe_attempts=total,
                    probe_no_reply_pct=100*self._missing/total if total else None,
                    rtt_variation_ms=variation,increase_allowed=self.increase_allowed() if quality is None else quality)


class Projection:
    """Produce only locally measured or verified fields; leave unknowns absent."""
    def __init__(self):
        self.sequence=0
        self.previous=None
        self.writes=0
        self.resume_writes=0
        self.recovery_writes=0
        self.gains=0
        self.full_observations=0
        self.low_demand_observations=0
        self.traffic_sample_sums=[0,0]

    def project(self,row,now=None):
        return self._snapshot(row,self.advance(row,now))

    def advance(self,row,now=None):
        """Validate and account for every observation, including coalesced rows."""
        if (type(row) is not dict or not KEYS.issubset(row) or not ALLOWED.issuperset(row) or
                type(row['sequence']) is not int or row['sequence']!=self.sequence+1 or
                not 1<=row['sequence']<=sqm.ISOLATED_COUNTER_MAX or
                not rates(row['observed_rates_kbit']) or not rates(row['verified_rates_kbit']) or
                type(row['traffic_mbps']) is not list or len(row['traffic_mbps'])!=2 or
                not number(row['traffic_mbps'][0],100000) or
                not number(row['traffic_mbps'][1],100000) or
                (row['raw_excess_ms'] is not None and not number(row['raw_excess_ms'],60000)) or
                (row['excess_ms'] is not None and not number(row['excess_ms'],60000)) or
                type(row['baseline_ready']) is not bool or type(row['probe_quality']) is not bool or
                type(row['committed']) is not bool or type(row['gain_confirmed']) is not bool):
            raise ValueError('Invalid trusted telemetry projection')
        if 'learned_advice' in row and not sqm.valid_learned_advice(row['learned_advice']):
            raise ValueError('Invalid local learned advice')
        replies=row.get('probe_replies_ms')
        if replies is not None and (type(replies) is not list or len(replies)!=3 or
                (replies[0] is not None and not number(replies[0],60000)) or
                (replies[1] is not None and not number(replies[1],60000)) or
                (replies[2] is not None and not number(replies[2],60000)) or
                replies.count(None)>1):
            raise ValueError('Invalid trusted probe telemetry')
        full=row.get('full_observation',True)
        low=row.get('low_demand_observation',False)
        if (type(full) is not bool or type(low) is not bool or (full and low) or
                (not full and (row['committed'] or row['gain_confirmed']))):
            raise ValueError('Invalid telemetry-only observation')
        rollback=row.get('verified_rollback',False)
        before,after=row['observed_rates_kbit'],row['verified_rates_kbit']
        if (type(rollback) is not bool or (rollback and (not row['committed'] or
                before[0]<=after[0] and before[1]<=after[1]))):
            raise ValueError('Invalid verified rollback telemetry')
        changed=(before[0]!=after[0])+(before[1]!=after[1])
        if (changed!=row['committed'] or (self.previous is not None and before!=self.previous) or
                (row['gain_confirmed'] and row['committed'])):
            raise ValueError('Inconsistent verified rate projection')
        now=time.time() if now is None else now
        if not number(now,2**53):
            raise ValueError('Invalid publication time')
        self.sequence=row['sequence']
        # Continuity and both integer pairs were checked above. Keep the
        # detached pair until a real change, never retain a caller list.
        if self.previous is None or changed:
            self.previous=after.copy()
        if changed:
            self.writes+=1
        if row['gain_confirmed']:
            self.gains+=1
        if full:
            self.full_observations+=1
        elif low:
            self.low_demand_observations+=1
        if self.traffic_sample_sums is not None:
            down,up=row['traffic_mbps']
            # Published sums are detached below. Keep the accumulator local.
            sums=self.traffic_sample_sums
            sums[0]+=round(down*1000)
            sums[1]+=round(up*1000)
            if sums[0]>=2**53 or sums[1]>=2**53:
                self.traffic_sample_sums=None
        return now

    def _snapshot(self,row,now):
        after=row['verified_rates_kbit']
        full=row.get('full_observation',True)
        low=row.get('low_demand_observation',False)
        result=dict(schema=1,version=sqm.VERSION,updated_at=now,mode='apply_service',
                    limit_mbps=[after[0]/1000,after[1]/1000],traffic_mbps=row['traffic_mbps'].copy(),
                    excess_rtt_ms=row['excess_ms'],raw_excess_rtt_ms=row['raw_excess_ms'],
                    baseline_ready=row['baseline_ready'],probe_quorum=True,
                    samples_total=self.sequence,writes_total=self.writes+self.resume_writes+self.recovery_writes,
                    rate_writes=dict(sample=self.writes,operating_resume=self.resume_writes,
                                     recovery_rollback=self.recovery_writes),
                    independently_confirmed_gains=self.gains)
        if self.traffic_sample_sums is not None:
            result['traffic_sample_sum_milli_mbps']=self.traffic_sample_sums.copy()
        if 'learned_advice' in row:
            advice=row['learned_advice']
            result['learned_advice']=dict(advice,target_kbit=list(advice['target_kbit']))
        if 'full_observation' in row:
            result['observation']=dict(full_samples=self.full_observations,
                idle_samples=self.sequence-self.full_observations-self.low_demand_observations,last_full=full)
            if self.low_demand_observations:
                result['observation'].update(low_demand_samples=self.low_demand_observations,
                                             last_low_demand=low)
        return result


class Publisher:
    """Single broker publisher under the existing supervisor/writer leases.

    Current samples use a distinct session envelope. Existing bounded history
    and archive formats are reused; unavailable counters remain null.
    """
    def __init__(self,state,session,broker_pid,supervisor_pid,profile,*,clock=time.monotonic,archive_batch=1,metrics_interval=0):
        if (type(session) is not str or not re.fullmatch(r'[0-9a-f]{64}',session) or
                any(type(v) is not int or v<=1 for v in (broker_pid,supervisor_pid)) or
                broker_pid==supervisor_pid or profile not in sqm.PROFILES):
            raise ValueError('Invalid broker publication identity')
        self.state=Path(state)
        self.session=session
        self.broker_pid=broker_pid
        self.supervisor_pid=supervisor_pid
        self.profile=profile
        self.clock=clock
        self.projector=Projection()
        self.fallback_samples=self.stable_view=0
        self.aggregate=sqm.HistoryAggregate()
        self.last_history=-math.inf
        self.resource_point=None
        self.activity_point=None
        self._status_cache=None
        self.probes=PublicationProbeWindow()
        self.started=self.clock()
        self.byte_start=sqm.WRITE_BYTES.copy()
        self.cpu_start=self.cpu_time()
        self.command_start,self.command_wall_start=self.command_snapshot()
        with sqm.COMMAND_LOCK:
            self.child_start=sqm.COMMAND_CHILD_US.copy()
        self.baseline_state=None
        self.paused=False
        self.history_faults={}
        if type(archive_batch) is not int or not 1<=archive_batch<=sqm.ARCHIVE_BATCH:
            raise ValueError('Invalid archive checkpoint batch')
        self.archive_batch=archive_batch
        self.archive_pending=[]
        self.archive_shape=None
        self.archive_day=None
        if type(metrics_interval) not in (int,float) or not 0<=metrics_interval<=2:
            raise ValueError('Invalid metrics publication interval')
        self.metrics_interval=metrics_interval
        self.last_heartbeat=-math.inf
        self.heartbeat_replacements=0
        self.heartbeat_refreshes=0
        self.last_metrics=-math.inf
        self.last_metrics_state=None
        self.last_limits=None
        self.metrics_replacements=0
        self.mild_kind=None
        self.mild_samples=self.steady_samples=self.quiet_samples=self.light_samples=0
        self.light_stats=dict(state='cli',rounds=0,reads=0,checks=0,fallbacks=0,echo_sent=0,echo_matched=0)
        self.recovery_noted=False

    @staticmethod
    def command_snapshot():
        # Capture both accounting maps under the same existing lock. A
        # still-running command may have no elapsed time yet.
        with sqm.COMMAND_LOCK:
            return ({name:sqm.COMMAND_COUNTS.get(name,0) for name in sqm.NATIVE_COMMANDS},
                    {name:sqm.COMMAND_WALL_SECONDS.get(name,0.) for name in sqm.NATIVE_COMMANDS})

    @staticmethod
    def command_counts():
        with sqm.COMMAND_LOCK:
            return {name:sqm.COMMAND_COUNTS.get(name,0) for name in sqm.NATIVE_COMMANDS}

    @staticmethod
    def command_wall_seconds():
        return Publisher.command_snapshot()[1]

    @staticmethod
    def cpu_time(own=None,child=None):
        if own is None:
            own=resource.getrusage(resource.RUSAGE_SELF)
            child=resource.getrusage(resource.RUSAGE_CHILDREN)
        return own.ru_utime+own.ru_stime+child.ru_utime+child.ru_stime

    def selected(self,now=None):
        now=time.time() if now is None else now
        # Always reopen with private-file checks. Reuse parsing only,
        # never a selection decision, a timestamp or a file descriptor.
        raw=sqm._bounded_private_bytes(self.state/'status.json',16384)
        cached=self._status_cache
        status=cached[1] if cached and cached[0]==raw else sqm._decode_private_json(raw)
        if (type(status) is not dict or type(status.get('worker_pid')) is not int or
                type(status.get('supervisor_pid')) is not int or
                type(status.get('updated_at')) not in (int,float) or
                status.get('runtime')!='isolated' or status.get('runtime_session')!=self.session or
                status.get('phase')!='running' or status.get('version')!=sqm.VERSION or
                status.get('worker_pid')!=self.broker_pid or
                status.get('supervisor_pid')!=self.supervisor_pid or
                status.get('profile')!=self.profile or
                not 0<=now-status['updated_at']<=30):
            raise ValueError('Broker session not selected')
        if not cached or status is not cached[1]:
            self._status_cache=(raw,status)
            io=status.get('supervisor_io')
            self.supervisor_io=io.copy() if (type(io) is list and len(io) in (2,4) and
                all(type(n) is int and 0<=n<2**53 for n in io)) else None
        return True

    def record_fault(self,row):
        """Keep one broker-generated fault beyond log rotation."""
        self.selected()
        sqm.atomic_json(self.state/'last-isolated-fault.json',dict(schema=1,
            version=sqm.VERSION,runtime_session=self.session,
            supervisor_pid=self.supervisor_pid,fault=row))

    def publish(self,row,now=None):
        self.selected(now)
        stamp=self.projector.advance(row,now=now)
        replies=row.get('probe_replies_ms')
        if replies is not None:
            self.probes._add_checked(replies)
        at=self.clock()
        # Slow only the disposable GUI snapshot. A full sample, a lost
        # reply or a latency spike ends quiet mode on that very sample.
        healthy=replies is not None and None not in replies
        calm=(self.metrics_interval==2 and healthy and row['probe_quality'] and
              row['baseline_ready'] and row.get('full_observation') is False and
              row['raw_excess_ms'] is not None and row['raw_excess_ms']<3 and
              row['excess_ms'] is not None and row['excess_ms']<3)
        low=calm and row.get('low_demand_observation',False)
        calm=calm and not low
        # A return below 3 ms in the same telemetry class can share
        # a recent mild view. Arm the calm wake guard immediately so
        # even a single renewed excursion or missing reply is visible.
        if (self.mild_samples>=3 and (calm or low) and self.mild_kind==low
                and self.light_stats['state']=='active' and 0<=at-self.last_metrics<10):
            self.mild_samples=0
            if low:
                self.light_samples=2
            else:
                self.quiet_samples=2
        wake=(self.quiet_samples>=3 and not calm) or (self.light_samples>=3 and not low)
        self.light_samples=min(3,self.light_samples+1) if low else 0
        self.quiet_samples=min(3,self.quiet_samples+1) if calm else 0
        interval=12 if max(self.quiet_samples,self.light_samples)==3 else self.metrics_interval
        # Moderately elevated but stable telemetry still needs a faster
        # refresh than idle. Never defer loss, transitions or a spike.
        mild=(not calm and not low and self.metrics_interval==2 and healthy and
              row['probe_quality'] and row['baseline_ready'] and row.get('full_observation') is False and
              self.light_stats['state']=='active' and row['raw_excess_ms'] is not None and
              row['raw_excess_ms']<6 and row['excess_ms'] is not None and row['excess_ms']<3)
        kind=row.get('low_demand_observation',False) if mild else None
        wake=wake or (self.mild_samples>=3 and self.mild_kind!=kind)
        if self.mild_kind!=kind:
            self.mild_samples=0
        self.mild_kind=kind
        self.mild_samples=min(60,self.mild_samples+1) if mild else 0
        if self.mild_samples>=3:
            interval=self.mild_spacing()
        view_state=(row['baseline_ready'],row.get('learned_advice'),
                    row['probe_quality'],self.projector.previous,healthy,self.light_stats['state'],
                    self.light_stats['fallbacks'],self.light_stats.get('recoveries'),
                    self.light_stats.get('retry_attempts'))
        same_view=view_state==self.last_metrics_state
        # Stable full measurements remain at control cadence. Coalesce only
        # disposable GUI output, and wake immediately on leaving this state.
        settled=(self.metrics_interval==2 and healthy and row['probe_quality'] and
                row['baseline_ready'] and row.get('full_observation') is True and
                not row['committed'] and
                not row['gain_confirmed'] and same_view and
                row['raw_excess_ms'] is not None and row['raw_excess_ms']<10 and
                row['excess_ms'] is not None and row['excess_ms']<5)
        steady=settled and self.light_stats['state']=='active'
        # Keep the first fallback and every recovery visible immediately.
        # Only repeated low-delay CLI samples can share a bounded view.
        fallback=settled and self.light_stats['state']=='wan' and self.light_stats['fallbacks']>0
        wake=wake or (self.fallback_samples>=2 and not fallback)
        self.fallback_samples=min(60,self.fallback_samples+1) if fallback else 0
        if self.fallback_samples>=2:
            # Two healthy repeats suffice. The initial failure is already
            # published and the exit guard above activates on the same tick.
            # Backoff may last minutes. Retain the independent heartbeat
            # and wake immediately on loss, retry, recovery or a new limit.
            # A settled backoff can share a ten-second view after
            # 12 healthy repeats. Keep the independent 5 s heartbeat.
            # Only after 60 consecutive healthy CLI repeats use the same
            # 20 s ceiling as native telemetry. Preserve all wake guards.
            interval=(20 if self.fallback_samples==60 else 15 if self.fallback_samples>=30
                      else 12 if self.fallback_samples>=20
                      else 10 if self.fallback_samples>=12 else 5)
        wake=wake or (self.steady_samples>=2 and not steady)
        self.steady_samples=min(30,self.steady_samples+1) if steady else 0
        if self.steady_samples>=2:
            # Four consecutive healthy full readings allow the same
            # 12 s view as quiet traffic. Any exit still wakes above.
            interval=12 if self.steady_samples>=4 else 6
        # Only the replaceable GUI snapshot may wait longer. A changed
        # class starts over, even if both classes qualify for coalescing.
        # Credit the first verified mild interval toward the stable view.
        # Keep initial publication deadlines, class-change wake and independent
        # heartbeat. An exit, gain or changed control state resets the streak.
        stable=((interval==12 or self.mild_samples>=2) and not wake and same_view
                and self.light_stats['state']=='active' and not row['committed']
                and not row['gain_confirmed'])
        self.stable_view=min(60,self.stable_view+1) if stable else 0
        if self.stable_view>=5:
            # Leave five seconds of scheduling margin to the GUI's 25s
            # freshness limit. Heartbeat remains independently capped at 15s.
            interval=20 if self.stable_view>=10 else 15
        history_due=at-self.last_history>=sqm.HISTORY_PERIOD
        due=(wake or at-self.last_metrics>=interval or
                row['committed'] or row['gain_confirmed'] or
                not same_view)
        # No change or event is pending. Reuse the published limits while
        # retaining every throughput and latency observation for history.
        if (not due and not history_due and
                (replies is None or self.baseline_state==row['baseline_ready'])):
            limits=self.last_limits
            self.aggregate.add(row['traffic_mbps'],limits,row['excess_ms'],row['raw_excess_ms'])
            return
        metrics=self.projector._snapshot(row,stamp)
        sampled_cpu=None
        # CPU and block counts come from the same two snapshots.
        own=child=None
        if (due or history_due) and self.metrics_interval==2:
            own=resource.getrusage(resource.RUSAGE_SELF)
            child=resource.getrusage(resource.RUSAGE_CHILDREN)
        if (due or history_due) and replies is not None:
            elapsed=at-self.started
            sampled_cpu=self.cpu_time(own,child)
            cpu=sampled_cpu-self.cpu_start
            # History needs counts but never stores cumulative wait times.
            if due:
                commands,wall=self.command_snapshot()
                durations={name:wall[name]-self.command_wall_start[name] for name in wall}
            else:
                commands=self.command_counts()
            metrics.update(subprocess_calls_total={name:commands[name]-self.command_start[name]
                                                   for name in commands},
                           probe_replies=3-replies.count(None),
                           probe_stats=self.probes.summary(quality=row['probe_quality']),
                           worker_elapsed_seconds=elapsed if number(elapsed,10**10) and elapsed>0 else None,
                           worker_cpu_seconds=cpu if number(cpu,10**10) else None,
                           snapshot_interval_seconds=1)
            if due and all(number(v,10**10) and (commands[k]>self.command_start[k] or v==0)
                   for k,v in durations.items()):
                # Quantize only the detached diagnostic totals after validating
                # each unrounded delta. Never round the running accumulators.
                metrics['subprocess_wall_seconds_total']={k:round(v,6) for k,v in durations.items()}
        # Continue processing every measurement, gain, probe and history
        # interval. Coalesce only replaceable GUI JSON, not control or heartbeat.
        if due:
            if 'proof_renewed' in self.light_stats:
                with sqm.COMMAND_LOCK:
                    for key,start in self.child_start.items():
                        self.light_stats['child_'+key+'_us']=sqm.COMMAND_CHILD_US[key]-start
            metrics['native_light']=sqm.pack_native_light(self.light_stats)
            metrics['publication']=dict(metrics_replacements=self.metrics_replacements+1,
                                        minimum_interval_seconds=self.metrics_interval)
            if self.metrics_interval==2:
                metrics['publication'].update(broker_inblock=own.ru_inblock,broker_oublock=own.ru_oublock,
                    children_inblock=child.ru_inblock,children_oublock=child.ru_oublock)
                metrics['publication']['emit_bytes']=sqm.EMITTED_BYTES
                if getattr(self,'supervisor_io',None) is not None:
                    if len(self.supervisor_io)==4:
                        metrics['publication'].update(supervisor_inblock=self.supervisor_io[2],
                                                      supervisor_oublock=self.supervisor_io[3])
                    metrics['publication'].update(supervisor_atomic_bytes=self.supervisor_io[0],
                                                  supervisor_emit_bytes=self.supervisor_io[1])
                metrics['publication']['heartbeat_replacements']=self.heartbeat_replacements
                metrics['publication']['heartbeat_refreshes']=self.heartbeat_refreshes
                metrics['publication']['write_bytes']={k:n-self.byte_start[k]
                    for k,n in sqm.WRITE_BYTES.items()}
                metrics['publication']=sqm.pack_publication(metrics['publication'])
            sqm.publish_ephemeral_json(self.state,'isolated-metrics.json',dict(schema=1,
                session=self.session,broker_pid=self.broker_pid,supervisor_pid=self.supervisor_pid,
                metrics=sqm.pack_command_costs(metrics) if self.metrics_interval==2 else metrics,
                observed_rates_kbit=row['observed_rates_kbit'],
                probe_quality=row['probe_quality']))
            self.metrics_replacements+=1
            self.last_metrics=at
            self.last_limits=metrics['limit_mbps'].copy()
            # Use only detached values across callbacks.
            self.last_metrics_state=(view_state[0],metrics.get('learned_advice'),*view_state[2:])
        if replies is not None and metrics['baseline_ready']!=self.baseline_state:
            self.baseline_state=metrics['baseline_ready']
            sqm.emit(event='isolated_baseline',outcome='ready' if self.baseline_state else 'calibrating',
                     limit_mbps=metrics['limit_mbps'],samples_total=metrics['samples_total'])
        # Only verified broker observations, not worker-supplied reason
        # strings. No extra native calls, probes or per-sample log output.
        if replies is not None and (row['committed'] or row['gain_confirmed']):
            context=dict(samples_total=metrics['samples_total'],
                         traffic_mbps=metrics['traffic_mbps'],
                         excess_rtt_ms=metrics['excess_rtt_ms'],
                         probe_replies=metrics['probe_replies'])
        elif row['committed'] or row['gain_confirmed']:
            context={}
        if row['committed']:
            before=row['observed_rates_kbit']
            after=row['verified_rates_kbit']
            i=next(i for i in range(2) if before[i]!=after[i])
            sqm.emit(event='applied',reason=('verified_rollback' if row.get('verified_rollback',False) else
                         'verified_increase' if after[i]>before[i] else 'verified_reduction'),
                     direction=('down','up')[i],limit_mbps=metrics['limit_mbps'],
                     before_mbps=before[i]/1000,after_mbps=after[i]/1000,**context)
        elif row['gain_confirmed']:
            sqm.emit(event='probe_result',outcome='independently_confirmed_gain',
                     limit_mbps=metrics['limit_mbps'],**context)
        # Account for the actual measured interval, not just its end rate.
        # Unchanged intervals already have the exact verified Mbps pair.
        observed=([v/1000 for v in row['observed_rates_kbit']]
                  if row['committed'] else metrics['limit_mbps'])
        self.aggregate.add(row['traffic_mbps'],observed,
                           row['excess_ms'],row['raw_excess_ms'])
        if row["committed"]:
            self.aggregate.limits(metrics['limit_mbps'])
        if history_due:
            history=dict(metrics,worker_pid=self.broker_pid,supervisor_pid=self.supervisor_pid,
                profile=self.profile,missed_quorum_total=None,
                subprocess_calls_total=metrics.get('subprocess_calls_total',{}),aggregate=self.aggregate.summary())
            # A live memory hint is not a historical throughput measurement.
            history.pop('learned_advice',None)
            history.pop('traffic_sample_sum_milli_mbps',None)
            history.pop('publication',None)
            # Do not keep full live diagnostics in the pending archive batch.
            for field in ('native_light','observation','rate_writes','subprocess_wall_seconds_total'):
                history.pop(field,None)
            for key in ('snapshot_interval_seconds','probe_replies','worker_cpu_seconds','worker_elapsed_seconds'):
                history.setdefault(key,None)
            # Reuse publication counters. Never bridge a reset or long gap.
            point=[round(at*1000),round((sampled_cpu if sampled_cpu is not None else self.cpu_time(own,child))*1000000),sum(sqm.WRITE_BYTES.values())]
            point.extend(self.light_stats.get(k+'_cpu_us',0) for k in ('route','shaper','echo'))
            if self.resource_point is not None:
                delta=[b-a for a,b in zip(self.resource_point,point)]
                if 0<delta[0]<=90000 and min(delta)>=0:
                    delta.insert(3,(own if self.metrics_interval==2 else resource.getrusage(resource.RUSAGE_SELF)).ru_maxrss)
                    history['resource_window']=delta
            if self.metrics_interval==2:
                activity=[point[0],own.ru_inblock+child.ru_inblock,own.ru_oublock+child.ru_oublock,
                          self.light_stats.get('fallbacks',0),self.light_stats.get('recoveries',0)]
                if 'shaper_fast_reads' in self.light_stats:
                    activity.extend(self.light_stats.get(k,0) for k in
                                    ('rounds','load_rounds','rule_reads','shaper_fast_reads'))
                    if 'ping' in history['subprocess_calls_total']:
                        calls=history['subprocess_calls_total']
                        activity.extend((self.light_stats['echo_sent'],calls['ping']))
                        if 'route' in calls and 'ipfw' in calls:
                            activity.extend((calls['route'],calls['ipfw']))
                            if 'ifconfig' in calls and 'netstat' in calls:
                                activity.extend((calls['ifconfig'],calls['netstat']))
                if self.activity_point is not None:
                    diff=[b-a for a,b in zip(self.activity_point,activity)]
                    if min(diff[13:],default=0)<0:
                        diff=diff[:13]
                    if min(diff[11:],default=0)<0:
                        diff=diff[:11]
                    if min(diff[9:],default=0)<0:
                        diff=diff[:9]
                    if min(diff[5:],default=0)<0:
                        diff=diff[:5]
                    if 0<diff[0]<=90000 and min(diff)>=0:
                        history['activity_window']=diff
                self.activity_point=activity
            self.resource_point=point
            self.last_history=at
            try:
                self.write_history('recent',sqm.append_history,history,at)
                # Finish the preceding UTC day without rewriting the new
                # day for just a partial batch. Preserve the configured batch cap.
                if (self.archive_pending and self.archive_batch==sqm.ARCHIVE_BATCH and
                        history['updated_at']//86400!=self.archive_day):
                    pending=self.drain_archive()
                    self.write_history('archive',sqm.append_archive_batch,pending,at)
                # Share the fixed column names of consecutive minutes. Keep
                # each shape with its own values across gaps and rebases.
                self.archive_day=history['updated_at']//86400
                shape=tuple(history)
                if self.archive_shape!=shape:
                    self.archive_shape=shape
                self.archive_pending.append((self.archive_shape,*history.values()))
                if len(self.archive_pending)>=self.archive_batch:
                    pending=self.drain_archive()
                    if self.archive_batch==1:
                        self.write_history('archive',sqm.append_archive,pending[0],at)
                    else:
                        self.write_history('archive',sqm.append_archive_batch,pending,at)
            finally:
                self.aggregate=sqm.HistoryAggregate()

    def drain_archive(self):
        rows,self.archive_pending=self.archive_pending,[]
        self.archive_shape=self.archive_day=None
        # Expand in place only at a checkpoint. Preserve the ordinary
        # archive writer and its validation for every individual record.
        for i,packed in enumerate(rows):
            rows[i]=dict(zip(packed[0],packed[1:],strict=True))
        return rows

    def write_history(self,kind,writer,row,at):
        """Independent best-effort sinks; no retry or unbounded log flood."""
        try:
            writer(self.state,row)
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
            last=self.history_faults.get(kind)
            if last is None or at-last>=900.:
                self.history_faults[kind]=at
                self.history_notice(event='history_error',error='isolated history publication failed',
                                    history_kind=kind)
        else:
            if kind in self.history_faults:
                del self.history_faults[kind]
                self.history_notice(event='history_recovered',history_kind=kind)

    @staticmethod
    def history_notice(**fields):
        # A history sink and its diagnostic log can fail together (e.g.
        # storage exhaustion). Do not turn advisory reporting into a
        # regulation failure or skip the independent second history sink.
        try:
            sqm.emit(**fields)
        except (OSError,ValueError):
            pass

    def pause_notice(self,outcome,reason='probe_quorum_lost'):
        """Publish a broker-owned pause marker, never a substitute sample."""
        self.selected()
        path=self.state/'isolated-pause.json'
        if outcome=='started':
            if reason not in ('probe_quorum_lost','config_lock_busy','wan_route_unavailable','firewall_reload_pending','controller_recovery'):
                raise ValueError('Invalid pause reason')
            sqm.atomic_json(path,dict(schema=1,session=self.session,
                broker_pid=self.broker_pid,supervisor_pid=self.supervisor_pid,
                reason=reason,started_at=time.time()))
            self.paused=True
            self.recovery_noted=False
        elif outcome=='completed':
            path.unlink(missing_ok=True)
            self.paused=False
            self.fallback_samples=self.stable_view=0
            self.mild_samples=self.steady_samples=self.quiet_samples=self.light_samples=0
            self.last_metrics=-math.inf
        else:
            raise ValueError('Invalid pause outcome')

    def operating_resume(self,before,after):
        """Account for a settled broker-local startup transition, not a probe."""
        if (type(before) is not tuple or type(after) is not tuple or
                not rates(list(before)) or not rates(list(after)) or before==after or
                self.projector.previous!=list(before)):
            raise ValueError('Invalid operating resume publication boundary')
        self.rebase()
        self.projector.resume_writes+=sum(a!=b for a,b in zip(before,after))

    def recovery_rollback(self,before,after):
        """Count a trusted settled rollback during a no-sample recovery pause."""
        self.selected()
        if (not self.paused or self.recovery_noted or self.projector.previous is not None or
                type(before) is not tuple or type(after) is not tuple or
                not rates(list(before)) or not rates(list(after)) or
                sum(a!=b for a,b in zip(before,after))!=1 or
                not all(b<=a for a,b in zip(before,after))):
            raise ValueError('Invalid recovery rollback publication boundary')
        self.projector.recovery_writes+=1
        self.recovery_noted=True

    def finish(self):
        """Flush the existing bounded archive batch after a verified clean stop.

        No new heartbeat/sample, no recovery authority, no retry. The
        supervisor still owns the session until this broker exits.
        """
        if self.archive_pending:
            pending=self.drain_archive()
            try:
                self.selected()
            except (OSError,ValueError,TypeError,KeyError):
                return
            self.write_history('archive',sqm.append_archive_batch,pending,self.clock())

    def rebase(self):
        """Trusted broker-only boundary: discard stale samples, retain totals."""
        self.selected()
        (self.state/'isolated-metrics.json').unlink(missing_ok=True)
        self.projector.previous=None
        self.fallback_samples=self.stable_view=0
        self.mild_samples=self.steady_samples=self.quiet_samples=self.light_samples=0
        self.last_metrics=-math.inf
        self.last_metrics_state=None
        self.last_limits=None
        if self.paused:
            self.pause_notice('completed')
        self.baseline_state=None
        self.probes=PublicationProbeWindow()
        self.aggregate=sqm.HistoryAggregate()
        self.last_history=-math.inf
        self.resource_point=None
        self.activity_point=None
        self.last_heartbeat=-math.inf
        self.progress()

    def mild_spacing(self):
        # Only disposable telemetry. Keep the existing 12 s upper bound.
        # Called only after three consecutive matching healthy observations.
        return 12 if self.mild_samples>=6 else 10

    def progress(self):
        self.selected()
        now=self.clock()
        # Stable native load uses the same bounded spacing as quiet periods.
        # The supervisor still checks the same 30-second deadline.
        spacing=5
        if self.stable_view>=5 or self.steady_samples>=4 or max(self.quiet_samples,self.light_samples)==3:
            spacing=15 if self.stable_view>=5 else 12
        elif self.steady_samples>=2:
            spacing=6
        elif self.mild_samples>=3:
            spacing=self.mild_spacing()
        if self.metrics_interval==2 and 0<=now-self.last_heartbeat<spacing:
            return
        # First publication and rebase always replace. Refresh only after
        # selected() and a completed heartbeat in this continuous epoch.
        refreshed=sqm.publish_ephemeral_json(self.state,'heartbeat',
            dict(schema=1,session=self.session,broker_pid=self.broker_pid),
            refresh=self.metrics_interval==2 and 0<=now-self.last_heartbeat<30)
        self.last_heartbeat=now
        if refreshed is True:
            self.heartbeat_refreshes+=1
        else:
            self.heartbeat_replacements+=1

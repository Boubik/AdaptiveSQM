#!/usr/bin/env python3
"""AdaptiveSQM 1.0.0-rc4: multi-window adaptive SQM for OPNsense/FreeBSD."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import hashlib
import tempfile
from pathlib import Path
import math
import fcntl
import os
import signal
import re
import statistics
import subprocess
import sys
import time

TARGETS = ('1.1.1.1', '8.8.8.8', '9.9.9.9')
IFACE = 'pppoe0'
VERSION = "1.0.0-rc4"
INCREASE_RTT = 20.
DECREASE_RTT = 30.
SEVERE_RTT = 50.


def run(*args, timeout=2):
    return subprocess.check_output(args, text=True, timeout=timeout,
                                   stderr=subprocess.PIPE, env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin', 'LC_ALL':'C'})


def parse_counters(text, iface=None):
    iface = iface or IFACE
    lines = text.splitlines()
    header = lines[0].split()
    rx, tx = header.index('Ibytes'), header.index('Obytes')
    for line in lines[1:]:
        fields = line.split()
        if len(fields) > max(rx, tx) and fields[0] == iface and fields[2].startswith('<Link#'):
            return int(fields[rx]), int(fields[tx])
    raise ValueError('Missing AF_LINK counters')


def parse_shaper(rules, queues, schedulers):
    # Resolve the actual active queue -> scheduler mapping, not a fixed ID.
    ids = []
    for direction, name in [('in','SQM_DOWN_QUEUE'), ('out','SQM_UP_QUEUE')]:
        matches = re.findall(r'^\d+\s+queue\s+(\d+)\s+ip from any to any '+direction+r' via '+re.escape(IFACE)+r'\s+//[^\n]*\b'+name+r'\s*$', rules, re.M)
        if len(matches) != 1:
            raise ValueError('Expected exactly one matching '+name+' rule')
        q = matches[0]
        m = re.search(r'^q'+q+r'\s+[^\n]*\bsched\s+(\d+)\b', queues, re.M)
        if not m:
            raise ValueError('Missing queue '+q)
        ids.append(int(m[1]))
    if ids[0] == ids[1]:
        raise ValueError('Shared scheduler; refusing to estimate')
    blocks = re.split(r'(?m)(?=^\d+:\s)', schedulers)
    rates = []
    for sid in ids:
        block = next((b for b in blocks if b.startswith(str(sid)+':')), '')
        m = re.match(r'\d+:\s+([\d.]+)\s+([KMG])bit/s', block)
        if not m or not re.search(r'\bsched\s+'+str(sid)+r'\s+type FQ_CODEL\b', block):
            raise ValueError('Missing FQ_CODEL scheduler '+str(sid))
        rates.append(float(m[1])*{'K':.001,'M':1,'G':1000}[m[2]])
    return tuple(ids), tuple(rates)


def read_shaper():
    return parse_shaper(run('/sbin/ipfw','list'), run('/sbin/ipfw','queue','show'), run('/sbin/ipfw','sched','show'))


def ping(target):
    try:
        out = run('/sbin/ping','-n','-c','1',target,timeout=0.85)
        m = re.search(r'time[=<]([\d.]+)\s*ms',out)
        return float(m[1]) if m else None
    except (subprocess.SubprocessError, OSError):
        return None


def percentile20(values):
    ordered = sorted(values)
    return ordered[int(.2*(len(ordered)-1))]



TECH_MAX = 2000.0  # implementation safety guard, not a configured WAN cap
NAMES = ('down', 'up')


PROFILES = {
    'low-latency': (3., 5., 20.),
    'balanced': (10., 15., 35.),
    'performance': (20., 30., 50.),
    'throughput': (40., 60., 90.),
}
DEFAULT_PROFILE = 'performance'


def profile_thresholds(profile, low=None, high=None, severe=None):
    """Resolve preset and optional overrides; all values are excess RTT in ms."""
    values = tuple(base if override is None else override
                   for base, override in zip(PROFILES[profile], (low, high, severe)))
    if not all(math.isfinite(v) for v in values) or not 0 < values[0] < values[1] < values[2]:
        raise ValueError('RTT thresholds must be finite and 0 < increase < decrease < severe')
    return values


def add_profile_arguments(parser):
    parser.add_argument('--profile', choices=tuple(PROFILES), default=DEFAULT_PROFILE,
                        help='latency policy (default: performance, +30 ms decrease threshold)')
    parser.add_argument('--increase-rtt', type=float, help='override increase threshold in ms')
    parser.add_argument('--decrease-rtt', type=float, help='override decrease threshold in ms')
    parser.add_argument('--severe-rtt', type=float, help='override severe upload threshold in ms')


def parse_floor(value):
    if value == 'auto': return None
    try: rate = float(value)
    except ValueError: raise argparse.ArgumentTypeError('minimum must be auto or Mbps')
    if not math.isfinite(rate) or not .001 <= rate <= TECH_MAX or abs(rate*1000-round(rate*1000))>1e-6:
        raise argparse.ArgumentTypeError('minimum must be positive Mbps at Kbit/s resolution')
    return rate


def resolve_floors(specs, rates):
    """Auto floor is 20% of the verified session's starting shaper rate."""
    return tuple(f if f is not None else min(r, max(.001, round(.20*r,3))) for f,r in zip(specs,rates))


def round_rate(value, reference):
    # Retain the existing 100 Kbit/s granularity on normal links; slow links
    # require finer steps. The underlying write unit is 1 Kbit/s.
    return round(value, 1 if reference>=10 else 2 if reference>=1 else 3)


def emit(**fields):
    print(json.dumps({'ts': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                      **fields}, separators=(',', ':'), allow_nan=False), flush=True)


def snapshot():
    rules = run('/sbin/ipfw', 'list')
    queues = run('/sbin/ipfw', 'queue', 'show')
    sched = run('/sbin/ipfw', 'sched', 'show')
    ids, rates = parse_shaper(rules, queues, sched)
    signatures = []
    for sid in ids:
        block = next(b for b in re.split(r'(?m)(?=^\d+:\s)', sched)
                     if b.startswith(str(sid)+':'))
        param = re.search(r'(?m)^\s*FQ_CODEL (.+)$', block)
        children = re.search(r'(?m)^\s*Children flowsets:\s*(.+)$', block)
        # The known OPNsense configuration has exactly one child per scheduler.
        if not param or not children or not re.match(r'^\d+$', children[1].strip()):
            raise ValueError('Cannot verify exclusive FQ-CoDel scheduler')
        q = children[1].strip()
        queue_line = re.search(r'(?m)^q'+q+r'\s+.*$', queues)
        matching = [line.strip() for line in rules.splitlines()
                    if re.match(r'^\d+\s+(?:queue\s+'+q+r'|pipe\s+'+str(sid)+r')\b', line)]
        if not queue_line or len(matching) != 1 or 'queue '+q+' ' not in matching[0]:
            raise ValueError('Shared or unexpected shaper rule')
        if not re.match(r'^\d+:\s+[\d.]+\s+[KMG]bit/s\s+0 ms burst 0\s*$', block.splitlines()[0]):
            raise ValueError('Unexpected pipe delay or burst')
        signatures.append((param[1].strip(), q, matching[0], re.sub(r'\d+ flows', '<dynamic> flows', queue_line[0].strip())))
    return ids, rates, tuple(signatures)


def same_rates(a, b):
    return len(a)==len(b) and all(round(x*1000)==round(y*1000) for x,y in zip(a,b))


def write_rate(expected, i, rate):
    if not math.isfinite(rate) or not 0 < rate <= TECH_MAX:
        raise ValueError('Rate outside technical safety range')
    before = snapshot()
    if before[0] != expected[0] or before[2] != expected[2] or not same_rates(before[1], expected[1]):
        raise ValueError('Shaper changed externally; refusing write')
    run('/sbin/ipfw','pipe',str(before[0][i]),'config','bw',f'{round(rate*1000)}Kbit/s')
    after = snapshot()
    desired = list(before[1]); desired[i] = rate
    if after[0] != before[0] or after[2] != before[2] or not same_rates(after[1],desired):
        raise ValueError('Post-write verification failed')
    return after


class Controller:
    """One write at a time; independent retry timers and time-window evidence.

    All delay values are *excess* RTT, not absolute RTT. A single ICMP outlier
    never causes a reduction. Traffic is aggregate WAN throughput, not goodput.
    """
    def __init__(self, floors, caps, low=20, high=30, severe=50):
        self.floors, self.caps = floors, caps
        self.low, self.high = low, high
        self.severe = (severe+10, severe)
        self.hist = deque(maxlen=120)
        self.telemetry = deque(maxlen=1800)
        self.capacity = [deque(maxlen=1800), deque(maxlen=1800)]
        self.retry_delay = [300,300]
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
        self.hist.clear()
        self.telemetry.clear()
        for window in self.capacity: window.clear()
        self.retry_delay = [300,300]
        self.probe = None
        self.feedback = None
        self.blocked_until = [0.,0.]
        self.down_until = [0.,0.]
        self.no_response = [0,0]
        self.last_result = self.feedback_result = None
        self.metrics = {}

    def window(self, now, seconds):
        return [x for x in self.hist if now-x[0] <= seconds]

    def finish_probe(self, now, outcome, retry, rollback=True):
        p=self.probe; i=p['i']; self.probe=None
        if outcome == 'no_confirmed_gain':
            retry = self.retry_delay[i]
            self.retry_delay[i] = min(1800, retry*2)
        elif outcome == 'gain_observed':
            self.retry_delay[i] = 300
        self.blocked_until[i]=now+retry
        after=statistics.median(p['samples']) if p['samples'] else None
        self.last_result={'direction':NAMES[i], 'outcome':outcome,
            'old_mbps':p['old'], 'tested_mbps':p['new'],
            'before_traffic_mbps':round(p['before'],3),
            'after_traffic_mbps':round(after,3) if after is not None else None,
            'valid_samples':len(p['samples']), 'retry_seconds':retry}
        self.reason=outcome
        if rollback:
            return i,p['old'],'rollback_probe_'+outcome
        return None

    def loaded(self, row, i, rates):
        # Allow evidence below the configured shaper when physical capacity falls.
        # Low traffic by itself is never congestion evidence.
        return row[1][i] >= max(.05*rates[i], min(.60*rates[i], .50*self.floors[i]))

    def classify(self, now, rates, ready):
        """Attribute elevated RTT only to contemporaneous loaded directions."""
        recent=self.window(now, 4.5)
        medium=self.window(now, 12.5)
        long=self.window(now, 30.)
        extended=self.window(now,120.)
        out=[]
        for i in range(2):
            fast=recent[-3:]
            severe=[x for x in fast if x[2]>=self.severe[i] and self.loaded(x,i,rates)]
            high=[x for x in recent if x[3] is not None and x[3]>=self.high and x[2]>=self.high and self.loaded(x,i,rates)]
            bursts=[x for x in medium if x[2]>=self.severe[i] and self.loaded(x,i,rates)]
            chronic=[x for x in long if x[2]>=self.high and self.loaded(x,i,rates)]
            prolonged=[x for x in extended if x[2]>=self.high and self.loaded(x,i,rates)]
            # Require recent evidence, even for a long-window trigger. Counts
            # cannot be accumulated forever, nor across a write/reset/gap.
            active=bool(recent and self.loaded(recent[-1],i,rates) and recent[-1][2]>=self.high)
            kind=None
            if active and len(severe)>=2:
                kind='severe'
            elif ready and active and len(bursts)>=3:
                kind='repeated_spikes'
            elif ready and active and len(high)>=3:
                kind='sustained'
            elif ready and active and len(chronic)>=6 and len(chronic)>=.25*len(long):
                kind='chronic'
            elif ready and active and len(extended)>=30 and len(prolonged)>=12 and len(prolonged)>=.15*len(extended):
                kind='chronic_long'
            if kind:
                relevant=[x for x in medium if x[2]>=self.high and self.loaded(x,i,rates)]
                score=statistics.median(x[1][i]/rates[i] for x in relevant)
                out.append((i,kind,score))
        return out

    def assess_feedback(self, now, traffic, raw, rates):
        p=self.feedback
        if p is None: return
        i=p['i']
        if now-p['start']>=.9 and traffic[i]>=.70*min(p['traffic'],rates[i]) and traffic[1-i]<.60*rates[1-i]:
            p['delays'].append(raw)
        if now-p['start']<6: return
        self.feedback=None
        after=statistics.median(p['delays']) if len(p['delays'])>=3 else None
        improved=after is not None and (after<self.high or after<=.80*p['delay'])
        if after is None:
            outcome='inconclusive'
        elif improved:
            outcome='delay_improved'; self.no_response[i]=0
        else:
            outcome='no_clear_delay_gain'; self.no_response[i]+=1
            if self.no_response[i]>=2:
                self.down_until[i]=max(self.down_until[i],now+30)
                self.no_response[i]=0
        self.feedback_result={'direction':NAMES[i], 'outcome':outcome,
            'before_excess_ms':round(p['delay'],2), 'after_excess_ms':round(after,2) if after is not None else None,
            'valid_samples':len(p['delays'])}

    def step(self, now, rates, traffic, delay, baseline_ready=True, raw=None):
        self.reason='hold'; self.last_result=self.feedback_result=None
        self.metrics={}
        raw=delay if raw is None else raw
        if raw is None:
            self.reason='learning_or_probe_failure'; self.hist.clear()
            if self.probe and now-self.probe['start']>=8:
                return self.finish_probe(now,'missing_rtt',30)
            return None
        if self.hist and now-self.hist[-1][0]>2.5: self.hist.clear()
        self.hist.append((now,traffic,raw,delay))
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
        for seconds in (10,30,120):
            values=sorted(x[2] for x in self.telemetry if now-x[0]<=seconds)
            self.metrics.update({f'rtt_p90_{seconds}s':round(values[math.ceil(.9*len(values))-1],2),
                f'spikes_{seconds}s':sum(x>=self.high for x in values), f'samples_{seconds}s':len(values)})
        self.metrics['window_samples']=self.metrics['samples_30s']
        self.metrics['observed_capacity_p90_15m']=[round(sorted(v for _,v in w)[math.ceil(.9*len(w))-1],2) if len(w)>=5 else None for w in self.capacity]
        self.assess_feedback(now,traffic,raw,rates)
        congested=self.classify(now,rates,baseline_ready)
        if self.probe:
            p=self.probe; i=p['i']; elapsed=now-p['start']
            # Even congestion attributed to the opposite direction preempts a
            # probe. The next samples can drive a reduction independently.
            if congested:
                return self.finish_probe(now,'congestion',120)
            if elapsed>=.9:
                if traffic[i]>=.85*p['old'] and traffic[1-i]<.60*rates[1-i] and delay is not None:
                    p['samples'].append(traffic[i]); p['delays'].append(max(raw,delay)); p['low_load']=0
                else: p['low_load']+=1
            needed=max(min((.5,.20)[i],max(.001,.005*p['old'])),(p['new']-p['old'])*.40)
            n=len(p['samples']); gain=statistics.median(p['samples'])-p['before'] if n else 0
            if (n>=3 and elapsed>=3 and gain>=needed and
                    sum(v>=p['before']+needed for v in p['samples'])>=math.ceil(2*n/3) and
                    max(p['delays'])<self.high):
                return self.finish_probe(now,'gain_observed',20,False)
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
            if new<rates[i]:
                self.down_until[i]=now+6
                self.blocked_until[i]=now+120
                return i,new,'decrease_'+NAMES[i]+'_'+kind
            return None
        if not baseline_ready:
            self.reason='learning_baseline'; return None
        recent=self.window(now,5.5)[-5:]
        if len(recent)<5 or delay is None or any(x[2]>=self.high for x in recent): return None
        if self.feedback is not None: return None
        # Avoid increasing while the other direction may be generating RTT.
        candidates=[]
        for i in range(2):
            if now<self.blocked_until[i] or now<self.down_until[i]: continue
            threshold=(.90,.85)[i]*rates[i]
            if (traffic[i]>=threshold and sum(x[1][i]>=threshold and x[1][1-i]<.60*rates[1-i] for x in recent)>=4
                    and traffic[1-i]<.60*rates[1-i]): candidates.append(i)
        if len(candidates)!=1: return None
        i=candidates[0]
        factor=.03 if all(x[2]<=self.low for x in recent) else .01
        cap=self.caps[i] if self.caps[i] is not None else TECH_MAX
        new=min(cap,max(round(rates[i]+.001,3),round_rate(rates[i]+min(rates[i]*factor,(5.,.5)[i]),rates[i])))
        if new<=rates[i]: return None
        return i,new,'increase_'+NAMES[i]

    def applied(self, now, old, decision):
        i,new,reason=decision
        if reason.startswith('increase_'):
            samples=[x[1][i] for x in self.window(now,5.5)[-5:] if x[1][i]>=(.90,.85)[i]*old[i]]
            self.probe={'i':i,'old':old[i],'new':new,'before':statistics.median(samples),
                        'start':now,'samples':[], 'delays':[], 'low_load':0}
        elif reason.startswith('decrease_'):
            rows=[x for x in self.window(now,5) if x[2]>=self.high and self.loaded(x,i,old)]
            if rows:
                self.feedback={'i':i,'start':now,'delay':statistics.median(x[2] for x in rows),
                               'traffic':statistics.median(x[1][i] for x in rows),'delays':[]}
        # Never attribute pre-write traffic to a new rate. Main retains its
        # independent RTT filter; controller evidence starts fresh.
        self.hist.clear()


def discover_interface():
    """Require one dedicated rule pair and unanimous probe routing."""
    rules = run('/sbin/ipfw', 'list')
    matches = []
    for direction, name in [('in', 'SQM_DOWN_QUEUE'), ('out', 'SQM_UP_QUEUE')]:
        pattern = (r'^\d+\s+queue\s+\d+\s+ip from any to any ' + direction
                   + r' via ([A-Za-z0-9_]{1,15})\s+//[^\n]*\b' + name + r'\s*
    """Require every probe to use the shaped interface; hash local addressing."""
    interface = run('/sbin/ifconfig', IFACE)
    addresses = sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)', interface))
    if not addresses:
        raise ValueError('WAN has no IPv4 address')
    routes = []
    for host in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', host)
        fields = dict(re.findall(r'(?m)^\s*(interface|gateway):\s*(\S+)', output))
        if fields.get('interface') != IFACE:
            raise ValueError('Probe route does not use shaped WAN')
        routes.append((host, fields.get('gateway','')))
    return hashlib.sha256(json.dumps([IFACE, addresses, routes]).encode()).hexdigest()


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('State directory must be owned by the invoking user and mode 0700')
    return path


def atomic_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value, f, allow_nan=False, separators=(',', ':'))
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def restore_journal(path):
    """Caller holds the writer lock. Never overwrite unrelated live rules."""
    path = Path(path)
    if not path.exists(): return None
    j = read_json(path)
    if j.get('schema') != 1 or route_identity() != j['route']:
        raise RuntimeError('Recovery refused: route identity changed')
    state = snapshot()
    if normalized((state[0],state[2])) != j['identity']:
        raise RuntimeError('Recovery refused: scheduler identity changed')
    initial = j['initial']
    if not any(len(x)==2 and all(isinstance(v,(float,int)) and math.isfinite(v) and 0<v<=TECH_MAX for v in x) and same_rates(state[1], x) for x in j['allowed']):
        raise RuntimeError('Recovery refused: external bandwidth change')
    if len(initial)!=2 or any(not math.isfinite(r) or not 0<r<=TECH_MAX for r in initial):
        raise RuntimeError('Invalid recovery journal')
    for i in range(2):
        if not same_rates((state[1][i],),(initial[i],)):
            next_rates = list(state[1]); next_rates[i]=initial[i]
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            if route_identity()!=j['route']: raise RuntimeError('Recovery refused: WAN route changed')
            state=write_rate(state,i,initial[i])
    path.unlink()
    return state[1]


class WANInterrupted(RuntimeError):
    """Known network interruption, never an uncertain IPFW write."""


WAN_RETRY = 75


def checked_route(expected=None):
    try:
        route = route_identity()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc)) from exc
    if expected is not None and route != expected:
        raise WANInterrupted('WAN route changed')
    return route


def journal_suspended(path):
    if not Path(path).exists():
        return False
    j = read_json(path)
    return j.get('schema') == 1 and j.get('suspended') is True


def begin_journal(path, route, live, resume=False):
    """Start a fresh verified session; never write rates from an old route."""
    identity = normalized((live[0], live[2]))
    initial = list(live[1])
    if path.exists():
        if not resume or not journal_suspended(path):
            raise RuntimeError('Unresolved recovery journal; inspect or run --recover')
        old = read_json(path)
        if old['route'] == route and old['identity'] == identity:
            if any(same_rates(live[1], r) for r in old['allowed']):
                initial = old['initial']
            else:
                raise RuntimeError('Recovery refused: external bandwidth change on same WAN')
        elif old['route'] == route:
            raise RuntimeError('Recovery refused: external shaper change on same WAN')
        atomic_json(path.with_name('last-wan-recovery.json'), old)
    atomic_json(path, {'schema':1,'route':route,'identity':identity,
        'initial':initial,'allowed':[list(live[1])]})
    return initial


def read_cache(path, route, identity):
    """Cache is advisory; validate route, age, and fresh idle samples first."""
    try:
        data=read_json(path)
        age=time.time()-data['saved_at']
        if data['schema']!=1 or data['route']!=route or data['identity']!=identity or not 0<=age<=86400:
            return None
        samples={h:[float(v) for v in data['baseline'][h][-60:]] for h in TARGETS}
        if any(not math.isfinite(v) or not 0<v<1000 for vs in samples.values() for v in vs): return None
        data['baseline']=samples
        return data
    except (OSError,ValueError,TypeError,KeyError,OverflowError): return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version='AdaptiveSQM '+VERSION)
    parser.add_argument('--duration',type=float,default=600)
    parser.add_argument('--log-interval',type=int,default=1,help='sample log interval in seconds; events always logged')
    parser.add_argument('--min-down',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--min-up',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--max-down',type=float)
    parser.add_argument('--max-up',type=float)
    add_profile_arguments(parser)
    run_mode=parser.add_mutually_exclusive_group()
    run_mode.add_argument('--apply',action='store_true',help='explicit temporary active trial; restores initial rates on clean exit if ownership can be verified')
    run_mode.add_argument('--dry-run',action='store_true',help='read-only shaper monitoring (foreground default)')
    parser.add_argument('--interface',default='auto',help='auto or explicit WAN interface')
    parser.add_argument('--doctor',action='store_true',help='read-only route/shaper diagnostics; exit')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm',help='private directory for cache and recovery journal')
    parser.add_argument('--persist',action='store_true',help='persist validated baseline and observed stable limits')
    parser.add_argument('--service',action='store_true',help='experimental continuous mode; use supervise.py')
    parser.add_argument('--recover',action='store_true',help='recover an interrupted active session using its journal')
    args=parser.parse_args()
    try:
        args.increase_rtt, args.decrease_rtt, args.severe_rtt = profile_thresholds(
            args.profile, args.increase_rtt, args.decrease_rtt, args.severe_rtt)
    except ValueError as exc:
        parser.error(str(exc))
    if not 1<=args.log_interval<=300: parser.error('log interval must be 1–300 seconds')
    global IFACE
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',args.interface): parser.error('invalid interface name')
    floor_specs=(args.min_down,args.min_up); caps=(args.max_down,args.max_up)
    for floor,cap in zip(floor_specs,caps):
        if cap is not None and (not math.isfinite(cap) or not .001<=cap<=TECH_MAX or (floor is not None and floor>cap)):
            parser.error('invalid rate bounds')
        if any(abs(v*1000-round(v*1000))>1e-6 for v in (floor,cap) if v is not None):
            parser.error('rate bounds must have at most 3 decimal places (Kbit/s resolution)')
    if not all(math.isfinite(x) for x in (args.duration,args.increase_rtt,args.decrease_rtt,args.severe_rtt)) or not 0<args.increase_rtt<args.decrease_rtt<args.severe_rtt or args.duration<0:
        parser.error('invalid duration or thresholds')
    if args.service and (not args.apply or args.duration!=0 or not os.environ.get('ADAPTIVE_SQM_SUPERVISED')):
        parser.error('continuous active mode requires supervise.py and --duration 0')
    if args.apply and (os.geteuid()!=0 or (not args.service and not 30<=args.duration<=1800)):
        parser.error('active trial requires root and duration 30–1800 seconds')
    if args.recover and (args.apply or os.geteuid()!=0): parser.error('recover requires root and no --apply')
    if args.doctor:
        if args.apply or args.recover or args.persist or args.service:
            parser.error('--doctor cannot be combined with apply, recover, persist or service')
        return doctor(args.interface,args.state_dir,floor_specs,caps,args.profile,
                      (args.increase_rtt,args.decrease_rtt,args.severe_rtt))
    try:
        IFACE=select_interface(args.interface)
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc)) from exc
    mode='apply_service' if args.service else ('apply_trial' if args.apply else 'observe')
    lock=None
    if args.apply or args.recover or args.persist:
        lock=open('/var/run/adaptive_sqm_trial.lock','a')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state_dir=private_dir(args.state_dir) if args.apply or args.persist or args.recover else None
    journal=state_dir/'recovery.json' if state_dir else None
    if args.recover:
        emit(event='recovery',limit_mbps=restore_journal(journal)); return
    continuous = bool(os.environ.get('ADAPTIVE_SQM_SUPERVISED')) and args.duration == 0
    if args.apply and journal.exists() and not (continuous and journal_suspended(journal)):
        raise RuntimeError('Previous recovery journal exists; run --recover or inspect manually')
    route=checked_route()
    initial=snapshot(); current=initial
    floors=resolve_floors(floor_specs,initial[1])
    if args.apply and any(not f<=r<=(c if c is not None else TECH_MAX) for r,f,c in zip(initial[1],floors,caps)):
        raise ValueError('initial rates outside configured bounds')
    identity=normalized((initial[0],initial[2]))
    cache=read_cache(state_dir/'state.json',route,identity) if args.persist else None
    if args.apply:
        fallback=begin_journal(journal,route,initial,resume=continuous)
        initial=(initial[0],tuple(fallback),initial[2])
    last_route_check=time.monotonic()
    last_save=0.
    last_log=-math.inf
    heartbeat=os.environ.get("ADAPTIVE_SQM_HEARTBEAT")
    ctl=Controller(floors,caps,args.increase_rtt,args.decrease_rtt,args.severe_rtt)
    baseline={h:deque(maxlen=600) for h in TARGETS}
    recent=deque(maxlen=3)
    failures=0
    stop=False
    suspended=False
    write_in_progress=False
    def stop_handler(signum,frame):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,stop_handler)
    signal.signal(signal.SIGINT,stop_handler)
    emit(event='startup',version=VERSION,mode=mode,interface=IFACE,ids=current[0],limit_mbps=current[1],
         profile=args.profile,bounds_mbps=list(zip(floors,caps)),minimum_policy=['auto' if f is None else 'fixed' for f in floor_specs],thresholds_ms=[args.increase_rtt,args.decrease_rtt,args.severe_rtt],
         severe_by_direction_ms=ctl.severe, sample_interval_seconds=1)
    start=time.monotonic()
    try:
        last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
        last_at=time.monotonic()
        next_at=last_at+1
        with ThreadPoolExecutor(max_workers=3) as pool:
            while not stop and (not args.duration or time.monotonic()-start<args.duration):
                time.sleep(max(0,next_at-time.monotonic()))
                if stop: break
                next_at=time.monotonic()+1
                try:
                    if heartbeat:
                        if os.getppid()!=int(os.environ['ADAPTIVE_SQM_SUPERVISED']):
                            raise RuntimeError('Supervisor disappeared')
                        Path(heartbeat).touch(mode=0o600)
                    if time.monotonic()-last_route_check>=5:
                        checked=checked_route(); last_route_check=time.monotonic()
                        if checked!=route:
                            if continuous or args.apply: raise WANInterrupted('WAN route changed')
                            route=checked; cache=None; ctl.reset(); recent.clear()
                            for v in baseline.values(): v.clear()
                    observed=snapshot()
                    if observed[0]!=current[0] or observed[2]!=current[2] or not same_rates(observed[1],current[1]):
                        if args.apply:
                            if continuous: checked_route(route)
                            emit(event='external_change', expected_mbps=current[1], observed_mbps=observed[1], observed_ids=observed[0])
                            raise RuntimeError('External shaper change; ending active trial')
                        ctl.reset(); recent.clear(); cache=None
                        current=observed
                        floors=resolve_floors(floor_specs,current[1]); ctl.floors=floors
                    rates=current[1]
                    counters=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    now=time.monotonic()
                    traffic=tuple((a-b)*8/1e6/(now-last_at) for a,b in zip(counters,last))
                    last,last_at=counters,now
                    if min(traffic)<0:
                        if continuous: raise WANInterrupted('Interface counters reset')
                        raise ValueError('Interface counters reset')
                    rtts=dict(zip(TARGETS,pool.map(ping,TARGETS)))
                    if sum(v is not None for v in rtts.values())<2:
                        failures+=1; recent.clear(); ctl.hist.clear()
                        if failures == 1 or failures == 5: emit(event='probe_quorum_missing', consecutive=failures, mode=mode)
                        if failures>=5 and (continuous or args.apply):
                            raise WANInterrupted('Probe quorum lost')
                        continue  # no decisions, including probe rollback, without quorum
                    if failures: emit(event='probe_quorum_restored', mode=mode, missed_samples=failures)
                    failures=0
                    idle=all(t<(.05*r if spec is None else .10*min(r,f)) for t,r,f,spec in zip(traffic,rates,floors,floor_specs))
                    if idle:
                        for h,v in rtts.items():
                            if v is not None and (len(baseline[h])<5 or v<=percentile20(baseline[h])+15):
                                baseline[h].append(v)
                    if cache is not None and all(len(v)>=5 for v in baseline.values()):
                        matches=all(len(cache['baseline'][h])>=5 and abs(percentile20(baseline[h])-percentile20(cache['baseline'][h]))<=5 for h in TARGETS)
                        if matches:
                            for h in TARGETS: baseline[h].extendleft(reversed(cache['baseline'][h]))
                            # Only restore retry timers for the same live rates.
                            # Never apply cached rates automatically.
                            try:
                                for i in range(2):
                                    if args.apply and same_rates((rates[i],),(float(cache['last_observed_limits_mbps'][i]),)):
                                        remaining=float(cache['retry_until_epoch'][i])-time.time()
                                        if math.isfinite(remaining) and 0<remaining<=1800:
                                            ctl.blocked_until[i]=now+remaining
                            except (KeyError,TypeError,ValueError,IndexError): pass
                        emit(event='baseline_cache',accepted=matches)
                        cache=None
                    bases={h:round(percentile20(v),2) if len(v)>=5 else None for h,v in baseline.items()}
                    ready=sum(len(v)>=15 for v in baseline.values())>=2
                    # Require a quorum of mature targets to permit increases.
                    ready=ready and sum(len(baseline[h])>=15 and rtts[h] is not None for h in TARGETS)>=2
                    deltas=[max(0,v-bases[h]) for h,v in rtts.items() if v is not None and bases[h] is not None and (not ready or len(baseline[h])>=15)]
                    # With exactly two responders require both to corroborate a spike.
                    raw=(statistics.median(deltas) if len(deltas)>=3 else min(deltas)) if len(deltas)>=2 else None
                    if raw is not None: recent.append(raw)
                    else: recent.clear()
                    delay=statistics.median(recent) if len(recent)==3 else None
                    decision=ctl.step(now,rates,traffic,delay,ready,raw=raw)
                    suggested=list(rates)
                    if decision: suggested[decision[0]]=decision[1]
                    if decision or ctl.last_result or ctl.feedback_result or (raw is not None and raw>=args.decrease_rtt) or now-last_log>=args.log_interval:
                        emit(mode=mode,ids=current[0],limit_mbps=rates,traffic_mbps=[round(v,2) for v in traffic],
                             rtt_ms=rtts,baseline_ms=bases,excess_rtt_ms=round(delay,2) if delay is not None else None,
                             raw_excess_rtt_ms=round(raw,2) if raw is not None else None,
                             latency_windows=ctl.metrics, idle=idle,baseline_ready=ready,baseline_samples={h:len(v) for h,v in baseline.items()},
                             suggested_mbps=suggested,reason=decision[2] if decision else ctl.reason,
                             probe=ctl.probe['i'] if ctl.probe else None)
                        last_log=now
                    if ctl.last_result:
                        emit(event='probe_result',**ctl.last_result)
                    if ctl.feedback_result:
                        emit(event='decrease_result',**ctl.feedback_result)
                    if args.apply and decision and not stop:
                        i,new,_=decision
                        checked_route(route)
                        write_in_progress=True
                        next_rates=list(current[1]); next_rates[i]=new
                        j=read_json(journal); j['allowed']=[list(current[1]),next_rates]; atomic_json(journal,j)
                        current=write_rate(current,i,new)
                        j['allowed']=[list(current[1])]; atomic_json(journal,j)
                        write_in_progress=False
                        ctl.applied(now,rates,decision)
                        # Keep per-target RTT filter across our own writes.
                        emit(event='applied',ids=current[0],limit_mbps=current[1],reason=decision[2])
                    if args.persist and ready and ctl.probe is None and ctl.feedback is None and (now-last_save>=60 or (args.apply and ctl.last_result and ctl.last_result['outcome']=='gain_observed') or (args.apply and ctl.feedback_result and ctl.feedback_result['outcome']=='delay_improved')):
                        atomic_json(state_dir/'state.json',{'schema':1,'saved_at':time.time(),'route':route,
                            'identity':normalized((current[0],current[2])), 'baseline':{h:list(v)[-60:] for h,v in baseline.items()},
                            'last_observed_limits_mbps':current[1], 'capacity_p90_mbps':ctl.metrics.get('observed_capacity_p90_15m'),
                            'retry_until_epoch':[time.time()+max(0,t-now) for t in ctl.blocked_until] if args.apply else [0,0]})
                        last_save=now
                except (ValueError,OSError,subprocess.SubprocessError) as exc:
                    emit(event='sample_error',mode=mode,error=str(exc))
                    if continuous and not write_in_progress:
                        checked_route(route)
                        raise  # unrelated system/shaper errors remain fatal
                    if args.apply: raise
                    ctl.reset();recent.clear()
                    last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    last_at=time.monotonic()
    except WANInterrupted as exc:
        if not continuous: raise
        if args.apply:
            j=read_json(journal); j['suspended']=True; atomic_json(journal,j)
        suspended=True
        emit(event='wan_suspended',mode=mode,error=str(exc))
    finally:
        if args.apply and not suspended:
            try:
                restored=restore_journal(journal)
                emit(event='restored',limit_mbps=restored)
            except Exception as exc:
                emit(event='restore_failed',error=str(exc),initial_mbps=initial[1])
                raise
        if lock is not None: lock.close()
        emit(event='active_finished' if args.apply else 'observe_finished', stopped=stop,
             normal_exit=sys.exc_info()[0] is None, initial_mbps=initial[1])
    return WAN_RETRY if suspended else 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except WANInterrupted as exc:
        emit(event='wan_unavailable',error=str(exc)); sys.exit(WAN_RETRY if os.environ.get('ADAPTIVE_SQM_SUPERVISED') else 1)
    except Exception as exc:
        emit(event='fatal',error=str(exc))
        sys.exit(1)
)
        found = re.findall(pattern, rules, re.M)
        if len(found) != 1:
            raise ValueError('WAN discovery requires exactly one ' + name + ' rule')
        matches.append(found[0])
    if matches[0] != matches[1]:
        raise ValueError('WAN discovery refused: rules use different interfaces')
    iface = matches[0]
    for target in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', target)
        found = re.findall(r'(?m)^\s*interface:\s*(\S+)\s*
    """Require every probe to use the shaped interface; hash local addressing."""
    interface = run('/sbin/ifconfig', IFACE)
    addresses = sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)', interface))
    if not addresses:
        raise ValueError('WAN has no IPv4 address')
    routes = []
    for host in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', host)
        fields = dict(re.findall(r'(?m)^\s*(interface|gateway):\s*(\S+)', output))
        if fields.get('interface') != IFACE:
            raise ValueError('Probe route does not use shaped WAN')
        routes.append((host, fields.get('gateway','')))
    return hashlib.sha256(json.dumps([IFACE, addresses, routes]).encode()).hexdigest()


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('State directory must be owned by the invoking user and mode 0700')
    return path


def atomic_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value, f, allow_nan=False, separators=(',', ':'))
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def restore_journal(path):
    """Caller holds the writer lock. Never overwrite unrelated live rules."""
    path = Path(path)
    if not path.exists(): return None
    j = read_json(path)
    if j.get('schema') != 1 or route_identity() != j['route']:
        raise RuntimeError('Recovery refused: route identity changed')
    state = snapshot()
    if normalized((state[0],state[2])) != j['identity']:
        raise RuntimeError('Recovery refused: scheduler identity changed')
    initial = j['initial']
    if not any(len(x)==2 and all(isinstance(v,(float,int)) and math.isfinite(v) and 0<v<=TECH_MAX for v in x) and same_rates(state[1], x) for x in j['allowed']):
        raise RuntimeError('Recovery refused: external bandwidth change')
    if len(initial)!=2 or any(not math.isfinite(r) or not 0<r<=TECH_MAX for r in initial):
        raise RuntimeError('Invalid recovery journal')
    for i in range(2):
        if not same_rates((state[1][i],),(initial[i],)):
            next_rates = list(state[1]); next_rates[i]=initial[i]
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            if route_identity()!=j['route']: raise RuntimeError('Recovery refused: WAN route changed')
            state=write_rate(state,i,initial[i])
    path.unlink()
    return state[1]


class WANInterrupted(RuntimeError):
    """Known network interruption, never an uncertain IPFW write."""


WAN_RETRY = 75


def checked_route(expected=None):
    try:
        route = route_identity()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc)) from exc
    if expected is not None and route != expected:
        raise WANInterrupted('WAN route changed')
    return route


def journal_suspended(path):
    if not Path(path).exists():
        return False
    j = read_json(path)
    return j.get('schema') == 1 and j.get('suspended') is True


def begin_journal(path, route, live, resume=False):
    """Start a fresh verified session; never write rates from an old route."""
    identity = normalized((live[0], live[2]))
    initial = list(live[1])
    if path.exists():
        if not resume or not journal_suspended(path):
            raise RuntimeError('Unresolved recovery journal; inspect or run --recover')
        old = read_json(path)
        if old['route'] == route and old['identity'] == identity:
            if any(same_rates(live[1], r) for r in old['allowed']):
                initial = old['initial']
            else:
                raise RuntimeError('Recovery refused: external bandwidth change on same WAN')
        elif old['route'] == route:
            raise RuntimeError('Recovery refused: external shaper change on same WAN')
        atomic_json(path.with_name('last-wan-recovery.json'), old)
    atomic_json(path, {'schema':1,'route':route,'identity':identity,
        'initial':initial,'allowed':[list(live[1])]})
    return initial


def read_cache(path, route, identity):
    """Cache is advisory; validate route, age, and fresh idle samples first."""
    try:
        data=read_json(path)
        age=time.time()-data['saved_at']
        if data['schema']!=1 or data['route']!=route or data['identity']!=identity or not 0<=age<=86400:
            return None
        samples={h:[float(v) for v in data['baseline'][h][-60:]] for h in TARGETS}
        if any(not math.isfinite(v) or not 0<v<1000 for vs in samples.values() for v in vs): return None
        data['baseline']=samples
        return data
    except (OSError,ValueError,TypeError,KeyError,OverflowError): return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version='AdaptiveSQM '+VERSION)
    parser.add_argument('--duration',type=float,default=600)
    parser.add_argument('--log-interval',type=int,default=1,help='sample log interval in seconds; events always logged')
    parser.add_argument('--min-down',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--min-up',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--max-down',type=float)
    parser.add_argument('--max-up',type=float)
    add_profile_arguments(parser)
    run_mode=parser.add_mutually_exclusive_group()
    run_mode.add_argument('--apply',action='store_true',help='explicit temporary active trial; restores initial rates on clean exit if ownership can be verified')
    run_mode.add_argument('--dry-run',action='store_true',help='read-only shaper monitoring (foreground default)')
    parser.add_argument('--interface',default='pppoe0')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm',help='private directory for cache and recovery journal')
    parser.add_argument('--persist',action='store_true',help='persist validated baseline and observed stable limits')
    parser.add_argument('--service',action='store_true',help='experimental continuous mode; use supervise.py')
    parser.add_argument('--recover',action='store_true',help='recover an interrupted active session using its journal')
    args=parser.parse_args()
    try:
        args.increase_rtt, args.decrease_rtt, args.severe_rtt = profile_thresholds(
            args.profile, args.increase_rtt, args.decrease_rtt, args.severe_rtt)
    except ValueError as exc:
        parser.error(str(exc))
    if not 1<=args.log_interval<=300: parser.error('log interval must be 1–300 seconds')
    global IFACE
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',args.interface): parser.error('invalid interface name')
    IFACE=args.interface
    floor_specs=(args.min_down,args.min_up); caps=(args.max_down,args.max_up)
    for floor,cap in zip(floor_specs,caps):
        if cap is not None and (not math.isfinite(cap) or not .001<=cap<=TECH_MAX or (floor is not None and floor>cap)):
            parser.error('invalid rate bounds')
        if any(abs(v*1000-round(v*1000))>1e-6 for v in (floor,cap) if v is not None):
            parser.error('rate bounds must have at most 3 decimal places (Kbit/s resolution)')
    if not all(math.isfinite(x) for x in (args.duration,args.increase_rtt,args.decrease_rtt,args.severe_rtt)) or not 0<args.increase_rtt<args.decrease_rtt<args.severe_rtt or args.duration<0:
        parser.error('invalid duration or thresholds')
    if args.service and (not args.apply or args.duration!=0 or not os.environ.get('ADAPTIVE_SQM_SUPERVISED')):
        parser.error('continuous active mode requires supervise.py and --duration 0')
    if args.apply and (os.geteuid()!=0 or (not args.service and not 30<=args.duration<=1800)):
        parser.error('active trial requires root and duration 30–1800 seconds')
    if args.recover and (args.apply or os.geteuid()!=0): parser.error('recover requires root and no --apply')
    mode='apply_service' if args.service else ('apply_trial' if args.apply else 'observe')
    lock=None
    if args.apply or args.recover or args.persist:
        lock=open('/var/run/adaptive_sqm_trial.lock','a')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state_dir=private_dir(args.state_dir) if args.apply or args.persist or args.recover else None
    journal=state_dir/'recovery.json' if state_dir else None
    if args.recover:
        emit(event='recovery',limit_mbps=restore_journal(journal)); return
    continuous = bool(os.environ.get('ADAPTIVE_SQM_SUPERVISED')) and args.duration == 0
    if args.apply and journal.exists() and not (continuous and journal_suspended(journal)):
        raise RuntimeError('Previous recovery journal exists; run --recover or inspect manually')
    route=checked_route()
    initial=snapshot(); current=initial
    floors=resolve_floors(floor_specs,initial[1])
    if args.apply and any(not f<=r<=(c if c is not None else TECH_MAX) for r,f,c in zip(initial[1],floors,caps)):
        raise ValueError('initial rates outside configured bounds')
    identity=normalized((initial[0],initial[2]))
    cache=read_cache(state_dir/'state.json',route,identity) if args.persist else None
    if args.apply:
        fallback=begin_journal(journal,route,initial,resume=continuous)
        initial=(initial[0],tuple(fallback),initial[2])
    last_route_check=time.monotonic()
    last_save=0.
    last_log=-math.inf
    heartbeat=os.environ.get("ADAPTIVE_SQM_HEARTBEAT")
    ctl=Controller(floors,caps,args.increase_rtt,args.decrease_rtt,args.severe_rtt)
    baseline={h:deque(maxlen=600) for h in TARGETS}
    recent=deque(maxlen=3)
    failures=0
    stop=False
    suspended=False
    write_in_progress=False
    def stop_handler(signum,frame):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,stop_handler)
    signal.signal(signal.SIGINT,stop_handler)
    emit(event='startup',version=VERSION,mode=mode,ids=current[0],limit_mbps=current[1],
         profile=args.profile,bounds_mbps=list(zip(floors,caps)),minimum_policy=['auto' if f is None else 'fixed' for f in floor_specs],thresholds_ms=[args.increase_rtt,args.decrease_rtt,args.severe_rtt],
         severe_by_direction_ms=ctl.severe, sample_interval_seconds=1)
    start=time.monotonic()
    try:
        last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
        last_at=time.monotonic()
        next_at=last_at+1
        with ThreadPoolExecutor(max_workers=3) as pool:
            while not stop and (not args.duration or time.monotonic()-start<args.duration):
                time.sleep(max(0,next_at-time.monotonic()))
                if stop: break
                next_at=time.monotonic()+1
                try:
                    if heartbeat:
                        if os.getppid()!=int(os.environ['ADAPTIVE_SQM_SUPERVISED']):
                            raise RuntimeError('Supervisor disappeared')
                        Path(heartbeat).touch(mode=0o600)
                    if time.monotonic()-last_route_check>=5:
                        checked=checked_route(); last_route_check=time.monotonic()
                        if checked!=route:
                            if continuous or args.apply: raise WANInterrupted('WAN route changed')
                            route=checked; cache=None; ctl.reset(); recent.clear()
                            for v in baseline.values(): v.clear()
                    observed=snapshot()
                    if observed[0]!=current[0] or observed[2]!=current[2] or not same_rates(observed[1],current[1]):
                        if args.apply:
                            if continuous: checked_route(route)
                            emit(event='external_change', expected_mbps=current[1], observed_mbps=observed[1], observed_ids=observed[0])
                            raise RuntimeError('External shaper change; ending active trial')
                        ctl.reset(); recent.clear(); cache=None
                        current=observed
                        floors=resolve_floors(floor_specs,current[1]); ctl.floors=floors
                    rates=current[1]
                    counters=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    now=time.monotonic()
                    traffic=tuple((a-b)*8/1e6/(now-last_at) for a,b in zip(counters,last))
                    last,last_at=counters,now
                    if min(traffic)<0:
                        if continuous: raise WANInterrupted('Interface counters reset')
                        raise ValueError('Interface counters reset')
                    rtts=dict(zip(TARGETS,pool.map(ping,TARGETS)))
                    if sum(v is not None for v in rtts.values())<2:
                        failures+=1; recent.clear(); ctl.hist.clear()
                        if failures == 1 or failures == 5: emit(event='probe_quorum_missing', consecutive=failures, mode=mode)
                        if failures>=5 and (continuous or args.apply):
                            raise WANInterrupted('Probe quorum lost')
                        continue  # no decisions, including probe rollback, without quorum
                    if failures: emit(event='probe_quorum_restored', mode=mode, missed_samples=failures)
                    failures=0
                    idle=all(t<(.05*r if spec is None else .10*min(r,f)) for t,r,f,spec in zip(traffic,rates,floors,floor_specs))
                    if idle:
                        for h,v in rtts.items():
                            if v is not None and (len(baseline[h])<5 or v<=percentile20(baseline[h])+15):
                                baseline[h].append(v)
                    if cache is not None and all(len(v)>=5 for v in baseline.values()):
                        matches=all(len(cache['baseline'][h])>=5 and abs(percentile20(baseline[h])-percentile20(cache['baseline'][h]))<=5 for h in TARGETS)
                        if matches:
                            for h in TARGETS: baseline[h].extendleft(reversed(cache['baseline'][h]))
                            # Only restore retry timers for the same live rates.
                            # Never apply cached rates automatically.
                            try:
                                for i in range(2):
                                    if args.apply and same_rates((rates[i],),(float(cache['last_observed_limits_mbps'][i]),)):
                                        remaining=float(cache['retry_until_epoch'][i])-time.time()
                                        if math.isfinite(remaining) and 0<remaining<=1800:
                                            ctl.blocked_until[i]=now+remaining
                            except (KeyError,TypeError,ValueError,IndexError): pass
                        emit(event='baseline_cache',accepted=matches)
                        cache=None
                    bases={h:round(percentile20(v),2) if len(v)>=5 else None for h,v in baseline.items()}
                    ready=sum(len(v)>=15 for v in baseline.values())>=2
                    # Require a quorum of mature targets to permit increases.
                    ready=ready and sum(len(baseline[h])>=15 and rtts[h] is not None for h in TARGETS)>=2
                    deltas=[max(0,v-bases[h]) for h,v in rtts.items() if v is not None and bases[h] is not None and (not ready or len(baseline[h])>=15)]
                    # With exactly two responders require both to corroborate a spike.
                    raw=(statistics.median(deltas) if len(deltas)>=3 else min(deltas)) if len(deltas)>=2 else None
                    if raw is not None: recent.append(raw)
                    else: recent.clear()
                    delay=statistics.median(recent) if len(recent)==3 else None
                    decision=ctl.step(now,rates,traffic,delay,ready,raw=raw)
                    suggested=list(rates)
                    if decision: suggested[decision[0]]=decision[1]
                    if decision or ctl.last_result or ctl.feedback_result or (raw is not None and raw>=args.decrease_rtt) or now-last_log>=args.log_interval:
                        emit(mode=mode,ids=current[0],limit_mbps=rates,traffic_mbps=[round(v,2) for v in traffic],
                             rtt_ms=rtts,baseline_ms=bases,excess_rtt_ms=round(delay,2) if delay is not None else None,
                             raw_excess_rtt_ms=round(raw,2) if raw is not None else None,
                             latency_windows=ctl.metrics, idle=idle,baseline_ready=ready,baseline_samples={h:len(v) for h,v in baseline.items()},
                             suggested_mbps=suggested,reason=decision[2] if decision else ctl.reason,
                             probe=ctl.probe['i'] if ctl.probe else None)
                        last_log=now
                    if ctl.last_result:
                        emit(event='probe_result',**ctl.last_result)
                    if ctl.feedback_result:
                        emit(event='decrease_result',**ctl.feedback_result)
                    if args.apply and decision and not stop:
                        i,new,_=decision
                        checked_route(route)
                        write_in_progress=True
                        next_rates=list(current[1]); next_rates[i]=new
                        j=read_json(journal); j['allowed']=[list(current[1]),next_rates]; atomic_json(journal,j)
                        current=write_rate(current,i,new)
                        j['allowed']=[list(current[1])]; atomic_json(journal,j)
                        write_in_progress=False
                        ctl.applied(now,rates,decision)
                        # Keep per-target RTT filter across our own writes.
                        emit(event='applied',ids=current[0],limit_mbps=current[1],reason=decision[2])
                    if args.persist and ready and ctl.probe is None and ctl.feedback is None and (now-last_save>=60 or (args.apply and ctl.last_result and ctl.last_result['outcome']=='gain_observed') or (args.apply and ctl.feedback_result and ctl.feedback_result['outcome']=='delay_improved')):
                        atomic_json(state_dir/'state.json',{'schema':1,'saved_at':time.time(),'route':route,
                            'identity':normalized((current[0],current[2])), 'baseline':{h:list(v)[-60:] for h,v in baseline.items()},
                            'last_observed_limits_mbps':current[1], 'capacity_p90_mbps':ctl.metrics.get('observed_capacity_p90_15m'),
                            'retry_until_epoch':[time.time()+max(0,t-now) for t in ctl.blocked_until] if args.apply else [0,0]})
                        last_save=now
                except (ValueError,OSError,subprocess.SubprocessError) as exc:
                    emit(event='sample_error',mode=mode,error=str(exc))
                    if continuous and not write_in_progress:
                        checked_route(route)
                        raise  # unrelated system/shaper errors remain fatal
                    if args.apply: raise
                    ctl.reset();recent.clear()
                    last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    last_at=time.monotonic()
    except WANInterrupted as exc:
        if not continuous: raise
        if args.apply:
            j=read_json(journal); j['suspended']=True; atomic_json(journal,j)
        suspended=True
        emit(event='wan_suspended',mode=mode,error=str(exc))
    finally:
        if args.apply and not suspended:
            try:
                restored=restore_journal(journal)
                emit(event='restored',limit_mbps=restored)
            except Exception as exc:
                emit(event='restore_failed',error=str(exc),initial_mbps=initial[1])
                raise
        if lock is not None: lock.close()
        emit(event='active_finished' if args.apply else 'observe_finished', stopped=stop,
             normal_exit=sys.exc_info()[0] is None, initial_mbps=initial[1])
    return WAN_RETRY if suspended else 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except WANInterrupted as exc:
        emit(event='wan_unavailable',error=str(exc)); sys.exit(WAN_RETRY if os.environ.get('ADAPTIVE_SQM_SUPERVISED') else 1)
    except Exception as exc:
        emit(event='fatal',error=str(exc))
        sys.exit(1)
, output)
        if found != [iface]:
            raise ValueError('WAN discovery refused: probe routes do not agree with shaper')
    return iface


def select_interface(requested):
    """Resolve once per session; never silently switch a live writer."""
    if requested == 'auto':
        return discover_interface()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}', requested):
        raise ValueError('Invalid interface name')
    return requested


def doctor(requested, state_dir, floor_specs, caps, profile, thresholds):
    """Read-only preflight; no locks, probes, journal edits, or IPFW writes."""
    global IFACE
    checks = {}
    details = dict(version=VERSION, requested_interface=requested, profile=profile,
                   thresholds_ms=thresholds, checks=checks)
    def check(name, fn):
        try:
            result = fn()
            checks[name] = {'ok': True}
            return result
        except (ValueError, OSError, subprocess.SubprocessError, RuntimeError, IndexError) as exc:
            checks[name] = {'ok': False, 'error': str(exc)}
            return None
    iface = check('interface', lambda: select_interface(requested))
    if iface is not None:
        IFACE = iface
        details['interface'] = iface
        check('route', route_identity)
        live = check('shaper', snapshot)
        check('counters', lambda: parse_counters(run('/usr/bin/netstat', '-ibn', '-I', iface)))
        if live is not None:
            details['ids'], details['limit_mbps'] = live[:2]
            floors = resolve_floors(floor_specs, live[1])
            details['bounds_mbps'] = list(zip(floors, caps))
            checks['bounds'] = {'ok': all(f <= r <= (c if c is not None else TECH_MAX)
                                         for r, f, c in zip(live[1], floors, caps))}
    # A journal is normal during an active session. Never repair it here.
    details['recovery_journal_present'] = (Path(state_dir) / 'recovery.json').exists()
    details['note'] = 'Read-only checks; does not establish Internet reachability or journal ownership.'
    details['ok'] = bool(checks) and all(v['ok'] for v in checks.values())
    print(json.dumps(details, indent=2, allow_nan=False))
    return 0 if details['ok'] else 1


def route_identity():
    """Require every probe to use the shaped interface; hash local addressing."""
    interface = run('/sbin/ifconfig', IFACE)
    addresses = sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)', interface))
    if not addresses:
        raise ValueError('WAN has no IPv4 address')
    routes = []
    for host in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', host)
        fields = dict(re.findall(r'(?m)^\s*(interface|gateway):\s*(\S+)', output))
        if fields.get('interface') != IFACE:
            raise ValueError('Probe route does not use shaped WAN')
        routes.append((host, fields.get('gateway','')))
    return hashlib.sha256(json.dumps([IFACE, addresses, routes]).encode()).hexdigest()


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('State directory must be owned by the invoking user and mode 0700')
    return path


def atomic_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value, f, allow_nan=False, separators=(',', ':'))
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def restore_journal(path):
    """Caller holds the writer lock. Never overwrite unrelated live rules."""
    path = Path(path)
    if not path.exists(): return None
    j = read_json(path)
    if j.get('schema') != 1 or route_identity() != j['route']:
        raise RuntimeError('Recovery refused: route identity changed')
    state = snapshot()
    if normalized((state[0],state[2])) != j['identity']:
        raise RuntimeError('Recovery refused: scheduler identity changed')
    initial = j['initial']
    if not any(len(x)==2 and all(isinstance(v,(float,int)) and math.isfinite(v) and 0<v<=TECH_MAX for v in x) and same_rates(state[1], x) for x in j['allowed']):
        raise RuntimeError('Recovery refused: external bandwidth change')
    if len(initial)!=2 or any(not math.isfinite(r) or not 0<r<=TECH_MAX for r in initial):
        raise RuntimeError('Invalid recovery journal')
    for i in range(2):
        if not same_rates((state[1][i],),(initial[i],)):
            next_rates = list(state[1]); next_rates[i]=initial[i]
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            if route_identity()!=j['route']: raise RuntimeError('Recovery refused: WAN route changed')
            state=write_rate(state,i,initial[i])
    path.unlink()
    return state[1]


class WANInterrupted(RuntimeError):
    """Known network interruption, never an uncertain IPFW write."""


WAN_RETRY = 75


def checked_route(expected=None):
    try:
        route = route_identity()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc)) from exc
    if expected is not None and route != expected:
        raise WANInterrupted('WAN route changed')
    return route


def journal_suspended(path):
    if not Path(path).exists():
        return False
    j = read_json(path)
    return j.get('schema') == 1 and j.get('suspended') is True


def begin_journal(path, route, live, resume=False):
    """Start a fresh verified session; never write rates from an old route."""
    identity = normalized((live[0], live[2]))
    initial = list(live[1])
    if path.exists():
        if not resume or not journal_suspended(path):
            raise RuntimeError('Unresolved recovery journal; inspect or run --recover')
        old = read_json(path)
        if old['route'] == route and old['identity'] == identity:
            if any(same_rates(live[1], r) for r in old['allowed']):
                initial = old['initial']
            else:
                raise RuntimeError('Recovery refused: external bandwidth change on same WAN')
        elif old['route'] == route:
            raise RuntimeError('Recovery refused: external shaper change on same WAN')
        atomic_json(path.with_name('last-wan-recovery.json'), old)
    atomic_json(path, {'schema':1,'route':route,'identity':identity,
        'initial':initial,'allowed':[list(live[1])]})
    return initial


def read_cache(path, route, identity):
    """Cache is advisory; validate route, age, and fresh idle samples first."""
    try:
        data=read_json(path)
        age=time.time()-data['saved_at']
        if data['schema']!=1 or data['route']!=route or data['identity']!=identity or not 0<=age<=86400:
            return None
        samples={h:[float(v) for v in data['baseline'][h][-60:]] for h in TARGETS}
        if any(not math.isfinite(v) or not 0<v<1000 for vs in samples.values() for v in vs): return None
        data['baseline']=samples
        return data
    except (OSError,ValueError,TypeError,KeyError,OverflowError): return None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',action='version',version='AdaptiveSQM '+VERSION)
    parser.add_argument('--duration',type=float,default=600)
    parser.add_argument('--log-interval',type=int,default=1,help='sample log interval in seconds; events always logged')
    parser.add_argument('--min-down',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--min-up',type=parse_floor,default='auto',help='auto or minimum Mbps')
    parser.add_argument('--max-down',type=float)
    parser.add_argument('--max-up',type=float)
    add_profile_arguments(parser)
    run_mode=parser.add_mutually_exclusive_group()
    run_mode.add_argument('--apply',action='store_true',help='explicit temporary active trial; restores initial rates on clean exit if ownership can be verified')
    run_mode.add_argument('--dry-run',action='store_true',help='read-only shaper monitoring (foreground default)')
    parser.add_argument('--interface',default='pppoe0')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm',help='private directory for cache and recovery journal')
    parser.add_argument('--persist',action='store_true',help='persist validated baseline and observed stable limits')
    parser.add_argument('--service',action='store_true',help='experimental continuous mode; use supervise.py')
    parser.add_argument('--recover',action='store_true',help='recover an interrupted active session using its journal')
    args=parser.parse_args()
    try:
        args.increase_rtt, args.decrease_rtt, args.severe_rtt = profile_thresholds(
            args.profile, args.increase_rtt, args.decrease_rtt, args.severe_rtt)
    except ValueError as exc:
        parser.error(str(exc))
    if not 1<=args.log_interval<=300: parser.error('log interval must be 1–300 seconds')
    global IFACE
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',args.interface): parser.error('invalid interface name')
    IFACE=args.interface
    floor_specs=(args.min_down,args.min_up); caps=(args.max_down,args.max_up)
    for floor,cap in zip(floor_specs,caps):
        if cap is not None and (not math.isfinite(cap) or not .001<=cap<=TECH_MAX or (floor is not None and floor>cap)):
            parser.error('invalid rate bounds')
        if any(abs(v*1000-round(v*1000))>1e-6 for v in (floor,cap) if v is not None):
            parser.error('rate bounds must have at most 3 decimal places (Kbit/s resolution)')
    if not all(math.isfinite(x) for x in (args.duration,args.increase_rtt,args.decrease_rtt,args.severe_rtt)) or not 0<args.increase_rtt<args.decrease_rtt<args.severe_rtt or args.duration<0:
        parser.error('invalid duration or thresholds')
    if args.service and (not args.apply or args.duration!=0 or not os.environ.get('ADAPTIVE_SQM_SUPERVISED')):
        parser.error('continuous active mode requires supervise.py and --duration 0')
    if args.apply and (os.geteuid()!=0 or (not args.service and not 30<=args.duration<=1800)):
        parser.error('active trial requires root and duration 30–1800 seconds')
    if args.recover and (args.apply or os.geteuid()!=0): parser.error('recover requires root and no --apply')
    mode='apply_service' if args.service else ('apply_trial' if args.apply else 'observe')
    lock=None
    if args.apply or args.recover or args.persist:
        lock=open('/var/run/adaptive_sqm_trial.lock','a')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state_dir=private_dir(args.state_dir) if args.apply or args.persist or args.recover else None
    journal=state_dir/'recovery.json' if state_dir else None
    if args.recover:
        emit(event='recovery',limit_mbps=restore_journal(journal)); return
    continuous = bool(os.environ.get('ADAPTIVE_SQM_SUPERVISED')) and args.duration == 0
    if args.apply and journal.exists() and not (continuous and journal_suspended(journal)):
        raise RuntimeError('Previous recovery journal exists; run --recover or inspect manually')
    route=checked_route()
    initial=snapshot(); current=initial
    floors=resolve_floors(floor_specs,initial[1])
    if args.apply and any(not f<=r<=(c if c is not None else TECH_MAX) for r,f,c in zip(initial[1],floors,caps)):
        raise ValueError('initial rates outside configured bounds')
    identity=normalized((initial[0],initial[2]))
    cache=read_cache(state_dir/'state.json',route,identity) if args.persist else None
    if args.apply:
        fallback=begin_journal(journal,route,initial,resume=continuous)
        initial=(initial[0],tuple(fallback),initial[2])
    last_route_check=time.monotonic()
    last_save=0.
    last_log=-math.inf
    heartbeat=os.environ.get("ADAPTIVE_SQM_HEARTBEAT")
    ctl=Controller(floors,caps,args.increase_rtt,args.decrease_rtt,args.severe_rtt)
    baseline={h:deque(maxlen=600) for h in TARGETS}
    recent=deque(maxlen=3)
    failures=0
    stop=False
    suspended=False
    write_in_progress=False
    def stop_handler(signum,frame):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,stop_handler)
    signal.signal(signal.SIGINT,stop_handler)
    emit(event='startup',version=VERSION,mode=mode,ids=current[0],limit_mbps=current[1],
         profile=args.profile,bounds_mbps=list(zip(floors,caps)),minimum_policy=['auto' if f is None else 'fixed' for f in floor_specs],thresholds_ms=[args.increase_rtt,args.decrease_rtt,args.severe_rtt],
         severe_by_direction_ms=ctl.severe, sample_interval_seconds=1)
    start=time.monotonic()
    try:
        last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
        last_at=time.monotonic()
        next_at=last_at+1
        with ThreadPoolExecutor(max_workers=3) as pool:
            while not stop and (not args.duration or time.monotonic()-start<args.duration):
                time.sleep(max(0,next_at-time.monotonic()))
                if stop: break
                next_at=time.monotonic()+1
                try:
                    if heartbeat:
                        if os.getppid()!=int(os.environ['ADAPTIVE_SQM_SUPERVISED']):
                            raise RuntimeError('Supervisor disappeared')
                        Path(heartbeat).touch(mode=0o600)
                    if time.monotonic()-last_route_check>=5:
                        checked=checked_route(); last_route_check=time.monotonic()
                        if checked!=route:
                            if continuous or args.apply: raise WANInterrupted('WAN route changed')
                            route=checked; cache=None; ctl.reset(); recent.clear()
                            for v in baseline.values(): v.clear()
                    observed=snapshot()
                    if observed[0]!=current[0] or observed[2]!=current[2] or not same_rates(observed[1],current[1]):
                        if args.apply:
                            if continuous: checked_route(route)
                            emit(event='external_change', expected_mbps=current[1], observed_mbps=observed[1], observed_ids=observed[0])
                            raise RuntimeError('External shaper change; ending active trial')
                        ctl.reset(); recent.clear(); cache=None
                        current=observed
                        floors=resolve_floors(floor_specs,current[1]); ctl.floors=floors
                    rates=current[1]
                    counters=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    now=time.monotonic()
                    traffic=tuple((a-b)*8/1e6/(now-last_at) for a,b in zip(counters,last))
                    last,last_at=counters,now
                    if min(traffic)<0:
                        if continuous: raise WANInterrupted('Interface counters reset')
                        raise ValueError('Interface counters reset')
                    rtts=dict(zip(TARGETS,pool.map(ping,TARGETS)))
                    if sum(v is not None for v in rtts.values())<2:
                        failures+=1; recent.clear(); ctl.hist.clear()
                        if failures == 1 or failures == 5: emit(event='probe_quorum_missing', consecutive=failures, mode=mode)
                        if failures>=5 and (continuous or args.apply):
                            raise WANInterrupted('Probe quorum lost')
                        continue  # no decisions, including probe rollback, without quorum
                    if failures: emit(event='probe_quorum_restored', mode=mode, missed_samples=failures)
                    failures=0
                    idle=all(t<(.05*r if spec is None else .10*min(r,f)) for t,r,f,spec in zip(traffic,rates,floors,floor_specs))
                    if idle:
                        for h,v in rtts.items():
                            if v is not None and (len(baseline[h])<5 or v<=percentile20(baseline[h])+15):
                                baseline[h].append(v)
                    if cache is not None and all(len(v)>=5 for v in baseline.values()):
                        matches=all(len(cache['baseline'][h])>=5 and abs(percentile20(baseline[h])-percentile20(cache['baseline'][h]))<=5 for h in TARGETS)
                        if matches:
                            for h in TARGETS: baseline[h].extendleft(reversed(cache['baseline'][h]))
                            # Only restore retry timers for the same live rates.
                            # Never apply cached rates automatically.
                            try:
                                for i in range(2):
                                    if args.apply and same_rates((rates[i],),(float(cache['last_observed_limits_mbps'][i]),)):
                                        remaining=float(cache['retry_until_epoch'][i])-time.time()
                                        if math.isfinite(remaining) and 0<remaining<=1800:
                                            ctl.blocked_until[i]=now+remaining
                            except (KeyError,TypeError,ValueError,IndexError): pass
                        emit(event='baseline_cache',accepted=matches)
                        cache=None
                    bases={h:round(percentile20(v),2) if len(v)>=5 else None for h,v in baseline.items()}
                    ready=sum(len(v)>=15 for v in baseline.values())>=2
                    # Require a quorum of mature targets to permit increases.
                    ready=ready and sum(len(baseline[h])>=15 and rtts[h] is not None for h in TARGETS)>=2
                    deltas=[max(0,v-bases[h]) for h,v in rtts.items() if v is not None and bases[h] is not None and (not ready or len(baseline[h])>=15)]
                    # With exactly two responders require both to corroborate a spike.
                    raw=(statistics.median(deltas) if len(deltas)>=3 else min(deltas)) if len(deltas)>=2 else None
                    if raw is not None: recent.append(raw)
                    else: recent.clear()
                    delay=statistics.median(recent) if len(recent)==3 else None
                    decision=ctl.step(now,rates,traffic,delay,ready,raw=raw)
                    suggested=list(rates)
                    if decision: suggested[decision[0]]=decision[1]
                    if decision or ctl.last_result or ctl.feedback_result or (raw is not None and raw>=args.decrease_rtt) or now-last_log>=args.log_interval:
                        emit(mode=mode,ids=current[0],limit_mbps=rates,traffic_mbps=[round(v,2) for v in traffic],
                             rtt_ms=rtts,baseline_ms=bases,excess_rtt_ms=round(delay,2) if delay is not None else None,
                             raw_excess_rtt_ms=round(raw,2) if raw is not None else None,
                             latency_windows=ctl.metrics, idle=idle,baseline_ready=ready,baseline_samples={h:len(v) for h,v in baseline.items()},
                             suggested_mbps=suggested,reason=decision[2] if decision else ctl.reason,
                             probe=ctl.probe['i'] if ctl.probe else None)
                        last_log=now
                    if ctl.last_result:
                        emit(event='probe_result',**ctl.last_result)
                    if ctl.feedback_result:
                        emit(event='decrease_result',**ctl.feedback_result)
                    if args.apply and decision and not stop:
                        i,new,_=decision
                        checked_route(route)
                        write_in_progress=True
                        next_rates=list(current[1]); next_rates[i]=new
                        j=read_json(journal); j['allowed']=[list(current[1]),next_rates]; atomic_json(journal,j)
                        current=write_rate(current,i,new)
                        j['allowed']=[list(current[1])]; atomic_json(journal,j)
                        write_in_progress=False
                        ctl.applied(now,rates,decision)
                        # Keep per-target RTT filter across our own writes.
                        emit(event='applied',ids=current[0],limit_mbps=current[1],reason=decision[2])
                    if args.persist and ready and ctl.probe is None and ctl.feedback is None and (now-last_save>=60 or (args.apply and ctl.last_result and ctl.last_result['outcome']=='gain_observed') or (args.apply and ctl.feedback_result and ctl.feedback_result['outcome']=='delay_improved')):
                        atomic_json(state_dir/'state.json',{'schema':1,'saved_at':time.time(),'route':route,
                            'identity':normalized((current[0],current[2])), 'baseline':{h:list(v)[-60:] for h,v in baseline.items()},
                            'last_observed_limits_mbps':current[1], 'capacity_p90_mbps':ctl.metrics.get('observed_capacity_p90_15m'),
                            'retry_until_epoch':[time.time()+max(0,t-now) for t in ctl.blocked_until] if args.apply else [0,0]})
                        last_save=now
                except (ValueError,OSError,subprocess.SubprocessError) as exc:
                    emit(event='sample_error',mode=mode,error=str(exc))
                    if continuous and not write_in_progress:
                        checked_route(route)
                        raise  # unrelated system/shaper errors remain fatal
                    if args.apply: raise
                    ctl.reset();recent.clear()
                    last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    last_at=time.monotonic()
    except WANInterrupted as exc:
        if not continuous: raise
        if args.apply:
            j=read_json(journal); j['suspended']=True; atomic_json(journal,j)
        suspended=True
        emit(event='wan_suspended',mode=mode,error=str(exc))
    finally:
        if args.apply and not suspended:
            try:
                restored=restore_journal(journal)
                emit(event='restored',limit_mbps=restored)
            except Exception as exc:
                emit(event='restore_failed',error=str(exc),initial_mbps=initial[1])
                raise
        if lock is not None: lock.close()
        emit(event='active_finished' if args.apply else 'observe_finished', stopped=stop,
             normal_exit=sys.exc_info()[0] is None, initial_mbps=initial[1])
    return WAN_RETRY if suspended else 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except WANInterrupted as exc:
        emit(event='wan_unavailable',error=str(exc)); sys.exit(WAN_RETRY if os.environ.get('ADAPTIVE_SQM_SUPERVISED') else 1)
    except Exception as exc:
        emit(event='fatal',error=str(exc))
        sys.exit(1)

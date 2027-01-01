#!/usr/bin/env python3
"""AdaptiveSQM 1.22.0-rc13: multi-window adaptive SQM for OPNsense/FreeBSD."""
import argparse
import resource
from functools import lru_cache
import io
from itertools import chain
from operator import itemgetter
import ipaddress
import threading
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
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from sqm_controller import Controller, CapacityEvidence, TECH_MAX, NAMES, round_rate, same_rates, observable_rate_kbit

DEFAULT_TARGETS = ('1.1.1.1', '8.8.8.8', '9.9.9.9')
TARGETS = DEFAULT_TARGETS
COMMAND_COUNTS = {}
COMMAND_WALL_SECONDS = {}
NATIVE_COMMANDS = ('route','ifconfig','netstat','ping','ipfw')
COMMAND_LOCK = threading.Lock()
# RUSAGE_CHILDREN includes reaped processes only. Group overlapping
# pings once. Mixed batches cannot be attributed to an individual tool.
CHILD_KEYS=(*NATIVE_COMMANDS,'mixed')
COMMAND_CHILD_US=dict.fromkeys(CHILD_KEYS,0)
_child_active=0
_child_group=None
_child_start=0


def _children_us():
    usage=resource.getrusage(resource.RUSAGE_CHILDREN)
    return int(1e6*(usage.ru_utime+usage.ru_stime))


def _command_begin(command):
    global _child_active,_child_group,_child_start
    name=command if command in NATIVE_COMMANDS else 'mixed'
    if not _child_active:
        _child_group=name
        _child_start=_children_us()
    elif _child_group!=name:
        _child_group='mixed'
    _child_active+=1


def _command_done():
    global _child_active
    _child_active-=1
    if not _child_active:
        COMMAND_CHILD_US[_child_group]+=max(0,_children_us()-_child_start)


IFACE = 'pppoe0'
BINDING = None
BINDING_PATH = None
BINDING_TOKEN = 'legacy'
WRITER_LOCK = '/var/run/adaptive_sqm_trial.lock'
VERSION = "1.22.0-rc13"
CONTROLLER_RECOVERY_REASONS=('controller_sample_gap','controller_sample_timeout',
    'controller_sample_eof','controller_sample_io','controller_worker_sigkill','controller_transaction_expired',
    'controller_ack_timeout','controller_ack_eof','controller_ack_io')
# Advisory only; no native write or recovery authority.
LEARNED_RATE_MAX_AGE = 7 * 86400
LEARNED_RATE_CHANGED_EPOCH_MAX_AGE = 3 * 86400
INCREASE_RTT = 20.
DECREASE_RTT = 30.
SEVERE_RTT = 50.


def run(*args, timeout=2):
    command=os.path.basename(args[0])
    with COMMAND_LOCK:
        _command_begin(command)
        COMMAND_COUNTS[command]=COMMAND_COUNTS.get(command,0)+1
    started=time.monotonic()
    try:
        quiet=(args[0] in ('/sbin/ping','/usr/bin/netstat') or
               (len(args)==5 and args[:4]==('/sbin/route','-n','get','-inet')) or
               (len(args)==2 and args[0]=='/sbin/ifconfig' and args[1] in (IFACE,'-l')) or
               args in (('/sbin/ipfw','list'),('/sbin/ipfw','queue','show'),
                        ('/sbin/ipfw','sched','show')))
        return subprocess.check_output(args,text=True,timeout=timeout,
            stderr=subprocess.DEVNULL if quiet else subprocess.PIPE,
            env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'})
    finally:
        elapsed=max(0.,time.monotonic()-started)
        with COMMAND_LOCK:
            _command_done()
            if command in NATIVE_COMMANDS:
                COMMAND_WALL_SECONDS[command]=COMMAND_WALL_SECONDS.get(command,0.)+elapsed


def probe_targets(value):
    try:
        addresses=tuple(ipaddress.IPv4Address(x.strip()) for x in value.split(','))
        if len(addresses)!=3 or len(set(addresses))!=3 or any(a.is_unspecified or a.is_multicast or a.is_loopback or a.is_link_local or a.is_reserved for a in addresses):
            raise ValueError()
        return tuple(str(a) for a in addresses)
    except (ValueError,AttributeError):
        raise argparse.ArgumentTypeError('Specify exactly three distinct usable IPv4 addresses, comma-separated')


def add_measurement_arguments(parser):
    parser.add_argument('--probe-targets',type=probe_targets,default=DEFAULT_TARGETS,
                        help='three comma-separated IPv4 ICMP targets')
    parser.add_argument('--snapshot-interval',type=int,choices=range(1,6),default=1,
                        help='seconds between passive shaper snapshots; writes always reverify')


def configure_targets(targets):
    global TARGETS
    TARGETS=tuple(targets)


def parse_counter_link(text,iface=None):
    """Return one AF_LINK index and byte pair from the same observation."""
    iface=iface or IFACE
    lines=iter(text.splitlines())
    header=next(lines,None)
    if header is None:
        raise ValueError('Missing counter header')
    header=header.split()
    if header.count('Ibytes')!=1 or header.count('Obytes')!=1:
        raise ValueError('Ambiguous or missing counter header')
    rx,tx=header.index('Ibytes'),header.index('Obytes')
    required=max(rx,tx)
    match=None
    for line in lines:
        fields=line.split()
        if len(fields)<=2 or fields[0]!=iface or not fields[2].startswith('<Link#'):
            continue
        if match is not None:
            raise ValueError('Missing or ambiguous AF_LINK counters')
        link=fields[2]
        digits=link[6:-1]
        if (len(fields)<=required or not link.endswith('>') or len(digits)>10 or
                not digits.isascii() or not digits.isdecimal() or not 1<=int(digits)<2**32):
            raise ValueError('Invalid AF_LINK counters')
        incoming,outgoing=fields[rx],fields[tx]
        if (len(incoming)>20 or len(outgoing)>20 or not incoming.isascii() or
                not outgoing.isascii() or not incoming.isdecimal() or not outgoing.isdecimal()):
            raise ValueError('Invalid AF_LINK counters')
        first,second=int(incoming),int(outgoing)
        if first>=2**64 or second>=2**64:
            raise ValueError('Invalid AF_LINK counters')
        match=int(digits),(first,second)
    if match is None:
        raise ValueError('Missing or ambiguous AF_LINK counters')
    return match


def parse_counters(text, iface=None):
    return parse_counter_link(text,iface)[1]


# Match the same boundaries as (?m)(?=^\d+:\s). A literal LF lets
# the regex engine skip long flow rows. Preserve the separator on the
# preceding block, including the empty prefix before a leading header.
_FIRST_SCHEDULER=re.compile(r'\d+:\s')
_NEXT_SCHEDULER=re.compile(r'\n(?=\d+:\s)')


def _scheduler_blocks(text):
    blocks=[''] if _FIRST_SCHEDULER.match(text) else []
    start=0
    for header in _NEXT_SCHEDULER.finditer(text):
        blocks.append(text[start:header.end()])
        start=header.end()
    blocks.append(text[start:])
    return blocks


def parse_shaper(rules, queues, schedulers, iface=None, selected=None):
    return _parse_shaper(rules,queues,_scheduler_blocks(schedulers),iface,selected)


# Cache only the grammar for a bounded set of selected IDs. Always
# re-scan the fresh listing, including duplicate and overlapping rules.
@lru_cache(maxsize=8)
def _queue_pattern(iface,direction,name,selected,q):
    comment=(selected+r'\s+[^\n]+') if selected is not None else (r'[^\n]*\b'+name)
    tail=r'\s+ip from any to any '+direction+r' via '+re.escape(iface)+r'\s+//\s*'+comment
    if q is None:
        return re.compile(r'\n\d+\s+queue\s+(\d+)'+tail+r'\s*$',re.M)
    return re.compile(r'\d+\s+queue\s+'+q+tail+r'\s*')


@lru_cache(maxsize=8)
def _child_patterns(q,sid):
    return (re.compile(r'(?m)^q'+q+r'\s+.*$'),
            re.compile(r'^\d+\s+(?:queue\s+'+q+r'|pipe\s+'+str(sid)+r')\b'),
            re.compile(r'\bsched\s+'+str(sid)+r'\b'))


@lru_cache(maxsize=8)
def _queue_mapping(q):
    return re.compile(r'^q'+q+r'\s+[^\n]*\bsched\s+(\d+)\b',re.M)


@lru_cache(maxsize=8)
def _scheduler_type(sid):
    return re.compile(r'\bsched\s+'+str(sid)+r'\s+type FQ_CODEL\b')


_RATE_HEADER=re.compile(r'\d+:\s+([\d.]+)\s+([KMG])bit/s')
_RATE_UNITS={'K':.001,'M':1,'G':1000}
_FQ_SETTINGS=re.compile(r'(?m)^\s*FQ_CODEL (.+)$')
_CHILDREN=re.compile(r'(?m)^\s*Children flowsets:\s*(.+)$')
_ONLY_DIGITS=re.compile(r'^\d+$')
_CLEAN_PIPE=re.compile(r'^\d+:\s+[\d.]+\s+[KMG]bit/s\s+0 ms burst 0\s*$')
_FLOWS=re.compile(r'\d+ flows')


def _parse_shaper(rules,queues,blocks,iface,selected):
    iface = iface or IFACE
    # Literal LF lets the regex engine skip non-start bytes. Prefix once
    # to include the first line. Keep multiline whitespace semantics intact.
    anchored='\n'+rules
    # Resolve the actual active queue -> scheduler mapping, not a fixed ID.
    ids = []
    for i, (direction, name) in enumerate([('in','SQM_DOWN_QUEUE'), ('out','SQM_UP_QUEUE')]):
        matches=_queue_pattern(iface,direction,name,re.escape(selected[i]) if selected else None,None).findall(anchored)
        if len(matches) != 1:
            raise ValueError('Expected exactly one matching '+(selected[i] if selected else name)+' rule')
        q = matches[0]
        m = _queue_mapping(q).search(queues)
        if not m:
            raise ValueError('Missing queue '+q)
        ids.append(int(m[1]))
    if ids[0] == ids[1]:
        raise ValueError('Shared scheduler; refusing to estimate')
    rates = []
    for sid in ids:
        block = next((b for b in blocks if b.startswith(str(sid)+':')), '')
        m = _RATE_HEADER.match(block)
        if not m or not _scheduler_type(sid).search(block):
            raise ValueError('Missing FQ_CODEL scheduler '+str(sid))
        rates.append(float(m[1])*_RATE_UNITS[m[2]])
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


def recovery_floor_anchor(saved,route,live_rates):
    return saved['initial'] if saved is not None and saved['route']==route else live_rates


EMITTED_BYTES=0

def emit(**fields):
    global EMITTED_BYTES
    line=json.dumps({'ts': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                      **fields}, separators=(',', ':'), allow_nan=False)
    print(line,flush=True)
    EMITTED_BYTES+=len(line)+1  # ensure_ascii, LF on FreeBSD


def snapshot(queue_stats=None,*,persistent_reader=None):
    return snapshot_with_rules(queue_stats,persistent_reader=persistent_reader)[0]


def snapshot_with_rules(queue_stats=None,*,persistent_reader=None):
    """Return the verified snapshot and its exact rule listing, without reread."""
    rules,queues,sched=_snapshot_listings()
    return _verify_snapshot_text(rules,queues,sched,queue_stats,persistent_reader),rules


def _snapshot_listings():
    rules = run('/sbin/ipfw', 'list')
    queues = run('/sbin/ipfw', 'queue', 'show')
    sched = run('/sbin/ipfw', 'sched', 'show')
    return rules,queues,sched


_binding_projection=None


def _check_binding_file():
    # Keep one immutable bytes -> token projection. Each edge still opens
    # and checks the private file and compares with the current session pin.
    global _binding_projection
    if BINDING_PATH is None:
        return
    try:
        raw=_bounded_private_bytes(BINDING_PATH,16384)
        cached=_binding_projection
        if cached is not None and cached[0]==raw:
            token=cached[1]
        else:
            token=binding_token(validate_binding(_decode_private_json(raw)))
            if token==BINDING_TOKEN:
                _binding_projection=(raw,token)
    except FileNotFoundError:
        token='legacy'
    except (OSError,TypeError,KeyError,UnicodeError,RecursionError) as exc:
        raise ValueError('Invalid saved binding') from exc
    if token!=BINDING_TOKEN:
        raise RuntimeError('Saved binding changed during session; stop and inspect')


def _verify_snapshot_text(rules,queues,sched,queue_stats,persistent_reader):
    _check_binding_file()
    if BINDING is None:
        result=snapshot_from_text(rules, queues, sched, IFACE)
        if queue_stats is not None: queue_stats.extend(parse_scheduler_stats(sched,result[0]))
        return result
    # The usual route identity guard runs separately; this snapshot validates
    # the physical interface match and the persistent relationship on every read.
    selected=binding_rules(BINDING)
    live,verified=_inventory_and_snapshot(rules,queues,sched,IFACE,(IFACE,)*len(TARGETS),selected)
    result=_bound_snapshot(live,verified,selected,persistent_reader)
    if queue_stats is not None: queue_stats.extend(parse_scheduler_stats(sched,result[0]))
    return result


def _bound_snapshot(live,verified,selected,persistent_reader):
    persistent=(read_persistent if persistent_reader is None else persistent_reader)()
    plan=setup_plan(persistent,live,selected,_preview=False)
    verify_binding(BINDING,plan)
    if verified is None:
        raise ValueError('Missing verified live shaper snapshot')
    ids,rates,signatures=verified
    # Journal/cache identity includes persistent UUIDs for explicit bindings.
    return ids,rates,tuple(sig+(BINDING_TOKEN,) for sig in signatures)


def _measurement_reference(persistent_reader):
    """Keep only parsed static inventory, never raw scheduler flow dumps."""
    rules,queues,sched=_snapshot_listings()
    _check_binding_file()
    selected=binding_rules(BINDING)
    # The full listing still goes through both grammar and binding checks.
    # Return only the exact candidate lines to the native parity checker.
    shaping=[]
    inventory,verified=_inventory_and_snapshot(rules,queues,sched,IFACE,(IFACE,)*len(TARGETS),selected,
                                               _capture=shaping)
    return _bound_snapshot(inventory,verified,selected,persistent_reader),'\n'.join(shaping),(inventory,verified)


def _revalidate_measurement(reference,persistent_reader):
    """Only after fresh native rule, queue, rate and FQ-CoDel parity."""
    _check_binding_file()
    return _bound_snapshot(*reference,binding_rules(BINDING),persistent_reader)


def snapshot_from_text(rules, queues, sched, iface, selected=None):
    blocks=_scheduler_blocks(sched)
    return _snapshot_parts(rules,queues,blocks,iface,selected,_shaping_lines(rules))


def _shaping_lines(rules):
    # Both exclusive-child patterns require one of these literal keywords.
    # Skip unrelated LF spans in large sparse listings. Each keyword has
    # its own monotone cursor, including when the other never occurs.
    selected=[]
    start=0
    size=len(rules)
    if size>1024:
        queue=rules.find('queue')
        pipe=rules.find('pipe')
        for _ in range(16):
            hit=min(queue if queue>=0 else size,pipe if pipe>=0 else size)
            if hit==size:
                return selected
            begin=max(start,rules.rfind('\n',start,hit)+1)
            end=rules.find('\n',hit)
            start=end+1 if end>=0 else size
            # Keep all splitlines boundaries, duplicates and comments.
            selected.extend(line for line in rules[begin:start].splitlines()
                            if 'queue' in line or 'pipe' in line)
            if 0<=queue<start:
                queue=rules.find('queue',start)
            if 0<=pipe<start:
                pipe=rules.find('pipe',start)
    selected.extend(line for line in rules[start:].splitlines() if 'queue' in line or 'pipe' in line)
    return selected


# Match Python splitlines boundaries without copying every active flow.
_LINE_END=re.compile(r'[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]')


def _snapshot_parts(rules,queues,blocks,iface,selected,lines):
    ids, rates = _parse_shaper(rules,queues,blocks,iface,selected)
    signatures = []
    for i, sid in enumerate(ids):
        block = next(b for b in blocks
                     if b.startswith(str(sid)+':'))
        param = _FQ_SETTINGS.search(block)
        children = _CHILDREN.search(block)
        # The known OPNsense configuration has exactly one child per scheduler.
        if not param or not children or not _ONLY_DIGITS.match(children[1].strip()):
            raise ValueError('Cannot verify exclusive FQ-CoDel scheduler')
        q = children[1].strip()
        queue,rule,scheduler=_child_patterns(q,sid)
        queue_line=queue.search(queues)
        matching=[line.strip() for line in lines if rule.match(line)]
        if not queue_line or len(matching) != 1 or 'queue '+q+' ' not in matching[0]:
            raise ValueError('Shared or unexpected shaper rule')
        # Verify that the exclusive child is the exact rule selected for this
        # direction, not merely another child sharing the same scheduler.
        direction, name = [('in','SQM_DOWN_QUEUE'), ('out','SQM_UP_QUEUE')][i]
        if not _queue_pattern(iface,direction,name,re.escape(selected[i]) if selected else None,q).fullmatch(matching[0]):
            raise ValueError('Scheduler child does not match the selected rule')
        if not scheduler.search(queue_line[0]):
            raise ValueError('Scheduler child has inconsistent queue mapping')
        end=_LINE_END.search(block)
        header=block[:end.start()] if end else block
        if not _CLEAN_PIPE.match(header):
            raise ValueError('Unexpected pipe delay or burst')
        signatures.append((param[1].strip(), q, matching[0], _FLOWS.sub('<dynamic> flows', queue_line[0].strip())))
    return ids, rates, tuple(signatures)


def parse_scheduler_stats(text, ids):
    """Optional single unmasked aggregate DN_FLOW row; no raw flow data escapes."""
    blocks=_scheduler_blocks(text)
    result=[]
    for sid in ids:
        matches=[b for b in blocks if b.startswith(str(sid)+':')]
        if len(matches)!=1:
            result.append(None); continue
        block=matches[0]
        headers=list(re.finditer(r'(?m)^\s*sched\s+(\d+)\s+type\s+(\S+)\s+flags\s+(\S+)\s+(\d+)\s+buckets\s+(\d+)\s+active\s*$',block))
        if len(headers)!=1 or headers[0].groups()!=(str(sid),'FQ_CODEL','0x0','0','1'):
            result.append(None); continue
        tail=block[headers[0].end():]
        rows=[]
        valid=True
        for line in tail.splitlines():
            line=line.strip()
            if not line or line.startswith(('FQ_CODEL ','Children flowsets:','BKT Prot ')):
                continue
            # Only a single aggregate IPv4 zero-mask row; no per-flow identities.
            m=re.fullmatch(r'0\s+ip\s+0\.0\.0\.0/0\s+0\.0\.0\.0/0\s+(\d{1,20})\s+(\d{1,20})\s+(\d{1,10})\s+(\d{1,10})\s+(\d{1,10})',line)
            if not m:
                valid=False; break
            values=tuple(map(int,m.groups()))
            if any(v>=2**bits for v,bits in zip(values,(64,64,32,32,32))):
                valid=False; break
            rows.append(values)
        result.append(rows[0] if valid and len(rows)==1 else None)
    return result


class QueueTelemetry:
    """Scheduler-local gauges and deltas; unknown on resets or missing rows."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous=None
        self.current=None

    def observe(self,now,live,rows):
        previous=self.previous
        identity=normalized(live)
        self.previous=(now,identity,rows)
        values=[]
        for i,row in enumerate(rows):
            if row is None:
                values.append(None); continue
            packets,byte_count,queued,queued_bytes,drops=row
            item=dict(queued_packets=queued,queued_bytes=queued_bytes,
                      drop_delta=None,packet_delta=None,interval_seconds=None)
            if previous is not None and previous[1]==identity and 0<now-previous[0]<=7:
                old=previous[2][i]
                if old is not None and packets>=old[0] and byte_count>=old[1] and drops>=old[4]:
                    item.update(drop_delta=drops-old[4],packet_delta=packets-old[0],
                                interval_seconds=round(now-previous[0],3))
            values.append(item)
        self.current=(now,values)

    def summary(self,now,max_age):
        if self.current is None or not 0<=now-self.current[0]<=max_age:
            return {}
        return dict(age_seconds=round(now-self.current[0],3),directions=self.current[1])


def shaper_change_kind(expected, observed):
    """Classify verified snapshots, not the origin or authorization of a reload."""
    if expected[0]!=observed[0]:
        return 'scheduler_ids_changed'
    if expected[2]!=observed[2]:
        return 'scheduler_signature_changed'
    if not same_rates(expected[1],observed[1]):
        return 'scheduler_rates_changed'
    return None


def write_rate(expected, i, rate):
    if (type(rate) not in (int,float) or not 0 < rate <= TECH_MAX or
            not math.isfinite(rate) or abs(rate*1000-round(rate*1000))>1e-6 or
            not observable_rate_kbit(round(rate*1000))):
        raise ValueError('Rate outside technical safety range or native readback resolution')
    before = snapshot()
    if before[0] != expected[0] or before[2] != expected[2] or not same_rates(before[1], expected[1]):
        raise ValueError('Shaper changed externally; refusing write')
    run('/sbin/ipfw','pipe',str(before[0][i]),'config','bw',f'{round(rate*1000)}Kbit/s')
    after = snapshot()
    desired = list(before[1]); desired[i] = rate
    if after[0] != before[0] or after[2] != before[2] or not same_rates(after[1],desired):
        raise ValueError('Post-write verification failed')
    return after


def discover_interface():
    """Require one dedicated rule pair and unanimous probe routing."""
    rules = run('/sbin/ipfw', 'list')
    matches = []
    for direction, name in [('in', 'SQM_DOWN_QUEUE'), ('out', 'SQM_UP_QUEUE')]:
        pattern = (r'^\d+\s+queue\s+\d+\s+ip from any to any ' + direction
                   + r' via ([A-Za-z0-9_]{1,15})\s+//[^\n]*\b' + name + r'\s*$')
        found = re.findall(pattern, rules, re.M)
        if len(found) != 1:
            raise ValueError('WAN discovery requires exactly one ' + name + ' rule')
        matches.append(found[0])
    if matches[0] != matches[1]:
        raise ValueError('WAN discovery refused: rules use different interfaces')
    iface = matches[0]
    for target in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', target)
        found = re.findall(r'(?m)^\s*interface:\s*(\S+)\s*$', output)
        if found != [iface]:
            raise ValueError('WAN discovery refused: probe routes do not agree with shaper')
    return iface


def select_interface(requested):
    """Resolve once per session; never silently switch a live writer."""
    if BINDING is not None:
        live=collect_inventory(requested,binding_rules(BINDING))
        verify_binding(BINDING,setup_plan(read_persistent(),live,binding_rules(BINDING)))
        return live['interface']
    if requested == 'auto':
        return discover_interface()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}', requested):
        raise ValueError('Invalid interface name')
    return requested


def inventory_from_text(rules, queues, sched, requested, probe_interfaces, selected=None):
    """Describe live objects without assigning ownership or modifying IPFW.

    Candidate rules use the current controller's narrow IPv4 shape. Names
    other than the managed names require an explicit, independently verified UUID binding.
    """
    return _inventory_and_snapshot(rules, queues, sched, requested, probe_interfaces, selected)[0]


def _inventory_and_snapshot(rules, queues, sched, requested, probe_interfaces, selected=None, *, _capture=None):
    """Return a verified snapshot only from this exact native text triplet.

    Reuse the result within one observation; no cache across native reads.
    Public inventory output remains unchanged and never contains signatures.
    """
    all_rules = []
    lines=_shaping_lines(rules)
    if _capture is not None:
        if len(lines)!=2:
            raise ValueError('Additional shaping rules')
        _capture.extend(lines)
    for line in lines:
        m = re.match(r'^\s*(\d+)\s+(queue|pipe)\s+(\d+)\b', line)
        if not m:
            continue
        row = dict(rule_number=int(m[1]), target_type=m[2], target_id=int(m[3]))
        broad = re.fullmatch(
            r'\s*\d+\s+queue\s+\d+\s+ip from any to any (in|out) via ([A-Za-z0-9_]{1,15})(?:\s+//\s*(.*))?\s*', line)
        if broad:
            comment = (broad[3] or '').strip()
            uuid = re.search(r'\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b', comment)
            row.update(direction='down' if broad[1]=='in' else 'up',
                       interface=broad[2], comment=comment,
                       rule_uuid_hint=uuid[0].lower() if uuid else None)
        all_rules.append(row)
    queue_rows = []
    for m in re.finditer(r'(?m)^q(\d+)\s+[^\n]*\bsched\s+(\d+)\b', queues):
        queue_rows.append(dict(queue_id=int(m[1]), scheduler_id=int(m[2])))
    sched_rows = []
    blocks=_scheduler_blocks(sched)
    for block in blocks:
        m = re.match(r'(\d+):\s+([\d.]+)\s+([KMG])bit/s', block)
        if not m:
            continue
        kind = re.search(r'\bsched\s+'+m[1]+r'\s+type\s+(\S+)', block)
        children = _CHILDREN.search(block)
        sched_rows.append(dict(scheduler_id=int(m[1]),
            rate_mbps=float(m[2])*{'K':.001,'M':1,'G':1000}[m[3]],
            scheduler_type=kind[1] if kind else None,
            child_queue_ids=[int(x) for x in children[1].split() if x.isdecimal()] if children else []))
    route_ok = len(probe_interfaces)==len(TARGETS) and len(set(probe_interfaces))==1 and bool(probe_interfaces[0])
    iface = (probe_interfaces[0] if route_ok else None) if requested=='auto' else requested
    result = dict(schema=1, requested_interface=requested, interface=iface,
        probe_interfaces=list(probe_interfaces), rules=all_rules, queues=queue_rows,
        schedulers=sched_rows, bindings=[], state='review_required', ready=False)
    if not route_ok or iface!=probe_interfaces[0]:
        result['reason']='Probe routes are missing or disagree with requested WAN'
        return result, None
    if not all_rules and not queue_rows and not sched_rows:
        result.update(state='setup_required', reason='No live shaper objects discovered')
        return result, None
    if selected:
        # Until full rule-order analysis exists, refuse potentially overlapping
        # traffic-shaper rules. Explicit unrelated interfaces are allowed.
        if any(row.get('rule_uuid_hint') not in selected and
               (not row.get('interface') or row['interface']==iface) for row in all_rules):
            result['reason']='Other live shaping rules may overlap the selected WAN'
            return result, None
    try:
        ids, rates, signatures = _snapshot_parts(rules,queues,blocks,iface,selected,lines)
    except (ValueError, IndexError, StopIteration) as exc:
        result['reason']=str(exc)
        return result, None
    for i, signature in enumerate(signatures):
        q=int(signature[1])
        matches=[row for row in all_rules if row['target_type']=='queue' and row['target_id']==q]
        if len(matches)!=1 or not matches[0].get('direction'):
            result['reason']='Cannot map verified rule to a unique inventory row'
            result['bindings']=[]
            return result, None
        row=matches[0]
        result['bindings'].append(dict(direction=NAMES[i], rule_number=row['rule_number'],
            rule_uuid_hint=row['rule_uuid_hint'], queue_id=q, scheduler_id=ids[i],
            limit_mbps=rates[i]))
    result.update(state='ready',ready=True,reason='Selected UUID pair passed runtime checks' if selected else 'Existing named shaper passed runtime checks')
    return result, (ids, rates, signatures)


def collect_inventory(requested, selected=None):
    """Read-only live inventory for setup/GUI; never creates a shaper."""
    try:
        rules=run('/sbin/ipfw','list')
        queues=run('/sbin/ipfw','queue','show')
        sched=run('/sbin/ipfw','sched','show')
        routes=[]
        for target in TARGETS:
            try:
                output=run('/sbin/route','-n','get','-inet',target)
                found=re.findall(r'(?m)^\s*interface:\s*(\S+)\s*$',output)
                routes.append(found[0] if len(found)==1 else None)
            except (ValueError,OSError,subprocess.SubprocessError):
                routes.append(None)
        result=inventory_from_text(rules,queues,sched,requested,routes,selected)
        # Missing parsed objects is not sufficient proof of emptiness.
        # Require genuinely empty dummynet listings and no pipe/queue action,
        # including unrecognized forms, outside comments.
        result['empty_verified']=(result['state']=='setup_required' and
            not queues.strip() and not sched.strip() and not any(
                re.search(r'\b(?:pipe|queue)\b',line.split('//',1)[0])
                for line in rules.splitlines()))
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        result=dict(schema=1,ready=False,state='unavailable',reason=str(exc))
    result['version']=VERSION
    result['note']='Live inventory only; UUID hints are not verified configuration ownership. No changes made.'
    return result


def inventory(requested):
    result=collect_inventory(requested,binding_rules(BINDING) if BINDING else None)
    print(json.dumps(result,indent=2,allow_nan=False))
    return 0 if result['ready'] else 1


UUID_RE = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', re.I)
CONFIG_LIMIT = 32 * 1024 * 1024


_XML_DECLARATION=re.compile(br'<!\s*(?:DOCTYPE|ENTITY)\b',re.I)


def _unsupported_declaration(data):
    # Quickly skip documents with no markup declarations. With a sparse
    # exclamation mark (passwords, messages) avoid scanning every XML tag
    # in the regex engine. Bound the number of Python probes on dense input.
    start=0
    # Allow more single-byte scans on large sparse plugin documents.
    # Dense runs switch immediately after four nearby markers.
    for index in range(4+min(60,len(data)>>15)):
        pos=data.find(b'!',start)
        if pos<0:
            return False
        if pos and data[pos-1]==ord('<') and _XML_DECLARATION.match(data,pos-1):
            return True
        start=pos+1
        if index>=3 and start<(index+1)*1024:
            break
    return _XML_DECLARATION.search(data,start-1) is not None



def _parse_shaper_config(data):
    """Parse bounded configuration once, rejecting unsupported XML."""
    if len(data)>CONFIG_LIMIT or b'\x00' in data or _unsupported_declaration(data):
        raise ValueError('Unsupported or oversized configuration XML')
    try:
        if len(data)>=1<<20:
            # Bound parser input buffering without dropping unrelated nodes.
            with io.BytesIO(data) as stream:
                root=ET.parse(stream).getroot()
        else:
            root=ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError('Invalid configuration XML') from exc
    if root.tag!='opnsense':
        raise ValueError('Not an OPNsense configuration')
    return root


def persistent_shaper(data):
    """Project only the TrafficShaper fields needed for setup. Never export XML."""
    return _persistent_shaper_tree(_parse_shaper_config(data))


# Every shaper UUID contains this literal shape. Skip splitting large
# plugin lists unless at least one complete field could be a UUID.
_UUID_MIDDLE=re.compile(r'-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-')
_XML_SPACE=re.compile(r'\s*')

def _reference_fields(text,*,uuid_only=False,collapse_runs=False):
    # Split large plugin lists at whole field boundaries. Scan a long
    # single value once, never split a UUID or its surrounding whitespace.
    if uuid_only:
        # Locate a complete UUID by its fixed middle. Bound whitespace
        # validation to the same field. Never copy a large plugin value.
        cursor=0
        while (marker:=_UUID_MIDDLE.search(text,cursor)) is not None:
            cursor=marker.end()
            left=marker.start()-8
            right=marker.end()+12
            if left<0 or right>len(text) or not UUID_RE.fullmatch(text,left,right):
                continue
            # Check nearest non-space character on each side. Walking
            # outward avoids rescanning a long prefix of malformed fields.
            pos=left
            # Large plugin fields may contain a long indentation run.
            # Skip only complete whitespace blocks. The last partial
            # block still has to terminate at a comma or the start.
            if pos>=256 and text[pos-1].isspace():
                while pos>=256 and text[pos-256:pos].isspace():
                    pos-=256
            while pos and text[pos-1].isspace():
                pos-=1
            if pos and text[pos-1]!=',':
                continue
            end=_XML_SPACE.match(text,right).end()
            if end==len(text) or text[end]==',':
                candidate=text[left:right]
                yield candidate
                # Set projection only. Skip exact whole duplicate fields in
                # bounded blocks. Resume normal parsing at the first other
                # field, including whitespace, case changes or a partial ID.
                if collapse_runs and end-right<=16 and end<len(text):
                    # Also cover comma-space lists. Only consume identical
                    # complete fields including both padding runs and the trailing delimiter.
                    # Bounded indentation handles pretty-printed lists
                    # without copying an arbitrarily large field prefix.
                    start=end+1
                    edge=_XML_SPACE.match(text,start,start+16).end()
                    token=text[start:edge]+text[left:end+1]
                    if not text.startswith(token,end+1):
                        continue
                    # The first repeat is already verified. Avoid a 32-token
                    # allocation for short lists and isolated duplicates.
                    size=len(token)
                    cursor=start+size
                    if len(text)-start>=32*size and text.startswith(token,cursor):
                        cursor=start  # align complete groups from the first repeat
                        block=token*32
                        while text.startswith(block,cursor):
                            cursor+=len(block)
                    while text.startswith(token,cursor):
                        cursor+=size
        return
    start=0
    size=len(text)
    while start<size:
        stop=start+16384
        if stop>=size:
            stop=size
        else:
            edge=text.rfind(',',start,stop)
            if edge<0:
                edge=text.find(',',stop)
            stop=edge if edge>=0 else size
        if text.find('-',start,stop)>=0:
            for field in text[start:stop].split(','):
                if len(field)>=36:
                    yield field.strip()
        start=stop+1


_SHAPER_FIELDS=tuple((name,keys,frozenset(keys)) for name,keys in {
    'pipes': ('number','enabled','bandwidth','bandwidthMetric','scheduler','mask','delay','description','codel_enable','pie_enable'),
    'queues': ('number','enabled','pipe','mask','description','codel_enable','pie_enable'),
    'rules': ('enabled','target','interface','interface2','direction','proto','source','destination','source_not','destination_not','src_port','dst_port','iplen','dscp','sequence','description')
}.items())


def _one_config_node(parent,path,error,*,optional=False):
    # The tree has already been parsed to EOF. Two matches suffice to
    # refuse ambiguity without materialising a list of every match.
    nodes=parent.iterfind(path)
    node=next(nodes,None)
    if (node is None and not optional) or next(nodes,None) is not None:
        raise ValueError(error)
    return node


def _persistent_shaper_tree(root):
    model=_one_config_node(root,'./OPNsense/TrafficShaper',
                           'Cannot verify a unique persistent TrafficShaper model')
    result={'model_version':model.get('version'),'pipes':[],'queues':[],'rules':[]}
    seen=set()
    for plural,keys,known in _SHAPER_FIELDS:
        collection=_one_config_node(model,plural,'Duplicate TrafficShaper collection',optional=True)
        if collection is None:
            continue
        numbers=set()
        for node in collection:
            uid=node.get('uuid','').lower()
            if node.tag!=plural[:-1] or not UUID_RE.fullmatch(uid) or uid in seen:
                raise ValueError('Unexpected or duplicate shaper object identity')
            seen.add(uid)
            row={'uuid':uid}
            # One scan per XML object, preserving duplicate and nested field refusal.
            for child in node:
                if child.tag in known:
                    if child.tag in row or len(child):
                        raise ValueError('Unexpected shaper field structure')
                    row[child.tag]=(child.text or '').strip()
            for key in keys:
                row.setdefault(key,'')
            if row['enabled'] not in ('0','1'):
                raise ValueError('Unknown shaper enabled state')
            row['enabled']=row['enabled']=='1'
            if plural!='rules':
                number=row['number']
                number=int(number) if number.isdecimal() else 0
                if not 1<=number<=65535 or number in numbers:
                    raise ValueError('Invalid or duplicate shaper number')
                row['number']=number
                numbers.add(number)
            for key in ('pipe','target'):
                if key in row:
                    row[key]=row[key].lower()
            result[plural].append(row)
    targets={p['uuid'] for p in chain(result['pipes'],result['queues'])}
    # Detect other model references (e.g. PF shaping assignments); do not
    # expose the contents or path of unrelated configuration nodes.
    if not targets:
        result['external_target_references']=[]
        return result
    # Skip only the exact validated subtree. Keep both container texts
    # and all siblings, including other models with the same tag name.
    def outside():
        yield (root,)
        for branch in root:
            if branch.tag!='OPNsense':
                yield branch.iter()
            else:
                yield (branch,)
                for child in branch:
                    if child is not model:
                        yield child.iter()
    external=set()
    for node in chain.from_iterable(outside()):
        # UUIDs have hyphens and exactly 36 characters. Avoid splitting and
        # lowercasing unrelated large plugin values, certificates and blobs.
        text=node.text
        # At exactly UUID width neither trimming nor splitting can
        # produce a different 36-character candidate. Avoid allocating
        # lowercase copies for unrelated fixed-width plugin values.
        if not text or (width:=len(text))<36:
            continue
        if width==36:
            if text[8]=='-' and text[13]=='-' and text[18]=='-' and text[23]=='-':
                value=text.lower()
                if value in targets:
                    external.add(value)
                    if len(external)==len(targets):
                        break
            continue
        if '-' in text:
            if ',' not in text:
                # Single plugin values can be very large (PEM, base64,
                # log messages). Only one possible UUID follows the
                # leading whitespace. Do not copy or regex-scan the blob.
                if width<=128:
                    candidate=text.strip()
                    if (len(candidate)!=36 or candidate[8]!='-' or candidate[13]!='-' or
                            candidate[18]!='-' or candidate[23]!='-'):
                        continue
                else:
                    start=_XML_SPACE.match(text).end()
                    end=start+36
                    if (end>len(text) or text[start+8]!='-' or
                            _XML_SPACE.match(text,end).end()!=len(text)):
                        continue
                    candidate=text[start:end]
                if len(candidate)==36:
                    value=candidate.lower()
                    if value in targets:
                        external.add(value)
                        if len(external)==len(targets):
                            break
                continue
            for candidate in _reference_fields(text,uuid_only=True,collapse_runs=True):
                if len(candidate)==36:
                    value=candidate.lower()
                    if value in targets:
                        external.add(value)
                        if len(external)==len(targets):
                            # All targets were found. Parsing and validation
                            # already consumed the complete XML document.
                            result['external_target_references']=sorted(external)
                            return result
    result['external_target_references']=sorted(external)
    return result


def runtime_shaper_scope(data,binding):
    """Project the configured bound objects and their exclusive relationships.

    Unrelated plugin XML, revision metadata, other independent shapers and
    unrelated user settings are not part of the runtime fingerprint. All
    fields of the selected objects (including unknown fields), model metadata
    and references to their pipe/queue UUIDs remain protected. The full
    validated projection is returned for fresh live binding checks.
    """
    return runtime_shaper_scope_tree(_parse_shaper_config(data),binding)


def runtime_shaper_scope_tree(root,binding):
    """Trusted parsed config only; callers must perform bounded XML validation.

    The isolated identity adapter shares one local parse with its reserved-ID
    check. Never accept a worker-supplied tree or use an unverified snapshot.
    """
    if root.tag!='opnsense':
        raise ValueError('Not an OPNsense configuration')
    persistent=_persistent_shaper_tree(root)
    wrapper=_one_config_node(root,'OPNsense','Ambiguous persistent shaper scope')
    model=wrapper.find('TrafficShaper')
    if model is None:
        raise ValueError('Missing persistent shaper scope')
    binding=validate_binding(binding)
    def shape(node):
        # Ignore indentation-only text between children, not leaf values or
        # meaningful mixed text. Attribute ordering has no XML semantics.
        text=node.text or ''
        if len(node) and not text.strip():
            text=''
        return [node.tag,sorted(node.attrib.items()),text,
                [[shape(c),c.tail if c.tail and c.tail.strip() else ''] for c in node]]
    selected={}
    targets=set()
    for plural,key in (('pipes','pipe_uuid'),('queues','queue_uuid'),('rules','rule_uuid')):
        ids={p[key] for p in binding['pairs']}
        if len(ids)!=2:
            raise ValueError('Shared scoped shaper object')
        collection=model.find(plural)
        if collection is None:
            raise ValueError('Missing scoped shaper collection')
        nodes={uid:n for n in collection if (uid:=n.get('uuid','').lower()) in ids}
        if not ids<=nodes.keys():
            raise ValueError('Missing scoped shaper object')
        selected[plural]=[sorted(collection.attrib.items()),
                          collection.text if collection.text and collection.text.strip() else '',
                          [shape(nodes[uid]) for uid in sorted(ids)]]
        if plural!='rules':
            targets.update(ids)
    references={
        'queues': sorted((q['uuid'],q['pipe']) for q in persistent['queues'] if q['pipe'] in targets),
        'rules': sorted((r['uuid'],r['target']) for r in persistent['rules'] if r['target'] in targets),
        'external': sorted(targets.intersection(persistent['external_target_references'])),
    }
    payload=[sorted(model.attrib.items()),model.text if model.text and model.text.strip() else '',
             [shape(c) for c in model if c.tag not in ('pipes','queues','rules')],
             selected,references]
    digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),
                                     ensure_ascii=True).encode('ascii')).hexdigest()
    return digest,persistent


def setup_plan(persistent, live, selected=None, *, _preview=True):
    """Preview only. No ownership, writes, service changes or guessed rates."""
    result=dict(schema=1,version=VERSION,state='review_required',ready=False,
                interface=live.get('interface'),persistent_counts={k:len(persistent[k]) for k in ('pipes','queues','rules')},
                bindings=[],proposed_action='none')
    # Provide the GUI with selectable persistent rule UUIDs only; these
    # suggestions are not a compatibility verdict or an ownership claim.
    if _preview:
        result['candidates']=[dict(rule_uuid=r['uuid'],direction=r['direction'],
            logical_interface=r['interface'],description=r['description'])
            for r in persistent['rules'] if r['enabled'] and r['direction'] in ('in','out')]
    if _preview and selected:
        result['selection']={'down_rule_uuid':selected[0],'up_rule_uuid':selected[1]}
    if not any(result['persistent_counts'].values()):
        if not selected and live.get('state')=='setup_required' and not persistent['external_target_references']:
            result.update(state='setup_required',proposed_action='create_dedicated_pair',
                          required_inputs=['safe_initial_download_mbps','safe_initial_upload_mbps'],
                          proposed_counts={'pipes':2,'queues':2,'rules':2},
                          reason='Persistent model and live inventory are empty; operator confirmation required')
        else:
            result['reason']='Empty persistent model does not match a verified empty live shaper'
        return result
    if not live.get('ready'):
        result['reason']='Persistent configuration exists but live shaper is not ready'
        return result
    pipes={p['uuid']:p for p in persistent['pipes']}
    queues={q['uuid']:q for q in persistent['queues']}
    rules={r['uuid']:r for r in persistent['rules']}
    external=set(persistent['external_target_references'])
    used=set()
    bindings=[]
    def reject(message):
        result['reason']=message
        return result
    if len(live.get('bindings',[]))!=2:
        return reject('Expected exactly two verified live bindings')
    for direction in ('down','up'):
        found=[b for b in live['bindings'] if b.get('direction')==direction]
        if len(found)!=1:
            return reject('Ambiguous live direction')
        b=found[0]
        if selected and b.get('rule_uuid_hint')!=selected[0 if direction=='down' else 1]:
            return reject('Verified runtime UUID differs from the explicit selection')
        rule=rules.get(b.get('rule_uuid_hint'))
        queue=queues.get(rule['target']) if rule else None
        pipe=pipes.get(queue['pipe']) if queue else None
        if not rule or not queue or not pipe or not all(x['enabled'] for x in (rule,queue,pipe)):
            return reject('Missing or disabled persistent rule/queue/pipe relationship')
        if len({rule['uuid'],queue['uuid'],pipe['uuid']} & used):
            return reject('Shared persistent shaper object')
        if queue['number']!=b['queue_id'] or pipe['number']!=b['scheduler_id']:
            return reject('Persistent numbers do not match verified runtime IDs')
        if pipe['scheduler']!='fq_codel' or any(x['mask']!='none' for x in (pipe,queue)) or pipe['delay'] not in ('','0'):
            return reject('Persistent scheduler, mask or delay is incompatible')
        if any(x[k] not in ('','0') for x in (pipe,queue) for k in ('codel_enable','pie_enable')):
            return reject('Additional queue management is enabled')
        if rule['direction']!=('in' if direction=='down' else 'out') or rule['proto']!='ip' or not rule['interface'] or rule['interface2']:
            return reject('Persistent rule direction, protocol or interface is incompatible')
        if any(rule[k]!='any' for k in ('source','destination','src_port','dst_port')) or any(rule[k] not in ('','0') for k in ('source_not','destination_not')) or rule['iplen'] or rule['dscp']:
            return reject('Persistent rule is not an unrestricted match')
        rows=[r for r in live['rules'] if r.get('rule_uuid_hint')==rule['uuid']]
        if len(rows)!=1 or not rows[0].get('comment','').startswith(rule['uuid']+' '+rule['interface']+': '):
            return reject('Cannot corroborate persistent logical interface from live rule comment')
        if rows[0].get('interface')!=live.get('interface') or rows[0].get('direction')!=direction:
            return reject('Live WAN/direction does not match verified binding')
        # Conservative: even disabled additional references block adoption.
        if sum(q['pipe']==pipe['uuid'] for q in queues.values())!=1 or sum(r['target'] in (queue['uuid'],pipe['uuid']) for r in rules.values())!=1:
            return reject('Persistent pipe or queue has additional references')
        if {queue['uuid'],pipe['uuid']} & external:
            return reject('Shaper is referenced outside TrafficShaper model')
        used.update((rule['uuid'],queue['uuid'],pipe['uuid']))
        bindings.append(dict(direction=direction,rule_uuid=rule['uuid'],queue_uuid=queue['uuid'],pipe_uuid=pipe['uuid'],
                             logical_interface=rule['interface'],rule_number=b['rule_number'],queue_id=b['queue_id'],scheduler_id=b['scheduler_id'],limit_mbps=b['limit_mbps']))
    if bindings[0]['logical_interface']!=bindings[1]['logical_interface']:
        return reject('Persistent WAN interfaces disagree')
    result.update(state='ready',ready=True,proposed_action='reuse_existing_pair',bindings=bindings,
                  reason='Persistent UUID relationships corroborated by live inventory; not an ownership claim')
    return result


def read_persistent(config_path='/conf/config.xml'):
    return persistent_shaper(config_bytes(config_path))


def creation_context(data, logical, physical):
    """Conservative blank-firewall check. No raw config is returned."""
    _check_creation_tree(_parse_shaper_config(data),logical,physical)
    return hashlib.sha256(data).hexdigest()


def _check_creation_tree(root,logical,physical):
    if not re.fullmatch(r'[A-Za-z0-9_]{1,32}',logical) or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',physical):
        raise ValueError('Invalid interface identity')
    model=_one_config_node(root,'./OPNsense/TrafficShaper','Ambiguous persistent shaper model',optional=True)
    if model is not None:
        if model.get('version')!='1.0.3':
            raise ValueError('Unverified TrafficShaper model version')
        persistent=_persistent_shaper_tree(root)
        if any(persistent[k] for k in ('pipes','queues','rules')) or persistent['external_target_references']:
            raise ValueError('Persistent shaper is not empty; refusing creation')
        if any(child.tag not in ('pipes','queues','rules') for child in model):
            raise ValueError('Unrecognized shaper model fields')
    # Legacy shaper objects or PF shaping references are never silently adopted.
    for node in root.iter():
        if node.tag in ('shaper','shaper1','shaper2','dnpipe','dnqueue','dummynet','trafficshaper'):
            if len(node) or (node.text or '').strip().lower() not in ('','0','none'):
                raise ValueError('Existing legacy or firewall shaping configuration')
    interfaces=_one_config_node(root,'interfaces','Cannot verify configured interfaces')
    error='Logical interface does not directly match enabled runtime WAN'
    # logical is restricted to ASCII letters, digits and underscore above.
    wan=_one_config_node(interfaces,logical,error)
    for field,expected in (('enable','1'),('if',physical)):
        value=_one_config_node(wan,field,error)
        if len(value) or value.text!=expected:
            raise ValueError(error)
    # A second interface may contain more than one assignment. Checking
    # only its first field could hide a second claim on the selected WAN.
    for other in interfaces:
        if other is not wan and any((v.text or '').strip()==physical for v in other.iterfind('if')):
            raise ValueError('Runtime WAN has ambiguous logical interface mapping')


def creation_rate(value):
    if (type(value) not in (int,float) or not .001<=value<=TECH_MAX or
            not math.isfinite(value) or abs(value*1000-round(value*1000))>1e-6 or
            not observable_rate_kbit(round(value*1000))):
        raise ValueError('Supply both initial rates in Mbps (0.001–2000; whole Mbps at or above 1000)')
    return round(value*1000)


def creation_plan(data, live, logical, down, up):
    """Build an exact disabled-object plan for the native model helper."""
    rates=(creation_rate(down),creation_rate(up))
    iface=live.get('interface')
    if live.get('empty_verified') is not True or live.get('state')!='setup_required' or not isinstance(iface,str):
        raise ValueError('Live shaper is not verifiably empty; refusing creation')
    digest=creation_context(data,logical,iface)
    spec=dict(schema=1,config_sha256=digest,logical_interface=logical,
              runtime_interface=iface,down_kbit=rates[0],up_kbit=rates[1])
    objects=[]
    for i,direction in enumerate(NAMES):
        prefix='SQM_'+direction.upper()
        objects.extend([
            dict(kind='pipe',direction=direction,fields=dict(enabled='0',bandwidth=str(rates[i]),bandwidthMetric='Kbit',scheduler='fq_codel',mask='none',codel_enable='0',pie_enable='0',codel_target='5',codel_interval='100',codel_ecn_enable='1',fqcodel_limit='1024',fqcodel_flows='1024',description=prefix+'_PIPE',origin='AdaptiveSQM')),
            dict(kind='queue',direction=direction,fields=dict(enabled='0',pipe='@'+direction+'_pipe',weight='100',mask='none',codel_enable='0',pie_enable='0',description=prefix+'_QUEUE',origin='AdaptiveSQM')),
            dict(kind='rule',direction=direction,fields=dict(enabled='0',target='@'+direction+'_queue',interface=logical,direction='in' if i==0 else 'out',proto='ip',source='any',destination='any',src_port='any',dst_port='any',sequence=str(i+1),description=prefix+'_RULE',origin='AdaptiveSQM'))
        ])
    token=hashlib.sha256(json.dumps({'spec':spec,'objects':objects},sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return dict(schema=1,version=VERSION,state='creation_preview',ready=False,proposed_action='stage_disabled_pair',
                spec=spec,objects=objects,confirmation_token=token,requires_manual_activation=True,
                note='Disabled objects only. No shaper reload, no service start. Native model assigns IDs and validates before saving.')


def config_bytes(config_path='/conf/config.xml'):
    """Read a coherent vendor-locked snapshot, including on write/recovery paths.

    Do not block on a vendor writer while holding a lifecycle lock. Retry
    only short read contention or replacement, and never use old data.
    """
    for attempt,delay in enumerate((.05,.10,.20,None)):
        try:
            fd=os.open(config_path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
                    raise ValueError('Unsafe configuration file')
                fcntl.flock(stream.fileno(),fcntl.LOCK_SH|fcntl.LOCK_NB)
                before=os.fstat(stream.fileno())
                if before.st_nlink!=1 or not os.path.samestat(before,os.lstat(config_path)):
                    raise BlockingIOError('Configuration source changed')
                if before.st_size>CONFIG_LIMIT:
                    raise ValueError('Unsupported or oversized configuration XML')
                data=stream.read(before.st_size+1)
                after=os.fstat(stream.fileno())
                if (len(data)!=before.st_size or
                        (before.st_size,before.st_mtime_ns,before.st_ctime_ns,before.st_mode,
                         before.st_uid,before.st_gid,before.st_nlink)!=
                        (after.st_size,after.st_mtime_ns,after.st_ctime_ns,after.st_mode,
                         after.st_uid,after.st_gid,after.st_nlink) or
                        not os.path.samestat(after,os.lstat(config_path))):
                    raise BlockingIOError('Configuration source changed')
                return data
        except (BlockingIOError,FileNotFoundError):
            if delay is None:
                raise ValueError('Configuration read contention exhausted') from None
            time.sleep(delay)



def staged_identity(data, binding, enabled):
    """Fingerprint complete native model, ignoring only enabled flags."""
    return _staged_projection(_parse_shaper_config(data),binding,enabled)[0]


def _staged_projection(root,binding,enabled):
    # Private tree only. Normalization below changes the XML enabled fields.
    # Return the original parsed settings for independent live verification.
    persistent=_persistent_shaper_tree(root)
    if persistent['model_version']!='1.0.3' or persistent['external_target_references']:
        raise ValueError('Unsupported model or external shaper references')
    model=root.find('./OPNsense/TrafficShaper')
    if any(c.tag not in ('pipes','queues','rules') for c in model):
        raise ValueError('Unknown shaper model field')
    for plural,key in [('pipes','pipe_uuid'),('queues','queue_uuid'),('rules','rule_uuid')]:
        expected={p[key] for p in binding['pairs']}
        rows=persistent[plural]
        if len(rows)!=2 or {x['uuid'] for x in rows}!=expected or any(x['enabled']!=enabled for x in rows):
            raise ValueError('Staged objects changed or unexpected objects present')
        for node in model.findall(plural+'/'+plural[:-1]):
            node.find('enabled').text='0'
    for pair in binding['pairs']:
        q=next(x for x in persistent['queues'] if x['uuid']==pair['queue_uuid'])
        r=next(x for x in persistent['rules'] if x['uuid']==pair['rule_uuid'])
        if q['pipe']!=pair['pipe_uuid'] or r['target']!=pair['queue_uuid'] or r['interface']!=pair['logical_interface']:
            raise ValueError('Staged relationships changed')
    return hashlib.sha256(ET.canonicalize(ET.tostring(model,encoding='unicode'),strip_text=True).encode()).hexdigest(),persistent


def read_creation_plan(requested, logical, down, up, config_path='/conf/config.xml'):
    data=config_bytes(config_path)
    return creation_plan(data,collect_inventory(requested),logical,down,up)


def stage_creation(requested,state_dir,logical,down,up,confirm):
    """Root-only, explicit native model staging. Never activate or reload."""
    if os.geteuid()!=0:
        raise ValueError('Shaper staging requires root')
    if Path(state_dir)!=Path('/var/db/adaptive_sqm'):
        raise ValueError('Shaper staging requires the default service state directory')
    state=private_dir(state_dir)
    with open_lock(state/'supervisor.lock') as supervisor_lock, open_lock(WRITER_LOCK) as writer_lock:
        try:
            fcntl.flock(supervisor_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(writer_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Stop AdaptiveSQM and foreground trials before staging') from exc
        if any((state/name).exists() or (state/name).is_symlink() for name in ('recovery.json','upgrade-pending.json','reload-pending.json','install-resume.json')) or load_binding(state/'binding.json') is not None:
            raise RuntimeError('Resolve existing recovery journal, installer transaction or binding before staging')
        receipt=state/'setup-receipt.json'
        if receipt.exists() or receipt.is_symlink():
            raise RuntimeError('Previous setup receipt exists; inspect configuration before any retry')
        plan=read_creation_plan(requested,logical,down,up)
        if not confirm or confirm!=plan['confirmation_token']:
            raise ValueError('Preview changed or confirmation token missing; generate a fresh creation plan')
        helper=Path(__file__).resolve().with_name('stage_shaper.php')
        if not helper.is_file():
            raise RuntimeError('Native staging helper missing')
        atomic_json(receipt,dict(schema=1,state='pending',spec=plan['spec'],confirmation_token=confirm))
        try:
            process=subprocess.run(['/usr/local/bin/php',str(helper)],input=json.dumps(plan['spec']),
                                   text=True,capture_output=True,timeout=60,check=False)
            if process.returncode!=0:
                raise RuntimeError('Native staging refused or failed; inspect setup receipt and GUI')
            result=json.loads(process.stdout)
            if result.get('status')!='staged':
                raise ValueError('Unexpected native staging result')
            binding=validate_binding(result['binding'])
            persistent=read_persistent()
            for pair in binding['pairs']:
                for plural,key in [('pipes','pipe_uuid'),('queues','queue_uuid'),('rules','rule_uuid')]:
                    rows=[x for x in persistent[plural] if x['uuid']==pair[key]]
                    if len(rows)!=1 or rows[0]['enabled']:
                        raise ValueError('Staged object missing or unexpectedly enabled')
                q=next(x for x in persistent['queues'] if x['uuid']==pair['queue_uuid'])
                r=next(x for x in persistent['rules'] if x['uuid']==pair['rule_uuid'])
                if q['pipe']!=pair['pipe_uuid'] or r['target']!=pair['queue_uuid'] or r['interface']!=logical:
                    raise ValueError('Staged relationship mismatch')
            fingerprint=staged_identity(config_bytes(),binding,False)
            atomic_json(receipt,dict(schema=1,state='staged',spec=plan['spec'],binding=binding,model_sha256=fingerprint))
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError) as exc:
            # Keep the pending record. A timeout or invalid response does not
            # establish that no persistent change occurred. Never retry blindly.
            raise RuntimeError('Staging outcome uncertain or refused; inspect GUI and setup-receipt.json; no automatic retry or rollback') from exc
        emit(event='shaper_staged',binding=binding,enabled=False,service_started=False,applied=False)
        return 0


def read_setup_receipt(state):
    path=Path(state)/'setup-receipt.json'
    if not path.exists() and not path.is_symlink():
        return None
    r=bounded_private_json(path,16384)
    if not isinstance(r,dict) or type(r.get('schema')) is not int or r['schema']!=1 or r.get('state') not in ('pending','staged','activating','enabled_pending_apply','finalized','rollback_required','rolled_back'):
        raise ValueError('Invalid setup receipt')
    return r


RELOAD_RECEIPT='reload-pending.json'


def reload_pending(state):
    path=Path(state)/RELOAD_RECEIPT
    return path.exists() or path.is_symlink()


def validate_promotion_receipt(row):
    fields={'schema','kind','binding','before_kbit','after_kbit','before_scope','after_scope',
            'route','signature','interface','rc_revision','review_token'}
    if (type(row) is not dict or set(row)!=fields or type(row['schema']) is not int or
            row['schema']!=1 or row['kind']!='operating_promotion' or
            any(type(row[k]) is not str or not re.fullmatch(r'[0-9a-f]{64}',row[k])
                for k in ('before_scope','after_scope','route','signature','rc_revision','review_token')) or
            type(row['interface']) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',row['interface'])):
        raise ValueError('invalid_promotion_receipt')
    validate_binding(row['binding'])
    for key in ('before_kbit','after_kbit'):
        value=row[key]
        if (type(value) is not list or len(value)!=2 or
                any(not observable_rate_kbit(v) for v in value)):
            raise ValueError('invalid_promotion_receipt')
    if row['before_kbit']==row['after_kbit'] or row['before_scope']==row['after_scope']:
        raise ValueError('invalid_promotion_receipt')
    return row


STOP_RESULTS={
    'php_root':'PHP CLI root check failed before saving. Check POSIX or proc_open and /usr/bin/id.',
    'verified':'Saved and verified both live limits.',
    'manual':'Saved. Review pending Apply and verify before starting.',
    'cooldown':'Skipped. Daily attempt budget used.',
    'unstable':'Skipped. Need 15 stable minutes.',
    'small':'Skipped. Change below 3%.',
    'unchanged':'Skipped. No eligible change.',
    'session':'Skipped. Clean stop not verified.',
    'timeout':'Timed out. Check pending state before any retry.',
    'refused':'Save not confirmed. Inspect configuration and pending state.',
    'uncertain':'Save outcome uncertain. Check pending state before any retry.',
    'readback':'Apply not verified. Inspect live limits and pending state.',
    **{'step_'+str(i):'Apply interrupted at '+name+'. Inspect pending state.'
       for i,name in enumerate(('Shaper template','IPFW template','Shaper reload','IPFW reload'))}
}


def stop_history_progress(history,pid,target,stamp):
    """Count only the newest contiguous suffix of complete stable windows."""
    newest=previous=None
    count=0
    for row in reversed(history[-16:]):
        at=row.get('updated_at')
        agg=row.get('aggregate')
        if (row.get('version')!=VERSION or type(row.get('supervisor_pid')) is not int or
                row['supervisor_pid']!=pid or row.get('mode')!='apply_service' or
                row.get('baseline_ready') is not True or row.get('probe_quorum') is not True or
                row.get('limit_mbps')!=target or type(at) not in (int,float) or
                not 0<=stamp-at<=1200 or
                (previous is not None and not 55<=previous-at<=75) or
                type(agg) is not dict or agg.get('limit_min_mbps')!=target or
                agg.get('limit_max_mbps')!=target or type(agg.get('samples')) is not int or
                not 40<=agg['samples']<=80):
            break
        if newest is None:
            if stamp-at>90:
                break
            newest=at
        previous=at
        count+=1
    span=newest-previous if count else 0
    return dict(windows=count,span_seconds=int(span),stable=count==16 and span>=900)


def stop_progress(state,now):
    """Advisory only. Never authorize a write from a history or state file."""
    state=Path(state)
    try:
        status=bounded_private_json(state/'status.json',16384)
        pid=status.get('supervisor_pid')
        session=status.get('runtime_session')
        if (status.get('phase')!='running' or status.get('version')!=VERSION or
                status.get('runtime')!='isolated' or status.get('mode')!='active' or
                type(pid) is not int or pid<=1 or not re.fullmatch('[a-f0-9]{64}',session) or
                type(status.get('updated_at')) not in (int,float) or
                not 0<=now-status['updated_at']<=30):
            return None
        journal=bounded_private_json(state/'recovery.json',65536)
        initial=journal['initial']
        if (type(initial) is not list or len(initial)!=2 or
                any(type(v) not in (int,float) or not 0<v<=TECH_MAX for v in initial)):
            return None
        before=[creation_rate(v) for v in initial]
        after=before.copy()
        try:
            checkpoint=bounded_private_json(state/'operating-rates.json',4096)
        except FileNotFoundError:
            return dict(reason='checkpoint_missing')
        if (type(checkpoint['schema']) is not int or checkpoint['schema']!=1 or
                not re.fullmatch('[a-f0-9]{64}',checkpoint['scope']) or
                type(checkpoint['entries']) is not list or len(checkpoint['entries'])!=2):
            return None
        for i,entry in enumerate(checkpoint['entries']):
            if entry is None:
                continue
            rate=entry['rate_kbit']
            at=entry['confirmed_at']
            if (type(rate) is not int or not observable_rate_kbit(rate) or
                    type(at) not in (int,float) or not 0<=at<=now):
                return None
            if now-at<=LEARNED_RATE_MAX_AGE:
                after[i]=rate
        target=[v/1000 for v in after]
        cooldown=0
        try:
            last=bounded_private_json(state/'last-operating-attempt.json',1024)
        except FileNotFoundError:
            pass
        else:
            if (set(last)!={'session','attempted_at'} or
                    not re.fullmatch('[a-f0-9]{64}',last['session']) or
                    type(last['attempted_at']) not in (int,float) or not 0<=last['attempted_at']<=now):
                return None
            cooldown=max(0,math.ceil(last['attempted_at']+86400-now))
            if last['session']==session:
                return dict(reason='already_attempted')
        progress=stop_history_progress(read_history(state,16),pid,target,now)
        changed=any(abs(x-y)*100>=3*x for x,y in zip(before,after))
        reason=('pending' if reload_pending(state) else
                'unsettled' if 'unconfirmed_increase' in journal or journal.get('allowed')!=[target] else
                'cooldown' if cooldown else 'small' if not changed else
                'stability' if not progress['stable'] else 'check_on_stop')
        return dict(progress,reason=reason,initial_mbps=initial,target_mbps=target,
                    cooldown_seconds=cooldown,threshold_met=changed)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        return None


def stop_result_projection(state,now):
    """Display only, independent of the authoritative reload receipt."""
    try:
        row=bounded_private_json(Path(state)/'last-stop-save.json',512)
        if (type(row) is not dict or set(row)!={'schema','at','code'} or
                type(row['schema']) is not int or row['schema']!=1 or
                type(row['at']) is not int or not 0<row['at']<=now or
                type(row['code']) is not str or row['code'] not in STOP_RESULTS):
            return None
        return dict(code=row['code'],age_seconds=int(now-row['at']),message=STOP_RESULTS[row['code']])
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return None


def promotion_handoff_projection(state):
    """Receipt-only public hint; never authorize save, completion or startup."""
    path=Path(state)/RELOAD_RECEIPT
    try:
        row=bounded_private_json(path,16384)
        if row.get('kind')!='operating_promotion':
            return None
        row=validate_promotion_receipt(row)
        return dict(state='verification_required',before_mbps=[v/1000 for v in row['before_kbit']],
                    target_mbps=[v/1000 for v in row['after_kbit']],
                    note='Stored promotion handoff only; current configuration and live rates not verified.')
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        return None


def require_no_reload(state, *, expected=None):
    if expected is not None:
        # Only the stopped promotion owner may continue with its exact receipt.
        if bounded_private_json(Path(state)/RELOAD_RECEIPT,16384)!=validate_promotion_receipt(expected):
            raise RuntimeError('Shaper reload handoff changed')
        return
    if reload_pending(state):
        raise RuntimeError('Shaper reload handoff pending; verify before starting or modifying setup')


def configured_binding_rates(persistent,binding):
    """Exact recovery anchor for the explicitly bound pipes, in kbit/s.

    The caller must independently validate the live rule/queue/scheduler
    relationships and pin this configuration scope. Unrelated independent
    shaping objects are not grounds to reject the selected pair.
    """
    binding=validate_binding(binding)
    rates=[]
    for pair in binding['pairs']:
        matches=[p for p in persistent['pipes'] if p['uuid']==pair['pipe_uuid']]
        if len(matches)!=1 or not matches[0]['enabled']:
            raise ValueError('Configured recovery pipe missing or disabled')
        pipe=matches[0]
        units={'Kbit':.001,'Mbit':1.,'Gbit':1000.}
        unit=units.get(pipe['bandwidthMetric'])
        if unit is None:
            raise ValueError('Unsupported configured rate unit')
        try:
            value=float(pipe['bandwidth'])*unit
        except (TypeError,ValueError,OverflowError) as exc:
            raise ValueError('Invalid configured rate') from exc
        rates.append(creation_rate(value))
    return tuple(rates)


def reload_evidence(data,live,binding,route,*,authorized_live_rates=None):
    """Exclusive pair; default requires live == persistent.

    The isolated WAN handoff may supply a previously verified settled live
    pair, independently of the persistent recovery target. No write authority.
    """
    if authorized_live_rates is not None:
        if (binding is None or type(authorized_live_rates) is not tuple or
                len(authorized_live_rates)!=2):
            raise ValueError('Invalid authorized live pair')
        authorized_live_rates=tuple(creation_rate(v) for v in authorized_live_rates)
    persistent=persistent_shaper(data)
    if (persistent['model_version']!='1.0.3' or persistent['external_target_references'] or
            any(len(persistent[k])!=2 for k in ('pipes','queues','rules'))):
        raise ValueError('Reload handoff requires an exclusive supported shaper model')
    selected=binding_rules(binding) if binding else None
    plan=setup_plan(persistent,live,selected)
    verified=binding_from_plan(plan)
    if binding is not None and verified!=binding:
        raise ValueError('Saved binding changed')
    if (len(live.get('rules',[]))!=2 or len(live.get('queues',[]))!=2 or
            len(live.get('schedulers',[]))!=2):
        raise ValueError('Reload handoff requires exclusive live shaping objects')
    rates=[]
    for i,(pair,row) in enumerate(zip(verified['pairs'],plan['bindings'])):
        pipe=next(p for p in persistent['pipes'] if p['uuid']==pair['pipe_uuid'])
        if pipe['bandwidthMetric'] not in ('Kbit','Mbit','Gbit'):
            raise ValueError('Unsupported configured rate unit')
        try:
            expected=float(pipe['bandwidth'])*{'Kbit':.001,'Mbit':1.,'Gbit':1000.}[pipe['bandwidthMetric']]
        except (ValueError,OverflowError) as exc:
            raise ValueError('Invalid configured rate') from exc
        if not math.isfinite(expected) or not .001<=expected<=TECH_MAX:
            raise ValueError('Invalid configured rate')
        if authorized_live_rates is None:
            if not same_rates((expected,),(row['limit_mbps'],)):
                raise ValueError('Live rate differs from persistent rate; stop and restore first')
        elif creation_rate(row['limit_mbps'])!=authorized_live_rates[i]:
            raise ValueError('Live rate differs from authorized settled pair')
        rates.append(expected)
    return dict(schema=1,config_sha256=hashlib.sha256(data).hexdigest(),
                binding=verified,binding_token=binding_token(binding),
                interface=live['interface'],route=route,probe_targets=list(TARGETS),
                rates_mbps=rates)


def reload_lifecycle(requested,state_dir,action):
    """Root-only stopped handoff for a manually applied, unchanged shaper.
    Does not execute a global reload or prove that a reload took place.
    """
    global IFACE
    if os.geteuid()!=0 or Path(state_dir)!=Path('/var/db/adaptive_sqm'):
        raise ValueError('Reload handoff requires root and default state directory')
    state=private_dir(state_dir)
    path=state/RELOAD_RECEIPT
    with open_lock(state/'management.lock') as ml, open_lock(state/'supervisor.lock') as sl, open_lock(WRITER_LOCK) as wl:
        for lock in (ml,sl,wl):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if any((state/name).exists() or (state/name).is_symlink() for name in ('recovery.json','upgrade-pending.json')):
            raise RuntimeError('Resolve recovery or installer transaction before reload')
        require_setup_finalized(state)
        if action=='begin':
            require_no_reload(state)
            saved=None
        elif action=='finish':
            saved=bounded_private_json(path,16384)
        else:
            raise ValueError('Unknown reload operation')
        configure_binding(state)
        binding=BINDING
        selected=binding_rules(binding) if binding else None
        data=config_bytes()
        live=collect_inventory(requested,selected)
        IFACE=live.get('interface')
        if not isinstance(IFACE,str) or not live.get('ready'):
            raise ValueError('Cannot verify live WAN/shaper before reload handoff')
        route=route_identity()
        evidence=reload_evidence(data,live,binding,route)
        first=snapshot()
        if not same_rates(first[1],evidence['rates_mbps']):
            raise ValueError('Live snapshot differs from configured rates')
        evidence['live_identity']=normalized((first[0],first[2]))
        # Recheck route, live pair and full persistent bytes before the receipt
        # changes. No live rate is written or cached for replay.
        verify_online(route)
        confirmed=reload_evidence(config_bytes(),collect_inventory(requested,selected),binding,route_identity())
        second=snapshot()
        confirmed['live_identity']=normalized((second[0],second[2]))
        if (evidence!=confirmed or not same_rates(second[1],evidence['rates_mbps']) or
                config_bytes()!=data or route_identity()!=route or load_binding(state/'binding.json')!=binding):
            raise ValueError('Shaper, binding or WAN changed during reload verification')
        if action=='begin':
            atomic_json(path,evidence)
        else:
            if saved!=evidence:
                raise ValueError('Reload differs from verified handoff; review required')
            path.unlink()
            fd=os.open(state,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try: os.fsync(fd)
            finally: os.close(fd)
        emit(event='reload_handoff_'+action,service_started=False,limit_mbps=evidence['rates_mbps'])
    return 0


def require_setup_finalized(state):
    receipt=read_setup_receipt(state)
    if receipt is not None:
        if receipt['state']!='finalized' or load_binding(Path(state)/'binding.json')!=validate_binding(receipt['binding']):
            raise RuntimeError('Setup not finalized; inspect --setup-status before active use')


def activation_preview(receipt,data,live):
    if not receipt or receipt.get('state')!='staged':
        raise ValueError('A completed staging receipt is required')
    binding=validate_binding(receipt['binding'])
    root=_parse_shaper_config(data)
    if _staged_projection(root,binding,False)[0]!=receipt.get('model_sha256'):
        raise ValueError('Staged model changed or receipt predates fingerprint; review manually')
    if not live.get('empty_verified') or live.get('interface')!=receipt['spec']['runtime_interface']:
        raise ValueError('Live shaper or WAN changed since staging')
    parent=root.find('./OPNsense')
    parent.remove(parent.find('TrafficShaper'))
    _check_creation_tree(root,receipt['spec']['logical_interface'],live['interface'])
    spec=dict(schema=1,config_sha256=hashlib.sha256(data).hexdigest(),binding=binding,action='enable')
    token=hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return dict(state='activation_preview',spec=spec,confirmation_token=token,
                note='Enable staged persistent objects; apply separately in OPNsense GUI. No service start.')


def rollback_preview(receipt,data,live):
    if not receipt or receipt.get('state')!='enabled_pending_apply':
        raise ValueError('Only unfinalized enabled setup may be disabled here')
    binding=validate_binding(receipt['binding'])
    fingerprint,persistent=_staged_projection(_parse_shaper_config(data),binding,True)
    if fingerprint!=receipt.get('model_sha256'):
        raise ValueError('Enabled model changed; refusing rollback')
    if live.get('interface')!=receipt['spec']['runtime_interface']:
        raise ValueError('WAN changed; review manually')
    if not live.get('empty_verified'):
        verify_binding(binding,setup_plan(persistent,live,binding_rules(binding)))
    spec=dict(schema=1,config_sha256=hashlib.sha256(data).hexdigest(),binding=binding,action='disable')
    return dict(state='rollback_preview',spec=spec,
        confirmation_token=hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
        note='Disable only the unfinalized staged objects; manually apply and verify. No deletion or service start.')


def native_toggle(spec):
    helper=Path(__file__).resolve().with_name('activate_shaper.php')
    p=subprocess.run(['/usr/local/bin/php',str(helper)],input=json.dumps(spec),
                     text=True,capture_output=True,timeout=60,check=False)
    if p.returncode!=0 or json.loads(p.stdout).get('status')!='saved':
        raise RuntimeError('Native model change failed or uncertain')


def pending_creation_cancel_plan(receipt,data,live,existing_binding):
    """Permit forgetting an interrupted stage only if nothing was created."""
    if not isinstance(receipt,dict) or receipt.get('state')!='pending' or existing_binding is not None:
        raise ValueError('Only a pending creation without a binding can be cancelled')
    spec=receipt.get('spec')
    if not isinstance(spec,dict) or set(spec)!={'schema','config_sha256','logical_interface','runtime_interface','down_kbit','up_kbit'}:
        raise ValueError('Invalid pending creation specification')
    if type(spec['schema']) is not int or spec['schema']!=1:
        raise ValueError('Invalid pending creation schema')
    if any(type(spec[k]) is not int or not 1<=spec[k]<=TECH_MAX*1000 for k in ('down_kbit','up_kbit')):
        raise ValueError('Invalid pending creation rates')
    if not isinstance(spec['logical_interface'],str):
        raise ValueError('Invalid pending logical interface')
    if spec['config_sha256']!=hashlib.sha256(data).hexdigest():
        raise ValueError('Configuration changed since pending creation; inspect manually')
    fresh=creation_plan(data,live,spec['logical_interface'],spec['down_kbit']/1000,spec['up_kbit']/1000)
    if fresh['spec']!=spec or fresh['confirmation_token']!=receipt.get('confirmation_token'):
        raise ValueError('Pending creation differs from current empty setup')
    token=hashlib.sha256(('cancel-pending:'+fresh['confirmation_token']).encode()).hexdigest()
    return dict(state='cancel_preview',confirmation_token=token,
                note='Only forget the pending receipt; no native object deletion, reload or service start')


def reconcile_setup(receipt,data,live,existing_binding):
    """Resolve only an interrupted toggle whose complete model is verified.
    No native writes, reloads, deletion or binding changes.
    """
    if not receipt or receipt.get('state') not in ('activating','rollback_required'):
        raise ValueError('Only interrupted enable/disable can be reconciled')
    if existing_binding is not None:
        raise ValueError('Existing binding requires manual review')
    binding=validate_binding(receipt['binding'])
    if live.get('interface')!=receipt['spec']['runtime_interface']:
        raise ValueError('WAN changed; review setup manually')
    enabled=None
    for flag in (False,True):
        try:
            fingerprint=staged_identity(data,binding,flag)
        except ValueError:
            continue
        if fingerprint==receipt.get('model_sha256'):
            enabled=flag
            break
    if enabled is None:
        raise ValueError('Interrupted setup model differs from receipt')
    # An empty runtime is valid before GUI apply. If runtime is populated,
    # require the enabled model and its exact verified live relationships.
    if live.get('empty_verified') is not True:
        if not enabled:
            raise ValueError('Disabled model still has live objects; apply and review')
        verify_binding(binding,setup_plan(persistent_shaper(data),live,binding_rules(binding)))
    state=('enabled_pending_apply' if enabled else
           'staged' if receipt['state']=='activating' else 'rolled_back')
    return dict(receipt,state=state)


def setup_lifecycle(requested,state_dir,action,confirm=None):
    state=Path(state_dir)
    if action=='status':
        r=read_setup_receipt(state)
        print(json.dumps(dict(state=r['state'] if r else 'not_staged',
            binding=r.get('binding') if r else None, note='Receipt only; not proof of live state'),indent=2))
        return 0
    if action=='cancel_preview':
        print(json.dumps(pending_creation_cancel_plan(read_setup_receipt(state),config_bytes(),collect_inventory(requested),load_binding(state/'binding.json')),indent=2))
        return 0
    if action in ('preview','rollback_preview'):
        r=read_setup_receipt(state)
        selected=binding_rules(validate_binding(r['binding'])) if r and action=='rollback_preview' and 'binding' in r else None
        fn=activation_preview if action=='preview' else rollback_preview
        print(json.dumps(fn(r,config_bytes(),collect_inventory(requested,selected)),indent=2))
        return 0
    if os.geteuid()!=0 or state!=Path('/var/db/adaptive_sqm'):
        raise ValueError('Setup changes require root and default state directory')
    state=private_dir(state)
    with open_lock(state/'supervisor.lock') as sl, open_lock(WRITER_LOCK) as wl:
        try:
            fcntl.flock(sl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(wl,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Stop service and trials before setup changes') from exc
        if any((state/name).exists() or (state/name).is_symlink() for name in ('recovery.json','upgrade-pending.json','reload-pending.json','install-resume.json')):
            raise RuntimeError('Unresolved recovery journal or installer transaction')
        receipt=read_setup_receipt(state)
        if action=='cancel_pending':
            path=state/'setup-receipt.json'
            data=config_bytes()
            live=collect_inventory(requested)
            old=load_binding(state/'binding.json')
            preview=pending_creation_cancel_plan(receipt,data,live,old)
            if not confirm or confirm!=preview['confirmation_token']:
                raise ValueError('Stale or missing cancellation confirmation')
            second_live=collect_inventory(requested)
            if (pending_creation_cancel_plan(receipt,data,second_live,load_binding(state/'binding.json'))!=preview or
                    config_bytes()!=data or read_setup_receipt(state)!=receipt):
                raise ValueError('Setup changed during cancellation')
            path.unlink()
            fd=os.open(state,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try: os.fsync(fd)
            finally: os.close(fd)
            emit(event='setup_pending_cancelled',service_started=False)
            return 0
        if not receipt or receipt.get('state')=='pending':
            raise ValueError('Missing or uncertain setup receipt; inspect manually')
        binding=validate_binding(receipt['binding'])
        old=load_binding(state/'binding.json')
        if old is not None and old!=binding:
            raise ValueError('Another binding exists')
        path=state/'setup-receipt.json'
        if action=='reconcile':
            data=config_bytes()
            live=collect_inventory(requested)
            if live.get('empty_verified') is not True:
                live=collect_inventory(requested,binding_rules(binding))
            updated=reconcile_setup(receipt,data,live,old)
            if config_bytes()!=data:
                raise ValueError('Configuration changed during reconciliation')
            atomic_json(path,updated)
            emit(event='setup_reconciled',state=updated['state'],service_started=False)
            return 0
        if action=='enable':
            if old is not None: raise ValueError('Binding already exists')
            preview=activation_preview(receipt,config_bytes(),collect_inventory(requested))
            if confirm!=preview['confirmation_token']:
                raise ValueError('Stale or missing activation confirmation')
            atomic_json(path,dict(receipt,state='activating'))
            native_toggle(preview['spec'])
            if staged_identity(config_bytes(),binding,True)!=receipt['model_sha256']:
                raise RuntimeError('Enabled model differs from staged identity; inspect receipt')
            atomic_json(path,dict(receipt,state='enabled_pending_apply'))
            emit(event='setup_enabled',applied=False,service_started=False)
            return 0
        if action=='disable':
            if old is not None:
                raise ValueError('Binding already exists; review manually')
            preview=rollback_preview(receipt,config_bytes(),collect_inventory(requested,binding_rules(binding)))
            if confirm!=preview['confirmation_token']:
                raise ValueError('Stale or missing rollback confirmation')
            atomic_json(path,dict(receipt,state='rollback_required'))
            native_toggle(preview['spec'])
            if staged_identity(config_bytes(),binding,False)!=receipt['model_sha256']:
                raise RuntimeError('Disabled model differs from staged identity')
            atomic_json(path,dict(receipt,state='rolled_back'))
            emit(event='setup_disabled',applied=False,service_started=False)
            return 0
        if action=='finalize':
            if receipt['state'] not in ('enabled_pending_apply','finalized'):
                raise ValueError('Setup is not ready for finalization')
            data=config_bytes()
            if staged_identity(data,binding,True)!=receipt.get('model_sha256'):
                raise ValueError('Enabled model changed; refusing finalization')
            selected=binding_rules(binding)
            live=collect_inventory(requested,selected)
            verify_binding(binding,setup_plan(persistent_shaper(data),live,selected))
            if live['interface']!=receipt['spec']['runtime_interface']:
                raise ValueError('WAN changed since staging')
            rates=tuple(next(x['limit_mbps'] for x in live['bindings'] if x['direction']==d) for d in NAMES)
            expected=tuple(receipt['spec'][d+'_kbit']/1000 for d in NAMES)
            if (old is None or receipt['state']=='enabled_pending_apply') and not same_rates(rates,expected):
                raise ValueError('Live rates do not match the staged initial rates; review GUI apply')
            if config_bytes()!=data:
                raise ValueError('Configuration changed during finalization')
            atomic_json(state/'binding.json',binding)
            atomic_json(path,dict(receipt,state='finalized'))
            emit(event='setup_finalized',binding=binding,service_started=False)
            return 0
        raise ValueError('Unknown setup operation')


def binding_from_plan(plan):
    if not plan.get('ready') or len(plan.get('bindings',[]))!=2:
        raise ValueError('Binding refused: '+plan.get('reason','unverified selection'))
    obj={'schema':1,'pairs':[]}
    first,second=plan['bindings']
    if first['direction']==second['direction']:
        raise ValueError('Ambiguous binding direction')
    for direction in NAMES:
        b=first if first['direction']==direction else second
        if b['direction']!=direction:
            raise ValueError('Ambiguous binding direction')
        obj['pairs'].append({k:b[k] for k in ('direction','rule_uuid','queue_uuid','pipe_uuid','logical_interface')})
    return validate_binding(obj)


# Bound the cache to grammar checks of short immutable strings. Always
# re-check direction, uniqueness and the complete live/persistent relation.
@lru_cache(maxsize=24)
def _uuid_syntax(text):
    return UUID_RE.fullmatch(text) is not None and text==text.lower()


def validate_binding(obj):
    if not isinstance(obj,dict) or set(obj)!= {'schema','pairs'} or type(obj['schema']) is not int or obj['schema']!=1 or not isinstance(obj['pairs'],list) or len(obj['pairs'])!=2:
        raise ValueError('Invalid saved binding schema')
    uuids=[]
    for direction,b in zip(NAMES,obj['pairs']):
        if not isinstance(b,dict) or set(b)!= {'direction','rule_uuid','queue_uuid','pipe_uuid','logical_interface'} or b['direction']!=direction:
            raise ValueError('Invalid saved binding pair')
        for key in ('rule_uuid','queue_uuid','pipe_uuid'):
            if type(b[key]) is not str or len(b[key])!=36 or not _uuid_syntax(b[key]):
                raise ValueError('Invalid saved UUID')
            uuids.append(b[key])
        if not isinstance(b['logical_interface'],str) or not re.fullmatch(r'[A-Za-z0-9_]{1,32}',b['logical_interface']):
            raise ValueError('Invalid saved logical interface')
    if len(set(uuids))!=6 or obj['pairs'][0]['logical_interface']!=obj['pairs'][1]['logical_interface']:
        raise ValueError('Shared UUID or inconsistent interface in binding')
    return obj


def load_binding(path):
    path=Path(path)
    try:
        return validate_binding(bounded_private_json(path,16384))
    except FileNotFoundError:
        return None
    except (OSError,TypeError,KeyError,UnicodeError,RecursionError) as exc:
        raise ValueError('Invalid saved binding') from exc


def binding_rules(binding):
    return tuple(b['rule_uuid'] for b in binding['pairs'])


def binding_token(binding):
    return 'legacy' if binding is None else hashlib.sha256(json.dumps(binding,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def configure_binding(state_dir, expected=None):
    global BINDING,BINDING_PATH,BINDING_TOKEN
    path=Path(state_dir)/'binding.json'
    binding=load_binding(path)
    token=binding_token(binding)
    if expected is not None and token!=expected:
        raise RuntimeError('Binding changed since supervisor startup')
    BINDING,BINDING_PATH,BINDING_TOKEN=binding,path,token
    return token


def verify_binding(binding,plan):
    if binding_from_plan(plan)!=binding:
        raise ValueError('Saved rule/queue/pipe UUID relationships changed; refusing use')


def change_binding(requested,state_dir,selected=None,clear=False):
    """Explicit admin action, only while supervisor and trial writer are stopped."""
    if os.geteuid()!=0:
        raise ValueError('Binding changes require root')
    state=private_dir(state_dir)
    with open_lock(state/'supervisor.lock') as supervisor_lock, open_lock(WRITER_LOCK) as writer_lock:
        try:
            fcntl.flock(supervisor_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(writer_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Stop AdaptiveSQM and any foreground trial before changing binding') from exc
        if any((state/name).exists() or (state/name).is_symlink() for name in ('recovery.json','upgrade-pending.json','reload-pending.json','install-resume.json')):
            raise RuntimeError('Resolve recovery journal or installer transaction before changing binding')
        path=state/'binding.json'
        old=load_binding(path)
        if clear:
            path.unlink(missing_ok=True)
            emit(event='binding_cleared',policy='legacy_names')
            return 0
        if not selected:
            raise ValueError('Explicit down and up rule UUIDs required')
        plan=setup_plan(read_persistent(),collect_inventory(requested,selected),selected)
        binding=binding_from_plan(plan)
        if old is not None and old!=binding:
            raise ValueError('Different binding already saved; explicitly clear it before selecting another')
        atomic_json(path,binding)
        emit(event='binding_saved',binding=binding,service_started=False)
        return 0


def setup_preview(requested, config_path='/conf/config.xml', selected=None):
    try:
        persistent=read_persistent(config_path)
        live=collect_inventory(requested,selected) if selected else collect_inventory(requested)
        result=setup_plan(persistent,live,selected)
        if BINDING is not None and selected==binding_rules(BINDING):
            try:
                verify_binding(BINDING,result)
            except ValueError as exc:
                result.update(ready=False,state='review_required',proposed_action='none',reason=str(exc),bindings=[])
    except (OSError,ValueError) as exc:
        # Avoid dumping config content or unrelated private fields on errors.
        result=dict(schema=1,version=VERSION,state='unavailable',ready=False,
                    reason=str(exc) if isinstance(exc,ValueError) else 'Cannot read persistent configuration')
    result['note']='Read-only preview; no configuration or service changes. Live checks do not prove physical capacity or ownership.'
    print(json.dumps(result,indent=2,allow_nan=False))
    return 0 if result['ready'] else 1


def doctor(requested, state_dir, floor_specs, caps, profile, thresholds):
    """Read-only preflight; no locks, probes, journal edits, or IPFW writes."""
    global IFACE
    checks = {}
    details = dict(version=VERSION, requested_interface=requested, profile=profile,
                   thresholds_ms=thresholds, probe_targets=TARGETS, checks=checks, binding_policy='uuid' if BINDING else 'legacy_names')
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


class RouteUnavailable(ValueError):
    def __init__(self,message,reason):
        super().__init__(message)
        self.reason=reason


def wan_interface_observation():
    """Classify absence only when a second successful native listing proves it.

    Do not interpret arbitrary stderr, timeouts or permission errors as
    a harmless WAN interruption. Extra listing runs only on command failure.
    """
    try:
        return run('/sbin/ifconfig',IFACE)
    except subprocess.CalledProcessError as original:
        try:
            names=run('/sbin/ifconfig','-l').split()
        except (OSError,subprocess.SubprocessError):
            raise original from None
        if ('lo0' in names and len(names)==len(set(names)) and
                all(re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}',name) for name in names) and
                IFACE not in names):
            raise RouteUnavailable('Shaped WAN interface unavailable','wan_interface_missing') from original
        raise


def route_identity():
    """Require every probe to use the shaped interface; hash local addressing."""
    return route_from_observation(wan_interface_observation())


def route_from_observation(interface):
    """Reuse the same fresh interface read when also checking the local IPv4."""
    addresses = sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)', interface))
    if not addresses:
        raise RouteUnavailable('WAN has no IPv4 address','wan_no_ipv4')
    routes = []
    for host in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', host)
        rows=re.findall(r'(?m)^[ \t]*(interface|gateway):[ \t]*([^\r\n]*)',output)
        fields={}
        for key,value in rows:
            words=value.split()
            if key in fields or len(words)!=1:
                raise ValueError('Ambiguous or missing native route fields')
            fields[key]=words[0]
        if 'interface' not in fields:
            raise ValueError('Ambiguous or missing native route fields')
        if fields['interface'] != IFACE:
            raise RouteUnavailable('Probe route does not use shaped WAN','probe_route_mismatch')
        routes.append((host, fields.get('gateway','')))
    return hashlib.sha256(json.dumps([IFACE, addresses, routes]).encode()).hexdigest()


def open_lock(path):
    """Accept existing private or read-only-to-others locks, never links or devices."""
    fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid()
                or info.st_mode&0o022 or info.st_nlink!=1):
            raise ValueError('Unsafe AdaptiveSQM lock file')
        return os.fdopen(fd,'r+')
    except BaseException:
        os.close(fd)
        raise


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('State directory must be owned by the invoking user and mode 0700')
    return path


# Single broker process. Count only successful payloads, with no sidecar
# writes. An exported sample covers completed writes before its own replace.
WRITE_BYTES=dict(metrics=0,heartbeat=0,recent=0,archive=0,other_atomic=0)


_history_encode=json.JSONEncoder(separators=(',',':'),allow_nan=False).encode


def _atomic_json(path, value, *, durable):
    _atomic_json_bytes(path,_history_encode(value).encode('utf-8'),
                       durable=durable)


def _atomic_json_bytes(path, data, *, durable):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            if f.write(data)!=len(data):
                raise OSError('Short atomic JSON write')
            f.flush()
            if durable:
                os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp=None
        kind=('metrics' if path.name=='isolated-metrics.json' else
              'heartbeat' if path.name=='heartbeat' else
              'archive' if path.name.startswith('history-day-') else 'other_atomic')
        WRITE_BYTES[kind]+=len(data)
        if durable:
            fd = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass


def atomic_json(path, value):
    """Durable state/transaction write; never skip file or directory sync."""
    _atomic_json(path,value,durable=True)


def _refresh_heartbeat(path,data):
    """Refresh only an identical private heartbeat through its checked fd."""
    if os.utime not in os.supports_fd or not hasattr(os,'O_NOFOLLOW'):
        return False
    try:
        before=path.lstat()
        if not stat.S_ISREG(before.st_mode):
            return False
        fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        try:
            current=os.fstat(fd)
            if (not os.path.samestat(current,before) or not stat.S_ISREG(current.st_mode)
                    or current.st_uid!=os.geteuid() or stat.S_IMODE(current.st_mode)!=0o600
                    or current.st_nlink!=1 or current.st_size!=len(data)
                    or os.read(fd,len(data)+1)!=data):
                return False
            os.utime(fd,None)
            after=path.lstat()
            return (os.path.samestat(current,after) and after.st_nlink==1 and
                    after.st_mtime_ns>current.st_mtime_ns)
        finally:
            os.close(fd)
    except (OSError,NotImplementedError):
        return False


def publish_ephemeral_json(state,name,value,*,refresh=False):
    """Atomic session-scoped metrics/heartbeat only; no power-loss durability.

    These two publications are not recovery authority. Readers verify current
    process/session identity and freshness. All durable writes keep atomic_json.
    """
    if type(name) is not str or name not in ('isolated-metrics.json','heartbeat'):
        raise ValueError('Not an ephemeral publication')
    state=Path(state)
    info=state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('Unsafe ephemeral publication directory')
    if refresh and name=='heartbeat':
        data=_history_encode(value).encode('utf-8')
        if len(data)<=4096 and _refresh_heartbeat(state/name,data):
            return True
        _atomic_json_bytes(state/name,data,durable=False)
    else:
        _atomic_json(state/name,value,durable=False)
    return False


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def kernel_boot_token():
    """Private hash of the kernel boot ID; no wall-clock/reboot inference."""
    try:
        result=subprocess.run(['/sbin/sysctl','-b','kern.boot_id'],
            env={'PATH':'/sbin:/bin:/usr/sbin:/usr/bin','LC_ALL':'C'},
            stdin=subprocess.DEVNULL,capture_output=True,timeout=3,check=True,
            close_fds=True)
        if len(result.stdout)==16 and not result.stderr and any(result.stdout):
            return hashlib.sha256(result.stdout).hexdigest()
    except (OSError,subprocess.SubprocessError):
        pass
    return None


def valid_boot_epoch(row):
    return (type(row) is dict and set(row)=={'boot','source'} and
            all(type(row[k]) is str and re.fullmatch(r'[a-f0-9]{64}',row[k])
                for k in ('boot','source')))


def interrupted_reload(state,journal,boot):
    """Match a durable reload archive. Never sufficient to retire a receipt."""
    epoch=journal.get('boot_epoch')
    if (not valid_boot_epoch(epoch) or epoch['boot']!=boot or
            journal.get('suspended',False) is not False or 'unconfirmed_increase' in journal or
            len(journal['allowed'])!=1 or not isinstance(journal.get('binding_token'),str) or
            not re.fullmatch('[a-f0-9]{64}',journal['binding_token'])):
        return None
    path=Path(state)/'last-reload-recovery.json'
    if (not os.path.lexists(path) or
            path.lstat().st_mtime_ns<(Path(state)/'recovery.json').lstat().st_mtime_ns):
        return None
    record=bounded_private_json(path,131072)
    if (type(record) is not dict or set(record)!={'schema','reason','automatic','journal','evidence','retired_at'}
            or type(record['schema']) is not int or record['schema']!=1 or record['automatic'] is not True
            or record['reason']!='configured_reset_after_vendor_generation_change'
            or type(record['retired_at']) not in (int,float) or not 0<record['retired_at']<1e12
            or record['journal']!=journal):
        return None
    evidence=record['evidence']
    if (type(evidence) is not dict or evidence.get('binding_token')!=journal['binding_token']
            or evidence.get('probe_targets')!=journal.get('probe_targets')
            or evidence.get('route')!=journal['route'] or evidence.get('rates_mbps')!=journal['initial']
            or type(evidence.get('config_sha256')) is not str
            or not re.fullmatch('[a-f0-9]{64}',evidence['config_sha256'])):
        return None
    return record


def read_recovery(path):
    """Private bounded recovery journal. Validate before allowing any write."""
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate recovery field')
            result[key]=value
        return result
    path=Path(path)
    fd=history_file(path,os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        before=os.fstat(stream.fileno())
        if before.st_size>65536:
            raise ValueError('Oversized recovery journal')
        data=stream.read(65537)
        after=os.fstat(stream.fileno())
        if (len(data)>65536 or len(data)!=before.st_size or
                (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                not os.path.samestat(after,path.lstat())):
            raise ValueError('Recovery journal changed during read')
    def pair(values):
        return (isinstance(values,list) and len(values)==2 and
                all(type(v) in (int,float) and math.isfinite(v) and 0<v<=TECH_MAX for v in values))
    try:
        j=json.loads(data,object_pairs_hook=unique)
        if (not isinstance(j,dict) or type(j.get('schema')) is not int or j['schema']!=1 or
                not isinstance(j.get('route'),str) or not j['route'] or
                not isinstance(j.get('identity'),list) or len(j['identity'])!=2 or
                not pair(j.get('initial')) or not isinstance(j.get('allowed'),list) or
                not 1<=len(j['allowed'])<=2 or not all(pair(v) for v in j['allowed']) or
                ('suspended' in j and type(j['suspended']) is not bool) or
                ('boot_epoch' in j and not valid_boot_epoch(j['boot_epoch']))):
            raise ValueError('Invalid recovery journal')
        return j
    except (TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise ValueError('Invalid recovery journal') from exc


def restore_journal(path, *, guard=None, expected=None, local_stop=False):
    """Caller holds the writer lock. Never overwrite unrelated live rules.

    Local stop is reserved for the isolated broker's orderly shutdown under
    its existing writer/vendor leases and independently pinned source. It
    restores only the journal initial pair, never authorizes regulation.
    """
    if type(local_stop) is not bool or (local_stop and (
            guard is None or expected is None or BINDING is None or
            not re.fullmatch(r'[a-f0-9]{64}',BINDING_TOKEN))):
        raise ValueError('Local stop requires explicit verified binding and guard')
    check = guard if guard is not None else lambda: None
    check()
    path = Path(path)
    if not path.exists() and not path.is_symlink(): return None
    j = read_recovery(path)
    if expected is not None and j!=expected:
        raise RuntimeError('Recovery refused: journal changed')
    if tuple(j.get('probe_targets',DEFAULT_TARGETS))!=TARGETS:
        raise RuntimeError('Recovery refused: probe targets changed; restore original targets')
    if j.get('binding_token','legacy')!=BINDING_TOKEN:
        raise RuntimeError('Recovery refused: saved binding identity changed')
    if j.get('schema') != 1 or (not local_stop and route_identity() != j['route']):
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
            if not local_stop:
                verify_online(j['route'])
            j['suspended']=False
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            check()
            if guard is not None and read_recovery(path)!=j:
                raise RuntimeError('Recovery refused: prepared journal changed')
            state=write_rate(state,i,initial[i])
            if not local_stop:
                checked_route(j['route'])
    check()
    if guard is not None:
        observed=snapshot()
        if (normalized((observed[0],observed[2]))!=j['identity'] or
                not same_rates(observed[1],initial) or read_recovery(path)!=j):
            raise RuntimeError('Recovery refused: final verification failed')
        if not local_stop:
            checked_route(j['route'])
        check()
    path.unlink()
    if local_stop:
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try: os.fsync(fd)
        finally: os.close(fd)
    return state[1]


class WANInterrupted(RuntimeError):
    """Known network interruption, never an uncertain IPFW write."""
    def __init__(self,message,reason='wan_unverified'):
        super().__init__(message)
        self.reason=reason


WAN_RETRY = 75


def checked_route(expected=None):
    try:
        route = route_identity()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc),getattr(exc,'reason','route_check_failed')) from exc
    if expected is not None and route != expected:
        raise WANInterrupted('WAN route changed','route_changed')
    return route


def verify_online(expected):
    """Fresh quorum bracketed by the same route; never changes shaper state."""
    checked_route(expected)
    with ThreadPoolExecutor(max_workers=3) as pool:
        replies=list(pool.map(ping,TARGETS))
    checked_route(expected)
    if sum(v is not None for v in replies)<2:
        raise WANInterrupted('Probe quorum missing during recovery','probe_quorum_lost')


def resume_pending_increase(path, route, live, floor_specs=(None,None), caps=(None,None)):
    """Undo an interrupted upward probe only on the original verified route."""
    if not journal_suspended(path):
        return live
    j=read_recovery(path)
    pending=j.get('unconfirmed_increase')
    if pending is None:
        return live
    if (tuple(j.get('probe_targets',DEFAULT_TARGETS))!=TARGETS or
            j.get('binding_token','legacy')!=BINDING_TOKEN or
            j['identity']!=normalized((live[0],live[2]))):
        raise RuntimeError('Recovery refused: pending probe ownership changed')
    if not isinstance(pending,dict) or set(pending)!={'direction','before','after'}:
        raise RuntimeError('Invalid pending increase')
    i=pending['direction']
    before,after=pending['before'],pending['after']
    if (type(i) is not int or i not in (0,1) or
            any(not isinstance(pair,list) or len(pair)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) or not 0<v<=TECH_MAX for v in pair)
                for pair in (before,after)) or
            not same_rates((before[1-i],),(after[1-i],)) or after[i]<=before[i] or
            same_rates((before[i],),(after[i],)) or
            not any(same_rates(live[1],r) for r in j['allowed'])):
        raise RuntimeError('Invalid or unexpected pending increase state')
    floors=resolve_floors(floor_specs,recovery_floor_anchor(j,route,before))
    if any(not f<=r<=(cap if cap is not None else TECH_MAX) for r,f,cap in zip(before,floors,caps)):
        raise RuntimeError('Recovery refused: pending rollback outside configured bounds')
    if not same_rates(live[1],before):
        if j['route']!=route or not same_rates(live[1],after):
            raise RuntimeError('Recovery refused: unconfirmed increase on changed route or rate')
        verify_online(route)
        # Mark uncertain writes before dispatch. The supervisor must not retry
        # automatically if anything fails between journal and verification.
        j['suspended']=False
        j['allowed']=[list(live[1]),before]
        atomic_json(path,j)
        live=write_rate(live,i,before[i])
        checked_route(route)
        j['suspended']=True
    j['allowed']=[list(live[1])]
    j.pop('unconfirmed_increase',None)
    atomic_json(path,j)
    emit(event='interrupted_probe_resolved',direction=NAMES[i],limit_mbps=live[1])
    return live


def journal_suspended(path):
    if not Path(path).exists() and not Path(path).is_symlink():
        return False
    j = read_recovery(path)
    return j.get('schema') == 1 and j.get('suspended') is True


def begin_journal(path, route, live, resume=False, *, boot_epoch=None):
    """Start a fresh verified session; never write rates from an old route."""
    if boot_epoch is not None and (resume or not valid_boot_epoch(boot_epoch)):
        raise ValueError('Invalid boot epoch provenance')
    identity = normalized((live[0], live[2]))
    initial = list(live[1])
    if path.exists() or path.is_symlink():
        if not resume or not journal_suspended(path):
            raise RuntimeError('Unresolved recovery journal; inspect or run --recover')
        old = read_recovery(path)
        if tuple(old.get('probe_targets',DEFAULT_TARGETS))!=TARGETS:
            raise RuntimeError('Recovery refused: probe targets changed; restore original targets')
        if old.get('binding_token','legacy')!=BINDING_TOKEN:
            raise RuntimeError('Recovery refused: saved binding identity changed')
        if old.get('unconfirmed_increase') is not None:
            raise RuntimeError('Recovery refused: unresolved interrupted increase')
        if old['identity'] != identity:
            raise RuntimeError('Recovery refused: external shaper change during WAN interruption')
        if not any(same_rates(live[1],r) for r in old['allowed']):
            raise RuntimeError('Recovery refused: external bandwidth change during WAN interruption')
        if old['route'] == route:
            initial = old['initial']
        atomic_json(path.with_name('last-wan-recovery.json'), old)
    row={'schema':1,'route':route,'identity':identity,'binding_token':BINDING_TOKEN,
        'initial':initial,'allowed':[list(live[1])],'probe_targets':TARGETS}
    if boot_epoch is not None:
        row['boot_epoch']=boot_epoch
    atomic_json(path,row)
    return initial


def calibration_matches(cached, fresh):
    """Validate each target independently; never seed an unverified target."""
    return tuple(h for h in TARGETS if len(fresh[h])>=5 and
                 len(cached[h])>=5 and abs(percentile20(fresh[h])-percentile20(cached[h]))<=5)


def read_cache(path, route, identity):
    """Cache is advisory; validate route, age, and fresh idle samples first."""
    try:
        data=bounded_private_json(path,65536)
        if not isinstance(data,dict) or type(data.get('saved_at')) not in (int,float) or type(data.get('schema')) is not int:
            return None
        age=time.time()-data['saved_at']
        if data['schema']!=1 or data['route']!=route or data['identity']!=identity or not 0<=age<=86400:
            return None
        raw=data['baseline']
        if not isinstance(raw,dict) or any(not isinstance(raw.get(h),list) for h in TARGETS):
            return None
        samples={h:raw[h][-60:] for h in TARGETS}
        if any(type(v) not in (int,float) or not math.isfinite(v) or not 0<v<1000 for vs in samples.values() for v in vs): return None
        data['baseline']=samples
        return data
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError): return None


class RegulationEvidence:
    """Session-local counters of observed controller outcomes, not a causal benchmark."""
    WRITE_KINDS=('increase','decrease','rollback')
    PROBE_KINDS=('gain_observed','congestion','no_confirmed_gain','load_ended',
                 'insufficient_or_unstable_gain','unstable_probe_replies','missing_rtt')
    FEEDBACK_KINDS=('delay_improved','no_clear_delay_gain','inconclusive')

    def __init__(self):
        self.writes={key:[0,0] for key in self.WRITE_KINDS}
        self.probes={key:[0,0] for key in self.PROBE_KINDS}
        self.feedback={key:[0,0] for key in self.FEEDBACK_KINDS}
        self.last_write=None

    def written(self,now,decision):
        i,_,reason=decision
        kind=('rollback' if reason.startswith('rollback_probe_') else
              'increase' if reason.startswith('increase_') else
              'decrease' if reason.startswith('decrease_') else None)
        if kind is None or type(i) is not int or i not in (0,1):
            return
        self.writes[kind][i]+=1
        self.last_write=now

    def outcome(self,result,feedback=False):
        counts=self.feedback if feedback else self.probes
        direction=result.get('direction')
        outcome=result.get('outcome')
        if direction in NAMES and isinstance(outcome,str) and outcome in counts:
            counts[outcome][NAMES.index(direction)]+=1

    def summary(self,now):
        return dict(writes={k:list(v) for k,v in self.writes.items()},
                    probes={k:list(v) for k,v in self.probes.items()},
                    feedback={k:list(v) for k,v in self.feedback.items()},
                    last_write_age_seconds=round(max(0.,now-self.last_write),3) if self.last_write is not None else None)


class QuorumEpisodes:
    """Worker-local missing-quorum episodes, measured by monotonic time."""
    def __init__(self):
        self.started=None
        self.completed=0
        self.total=0.
        self.last=None
        self.longest=None

    def missing(self,now):
        if self.started is None: self.started=now

    def recovered(self,now):
        if self.started is None: return
        duration=max(0.,now-self.started)
        self.completed+=1
        self.total+=duration
        self.last=duration
        self.longest=max(self.longest or 0.,duration)
        self.started=None

    def summary(self,now):
        return dict(completed=self.completed,completed_seconds=round(self.total,3),
                    last_seconds=round(self.last,3) if self.last is not None else None,
                    longest_seconds=round(self.longest,3) if self.longest is not None else None,
                    ongoing_seconds=round(max(0.,now-self.started),3) if self.started is not None else None)


class ProbeTelemetry:
    """Bounded probe telemetry and conservative increase eligibility; no network I/O."""
    def __init__(self):
        self.rows=deque(maxlen=120)

    def add(self,rtts):
        self.rows.append(tuple(rtts.get(h) for h in TARGETS))

    def increase_allowed(self):
        # Five recent cycles must each have quorum, with at most one distinct
        # nonresponding target across the window. A consistently missing third
        # endpoint alone is not evidence of link-wide instability.
        rows=list(self.rows)[-5:]
        if len(rows)<5 or any(sum(v is not None for v in row)<2 for row in rows):
            return False
        return len({i for row in rows for i,v in enumerate(row) if v is None})<=1

    def summary(self):
        rows=list(self.rows)
        total=len(rows)*len(TARGETS)
        if not total:
            return dict(probe_attempts=0,probe_no_reply_pct=None,rtt_variation_ms=None,increase_allowed=False)
        missing=sum(v is None for row in rows for v in row)
        # Successive RTT differences of the same target only. Never bridge missing replies.
        variation=[abs(b-a) for old,new in zip(rows,rows[1:]) for a,b in zip(old,new)
                   if a is not None and b is not None]
        return dict(probe_attempts=total,probe_no_reply_pct=100*missing/total,
                    rtt_variation_ms=statistics.median(variation) if variation else None,
                    increase_allowed=self.increase_allowed())


def metrics_sample(mode, profile, current, traffic, rtts, bases, delay, raw, ready, ctl, started, samples, writes, missed, interval, probe_stats=None, queue_stats=None, quorum_episodes=None, regulation_stats=None):
    times=os.times()
    with COMMAND_LOCK:
        commands=dict(COMMAND_COUNTS)
    elapsed=max(.001,time.monotonic()-started)
    cpu=times.user+times.system+times.children_user+times.children_system
    return dict(schema=1,version=VERSION,updated_at=time.time(),worker_pid=os.getpid(),
        supervisor_pid=int(os.environ['ADAPTIVE_SQM_SUPERVISED']),mode=mode,profile=profile,
        interface=IFACE,probe_targets=TARGETS,snapshot_interval_seconds=interval,
        limit_mbps=current[1],traffic_mbps=traffic,rtt_ms=rtts,baseline_ms=bases,
        excess_rtt_ms=delay,raw_excess_rtt_ms=raw,baseline_ready=ready,
        probe_replies=sum(v is not None for v in rtts.values()),probe_quorum=sum(v is not None for v in rtts.values())>=2,samples_total=samples,
        missed_quorum_total=missed,writes_total=writes,subprocess_calls_total=commands,
        worker_cpu_seconds=cpu,worker_elapsed_seconds=elapsed,
        latency_windows=ctl.metrics,reason=ctl.reason,probe_stats=probe_stats or {},queue_stats=queue_stats or {},quorum_episodes=quorum_episodes or {},regulation_stats=regulation_stats or {})


HISTORY_BYTES = 512 * 1024
HISTORY_PERIOD = 60
HISTORY_MAX_ROWS = 1440


def history_file(path, flags):
    """Only private, regular, service-owned files in the private state directory."""
    fd=os.open(path,flags|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077 or info.st_nlink!=1:
            raise ValueError('Unsafe history file')
        return fd
    except BaseException:
        os.close(fd)
        raise


def activity_window(row):
    # Measured milliseconds, broker+reaped block input/output, falls, returns.
    # Optional native rounds, load, rule and fast reads, native sends and CLI ping calls, route/ipfw and ifconfig/netstat pairs.
    v=row.get('activity_window')
    if (type(v) is list and len(v) in (5,9,11,13,15) and all(type(n) is int and 0<=n<2**53 for n in v)
            and 0<v[0]<=3700000):
        return v.copy()


def resource_window(row):
    # Duration ms, broker+reaped CPU us, broker file payload bytes,
    # broker peak RSS KiB and selected thread CPU us (route, shaper, echo).
    v=row.get('resource_window')
    if (type(v) is list and len(v)==7 and
            all(type(n) is int and 0<=n<2**53 for n in v) and
            0<v[0]<=3700000 and v[3]>0):
        return v.copy()


def merge_resources(previous,item):
    _merge_windows(activity_window(previous),activity_window(item),
                   resource_window(previous),resource_window(item),item)


def _merge_windows(old,new,a,b,item):
    # Inputs have passed projection. Never mutate the shared minute arrays.
    if old:
        # Mixed generations retain common counters without diluting coverage.
        total=[a+b for a,b in zip(old,new)] if new else old
        item.pop('activity_window',None)
        # Both inputs already have validated positive duration, shape
        # and unsigned integers. Only overflow can invalidate their sum.
        if total[0]<=3700000 and max(total)<2**53:
            item['activity_window']=total
    if a is None:
        return
    if b is None:
        item['resource_window']=a
        return
    merged=[x+y for x,y in zip(a,b)]
    merged[3]=max(a[3],b[3])
    item.pop('resource_window',None)
    if merged[0]<=3700000 and max(merged)<2**53:
        item['resource_window']=merged


def history_record(sample):
    # Only selected numerical measurements; no config XML, route or journal.
    row={key:sample[key] for key in (
        'updated_at','version','worker_pid','supervisor_pid','mode','profile',
        'snapshot_interval_seconds','limit_mbps','traffic_mbps','excess_rtt_ms',
        'probe_replies','probe_quorum','baseline_ready','samples_total',
        'missed_quorum_total','writes_total','worker_cpu_seconds','worker_elapsed_seconds',
        'subprocess_calls_total')}
    if row['missed_quorum_total'] is None:
        del row['missed_quorum_total']
    if 'latency_windows' in sample:
        windows=sample['latency_windows']
        selected={key:windows[key] for key in ('rtt_p90_10s','rtt_p90_30s','rtt_p90_120s','observed_capacity_p90_15m')
                  if windows.get(key) is not None}
        if selected:
            row['latency_windows']=selected
    if sample.get('raw_excess_rtt_ms') is not None:
        row['raw_excess_rtt_ms']=sample['raw_excess_rtt_ms']
    if sample.get('probe_stats'):
        row['probe_stats']=sample['probe_stats']
    activity=activity_window(sample)
    if activity:
        row['activity_window']=activity
    window=resource_window(sample)
    if window:
        row['resource_window']=window
    if 'aggregate' in sample: row['aggregate']=sample['aggregate']
    return row


# Disk-only order. Never derive from dict iteration or change in place.
_HISTORY_CALLS_V1=('route','ifconfig','netstat','ping','ipfw')


_HISTORY_PROBES_V1=('probe_attempts','probe_no_reply_pct','rtt_variation_ms','increase_allowed')


def _valid_probe_vector(v):
    if type(v) is not list or len(v)!=4:
        return False
    attempts,missing,variation,allowed=v
    return (type(attempts) is int and 3<=attempts<=360 and attempts%3==0 and
            type(missing) in (float,int) and 0<=missing<=100 and
            (variation is None or (type(variation) in (float,int) and 0<=variation<=60000)) and
            type(allowed) is bool)


def append_history(state, sample):
    """Best effort, single supervised writer, at most two 512 KiB segments."""
    state=Path(state)
    path=state/'history.jsonl'
    previous=state/'history.previous.jsonl'
    projected=history_record(sample)
    # Omit only unavailable latency. Keep measured zero and all fields
    # used by stop eligibility. Restore the nullable key when reading.
    if projected['excess_rtt_ms'] is None:
        del projected['excess_rtt_ms']
    calls=projected['subprocess_calls_total']
    if (type(calls) is dict and len(calls)==5 and
            all(k in calls and type(calls[k]) is int and
                0<=calls[k]<=ISOLATED_COUNTER_MAX for k in _HISTORY_CALLS_V1)):
        projected['calls_v1']=[calls[k] for k in _HISTORY_CALLS_V1]
        del projected['subprocess_calls_total']
    probes=projected.get('probe_stats')
    if type(probes) is dict and probes.keys()==set(_HISTORY_PROBES_V1):
        packed=[probes[k] for k in _HISTORY_PROBES_V1]
        if _valid_probe_vector(packed):
            projected['probes_v1']=packed
            del projected['probe_stats']
    data=(_history_encode(projected)+'\n').encode()
    if len(data)>4096:
        raise ValueError('History record too large')
    fd=history_file(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND)
    try:
        if os.fstat(fd).st_size+len(data)>HISTORY_BYTES:
            os.close(fd); fd=None
            try:
                old=history_file(previous,os.O_RDONLY)
                os.close(old)
            except FileNotFoundError:
                pass
            os.replace(path,previous)
            fd=history_file(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_APPEND)
        # No fsync: telemetry may be lost on sudden power failure.
        if os.write(fd,data)!=len(data):
            raise OSError('Short history write')
        WRITE_BYTES['recent']+=len(data)
    finally:
        if fd is not None: os.close(fd)


def history_tail(fd):
    """Complete LF records newest first, pinned to the original file length."""
    offset=os.fstat(fd).st_size
    if offset>HISTORY_BYTES:
        raise ValueError('History segment exceeds configured size')
    # The first LF found terminates the newest complete line. Ignore an
    # interrupted suffix. Keep a bounded fragment for a line crossing blocks.
    fragment=None
    while offset:
        count=min(offset,32768)
        offset-=count
        data=os.pread(fd,count,offset)
        if len(data)!=count or os.fstat(fd).st_size>HISTORY_BYTES:
            raise ValueError('History segment changed during read')
        end=count
        while end:
            start=data.rfind(b'\n',0,end)+1
            if fragment is not None:
                if end-start+len(fragment)<=4096:
                    # The LF is already in this block for complete lines.
                    if fragment==b'\n' and end<count:
                        fragment=data[start:end+1]
                    else:
                        fragment=data[start:end]+fragment
                    if start or not offset:
                        yield fragment
                else:
                    fragment=None
            if not start:
                break
            fragment=b'\n'
            end=start-1


def read_history(state, limit):
    if type(limit) is not int or not 1<=limit<=HISTORY_MAX_ROWS:
        raise ValueError('History limit must be 1–1440')
    records=[]
    # Share common field names across decoded minutes, never across reads.
    # Bound the pool even with arbitrary nested keys in corrupted history.
    keys={}
    # Reuse only short immutable tags within this bounded read. Do not
    # intern arbitrary journal strings or share mutable measurements.
    tags={}
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate history field')
            if len(keys)<128 and len(key)<=64:
                key=keys.setdefault(key,key)
            result[key]=value
        return result
    def invalid_constant(value):
        raise ValueError('Nonfinite history constant')
    def finite_float(value):
        parsed=float(value)
        if not math.isfinite(parsed):
            raise ValueError('Nonfinite history number')
        return parsed
    decode=json.JSONDecoder(object_pairs_hook=unique,parse_constant=invalid_constant,
                            parse_float=finite_float).decode
    # Read newest segment first, parse newest complete records first. Do
    # not decode the entire archive when the GUI requests a short window.
    for name in ('history.jsonl','history.previous.jsonl'):
        try:
            fd=history_file(Path(state)/name,os.O_RDONLY)
        except FileNotFoundError:
            continue
        with os.fdopen(fd,'rb') as f:
            for line in history_tail(f.fileno()):
                try:
                    row=decode(line.decode(json.detect_encoding(line),'surrogatepass'))
                    ts=row.get('updated_at') if type(row) is dict else None
                    if type(ts) in (int,float) and 0<=ts<=2**53 and math.isfinite(ts):
                        if 'probes_v1' in row:
                            packed=row.pop('probes_v1')
                            if 'probe_stats' in row or not _valid_probe_vector(packed):
                                continue
                            row['probe_stats']=dict(zip(_HISTORY_PROBES_V1,packed))
                        if 'calls_v1' in row:
                            packed=row.pop('calls_v1')
                            if ('subprocess_calls_total' in row or type(packed) is not list or
                                    len(packed)!=5 or any(type(n) is not int or
                                    not 0<=n<=ISOLATED_COUNTER_MAX for n in packed)):
                                continue
                            row['subprocess_calls_total']=dict(zip(_HISTORY_CALLS_V1,packed))
                        for field in ('version','mode','profile'):
                            tag=row.get(field)
                            if type(tag) is str and len(tag)<=48 and len(tags)<32:
                                row[field]=tags.setdefault(tag,tag)
                        if 'probe_quorum' in row:
                            row.setdefault('excess_rtt_ms',None)
                        records.append(row)
                except (ValueError,UnicodeError,TypeError,OverflowError,RecursionError):
                    pass
                if len(records)==limit:
                    break
        if len(records)==limit:
            break
    records.reverse()
    return records


class HistoryAggregate:
    """Streaming summary of actual one-second measurements, not GUI snapshots."""
    __slots__=('count','sums','peaks','low','high','delay_peak','raw_peak','delay_count')

    def __init__(self):
        self.count=0
        self.sums=[0.,0.]
        self.peaks=[None,None]
        self.low=[None,None]
        self.high=[None,None]
        self.delay_peak=None
        self.raw_peak=None
        self.delay_count=0

    def limits(self,rates):
        for i,v in enumerate(rates):
            if self.low[i] is None or v<self.low[i]:
                self.low[i]=v
            if self.high[i] is None or v>self.high[i]:
                self.high[i]=v

    def add(self,traffic,rates,delay=None,raw=None):
        self.count+=1
        self.limits(rates)
        for i,v in enumerate(traffic):
            self.sums[i]+=v
            if self.peaks[i] is None or v>self.peaks[i]:
                self.peaks[i]=v
        if delay is not None:
            self.delay_count+=1
            if self.delay_peak is None or delay>self.delay_peak:
                self.delay_peak=delay
        if raw is not None and (self.raw_peak is None or raw>self.raw_peak):
            self.raw_peak=raw

    def summary(self):
        return dict(samples=self.count,traffic_mean_mbps=[round(v/self.count,3) for v in self.sums] if self.count else [None,None],
                    traffic_peak_mbps=[round(v,3) if v is not None else None for v in self.peaks],
                    limit_min_mbps=self.low[:],limit_max_mbps=self.high[:],
                    excess_rtt_peak_ms=self.delay_peak,raw_excess_rtt_peak_ms=self.raw_peak,
                    delay_samples=self.delay_count)


# One bounded daily document, with 15-minute and hourly summaries.
# Separate from the existing short history: no migration or extra probe I/O.
ARCHIVE_BATCH = 60
ARCHIVE_DAYS = 31
ARCHIVE_BYTES = 256 * 1024
ARCHIVE_STEPS = (900,3600)
ARCHIVE_RANGES = {'day':(86400,900), 'week':(7*86400,3600), 'month':(30*86400,3600)}
ARCHIVE_NAME = re.compile(r'history-day-([0-9]{8})\.json\Z')


def archive_path(state,day):
    if not 0<=day<=99999999:
        raise ValueError('Invalid archive day')
    return Path(state)/('history-day-%08d.json'%day)


def archive_document(path,day):
    try:
        fd=history_file(path,os.O_RDONLY)
    except FileNotFoundError:
        return {'schema':1,'day':day,'tiers':{str(step):[] for step in ARCHIVE_STEPS}}
    with os.fdopen(fd,'rb',buffering=0) as f:
        size=os.fstat(fd).st_size
        if size>ARCHIVE_BYTES:
            raise ValueError('Archive day exceeds size bound')
        data=f.read(size+1)
    if len(data)!=size:
        raise ValueError('Archive day changed during read')
    def unique(pairs):
        row=dict(pairs)
        if len(row)!=len(pairs):
            raise ValueError('Duplicate archive field')
        return row
    def invalid_constant(value):
        raise ValueError('Nonfinite archive constant')
    def finite_float(value):
        parsed=float(value)
        if not math.isfinite(parsed):
            raise ValueError('Nonfinite archive number')
        return parsed
    doc=json.loads(data,object_pairs_hook=unique,parse_constant=invalid_constant,
                   parse_float=finite_float)
    if (type(doc) is not dict or type(doc.get('schema')) is not int or doc['schema']!=1 or
            type(doc.get('day')) is not int or doc['day']!=day):
        raise ValueError('Invalid archive day')
    tiers=doc.get('tiers')
    if not isinstance(tiers,dict) or set(tiers)!={str(step) for step in ARCHIVE_STEPS}:
        raise ValueError('Invalid archive tiers')
    for step in ARCHIVE_STEPS:
        rows=tiers[str(step)]
        if not isinstance(rows,list) or len(rows)>86400//step:
            raise ValueError('Invalid archive bucket count')
        last=-1
        for row in rows:
            if not isinstance(row,dict) or not isinstance(row.get('aggregate'),dict):
                raise ValueError('Invalid archive row')
            bucket=row.get('bucket_start')
            ts=row.get('updated_at')
            if type(bucket) is not int or bucket%step or not day*86400<=bucket<(day+1)*86400 or bucket<=last:
                raise ValueError('Invalid archive bucket')
            if type(ts) not in (int,float) or not bucket<=ts<bucket+step:
                raise ValueError('Invalid archive timestamp')
            last=bucket
    return doc


def combine_aggregates(a,b):
    """Weighted by actual cycle counts, not by number of minute windows."""
    n,m=a['samples'],b['samples']
    if type(n) is not int or type(m) is not int or n<=0 or m<=0:
        raise ValueError('Invalid aggregate sample count')
    def extrema(x,y,fn):
        return y if x is None else x if y is None else fn(x,y)
    result=dict(samples=n+m,delay_samples=a['delay_samples']+b['delay_samples'])
    result['traffic_mean_mbps']=[(x*n+y*m)/(n+m) for x,y in zip(a['traffic_mean_mbps'],b['traffic_mean_mbps'])]
    for key,fn in (('traffic_peak_mbps',max),('limit_min_mbps',min),('limit_max_mbps',max)):
        result[key]=[extrema(x,y,fn) for x,y in zip(a[key],b[key])]
    for key in ('excess_rtt_peak_ms','raw_excess_rtt_peak_ms'):
        result[key]=extrema(a[key],b[key],max)
    return result


def append_archive(state,row):
    """Retain the single-observation contract for legacy callers."""
    append_archive_batch(state,[row])


def append_archive_batch(state,observations):
    """Commit one bounded batch of minute records with one replacement per UTC day run."""
    if type(observations) not in (list,tuple) or not 1<=len(observations)<=ARCHIVE_BATCH:
        raise ValueError('Invalid archive batch')
    groups=[]
    for row in observations:
        if type(row) is not dict:
            raise ValueError('Invalid archive observation')
        if 'aggregate' not in row:
            continue
        ts=row['updated_at']
        if type(ts) not in (int,float) or not math.isfinite(ts) or ts<0:
            raise ValueError('Invalid archive time')
        day=int(ts//86400)
        if not groups or groups[-1][0]!=day:
            groups.append((day,[]))
        groups[-1][1].append(row)
    for day,rows in groups:
        _append_archive_day(state,day,rows)


def _append_archive_day(state,day,observations):
    """Preserve both resolutions and all measured minutes, without repeated fsync."""
    path=archive_path(state,day)
    doc=archive_document(path,day)
    latest=doc['tiers']['900']
    # Preserve arrival order and ignore repeated/backward wall-clock records.
    changed=False
    tiers=[(step,doc['tiers'][str(step)]) for step in ARCHIVE_STEPS]
    # Only the existing tails can participate in a merge. Check them once
    # without changing stored rows if the batch starts in a later bucket.
    tails=[(activity_window(rows[-1]),resource_window(rows[-1])) if rows else (None,None)
           for _,rows in tiers]
    for row in observations:
        ts=row['updated_at']
        if latest and ts<=latest[-1]['updated_at']:
            continue
        projected=history_record(row)
        # Long-range charts never use process identity. Keep it in recent
        # history for same-session checks and omit it from new archive rows.
        projected.pop("worker_pid",None)
        projected.pop("supervisor_pid",None)
        # The long-range API projects neither executable version nor PIDs.
        # Recent session history retains these. Never omit a measured zero.
        projected.pop("version",None)
        if projected['excess_rtt_ms'] is None:
            del projected['excess_rtt_ms']
        activity=projected.get('activity_window')
        resources=projected.get('resource_window')
        # When both tiers opened on the same minute, they share the
        # exact same aggregate until the next quarter-hour boundary.
        prior=combined=prior_windows=merged_row=None
        for i,(step,rows) in enumerate(tiers):
            bucket=int(ts//step)*step
            # The last tier owns the temporary projection.
            item=projected if i==len(tiers)-1 else projected.copy()
            item['bucket_start']=bucket
            if rows and rows[-1]['bucket_start']==bucket:
                # Shared tails are immutable for this iteration. Reuse
                # only identical objects, never matching timestamps alone.
                old_activity,old_resources=tails[i]
                if (prior_windows is not None and old_activity is prior_windows[0]
                        and old_resources is prior_windows[1]):
                    for key in ("activity_window","resource_window"):
                        value=merged_row.get(key)
                        if value is None:
                            item.pop(key,None)
                        else:
                            item[key]=value
                else:
                    _merge_windows(old_activity,activity,old_resources,resources,item)
                    prior_windows=tails[i]
                    merged_row=item
                source=rows[-1]['aggregate']
                if combined is None or source is not prior:
                    prior=source
                    combined=combine_aggregates(source,item['aggregate'])
                item['aggregate']=combined
                rows[-1]=item
            else:
                rows.append(item)
            tails[i]=item.get('activity_window'),item.get('resource_window')
        changed=True
    if not changed:
        return
    # Preflight existing filenames; never remove unrelated files or symlinks.
    days=[]
    for candidate in Path(state).glob('history-day-*.json'):
        match=ARCHIVE_NAME.fullmatch(candidate.name)
        if match:
            days.append((int(match[1]),candidate))
    # A clock jump backwards must not evict newer history or grow past the cap.
    if days and day<max(d for d,_ in days)-ARCHIVE_DAYS+1:
        return
    keep=sorted({d for d,_ in days}|{day})[-ARCHIVE_DAYS:]
    expired=[p for d,p in days if d not in keep or d<day-ARCHIVE_DAYS+1]
    for old in expired:
        fd=history_file(old,os.O_RDONLY)
        os.close(fd)
    # Validate and serialize the replacement before removing any history.
    data=_history_encode(doc).encode('utf-8')
    if len(data)>ARCHIVE_BYTES:
        raise ValueError('Archive day exceeds size bound')
    # Trim before creating a new document to keep the file count bounded.
    for old in expired:
        old.unlink(missing_ok=True)
    _atomic_json_bytes(path,data,durable=True)


def archive_days(state,range_name,now=None):
    if range_name not in ARCHIVE_RANGES:
        raise ValueError('Unknown history range')
    duration,step=ARCHIVE_RANGES[range_name]
    now=time.time() if now is None else now
    start=now-duration
    for day in range(max(0,int(start//86400)),int(now//86400)+1):
        doc=archive_document(archive_path(state,day),day)
        # archive_document verifies strictly increasing buckets and day
        # membership. No timestamp can recur in a later validated day.
        selected=[row for row in doc['tiers'][str(step)] if start<=row['updated_at']<=now]
        del doc
        if selected:
            yield selected
        del selected


def read_archive(state,range_name,now=None):
    return list(chain.from_iterable(archive_days(state,range_name,now)))


class MetricsPublisher:
    def __init__(self,state):
        self.state=Path(state)
        self.last_history=-math.inf
        self.aggregate=HistoryAggregate()

    def publish(self,sample,now):
        atomic_json(self.state/'metrics.json',sample)
        if now-self.last_history>=HISTORY_PERIOD:
            self.last_history=now
            try:
                row=dict(sample)
                if self.aggregate.count:
                    row['aggregate']=self.aggregate.summary()
                append_history(self.state,row)
                try:
                    append_archive(self.state,row)
                except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:
                    emit(event='history_error',error='archive: '+str(exc))
            except (OSError,ValueError,TypeError,KeyError) as exc:
                emit(event='history_error',error=str(exc))
            finally:
                self.aggregate=HistoryAggregate()


AVAILABILITY_BATCH=20
AVAILABILITY_SLOTS=7*24*60
AVAILABILITY_CODES=frozenset('QMW?')
_AVAILABILITY_TEXT=re.compile(r'[QMW?]+')


def bounded_private_json(path,limit):
    return _decode_private_json(_bounded_private_bytes(path,limit))


def _bounded_private_bytes(path,limit):
    fd=history_file(path,os.O_RDONLY)
    try:
        # Most receipts and status files fit in one page. Probe EOF even
        # on short reads and never allocate the maximum for a tiny file.
        data=os.read(fd,min(limit+1,4096))
        if len(data)>limit:
            raise ValueError('Private JSON exceeds size limit')
        more=os.read(fd,min(limit+1-len(data),4096))
        if not more:
            return data
        buf=bytearray(data)
        while more:
            buf.extend(more)
            if len(buf)>limit:
                raise ValueError('Private JSON exceeds size limit')
            more=os.read(fd,min(limit+1-len(buf),65536))
        return bytes(buf)
    finally:
        os.close(fd)


def _decode_private_json(data):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError('Duplicate private JSON field')
            result[key]=value
        return result
    return json.loads(data,object_pairs_hook=unique)


def availability_document(state):
    """One bounded file; no routes, targets, identifiers or raw log messages."""
    try:
        row=bounded_private_json(Path(state)/'availability.json',16384)
    except FileNotFoundError:
        return None
    if (not isinstance(row,dict) or set(row)!={'schema','scope','first_minute','slots'} or
            type(row['schema']) is not int or row['schema']!=1 or
            not isinstance(row['scope'],str) or not re.fullmatch(r'[a-f0-9]{64}',row['scope']) or
            type(row['first_minute']) is not int or not 0<=row['first_minute']<=10**10 or
            not isinstance(row['slots'],str) or not 1<=len(row['slots'])<=AVAILABILITY_SLOTS or
            _AVAILABILITY_TEXT.fullmatch(row['slots']) is None):
        raise ValueError('Invalid availability history')
    return row


def availability_record(state,scope,now,code,*,prior=()):
    """Supervisor-only writer. Gaps are unknown, never extrapolated."""
    if (not isinstance(scope,str) or not re.fullmatch(r'[a-f0-9]{64}',scope) or
            type(now) not in (float,int) or not math.isfinite(now) or not 0<=now<60*10**10 or
            not isinstance(code,str) or code not in AVAILABILITY_CODES):
        raise ValueError('Invalid availability observation')
    minute=int(now//60)
    if (type(prior) is not tuple or len(prior)>=AVAILABILITY_BATCH or (prior and code!='Q') or
            any(type(n) is not int or n<0 for n in prior) or
            prior!=tuple(range(minute-len(prior),minute))):
        raise ValueError('Invalid availability batch')
    first=minute-len(prior)
    row=availability_document(state)
    if row is not None:
        last=row['first_minute']+len(row['slots'])-1
        if minute<=last: return False
    if row is None or row['scope']!=scope:
        slots=code*(minute-first+1)
    else:
        first=max(first,last+1)
        gap=first-last-1
        observed=minute-first+1
        missing=min(gap,AVAILABILITY_SLOTS-observed)
        # Bound the old prefix before appending, even after a long gap.
        old=row['slots']
        offset=max(0,len(old)+missing+observed-AVAILABILITY_SLOTS)
        slots=old[offset:]+('?'*missing+code*observed)
    atomic_json(Path(state)/'availability.json',
                dict(schema=1,scope=scope,first_minute=minute-len(slots)+1,slots=slots))
    return True


def availability_summary(state,now=None):
    """Counts sampled minutes, not estimated downtime or SLA."""
    now=time.time() if now is None else now
    row=availability_document(state)
    if row is None: return None
    minute=int(now//60)
    first=row['first_minute']
    last=first+len(row['slots'])-1
    if minute<last: return None
    result={}
    for name,n in (('day',1440),('week',AVAILABILITY_SLOTS)):
        start=minute-n+1
        offset=max(0,start-first)
        slots=row['slots']
        quorum=slots.count('Q',offset)
        missing=slots.count('M',offset)
        waiting=slots.count('W',offset)
        result[name]=dict(quorum=quorum,missing=missing,waiting=waiting,
                          unknown=n-quorum-missing-waiting)
    return result


ISOLATED_COUNTER_MAX=2**53-1  # exact integer range for JSON/JavaScript readers


LEARNED_ADVICE_PRESENT=frozenset(('exact_epoch_advice','source_matched_advice'))
LEARNED_ADVICE_EMPTY=frozenset(('missing','unreadable','invalid_schema','scope_changed',
    'expired_or_out_of_bounds','expired_or_invalidated'))


def valid_learned_advice(value):
    """Strict public advisory shape, no route, source, identity or authority."""
    if (type(value) is not dict or set(value)!={'target_kbit','reason','writable'} or
            type(value['target_kbit']) is not list or len(value['target_kbit'])!=2 or
            any(v is not None and (type(v) is not int or not 1<=v<=round(TECH_MAX*1000) or
                (v>=1000000 and v%1000!=0)) for v in value['target_kbit']) or
            type(value['reason']) is not str or type(value['writable']) is not bool):
        return False
    return value['reason'] in (LEARNED_ADVICE_PRESENT if any(
        v is not None for v in value['target_kbit']) else LEARNED_ADVICE_EMPTY)


def project_learned_advice(value):
    if not valid_learned_advice(value):
        return None
    return dict(target_mbps=[v/1000 if v is not None else None for v in value['target_kbit']],
                reason=value['reason'],writable=value['writable'])


def project_rate_writes(row):
    """Optional exact breakdown; old metrics have no such attribution."""
    value=row.get('rate_writes')
    if (type(value) is not dict or set(value)!={'sample','operating_resume','recovery_rollback'} or
            any(type(v) is not int or not 0<=v<=ISOLATED_COUNTER_MAX for v in value.values()) or
            type(row.get('writes_total')) is not int or sum(value.values())!=row['writes_total'] or
            type(row.get('samples_total')) is not int or value['sample']>row['samples_total'] or
            type(row.get('independently_confirmed_gains')) is not int or
            not 0<=row['independently_confirmed_gains']<=value['sample']):
        return None
    return dict(value)


NATIVE_ISSUES=('native_schema','native_echo','native_recovery','native_routes',
               'native_shaper','native_counters','native_shared_routes','native_coverage')


# Private, replaceable broker snapshot only. Layout IDs are immutable.
# Different optional counters may appear after the first shared route
# or sustained load. Never synthesize missing counters.
_NATIVE_BASE=(
    'state','rounds','reads','checks','fallbacks','echo_sent','echo_matched',
    'retry_cause','cli_echo_rounds','retry_attempts','recoveries','retry_seconds',
    'shaper_cli','echo_cli','shaper_fast_reads','transition_exits','route_entries',
    'route_entry_checks','route_exits','route_cpu_us','shaper_cpu_us','echo_cpu_us',
    'rule_reads','rule_checks','load_references','rule_wall_us','counter_wall_us',
    'fused_reads','address_reads','address_references','load_rounds','route_sets',
    'light_route_sets','light_cli_sets','transition_rounds','echo_c_rounds','echo_io_rounds')
_NATIVE_LAYOUTS=tuple(_NATIVE_BASE+tail for tail in (
    (),('long_rule_checks',),('light_shared_sets',),('long_rule_checks','light_shared_sets')))
OPERATION_FIELDS=('proof_calls','proof_cli','proof_verified','paired_primes',
                  'poll_cpu_us','commit_cpu_us','prime_cpu_us')
_NATIVE_LAYOUTS+=tuple(layout+OPERATION_FIELDS for layout in _NATIVE_LAYOUTS)
PROOF_REASONS=('inactive','recovery','adapter','anchor','warming','expired','clock')
PROOF_FIELDS=tuple('cli_'+reason for reason in PROOF_REASONS)
DETAIL_FIELDS=(*PROOF_FIELDS,'proof_renewed',*('child_'+k+'_us' for k in CHILD_KEYS))
_NATIVE_LAYOUTS+=tuple(layout+DETAIL_FIELDS for layout in _NATIVE_LAYOUTS[4:])
COMMIT_FIELDS=('entry_native','extra_native','poll_commands','commit_commands','prime_commands')
_NATIVE_LAYOUTS+=tuple(layout+COMMIT_FIELDS for layout in _NATIVE_LAYOUTS[8:])
_NATIVE_VALUES=tuple(itemgetter(*keys) for keys in _NATIVE_LAYOUTS)


def pack_native_light(value):
    # Common broker layout. itemgetter fails closed on any missing field.
    if len(value)==len(_NATIVE_LAYOUTS[-1]):
        try:
            return {'native_v1':[len(_NATIVE_LAYOUTS)-1,*_NATIVE_VALUES[-1](value)]}
        except KeyError:
            return value.copy()
    layout=int('long_rule_checks' in value)+2*int('light_shared_sets' in value)
    layout+=4*int('proof_calls' in value)+4*int('proof_renewed' in value)+4*int('entry_native' in value)
    if len(value)==len(_NATIVE_LAYOUTS[layout]):
        try:
            return {'native_v1':[layout,*_NATIVE_VALUES[layout](value)]}
        except KeyError:
            pass
    return value.copy()


def valid_proof_detail(value):
    return (sum(value[k] for k in PROOF_FIELDS)==value['proof_cli'] and
            value['proof_renewed']<=value['proof_verified'])


def project_native_light(row,*,trace=None):
    def reject(code='native_schema'):
        if trace is not None:
            trace.append(code)
        return None

    value=row.get('native_light')
    if type(value) is dict and 'native_v1' in value:
        fields=value['native_v1']
        if (len(value)!=1 or type(fields) is not list or not fields or
                type(fields[0]) is not int or not 0<=fields[0]<len(_NATIVE_LAYOUTS)):
            return reject()
        keys=_NATIVE_LAYOUTS[fields[0]]
        if len(fields)!=len(keys)+1:
            return reject()
        value=dict(zip(keys,fields[1:]))
    counters=('rounds','reads','checks','fallbacks')
    if type(value) is dict and 'retry_attempts' in value:
        counters+=('retry_attempts','recoveries','retry_seconds','shaper_cli','echo_cli','cli_echo_rounds','retry_cause')
    if type(value) is dict and 'load_rounds' in value:
        counters+=('load_rounds','route_sets')
    if type(value) is dict and 'address_reads' in value:
        if 'light_route_sets' not in value:
            return reject()
        counters+=('address_reads','address_references')
        if 'fused_reads' in value:
            counters+=('fused_reads',)
            if 'rule_reads' in value:
                counters+=('rule_reads','rule_checks','load_references','rule_wall_us','counter_wall_us')
    if type(value) is dict and 'light_route_sets' in value:
        if 'load_rounds' not in value:
            return reject()
        counters+=('light_route_sets','light_cli_sets')
        if 'light_shared_sets' in value:
            if 'address_reads' not in value:
                return reject()
            counters+=('light_shared_sets',)
    if type(value) is dict and 'route_entries' in value:
        if 'shaper_fast_reads' not in value:
            return reject()
        counters+=('route_entries','route_entry_checks','route_exits','route_cpu_us','shaper_cpu_us','echo_cpu_us')
        if 'proof_calls' in value:
            counters+=OPERATION_FIELDS
            if "proof_renewed" in value:
                counters+=DETAIL_FIELDS
                if 'entry_native' in value:
                    counters+=COMMIT_FIELDS
    if type(value) is dict and 'shaper_fast_reads' in value:
        if 'rule_reads' not in counters or 'transition_rounds' not in value:
            return reject()
        counters+=('shaper_fast_reads','transition_exits')
        if 'long_rule_checks' in value:
            counters+=('long_rule_checks',)
    if type(value) is dict and 'transition_rounds' in value:
        if 'echo_sent' not in value or 'load_rounds' not in value:
            return reject()
        counters+=('transition_rounds',)
    if type(value) is dict and 'echo_sent' in value:
        counters+=('echo_sent','echo_matched')
        if 'echo_c_rounds' in value:
            counters+=('echo_c_rounds',)
            if 'echo_io_rounds' in value:
                counters+=('echo_io_rounds',)
    if (type(value) is not dict or set(value)!={'state',*counters} or
            value['state'] not in ('cli','waiting','active','counter','echo','wan','setup','quorum') or
            any(type(value[k]) is not int or not 0<=value[k]<2**53 for k in counters)):
        return reject('native_schema')
    if 'proof_renewed' in value and not valid_proof_detail(value):
        return reject()
    if ('proof_calls' in value and (value['proof_cli']+value['proof_verified']>value['proof_calls']
            or value['paired_primes']>value['proof_calls'])):
        return reject()
    if (('echo_sent' in value and (value['echo_matched']>value['echo_sent'] or
                value.get('cli_echo_rounds',0)>value['rounds'] or
                value['echo_sent']<3*(value['rounds']-value.get('cli_echo_rounds',0)+value.get('transition_rounds',0)))) or
            value.get('echo_io_rounds',0)>value.get('echo_c_rounds',0) or
            3*value.get('echo_c_rounds',0)>value.get('echo_sent',0)):
        return reject('native_echo')
    if (value.get('retry_cause',0)>18 or
            value.get('retry_seconds',0)>900 or value.get('shaper_cli',0)+value.get('echo_cli',0)>1 or
            value.get('recoveries',0)>value.get('retry_attempts',0)):
        return reject('native_recovery')
    if (value.get('route_entry_checks',0)>value.get('route_entries',0) or
            value.get('route_entries',0)+value.get('route_exits',0)+2*value.get('load_rounds',0)>value.get('route_sets',0)):
        return reject('native_routes')
    if (value.get('shaper_fast_reads',0)>value.get('rule_reads',0)-value.get('rule_checks',0) or
            value.get('transition_exits',0)>value.get('transition_rounds',0) or
            value.get('rule_checks',0)>value.get('rule_reads',0) or
            value.get('long_rule_checks',0)>max(0,value.get('rule_checks',0)-1) or
            value.get('rule_reads',0)>10*value.get('rule_checks',0)+min(
                value.get('shaper_fast_reads',0),10*(max(0,value.get('rule_checks',0)-1)+value.get('long_rule_checks',0)))):
        return reject('native_shaper')
    if (value.get('load_references',0)>value['checks'] or
            value.get('fused_reads',0)>min(value.get('address_reads',0),value['reads']) or
            value.get('address_references',0)>value.get('address_reads',0) or
            ('address_reads' in value and value['address_reads']<value['light_route_sets']+value['route_sets']) or
            value.get('light_route_sets',0)>value['checks'] or
            value.get('light_cli_sets',0)>value.get('light_route_sets',0)):
        return reject('native_counters')
    # A CLI route check can reuse a validated WAN address. Count route
    # evidence, not ifconfig calls. The first light reference must be CLI.
    # Each newer reference can cover at most one non-CLI light set.
    shared=value.get('light_shared_sets',0)
    cli=value.get('light_cli_sets',0)
    if ((shared and (not cli or shared>min(value['light_route_sets']-cli,
                                          value['route_sets']+cli))) or
            value.get('light_route_sets',0)>3*(value.get('light_cli_sets',0)+value.get('light_shared_sets',0))+
                (2*max(0,value.get('light_cli_sets',0)+value.get('light_shared_sets',0)-1)
                 if 'address_reads' in value else 0)):
        return reject('native_shared_routes')
    if (value.get('load_rounds',0)>value['rounds'] or
            value.get('load_rounds',0)*2>value.get('route_sets',0) or
            value['checks']*2>value['reads'] or value['rounds']>value['reads'] or
            (value['state']=='active' and not value['rounds']) or
            (value['state']=='cli' and any(value[k] for k in counters))):
        return reject('native_coverage')
    return value.copy()


IO_FIELDS=('broker_inblock','broker_oublock','children_inblock','children_oublock',
           'supervisor_inblock','supervisor_oublock')


# Private, replaceable snapshot only. Never infer a missing supervisor
# counter as zero. Append-only layouts are distinguished by exact length.
_PUB_BASE=('metrics_replacements','minimum_interval_seconds','heartbeat_replacements',
           'heartbeat_refreshes','emit_bytes','broker_inblock','broker_oublock',
           'children_inblock','children_oublock')
_PUB_SUP=('supervisor_atomic_bytes','supervisor_emit_bytes',
          'supervisor_inblock','supervisor_oublock')
_PUB_SINKS=('metrics','heartbeat','recent','archive','other_atomic')
_PUB_LAYOUTS={len(_PUB_BASE)+len(_PUB_SINKS)+n:_PUB_BASE+_PUB_SUP[:n] for n in (0,2,4)}
_PUB_VALUES={keys:itemgetter(*keys) for keys in _PUB_LAYOUTS.values()}
_SINK_VALUES=itemgetter(*_PUB_SINKS)


def pack_publication(value):
    keys=_PUB_LAYOUTS.get(len(value)-1+len(_PUB_SINKS))
    counts=value.get('write_bytes')
    if keys is None or type(counts) is not dict or counts.keys()!=WRITE_BYTES.keys() or len(counts)!=len(_PUB_SINKS):
        return value
    try:
        fields=[len(keys),*_PUB_VALUES[keys](value),*_SINK_VALUES(counts)]
    except KeyError:
        return value
    return {'io_v1':fields}


def project_publication(row):
    value=row.get('publication')
    if type(value) is dict and 'io_v1' in value:
        fields=value['io_v1']
        if len(value)!=1 or type(fields) is not list:
            return None
        keys=_PUB_LAYOUTS.get(len(fields)-1)
        if keys is None or type(fields[0]) is not int or fields[0]!=len(keys):
            return None
        value=dict(zip(keys,fields[1:]))
        value['write_bytes']=dict(zip(_PUB_SINKS,fields[1+len(keys):]))
    if (type(value) is not dict or set(value)-set(IO_FIELDS)-{'heartbeat_replacements','heartbeat_refreshes','write_bytes','emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes'}!={'metrics_replacements','minimum_interval_seconds'} or
            ('heartbeat_refreshes' in value and ('heartbeat_replacements' not in value or
                type(value['heartbeat_refreshes']) is not int or not 0<=value['heartbeat_refreshes']<2**53)) or
            type(value.get('heartbeat_replacements',0)) is not int or
            not 0<=value.get('heartbeat_replacements',0)<2**53 or
            type(value['metrics_replacements']) is not int or type(row.get('samples_total')) is not int or
            not 1<=value['metrics_replacements']<=row['samples_total'] or
            type(value['minimum_interval_seconds']) not in (int,float) or
            not 0<=value['minimum_interval_seconds']<=2):
        return None
    result=dict(value)
    for key in IO_FIELDS+('emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes'):
        if key in value and (type(value[key]) is not int or not 0<=value[key]<2**53):
            return None
    if 'write_bytes' in value:
        counts=value['write_bytes']
        if (type(counts) is not dict or counts.keys()!=WRITE_BYTES.keys() or
                any(type(n) is not int or not 0<=n<2**53 for n in counts.values())):
            return None
        result['write_bytes']=counts.copy()
    return result


# Private, replaceable snapshot only. Keep the v1 order fixed even if the
# public command inventory grows. No default zeros or partial projections.
_COMMAND_V1=('route','ifconfig','netstat','ping','ipfw')
_COMMAND_VALUES=itemgetter(*_COMMAND_V1)
_WRITES_V1=('sample','operating_resume','recovery_rollback')
_WRITE_VALUES=itemgetter(*_WRITES_V1)
_RATES_V1=('limit_mbps','traffic_mbps')
_RATES_VALUES=itemgetter(*_RATES_V1)
_PROGRESS_V1=('samples_total','writes_total','independently_confirmed_gains')
_PROGRESS_VALUES=itemgetter(*_PROGRESS_V1)
_USAGE_V1=('worker_elapsed_seconds','worker_cpu_seconds','snapshot_interval_seconds')
_USAGE_VALUES=itemgetter(*_USAGE_V1)
_LATENCY_V1=('excess_rtt_ms','raw_excess_rtt_ms','baseline_ready','probe_quorum','probe_replies')
_LATENCY_VALUES=itemgetter(*_LATENCY_V1)
_PROBES_V1=('probe_attempts','probe_no_reply_pct','rtt_variation_ms','increase_allowed')
_PROBE_VALUES=itemgetter(*_PROBES_V1)
_OBS_V1=('full_samples','idle_samples','last_full','low_demand_samples','last_low_demand')
_OBS_VALUES={n:itemgetter(*_OBS_V1[:n]) for n in (3,5)}


def pack_command_costs(row):
    counts=row.get('subprocess_calls_total')
    wall=row.get('subprocess_wall_seconds_total')
    if (type(counts) is not dict or type(wall) is not dict or
            len(counts)!=5 or len(wall)!=5 or 'commands_v1' in row):
        return row
    try:
        values=[*_COMMAND_VALUES(counts),*_COMMAND_VALUES(wall)]
    except KeyError:
        return row
    packed=row.copy()
    del packed['subprocess_calls_total'],packed['subprocess_wall_seconds_total']
    packed['commands_v1']=values
    # Reuse the detached copy. Keep unknown shapes named and untouched.
    obs=row.get('observation')
    probes=row.get('probe_stats')
    if (type(obs) is dict and len(obs) in _OBS_VALUES and type(probes) is dict
            and len(probes)==4 and 'signals_v1' not in row):
        try:
            signals=[*_PROBE_VALUES(probes),*_OBS_VALUES[len(obs)](obs)]
        except KeyError:
            return packed
        del packed['probe_stats'],packed['observation']
        packed['signals_v1']=signals
        if 'rates_v1' not in row and 'limit_mbps' in row and 'traffic_mbps' in row:
            packed['rates_v1']=list(_RATES_VALUES(row))
            del packed['limit_mbps'],packed['traffic_mbps']
        if 'progress_v1' not in row:
            try:
                packed['progress_v1']=list(_PROGRESS_VALUES(row))
            except KeyError:
                pass
            else:
                for key in _PROGRESS_V1:
                    del packed[key]
        if 'latency_v1' not in row:
            try:
                packed['latency_v1']=list(_LATENCY_VALUES(row))
            except KeyError:
                pass
            else:
                for key in _LATENCY_V1:
                    del packed[key]
        advice=row.get('learned_advice')
        if (type(advice) is dict and len(advice)==3 and 'advice_v1' not in row
                and type(advice.get('target_kbit')) is list and len(advice['target_kbit'])==2
                and 'reason' in advice and 'writable' in advice):
            packed['advice_v1']=[*advice['target_kbit'],advice['reason'],advice['writable']]
            del packed['learned_advice']
        if 'usage_v1' not in row:
            try:
                packed['usage_v1']=list(_USAGE_VALUES(row))
            except KeyError:
                pass  # incomplete groups stay named
            else:
                del packed['worker_elapsed_seconds'],packed['worker_cpu_seconds'],packed['snapshot_interval_seconds']
        writes=row.get('rate_writes')
        totals=row.get('traffic_sample_sum_milli_mbps')
        if (type(writes) is dict and len(writes)==3 and type(totals) is list
                and len(totals)==2 and 'totals_v1' not in row):
            try:
                packed['totals_v1']=[*_WRITE_VALUES(writes),*totals]
            except KeyError:
                return packed
            del packed['rate_writes'],packed['traffic_sample_sum_milli_mbps']
    return packed


def expand_command_costs(row):
    """Expand structure only. Consumers still validate types, bounds and pairs."""
    if type(row) is not dict or 'commands_v1' not in row:
        if type(row) is dict and ('signals_v1' in row or 'rates_v1' in row or 'progress_v1' in row or 'totals_v1' in row or
                'usage_v1' in row or 'advice_v1' in row or 'latency_v1' in row):
            return None
        return row
    values=row['commands_v1']
    if (type(values) is not list or len(values)!=10 or
            'subprocess_calls_total' in row or 'subprocess_wall_seconds_total' in row):
        return None
    result=row.copy()
    if 'signals_v1' in row:
        signals=result.pop('signals_v1')
        if (type(signals) is not list or len(signals) not in (7,9) or
                'observation' in row or 'probe_stats' in row):
            return None
        result['probe_stats']=dict(zip(_PROBES_V1,signals[:4],strict=True))
        result['observation']=dict(zip(_OBS_V1[:len(signals)-4],signals[4:],strict=True))
    if 'rates_v1' in row:
        rates=result.pop('rates_v1')
        if ('signals_v1' not in row or type(rates) is not list or len(rates)!=2
                or 'limit_mbps' in row or 'traffic_mbps' in row):
            return None
        result['limit_mbps'],result['traffic_mbps']=rates
    if 'progress_v1' in row:
        progress=result.pop('progress_v1')
        if ('signals_v1' not in row or type(progress) is not list or len(progress)!=3
                or any(k in row for k in _PROGRESS_V1)):
            return None
        result.update(zip(_PROGRESS_V1,progress))
    if 'latency_v1' in row:
        latency=result.pop('latency_v1')
        if ('signals_v1' not in row or type(latency) is not list or len(latency)!=5
                or any(k in row for k in _LATENCY_V1)):
            return None
        result.update(zip(_LATENCY_V1,latency,strict=True))
    if 'advice_v1' in row:
        advice=result.pop('advice_v1')
        if ('signals_v1' not in row or type(advice) is not list or len(advice)!=4
                or 'learned_advice' in row):
            return None
        result['learned_advice']=dict(target_kbit=advice[:2],reason=advice[2],writable=advice[3])
    if 'usage_v1' in row:
        usage=result.pop('usage_v1')
        if ('signals_v1' not in row or type(usage) is not list or len(usage)!=3 or
                any(k in row for k in _USAGE_V1)):
            return None
        result.update(zip(_USAGE_V1,usage,strict=True))
    if 'totals_v1' in row:
        totals=result.pop('totals_v1')
        if ('signals_v1' not in row or type(totals) is not list or len(totals)!=5 or
                'rate_writes' in row or 'traffic_sample_sum_milli_mbps' in row):
            return None
        result['rate_writes']=dict(zip(_WRITES_V1,totals[:3],strict=True))
        result['traffic_sample_sum_milli_mbps']=totals[3:]
    del result['commands_v1']
    result['subprocess_calls_total']=dict(zip(_COMMAND_V1,values[:5],strict=True))
    result['subprocess_wall_seconds_total']=dict(zip(_COMMAND_V1,values[5:],strict=True))
    return result


def isolated_metrics(state,status,now,*,trace=None,display_only=False):
    """Select only a matching broker session, never fall back to stale legacy data."""
    if trace is not None: trace.append('status')
    if (status.get('runtime')!='isolated' or status.get('phase')!='running' or
            status.get('version')!=VERSION or
            type(status.get('updated_at')) not in (int,float) or
            not 0<=now-status['updated_at']<=30):
        return None
    session=status.get('runtime_session')
    if type(session) is not str or not re.fullmatch(r'[0-9a-f]{64}',session):
        return None
    if trace is not None: trace.append('envelope')
    envelope=bounded_private_json(state/'isolated-metrics.json',65536)
    if trace is not None: trace.append('heartbeat')
    heartbeat=bounded_private_json(state/'heartbeat',4096)
    if trace is not None: trace.append('session_or_heartbeat')
    if (set(envelope)!={'schema','session','broker_pid','supervisor_pid','metrics',
                        'observed_rates_kbit','probe_quality'} or
            type(envelope['schema']) is not int or envelope['schema']!=1 or
            envelope['session']!=session or
            type(heartbeat) is not dict or type(heartbeat.get('schema')) is not int or
            type(heartbeat.get('broker_pid')) is not int or
            heartbeat!=dict(schema=1,session=session,broker_pid=envelope['broker_pid']) or
            not 0<=now-(state/'heartbeat').lstat().st_mtime<=30):
        return None
    if trace is not None: trace.append('process')
    for key,status_key in (('broker_pid','worker_pid'),('supervisor_pid','supervisor_pid')):
        pid=envelope[key]
        if type(pid) is not int or pid<=1 or pid!=status.get(status_key):
            return None
        os.kill(pid,0)
    if envelope['broker_pid']==envelope['supervisor_pid']:
        return None
    if trace is not None: trace.append('sample')
    row=expand_command_costs(envelope['metrics'])
    keys={'schema','version','updated_at','mode','limit_mbps','traffic_mbps',
          'excess_rtt_ms','raw_excess_rtt_ms','baseline_ready','probe_quorum',
          'samples_total','writes_total','independently_confirmed_gains'}
    def number(v,cap):
        return type(v) in (int,float) and 0<=v<=cap and math.isfinite(v)
    def pair(v,cap):
        return type(v) is list and len(v)==2 and all(number(x,cap) for x in v)
    extra={'probe_replies','probe_stats','worker_elapsed_seconds','worker_cpu_seconds','snapshot_interval_seconds'}
    if (type(row) is not dict or set(row)-{'observation','learned_advice','traffic_sample_sum_milli_mbps','rate_writes','publication','native_light'} not in (keys,keys|extra,keys|extra|{'subprocess_calls_total'},
                keys|extra|{'subprocess_calls_total','subprocess_wall_seconds_total'}) or
            type(row['schema']) is not int or row['schema']!=1 or
            row['version']!=VERSION or row['mode']!='apply_service' or
            not number(row['updated_at'],2**53) or not 0<=now-row['updated_at']<=25 or
            not pair(row['limit_mbps'],TECH_MAX) or min(row['limit_mbps'])<=0 or
            not pair(row['traffic_mbps'],100000) or
            any(row[k] is not None and not number(row[k],60000)
                for k in ('excess_rtt_ms','raw_excess_rtt_ms')) or
            type(row['baseline_ready']) is not bool or row['probe_quorum'] is not True or
            type(envelope['probe_quality']) is not bool or
            any(type(row[k]) is not int or not 0<=row[k]<=ISOLATED_COUNTER_MAX
                for k in ('samples_total','writes_total','independently_confirmed_gains')) or
            not 1<=row['samples_total'] or
            not row['independently_confirmed_gains']<=row['writes_total']):
        return None
    if trace is not None: trace.append('writes')
    write_counts=project_rate_writes(row)
    if 'rate_writes' in row:
        if write_counts is None:
            return None
        sample_writes=write_counts['sample']
    else:
        sample_writes=row['writes_total']
        if sample_writes>row['samples_total']:
            return None
    if trace is not None: trace.append('native')
    if 'native_light' in row:
        issues=[]
        native=project_native_light(row,trace=issues)
        if native is not None:
            row['native_light']=native
        else:
            if trace is not None:
                trace.extend(issues)
            if not display_only:
                return None
            # Only the read-only overview can omit this optional group.
            # Continue validating all other fields and the observed rates.
            row=dict(row,native_issue=issues[-1])
            del row['native_light']
    if trace is not None: trace.append('publication')
    if 'publication' in row:
        publication=project_publication(row)
        if publication is None:
            return None
        row['publication']=publication
    if trace is not None: trace.append('advice')
    if 'learned_advice' in row and not valid_learned_advice(row['learned_advice']):
        return None
    if trace is not None: trace.append('traffic')
    if 'traffic_sample_sum_milli_mbps' in row:
        totals=row['traffic_sample_sum_milli_mbps']
        if (type(totals) is not list or len(totals)!=2 or
                any(type(v) is not int or not round(last*1000)<=v<=min(2**53-1,row['samples_total']*100000000)
                    for v,last in zip(totals,row['traffic_mbps']))):
            return None
    if trace is not None: trace.append('observation')
    if 'observation' in row:
        obs=row['observation']
        basic={'full_samples','idle_samples','last_full'}
        extended=basic|{'low_demand_samples','last_low_demand'}
        if type(obs) is not dict or set(obs) not in (basic,extended):
            return None
        low=obs.get('low_demand_samples',0)
        last_low=obs.get('last_low_demand',False)
        if (type(obs['last_full']) is not bool or type(last_low) is not bool or
                (obs['last_full'] and last_low) or
                any(type(v) is not int or not 0<=v<=ISOLATED_COUNTER_MAX
                    for v in (obs['full_samples'],obs['idle_samples'],low)) or
                obs['full_samples']+obs['idle_samples']+low!=row['samples_total'] or
                obs['full_samples']<sample_writes or
                (obs['full_samples'] if obs['last_full'] else low if last_low else obs['idle_samples'])<1):
            return None
    if trace is not None: trace.append('commands')
    if 'subprocess_calls_total' in row:
        calls=row['subprocess_calls_total']
        if (type(calls) is not dict or set(calls)!={'route','ifconfig','netstat','ping','ipfw'} or
                any(type(v) is not int or not 0<=v<=ISOLATED_COUNTER_MAX for v in calls.values())):
            return None
    if 'subprocess_wall_seconds_total' in row:
        durations=row['subprocess_wall_seconds_total']
        if (type(durations) is not dict or set(durations)!=set(NATIVE_COMMANDS) or
                any(not number(v,10**10) for v in durations.values()) or
                any(row['subprocess_calls_total'][k]==0 and v!=0 for k,v in durations.items())):
            return None
    if trace is not None: trace.append('probes')
    if extra<=set(row):
        stats=row['probe_stats']
        # Only the read-only chart may omit a broken optional variation.
        # All other consumers, including health, keep strict validation.
        if (display_only and type(stats) is dict and stats.get('rtt_variation_ms') is not None
                and not number(stats['rtt_variation_ms'],60000)):
            stats=dict(stats,rtt_variation_ms=None)
            row=dict(row,probe_stats=stats)
        if (type(row['probe_replies']) is not int or not 2<=row['probe_replies']<=3 or
                type(row['snapshot_interval_seconds']) is not int or row['snapshot_interval_seconds']!=1 or
                any(row[k] is not None and not number(row[k],10**10)
                    for k in ('worker_elapsed_seconds','worker_cpu_seconds')) or
                type(stats) is not dict or set(stats)!={'probe_attempts','probe_no_reply_pct','rtt_variation_ms','increase_allowed'} or
                type(stats['probe_attempts']) is not int or not 3<=stats['probe_attempts']<=360 or stats['probe_attempts']%3 or
                not number(stats['probe_no_reply_pct'],100) or
                (stats['rtt_variation_ms'] is not None and not number(stats['rtt_variation_ms'],60000)) or
                type(stats['increase_allowed']) is not bool or stats['increase_allowed']!=envelope['probe_quality']):
            return None
    if trace is not None: trace.append('rates')
    observed=envelope['observed_rates_kbit']
    if (type(observed) is not list or len(observed)!=2 or
            any(type(v) is not int or not 1<=v<=round(TECH_MAX*1000) for v in observed)):
        return None
    # worker_pid is the managed broker PID in the existing health contract.
    # No worker-provided fields, session secret or process data reach overview.project.
    return dict(row,worker_pid=envelope['broker_pid'],supervisor_pid=envelope['supervisor_pid'],
                profile=status.get('profile') if status.get('profile') in PROFILES else None)


def load_metrics(state_dir, now=None, *, display_only=False):
    """Only return a fresh snapshot from the currently reported live worker."""
    state=Path(state_dir)
    now=time.time() if now is None else now
    try:
        status=bounded_private_json(state/'status.json',16384)
        runtime=status.get('runtime','legacy')
        if runtime=='isolated':
            return isolated_metrics(state,status,now,display_only=display_only)
        if runtime!='legacy':
            return None
        sample=bounded_private_json(state/'metrics.json',65536)
        if (status.get('phase')!='running' or sample.get('schema')!=1 or
            status.get('version')!=VERSION or sample.get('version')!=VERSION or
            status.get('worker_pid')!=sample.get('worker_pid') or
            status.get('supervisor_pid')!=sample.get('supervisor_pid') or
            not 0<=now-status['updated_at']<=30 or not 0<=now-sample['updated_at']<=25 or
            not 0<=now-(state/'heartbeat').stat().st_mtime<=30):
            return None
        for key in ('worker_pid','supervisor_pid'):
            if type(sample[key]) is not int or sample[key]<=1:
                return None
            os.kill(sample[key],0)
        return sample
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        return None


HEALTH_WAIT_REASONS=frozenset(('setup_required','interface_discovery','shaper_readiness',
    'route_readiness','counter_readiness','probe_quorum_pending','probe_quorum_lost',
    'route_changed','wan_no_ipv4','probe_route_mismatch','route_check_failed','wan_unverified'))


def isolated_pause_reason(state,status,now):
    """Return the allowlisted reason only for a fresh heartbeat from the selected paused broker."""
    try:
        session=status.get('runtime_session')
        broker=status.get('worker_pid')
        supervisor=status.get('supervisor_pid')
        if (status.get('runtime')!='isolated' or status.get('phase')!='running' or
                status.get('version')!=VERSION or
                type(status.get('updated_at')) not in (int,float) or
                not 0<=now-status['updated_at']<=30 or
                type(session) is not str or not re.fullmatch(r'[0-9a-f]{64}',session) or
                type(broker) is not int or type(supervisor) is not int or
                min(broker,supervisor)<=1 or broker==supervisor):
            return None
        state=Path(state)
        row=bounded_private_json(state/'isolated-pause.json',4096)
        heartbeat=bounded_private_json(state/'heartbeat',4096)
        if (set(row)!={'schema','session','broker_pid','supervisor_pid','reason','started_at'} or
                type(row['schema']) is not int or row['schema']!=1 or
                row['session']!=session or type(row['broker_pid']) is not int or
                row['broker_pid']!=broker or type(row['supervisor_pid']) is not int or
                row['supervisor_pid']!=supervisor or row['reason'] not in ('probe_quorum_lost','config_lock_busy','wan_route_unavailable','firewall_reload_pending','controller_recovery') or
                type(row['started_at']) not in (int,float) or not 0<=now-row['started_at']<=10**10 or
                type(heartbeat.get('schema')) is not int or type(heartbeat.get('broker_pid')) is not int or
                heartbeat!=dict(schema=1,session=session,broker_pid=broker) or
                not 0<=now-(state/'heartbeat').lstat().st_mtime<=30):
            return None
        os.kill(broker,0)
        os.kill(supervisor,0)
        return row['reason']
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        return None


def isolated_pause(state,status,now):
    return isolated_pause_reason(state,status,now) is not None


def runtime_health(state_dir,now=None):
    """Read only local state. No live probe, shaper mutation or health promise."""
    state=Path(state_dir)
    now=time.time() if now is None else now
    result=dict(schema=1,version=VERSION,state='unknown',ready=False,
                phase=None,wait_reason=None,probe_quorum=None,baseline_ready=None)
    for name,label in (('upgrade-pending.json','upgrade_pending'),('reload-pending.json','reload_pending')):
        path=state/name
        if path.exists() or path.is_symlink():
            return dict(result,state=label)
    # A recovery receipt is normal during active regulation. Only use this
    # diagnostic when we cannot establish a fresh status, never to authorize
    # restoration, discard a receipt, or declare the supervisor stopped.
    recovery=state/'recovery.json'
    if recovery.exists() or recovery.is_symlink():
        result['state']='recovery_present'
    try:
        row=bounded_private_json(state/'status.json',16384)
        phase=row.get('phase')
        updated=row.get('updated_at')
        if (row.get('version')!=VERSION or type(updated) not in (int,float) or
                not 0<=now-updated<=30 or phase not in ('starting','waiting_wan','running','fault','stopped')):
            return result
        if phase in ('fault','stopped'):
            # A recent terminal report is not proof of current process state.
            return dict(result,state='reported_'+phase,phase=phase)
        pid=row.get('supervisor_pid')
        if type(pid) is not int or pid<=1:
            return result
        os.kill(pid,0)
        result['phase']=phase
        if phase!='running':
            reason=row.get('wait_reason')
            return dict(result,state=phase,wait_reason=reason if isinstance(reason,str) and reason in HEALTH_WAIT_REASONS else None)
        sample=load_metrics(state,now)
        if (sample is None or sample.get('supervisor_pid')!=pid or
                sample.get('worker_pid')!=row.get('worker_pid')):
            pause_reason=isolated_pause_reason(state,row,now)
            if pause_reason is not None:
                return dict(result,state='degraded',wait_reason=pause_reason,
                            probe_quorum=False if pause_reason=='probe_quorum_lost' else None,
                            baseline_ready=False)
            return dict(result,state='waiting_metrics')
        quorum=sample.get('probe_quorum')
        baseline=sample.get('baseline_ready')
        if type(quorum) is not bool or type(baseline) is not bool:
            return dict(result,state='waiting_metrics')
        status='no_quorum' if not quorum else 'calibrating' if not baseline else 'ready'
        return dict(result,state=status,ready=status=='ready',probe_quorum=quorum,baseline_ready=baseline)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        return result


def wait_runtime_health(state,seconds):
    end=time.monotonic()+seconds
    while True:
        health=runtime_health(state)
        remaining=end-time.monotonic()
        if health['ready'] or health['state'] in ('reported_fault','upgrade_pending','reload_pending') or remaining<=0:
            return health
        time.sleep(min(1,remaining))


def influx_metrics(sample):
    """Local Influx line protocol export. No networking or stored credentials."""
    lines=['adaptive_sqm_health up='+str(int(sample is not None))+'i']
    if sample is None:
        return '\n'.join(lines)+'\n'
    ts=sample.get('updated_at')
    if type(ts) not in (int,float) or not math.isfinite(ts) or not 0<=ts<9223372036:
        raise ValueError('Invalid metrics timestamp')
    whole=int(ts)
    timestamp=str(whole*1000000000+round((ts-whole)*1000000000))
    def emit_line(measurement,fields,tag=''):
        # All keys and tag names are fixed; address tags are canonical IPv4 only.
        values=[k+'='+str(float(v)) for k,v in fields.items()
                if type(v) in (int,float) and math.isfinite(v)]
        if values:
            lines.append(measurement+tag+' '+','.join(values)+' '+timestamp)
    fields={k:sample.get(k) for k in ('excess_rtt_ms','raw_excess_rtt_ms','probe_replies',
        'snapshot_interval_seconds','worker_elapsed_seconds','worker_cpu_seconds',
        'samples_total','missed_quorum_total','writes_total')}
    for key in ('baseline_ready','probe_quorum'):
        if type(sample.get(key)) is bool:
            fields[key]=int(sample[key])
    stats=sample.get('probe_stats',{})
    for key in ('probe_attempts','probe_no_reply_pct','rtt_variation_ms'):
        fields[key]=stats.get(key)
    if type(stats.get('increase_allowed')) is bool:
        fields['probe_increase_allowed']=int(stats['increase_allowed'])
    windows=sample.get('latency_windows',{})
    for seconds in (10,30,120):
        fields['excess_rtt_p90_'+str(seconds)+'s_ms']=windows.get('rtt_p90_'+str(seconds)+'s')
    for command in ('ipfw','ping','netstat','route','ifconfig'):
        fields['calls_'+command]=sample.get('subprocess_calls_total',{}).get(command)
    episodes=sample.get('quorum_episodes',{})
    for key in ('completed','completed_seconds','last_seconds','longest_seconds','ongoing_seconds'):
        fields['quorum_episode_'+key]=episodes.get(key)
    emit_line('adaptive_sqm',fields)
    for i,direction in enumerate(NAMES):
        fields={key:(sample.get(key) or [None,None])[i] for key in ('limit_mbps','traffic_mbps')}
        fields['observed_capacity_p90_mbps']=(windows.get('observed_capacity_p90_15m') or [None,None])[i]
        for key in ('sustained_latest_mbps','sustained_peak_15m_mbps','sustained_age_seconds','sustained_windows_15m'):
            values=windows.get(key)
            if isinstance(values,(list,tuple)) and len(values)==2: fields[key]=values[i]
        scale=windows.get('increase_scale')
        if isinstance(scale,list) and len(scale)==2: fields['increase_scale']=scale[i]
        trend=windows.get('sustained_decline')
        if isinstance(trend,list) and len(trend)==2 and type(trend[i]) is bool:
            fields['sustained_decline']=int(trend[i])
        queue=sample.get('queue_stats',{})
        rows=queue.get('directions',[])
        if len(rows)==2 and isinstance(rows[i],dict):
            for key in ('queued_packets','queued_bytes','drop_delta','packet_delta','interval_seconds'):
                fields['queue_'+key]=rows[i].get(key)
            fields['queue_age_seconds']=queue.get('age_seconds')
        emit_line('adaptive_sqm_direction',fields,',direction='+direction)
    for host in sample.get('probe_targets',[]):
        host=str(ipaddress.IPv4Address(host))
        emit_line('adaptive_sqm_probe',{key:sample.get(key,{}).get(host) for key in ('rtt_ms','baseline_ms')},',target='+host)
    return '\n'.join(lines)+'\n'


def prometheus_metrics(sample):
    lines=['# TYPE adaptive_sqm_up gauge','adaptive_sqm_up '+str(int(sample is not None))]
    if sample is None:
        return '\n'.join(lines)+'\n'
    def add(name,value,labels='',kind='gauge'):
        if isinstance(value,(int,float)) and math.isfinite(value):
            metric='adaptive_sqm_'+name
            declaration='# TYPE '+metric+' '+kind
            if declaration not in lines: lines.append(declaration)
            lines.append(metric+labels+' '+str(float(value)))
    for field in ('limit_mbps','traffic_mbps'):
        for direction,value in zip(NAMES,sample[field]):
            add(field,value,'{direction="'+direction+'"}')
    for field in ('rtt_ms','baseline_ms'):
        for host in sample.get('probe_targets',[]):
            # Literal validated IPv4 addresses only; no arbitrary label text.
            host=str(ipaddress.IPv4Address(host))
            add(field,sample.get(field,{}).get(host),'{target="'+host+'"}')
    for field in ('excess_rtt_ms','raw_excess_rtt_ms','probe_replies','snapshot_interval_seconds','worker_elapsed_seconds','updated_at'):
        add(field,sample.get(field))
    add('baseline_ready',int(sample['baseline_ready']))
    add('probe_quorum',int(sample.get('probe_quorum',False)))
    for field in ('samples_total','missed_quorum_total','writes_total','worker_cpu_seconds'):
        add('worker_cpu_seconds_total' if field=='worker_cpu_seconds' else field,sample.get(field),kind='counter')
    calls=sample.get('subprocess_calls_total')
    if isinstance(calls,dict):
        for command in ('ipfw','ping','netstat','route','ifconfig'):
            add('subprocess_calls_total',calls.get(command,0),'{command="'+command+'"}','counter')
    stats=sample.get('probe_stats',{})
    for field in ('probe_attempts','probe_no_reply_pct','rtt_variation_ms'):
        add(field,stats.get(field))
    if type(stats.get('increase_allowed')) is bool:
        add('probe_increase_allowed',int(stats['increase_allowed']))
    windows=sample.get('latency_windows',{})
    for seconds in (10,30,120):
        add('excess_rtt_p90_ms',windows.get(f'rtt_p90_{seconds}s'),'{window="'+str(seconds)+'s"}')
    for direction,value in zip(NAMES,windows.get('observed_capacity_p90_15m') or []):
        add('observed_capacity_p90_mbps',value,'{direction="'+direction+'"}')
    for key in ('sustained_latest_mbps','sustained_peak_15m_mbps','sustained_age_seconds','sustained_windows_15m'):
        values=windows.get(key)
        if isinstance(values,(list,tuple)) and len(values)==2:
            for direction,value in zip(NAMES,values):
                add(key,value,'{direction="'+direction+'"}')
    episodes=sample.get('quorum_episodes',{})
    for key in ('completed','completed_seconds','last_seconds','longest_seconds','ongoing_seconds'):
        add('quorum_episode_'+key,episodes.get(key))
    scale=windows.get('increase_scale')
    if isinstance(scale,list) and len(scale)==2:
        for direction,value in zip(NAMES,scale): add('increase_scale',value,'{direction="'+direction+'"}')
    trend=windows.get('sustained_decline')
    if isinstance(trend,list) and len(trend)==2:
        for direction,value in zip(NAMES,trend):
            if type(value) is bool: add('sustained_decline',int(value),'{direction="'+direction+'"}')
    queue=sample.get('queue_stats',{})
    rows=queue.get('directions',[])
    if len(rows)==2:
        for direction,row in zip(NAMES,rows):
            if isinstance(row,dict):
                labels='{direction="'+direction+'"}'
                for key in ('queued_packets','queued_bytes','drop_delta','packet_delta','interval_seconds'):
                    add('queue_'+key,row.get(key),labels)
                add('queue_age_seconds',queue.get('age_seconds'),labels)
    return '\n'.join(lines)+'\n'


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
    add_measurement_arguments(parser)
    run_mode=parser.add_mutually_exclusive_group()
    run_mode.add_argument('--apply',action='store_true',help='explicit temporary active trial; restores initial rates on clean exit if ownership can be verified')
    run_mode.add_argument('--dry-run',action='store_true',help='read-only shaper monitoring (foreground default)')
    parser.add_argument('--interface',default='auto',help='auto or explicit WAN interface')
    diagnostics=parser.add_mutually_exclusive_group()
    diagnostics.add_argument('--history',type=int,metavar='ROWS',help='read up to 1440 historical samples; no live health claim')
    diagnostics.add_argument('--metrics',choices=('json','prometheus','influx'),help='read fresh local service metrics; no network listener')
    diagnostics.add_argument('--health',action='store_true',help='read supervisor and worker readiness; no live probes')
    parser.add_argument('--health-wait',type=int,default=0,help='wait up to 30 seconds for --health readiness')
    diagnostics.add_argument('--doctor',action='store_true',help='read-only route/shaper diagnostics; exit')
    diagnostics.add_argument('--inventory',action='store_true',help='read-only live shaper inventory for setup; exit')
    diagnostics.add_argument('--setup-plan',action='store_true',help='read-only persistent/live shaper setup preview; exit')
    diagnostics.add_argument('--create-plan',action='store_true',help='preview creation of disabled shaper objects on empty WAN')
    diagnostics.add_argument('--stage-shaper',action='store_true',help='explicitly stage disabled objects through native model')
    parser.add_argument('--logical-interface',help='logical OPNsense interface for creation')
    parser.add_argument('--initial-down',type=float,help='initial download Mbps for creation')
    parser.add_argument('--initial-up',type=float,help='initial upload Mbps for creation')
    parser.add_argument('--confirm-plan',help='confirmation token from --create-plan')
    diagnostics.add_argument('--setup-status',action='store_true',help='inspect provisioning receipt')
    diagnostics.add_argument('--reconcile-setup',action='store_true',help='reconcile interrupted enable/disable without changing native configuration')
    diagnostics.add_argument('--cancel-setup-plan',action='store_true',help='preview forgetting a pending creation only if original empty config is unchanged')
    diagnostics.add_argument('--cancel-pending-setup',action='store_true',help='cancel unchanged pending creation receipt with confirmation token')
    diagnostics.add_argument('--prepare-reload',action='store_true',help='verify stopped dedicated shaper and hold active starts before manual reload')
    diagnostics.add_argument('--finish-reload',action='store_true',help='verify unchanged shaper after manual reload and release hold')
    diagnostics.add_argument('--activation-plan',action='store_true',help='preview enabling staged objects')
    diagnostics.add_argument('--enable-staged',action='store_true',help='enable staged persistent objects, no reload')
    diagnostics.add_argument('--rollback-plan',action='store_true',help='preview disabling unfinalized staged objects')
    diagnostics.add_argument('--disable-staged',action='store_true',help='disable unfinalized staged objects, no reload')
    diagnostics.add_argument('--finalize-setup',action='store_true',help='verify manually applied setup and save binding')
    diagnostics.add_argument('--bind-existing',action='store_true',help='save a verified explicit UUID pair while stopped')
    diagnostics.add_argument('--clear-binding',action='store_true',help='remove saved UUID pair while stopped; return to named rules')
    parser.add_argument('--binding-token',help=argparse.SUPPRESS)
    parser.add_argument('--down-rule-uuid',help='explicit download rule UUID for setup or binding')
    parser.add_argument('--up-rule-uuid',help='explicit upload rule UUID for setup or binding')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm',help='private directory for cache and recovery journal')
    parser.add_argument('--persist',action='store_true',help='persist validated baseline and observed stable limits')
    parser.add_argument('--service',action='store_true',help='experimental continuous mode; use supervise.py')
    parser.add_argument('--recover',action='store_true',help='recover an interrupted active session using its journal')
    args=parser.parse_args()
    configure_targets(args.probe_targets)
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
    if not 0<=args.health_wait<=30 or (args.health_wait and not args.health):
        parser.error('--health-wait requires --health and 0–30 seconds')
    if args.health:
        if args.apply or args.recover or args.persist or args.service or args.dry_run:
            parser.error('health is a separate read-only operation')
        health=wait_runtime_health(args.state_dir,args.health_wait)
        print(json.dumps(health,allow_nan=False))
        return 0 if health['ready'] else 1
    if args.history is not None:
        if args.apply or args.recover or args.persist or args.service or args.dry_run or not 1<=args.history<=HISTORY_MAX_ROWS:
            parser.error('history requires 1–1440 rows and a separate read-only operation')
        print(json.dumps(dict(schema=1,period_seconds=HISTORY_PERIOD,records=read_history(args.state_dir,args.history)),allow_nan=False))
        return 0
    if args.metrics:
        if args.apply or args.recover or args.persist or args.service or args.dry_run:
            parser.error('metrics is a separate read-only operation')
        sample=load_metrics(args.state_dir)
        if args.metrics=='prometheus': print(prometheus_metrics(sample),end='')
        elif args.metrics=='influx': print(influx_metrics(sample),end='')
        else: print(json.dumps({'available':sample is not None,'sample':sample},indent=2,allow_nan=False))
        return 0 if sample is not None else 1
    if args.prepare_reload or args.finish_reload:
        if args.apply or args.recover or args.persist or args.service or args.dry_run or args.binding_token is not None or any(x is not None for x in (args.logical_interface,args.initial_down,args.initial_up,args.down_rule_uuid,args.up_rule_uuid,args.confirm_plan)):
            parser.error('reload handoff must be a separate operation')
        return reload_lifecycle(args.interface,args.state_dir,'begin' if args.prepare_reload else 'finish')
    lifecycle=next((name for flag,name in [(args.setup_status,'status'),(args.activation_plan,'preview'),(args.enable_staged,'enable'),(args.finalize_setup,'finalize'),(args.rollback_plan,'rollback_preview'),(args.disable_staged,'disable'),(args.reconcile_setup,'reconcile'),(args.cancel_setup_plan,'cancel_preview'),(args.cancel_pending_setup,'cancel_pending')] if flag),None)
    if lifecycle:
        if args.apply or args.recover or args.persist or args.service or args.dry_run or args.binding_token is not None or any(x is not None for x in (args.logical_interface,args.initial_down,args.initial_up,args.down_rule_uuid,args.up_rule_uuid)):
            parser.error('setup lifecycle must be a separate operation')
        if lifecycle not in ('enable','disable','cancel_pending') and args.confirm_plan is not None:
            parser.error('confirmation applies only to enable or disable')
        return setup_lifecycle(args.interface,args.state_dir,lifecycle,args.confirm_plan)
    creating=args.create_plan or args.stage_shaper
    if creating:
        if args.apply or args.recover or args.persist or args.service or args.dry_run or args.binding_token is not None or args.down_rule_uuid or args.up_rule_uuid:
            parser.error('creation must be a separate explicit operation')
        if not args.logical_interface or args.initial_down is None or args.initial_up is None:
            parser.error('creation requires logical interface and both initial rates')
        if args.create_plan:
            if args.confirm_plan is not None: parser.error('confirmation is for --stage-shaper only')
            print(json.dumps(read_creation_plan(args.interface,args.logical_interface,args.initial_down,args.initial_up),indent=2,allow_nan=False))
            return 0
        return stage_creation(args.interface,args.state_dir,args.logical_interface,args.initial_down,args.initial_up,args.confirm_plan)
    if any(x is not None for x in (args.logical_interface,args.initial_down,args.initial_up,args.confirm_plan)):
        parser.error('creation options require --create-plan or --stage-shaper')
    selected=None
    if args.down_rule_uuid is not None or args.up_rule_uuid is not None:
        if not (args.setup_plan or args.bind_existing) or not all(x and UUID_RE.fullmatch(x) for x in (args.down_rule_uuid,args.up_rule_uuid)):
            parser.error('both rule UUIDs are required for --setup-plan or --bind-existing')
        selected=(args.down_rule_uuid.lower(),args.up_rule_uuid.lower())
        if selected[0]==selected[1]: parser.error('rule UUIDs must be distinct')
    if args.bind_existing or args.clear_binding:
        if args.apply or args.recover or args.persist or args.service or args.dry_run or args.binding_token is not None:
            parser.error('binding changes must be a separate explicit operation')
        return change_binding(args.interface,args.state_dir,selected,clear=args.clear_binding)
    if args.setup_plan or args.inventory or args.doctor:
        configure_binding(args.state_dir)
    if args.setup_plan:
        if args.apply or args.recover or args.persist or args.service:
            parser.error('--setup-plan cannot be combined with apply, recover, persist or service')
        return setup_preview(args.interface,selected=selected or (binding_rules(BINDING) if BINDING else None))
    if args.inventory:
        if args.apply or args.recover or args.persist or args.service:
            parser.error('--inventory cannot be combined with apply, recover, persist or service')
        return inventory(args.interface)
    if args.doctor:
        if args.apply or args.recover or args.persist or args.service:
            parser.error('--doctor cannot be combined with apply, recover, persist or service')
        return doctor(args.interface,args.state_dir,floor_specs,caps,args.profile,
                      (args.increase_rtt,args.decrease_rtt,args.severe_rtt))
    mode='apply_service' if args.service else ('apply_trial' if args.apply else 'observe')
    lock=None
    if args.apply or args.recover or args.persist:
        lock=open_lock(WRITER_LOCK)
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    state_dir=private_dir(args.state_dir) if args.apply or args.persist or args.recover else None
    journal=state_dir/'recovery.json' if state_dir else None
    configure_binding(args.state_dir,args.binding_token)
    if args.apply:
        require_no_reload(state_dir)
        pending=state_dir/'upgrade-pending.json'
        if pending.exists() or pending.is_symlink():
            raise RuntimeError('Incomplete core upgrade; rerun installer')
        require_setup_finalized(args.state_dir)
    try:
        IFACE=select_interface(args.interface)
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        raise WANInterrupted(str(exc)) from exc
    if args.recover:
        emit(event='recovery',limit_mbps=restore_journal(journal)); return
    continuous = bool(os.environ.get('ADAPTIVE_SQM_SUPERVISED')) and args.duration == 0
    if args.apply and (journal.exists() or journal.is_symlink()) and not (continuous and journal_suspended(journal)):
        raise RuntimeError('Previous recovery journal exists; run --recover or inspect manually')
    route=checked_route()
    initial=snapshot(); current=initial
    if args.apply and continuous and journal_suspended(journal):
        current=initial=resume_pending_increase(journal,route,current,floor_specs,caps)
    # A same-route suspended session keeps its original floor anchor, not
    # the possibly reduced live rate. A new route starts a new epoch.
    floor_anchor=initial[1]
    if args.apply and continuous and journal_suspended(journal):
        saved=read_recovery(journal)
        floor_anchor=recovery_floor_anchor(saved,route,initial[1])
    floors=resolve_floors(floor_specs,floor_anchor)
    if args.apply and any(not f<=r<=(c if c is not None else TECH_MAX) for r,f,c in zip(initial[1],floors,caps)):
        raise ValueError('initial rates outside configured bounds')
    identity=normalized((initial[0],initial[2]))
    cache=read_cache(state_dir/'state.json',route,identity) if args.persist else None
    if args.apply:
        fallback=begin_journal(journal,route,initial,resume=continuous)
        initial=(initial[0],tuple(fallback),initial[2])
    last_snapshot=time.monotonic()
    last_metrics=-math.inf
    publisher=MetricsPublisher(state_dir) if continuous and args.persist else None
    samples=writes=missed=0
    probe_telemetry=ProbeTelemetry()
    queue_telemetry=QueueTelemetry()
    quorum_episodes=QuorumEpisodes()
    regulation=RegulationEvidence()
    last_route_check=time.monotonic()
    last_save=0.
    last_log=-math.inf
    heartbeat=os.environ.get("ADAPTIVE_SQM_HEARTBEAT")
    ctl=Controller(floors,caps,args.increase_rtt,args.decrease_rtt,args.severe_rtt)
    baseline={h:deque(maxlen=600) for h in TARGETS}
    recent=deque(maxlen=3)
    failures=0
    recovery_streak=0
    stop=False
    suspended=False
    write_in_progress=False
    def stop_handler(signum,frame):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,stop_handler)
    signal.signal(signal.SIGINT,stop_handler)
    emit(event='startup',version=VERSION,mode=mode,interface=IFACE,binding_policy='uuid' if BINDING else 'legacy_names',ids=current[0],limit_mbps=current[1],
         profile=args.profile,bounds_mbps=list(zip(floors,caps)),minimum_policy=['auto' if f is None else 'fixed' for f in floor_specs],thresholds_ms=[args.increase_rtt,args.decrease_rtt,args.severe_rtt],
         severe_by_direction_ms=ctl.severe, sample_interval_seconds=1, probe_targets=TARGETS, snapshot_interval_seconds=args.snapshot_interval)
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
                            if continuous or args.apply: raise WANInterrupted('WAN route changed','route_changed')
                            route=checked; cache=None; ctl.reset(); recent.clear(); probe_telemetry.rows.clear(); queue_telemetry.reset()
                            for v in baseline.values(): v.clear()
                    observed=current
                    if args.snapshot_interval==1 or time.monotonic()-last_snapshot>=args.snapshot_interval:
                        queue_rows=[]
                        observed=snapshot(queue_rows)
                        last_snapshot=time.monotonic()
                        queue_telemetry.observe(last_snapshot,observed,queue_rows)
                    change=shaper_change_kind(current,observed)
                    if change is not None:
                        if args.apply:
                            if continuous: checked_route(route)
                            emit(event='external_change', reason=change, expected_mbps=current[1], observed_mbps=observed[1], observed_ids=observed[0])
                            raise RuntimeError('External shaper change; ending active trial')
                        ctl.reset(); recent.clear(); cache=None; probe_telemetry.rows.clear(); queue_telemetry.reset()
                        current=observed
                        floors=resolve_floors(floor_specs,current[1]); ctl.floors=floors
                    rates=current[1]
                    counters=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    now=time.monotonic()
                    traffic=tuple((a-b)*8/1e6/(now-last_at) for a,b in zip(counters,last))
                    last,last_at=counters,now
                    if min(traffic)<0:
                        if continuous: raise WANInterrupted('Interface counters reset','interface_counters_reset')
                        raise ValueError('Interface counters reset')
                    rtts=dict(zip(TARGETS,pool.map(ping,TARGETS)))
                    samples+=1
                    probe_telemetry.add(rtts)
                    if sum(v is not None for v in rtts.values())<2:
                        missed+=1
                        if publisher is not None: publisher.aggregate.add(traffic,rates)
                        quorum_episodes.missing(now)
                        failures+=1; recovery_streak=0; recent.clear(); ctl.hist.clear()
                        ctl.feedback=None
                        ctl.capacity_evidence.interrupt()
                        queue_telemetry.reset()
                        if failures == 1 or failures == 5: emit(event='probe_quorum_missing', consecutive=failures, mode=mode)
                        if failures>=5 and (continuous or args.apply):
                            raise WANInterrupted('Probe quorum lost','probe_quorum_lost')
                        if continuous and args.persist and (failures==1 or now-last_metrics>=10):
                            last_metrics=now
                            try:
                                failed=metrics_sample(mode,args.profile,current,traffic,rtts,{h:None for h in TARGETS},None,None,False,ctl,start,samples,writes,missed,args.snapshot_interval,probe_telemetry.summary(),quorum_episodes=quorum_episodes.summary(now),regulation_stats=regulation.summary(now))
                                failed.update(reason='probe_quorum_missing',latency_windows={})
                                publisher.publish(failed,now)
                            except (OSError,ValueError,TypeError) as exc:
                                emit(event='metrics_error',error=str(exc))
                        continue  # no decisions, including probe rollback, without quorum
                    if failures:
                        checked_route(route)
                        recovery_streak+=1
                        if recovery_streak<2:
                            if publisher is not None: publisher.aggregate.add(traffic,rates)
                            continue  # two consecutive valid cycles before any decision
                        quorum_episodes.recovered(now)
                        emit(event='probe_quorum_restored', mode=mode, missed_samples=failures,
                             duration_seconds=quorum_episodes.last)
                        last_metrics=-math.inf
                        failures=0; recovery_streak=0
                    idle=all(t<(.05*r if spec is None else .10*min(r,f)) for t,r,f,spec in zip(traffic,rates,floors,floor_specs))
                    if idle:
                        for h,v in rtts.items():
                            if v is not None and (len(baseline[h])<5 or v<=percentile20(baseline[h])+15):
                                baseline[h].append(v)
                    if cache is not None and sum(len(v)>=5 for v in baseline.values())>=2:
                        matched=calibration_matches(cache['baseline'],baseline)
                        matches=len(matched)>=2
                        if matches:
                            for h in matched: baseline[h].extendleft(reversed(cache['baseline'][h]))
                            # Only restore retry timers for the same live rates.
                            # Never apply cached rates automatically.
                            try:
                                for i in range(2):
                                    if args.apply and len(matched)==len(TARGETS) and same_rates((rates[i],),(float(cache['last_observed_limits_mbps'][i]),)):
                                        remaining=float(cache['retry_until_epoch'][i])-time.time()
                                        if math.isfinite(remaining) and 0<remaining<=1800:
                                            ctl.blocked_until[i]=now+remaining
                            except (KeyError,TypeError,ValueError,IndexError): pass
                        emit(event='baseline_cache',accepted=matches,valid_samples=len(matched))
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
                    if publisher is not None: publisher.aggregate.add(traffic,rates,delay,raw)
                    decision=ctl.step(now,rates,traffic,delay,ready,raw=raw,
                                      probe_quality_ok=probe_telemetry.increase_allowed())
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
                        if args.apply and ctl.last_result['outcome']=='gain_observed':
                            j=read_recovery(journal); j.pop('unconfirmed_increase',None); atomic_json(journal,j)
                        if args.apply: regulation.outcome(ctl.last_result)
                        emit(event='probe_result',**ctl.last_result)
                    if ctl.feedback_result:
                        if args.apply: regulation.outcome(ctl.feedback_result,feedback=True)
                        emit(event='decrease_result',**ctl.feedback_result)
                    if args.apply and decision and not stop:
                        i,new,reason=decision
                        checked_route(route)
                        write_in_progress=True
                        next_rates=list(current[1]); next_rates[i]=new
                        j=read_recovery(journal); j['allowed']=[list(current[1]),next_rates]
                        if reason.startswith('increase_'):
                            j['unconfirmed_increase']={'direction':i,'before':list(current[1]),'after':next_rates}
                        atomic_json(journal,j)
                        current=write_rate(current,i,new)
                        checked_route(route)
                        queue_telemetry.reset()
                        if publisher is not None: publisher.aggregate.limits(current[1])
                        last_snapshot=time.monotonic()
                        writes+=1
                        j['allowed']=[list(current[1])]
                        if reason.startswith('rollback_probe_'): j.pop('unconfirmed_increase',None)
                        atomic_json(journal,j)
                        write_in_progress=False
                        regulation.written(now,decision)
                        ctl.applied(now,rates,decision)
                        # Keep per-target RTT filter across our own writes.
                        emit(event='applied',ids=current[0],limit_mbps=current[1],reason=decision[2])
                    if continuous and args.persist and now-last_metrics>=10:
                        last_metrics=now
                        try:
                            publisher.publish(metrics_sample(mode,args.profile,current,traffic,rtts,bases,delay,raw,ready,ctl,start,samples,writes,missed,args.snapshot_interval,probe_telemetry.summary(),
                                queue_telemetry.summary(time.monotonic(),args.snapshot_interval+2),quorum_episodes.summary(now),regulation.summary(now)),now)
                        except (OSError,ValueError,TypeError) as exc:
                            emit(event='metrics_error',error=str(exc))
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
                    ctl.reset();recent.clear();probe_telemetry.rows.clear();queue_telemetry.reset()
                    last=parse_counters(run('/usr/bin/netstat','-ibn','-I',IFACE))
                    last_at=time.monotonic()
    except WANInterrupted as exc:
        if write_in_progress:
            raise RuntimeError('WAN changed during uncommitted bandwidth write; guarded recovery required') from exc
        if not continuous and not args.apply: raise
        if args.apply:
            j=read_recovery(journal); j['suspended']=True; atomic_json(journal,j)
        suspended=True
        emit(event='wan_suspended',mode=mode,error=str(exc),reason=exc.reason)
    finally:
        if args.apply and not suspended and failures and not write_in_progress:
            j=read_recovery(journal); j['suspended']=True; atomic_json(journal,j)
            suspended=True
            emit(event='wan_suspended',mode=mode,error='Stopped before quorum recovery',reason='stop_without_quorum')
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
        emit(event='wan_unavailable',error=str(exc),reason=exc.reason); sys.exit(WAN_RETRY if os.environ.get('ADAPTIVE_SQM_SUPERVISED') else 1)
    except Exception as exc:
        emit(event='fatal',error=str(exc))
        sys.exit(1)

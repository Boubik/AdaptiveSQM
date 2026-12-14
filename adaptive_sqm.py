#!/usr/bin/env python3
"""AdaptiveSQM 1.16.0-rc5: multi-window adaptive SQM for OPNsense/FreeBSD."""
import argparse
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
IFACE = 'pppoe0'
BINDING = None
BINDING_PATH = None
BINDING_TOKEN = 'legacy'
WRITER_LOCK = '/var/run/adaptive_sqm_trial.lock'
VERSION = "1.16.0-rc5"
INCREASE_RTT = 20.
DECREASE_RTT = 30.
SEVERE_RTT = 50.


def run(*args, timeout=2):
    command=Path(args[0]).name
    with COMMAND_LOCK:
        COMMAND_COUNTS[command]=COMMAND_COUNTS.get(command,0)+1
    started=time.monotonic()
    try:
        return subprocess.check_output(args, text=True, timeout=timeout,
                                       stderr=subprocess.PIPE, env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin', 'LC_ALL':'C'})
    finally:
        if command in NATIVE_COMMANDS:
            elapsed=max(0.,time.monotonic()-started)
            with COMMAND_LOCK:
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


def parse_counters(text, iface=None):
    iface = iface or IFACE
    lines = text.splitlines()
    if not lines:
        raise ValueError('Missing counter header')
    header = lines[0].split()
    if header.count('Ibytes')!=1 or header.count('Obytes')!=1:
        raise ValueError('Ambiguous or missing counter header')
    rx, tx = header.index('Ibytes'), header.index('Obytes')
    matches=[]
    for line in lines[1:]:
        fields = line.split()
        if len(fields)>2 and fields[0]==iface and fields[2].startswith('<Link#'):
            if (len(fields)<=max(rx,tx) or
                    not re.fullmatch(r'<Link#[0-9]+>',fields[2]) or
                    any(not re.fullmatch(r'[0-9]{1,20}',fields[i]) for i in (rx,tx))):
                raise ValueError('Invalid AF_LINK counters')
            values=(int(fields[rx]),int(fields[tx]))
            if any(v>2**64-1 for v in values):
                raise ValueError('Invalid AF_LINK counters')
            matches.append(values)
    if len(matches)!=1:
        raise ValueError('Missing or ambiguous AF_LINK counters')
    return matches[0]


def parse_shaper(rules, queues, schedulers, iface=None, selected=None):
    iface = iface or IFACE
    # Resolve the actual active queue -> scheduler mapping, not a fixed ID.
    ids = []
    for i, (direction, name) in enumerate([('in','SQM_DOWN_QUEUE'), ('out','SQM_UP_QUEUE')]):
        comment = (re.escape(selected[i])+r'\s+[^\n]+') if selected else (r'[^\n]*\b'+name)
        matches = re.findall(r'^\d+\s+queue\s+(\d+)\s+ip from any to any '+direction+r' via '+re.escape(iface)+r'\s+//\s*'+comment+r'\s*$', rules, re.M)
        if len(matches) != 1:
            raise ValueError('Expected exactly one matching '+(selected[i] if selected else name)+' rule')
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


def emit(**fields):
    print(json.dumps({'ts': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                      **fields}, separators=(',', ':'), allow_nan=False), flush=True)


def snapshot(queue_stats=None,*,persistent_reader=None):
    rules = run('/sbin/ipfw', 'list')
    queues = run('/sbin/ipfw', 'queue', 'show')
    sched = run('/sbin/ipfw', 'sched', 'show')
    if BINDING_PATH is not None and binding_token(load_binding(BINDING_PATH))!=BINDING_TOKEN:
        raise RuntimeError('Saved binding changed during session; stop and inspect')
    if BINDING is None:
        result=snapshot_from_text(rules, queues, sched, IFACE)
        if queue_stats is not None: queue_stats.extend(parse_scheduler_stats(sched,result[0]))
        return result
    # The usual route identity guard runs separately; this snapshot validates
    # the physical interface match and the persistent relationship on every read.
    selected=binding_rules(BINDING)
    live,verified=_inventory_and_snapshot(rules,queues,sched,IFACE,(IFACE,)*len(TARGETS),selected)
    persistent=(read_persistent if persistent_reader is None else persistent_reader)()
    plan=setup_plan(persistent,live,selected)
    verify_binding(BINDING,plan)
    if verified is None:
        raise ValueError('Missing verified live shaper snapshot')
    ids,rates,signatures=verified
    # Journal/cache identity includes persistent UUIDs for explicit bindings.
    if queue_stats is not None: queue_stats.extend(parse_scheduler_stats(sched,ids))
    return ids,rates,tuple(sig+(BINDING_TOKEN,) for sig in signatures)


def snapshot_from_text(rules, queues, sched, iface, selected=None):
    ids, rates = parse_shaper(rules, queues, sched, iface, selected)
    signatures = []
    for i, sid in enumerate(ids):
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
        # Verify that the exclusive child is the exact rule selected for this
        # direction, not merely another child sharing the same scheduler.
        direction, name = [('in','SQM_DOWN_QUEUE'), ('out','SQM_UP_QUEUE')][i]
        comment = (re.escape(selected[i])+r'\s+[^\n]+') if selected else (r'[^\n]*\b'+name)
        if not re.fullmatch(r'\d+\s+queue\s+'+q+r'\s+ip from any to any '+direction+r' via '+re.escape(iface)+r'\s+//\s*'+comment+r'\s*',matching[0]):
            raise ValueError('Scheduler child does not match the selected rule')
        if not re.search(r'\bsched\s+'+str(sid)+r'\b',queue_line[0]):
            raise ValueError('Scheduler child has inconsistent queue mapping')
        if not re.match(r'^\d+:\s+[\d.]+\s+[KMG]bit/s\s+0 ms burst 0\s*$', block.splitlines()[0]):
            raise ValueError('Unexpected pipe delay or burst')
        signatures.append((param[1].strip(), q, matching[0], re.sub(r'\d+ flows', '<dynamic> flows', queue_line[0].strip())))
    return ids, rates, tuple(signatures)


def parse_scheduler_stats(text, ids):
    """Optional single unmasked aggregate DN_FLOW row; no raw flow data escapes."""
    blocks=re.split(r'(?m)(?=^\d+:\s)',text)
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


def _inventory_and_snapshot(rules, queues, sched, requested, probe_interfaces, selected=None):
    """Return a verified snapshot only from this exact native text triplet.

    Reuse the result within one observation; no cache across native reads.
    Public inventory output remains unchanged and never contains signatures.
    """
    all_rules = []
    for line in rules.splitlines():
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
    for block in re.split(r'(?m)(?=^\d+:\s)', sched):
        m = re.match(r'(\d+):\s+([\d.]+)\s+([KMG])bit/s', block)
        if not m:
            continue
        kind = re.search(r'\bsched\s+'+m[1]+r'\s+type\s+(\S+)', block)
        children = re.search(r'(?m)^\s*Children flowsets:\s*(.+)$', block)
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
        ids, rates, signatures = snapshot_from_text(rules, queues, sched, iface, selected)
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


def _parse_shaper_config(data):
    """Parse bounded configuration once, rejecting unsupported XML."""
    if len(data)>CONFIG_LIMIT or b'\x00' in data or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',data,re.I):
        raise ValueError('Unsupported or oversized configuration XML')
    try:
        root=ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError('Invalid configuration XML') from exc
    if root.tag!='opnsense':
        raise ValueError('Not an OPNsense configuration')
    return root


def persistent_shaper(data):
    """Project only the TrafficShaper fields needed for setup. Never export XML."""
    return _persistent_shaper_tree(_parse_shaper_config(data))


def _persistent_shaper_tree(root):
    models=root.findall('./OPNsense/TrafficShaper')
    if len(models)!=1:
        raise ValueError('Cannot verify a unique persistent TrafficShaper model')
    model=models[0]
    fields={
        'pipes': ('number','enabled','bandwidth','bandwidthMetric','scheduler','mask','delay','description','codel_enable','pie_enable'),
        'queues': ('number','enabled','pipe','mask','description','codel_enable','pie_enable'),
        'rules': ('enabled','target','interface','interface2','direction','proto','source','destination','source_not','destination_not','src_port','dst_port','iplen','dscp','sequence','description')
    }
    result={'model_version':model.get('version'),'pipes':[],'queues':[],'rules':[]}
    seen=set()
    for plural,keys in fields.items():
        nodes=model.findall(plural)
        if len(nodes)>1:
            raise ValueError('Duplicate TrafficShaper collection')
        if not nodes:
            continue
        numbers=set()
        for node in nodes[0]:
            uid=node.get('uuid','').lower()
            if node.tag!=plural[:-1] or not UUID_RE.fullmatch(uid) or uid in seen:
                raise ValueError('Unexpected or duplicate shaper object identity')
            seen.add(uid)
            row={'uuid':uid}
            for key in keys:
                matches=node.findall(key)
                if len(matches)>1 or (matches and len(matches[0])):
                    raise ValueError('Unexpected shaper field structure')
                row[key]=(matches[0].text or '').strip() if matches else ''
            if row['enabled'] not in ('0','1'):
                raise ValueError('Unknown shaper enabled state')
            row['enabled']=row['enabled']=='1'
            if plural!='rules':
                number=row['number']
                if not number.isdecimal() or not 1<=int(number)<=65535 or int(number) in numbers:
                    raise ValueError('Invalid or duplicate shaper number')
                row['number']=int(number)
                numbers.add(row['number'])
            for key in ('pipe','target'):
                if key in row:
                    row[key]=row[key].lower()
            result[plural].append(row)
    targets={p['uuid'] for p in result['pipes']+result['queues']}
    # Detect other model references (e.g. PF shaping assignments); do not
    # expose the contents or path of unrelated configuration nodes.
    internal={id(n) for n in model.iter()}
    external=set()
    for node in root.iter():
        if id(node) not in internal and node.text:
            external.update(targets.intersection(x.strip().lower() for x in node.text.split(',')))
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
    root=_parse_shaper_config(data)
    persistent=_persistent_shaper_tree(root)
    wrappers=root.findall('OPNsense')
    if len(wrappers)!=1:
        raise ValueError('Ambiguous persistent shaper scope')
    model=wrappers[0].find('TrafficShaper')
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
        nodes={n.get('uuid','').lower():n for n in collection}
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


def setup_plan(persistent, live, selected=None):
    """Preview only. No ownership, writes, service changes or guessed rates."""
    result=dict(schema=1,version=VERSION,state='review_required',ready=False,
                interface=live.get('interface'),persistent_counts={k:len(persistent[k]) for k in ('pipes','queues','rules')},
                bindings=[],proposed_action='none')
    # Provide the GUI with selectable persistent rule UUIDs only; these
    # suggestions are not a compatibility verdict or an ownership claim.
    result['candidates']=[dict(rule_uuid=r['uuid'],direction=r['direction'],
        logical_interface=r['interface'],description=r['description'])
        for r in persistent['rules'] if r['enabled'] and r['direction'] in ('in','out')]
    if selected:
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
        if {queue['uuid'],pipe['uuid']} & set(persistent['external_target_references']):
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
    if len(data)>CONFIG_LIMIT or b'\x00' in data or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',data,re.I):
        raise ValueError('Unsupported or oversized configuration XML')
    try:
        root=ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError('Invalid configuration XML') from exc
    if root.tag!='opnsense':
        raise ValueError('Not an OPNsense configuration')
    if not re.fullmatch(r'[A-Za-z0-9_]{1,32}',logical) or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',physical):
        raise ValueError('Invalid interface identity')
    models=root.findall('./OPNsense/TrafficShaper')
    if len(models)>1:
        raise ValueError('Ambiguous persistent shaper model')
    if models:
        if models[0].get('version')!='1.0.3':
            raise ValueError('Unverified TrafficShaper model version')
        persistent=persistent_shaper(data)
        if any(persistent[k] for k in ('pipes','queues','rules')) or persistent['external_target_references']:
            raise ValueError('Persistent shaper is not empty; refusing creation')
        if any(child.tag not in ('pipes','queues','rules') for child in models[0]):
            raise ValueError('Unrecognized shaper model fields')
    # Legacy shaper objects or PF shaping references are never silently adopted.
    for node in root.iter():
        if node.tag in ('shaper','shaper1','shaper2','dnpipe','dnqueue','dummynet','trafficshaper'):
            if len(node) or (node.text or '').strip().lower() not in ('','0','none'):
                raise ValueError('Existing legacy or firewall shaping configuration')
    interfaces=root.findall('./interfaces')
    if len(interfaces)!=1:
        raise ValueError('Cannot verify configured interfaces')
    matches=[n for n in interfaces[0] if n.tag==logical]
    if len(matches)!=1 or matches[0].findtext('enable')!='1' or matches[0].findtext('if')!=physical:
        raise ValueError('Logical interface does not directly match enabled runtime WAN')
    if sum(n.findtext('if')==physical for n in interfaces[0])!=1:
        raise ValueError('Runtime WAN has ambiguous logical interface mapping')
    return hashlib.sha256(data).hexdigest()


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
                data=stream.read(CONFIG_LIMIT+1)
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
    persistent=persistent_shaper(data)
    if persistent['model_version']!='1.0.3' or persistent['external_target_references']:
        raise ValueError('Unsupported model or external shaper references')
    model=ET.fromstring(data).find('./OPNsense/TrafficShaper')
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
    return hashlib.sha256(ET.canonicalize(ET.tostring(model,encoding='unicode'),strip_text=True).encode()).hexdigest()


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


def require_no_reload(state):
    if reload_pending(state):
        raise RuntimeError('Shaper reload handoff pending; verify before starting or modifying setup')


def reload_evidence(data,live,binding,route):
    """Only a dedicated, exclusive pair with unchanged configured rates."""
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
    for pair,row in zip(verified['pairs'],plan['bindings']):
        pipe=next(p for p in persistent['pipes'] if p['uuid']==pair['pipe_uuid'])
        if pipe['bandwidthMetric'] not in ('Kbit','Mbit','Gbit'):
            raise ValueError('Unsupported configured rate unit')
        try:
            expected=float(pipe['bandwidth'])*{'Kbit':.001,'Mbit':1.,'Gbit':1000.}[pipe['bandwidthMetric']]
        except (ValueError,OverflowError) as exc:
            raise ValueError('Invalid configured rate') from exc
        if not math.isfinite(expected) or not .001<=expected<=TECH_MAX or not same_rates((expected,),(row['limit_mbps'],)):
            raise ValueError('Live rate differs from persistent rate; stop and restore first')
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
    if staged_identity(data,binding,False)!=receipt.get('model_sha256'):
        raise ValueError('Staged model changed or receipt predates fingerprint; review manually')
    if not live.get('empty_verified') or live.get('interface')!=receipt['spec']['runtime_interface']:
        raise ValueError('Live shaper or WAN changed since staging')
    root=ET.fromstring(data)
    parent=root.find('./OPNsense')
    parent.remove(parent.find('TrafficShaper'))
    creation_context(ET.tostring(root),receipt['spec']['logical_interface'],live['interface'])
    spec=dict(schema=1,config_sha256=hashlib.sha256(data).hexdigest(),binding=binding,action='enable')
    token=hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return dict(state='activation_preview',spec=spec,confirmation_token=token,
                note='Enable staged persistent objects; apply separately in OPNsense GUI. No service start.')


def rollback_preview(receipt,data,live):
    if not receipt or receipt.get('state')!='enabled_pending_apply':
        raise ValueError('Only unfinalized enabled setup may be disabled here')
    binding=validate_binding(receipt['binding'])
    if staged_identity(data,binding,True)!=receipt.get('model_sha256'):
        raise ValueError('Enabled model changed; refusing rollback')
    if live.get('interface')!=receipt['spec']['runtime_interface']:
        raise ValueError('WAN changed; review manually')
    if not live.get('empty_verified'):
        verify_binding(binding,setup_plan(persistent_shaper(data),live,binding_rules(binding)))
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
    for direction in NAMES:
        rows=[b for b in plan['bindings'] if b['direction']==direction]
        if len(rows)!=1:
            raise ValueError('Ambiguous binding direction')
        b=rows[0]
        obj['pairs'].append({k:b[k] for k in ('direction','rule_uuid','queue_uuid','pipe_uuid','logical_interface')})
    return validate_binding(obj)


def validate_binding(obj):
    if not isinstance(obj,dict) or set(obj)!= {'schema','pairs'} or type(obj['schema']) is not int or obj['schema']!=1 or not isinstance(obj['pairs'],list) or len(obj['pairs'])!=2:
        raise ValueError('Invalid saved binding schema')
    uuids=[]
    for direction,b in zip(NAMES,obj['pairs']):
        if not isinstance(b,dict) or set(b)!= {'direction','rule_uuid','queue_uuid','pipe_uuid','logical_interface'} or b['direction']!=direction:
            raise ValueError('Invalid saved binding pair')
        for key in ('rule_uuid','queue_uuid','pipe_uuid'):
            if not isinstance(b[key],str) or not UUID_RE.fullmatch(b[key]) or b[key]!=b[key].lower():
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
    interface = wan_interface_observation()
    addresses = sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)', interface))
    if not addresses:
        raise RouteUnavailable('WAN has no IPv4 address','wan_no_ipv4')
    routes = []
    for host in TARGETS:
        output = run('/sbin/route', '-n', 'get', '-inet', host)
        rows=re.findall(r'(?m)^[ \t]*(interface|gateway):[ \t]*(\S+)[ \t]*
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


def _atomic_json(path, value, *, durable):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value, f, allow_nan=False, separators=(',', ':'))
            f.flush()
            if durable:
                os.fsync(f.fileno())
        os.replace(tmp, path)
        if durable:
            fd = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def atomic_json(path, value):
    """Durable state/transaction write; never skip file or directory sync."""
    _atomic_json(path,value,durable=True)


def publish_ephemeral_json(state,name,value):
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
    _atomic_json(state/name,value,durable=False)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def read_recovery(path):
    """Private bounded recovery journal. Validate before allowing any write."""
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate recovery field')
            result[key]=value
        return result
    fd=history_file(Path(path),os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        data=stream.read(65537)
    if len(data)>65536:
        raise ValueError('Oversized recovery journal')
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
                ('suspended' in j and type(j['suspended']) is not bool)):
            raise ValueError('Invalid recovery journal')
        return j
    except (TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise ValueError('Invalid recovery journal') from exc


def restore_journal(path, *, guard=None, expected=None):
    """Caller holds the writer lock. Never overwrite unrelated live rules."""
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
            verify_online(j['route'])
            j['suspended']=False
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            check()
            if guard is not None and read_recovery(path)!=j:
                raise RuntimeError('Recovery refused: prepared journal changed')
            state=write_rate(state,i,initial[i])
            checked_route(j['route'])
    check()
    if guard is not None:
        observed=snapshot()
        if (normalized((observed[0],observed[2]))!=j['identity'] or
                not same_rates(observed[1],initial) or read_recovery(path)!=j):
            raise RuntimeError('Recovery refused: final verification failed')
        checked_route(j['route'])
        check()
    path.unlink()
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


def begin_journal(path, route, live, resume=False):
    """Start a fresh verified session; never write rates from an old route."""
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
    atomic_json(path, {'schema':1,'route':route,'identity':identity,'binding_token':BINDING_TOKEN,
        'initial':initial,'allowed':[list(live[1])],'probe_targets':TARGETS})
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


def history_record(sample):
    # Only selected numerical measurements; no config XML, route or journal.
    row={key:sample[key] for key in (
        'updated_at','version','worker_pid','supervisor_pid','mode','profile',
        'snapshot_interval_seconds','limit_mbps','traffic_mbps','excess_rtt_ms',
        'probe_replies','probe_quorum','baseline_ready','samples_total',
        'missed_quorum_total','writes_total','worker_cpu_seconds','worker_elapsed_seconds',
        'subprocess_calls_total')}
    windows=sample.get('latency_windows',{})
    row['latency_windows']={key:windows.get(key) for key in ('rtt_p90_10s','rtt_p90_30s','rtt_p90_120s','observed_capacity_p90_15m')}
    row['raw_excess_rtt_ms']=sample.get('raw_excess_rtt_ms')
    row['probe_stats']=sample.get('probe_stats',{})
    if 'aggregate' in sample: row['aggregate']=sample['aggregate']
    return row


def append_history(state, sample):
    """Best effort, single supervised writer, at most two 512 KiB segments."""
    state=Path(state)
    path=state/'history.jsonl'
    previous=state/'history.previous.jsonl'
    data=(json.dumps(history_record(sample),separators=(',',':'),allow_nan=False)+'\n').encode()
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
    finally:
        if fd is not None: os.close(fd)


def read_history(state, limit):
    if type(limit) is not int or not 1<=limit<=HISTORY_MAX_ROWS:
        raise ValueError('History limit must be 1–1440')
    records=deque(maxlen=limit)
    for name in ('history.previous.jsonl','history.jsonl'):
        try:
            fd=history_file(Path(state)/name,os.O_RDONLY)
        except FileNotFoundError:
            continue
        with os.fdopen(fd,'rb') as f:
            if os.fstat(f.fileno()).st_size>HISTORY_BYTES:
                raise ValueError('History segment exceeds configured size')
            data=f.read(HISTORY_BYTES+1)
        if len(data)>HISTORY_BYTES:
            raise ValueError('History segment exceeds configured size')
        for line in data.splitlines(keepends=True):
            if not line.endswith(b'\n') or len(line)>4096:
                continue
            try:
                row=json.loads(line)
                if not isinstance(row,dict) or not isinstance(row.get('updated_at'),(int,float)) or not math.isfinite(row['updated_at']):
                    continue
                records.append(row)
            except (ValueError,UnicodeError,TypeError):
                continue
    return list(records)


class HistoryAggregate:
    """Streaming summary of actual one-second measurements, not GUI snapshots."""
    def __init__(self):
        self.count=0
        self.sums=[0.,0.]
        self.peaks=[None,None]
        self.low=[None,None]
        self.high=[None,None]
        self.delay_peak=None
        self.raw_peak=None
        self.delay_count=0

    @staticmethod
    def maximum(previous,value):
        return value if previous is None else max(previous,value)

    def limits(self,rates):
        for i,v in enumerate(rates):
            self.low[i]=v if self.low[i] is None else min(self.low[i],v)
            self.high[i]=self.maximum(self.high[i],v)

    def add(self,traffic,rates,delay=None,raw=None):
        self.count+=1
        self.limits(rates)
        for i,v in enumerate(traffic):
            self.sums[i]+=v
            self.peaks[i]=self.maximum(self.peaks[i],v)
        if delay is not None:
            self.delay_count+=1
            self.delay_peak=self.maximum(self.delay_peak,delay)
        if raw is not None:
            self.raw_peak=self.maximum(self.raw_peak,raw)

    def summary(self):
        return dict(samples=self.count,traffic_mean_mbps=[round(v/self.count,3) for v in self.sums] if self.count else [None,None],
                    traffic_peak_mbps=[round(v,3) if v is not None else None for v in self.peaks],
                    limit_min_mbps=self.low[:],limit_max_mbps=self.high[:],
                    excess_rtt_peak_ms=self.delay_peak,raw_excess_rtt_peak_ms=self.raw_peak,
                    delay_samples=self.delay_count)


# One bounded daily document, with 15-minute and hourly summaries.
# Separate from the existing short history: no migration or extra probe I/O.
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
    with os.fdopen(fd,'rb') as f:
        data=f.read(ARCHIVE_BYTES+1)
    if len(data)>ARCHIVE_BYTES:
        raise ValueError('Archive day exceeds size bound')
    doc=json.loads(data)
    if not isinstance(doc,dict) or doc.get('schema')!=1 or doc.get('day')!=day:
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
        values=[v for v in (x,y) if v is not None]
        return fn(values) if values else None
    result=dict(samples=n+m,delay_samples=a['delay_samples']+b['delay_samples'])
    result['traffic_mean_mbps']=[(x*n+y*m)/(n+m) for x,y in zip(a['traffic_mean_mbps'],b['traffic_mean_mbps'])]
    for key,fn in (('traffic_peak_mbps',max),('limit_min_mbps',min),('limit_max_mbps',max)):
        result[key]=[extrema(x,y,fn) for x,y in zip(a[key],b[key])]
    for key in ('excess_rtt_peak_ms','raw_excess_rtt_peak_ms'):
        result[key]=extrema(a[key],b[key],max)
    return result


def append_archive(state,row):
    """Commit both resolutions together; prune only recognized private archive days."""
    if 'aggregate' not in row:
        return
    ts=row['updated_at']
    if type(ts) not in (int,float) or not math.isfinite(ts) or ts<0:
        raise ValueError('Invalid archive time')
    day=int(ts//86400)
    path=archive_path(state,day)
    doc=archive_document(path,day)
    # Ignore repeated or backward timestamps within a day, not missing data.
    latest=doc['tiers']['900']
    if latest and ts<=latest[-1]['updated_at']:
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
    # Trim before creating a new document to keep the number of files bounded.
    for old in expired:
        old.unlink(missing_ok=True)
    for step in ARCHIVE_STEPS:
        rows=doc['tiers'][str(step)]
        bucket=int(ts//step)*step
        item=history_record(row)
        item['bucket_start']=bucket
        if rows and rows[-1]['bucket_start']==bucket:
            item['aggregate']=combine_aggregates(rows[-1]['aggregate'],item['aggregate'])
            rows[-1]=item
        else:
            rows.append(item)
    if len(json.dumps(doc,separators=(',',':'),allow_nan=False).encode())>ARCHIVE_BYTES:
        raise ValueError('Archive day exceeds size bound')
    atomic_json(path,doc)


def read_archive(state,range_name,now=None):
    if range_name not in ARCHIVE_RANGES:
        raise ValueError('Unknown history range')
    duration,step=ARCHIVE_RANGES[range_name]
    now=time.time() if now is None else now
    start=now-duration
    rows=[]
    for day in range(max(0,int(start//86400)),int(now//86400)+1):
        doc=archive_document(archive_path(state,day),day)
        rows.extend(row for row in doc['tiers'][str(step)] if start<=row['updated_at']<=now)
    return rows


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


AVAILABILITY_SLOTS=7*24*60
AVAILABILITY_CODES=frozenset('QMW?')


def bounded_private_json(path,limit):
    fd=history_file(path,os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        data=stream.read(limit+1)
    if len(data)>limit:
        raise ValueError('Private JSON exceeds size limit')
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
            set(row['slots'])-AVAILABILITY_CODES):
        raise ValueError('Invalid availability history')
    return row


def availability_record(state,scope,now,code):
    """Supervisor-only writer. Gaps are unknown, never extrapolated."""
    if (not isinstance(scope,str) or not re.fullmatch(r'[a-f0-9]{64}',scope) or
            type(now) not in (float,int) or not math.isfinite(now) or not 0<=now<60*10**10 or
            not isinstance(code,str) or code not in AVAILABILITY_CODES):
        raise ValueError('Invalid availability observation')
    minute=int(now//60)
    row=availability_document(state)
    if row is not None:
        last=row['first_minute']+len(row['slots'])-1
        if minute<=last: return False
    if row is None or row['scope']!=scope:
        slots=code
    else:
        gap=minute-last-1
        slots=(row['slots']+'?'*min(gap,AVAILABILITY_SLOTS)+code)[-AVAILABILITY_SLOTS:]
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
        values=row['slots'][offset:]
        result[name]=dict(quorum=values.count('Q'),missing=values.count('M'),
                          waiting=values.count('W'),unknown=n-sum(values.count(v) for v in 'QMW'))
    return result


ISOLATED_COUNTER_MAX=2**53-1  # exact integer range for JSON/JavaScript readers


def isolated_metrics(state,status,now):
    """Select only a matching broker session, never fall back to stale legacy data."""
    if (status.get('runtime')!='isolated' or status.get('phase')!='running' or
            status.get('version')!=VERSION or
            type(status.get('updated_at')) not in (int,float) or
            not 0<=now-status['updated_at']<=30):
        return None
    session=status.get('runtime_session')
    if type(session) is not str or not re.fullmatch(r'[0-9a-f]{64}',session):
        return None
    envelope=bounded_private_json(state/'isolated-metrics.json',65536)
    heartbeat=bounded_private_json(state/'heartbeat',4096)
    if (set(envelope)!={'schema','session','broker_pid','supervisor_pid','metrics',
                        'observed_rates_kbit','probe_quality'} or
            type(envelope['schema']) is not int or envelope['schema']!=1 or
            envelope['session']!=session or
            type(heartbeat) is not dict or type(heartbeat.get('schema')) is not int or
            type(heartbeat.get('broker_pid')) is not int or
            heartbeat!=dict(schema=1,session=session,broker_pid=envelope['broker_pid']) or
            not 0<=now-(state/'heartbeat').lstat().st_mtime<=30):
        return None
    for key,status_key in (('broker_pid','worker_pid'),('supervisor_pid','supervisor_pid')):
        pid=envelope[key]
        if type(pid) is not int or pid<=1 or pid!=status.get(status_key):
            return None
        os.kill(pid,0)
    if envelope['broker_pid']==envelope['supervisor_pid']:
        return None
    row=envelope['metrics']
    keys={'schema','version','updated_at','mode','limit_mbps','traffic_mbps',
          'excess_rtt_ms','raw_excess_rtt_ms','baseline_ready','probe_quorum',
          'samples_total','writes_total','independently_confirmed_gains'}
    def number(v,cap):
        return type(v) in (int,float) and 0<=v<=cap and math.isfinite(v)
    def pair(v,cap):
        return type(v) is list and len(v)==2 and all(number(x,cap) for x in v)
    extra={'probe_replies','probe_stats','worker_elapsed_seconds','worker_cpu_seconds','snapshot_interval_seconds'}
    if (type(row) is not dict or set(row) not in (keys,keys|extra,keys|extra|{'subprocess_calls_total'},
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
            not row['independently_confirmed_gains']<=row['writes_total']<=row['samples_total']):
        return None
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
    if extra<=set(row):
        stats=row['probe_stats']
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
    observed=envelope['observed_rates_kbit']
    if (type(observed) is not list or len(observed)!=2 or
            any(type(v) is not int or not 1<=v<=round(TECH_MAX*1000) for v in observed)):
        return None
    # worker_pid is the managed broker PID in the existing health contract.
    # No worker-provided fields, session secret or process data reach overview.project.
    return dict(row,worker_pid=envelope['broker_pid'],supervisor_pid=envelope['supervisor_pid'],
                profile=status.get('profile') if status.get('profile') in PROFILES else None)


def load_metrics(state_dir, now=None):
    """Only return a fresh snapshot from the currently reported live worker."""
    state=Path(state_dir)
    now=time.time() if now is None else now
    try:
        status=bounded_private_json(state/'status.json',16384)
        runtime=status.get('runtime','legacy')
        if runtime=='isolated':
            return isolated_metrics(state,status,now)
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
                row['supervisor_pid']!=supervisor or row['reason'] not in ('probe_quorum_lost','config_lock_busy','wan_route_unavailable') or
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
,output)
        fields=dict(rows)
        if len(fields)!=len(rows) or 'interface' not in fields:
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


def _atomic_json(path, value, *, durable):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.sqm-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(value, f, allow_nan=False, separators=(',', ':'))
            f.flush()
            if durable:
                os.fsync(f.fileno())
        os.replace(tmp, path)
        if durable:
            fd = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def atomic_json(path, value):
    """Durable state/transaction write; never skip file or directory sync."""
    _atomic_json(path,value,durable=True)


def publish_ephemeral_json(state,name,value):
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
    _atomic_json(state/name,value,durable=False)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def normalized(value):
    return json.loads(json.dumps(value))


def read_recovery(path):
    """Private bounded recovery journal. Validate before allowing any write."""
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate recovery field')
            result[key]=value
        return result
    fd=history_file(Path(path),os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        data=stream.read(65537)
    if len(data)>65536:
        raise ValueError('Oversized recovery journal')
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
                ('suspended' in j and type(j['suspended']) is not bool)):
            raise ValueError('Invalid recovery journal')
        return j
    except (TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise ValueError('Invalid recovery journal') from exc


def restore_journal(path, *, guard=None, expected=None):
    """Caller holds the writer lock. Never overwrite unrelated live rules."""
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
            verify_online(j['route'])
            j['suspended']=False
            j['allowed']=[list(state[1]),next_rates]
            atomic_json(path,j)
            check()
            if guard is not None and read_recovery(path)!=j:
                raise RuntimeError('Recovery refused: prepared journal changed')
            state=write_rate(state,i,initial[i])
            checked_route(j['route'])
    check()
    if guard is not None:
        observed=snapshot()
        if (normalized((observed[0],observed[2]))!=j['identity'] or
                not same_rates(observed[1],initial) or read_recovery(path)!=j):
            raise RuntimeError('Recovery refused: final verification failed')
        checked_route(j['route'])
        check()
    path.unlink()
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


def begin_journal(path, route, live, resume=False):
    """Start a fresh verified session; never write rates from an old route."""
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
    atomic_json(path, {'schema':1,'route':route,'identity':identity,'binding_token':BINDING_TOKEN,
        'initial':initial,'allowed':[list(live[1])],'probe_targets':TARGETS})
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


def history_record(sample):
    # Only selected numerical measurements; no config XML, route or journal.
    row={key:sample[key] for key in (
        'updated_at','version','worker_pid','supervisor_pid','mode','profile',
        'snapshot_interval_seconds','limit_mbps','traffic_mbps','excess_rtt_ms',
        'probe_replies','probe_quorum','baseline_ready','samples_total',
        'missed_quorum_total','writes_total','worker_cpu_seconds','worker_elapsed_seconds',
        'subprocess_calls_total')}
    windows=sample.get('latency_windows',{})
    row['latency_windows']={key:windows.get(key) for key in ('rtt_p90_10s','rtt_p90_30s','rtt_p90_120s','observed_capacity_p90_15m')}
    row['raw_excess_rtt_ms']=sample.get('raw_excess_rtt_ms')
    row['probe_stats']=sample.get('probe_stats',{})
    if 'aggregate' in sample: row['aggregate']=sample['aggregate']
    return row


def append_history(state, sample):
    """Best effort, single supervised writer, at most two 512 KiB segments."""
    state=Path(state)
    path=state/'history.jsonl'
    previous=state/'history.previous.jsonl'
    data=(json.dumps(history_record(sample),separators=(',',':'),allow_nan=False)+'\n').encode()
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
    finally:
        if fd is not None: os.close(fd)


def read_history(state, limit):
    if type(limit) is not int or not 1<=limit<=HISTORY_MAX_ROWS:
        raise ValueError('History limit must be 1–1440')
    records=deque(maxlen=limit)
    for name in ('history.previous.jsonl','history.jsonl'):
        try:
            fd=history_file(Path(state)/name,os.O_RDONLY)
        except FileNotFoundError:
            continue
        with os.fdopen(fd,'rb') as f:
            if os.fstat(f.fileno()).st_size>HISTORY_BYTES:
                raise ValueError('History segment exceeds configured size')
            data=f.read(HISTORY_BYTES+1)
        if len(data)>HISTORY_BYTES:
            raise ValueError('History segment exceeds configured size')
        for line in data.splitlines(keepends=True):
            if not line.endswith(b'\n') or len(line)>4096:
                continue
            try:
                row=json.loads(line)
                if not isinstance(row,dict) or not isinstance(row.get('updated_at'),(int,float)) or not math.isfinite(row['updated_at']):
                    continue
                records.append(row)
            except (ValueError,UnicodeError,TypeError):
                continue
    return list(records)


class HistoryAggregate:
    """Streaming summary of actual one-second measurements, not GUI snapshots."""
    def __init__(self):
        self.count=0
        self.sums=[0.,0.]
        self.peaks=[None,None]
        self.low=[None,None]
        self.high=[None,None]
        self.delay_peak=None
        self.raw_peak=None
        self.delay_count=0

    @staticmethod
    def maximum(previous,value):
        return value if previous is None else max(previous,value)

    def limits(self,rates):
        for i,v in enumerate(rates):
            self.low[i]=v if self.low[i] is None else min(self.low[i],v)
            self.high[i]=self.maximum(self.high[i],v)

    def add(self,traffic,rates,delay=None,raw=None):
        self.count+=1
        self.limits(rates)
        for i,v in enumerate(traffic):
            self.sums[i]+=v
            self.peaks[i]=self.maximum(self.peaks[i],v)
        if delay is not None:
            self.delay_count+=1
            self.delay_peak=self.maximum(self.delay_peak,delay)
        if raw is not None:
            self.raw_peak=self.maximum(self.raw_peak,raw)

    def summary(self):
        return dict(samples=self.count,traffic_mean_mbps=[round(v/self.count,3) for v in self.sums] if self.count else [None,None],
                    traffic_peak_mbps=[round(v,3) if v is not None else None for v in self.peaks],
                    limit_min_mbps=self.low[:],limit_max_mbps=self.high[:],
                    excess_rtt_peak_ms=self.delay_peak,raw_excess_rtt_peak_ms=self.raw_peak,
                    delay_samples=self.delay_count)


# One bounded daily document, with 15-minute and hourly summaries.
# Separate from the existing short history: no migration or extra probe I/O.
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
    with os.fdopen(fd,'rb') as f:
        data=f.read(ARCHIVE_BYTES+1)
    if len(data)>ARCHIVE_BYTES:
        raise ValueError('Archive day exceeds size bound')
    doc=json.loads(data)
    if not isinstance(doc,dict) or doc.get('schema')!=1 or doc.get('day')!=day:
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
        values=[v for v in (x,y) if v is not None]
        return fn(values) if values else None
    result=dict(samples=n+m,delay_samples=a['delay_samples']+b['delay_samples'])
    result['traffic_mean_mbps']=[(x*n+y*m)/(n+m) for x,y in zip(a['traffic_mean_mbps'],b['traffic_mean_mbps'])]
    for key,fn in (('traffic_peak_mbps',max),('limit_min_mbps',min),('limit_max_mbps',max)):
        result[key]=[extrema(x,y,fn) for x,y in zip(a[key],b[key])]
    for key in ('excess_rtt_peak_ms','raw_excess_rtt_peak_ms'):
        result[key]=extrema(a[key],b[key],max)
    return result


def append_archive(state,row):
    """Commit both resolutions together; prune only recognized private archive days."""
    if 'aggregate' not in row:
        return
    ts=row['updated_at']
    if type(ts) not in (int,float) or not math.isfinite(ts) or ts<0:
        raise ValueError('Invalid archive time')
    day=int(ts//86400)
    path=archive_path(state,day)
    doc=archive_document(path,day)
    # Ignore repeated or backward timestamps within a day, not missing data.
    latest=doc['tiers']['900']
    if latest and ts<=latest[-1]['updated_at']:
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
    # Trim before creating a new document to keep the number of files bounded.
    for old in expired:
        old.unlink(missing_ok=True)
    for step in ARCHIVE_STEPS:
        rows=doc['tiers'][str(step)]
        bucket=int(ts//step)*step
        item=history_record(row)
        item['bucket_start']=bucket
        if rows and rows[-1]['bucket_start']==bucket:
            item['aggregate']=combine_aggregates(rows[-1]['aggregate'],item['aggregate'])
            rows[-1]=item
        else:
            rows.append(item)
    if len(json.dumps(doc,separators=(',',':'),allow_nan=False).encode())>ARCHIVE_BYTES:
        raise ValueError('Archive day exceeds size bound')
    atomic_json(path,doc)


def read_archive(state,range_name,now=None):
    if range_name not in ARCHIVE_RANGES:
        raise ValueError('Unknown history range')
    duration,step=ARCHIVE_RANGES[range_name]
    now=time.time() if now is None else now
    start=now-duration
    rows=[]
    for day in range(max(0,int(start//86400)),int(now//86400)+1):
        doc=archive_document(archive_path(state,day),day)
        rows.extend(row for row in doc['tiers'][str(step)] if start<=row['updated_at']<=now)
    return rows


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


AVAILABILITY_SLOTS=7*24*60
AVAILABILITY_CODES=frozenset('QMW?')


def bounded_private_json(path,limit):
    fd=history_file(path,os.O_RDONLY)
    with os.fdopen(fd,'rb') as stream:
        data=stream.read(limit+1)
    if len(data)>limit:
        raise ValueError('Private JSON exceeds size limit')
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
            set(row['slots'])-AVAILABILITY_CODES):
        raise ValueError('Invalid availability history')
    return row


def availability_record(state,scope,now,code):
    """Supervisor-only writer. Gaps are unknown, never extrapolated."""
    if (not isinstance(scope,str) or not re.fullmatch(r'[a-f0-9]{64}',scope) or
            type(now) not in (float,int) or not math.isfinite(now) or not 0<=now<60*10**10 or
            not isinstance(code,str) or code not in AVAILABILITY_CODES):
        raise ValueError('Invalid availability observation')
    minute=int(now//60)
    row=availability_document(state)
    if row is not None:
        last=row['first_minute']+len(row['slots'])-1
        if minute<=last: return False
    if row is None or row['scope']!=scope:
        slots=code
    else:
        gap=minute-last-1
        slots=(row['slots']+'?'*min(gap,AVAILABILITY_SLOTS)+code)[-AVAILABILITY_SLOTS:]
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
        values=row['slots'][offset:]
        result[name]=dict(quorum=values.count('Q'),missing=values.count('M'),
                          waiting=values.count('W'),unknown=n-sum(values.count(v) for v in 'QMW'))
    return result


ISOLATED_COUNTER_MAX=2**53-1  # exact integer range for JSON/JavaScript readers


def isolated_metrics(state,status,now):
    """Select only a matching broker session, never fall back to stale legacy data."""
    if (status.get('runtime')!='isolated' or status.get('phase')!='running' or
            status.get('version')!=VERSION or
            type(status.get('updated_at')) not in (int,float) or
            not 0<=now-status['updated_at']<=30):
        return None
    session=status.get('runtime_session')
    if type(session) is not str or not re.fullmatch(r'[0-9a-f]{64}',session):
        return None
    envelope=bounded_private_json(state/'isolated-metrics.json',65536)
    heartbeat=bounded_private_json(state/'heartbeat',4096)
    if (set(envelope)!={'schema','session','broker_pid','supervisor_pid','metrics',
                        'observed_rates_kbit','probe_quality'} or
            type(envelope['schema']) is not int or envelope['schema']!=1 or
            envelope['session']!=session or
            type(heartbeat) is not dict or type(heartbeat.get('schema')) is not int or
            type(heartbeat.get('broker_pid')) is not int or
            heartbeat!=dict(schema=1,session=session,broker_pid=envelope['broker_pid']) or
            not 0<=now-(state/'heartbeat').lstat().st_mtime<=30):
        return None
    for key,status_key in (('broker_pid','worker_pid'),('supervisor_pid','supervisor_pid')):
        pid=envelope[key]
        if type(pid) is not int or pid<=1 or pid!=status.get(status_key):
            return None
        os.kill(pid,0)
    if envelope['broker_pid']==envelope['supervisor_pid']:
        return None
    row=envelope['metrics']
    keys={'schema','version','updated_at','mode','limit_mbps','traffic_mbps',
          'excess_rtt_ms','raw_excess_rtt_ms','baseline_ready','probe_quorum',
          'samples_total','writes_total','independently_confirmed_gains'}
    def number(v,cap):
        return type(v) in (int,float) and 0<=v<=cap and math.isfinite(v)
    def pair(v,cap):
        return type(v) is list and len(v)==2 and all(number(x,cap) for x in v)
    extra={'probe_replies','probe_stats','worker_elapsed_seconds','worker_cpu_seconds','snapshot_interval_seconds'}
    if (type(row) is not dict or set(row) not in (keys,keys|extra,keys|extra|{'subprocess_calls_total'},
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
            not row['independently_confirmed_gains']<=row['writes_total']<=row['samples_total']):
        return None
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
    if extra<=set(row):
        stats=row['probe_stats']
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
    observed=envelope['observed_rates_kbit']
    if (type(observed) is not list or len(observed)!=2 or
            any(type(v) is not int or not 1<=v<=round(TECH_MAX*1000) for v in observed)):
        return None
    # worker_pid is the managed broker PID in the existing health contract.
    # No worker-provided fields, session secret or process data reach overview.project.
    return dict(row,worker_pid=envelope['broker_pid'],supervisor_pid=envelope['supervisor_pid'],
                profile=status.get('profile') if status.get('profile') in PROFILES else None)


def load_metrics(state_dir, now=None):
    """Only return a fresh snapshot from the currently reported live worker."""
    state=Path(state_dir)
    now=time.time() if now is None else now
    try:
        status=bounded_private_json(state/'status.json',16384)
        runtime=status.get('runtime','legacy')
        if runtime=='isolated':
            return isolated_metrics(state,status,now)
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
                row['supervisor_pid']!=supervisor or row['reason'] not in ('probe_quorum_lost','config_lock_busy','wan_route_unavailable') or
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

#!/usr/bin/env python3
"""Explicit stopped-service ICMP benchmark; no install or shaper writes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack,nullcontext
from ipaddress import IPv4Address
import json
import math
import os
import platform
import re
import statistics
import subprocess
import time

import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm
from native_backend import FirewallEpoch
from native_echo import EchoRounds,EchoSource,freebsd_echo_transport,scope
from hybrid_probe_shadow import CadenceTracker


def budget(count):
    if type(count) is not int or not 1<=count<=30:
        raise ValueError('Invalid echo shadow budget')


def local_address(text):
    rows=re.findall(r'(?m)^\s*inet\s+(\S+)',text)
    if len(rows)!=1:
        raise ValueError('Ambiguous IPv4 echo source')
    return IPv4Address(rows[0]).packed


def cpu():
    t=os.times()
    return t.user+t.system+t.children_user+t.children_system


def valid_replies(replies):
    if (type(replies) is not tuple or len(replies)!=3 or any(v is not None and
            (type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=60000)
            for v in replies)):
        raise ValueError('Invalid echo shadow replies')


def summary(native,cli):
    """Compare paired target observations; no equality/coverage assumptions."""
    if type(native) is not list or type(cli) is not list or len(native)!=len(cli):
        raise ValueError('Invalid echo comparison')
    budget(len(native))
    differences=[]
    quorum=dict(both=0,native_only=0,cli_only=0,neither=0)
    for a,b in zip(native,cli):
        valid_replies(a)
        valid_replies(b)
        qa=sum(v is not None for v in a)>=2
        qb=sum(v is not None for v in b)>=2
        quorum['both' if qa and qb else 'native_only' if qa else 'cli_only' if qb else 'neither']+=1
        differences.extend(abs(x-y) for x,y in zip(a,b) if x is not None and y is not None)
    targets=[]
    for i in range(3):
        paired=[abs(a[i]-b[i]) for a,b in zip(native,cli) if a[i] is not None and b[i] is not None]
        native_only=sum(a[i] is not None and b[i] is None for a,b in zip(native,cli))
        cli_only=sum(a[i] is None and b[i] is not None for a,b in zip(native,cli))
        targets.append(dict(slot=i+1,paired=len(paired),native_only=native_only,
            cli_only=cli_only,neither=len(native)-len(paired)-native_only-cli_only,
            median_difference_ms=round(statistics.median(paired),3) if paired else None,
            max_difference_ms=round(max(paired),3) if paired else None))
    return dict(samples=len(native),target_comparison=targets,native_replies=sum(v is not None for row in native for v in row),
        cli_replies=sum(v is not None for row in cli for v in row),
        native_quorum_samples=sum(sum(v is not None for v in row)>=2 for row in native),
        cli_quorum_samples=sum(sum(v is not None for v in row)>=2 for row in cli),
        matching_quorum_samples=quorum['both']+quorum['neither'],quorum_comparison=quorum,
        paired_replies=len(differences),
        median_absolute_rtt_difference_ms=round(statistics.median(differences),3) if differences else None,
        max_absolute_rtt_difference_ms=round(max(differences),3) if differences else None)


def measure(count,native,cli,guard,*,boundary=nullcontext,clock=time.monotonic,
            cpu_clock=cpu,sleep=time.sleep):
    budget(count)
    observations={'native':[],'cli':[]}
    elapsed={'native':[],'cli':[]}
    costs={'native':0.,'cli':0.}
    methods={'native':native,'cli':cli}
    pair_gaps=[]
    pair_spans=[]
    for i in range(count):
        first_start=first_end=None
        # Alternate order to reduce systematic bias; no probes overlap.
        for name in ('native','cli') if i%2==0 else ('cli','native'):
            with boundary():
                guard()
                start,usage=clock(),cpu_clock()
                row=methods[name]()
                end,used=clock(),cpu_clock()
                if not (0<=end-start<=5 and 0<=used-usage<=20):
                    raise ValueError('Invalid shadow timing')
                guard()
                valid_replies(row)
            if first_start is None:
                first_start,first_end=start,end
            else:
                if not 0<=start-first_end<=end-first_start<=30:
                    raise ValueError('Invalid paired echo interval')
                pair_gaps.append((start-first_end)*1000)
                pair_spans.append((end-first_start)*1000)
            observations[name].append(row)
            elapsed[name].append((end-start)*1000)
            costs[name]+=used-usage
        if i+1<count:
            sleep(1.)
    result=summary(observations['native'],observations['cli'])
    result.update(timing={name:dict(median_wall_ms=round(statistics.median(elapsed[name]),3),
        max_wall_ms=round(max(elapsed[name]),3),cpu_seconds=round(costs[name],6))
        for name in ('native','cli')},
        pair_timing=dict(pairs=count,median_gap_ms=round(statistics.median(pair_gaps),3),
            max_gap_ms=round(max(pair_gaps),3),median_span_ms=round(statistics.median(pair_spans),3),
            max_span_ms=round(max(pair_spans),3)),
        nominal_echo_requests=dict(native=3*count,cli=3*count),
        note='Sequential paired rounds; path may vary between rounds. CPU excludes route/lease checks and setup.')
    return result


def measure_idle_cadence(count,counters,probe,guard,rates,*,boundary=nullcontext,
                         clock=time.monotonic,cpu_clock=cpu,sleep=time.sleep):
    """Actually omit idle lab probes; no controller, Evidence or cached replies.

    Conservative fixed lab threshold, not the runtime's configured idle gate.
    Keep the final cycle active. Unknown load, mode changes, clock gaps and
    missing quorum all force an independent probe or refuse the experiment.
    """
    budget(count)
    if (type(rates) not in (tuple,list) or len(rates)!=2 or
            any(type(v) not in (int,float) or not 0<v<=100000 for v in rates)):
        raise ValueError('Invalid lab rate pair')
    def read():
        values=counters()
        if (type(values) is not tuple or len(values)!=2 or
                any(type(v) is not int or not 0<=v<=2**64-1 for v in values)):
            raise ValueError('Invalid lab traffic counters')
        return values
    started,usage=clock(),cpu_clock()
    with boundary():
        guard()
        old=read()
        previous_at=clock()
        guard()
    tracker=CadenceTracker()
    previous_mode=None
    active=skipped=quorum_rounds=idle=0
    peak=[0.,0.]
    for i in range(count):
        sleep(max(0.,previous_at+1.-clock()))
        with boundary():
            guard()
            current=read()
            at=clock()
            gap=at-previous_at
            if not .5<=gap<=8 or any(a<b for a,b in zip(current,old)):
                raise ValueError('Invalid lab counter interval')
            traffic=tuple((a-b)*8/1e6/gap for a,b in zip(current,old))
            if any(not 0<=v<=100000 for v in traffic):
                raise ValueError('Invalid lab traffic')
            peak=[max(a,b) for a,b in zip(peak,traffic)]
            mode='idle' if all(t<min(.1,.01*r) for t,r in zip(traffic,rates)) else 'loaded'
            idle+=int(mode=='idle')
            reason=tracker.begin(at,mode=mode,
                ready=True,pending=False,transition=mode!=previous_mode,
                strict=i==count-1 or gap>2.5,passive_comparable=False,passive_warning=False,
                passive=dict(recent_samples=0,latest_age_seconds=None,saturated=False))
            if reason.startswith('skip_'):
                skipped+=1
            else:
                replies=probe()
                valid_replies(replies)
                if not 0<=clock()-at<=3:
                    raise ValueError('Lab probe deadline')
                n=sum(v is not None for v in replies)
                tracker.complete(at,n)
                active+=1
                quorum_rounds+=int(n>=2)
            guard()
        old,previous_at,previous_mode=current,at,mode
        if not 0<=clock()-started<=90:
            raise ValueError('Lab cadence time budget')
    elapsed,used=clock()-started,cpu_clock()-usage
    if not 0<elapsed<=90 or not 0<=used<=360:
        raise ValueError('Invalid lab cadence accounting')
    return dict(samples=count,idle_samples=idle,active_cycles=active,skipped_cycles=skipped,
        quorum_cycles=quorum_rounds,nominal_echo_requests=3*active,
        avoided_echo_requests=3*skipped,elapsed_seconds=round(elapsed,3),
        cpu_seconds=round(used,6),traffic_peak_mbps=[round(v,3) for v in peak],
        note='Stopped lab only. Actual skipped rounds are unobserved, not successful quorum. No passive equivalence or controller authority.')


def collect(count,*,idle_cadence=False):
    budget(count)
    if type(idle_cadence) is not bool:
        raise ValueError('Invalid lab cadence mode')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires authorized stopped FreeBSD lab')
        stage='lease'
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            route=sqm.route_identity()
            local=local_address(sqm.wan_interface_observation())
            names=tuple(sqm.TARGETS)
            targets=tuple(IPv4Address(v).packed for v in names)
            scope(local,targets)
            gate=FirewallEpoch()
            def guard():
                lease()
                if (sqm.route_identity()!=route or tuple(sqm.TARGETS)!=names or
                        local_address(sqm.wan_interface_observation())!=local):
                    raise ValueError('Echo route/source changed')
            stage='observation'
            with ExitStack() as stack:
                # Descriptor setup is bracketed under the same vendor lease
                # used by each independent round, not just checked beforehand.
                with gate.hold() as generation:
                    guard()
                    transport=stack.enter_context(freebsd_echo_transport(local,targets))
                    guard()
                pool=stack.enter_context(ThreadPoolExecutor(max_workers=3))
                rounds=EchoRounds(local,targets)
                report=measure(count,lambda:rounds.collect(transport),
                    lambda:tuple(pool.map(sqm.ping,names)),guard,
                    boundary=lambda:gate.hold(generation))
                if idle_cadence:
                    report['idle_cadence']=measure_idle_cadence(20,
                        lambda:sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE)),
                        lambda:tuple(pool.map(sqm.ping,names)),guard,before['limit_mbps'],
                        boundary=lambda:gate.hold(generation))
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
        return dict(result,ok=True,**report)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        if stage=='lease':
            result.update(acceptance.lease_diagnostic(exc))
        return dict(result,error='echo_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=10)
    parser.add_argument('--idle-cadence',action='store_true',
                        help='also run 20 bounded idle-adaptive CLI probe cycles')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=30:
        parser.error('Requires root on FreeBSD, stopped service and 1–30 samples')
    row=collect(args.samples,idle_cadence=args.idle_cadence)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

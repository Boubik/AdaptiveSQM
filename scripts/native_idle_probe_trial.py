#!/usr/bin/env python3
"""Stopped-only active-probe savings experiment. Never creates broker evidence.

Skipped idle cycles report no RTT or quorum. No controller, worker, rate
writes, passive RTT substitution, or production runtime selector.
"""
import argparse
from contextlib import ExitStack,contextmanager
import hashlib
import json
import math
import os
import platform
import subprocess
import time

import adaptive_sqm as sqm
import native_rc5_acceptance as acceptance
import native_api_shadow as shadow
import native_counter_shadow as counters
import native_echo_shadow as echo
import native_library
import native_measurement_epoch
from native_backend import FirewallEpoch
from broker_evidence import snapshot_fields
from hybrid_probe_shadow import CadenceTracker
from trusted_measurements import BaselineWindow


def number(v,lo,hi):
    return type(v) in (int,float) and lo<=v<=hi and math.isfinite(v)


def exercise(pair,rates,floors,*,count=60,idle_seconds=3,
             clock=time.monotonic,sleep=time.sleep,boundary,always_probe=False):
    """Synchronous bounded read-only experiment on independently guarded sources."""
    if (type(count) is not int or not 30<=count<=120 or
            type(idle_seconds) is not int or not 2<=idle_seconds<=5 or
            any(type(v) is not tuple or len(v)!=2 or
                not all(number(x,.001,100000) for x in v) for v in (rates,floors)) or
            any(f>r for f,r in zip(floors,rates)) or not callable(boundary) or type(always_probe) is not bool):
        raise ValueError('Invalid idle experiment settings')
    baselines=[BaselineWindow(maxlen=60) for _ in range(3)]
    tracker=CadenceTracker(idle_seconds=idle_seconds,low_seconds=1,
                           cautious=True,deadline_margin=1.,high_ms=20.)
    def endpoint():
        values=pair.counters()
        if (type(values) is not tuple or len(values)!=2 or
                any(type(v) is not int or not 0<=v<=2**64-1 for v in values) or
                pair.counter_bracketed() is not True):
            raise ValueError('Unverified idle experiment endpoint')
        at=clock()
        if not number(at,0,2**53):
            raise ValueError('Invalid idle experiment clock')
        return at,values
    with boundary():
        previous,old=endpoint()
    start=previous
    active=skipped=idle=loaded=quorum=0
    last_active=None
    last_full=start
    max_gap=0.
    max_completion_gap=0.
    last_completion=None
    deadline_misses=0
    max_collection=0.
    total=[0.,0.]
    peak=[0.,0.]
    for i in range(count):
        sleep(max(0.,start+i+1-clock()))
        began=clock()
        with boundary():
            at,current=endpoint()
            gap=at-previous
            if not .5<=gap<=2.5 or any(a<b for a,b in zip(current,old)):
                raise ValueError('Idle experiment counter discontinuity')
            traffic=tuple((a-b)*8/1e6/gap for a,b in zip(current,old))
            if not all(number(v,0,100000) for v in traffic):
                raise ValueError('Invalid idle experiment traffic')
            quiet=all(v<min(.05*r,.10*f) for v,r,f in zip(traffic,rates,floors))
            idle+=int(quiet)
            loaded+=int(not quiet)
            ready=all(len(b)>=15 for b in baselines)
            strict=always_probe or not quiet or not ready or at-last_full>=30 or i==count-1
            mode='idle' if quiet else 'loaded'
            reason=tracker.begin(at,mode=mode,ready=ready,pending=False,
                transition=False,strict=strict,passive_comparable=False,
                passive_warning=False,passive=dict(recent_samples=0,
                    latest_age_seconds=None,saturated=False))
            if reason=='skip_idle':
                # No reply set, current quorum, or calibration fabricated.
                if not quiet or not ready or strict:
                    raise ValueError('Invalid idle skip')
                skipped+=1
            else:
                probe_start=clock()
                replies=pair.probes()
                probe_end=clock()
                if (not number(probe_start,at,at+2) or
                        not number(probe_end,probe_start,at+2)):
                    raise ValueError('Invalid active probe timing')
                echo.valid_replies(replies)
                n=sum(v is not None for v in replies)
                raw=None
                if ready and n==3:
                    raw=sorted(max(0.,v-b.percentile()) for b,v in zip(baselines,replies))[1]
                tracker.complete(at,n,excess_ms=raw)
                active+=1
                quorum+=int(n>=2)
                if last_active is not None:
                    actual_gap=probe_start-last_active
                    max_gap=max(max_gap,actual_gap)
                    deadline_misses+=int(actual_gap>idle_seconds)
                    max_completion_gap=max(max_completion_gap,probe_end-last_completion)
                last_active=probe_start
                last_completion=probe_end
                if n<2:
                    raise ValueError('Idle experiment active quorum unavailable')
                if quiet and n==3 and (not ready or raw<=20.):
                    for b,v in zip(baselines,replies):
                        b.append(v)
                if strict:
                    last_full=at
            previous,old=at,current
            for j,v in enumerate(traffic):
                total[j]+=v
                peak[j]=max(peak[j],v)
        elapsed=clock()-began
        if not number(elapsed,0,2):
            raise ValueError('Idle experiment collection deadline exceeded')
        max_collection=max(max_collection,elapsed)
    if active+skipped!=count or active!=quorum or idle+loaded!=count:
        raise ValueError('Incomplete idle experiment')
    return dict(mode='always_probe' if always_probe else 'idle_adaptive',
        idle_seconds=idle_seconds,cycles=count,active_rounds=active,skipped_idle_cycles=skipped,
        idle_cycles=idle,nonidle_cycles=loaded,current_quorum_rounds=quorum,
        counter_reads=count+1,baseline_ready=all(len(b)>=15 for b in baselines),
        icmp_requests_planned=3*active,always_probe_requests_reference=3*count,
        saved_planned_requests=3*skipped,max_active_start_gap_seconds=round(max_gap,3),
        max_active_completion_gap_seconds=round(max_completion_gap,3),
        active_start_deadline_misses=deadline_misses,
        max_collection_ms=round(max_collection*1000,3),
        traffic_mean_mbps=[round(v/count,3) for v in total],
        traffic_peak_mbps=[round(v,3) for v in peak])


def collect(count=60,idle_seconds=3,*,always_probe=False):
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires stopped FreeBSD lab')
        if type(count) is not int or not 30<=count<=120 or type(idle_seconds) is not int or not 2<=idle_seconds<=5 or type(always_probe) is not bool:
            raise ValueError('Invalid idle experiment budget')
        stage='lease'
        with acceptance.stopped_lease() as lease,ExitStack() as stack:
            before=acceptance.stopped_observation(lease)
            if before.get('ok') is not True:
                raise ValueError('Unverified stopped state')
            iface,names=sqm.IFACE,tuple(sqm.TARGETS)
            route=sqm.route_identity()
            local=echo.local_address(sqm.wan_interface_observation())
            live=sqm.snapshot()
            _,kbit=snapshot_fields(live)
            rates=tuple(v/1000 for v in kbit)
            # Fixed conservative research floors (20% of verified rates).
            # Not a replacement for the configured runtime floor policy.
            floors=tuple(max(.001,.20*v) for v in rates)
            gate=FirewallEpoch()
            def local_address(interface):
                if sqm.IFACE!=interface or interface!=iface:
                    raise ValueError('Native interface changed')
                return echo.local_address(sqm.wan_interface_observation())
            def guard():
                lease()
                if (sqm.IFACE!=iface or tuple(sqm.TARGETS)!=names or
                        sqm.route_identity()!=route or local_address(iface)!=local):
                    raise ValueError('Native scope changed')
            def cli():
                return sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface))
            stage='setup'
            data=shadow.read_source(counters.SOURCE)
            with gate.hold() as generation:
                owner=stack.enter_context(native_library.counter_epoch_owner(data,
                    hashlib.sha256(data).hexdigest(),guard,max_epochs=1))
                pair=stack.enter_context(native_measurement_epoch.measurement_epoch(
                    owner,iface,names,local,local_address,cli,guard))
                source=owner.active
            @contextmanager
            def boundary():
                with gate.hold(generation):
                    guard()
                    if sqm.snapshot()!=live:
                        raise ValueError('Shaper changed')
                    yield
                    if sqm.snapshot()!=live:
                        raise ValueError('Shaper changed')
                    guard()
            stage='measurement'
            start=time.monotonic()
            cpu=os.times()
            commands=dict(sqm.COMMAND_COUNTS)
            summary=exercise(pair,rates,floors,count=count,idle_seconds=idle_seconds,
                             boundary=boundary,always_probe=always_probe)
            end=time.monotonic()
            usage=os.times()
            if source.native_reads!=count+1 or source.parity_checks!=count+1:
                raise ValueError('Incomplete idle experiment parity')
            summary.update(elapsed_seconds=round(end-start,3),
                combined_cpu_seconds=round(sum(usage[:4])-sum(cpu[:4]),6),
                external_commands={k:sqm.COMMAND_COUNTS.get(k,0)-commands.get(k,0)
                                   for k in sqm.NATIVE_COMMANDS})
            stage='cleanup'
            with boundary():
                stack.close()
                if not pair.closed or not source.closed or not owner.closed:
                    raise ValueError('Incomplete idle experiment cleanup')
            stage='final_state'
            with boundary():
                if acceptance.stopped_observation(lease)!=before:
                    raise ValueError('Stopped state changed')
        return dict(result,**summary,ok=True,
            note='Read-only idle-only research; skipped cycles have no current RTT or quorum. No passive equivalence or missed-fault measurement. Strict guards add overhead; not matched-load CPU proof.')
    except (OSError,ValueError,TypeError,RuntimeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='idle_probe_trial_refused',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles',type=int,default=60,choices=range(30,121))
    parser.add_argument('--idle-seconds',type=int,default=3,choices=range(2,6))
    parser.add_argument('--always-probe',action='store_true',help='Measure an actual always-active reference under identical guards')
    args=parser.parse_args()
    row=collect(args.cycles,args.idle_seconds,always_probe=args.always_probe)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

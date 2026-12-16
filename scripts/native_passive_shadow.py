#!/usr/bin/env python3
"""Explicit stopped-service BPF lab check; optional independent ICMP reference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import math
import os
from pathlib import Path
import platform
import socket
import statistics
import subprocess
import tempfile
import time

import native_rc5_acceptance as acceptance
import native_api_shadow as shadow
import adaptive_sqm as sqm
from native_backend import FirewallEpoch
from native_echo_shadow import local_address,cpu,valid_replies
from native_passive_reader import open_pair,CaptureOpenError,CaptureReadError
from hybrid_probe_shadow import freshness,PairedChanges
import passive_sandbox
from passive_scope_shadow import check_cli_scope

SOURCE=shadow.ROOT/'contrib/experimental/native_passive_bpf.c'
PERIODS_MS=(250,500)


def period_seconds(period_ms):
    if type(period_ms) is not int or period_ms not in PERIODS_MS:
        raise ValueError('Invalid passive collection period')
    return period_ms/1000
MAX_SAMPLES=60
MAX_SECONDS=60.


def budget(count):
    if type(count) is not int or not 1<=count<=MAX_SAMPLES:
        raise ValueError('Invalid passive shadow budget')


def measure(count,collect,*,reference=None,clock=time.monotonic,cpu_clock=cpu,sleep=time.sleep,
            period_ms=250):
    """Measure bounded capture coverage; not evidence of path comparability."""
    budget(count)
    period=period_seconds(period_ms)
    reference_stride=1000//period_ms
    if reference is not None and not callable(reference):
        raise ValueError('Invalid independent reference')
    started=clock()
    usage=cpu_clock()
    durations=[]
    gaps=[]
    previous_start=None
    empty_reads=0
    over_period=0
    accepted=with_rtt=recent=0
    last_median=None
    rounds=quorums=paired=uncovered=0
    differences=[]
    recent_differences=[]
    change_agreement=PairedChanges()
    stale_windows=0
    recent_windows=0
    coverage=dict(empty=0,stale_only=0,sparse=0,aged=0,fresh=0)
    fresh_medians=[]
    fresh_p90=[]
    fresh_spread=[]
    exclusions=dict(no_quorum=0,insufficient_freshness=0,reference_too_slow=0,capture_too_late=0)
    for i in range(count):
        at=clock()
        if not 0<=at-started<MAX_SECONDS:
            raise ValueError('Passive shadow time budget')
        if previous_start is not None:
            gap=at-previous_start
            if not math.isfinite(gap) or not 0<=gap<=MAX_SECONDS:
                raise ValueError('Invalid passive collection gap')
            gaps.append(gap*1000)
        previous_start=at
        replies=None
        if reference is not None and i%reference_stride==0:
            replies=reference()
            valid_replies(replies)
            reference_end=clock()
            if not 0<=reference_end-at<=3:
                raise ValueError('Reference round deadline')
            rounds+=1
        collect_start=clock()
        row=collect()
        finished=clock()
        elapsed=finished-collect_start
        if not math.isfinite(elapsed) or not 0<=elapsed<=MAX_SECONDS:
            raise ValueError('Invalid passive shadow clock')
        if (type(row) is not dict or row.get('ok') is not True or row.get('closed') is not False or
                type(row.get('accepted_headers')) is not int or not 0<=row['accepted_headers']<=128):
            raise ValueError('Incomplete passive observation')
        fresh=row['freshness']
        fresh_enough=freshness(fresh)
        recent+=int(fresh_enough)
        rtt=row['rtt']
        median=rtt['median_ms']
        if (type(rtt['samples']) is not int or not 0<=rtt['samples']<=256 or
                (rtt['samples']==0 and median is not None) or
                (rtt['samples']>0 and (type(median) not in (float,int) or
                 not math.isfinite(median) or not 0<=median<=2000))):
            raise ValueError('Invalid passive RTT aggregate')
        recent_rtt=row['recent_rtt']
        if (type(recent_rtt) is not dict or set(recent_rtt)!={'samples','median_ms','p90_ms'} or
                type(recent_rtt['samples']) is not int or recent_rtt['samples']!=fresh['recent_samples'] or
                recent_rtt['samples']>rtt['samples'] or
                any((v is not None if not recent_rtt['samples'] else
                     type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=2000)
                    for v in (recent_rtt['median_ms'],recent_rtt['p90_ms'])) or
                (recent_rtt['samples'] and recent_rtt['median_ms']>recent_rtt['p90_ms'])):
            raise ValueError('Invalid recent passive aggregate')
        recent_windows+=int(recent_rtt['samples']>0)
        stale_windows+=int(rtt['samples']>0 and recent_rtt['samples']==0)
        if fresh['saturated']:
            raise CaptureReadError('capture_merge')
        # Freshness is the capture-time observation, not a promise that
        # all samples are still recent after parent-side validation.
        if fresh_enough:
            category='fresh'
            fresh_medians.append(recent_rtt['median_ms'])
            fresh_p90.append(recent_rtt['p90_ms'])
            fresh_spread.append(recent_rtt['p90_ms']-recent_rtt['median_ms'])
        elif not rtt['samples']:
            category='empty'
        elif not recent_rtt['samples']:
            category='stale_only'
        elif recent_rtt['samples']<3:
            category='sparse'
        else:
            category='aged'
        coverage[category]+=1
        if replies is not None:
            quorum=sum(v is not None for v in replies)>=2
            quorums+=int(quorum)
            # The passive median is an overlapping window of distinct
            # destinations, NOT an ICMP-equivalent baseline. Only compare
            # descriptively when reference and fresh coverage are close.
            exclusion=None
            if not quorum:
                exclusion='no_quorum'
            elif not fresh_enough or median is None:
                exclusion='insufficient_freshness'
            elif reference_end-at>.5:
                exclusion='reference_too_slow'
            elif not 0<=finished-reference_end<=.5 or not 0<=finished-at<=.5:
                exclusion='capture_too_late'
            if exclusion is None:
                paired+=1
                active_median=statistics.median(v for v in replies if v is not None)
                differences.append(abs(median-active_median))
                recent_differences.append(abs(recent_rtt['median_ms']-active_median))
                # A changing ICMP target subset can move the median without
                # a path change. Trend comparison requires the same three
                # targets; the general two-of-three coverage remains separate.
                if all(v is not None for v in replies):
                    change_agreement.observe(at,finished,active_median,recent_rtt['median_ms'])
                else:
                    change_agreement.observe(finished,finished)
            else:
                exclusions[exclusion]+=1
                if quorum:
                    uncovered+=1
                # An unavailable or stale pair breaks the chain, even if
                # the preceding passive window was fresh.
                change_agreement.observe(finished,finished)
        empty_reads+=int(row['accepted_headers']==0)
        over_period+=int(finished-at>period)
        accepted+=row['accepted_headers']
        with_rtt+=int(median is not None)
        last_median=median
        durations.append(elapsed*1000)
        if i+1<count:
            sleep(period)
    elapsed=clock()-started
    used=cpu_clock()-usage
    if not 0<=elapsed<=MAX_SECONDS or not 0<=used<=MAX_SECONDS*4:
        raise ValueError('Invalid passive shadow elapsed/CPU')
    result=dict(samples=count,accepted_headers=accepted,windows_with_rtt=with_rtt,
        windows_with_fresh_coverage=recent,last_window_median_ms=last_median,
        windows_with_recent_rtt=recent_windows,stale_only_windows=stale_windows,
        fresh_coverage_percent=round(100*recent/count,2),
        coverage_breakdown=coverage,
        fresh_rtt_summary=dict(median_of_medians_ms=round(statistics.median(fresh_medians),3) if fresh_medians else None,
            median_of_p90_ms=round(statistics.median(fresh_p90),3) if fresh_p90 else None,
            median_p90_spread_ms=round(statistics.median(fresh_spread),3) if fresh_spread else None),
        elapsed_seconds=round(elapsed,3),cpu_seconds=round(used,6),
        cadence=dict(period_ms=period_ms,reference_stride=reference_stride,
            empty_header_windows=empty_reads,cycles_over_period=over_period,
            median_start_gap_ms=round(statistics.median(gaps),3) if gaps else None,
            max_start_gap_ms=round(max(gaps),3) if gaps else None,
            cpu_percent_of_one_core=round(100*used/elapsed,3) if elapsed>0 else None),
        median_collect_wall_ms=round(statistics.median(durations),3),
        max_collect_wall_ms=round(max(durations),3),
        note='Overlapping passive windows; counts are coverage, not unique RTT samples. CPU includes route/lease checks and reaped children, excludes parent setup and kernel capture cost outside this process. Freshness describes capture-time coverage; cadence reports observed delivery gaps.')
    if reference is not None:
        result.update(reference_rounds=rounds,reference_quorum_rounds=quorums,
            paired_fresh_windows=paired,reference_quorum_without_fresh_pair=uncovered,
            reference_echo_requests=3*rounds,
            median_absolute_reference_difference_ms=round(statistics.median(differences),3) if differences else None,
            median_absolute_recent_reference_difference_ms=round(statistics.median(recent_differences),3) if recent_differences else None,
            reference_fresh_pair_percent=round(100*paired/quorums,2) if quorums else None,
            paired_changes=change_agreement.report(),reference_exclusions=exclusions)
        result['note']+=' Reference comparison includes CLI echo CPU; different destinations and overlapping windows are not path comparability evidence.'
    return result


def build_native_scope(interface,index,local,names,route):
    """Build only fixed lab readers; no installed binary or write authority."""
    import native_route_shadow as routes
    import native_address_shadow as addresses
    from passive_scope_shadow import ScopeGuard,cli_scope_fingerprint

    with tempfile.TemporaryDirectory(prefix='asqm-passive-scope-',dir='/tmp') as tmp:
        def load(module):
            source=Path(tmp)/(module.SOURCE.stem+'.c')
            library=source.with_suffix('.so')
            source.write_bytes(shadow.read_source(module.SOURCE))
            subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                check=True,close_fds=True)
            return ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW)
        rr=routes.RouteReader(load(routes))
        ar=addresses.AddressReader(load(addresses))

    def native():
        observed,rows=ar.collect(interface)
        values=tuple(rr.collect(t) for t in names)
        if observed!=index or any(v[0]!=interface or v[2]!=index for v in values):
            raise ValueError('Passive native scope interface changed')
        if len(rows)!=1 or rows[0][:4]!=local:
            raise ValueError('Passive native scope local address changed')
        return observed,rows,tuple(v[:2] for v in values)

    def cli():
        output=sqm.wan_interface_observation()
        values=tuple(routes.cli_route(t) for t in names)
        if cli_scope_fingerprint(interface,names,output,values)!=route or local_address(output)!=local:
            raise ValueError('Passive CLI scope changed')
        return socket.if_nametoindex(interface),addresses.cli_addresses(output),values

    return ScopeGuard(native,cli)


def collect(count,*,compare_active=False,sandbox_user=None,period_ms=250,native_scope_guard=False,
            event_driven=False):
    budget(count)
    period_seconds(period_ms)
    if (type(compare_active) is not bool or type(native_scope_guard) is not bool or
            type(event_driven) is not bool or (native_scope_guard and sandbox_user is None) or
            (event_driven and (sandbox_user is None or compare_active))):
        raise ValueError('Invalid passive comparison mode')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    scope=None
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires authorized stopped FreeBSD lab')
        stage='identity'
        identity=passive_sandbox.fixture_identity(sandbox_user) if sandbox_user is not None else None
        stage='lease'
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            route=sqm.route_identity()
            interface=sqm.IFACE
            index=socket.if_nametoindex(interface)
            local=local_address(sqm.wan_interface_observation())
            names=tuple(sqm.TARGETS)
            gate=FirewallEpoch()
            guard_calls=0
            def guard():
                nonlocal guard_calls
                guard_calls+=1
                lease()
                if (sqm.IFACE!=interface or socket.if_nametoindex(interface)!=index or
                        tuple(sqm.TARGETS)!=names):
                    raise ValueError('Passive source changed')
                if scope is not None:
                    scope()
                else:
                    check_cli_scope(interface,names,route,local)
                if socket.if_nametoindex(interface)!=index:
                    raise ValueError('Passive source changed')
            stage='source'
            data=shadow.read_source(SOURCE)
            with tempfile.TemporaryDirectory(prefix='asqm-passive-shadow-',dir='/tmp') as tmp:
                source=Path(tmp)/'passive.c'
                library=Path(tmp)/'passive.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='load'
                handle=ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW)
                if native_scope_guard:
                    stage='scope_setup'
                    scope=build_native_scope(interface,index,local,names,route)
                from contextlib import ExitStack
                with ExitStack() as stack:
                    stage='capture_open'
                    with gate.hold() as generation:
                        pair=stack.enter_context(open_pair(handle,interface,local,guard) if identity is None
                            else passive_sandbox.open_sandbox(handle,Path(tmp),interface,local,guard,*identity,count,
                                **({'event_wait_ms':period_ms} if event_driven else {})))
                    stage='capture_read'
                    def sample():
                        if event_driven:
                            return pair.collect(boundary=lambda:gate.hold(generation))
                        with gate.hold(generation):
                            return pair.collect()
                    reference=None
                    if compare_active:
                        pool=stack.enter_context(ThreadPoolExecutor(max_workers=3))
                        def reference():
                            with gate.hold(generation):
                                guard()
                                replies=tuple(pool.map(sqm.ping,names))
                                guard()
                                return replies
                    with sqm.COMMAND_LOCK:
                        command_start=dict(sqm.COMMAND_COUNTS)
                    guard_count_start=guard_calls
                    parity_start=scope.parity_checks if scope is not None else 0
                    scope_start=scope.checks if scope is not None else 0
                    report=measure(count,sample,reference=reference,period_ms=period_ms,
                        **({'sleep':lambda _:time.sleep(.1)} if event_driven else {}))
                    if event_driven:
                        if pair.ready_wakes+pair.timeout_wakes!=count:
                            raise ValueError('Incomplete passive readiness accounting')
                        report['event_wait']=dict(timeout_ms=period_ms,min_pause_ms=100,
                            ready_wakes=pair.ready_wakes,timeout_wakes=pair.timeout_wakes,
                            phase_timing=pair.event_timing())
                        report['note']+=' Event mode waits outside the vendor lease for readiness or bounded timeout, then drains under the original generation; 100 ms pause between cycles; timing includes waiting.'
                    with sqm.COMMAND_LOCK:
                        report['collection_commands']={name:sqm.COMMAND_COUNTS.get(name,0)-command_start.get(name,0)
                            for name in sqm.NATIVE_COMMANDS
                            if sqm.COMMAND_COUNTS.get(name,0)>command_start.get(name,0)}
                    report['collection_guard_calls']=guard_calls-guard_count_start
                    if scope is not None:
                        report['native_scope_checks']=scope.checks
                        report['collection_scope_checks']=scope.checks-scope_start
                        report['collection_scope_parity_checks']=scope.parity_checks-parity_start
                        with gate.hold(generation):
                            lease()
                            scope(force=True)
                            lease()
                        report['final_scope_verified']=True
                        report['note']+=' Native scope is advisory; periodic independent CLI parity and final check required.'
                    if pair.datalink not in ('raw','null'):
                        raise ValueError('Unverified capture datalink')
                    report['datalink']=pair.datalink
                    report['sandboxed']=identity is not None
                    if identity is not None:
                        report['note']+=' Child CPU includes setup and reaping; fixed aggregate IPC only.'
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
        return dict(result,ok=True,**report)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,EOFError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='passive_shadow_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        elif stage=='capture_open' and isinstance(exc,(CaptureOpenError,passive_sandbox.SandboxOpenError)):
            failure['failure_code']=exc.code
        elif stage=='capture_read' and isinstance(exc,CaptureReadError):
            failure['failure_code']=exc.code
        if scope is not None and scope.failure is not None:
            failure['scope_failure']=scope.failure
        return failure


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    parser.add_argument('--period-ms',type=int,choices=PERIODS_MS,default=250,
                        help='bounded sleep between collections (250 or 500 ms)')
    parser.add_argument('--compare-active',action='store_true',
                        help='add a bounded independent CLI echo reference every nominal second')
    parser.add_argument('--event-driven',action='store_true',
                        help='sandbox-only readiness wait experiment; no active reference')
    parser.add_argument('--native-scope-guard',action='store_true',
                        help='experimental sandbox-only native route/address checks with periodic CLI parity')
    parser.add_argument('--sandbox-user',help='existing non-login user for explicit Capsicum capture lab')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=MAX_SAMPLES:
        parser.error('Requires root on FreeBSD, stopped service and 1–60 samples')
    row=collect(args.samples,compare_active=args.compare_active,sandbox_user=args.sandbox_user,
                period_ms=args.period_ms,native_scope_guard=args.native_scope_guard,event_driven=args.event_driven)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

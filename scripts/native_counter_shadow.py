#!/usr/bin/env python3
"""Stopped-service in-process counter shadow. No install, no broker activation."""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import time

import native_api_shadow as shadow
import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm
import native_library

SOURCE=shadow.ROOT/'contrib/experimental/native_counter_api.c'


from native_counter_source import CounterReader,PinnedCounter,CounterEpochFault


def timing(values):
    return dict(median_ms=round(statistics.median(values),3),max_ms=round(max(values),3))


def collect(count):
    if type(count) is not int or not 1<=count<=100:
        raise ValueError('Invalid counter shadow sample count')
    result=dict(schema=1,ok=False,production_authorization=False,
                native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            stage='source'
            data=shadow.read_source(SOURCE)
            gate=acceptance.native_backend.FirewallEpoch()
            with gate.hold() as generation:
                lease()
                interface=sqm.IFACE
                names=tuple(sqm.TARGETS)
                live=sqm.snapshot()
                route=sqm.route_identity()
            def check_scope():
                lease()
                if (sqm.IFACE!=interface or tuple(sqm.TARGETS)!=names or
                        sqm.route_identity()!=route or sqm.snapshot()!=live):
                    raise ValueError('Native epoch changed')
            def guard():
                with gate.hold(generation):
                    check_scope()
            stage='compile'
            with native_library.counter_library(data,hashlib.sha256(data).hexdigest(),guard) as library:
                stage='load'
                reader=CounterReader(library)
                index=None
                native_times=[]
                cli_times=[]
                previous=None
                for _ in range(count):
                    stage='observation'
                    with gate.hold(generation):
                        check_scope()
                        started=time.monotonic()
                        first=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',interface))
                        cli_elapsed=time.monotonic()-started
                        if (not 0<=cli_elapsed<10 or type(first) is not tuple or
                                not shadow.pair(list(first),0,2**64-1) or
                                (previous is not None and any(a<b for a,b in zip(first,previous)))):
                            raise ValueError('Counter epoch changed')
                        started=time.monotonic()
                        row=reader.collect(interface)
                        native_elapsed=time.monotonic()-started
                        if not 0<=native_elapsed<10:
                            raise ValueError('Invalid native counter duration')
                        last=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',interface))
                        if not 0<=time.monotonic()-started<10:
                            raise ValueError('Counter bracket deadline exceeded')
                        observed=shadow.counters(row,first,last)
                        if index is not None and observed!=index:
                            raise ValueError('Counter epoch changed')
                        index=observed
                        previous=last
                        check_scope()
                    cli_times.append(cli_elapsed*1000)
                    native_times.append(native_elapsed*1000)
                guard()
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,native=timing(native_times),
                        cli=timing(cli_times),subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError,
            RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='counter_shadow_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        return failure


def collect_owner(count,epochs):
    """Stopped lab only: one library owner, independent serial epochs.

    Every observation is CLI-bracketed. Preserve an independent outer
    high-water/index proof so a reset between fresh epochs is not hidden.
    No controller, journal, shaper write or source activation.
    """
    if (type(count) is not int or type(epochs) is not int or
            not 2<=epochs<=10 or not 2*epochs<=count<=100 or count%epochs):
        raise ValueError('Invalid counter owner budget')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if before.get('ok') is not True:
                raise ValueError('Unverified stopped state')
            gate=acceptance.native_backend.FirewallEpoch()
            with gate.hold() as generation:
                lease()
                interface=sqm.IFACE
                names=tuple(sqm.TARGETS)
                route=sqm.route_identity()
                live=sqm.snapshot()
            def check_scope():
                lease()
                if (sqm.IFACE!=interface or tuple(sqm.TARGETS)!=names or
                        sqm.route_identity()!=route or sqm.snapshot()!=live):
                    raise ValueError('Counter owner scope changed')
            def guard():
                with gate.hold(generation):
                    check_scope()
            highwater=None
            index=None
            cli_reads=0
            def cli():
                nonlocal highwater,cli_reads
                values=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',interface))
                if (type(values) is not tuple or not shadow.pair(list(values),0,2**64-1) or
                        (highwater is not None and any(a<b for a,b in zip(values,highwater)))):
                    raise ValueError('Counter owner CLI high-water changed')
                highwater=values
                cli_reads+=1
                return values
            stage='source'
            data=shadow.read_source(SOURCE)
            times=[]
            native_reads=parity=completed=0
            stage='compile'
            with native_library.counter_epoch_owner(data,hashlib.sha256(data).hexdigest(),guard) as owner:
                stage='observation'
                for _ in range(epochs):
                    with owner.open(interface,cli,guard) as counter:
                        if counter.native_reads!=0 or counter.index is not None:
                            raise ValueError('Counter owner retained old state')
                        for _ in range(count//epochs):
                            with gate.hold(generation):
                                check_scope()
                                start=time.monotonic()
                                counter()
                                elapsed=time.monotonic()-start
                                if not 0<=elapsed<10 or not counter.last_bracketed:
                                    raise ValueError('Unverified counter owner observation')
                                if index is not None and counter.index!=index:
                                    raise ValueError('Counter owner interface changed')
                                index=counter.index
                                check_scope()
                            times.append(elapsed*1000)
                        native_reads+=counter.native_reads
                        parity+=counter.parity_checks
                    if not counter.closed or owner.closed:
                        raise ValueError('Counter owner teardown failed')
                    completed+=1
                guard()
            stage='final_state'
            if (not owner.closed or acceptance.stopped_observation(lease)!=before or
                    (native_reads,parity,cli_reads,completed)!=(count,count,2*count,epochs)):
                raise ValueError('Counter owner acceptance incomplete')
            return dict(result,ok=True,samples=count,epochs=completed,
                native_reads=native_reads,cli_parity_checks=parity,cli_counter_reads=cli_reads,
                library_contexts=1,bracket_wall=timing(times),
                note='Serial stopped counter epochs; full CLI parity, no write authority. Bracket timing includes CLI; excludes scope and setup. Not a continuous backend or resource bound.')
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError,
            RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='counter_owner_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        if isinstance(exc,CounterEpochFault):
            failure['counter_failure']=exc.reason
        return failure


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    parser.add_argument('--owner-epochs',type=int,help='optional serial owner epochs (2–10), samples divisible by epochs')
    args=parser.parse_args()
    if args.owner_epochs is not None and (not 2<=args.owner_epochs<=10 or
            args.samples<2*args.owner_epochs or args.samples%args.owner_epochs):
        parser.error('Invalid serial counter owner budget')
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=100:
        parser.error('Requires root on FreeBSD, stopped service and 1–100 samples')
    row=collect(args.samples) if args.owner_epochs is None else collect_owner(args.samples,args.owner_epochs)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

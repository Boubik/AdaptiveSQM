#!/usr/bin/env python3
"""Stopped-service in-process counter shadow. No install, no broker activation."""
import argparse
from contextlib import contextmanager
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


class CounterScope:
    """One stopped vendor generation and independently pinned WAN/shaper scope."""
    def __init__(self,lease):
        self.lease=lease
        self.gate=acceptance.native_backend.FirewallEpoch()
        with self.gate.hold() as self.generation:
            lease()
            self.interface=sqm.IFACE
            self.names=tuple(sqm.TARGETS)
            self.live=sqm.snapshot()
            self.route=sqm.route_identity()

    def check(self):
        self.lease()
        if (sqm.IFACE!=self.interface or tuple(sqm.TARGETS)!=self.names or
                sqm.route_identity()!=self.route or sqm.snapshot()!=self.live):
            raise ValueError('Native counter scope changed')

    @contextmanager
    def bracket(self):
        with self.gate.hold(self.generation):
            self.check()
            yield
            self.check()

    def guard(self):
        with self.gate.hold(self.generation):
            self.check()


def sparse_trial(reader,scope,count):
    """Lab only. No observation from this trial can authorize a write."""
    def cli():
        return sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',scope.interface))
    source=PinnedCounter(reader,scope.interface,cli,parity_interval=5,max_parity_seconds=10)
    verified=[]
    native=[]
    gap=peak=0
    try:
        for i in range(count):
            if i:
                time.sleep(1)  # never hold the firewall gate across sleep
            with scope.bracket():
                started=time.monotonic()
                source.read(verify=i==count-1)
                elapsed=time.monotonic()-started
                if not 0<=elapsed<10:
                    raise ValueError('Counter deadline exceeded')
                if source.last_bracketed:
                    verified.append(elapsed*1000)
                    gap=0
                else:
                    gap+=1
                    peak=max(peak,gap)
                    native.append(elapsed*1000)
                if gap>4 or (gap and i in (0,count-1)):
                    raise ValueError('Counter parity gap')
        reads=2*source.parity_checks
        return dict(samples=count,native_reads=source.native_reads,
                    cli_parity_checks=source.parity_checks,cli_counter_reads=reads,
                    native_only_samples=len(native),peak_native_only_run=peak,
                    modeled_netstat_calls_saved=count-reads,
                    verified_wall=timing(verified),native_only_wall=timing(native) if native else None)
    finally:
        source.retire()


def collect(count,*,sparse=False):
    if type(sparse) is not bool or type(count) is not int or not (10 if sparse else 1)<=count<=100:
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
            scope=CounterScope(lease)
            interface=scope.interface
            stage='compile'
            with native_library.counter_library(data,hashlib.sha256(data).hexdigest(),scope.guard) as library:
                stage='load'
                reader=CounterReader(library)
                if sparse:
                    stage='sparse_observation'
                    trial=sparse_trial(reader,scope,count)
                else:
                    index=None
                    native_times=[]
                    cli_times=[]
                    previous=None
                    for _ in range(count):
                        stage='observation'
                        with scope.bracket():
                            bracket_started=time.monotonic()
                            started=bracket_started
                            first=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',interface))
                            first_done=time.monotonic()
                            cli_elapsed=first_done-started
                            if (not 0<=cli_elapsed<10 or type(first) is not tuple or
                                    not shadow.pair(list(first),0,2**64-1) or
                                    (previous is not None and any(a<b for a,b in zip(first,previous)))):
                                raise ValueError('Counter epoch changed')
                            started=first_done
                            row=reader.collect(interface)
                            native_done=time.monotonic()
                            native_elapsed=native_done-started
                            if not 0<=native_elapsed<10:
                                raise ValueError('Invalid native counter duration')
                            last=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',interface))
                            finished=time.monotonic()
                            if not native_done<=finished< bracket_started+10:
                                raise ValueError('Counter bracket deadline exceeded')
                            observed=shadow.counters(row,first,last)
                            if index is not None and observed!=index:
                                raise ValueError('Counter epoch changed')
                            index=observed
                            previous=last
                        cli_times.append(cli_elapsed*1000)
                        native_times.append(native_elapsed*1000)
                scope.guard()
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            if sparse:
                return dict(result,ok=True,mode='sparse',**trial)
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
            scope=CounterScope(lease)
            interface=scope.interface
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
            with native_library.counter_epoch_owner(data,hashlib.sha256(data).hexdigest(),scope.guard) as owner:
                stage='observation'
                for _ in range(epochs):
                    with owner.open(interface,cli,scope.guard) as counter:
                        if counter.native_reads!=0 or counter.index is not None:
                            raise ValueError('Counter owner retained old state')
                        for _ in range(count//epochs):
                            with scope.bracket():
                                start=time.monotonic()
                                counter()
                                elapsed=time.monotonic()-start
                                if not 0<=elapsed<10 or not counter.last_bracketed:
                                    raise ValueError('Unverified counter owner observation')
                                if index is not None and counter.index!=index:
                                    raise ValueError('Counter owner interface changed')
                                index=counter.index
                            times.append(elapsed*1000)
                        native_reads+=counter.native_reads
                        parity+=counter.parity_checks
                    if not counter.closed or owner.closed:
                        raise ValueError('Counter owner teardown failed')
                    completed+=1
                scope.guard()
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
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--sparse',action='store_true',help='lab only, 10–100 samples spaced one second apart')
    modes.add_argument('--owner-epochs',type=int,help='optional serial owner epochs (2–10), samples divisible by epochs')
    args=parser.parse_args()
    if args.owner_epochs is not None and (not 2<=args.owner_epochs<=10 or
            args.samples<2*args.owner_epochs or args.samples%args.owner_epochs):
        parser.error('Invalid serial counter owner budget')
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=100:
        parser.error('Requires root on FreeBSD, stopped service and 1–100 samples')
    if args.sparse and args.samples<10:
        parser.error('Sparse trial requires at least 10 samples')
    if args.owner_epochs is not None:
        row=collect_owner(args.samples,args.owner_epochs)
    elif args.sparse:
        row=collect(args.samples,sparse=True)
    else:
        row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

#!/usr/bin/env python3
"""Stopped-service in-process counter shadow. No install, no broker activation."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import platform
import resource
import statistics
import subprocess
import time

import native_api_shadow as shadow
import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm
import native_library

SOURCE=shadow.ROOT/'contrib/experimental/native_counter_api.c'


from native_counter_source import CounterReader,PinnedCounter,CounterEpochFault,ReferenceEndpoint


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


class LinkReference:
    """Pin the independent CLI index across all reader rotations."""
    def __init__(self,interface):
        self.interface=interface
        self.index=None
        self.calls=0
        self.minimum=None

    def __call__(self):
        index,values=sqm.parse_counter_link(
            sqm.run('/usr/bin/netstat','-ibn','-I',self.interface),self.interface)
        if ((self.index is not None and index!=self.index) or
                (self.minimum is not None and any(a<b for a,b in zip(values,self.minimum)))):
            raise ValueError('Counter reference epoch changed')
        self.index,self.minimum=index,values
        self.calls+=1
        return values

    def check(self,index):
        if self.index is None or index!=self.index:
            raise ValueError('Counter link identity mismatch')


def combined_cpu():
    child=resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time()+child.ru_utime+child.ru_stime


def sparse_trial(reader,scope,count,epochs=1,*,reference_endpoint=False):
    """Carry only the CLI lower bound and interface identity across epochs."""
    if (type(epochs) is not int or type(count) is not int or
            not 1<=epochs<=10 or not 10*epochs<=count<=100 or count%epochs):
        raise ValueError('Invalid sparse epoch budget')
    cli=LinkReference(scope.interface)
    verified=[]
    native=[]
    verified_cpu=[]
    native_cpu=[]
    if type(reference_endpoint) is not bool:
        raise ValueError('Invalid counter mode')
    adapter=ReferenceEndpoint if reference_endpoint else PinnedCounter
    minimum=None
    gap=peak=parity=total=0
    size=count//epochs
    for epoch in range(epochs):
        source=adapter(reader,scope.interface,cli,parity_interval=5,max_parity_seconds=10,
                             expected_index=cli.index,minimum_counters=minimum)
        try:
            for i in range(size):
                if epoch or i:
                    time.sleep(1)  # never hold the firewall gate across sleep
                with scope.bracket():
                    started=time.monotonic()
                    cpu_start=combined_cpu()
                    source.read(verify=i in (0,size-1))
                    cli.check(source.index)
                    cpu=combined_cpu()-cpu_start
                    elapsed=time.monotonic()-started
                    if not 0<=elapsed<10 or not 0<=cpu<60:
                        raise ValueError('Counter timing invalid')
                    if source.last_bracketed:
                        verified.append(elapsed*1000)
                        verified_cpu.append(cpu*1000)
                        gap=0
                    else:
                        gap+=1
                        peak=max(peak,gap)
                        native.append(elapsed*1000)
                        native_cpu.append(cpu*1000)
                    if gap>4 or (gap and i in (0,size-1)):
                        raise ValueError('Counter parity gap')
            minimum=source.minimum
            total+=source.native_reads
            parity+=source.parity_checks
        finally:
            source.retire()
    if total!=count or cli.calls!=(1 if reference_endpoint else 2)*parity or parity!=len(verified):
        raise ValueError('Incomplete sparse counter trial')
    return dict(samples=count,epochs=epochs,native_reads=total+int(reference_endpoint)*parity,
                counter_cpu_total_ms=round(sum(verified_cpu)+sum(native_cpu),3),
                counter_cpu_ms_per_sample=round((sum(verified_cpu)+sum(native_cpu))/count,4),
                cli_parity_checks=parity,cli_counter_reads=cli.calls,
                native_only_samples=len(native),peak_native_only_run=peak,
                modeled_netstat_calls_saved=count-cli.calls,
                verified_cpu=timing(verified_cpu),native_only_cpu=timing(native_cpu) if native else None,
                verified_wall=timing(verified),native_only_wall=timing(native) if native else None,
                note='Read CPU includes reaped children. Excludes compilation, scope checks and sleeps. No control authority.')


def compare_trial(reader,scope,count):
    """Time both paths in each stopped observation, alternating order.

    Extra control reads check every direct-only result. Their cost is
    reported separately and never renews the candidate's parity budget.
    """
    if type(count) is not int or not 10<=count<=100:
        raise ValueError('Invalid comparison budget')
    baseline=LinkReference(scope.interface)
    reference=LinkReference(scope.interface)
    candidate=ReferenceEndpoint(reader,scope.interface,reference)
    cpu={'cli':[],'candidate':[]}
    wall={'cli':[],'candidate':[]}
    minimum=None
    try:
        for i in range(count):
            if i:
                time.sleep(1)
            with scope.bracket():
                for mode in (('cli','candidate') if i%2==0 else ('candidate','cli')):
                    start=time.monotonic()
                    before=combined_cpu()
                    if mode=='cli':
                        low=high=baseline()
                    else:
                        low=candidate.read(verify=i==count-1)
                        high=candidate.minimum
                    used=combined_cpu()-before
                    duration=time.monotonic()-start
                    if not (0<=used<60 and 0<=duration<10):
                        raise ValueError('Invalid comparison timing')
                    if minimum is not None and any(a<b for a,b in zip(low,minimum)):
                        raise ValueError('Cross-source counter regression')
                    minimum=high
                    cpu[mode].append(used*1000)
                    wall[mode].append(duration*1000)
                baseline.check(candidate.index)
        if (baseline.calls!=count or candidate.native_reads!=count or
                reference.calls!=candidate.parity_checks or not candidate.last_bracketed):
            raise ValueError('Incomplete comparison')
        control=sum(cpu['cli'])
        trial=sum(cpu['candidate'])
        return dict(samples=count,control_netstat_calls=baseline.calls,
                    candidate_netstat_calls=reference.calls,direct_reads=candidate.direct_reads,
                    control_cpu_ms=round(control,3),candidate_cpu_ms=round(trial,3),
                    cpu_delta_ms_per_sample=round((trial-control)/count,4),
                    control_wall=timing(wall['cli']),candidate_wall=timing(wall['candidate']),
                    note='Paired counter reads only. Includes reaped children. Excludes guards, compilation and sleeps. Negative delta means lower candidate CPU.')
    finally:
        candidate.retire()


def wan_trial(reader,scope,count,*,load=False):
    """Run the actual light adapter under stopped guards, with no controller."""
    from types import SimpleNamespace
    from native_light import Light
    cfg=SimpleNamespace(interface=scope.interface,targets=scope.names)
    stats=dict(rounds=0,reads=0,checks=0,fallbacks=0)
    if load:
        stats.update(echo_sent=0,echo_matched=0)
    adapter=Light(reader,cfg,scope.route,stats,log=lambda *args,**kwargs:None)
    minimum=(0,0)
    times=[]
    costs=[]
    replies=0
    try:
        for i in range(count):
            if i:
                time.sleep(1)
            with scope.bracket():
                start=time.monotonic()
                cpu=combined_cpu()
                minimum=adapter.begin_load(minimum,start) if load else adapter.read(minimum)
                if minimum is None:
                    raise ValueError('WAN counters refused')
                row=adapter.probe()
                if load and (row is None or not adapter.finish_load()):
                    raise ValueError('Load route refused')
                costs.append((combined_cpu()-cpu)*1000)
                times.append((time.monotonic()-start)*1000)
                if row is None:
                    raise ValueError('WAN probes refused')
                replies+=sum(v is not None for v in row)
        return dict(samples=count,requests=3*count,replies=replies,
                    adapter_cpu=timing(costs),adapter_wall=timing(times),native_light=stats.copy())
    finally:
        adapter.close()


def collect(count,*,sparse=False,epochs=1,reference_endpoint=False,compare=False,wan=False,load=False):
    if type(load) is not bool or (load and not wan):
        raise ValueError('Load mode requires WAN')
    if type(wan) is not bool or (wan and (compare or sparse or type(count) is not int or count<12)):
        raise ValueError('WAN trial needs at least 12 samples')
    if type(compare) is not bool or (compare and (sparse or type(count) is not int or count<10)):
        raise ValueError('Invalid comparison mode')
    if type(reference_endpoint) is not bool or (reference_endpoint and not sparse):
        raise ValueError('Invalid counter mode')
    if type(sparse) is not bool or type(count) is not int or not (10 if sparse else 1)<=count<=100:
        raise ValueError('Invalid counter shadow sample count')
    if (type(epochs) is not int or not 1<=epochs<=10 or
            (epochs!=1 and (not sparse or count<epochs*10 or count%epochs))):
        raise ValueError('Invalid sparse epoch budget')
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
            if load:
                from native_light import combined_source
                data=combined_source(data,shadow.read_source(SOURCE.with_name('native_route_api.c'))+b'\n'+
                                     shadow.read_source(SOURCE.with_name('native_address_api.c'))+b'\n'+
                                     shadow.read_source(SOURCE.with_name('native_echo_api.c')))
            scope=CounterScope(lease)
            interface=scope.interface
            stage='compile'
            with native_library.counter_library(data,hashlib.sha256(data).hexdigest(),scope.guard) as library:
                stage='load'
                if wan:
                    from native_counter_source import WanReader
                    reader=WanReader(library)
                    if load:
                        from native_counter_source import RouteReader, AddressReader
                        reader.addresses=AddressReader(library)
                        reader.routes=RouteReader(library)
                        from native_counter_source import EchoCodec
                        reader.echo_codec=EchoCodec(library)
                else:
                    reader=CounterReader(library)
                if wan:
                    stage='wan_load' if load else 'wan_light'
                    trial=wan_trial(reader,scope,count,load=load)
                elif compare:
                    stage='comparison'
                    trial=compare_trial(reader,scope,count)
                elif sparse:
                    stage='sparse_observation'
                    trial=sparse_trial(reader,scope,count,epochs,reference_endpoint=reference_endpoint)
                else:
                    reference=LinkReference(interface)
                    index=None
                    native_times=[]
                    cli_times=[]
                    native_cpu=[]
                    cli_cpu=[]
                    previous=None
                    for _ in range(count):
                        stage='observation'
                        with scope.bracket():
                            bracket_started=time.monotonic()
                            started=bracket_started
                            cpu_start=combined_cpu()
                            first=reference()
                            cli_cpu.append((combined_cpu()-cpu_start)*1000)
                            first_done=time.monotonic()
                            cli_elapsed=first_done-started
                            if (not 0<=cli_elapsed<10 or type(first) is not tuple or
                                    not shadow.pair(list(first),0,2**64-1) or
                                    (previous is not None and any(a<b for a,b in zip(first,previous)))):
                                raise ValueError('Counter epoch changed')
                            started=first_done
                            cpu_start=combined_cpu()
                            row=reader.collect(interface)
                            native_cpu.append((combined_cpu()-cpu_start)*1000)
                            native_done=time.monotonic()
                            native_elapsed=native_done-started
                            if not 0<=native_elapsed<10:
                                raise ValueError('Invalid native counter duration')
                            last=reference()
                            finished=time.monotonic()
                            if not native_done<=finished< bracket_started+10:
                                raise ValueError('Counter bracket deadline exceeded')
                            observed=shadow.counters(row,first,last)
                            reference.check(observed)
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
            if wan:
                return dict(result,ok=True,mode='wan_load' if load else 'wan_light',**trial)
            if compare:
                return dict(result,ok=True,mode='paired_comparison',**trial)
            if sparse:
                return dict(result,ok=True,mode='reference_endpoint' if reference_endpoint else 'sparse',**trial)
            return dict(result,ok=True,samples=count,native=timing(native_times),
                        cli=timing(cli_times),native_cpu=timing(native_cpu),cli_cpu=timing(cli_cpu),
                        subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError,
            RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='counter_shadow_refused_or_incomplete',failed_stage=stage)
        if stage=='lease':
            failure.update(acceptance.lease_diagnostic(exc))
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        if isinstance(exc,CounterEpochFault):
            failure['counter_failure']=exc.reason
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
            cli=LinkReference(interface)
            index=None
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
                                cli.check(counter.index)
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
            cli_reads=cli.calls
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
        if stage=='lease':
            failure.update(acceptance.lease_diagnostic(exc))
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        if isinstance(exc,CounterEpochFault):
            failure['counter_failure']=exc.reason
        return failure


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--wan-load',action='store_true',help='Stopped full WAN/RTM_GET and echo trial')
    modes.add_argument('--wan-light',action='store_true',help='Stopped WAN and active echo trial, 12–100 rounds')
    modes.add_argument('--compare',action='store_true',help='Alternate CLI and candidate in each guarded sample')
    modes.add_argument('--sparse',action='store_true',help='lab only, 10–100 samples spaced one second apart')
    modes.add_argument('--owner-epochs',type=int,help='optional serial owner epochs (2–10), samples divisible by epochs')
    parser.add_argument('--sparse-epochs',type=int,default=1,help='independent sparse readers, at least 10 samples each')
    parser.add_argument('--reference-endpoint',action='store_true',help='Use one indexed netstat between direct reads in sparse trials')
    args=parser.parse_args()
    if args.reference_endpoint and not args.sparse:
        parser.error('Reference endpoints require --sparse')
    if (not 1<=args.sparse_epochs<=10 or (args.sparse_epochs!=1 and
            (not args.sparse or args.samples<10*args.sparse_epochs or args.samples%args.sparse_epochs))):
        parser.error('Invalid sparse epoch budget')
    if args.owner_epochs is not None and (not 2<=args.owner_epochs<=10 or
            args.samples<2*args.owner_epochs or args.samples%args.owner_epochs):
        parser.error('Invalid serial counter owner budget')
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=100:
        parser.error('Requires root on FreeBSD, stopped service and 1–100 samples')
    if (args.sparse or args.compare) and args.samples<10:
        parser.error('Sparse trial requires at least 10 samples')
    if args.owner_epochs is not None:
        row=collect_owner(args.samples,args.owner_epochs)
    elif args.wan_light or args.wan_load:
        if args.samples<12:
            parser.error('WAN trial needs at least 12 samples')
        row=collect(args.samples,wan=True,load=args.wan_load)
    elif args.compare:
        row=collect(args.samples,compare=True)
    elif args.sparse:
        row=collect(args.samples,sparse=True,epochs=args.sparse_epochs,reference_endpoint=args.reference_endpoint)
    else:
        row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

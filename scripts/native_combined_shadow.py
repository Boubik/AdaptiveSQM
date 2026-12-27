#!/usr/bin/env python3
"""Combined native/CLI observation under one stopped-service lease.

Experimental only: no replacement for rule ownership, no live activation.
"""
import argparse
from contextlib import nullcontext
import ctypes
from time import process_time_ns
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import time

import native_api_shadow as shadow
import adaptive_sqm as sqm
import native_rc5_acceptance as acceptance
import native_counter_shadow as counter
import native_route_shadow as route
import native_address_shadow as address
import native_topology_shadow as topology
import native_fq_shadow as fq
import native_rule_shadow as rules
import native_queue_shadow as queue
from native_counter_source import WanReader

class ShaperReader:
    """One scheduler dump and one queue dump, with no partial publication."""
    def __init__(self,library):
        self.library=library
        abi=library.asqm_shaper_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Combined shaper ABI mismatch')
        self.read=library.asqm_read_shaper
        self.read.argtypes=[ctypes.c_uint32]*4+[
            ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_int64)]
        self.read.restype=ctypes.c_int

    def collect(self,ids,queues):
        if not topology.valid_pair(ids) or not topology.valid_pair(queues):
            raise ValueError('Invalid selected shaper')
        rates=(ctypes.c_uint64*2)()
        parameters=(ctypes.c_int64*14)()
        if self.read(*ids,*queues,rates,parameters)!=0 or not all(0<v<2**32 for v in rates):
            raise ValueError('Combined shaper observation refused')
        return (dict(schema=1,ids=list(ids),bps=list(rates),bandwidth_bits=32),
                (queue.checked(parameters[:7]),queue.checked(parameters[7:])))


READERS=(('counter',counter.SOURCE,WanReader),
         ('route',route.SOURCE,route.RouteReader),
         ('shaper',topology.SOURCE,ShaperReader),
         ('fq',fq.SOURCE,fq.FqReader),
         ('rules',rules.SOURCE,rules.RuleReader))


def build(directory):
    readers={}
    for name,source,wrapper in READERS:
        data=shadow.read_source(source)
        path=directory/(name+'.c')
        library=directory/(name+'.so')
        path.write_bytes(data)
        subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
            '-fPIC','-shared','-fvisibility=hidden',str(path),'-o',str(library)],
            env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,
            timeout=30,check=True,close_fds=True)
        readers[name]=wrapper(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
    return readers


def cli(iface,targets):
    live,rule_text=sqm.snapshot_with_rules()
    return dict(snapshot=live,
                rules=rules.cli_rules(rule_text),
                routes=tuple(route.cli_route(t) for t in targets),
                addresses=address.cli_addresses(sqm.wan_interface_observation()),
                counters=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface)))


def native(readers,iface,targets,live):
    rates,parameters=readers['shaper'].collect(live[0],topology.selected_queues(live))
    counters,addresses=readers['counter'].collect_link(iface)
    return dict(routes=readers['route'].collect_set(tuple(targets)),
                addresses=addresses,counters=counters,
                rates=rates,
                fq=readers['fq'].collect(live[0]),
                rules=readers['rules'].collect(live,iface),
                queues=parameters)


def compare(first,observed,last,live,iface):
    if first['snapshot']!=live or last['snapshot']!=live:
        raise ValueError('Combined CLI shaper changed')
    if (first['routes']!=last['routes'] or len(observed['routes'])!=3 or
            tuple(v[:2] for v in observed['routes'])!=first['routes'] or
            any(v[0]!=iface for v in observed['routes'])):
        raise ValueError('Combined route parity failed')
    addr_index,rows=observed['addresses']
    if rows!=first['addresses'] or rows!=last['addresses']:
        raise ValueError('Combined address parity failed')
    index=shadow.counters(observed['counters'],first['counters'],last['counters'])
    if addr_index!=index or any(v[2]!=index for v in observed['routes']):
        raise ValueError('Combined interface index mismatch')
    rates=shadow.bandwidth(observed['rates'],live[0],live[1])
    if observed['fq']!=fq.cli_parameters(live):
        raise ValueError('Combined FQ-CoDel parity failed')
    rule_rows=rules.parity(observed['rules'],first['rules'],last['rules'],live)
    queue_rows=tuple(queue.checked(r) for r in observed['queues'])
    if tuple(r[:6] for r in queue_rows)!=queue.cli_parameters(live):
        raise ValueError('Combined queue parity failed')
    # No dynamic counters in the epoch key. Exact rates and every stable
    # observed native field must agree across the entire stopped test.
    return (index,observed['routes'],rows,tuple(observed['rates']['bps']),observed['fq'],rule_rows,queue_rows),rates


def verified_burst(batch,first,last,live,iface):
    """Reject intermediate drift, including a reset hidden by the final sample."""
    prior=first['counters']
    anchor=None
    for observed in batch:
        key,check=compare(first,observed,last,live,iface)
        current=observed['counters']['counters']
        if (anchor is not None and anchor!=key) or any(a<b for a,b in zip(current,prior)):
            raise ValueError('Native burst changed')
        anchor,prior=key,current
    if anchor is None:
        raise ValueError('Empty native burst')
    return anchor,check


def collect(count,burst=1,*,held_lease=None):
    if type(count) is not int or not 1<=count<=20 or type(burst) is not int or not 1<=burst<=10:
        raise ValueError('Invalid combined sample count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        context=acceptance.stopped_lease() if held_lease is None else nullcontext(held_lease)
        with context as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            live=sqm.snapshot()
            route_token=sqm.route_identity()
            iface=sqm.IFACE
            targets=tuple(sqm.TARGETS)
            if len(targets)!=3 or len(set(targets))!=3:
                raise ValueError('Unexpected target set')
            topology.selected_queues(live)
            fq.cli_parameters(live)
            queue.cli_parameters(live)
            native_times=[]
            cpu_times=[]
            cli_times=[]
            epoch=None
            previous=None
            rounding=0
            with tempfile.TemporaryDirectory(prefix='asqm-combined-shadow-') as tmp:
                stage='compile'
                readers=build(Path(tmp))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route_token:
                        raise ValueError('Combined route changed')
                    start=time.monotonic()
                    first=cli(iface,targets)
                    cli_times.append((time.monotonic()-start)*1000)
                    batch=[]
                    for _ in range(burst):
                        lease()
                        start=time.monotonic()
                        cpu=process_time_ns()
                        batch.append(native(readers,iface,targets,live))
                        cpu_times.append((process_time_ns()-cpu)/1e6)
                        native_times.append((time.monotonic()-start)*1000)
                    last=cli(iface,targets)
                    key,check=verified_burst(batch,first,last,live,iface)
                    if ((epoch is not None and epoch!=key) or
                            (previous is not None and any(a<b for a,b in zip(first['counters'],previous))) or
                            sqm.route_identity()!=route_token):
                        raise ValueError('Combined epoch changed')
                    epoch=key
                    previous=last['counters']
                    rounding=max(rounding,check['maximum_rounding_bps'])
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,maximum_rounding_bps=rounding,
                        fast_pair_only=len(epoch[5])==2,native_samples=count*burst,native_cpu_ms=counter.timing(cpu_times),
                        native_batch=counter.timing(native_times),cli_batch=counter.timing(cli_times),
                        subprocesses_per_native_read=0,dummynet_inventory_dumps_per_batch=2,
                        selected_queue_semantics=True,note='Only selected plain queue rules are checked semantically. No write authority.')
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='combined_shadow_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        return failure


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=5)
    parser.add_argument('--burst',type=int,choices=range(1,11),default=1)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=20:
        parser.error('Requires root on FreeBSD, clean stopped service and 1–20 samples')
    row=collect(args.samples,args.burst)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

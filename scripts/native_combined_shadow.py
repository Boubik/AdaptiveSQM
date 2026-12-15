#!/usr/bin/env python3
"""Combined native/CLI observation under one stopped-service lease.

Experimental only: no replacement for rule ownership, no live activation.
"""
import argparse
import ctypes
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

READERS=(('counter',counter.SOURCE,counter.CounterReader),
         ('route',route.SOURCE,route.RouteReader),
         ('address',address.SOURCE,address.AddressReader),
         ('topology',topology.SOURCE,topology.TopologyReader),
         ('fq',fq.SOURCE,fq.FqReader))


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
    return dict(snapshot=sqm.snapshot(),
                routes=tuple(route.cli_route(t) for t in targets),
                addresses=address.cli_addresses(sqm.wan_interface_observation()),
                counters=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface)))


def native(readers,iface,targets,live):
    return dict(routes=tuple(readers['route'].collect(t) for t in targets),
                addresses=readers['address'].collect(iface),
                counters=readers['counter'].collect(iface),
                rates=readers['topology'].collect(live[0],topology.selected_queues(live)),
                fq=readers['fq'].collect(live[0]))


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
    # No dynamic counters in the epoch key. Exact rates and every stable
    # observed native field must agree across the entire stopped test.
    return (index,observed['routes'],rows,tuple(observed['rates']['bps']),observed['fq']),rates


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid combined sample count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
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
            native_times=[]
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
                    start=time.monotonic()
                    observed=native(readers,iface,targets,live)
                    native_times.append((time.monotonic()-start)*1000)
                    last=cli(iface,targets)
                    key,check=compare(first,observed,last,live,iface)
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
                        native_batch=counter.timing(native_times),cli_batch=counter.timing(cli_times),
                        subprocesses_per_native_read=0,
                        note='Native batch excludes full IPFW rule ownership and queue parameter verification.')
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='combined_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=5)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=20:
        parser.error('Requires root on FreeBSD, clean stopped service and 1–20 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

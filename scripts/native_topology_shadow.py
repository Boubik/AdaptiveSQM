#!/usr/bin/env python3
"""Stopped-service Dummynet topology parity; not a complete IPFW observation."""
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
import native_counter_shadow as counter
import native_rc5_acceptance as acceptance

SOURCE=shadow.ROOT/'contrib/experimental/native_topology_api.c'


def selected_queues(live):
    ids,rates,signatures=live
    queues=tuple(int(v[1]) for v in signatures)
    if not valid_pair(ids) or not valid_pair(queues):
        raise ValueError('Invalid selected topology')
    return queues


def valid_pair(pair):
    return (type(pair) is tuple and len(pair)==2 and pair[0]!=pair[1] and
            all(type(v) is int and 1<=v<=65535 for v in pair))


class TopologyReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_topology_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Topology ABI mismatch')
        self.read=library.asqm_read_topology
        self.read.argtypes=[ctypes.c_uint32]*4+[ctypes.POINTER(ctypes.c_uint64)]
        self.read.restype=ctypes.c_int

    def collect(self,ids,queues):
        if not valid_pair(ids) or not valid_pair(queues):
            raise ValueError('Invalid selected topology')
        out=(ctypes.c_uint64*2)()
        if self.read(*ids,*queues,out)!=0 or not all(0<v<2**32 for v in out):
            raise ValueError('Native topology refused')
        return dict(schema=1,ids=list(ids),bps=list(out),bandwidth_bits=32)


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid topology sample count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            stage='source'
            data=shadow.read_source(SOURCE)
            live=sqm.snapshot()
            ids,rates=live[:2]
            queues=selected_queues(live)
            route=sqm.route_identity()
            times=[]
            cli_times=[]
            exact=None
            rounding=0
            with tempfile.TemporaryDirectory(prefix='asqm-topology-shadow-') as tmp:
                source=Path(tmp)/'topology.c'
                library=Path(tmp)/'topology.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,
                    timeout=30,check=True,close_fds=True)
                stage='load'
                reader=TopologyReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route:
                        raise ValueError('Route changed')
                    start=time.monotonic()
                    first=sqm.snapshot()
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    row=reader.collect(ids,queues)
                    times.append((time.monotonic()-start)*1000)
                    if first!=live or sqm.snapshot()!=live or sqm.route_identity()!=route:
                        raise ValueError('CLI snapshot changed')
                    check=shadow.bandwidth(row,ids,rates)
                    if exact is not None and exact!=row['bps']:
                        raise ValueError('Exact native rate changed')
                    exact=list(row['bps'])
                    rounding=max(rounding,check['maximum_rounding_bps'])
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,maximum_rounding_bps=rounding,
                        native=counter.timing(times),full_cli_snapshot=counter.timing(cli_times),
                        subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='topology_shadow_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            failure['failure_code']=shadow.compile_failure(exc)
        return failure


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

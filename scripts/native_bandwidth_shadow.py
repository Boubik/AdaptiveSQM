#!/usr/bin/env python3
"""In-process exact Dummynet bandwidth shadow. No installation or write authority."""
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


class BandwidthReader:
    def __init__(self,library):
        self.library=library
        for name in ('asqm_bandwidth_abi','asqm_bandwidth_bits'):
            function=getattr(library,name)
            function.argtypes=[]
            function.restype=ctypes.c_uint32
        if library.asqm_bandwidth_abi()!=1:
            raise ValueError('Bandwidth ABI mismatch')
        self.bits=library.asqm_bandwidth_bits()
        if self.bits not in (32,64):
            raise ValueError('Unsupported native bandwidth width')
        self.read=library.asqm_read_bandwidth
        self.read.argtypes=[ctypes.c_uint32,ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint64)]
        self.read.restype=ctypes.c_int

    def collect(self,ids):
        if (type(ids) is not tuple or len(ids)!=2 or ids[0]==ids[1] or
                any(type(v) is not int or not 1<=v<=65535 for v in ids)):
            raise ValueError('Invalid selected scheduler IDs')
        values=(ctypes.c_uint64*2)()
        if self.read(*ids,values)!=0 or not all(0<v<2**self.bits for v in values):
            raise ValueError('Native bandwidth observation failed')
        return dict(schema=1,ids=list(ids),bps=list(values),bandwidth_bits=self.bits)


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid bandwidth shadow count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            stage='source'
            data=shadow.read_source(shadow.SOURCE)
            route=sqm.route_identity()
            live=sqm.snapshot()
            ids,rates=live[:2]
            times=[]
            cli_times=[]
            exact=None
            maximum_rounding=0
            with tempfile.TemporaryDirectory(prefix='asqm-bandwidth-shadow-') as tmp:
                source=Path(tmp)/'bandwidth.c'
                library=Path(tmp)/'bandwidth.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden','-DASQM_BANDWIDTH_LIBRARY',
                    str(source),'-o',str(library)],env=shadow.ENV,
                    stdin=subprocess.DEVNULL,capture_output=True,timeout=30,check=True,close_fds=True)
                stage='load'
                reader=BandwidthReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route:
                        raise ValueError('Native route changed')
                    start=time.monotonic()
                    first=sqm.snapshot()
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    row=reader.collect(ids)
                    times.append((time.monotonic()-start)*1000)
                    last=sqm.snapshot()
                    if first!=live or last!=live or sqm.route_identity()!=route:
                        raise ValueError('Native snapshot changed')
                    check=shadow.bandwidth(row,ids,rates)
                    if exact is not None and exact!=row['bps']:
                        raise ValueError('Exact bandwidth changed')
                    exact=list(row['bps'])
                    maximum_rounding=max(maximum_rounding,check['maximum_rounding_bps'])
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,bandwidth_bits=reader.bits,
                        maximum_rounding_bps=maximum_rounding,native=counter.timing(times),
                        full_cli_snapshot=counter.timing(cli_times),
                        subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='bandwidth_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=5)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=20:
        parser.error('Requires root on FreeBSD, stopped service and 1–20 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

#!/usr/bin/env python3
"""Stopped-service in-process counter shadow. No install, no broker activation."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import tempfile
import time

import native_api_shadow as shadow
import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm

SOURCE=shadow.ROOT/'contrib/experimental/native_counter_api.c'


class CounterReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_counter_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Counter ABI mismatch')
        self.read=library.asqm_read_counters
        self.read.argtypes=[ctypes.c_char_p,ctypes.POINTER(ctypes.c_uint32),
                            ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_uint64)]
        self.read.restype=ctypes.c_int

    def collect(self,interface):
        if type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
            raise ValueError('Invalid native interface')
        index=ctypes.c_uint32()
        rx=ctypes.c_uint64()
        tx=ctypes.c_uint64()
        if self.read(interface.encode('ascii'),ctypes.byref(index),
                     ctypes.byref(rx),ctypes.byref(tx))!=0 or index.value==0:
            raise ValueError('Native counter observation failed')
        return dict(schema=1,ifindex=index.value,counters=[rx.value,tx.value])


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
            live=sqm.snapshot()
            route=sqm.route_identity()
            with tempfile.TemporaryDirectory(prefix='asqm-counter-shadow-') as tmp:
                source=Path(tmp)/'counter.c'
                library=Path(tmp)/'counter.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='load'
                reader=CounterReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                index=None
                native_times=[]
                cli_times=[]
                previous=None
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
                    started=time.monotonic()
                    first=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE))
                    cli_times.append((time.monotonic()-started)*1000)
                    started=time.monotonic()
                    row=reader.collect(sqm.IFACE)
                    native_times.append((time.monotonic()-started)*1000)
                    last=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE))
                    observed=shadow.counters(row,first,last)
                    if (index is not None and observed!=index or
                            previous is not None and any(a<b for a,b in zip(first,previous))):
                        raise ValueError('Counter epoch changed')
                    index=observed
                    previous=last
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,native=timing(native_times),
                        cli=timing(cli_times),subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError,
            RecursionError,subprocess.SubprocessError):
        return dict(result,error='counter_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=100:
        parser.error('Requires root on FreeBSD, stopped service and 1–100 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

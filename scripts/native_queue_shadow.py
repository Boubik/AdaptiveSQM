#!/usr/bin/env python3
"""Stopped-service exact plain queue configuration shadow."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
import time

import native_api_shadow as shadow
import adaptive_sqm as sqm
import native_counter_shadow as counter
import native_rc5_acceptance as acceptance
from native_topology_shadow import selected_queues,valid_pair

SOURCE=shadow.ROOT/'contrib/experimental/native_queue_api.c'


def cli_parameters(live):
    result=[]
    for sid,sig in zip(live[0],live[2]):
        match=re.fullmatch(r'q(\d+)\s+(\d+)\s+(sl\.|B|KB)\s+<dynamic> flows \((\d+) buckets\) sched (\d+) weight (-?\d+) lmax (-?\d+) pri (-?\d+) droptail',sig[3])
        if not match:
            raise ValueError('Unsupported queue representation')
        q,size,unit,buckets,s,weight,lmax,pri=match.groups()
        if int(q)!=int(sig[1]) or int(s)!=sid:
            raise ValueError('Queue signature changed')
        result.append((int(size)*(1024 if unit=='KB' else 1),int(unit!='sl.'),
                       int(buckets),int(weight),int(lmax),int(pri)))
    if len(result)!=2:
        raise ValueError('Missing queue parameters')
    return tuple(result)


def checked(row):
    if (len(row)!=7 or any(type(v) is not int for v in row) or
            not 1<=row[0]<=2**31-1 or row[1] not in (0,1) or
            not 0<=row[2]<2**32 or any(not -1<=v<=2**31-1 for v in row[3:6]) or
            not 0<=row[6]<=14 or row[6]&~14 or bool(row[6]&8)!=bool(row[1])):
        raise ValueError('Invalid native queue parameters')
    return tuple(row)


class QueueReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_queue_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Queue ABI mismatch')
        self.read=library.asqm_read_queues
        self.read.argtypes=[ctypes.c_uint32]*4+[ctypes.POINTER(ctypes.c_int64)]
        self.read.restype=ctypes.c_int

    def collect(self,ids,queues):
        if not valid_pair(ids) or not valid_pair(queues):
            raise ValueError('Invalid selected queues')
        out=(ctypes.c_int64*14)()
        if self.read(*ids,*queues,out)!=0:
            raise ValueError('Native queue observation refused')
        return checked(out[:7]),checked(out[7:])


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid queue sample count')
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
            expected=cli_parameters(live)
            queues=selected_queues(live)
            route=sqm.route_identity()
            previous=None
            native_times=[]
            cli_times=[]
            with tempfile.TemporaryDirectory(prefix='asqm-queue-shadow-') as tmp:
                source=Path(tmp)/'queue.c'
                library=Path(tmp)/'queue.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,
                    timeout=30,check=True,close_fds=True)
                stage='load'
                reader=QueueReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route:
                        raise ValueError('Route changed')
                    start=time.monotonic()
                    first=sqm.snapshot()
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    rows=reader.collect(live[0],queues)
                    native_times.append((time.monotonic()-start)*1000)
                    if (first!=live or sqm.snapshot()!=live or
                            tuple(r[:6] for r in rows)!=expected or
                            (previous is not None and previous!=rows) or sqm.route_identity()!=route):
                        raise ValueError('Queue parity or epoch changed')
                    previous=rows
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,native=counter.timing(native_times),
                        full_cli_snapshot=counter.timing(cli_times),subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='queue_shadow_refused_or_incomplete',failed_stage=stage)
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

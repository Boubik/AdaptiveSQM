#!/usr/bin/env python3
"""Read-only stopped-service comparison of exact FQ-CoDel parameters."""
import argparse
import ctypes
from decimal import Decimal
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
from native_topology_shadow import valid_pair

SOURCE=shadow.ROOT/'contrib/experimental/native_fq_api.c'
from native_counter_source import BOUNDS, FqReader, fq_checked as checked, fq_parameters as cli_parameters, micros

def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid FQ-CoDel sample count')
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
            route=sqm.route_identity()
            native_times=[]
            cli_times=[]
            with tempfile.TemporaryDirectory(prefix='asqm-fq-shadow-') as tmp:
                source=Path(tmp)/'fq.c'
                library=Path(tmp)/'fq.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,
                    timeout=30,check=True,close_fds=True)
                stage='load'
                reader=FqReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route:
                        raise ValueError('Route changed')
                    start=time.monotonic()
                    first=sqm.snapshot()
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    observed=reader.collect(live[0])
                    native_times.append((time.monotonic()-start)*1000)
                    if (first!=live or sqm.snapshot()!=live or observed!=expected or
                            sqm.route_identity()!=route):
                        raise ValueError('FQ-CoDel parity or epoch changed')
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,native=counter.timing(native_times),
                        full_cli_snapshot=counter.timing(cli_times),
                        subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        failure=dict(result,error='fq_shadow_refused_or_incomplete',failed_stage=stage)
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

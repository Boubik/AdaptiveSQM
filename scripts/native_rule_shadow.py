#!/usr/bin/env python3
"""Static IPFW shaping reference parity, not complete firewall semantics."""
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

SOURCE=shadow.ROOT/'contrib/experimental/native_rule_api.c'
from native_counter_source import (CAPACITY_RULES as CAPACITY, RULE_WIDTH as WIDTH,
    ExpectedRule, selected_rules, RuleReader, cli_rules, parity)


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid rule shadow sample count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            initial_state=acceptance.stopped_observation(lease)
            if not initial_state['ok']:
                raise ValueError('Unverified stopped state')
            stage='source'
            data=shadow.read_source(SOURCE)
            live=sqm.snapshot()
            route=sqm.route_identity()
            previous=None
            native_times=[]
            cli_times=[]
            with tempfile.TemporaryDirectory(prefix='asqm-rule-shadow-') as tmp:
                source=Path(tmp)/'rule.c'
                library=Path(tmp)/'rule.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,
                    timeout=30,check=True,close_fds=True)
                stage='load'
                reader=RuleReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route:
                        raise ValueError('Native epoch changed')
                    start=time.monotonic()
                    before,text=sqm.snapshot_with_rules()
                    if before!=live:
                        raise ValueError('Initial snapshot changed')
                    first=cli_rules(text)
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    rows=reader.collect(live,sqm.IFACE)
                    native_times.append((time.monotonic()-start)*1000)
                    after,text=sqm.snapshot_with_rules()
                    last=cli_rules(text)
                    parity(rows,first,last,live)
                    if (previous is not None and previous!=rows or
                            sqm.route_identity()!=route or after!=live):
                        raise ValueError('Native reference epoch changed')
                    previous=rows
            stage='final_state'
            if acceptance.stopped_observation(lease)!=initial_state:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,selected_queue_semantics=True,samples=count,native=counter.timing(native_times),
                        full_cli_snapshot=counter.timing(cli_times),subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='rule_shadow_refused_or_incomplete',failed_stage=stage)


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

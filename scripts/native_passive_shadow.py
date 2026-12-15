#!/usr/bin/env python3
"""Explicit stopped-service BPF lab check; no installation or packet sending."""
import argparse
import ctypes
import json
import math
import os
from pathlib import Path
import platform
import socket
import statistics
import subprocess
import tempfile
import time

import native_rc5_acceptance as acceptance
import native_api_shadow as shadow
import adaptive_sqm as sqm
from native_backend import FirewallEpoch
from native_echo_shadow import local_address,cpu
from native_passive_reader import open_pair
from hybrid_probe_shadow import freshness

SOURCE=shadow.ROOT/'contrib/experimental/native_passive_bpf.c'
PERIOD=.25
MAX_SAMPLES=60
MAX_SECONDS=60.


def budget(count):
    if type(count) is not int or not 1<=count<=MAX_SAMPLES:
        raise ValueError('Invalid passive shadow budget')


def measure(count,collect,*,clock=time.monotonic,cpu_clock=cpu,sleep=time.sleep):
    """Measure bounded capture coverage; not evidence of path comparability."""
    budget(count)
    started=clock()
    usage=cpu_clock()
    durations=[]
    accepted=with_rtt=recent=0
    last_median=None
    for i in range(count):
        at=clock()
        if not 0<=at-started<MAX_SECONDS:
            raise ValueError('Passive shadow time budget')
        row=collect()
        elapsed=clock()-at
        if not math.isfinite(elapsed) or not 0<=elapsed<=MAX_SECONDS:
            raise ValueError('Invalid passive shadow clock')
        if (type(row) is not dict or row.get('ok') is not True or row.get('closed') is not False or
                type(row.get('accepted_headers')) is not int or not 0<=row['accepted_headers']<=128):
            raise ValueError('Incomplete passive observation')
        fresh=row['freshness']
        recent+=int(freshness(fresh))
        rtt=row['rtt']
        median=rtt['median_ms']
        if (type(rtt['samples']) is not int or not 0<=rtt['samples']<=256 or
                (rtt['samples']==0 and median is not None) or
                (rtt['samples']>0 and (type(median) not in (float,int) or
                 not math.isfinite(median) or not 0<=median<=2000))):
            raise ValueError('Invalid passive RTT aggregate')
        accepted+=row['accepted_headers']
        with_rtt+=int(median is not None)
        last_median=median
        durations.append(elapsed*1000)
        if i+1<count:
            sleep(PERIOD)
    elapsed=clock()-started
    used=cpu_clock()-usage
    if not 0<=elapsed<=MAX_SECONDS or not 0<=used<=MAX_SECONDS*4:
        raise ValueError('Invalid passive shadow elapsed/CPU')
    return dict(samples=count,accepted_headers=accepted,windows_with_rtt=with_rtt,
        windows_with_fresh_coverage=recent,last_window_median_ms=last_median,
        elapsed_seconds=round(elapsed,3),cpu_seconds=round(used,6),
        median_collect_wall_ms=round(statistics.median(durations),3),
        max_collect_wall_ms=round(max(durations),3),
        note='Overlapping passive windows; counts are coverage, not unique RTT samples. CPU includes route/lease checks and reaped children, excludes setup and kernel capture cost outside this process.')


def collect(count):
    budget(count)
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires authorized stopped FreeBSD lab')
        stage='lease'
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                raise ValueError('Unverified stopped state')
            route=sqm.route_identity()
            interface=sqm.IFACE
            index=socket.if_nametoindex(interface)
            local=local_address(sqm.wan_interface_observation())
            names=tuple(sqm.TARGETS)
            gate=FirewallEpoch()
            def guard():
                lease()
                if (sqm.IFACE!=interface or socket.if_nametoindex(interface)!=index or
                        tuple(sqm.TARGETS)!=names or sqm.route_identity()!=route or
                        local_address(sqm.wan_interface_observation())!=local):
                    raise ValueError('Passive source changed')
            stage='source'
            data=shadow.read_source(SOURCE)
            with tempfile.TemporaryDirectory(prefix='asqm-passive-shadow-') as tmp:
                source=Path(tmp)/'passive.c'
                library=Path(tmp)/'passive.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='load'
                handle=ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW)
                from contextlib import ExitStack
                with ExitStack() as stack:
                    stage='capture_open'
                    with gate.hold() as generation:
                        pair=stack.enter_context(open_pair(handle,interface,local,guard))
                    stage='capture_read'
                    def sample():
                        with gate.hold(generation):
                            return pair.collect()
                    report=measure(count,sample)
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
        return dict(result,ok=True,**report)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='passive_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=20)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=MAX_SAMPLES:
        parser.error('Requires root on FreeBSD, stopped service and 1–60 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

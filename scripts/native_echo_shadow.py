#!/usr/bin/env python3
"""Explicit stopped-service ICMP benchmark; no install or shaper writes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import platform
import re
import socket
import statistics
import subprocess
import time

import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm
from native_backend import FirewallEpoch
from native_echo import EchoRounds,freebsd_echo_transport,scope


def budget(count):
    if type(count) is not int or not 1<=count<=30:
        raise ValueError('Invalid echo shadow budget')


def local_address(text):
    rows=re.findall(r'(?m)^\s*inet\s+(\S+)',text)
    if len(rows)!=1:
        raise ValueError('Ambiguous IPv4 echo source')
    return socket.inet_aton(rows[0]) if re.fullmatch(r'\d+\.\d+\.\d+\.\d+',rows[0]) else _invalid()


def _invalid():
    raise ValueError('Invalid IPv4 echo source')


def cpu():
    t=os.times()
    return t.user+t.system+t.children_user+t.children_system


def valid_replies(replies):
    if (type(replies) is not tuple or len(replies)!=3 or any(v is not None and
            (type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=60000)
            for v in replies)):
        raise ValueError('Invalid echo shadow replies')


def summary(native,cli):
    """Compare paired target observations; no equality/coverage assumptions."""
    if type(native) is not list or type(cli) is not list or len(native)!=len(cli):
        raise ValueError('Invalid echo comparison')
    budget(len(native))
    differences=[]
    match=0
    for a,b in zip(native,cli):
        valid_replies(a)
        valid_replies(b)
        match+=int((sum(v is not None for v in a)>=2)==(sum(v is not None for v in b)>=2))
        differences.extend(abs(x-y) for x,y in zip(a,b) if x is not None and y is not None)
    return dict(samples=len(native),native_replies=sum(v is not None for row in native for v in row),
        cli_replies=sum(v is not None for row in cli for v in row),
        native_quorum_samples=sum(sum(v is not None for v in row)>=2 for row in native),
        cli_quorum_samples=sum(sum(v is not None for v in row)>=2 for row in cli),
        matching_quorum_samples=match,paired_replies=len(differences),
        median_absolute_rtt_difference_ms=round(statistics.median(differences),3) if differences else None,
        max_absolute_rtt_difference_ms=round(max(differences),3) if differences else None)


def measure(count,native,cli,guard,*,clock=time.monotonic,cpu_clock=cpu,sleep=time.sleep):
    budget(count)
    observations={'native':[],'cli':[]}
    elapsed={'native':[],'cli':[]}
    costs={'native':0.,'cli':0.}
    methods={'native':native,'cli':cli}
    for i in range(count):
        # Alternate order to reduce systematic bias; no probes overlap.
        for name in ('native','cli') if i%2==0 else ('cli','native'):
            guard()
            start,usage=clock(),cpu_clock()
            row=methods[name]()
            end,used=clock(),cpu_clock()
            if not (0<=end-start<=5 and 0<=used-usage<=20):
                raise ValueError('Invalid shadow timing')
            guard()
            valid_replies(row)
            observations[name].append(row)
            elapsed[name].append((end-start)*1000)
            costs[name]+=used-usage
        if i+1<count:
            sleep(1.)
    result=summary(observations['native'],observations['cli'])
    result.update(timing={name:dict(median_wall_ms=round(statistics.median(elapsed[name]),3),
        max_wall_ms=round(max(elapsed[name]),3),cpu_seconds=round(costs[name],6))
        for name in ('native','cli')},
        nominal_echo_requests=dict(native=3*count,cli=3*count),
        note='Sequential paired rounds; path may vary between rounds. CPU excludes route/lease checks and setup.')
    return result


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
            local=local_address(sqm.wan_interface_observation())
            names=tuple(sqm.TARGETS)
            targets=tuple(socket.inet_aton(v) for v in names)
            scope(local,targets)
            gate=FirewallEpoch()
            with gate.hold() as generation:
                if sqm.route_identity()!=route or local_address(sqm.wan_interface_observation())!=local:
                    raise ValueError('Echo source changed before open')
            stage='observation'
            with freebsd_echo_transport(local,targets) as transport,ThreadPoolExecutor(max_workers=3) as pool:
                rounds=EchoRounds(local,targets)
                def guard():
                    lease()
                    if (sqm.route_identity()!=route or tuple(sqm.TARGETS)!=names or
                            local_address(sqm.wan_interface_observation())!=local):
                        raise ValueError('Echo route/source changed')
                def native():
                    with gate.hold(generation):
                        guard()
                        row=rounds.collect(transport)
                        guard()
                        return row
                def cli():
                    with gate.hold(generation):
                        guard()
                        row=tuple(pool.map(sqm.ping,names))
                        guard()
                        return row
                report=measure(count,native,cli,guard)
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
        return dict(result,ok=True,**report)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='echo_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=10)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=30:
        parser.error('Requires root on FreeBSD, stopped service and 1–30 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

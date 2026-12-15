#!/usr/bin/env python3
"""Stopped-service IPv4 route lookup shadow; never authorizes a write."""
import argparse
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import tempfile
import time

import native_api_shadow as shadow
import adaptive_sqm as sqm
import native_counter_shadow as counter
import native_rc5_acceptance as acceptance

SOURCE=shadow.ROOT/'contrib/experimental/native_route_api.c'


class RouteReader:
    def __init__(self,library,ifname=socket.if_indextoname):
        self.library=library
        self.ifname=ifname
        abi=library.asqm_route_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Route ABI mismatch')
        self.lookup=library.asqm_route_lookup
        self.lookup.argtypes=[ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(ctypes.c_uint32),
                             ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(ctypes.c_uint8)]
        self.lookup.restype=ctypes.c_int

    def collect(self,target):
        if type(target) is not str:
            raise ValueError('Invalid route target')
        address=ipaddress.IPv4Address(target)
        if str(address)!=target:
            raise ValueError('Invalid route target')
        buf=(ctypes.c_uint8*4).from_buffer_copy(address.packed)
        index=ctypes.c_uint32()
        has=ctypes.c_uint8()
        gw=(ctypes.c_uint8*4)()
        if self.lookup(buf,ctypes.byref(index),ctypes.byref(has),gw)!=0 or not index.value:
            raise ValueError('Native route lookup failed')
        if has.value not in (0,1) or (not has.value and any(gw)):
            raise ValueError('Invalid native gateway evidence')
        name=self.ifname(index.value)
        if type(name) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',name):
            raise ValueError('Invalid native interface name')
        return name,str(ipaddress.IPv4Address(bytes(gw))) if has.value else '',index.value


def cli_route(target):
    output=sqm.run('/sbin/route','-n','get','-inet',target)
    fields={}
    for key,value in re.findall(r'(?m)^[ \t]*(interface|gateway):[ \t]*([^\r\n]*)',output):
        words=value.split()
        if key in fields or len(words)!=1:
            raise ValueError('Ambiguous CLI route')
        fields[key]=words[0]
    if 'interface' not in fields:
        raise ValueError('Missing CLI interface')
    return fields['interface'],fields.get('gateway','')


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid route shadow count')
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
            route=sqm.route_identity()
            targets=tuple(sqm.TARGETS)
            if len(targets)!=3 or len(set(targets))!=3:
                raise ValueError('Unexpected probe target set')
            with tempfile.TemporaryDirectory(prefix='asqm-route-shadow-') as tmp:
                source=Path(tmp)/'route.c'
                library=Path(tmp)/'route.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='load'
                reader=RouteReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                native_times=[]
                cli_times=[]
                index=None
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
                    start=time.monotonic()
                    first=tuple(cli_route(t) for t in targets)
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    observed=tuple(reader.collect(t) for t in targets)
                    native_times.append((time.monotonic()-start)*1000)
                    last=tuple(cli_route(t) for t in targets)
                    if first!=last or tuple(v[:2] for v in observed)!=first:
                        raise ValueError('Native route differs from CLI bracket')
                    for name,_,number in observed:
                        if name!=sqm.IFACE or (index is not None and number!=index):
                            raise ValueError('Native route interface changed')
                        index=number
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,lookups_per_sample=3,
                        native_batch=counter.timing(native_times),cli_batch=counter.timing(cli_times),
                        subprocesses_per_native_lookup=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='route_shadow_refused_or_incomplete',failed_stage=stage)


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

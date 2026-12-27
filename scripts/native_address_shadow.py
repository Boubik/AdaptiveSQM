#!/usr/bin/env python3
"""Stopped-service native local IPv4 address parity check, no route authorization."""
import argparse
import ctypes
import ipaddress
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

SOURCE=shadow.ROOT/'contrib/experimental/native_address_api.c'
from native_counter_source import AddressReader, cli_addresses, checked_rows, ipv4, CAPACITY, WIDTH


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid address shadow count')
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
            route=sqm.route_identity()
            live=sqm.snapshot()
            index=None
            address_rows=None
            native_times=[]
            cli_times=[]
            with tempfile.TemporaryDirectory(prefix='asqm-address-shadow-') as tmp:
                source=Path(tmp)/'address.c'
                library=Path(tmp)/'address.so'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                    '-fPIC','-shared','-fvisibility=hidden',str(source),'-o',str(library)],
                    env=shadow.ENV,stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='load'
                reader=AddressReader(ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW))
                for _ in range(count):
                    stage='observation'
                    lease()
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
                    start=time.monotonic()
                    first=cli_addresses(sqm.wan_interface_observation())
                    cli_times.append((time.monotonic()-start)*1000)
                    start=time.monotonic()
                    observed,rows=reader.collect(sqm.IFACE)
                    native_times.append((time.monotonic()-start)*1000)
                    last=cli_addresses(sqm.wan_interface_observation())
                    if (first!=last or rows!=first or
                            (index is not None and index!=observed) or
                            (address_rows is not None and address_rows!=rows)):
                        raise ValueError('Native IPv4 address parity failed')
                    index,address_rows=observed,rows
                    if sqm.route_identity()!=route or sqm.snapshot()!=live:
                        raise ValueError('Native epoch changed')
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,address_count=len(address_rows),
                        native=counter.timing(native_times),cli=counter.timing(cli_times),
                        subprocesses_per_native_read=0)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='address_shadow_refused_or_incomplete',failed_stage=stage)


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

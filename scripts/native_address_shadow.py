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

import adaptive_sqm as sqm
import native_api_shadow as shadow
import native_counter_shadow as counter
import native_rc5_acceptance as acceptance

SOURCE=shadow.ROOT/'contrib/experimental/native_address_api.c'
CAPACITY=64
WIDTH=17


def ipv4(text):
    value=ipaddress.IPv4Address(text)
    if str(value)!=text:
        raise ValueError('Noncanonical IPv4 address')
    return value.packed


def cli_addresses(output):
    rows=[]
    # Deliberately refuse additional attributes (e.g. CARP vhid) rather
    # than silently lose semantics from the current route fingerprint.
    for line in re.findall(r'(?m)^\s*inet\s+([^\n]+)',output):
        match=re.fullmatch(r'([0-9.]+)(?:\s+-->\s+([0-9.]+))?\s+netmask\s+(0x[0-9a-fA-F]{1,8})(?:\s+broadcast\s+([0-9.]+))?',line.strip())
        if not match:
            raise ValueError('Unsupported CLI IPv4 address representation')
        addr,peer,mask,broadcast=match.groups()
        if peer and broadcast:
            raise ValueError('Ambiguous interface address')
        rows.append(ipv4(addr)+int(mask,16).to_bytes(4,'big')+
                    (ipv4(peer) if peer else bytes(4))+
                    (ipv4(broadcast) if broadcast else bytes(4))+
                    bytes([1 if peer else 2 if broadcast else 0]))
    return checked_rows(rows)


def checked_rows(rows):
    if not 1<=len(rows)<=CAPACITY or len(set(rows))!=len(rows):
        raise ValueError('Missing or duplicate IPv4 addresses')
    for row in rows:
        if (len(row)!=WIDTH or row[16] not in (0,1,2) or
                (row[16]!=1 and any(row[8:12])) or
                (row[16]!=2 and any(row[12:16])) or
                (row[16]==2 and not any(row[12:16]))):
            raise ValueError('Invalid IPv4 address evidence')
    return tuple(sorted(rows))


class AddressReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_address_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Address ABI mismatch')
        self.read=library.asqm_read_addresses
        self.read.argtypes=[ctypes.c_char_p,ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint8),ctypes.c_uint32]
        self.read.restype=ctypes.c_int

    def collect(self,interface):
        if type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
            raise ValueError('Invalid native interface')
        index=ctypes.c_uint32()
        count=ctypes.c_uint32()
        buf=(ctypes.c_uint8*(CAPACITY*WIDTH))()
        if (self.read(interface.encode('ascii'),ctypes.byref(index),ctypes.byref(count),
                      buf,CAPACITY)!=0 or not index.value or not 1<=count.value<=CAPACITY):
            raise ValueError('Native IPv4 observation failed')
        data=bytes(buf)
        return index.value,checked_rows([data[i*WIDTH:(i+1)*WIDTH] for i in range(count.value)])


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

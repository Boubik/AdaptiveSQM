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
CAPACITY=4096
WIDTH=5


def cli_rules(text):
    rows=[]
    for line in text.splitlines():
        body=line.split('//',1)[0].strip()
        if not body:
            continue
        match=re.match(r'^(\d{1,10})\s+(queue|pipe)\s+(\d{1,5})(?:\s|$)',body)
        if match:
            number,kind,target=match.groups()
            number,target=int(number),int(target)
            if not 0<=number<=65535 or not 1<=target<=65534:
                raise ValueError('Invalid CLI shaping reference')
            rows.append((number,1 if kind=='queue' else 2,target))
        elif re.search(r'\b(?:pipe|queue)\b',body):
            raise ValueError('Unsupported CLI shaping reference')
    return tuple(rows)


class ExpectedRule(ctypes.Structure):
    _fields_=[('number',ctypes.c_uint32),('queue',ctypes.c_uint32),('pipe',ctypes.c_uint32),
              ('name',ctypes.c_char*16),('comment',ctypes.c_char*84)]


def selected_rules(live,iface):
    if type(iface) is not str or not re.fullmatch('[A-Za-z0-9_]{1,15}',iface) or len(live[2])!=2:
        raise ValueError('Invalid selected interface')
    if (len(live[0])!=2 or any(type(v) is not int or not 1<=v<=65534 for v in live[0])
            or live[0][0]==live[0][1]):
        raise ValueError('Invalid pipe pair')
    pair=(ExpectedRule*2)()
    for i,direction in enumerate(('in','out')):
        sig=live[2][i]
        m=re.fullmatch(r'(\d+)\s+queue\s+(\d+)\s+ip from any to any '+direction+
            r' via '+re.escape(iface)+r'\s+//\s*([ -~]{1,83})',sig[2])
        if not m or not 1<=int(m[1])<65535 or not 1<=int(m[2])<65535 or int(m[2])!=int(sig[1]):
            raise ValueError('Unsupported selected rule form')
        pair[i]=ExpectedRule(int(m[1]),int(m[2]),live[0][i],iface.encode('ascii'),m[3].encode('ascii'))
    if pair[0].queue==pair[1].queue:
        raise ValueError('Duplicate selected queue')
    return pair


class RuleReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_rule_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Rule ABI mismatch')
        self.read=library.asqm_read_rules
        self.read.argtypes=[ctypes.POINTER(ctypes.c_uint32),ctypes.c_uint32,
                            ctypes.POINTER(ctypes.c_uint32)]
        self.read.restype=ctypes.c_int
        # Single caller. Only the validated prefix is copied into tuples.
        self.buffer=(ctypes.c_uint32*(CAPACITY*WIDTH))()

    def collect(self,live=None,iface=None):
        buf=self.buffer
        count=ctypes.c_uint32()
        if live is None:
            code=self.read(buf,CAPACITY,ctypes.byref(count))
        else:
            checked=self.library.asqm_read_selected_pair
            checked.argtypes=self.read.argtypes+[ctypes.POINTER(ExpectedRule)]
            checked.restype=ctypes.c_int
            code=checked(buf,CAPACITY,ctypes.byref(count),selected_rules(live,iface))
        if code!=0 or count.value>CAPACITY:
            raise ValueError('Native rule inventory refused')
        rows=tuple(tuple(buf[i*WIDTH:(i+1)*WIDTH]) for i in range(count.value))
        if any(not (0<=n<=65535 and 0<=s<32 and e in (0,1) and
                    k in (1,2) and 1<=t<=65534) for n,s,e,k,t in rows):
            raise ValueError('Invalid native rule reference')
        return rows


def parity(rows,first,last,live):
    if first!=last or tuple((n,k,t) for n,s,e,k,t in rows if e)==() or (
            tuple((n,k,t) for n,s,e,k,t in rows if e)!=first):
        raise ValueError('Native rule reference parity failed')
    for sid,signature in zip(live[0],live[2]):
        q=int(signature[1])
        expected=cli_rules(signature[2])
        if len(expected)!=1 or expected[0][1:]!=(1,q):
            raise ValueError('Invalid selected CLI rule')
        matches=tuple((n,k,t) for n,s,e,k,t in rows
                      if (k,t) in ((1,q),(2,sid)))
        if matches!=expected or not any(e and (n,k,t)==expected[0] for n,s,e,k,t in rows):
            raise ValueError('Selected shaping reference not exclusive')
    return rows


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid rule shadow sample count')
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
            if acceptance.stopped_observation(lease)!=before:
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

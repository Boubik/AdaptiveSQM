#!/usr/bin/env python3
"""Run exact current controller on synthetic traces in a non-root sandbox."""
import argparse
import inspect
import json
import os
from pathlib import Path
import platform
import pwd
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'contrib/experimental'))
import adaptive_sqm as sqm
import broker_ipc
import controller_replay as replay

BOOT = r'''
import hashlib, json, math, os, resource, socket, statistics, struct, sys
from collections import deque
uid, gid, fd, count, capsicum = map(int, sys.argv[1:6])
if (os.getresuid() != (uid,uid,uid) or os.getresgid() != (gid,gid,gid)
        or set(os.getgroups()) - {gid} or uid == 0 or gid == 0):
    raise RuntimeError("Fixture identity mismatch")
def ceiling(kind, maximum):
    soft,hard=resource.getrlimit(kind)
    limit=min([maximum]+[v for v in (soft,hard) if v != resource.RLIM_INFINITY])
    resource.setrlimit(kind,(limit,limit))
for kind,limit in ((resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0),
                   (resource.RLIMIT_AS,512*1024*1024),(resource.RLIMIT_NOFILE,64),
                   (resource.RLIMIT_CPU,5)):
    ceiling(kind,limit)
s=socket.socket(fileno=fd)
s.settimeout(2)
def exact(n):
    result=bytearray()
    while len(result)<n:
        chunk=s.recv(n-len(result))
        if not chunk: raise EOFError("Fixture disconnected")
        result.extend(chunk)
    return bytes(result)
def receive():
    size,=struct.unpack("!H",exact(2))
    if not 1<=size<=512: raise ValueError("Invalid frame")
    return json.loads(exact(size))
def send(row):
    data=json.dumps(row,separators=(",",":"),allow_nan=False).encode("ascii")
    if not 1<=len(data)<=512: raise ValueError("Invalid frame")
    s.sendall(struct.pack("!H",len(data))+data)
'''

LOOP = r'''
ctl=Controller((40.,8.),(300.,60.))
if capsicum:
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    mode=ctypes.c_uint()
    if libc.cap_enter()!=0 or libc.cap_getmode(ctypes.byref(mode))!=0 or mode.value!=1:
        raise RuntimeError("Capsicum required")
send({"schema":1,"ready":True,"capsicum":bool(capsicum)})
for seq in range(1,count+1):
    row=validate_sample(receive(),seq)
    send(advance(ctl,row))
s.close()
'''


def child_source():
    return '\n'.join((BOOT, replay.computation_source(ROOT/'sqm_controller.py'),
                      inspect.getsource(replay.validate_sample),
                      inspect.getsource(replay.advance), LOOP))


def run_case(uid, gid, rows, capsicum):
    parent, child = socket.socketpair()
    with parent, child:
        proc = subprocess.Popen(
            [sys.executable,'-I','-S','-c',child_source(),str(uid),str(gid),
             str(child.fileno()),str(len(rows)),str(int(capsicum))],
            user=uid,group=gid,extra_groups=[],umask=0o077,cwd='/',
            env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},close_fds=True,
            pass_fds=(child.fileno(),),stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        child.close()
        try:
            if json.loads(broker_ipc.read_frame(parent)) != {
                    'schema':1,'ready':True,'capsicum':capsicum}:
                raise ValueError('Invalid worker ready response')
            ctl=sqm.Controller((40.,8.),(300.,60.))
            rates=(200.,41.)
            decisions=0
            worst=0.
            for seq,row in enumerate(rows,1):
                sample=replay.make_sample(seq,rates,row)
                expected=replay.advance(ctl,replay.validate_sample(sample,seq))
                start=time.monotonic()
                broker_ipc.send_frame(parent,json.dumps(sample,allow_nan=False).encode('ascii'))
                actual=json.loads(broker_ipc.read_frame(parent))
                worst=max(worst,time.monotonic()-start)
                if actual!=expected:
                    raise ValueError('Controller replay mismatch')
                if expected['decision'] is not None:
                    direction,new,_=expected['decision']
                    rates=tuple(new if i==direction else r for i,r in enumerate(rates))
                    decisions+=1
            if proc.wait(timeout=3)!=0:
                raise ValueError('Worker exit failed')
            return {'samples':len(rows),'decisions':decisions,'match':True,
                    'max_roundtrip_ms':round(worst*1000,3)}
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)


def probe(uid,gid,capsicum):
    if os.geteuid()!=0 or uid<=0 or gid<=0:
        raise ValueError('Root and non-root fixture identity required')
    results={}
    for name,rows in replay.cases():
        try:
            results[name]=run_case(uid,gid,rows,capsicum)
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            results[name]={'match':False}
            break
    return {'schema':1,'ok':len(results)==7 and all(r['match'] for r in results.values()),
            'cases':results,'note':'Synthetic virtual rates only; no live measurements or writes. Roundtrip is not a production benchmark.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixture-user',required=True)
    args=p.parse_args()
    try:
        user=pwd.getpwnam(args.fixture_user)
        if user.pw_shell not in ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false'):
            raise ValueError('Non-login fixture required')
        result=probe(user.pw_uid,user.pw_gid,platform.system()=='FreeBSD')
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        result={'schema':1,'ok':False,'error':'fixture_unavailable'}
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

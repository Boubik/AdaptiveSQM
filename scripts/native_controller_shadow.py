#!/usr/bin/env python3
"""Read-only live telemetry parity fixture; never writes rates or starts probes."""
import inspect
import json
import math
import os
import platform
import pwd
import socket
import subprocess
import sys
import time
from pathlib import Path

import native_controller_replay as native
import adaptive_sqm as sqm
import broker_ipc
import controller_replay as replay
import management as mg

STATE=Path('/var/db/adaptive_sqm')
COUNT=5
LOOP=r'''
floors,caps,thresholds=json.loads(sys.argv[6])
ctl=Controller(tuple(floors),tuple(caps),*thresholds)
if not capsicum:
    raise RuntimeError("FreeBSD capability mode required")
import ctypes
libc=ctypes.CDLL(None,use_errno=True)
mode=ctypes.c_uint()
if libc.cap_enter()!=0 or libc.cap_getmode(ctypes.byref(mode))!=0 or mode.value!=1:
    raise RuntimeError("Capsicum required")
s.settimeout(20)
send({"schema":1,"ready":True,"capsicum":True})
last=-1
for seq in range(1,count+1):
    row=receive()
    if row["at"]<=last: raise ValueError("Nonmonotonic shadow time")
    last=row["at"]
    send(advance_shadow(ctl,row,seq))
s.close()
'''


def project(sample, sequence, first, previous):
    # Only numerical observations enter the sandbox. No host names, IDs,
    # configuration, logs or live kernel descriptors.
    if sample.get('probe_quorum') is not True:
        raise ValueError('Live quorum unavailable')
    stamp=sample['updated_at']
    if type(stamp) not in (int,float) or not math.isfinite(stamp):
        raise ValueError('Invalid telemetry timestamp')
    at=stamp-first['updated_at']
    rates=sample['limit_mbps']
    quality=sample['probe_stats']['increase_allowed']
    row=dict(schema=1,sequence=sequence,rates=rates,traffic=sample['traffic_mbps'],
             delay=sample['excess_rtt_ms'],raw=sample['raw_excess_rtt_ms'],
             ready=sample['baseline_ready'],quality=quality)
    replay.validate_sample(row,sequence)
    reset=(previous is None or previous['limit_mbps']!=rates or
           stamp-previous['updated_at']>2.5)
    if previous is not None and stamp<=previous['updated_at']:
        raise ValueError('Stale telemetry')
    return dict(sample=row,at=at,reset=reset)


def signature(sample):
    return tuple(sample[k] for k in ('worker_pid','supervisor_pid','interface','profile',
                                     'mode','probe_targets'))


def child_source():
    return '\n'.join((native.BOOT.replace('sys.argv[1:])','sys.argv[1:6])'),
        replay.computation_source(native.ROOT/'sqm_controller.py'),
        inspect.getsource(replay.validate_sample),inspect.getsource(replay.advance),
        inspect.getsource(replay.advance_shadow),LOOP))


def collect(uid,gid):
    if os.geteuid()!=0 or uid<=0 or gid<=0 or platform.system()!='FreeBSD':
        raise ValueError('Native non-root fixture required')
    rc=mg.read_rc()
    values=mg.settings(rc)
    first=sqm.load_metrics(STATE)
    if first is None or first['profile']!=values['profile'] or first['probe_quorum'] is not True:
        raise ValueError('No matching fresh worker telemetry')
    ident=signature(first)
    rates=tuple(first['limit_mbps'])
    floors=sqm.resolve_floors(tuple(sqm.parse_floor(values['min_'+d]) for d in sqm.NAMES),rates)
    caps=tuple(sqm.parse_floor(values['max_'+d]) if values['max_'+d] else sqm.TECH_MAX
               for d in sqm.NAMES)
    if not all(lo<=v<=hi for lo,v,hi in zip(floors,rates,caps)):
        raise ValueError('Rate bounds mismatch')
    thresholds=sqm.profile_thresholds(values['profile'])
    ctl=sqm.Controller(floors,caps,*thresholds)
    cfg=json.dumps([floors,caps,thresholds],allow_nan=False)
    parent,child=socket.socketpair()
    with parent,child:
        proc=subprocess.Popen([sys.executable,'-I','-S','-c',child_source(),
            str(uid),str(gid),str(child.fileno()),str(COUNT),'1',cfg],
            user=uid,group=gid,extra_groups=[],umask=0o077,cwd='/',
            env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},close_fds=True,
            pass_fds=(child.fileno(),),stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        child.close()
        try:
            if json.loads(broker_ipc.read_frame(parent))!={'schema':1,'ready':True,'capsicum':True}:
                raise ValueError('Sandbox not ready')
            deadline=time.monotonic()+65
            previous=None
            decisions=resets=0
            worst=0.
            for seq in range(1,COUNT+1):
                while True:
                    if time.monotonic()>=deadline:
                        raise TimeoutError('Live telemetry deadline')
                    sample=sqm.load_metrics(STATE)
                    if sample is None or signature(sample)!=ident or mg.read_rc()!=rc:
                        raise ValueError('Live source changed')
                    if previous is None or sample['updated_at']>previous['updated_at']:
                        break
                    time.sleep(.25)
                row=project(sample,seq,first,previous)
                expected=replay.advance_shadow(ctl,row,seq)
                start=time.monotonic()
                broker_ipc.send_frame(parent,json.dumps(row,allow_nan=False).encode('ascii'))
                actual=json.loads(broker_ipc.read_frame(parent))
                worst=max(worst,time.monotonic()-start)
                if actual!=expected:
                    raise ValueError('Shadow mismatch')
                decisions+=int(expected['decision'] is not None)
                resets+=int(row['reset'])
                previous=sample
            if proc.wait(timeout=3)!=0:
                raise ValueError('Sandbox exit failure')
            return dict(schema=1,ok=True,samples=COUNT,matched=COUNT,
                        discarded_proposals=decisions,evidence_resets=resets,
                        max_roundtrip_ms=round(worst*1000,3),
                        note='Sparse published telemetry parity only; not live worker decisions, no writes or extra probes.')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    args=parser.parse_args()
    try:
        user=pwd.getpwnam(args.fixture_user)
        if user.pw_shell not in ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false'):
            raise ValueError('Non-login fixture required')
        report=collect(user.pw_uid,user.pw_gid)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,EOFError,subprocess.SubprocessError):
        report=dict(schema=1,ok=False,error='shadow_unavailable_or_mismatch')
    print(json.dumps(report,sort_keys=True,indent=2))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

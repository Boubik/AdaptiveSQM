#!/usr/bin/env python3
"""Bounded multi-worker Capsicum fixture, with virtual shaper and counters."""
import argparse
from contextlib import contextmanager
import json
import os
import platform
import pwd
import subprocess
import tempfile
import time

from virtual_regulation_fixture import Virtual,FLOORS,CAPS,THRESHOLDS
import session_lifecycle
import worker_runtime


def scenario(uid,gid,kind,directory):
    v=Virtual(directory)
    rows=[]
    starts=[]
    exits=[]
    stopped=False

    @contextmanager
    def worker(rates,holds,budget):
        if starts and kind=='replacement_fault':
            raise ValueError('Injected replacement launch fault')
        starts.append((tuple(rates),v.journal(),tuple(holds),v.policy.sequence))
        with worker_runtime.session(uid,gid,budget,rates,list(FLOORS),
                list(CAPS),THRESHOLDS,holds=holds) as (client,alive):
            try:
                yield client,alive
            finally:
                exits.append(client.sequence)

    def wait():
        v.advance((.5,.5) if v.now<16 else
                  ((202.,1.) if v.live[1][0]>200 else (195.,1.)))

    def publish(row):
        nonlocal stopped
        rows.append(row)
        if ((kind=='stop_after_rotation' and len(starts)>1) or
                (kind=='continuous_stop' and row['sequence']==64)):
            stopped=True

    began=time.monotonic()
    try:
        result=session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
            count=None if kind=='continuous_stop' else 64,
            stopping=lambda:stopped,wait=wait,publish=publish,
            progress=lambda:None,worker_budget=32,rotate_at=20)
    except ValueError:
        if kind!='replacement_fault':
            raise
        journal=v.journal()
        return dict(match=(len(starts)==1 and exits[0]>20 and v.policy.closed and
            v.writes==[(0,205.)] and journal['initial']==[200.,40.] and
            journal['allowed']==[[205.,40.]] and 'unconfirmed_increase' not in journal),
            samples=len(rows),workers=len(starts),journal_retained=True,
            virtual_writes=len(v.writes))
    if kind=='replacement_fault':
        raise ValueError('Expected replacement fault missing')
    consistent=all(rates==(205000,40000) and row['initial']==[200.,40.] and
        row['allowed']==[[205.,40.]] and 'unconfirmed_increase' not in row and
        holds[0]>=1800 and sequence==1 for rates,row,holds,sequence in starts[1:])
    return dict(match=(result['restored'] and v.policy.closed and
        result['rotations']>=(1 if kind=='stop_after_rotation' else 2) and consistent and
        (kind!='continuous_stop' or len(rows)==64) and
        exits[0]>20 and v.writes==[(0,205.),(0,200.)] and not v.path.exists() and
        result['gain_confirmations']==1 and
        result['reason']==('stopped' if stopped else 'budget') and
        [r['sequence'] for r in rows]==list(range(1,len(rows)+1)) and
        all(r['baseline_ready'] for r in rows[16:])),
        samples=len(rows),workers=len(starts),rotations=result['rotations'],
        journal_retained=False,virtual_writes=len(v.writes),
        fixture_elapsed_ms=round((time.monotonic()-began)*1000,3))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    args=parser.parse_args()
    report=dict(schema=1,ok=False,cases={})
    try:
        user=pwd.getpwnam(args.fixture_user)
        if (platform.system()!='FreeBSD' or os.geteuid()!=0 or
                user.pw_uid<=0 or user.pw_gid<=0 or user.pw_shell not in
                ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false')):
            raise ValueError('Native non-root fixture required')
        for kind in ('budget','stop_after_rotation','replacement_fault','continuous_stop'):
            with tempfile.TemporaryDirectory(prefix='asqm-rotation-') as tmp:
                report['cases'][kind]=scenario(user.pw_uid,user.pw_gid,kind,tmp)
        report['ok']=len(report['cases'])==4 and all(
            row['match'] for row in report['cases'].values())
    except (OSError,ValueError,KeyError,RuntimeError,EOFError,subprocess.SubprocessError):
        report['error']='fixture_failed'
    report['note']='Real isolated worker replacement, disposable journals, virtual kernel/counters only.'
    print(json.dumps(report,indent=2,sort_keys=True))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

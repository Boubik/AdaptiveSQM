#!/usr/bin/env python3
"""Native isolated worker and inherited flock lifecycle fixture; virtual rates."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import platform
import pwd
import subprocess
import sys
import tempfile

from virtual_regulation_fixture import Virtual,RATES,FLOORS,CAPS,THRESHOLDS,ROOT
import adaptive_sqm as sqm
import session_lifecycle
import worker_runtime


def scenario(uid,gid,tmp,kind):
    v=Virtual(tmp)
    stopped=False
    progress=0
    def wait():
        traffic=(.5,.5) if v.now<16 else ((202.,1.) if v.live[1][0]>200 else (195.,1.))
        v.advance(traffic)
        if kind=='fault' and v.writes:
            v.rtts=(None,None,14.)
    def publish(row):
        nonlocal stopped
        if kind=='stop' and row['committed']:
            stopped=True
    def tick():
        nonlocal progress
        progress+=1
    with worker_runtime.session(uid,gid,32,list(RATES),list(FLOORS),list(CAPS),THRESHOLDS) as (client,alive):
        cycle=v.cycle(client,alive)
        try:
            result=session_lifecycle.run(cycle,count=32,stopping=lambda:stopped,
                wait=wait,publish=publish,progress=tick)
        except ValueError:
            if kind!='fault':
                raise
            return dict(match=(v.policy.closed and client.closed and
                v.writes==[(0,205.)] and 'unconfirmed_increase' in v.journal()),
                samples=progress,journal_retained=True,virtual_writes=len(v.writes))
        if kind=='fault':
            raise ValueError('Expected fault did not occur')
        return dict(match=(result['restored'] and not v.path.exists() and
                    v.writes==[(0,205.),(0,200.)] and
                    result['reason']==('stopped' if kind=='stop' else 'budget') and
                    v.policy.closed and client.closed),
                    samples=progress,journal_retained=False,virtual_writes=len(v.writes))


def rotation(uid,gid,tmp):
    v=Virtual(tmp)
    starts=[]
    rows=[]
    @contextmanager
    def worker(rates,holds,budget):
        starts.append((v.now,list(rates),tuple(holds),v.journal(),v.policy.sequence))
        with worker_runtime.session(uid,gid,budget,rates,list(FLOORS),list(CAPS),
                                    THRESHOLDS,holds=holds) as pair:
            yield pair
    def wait():
        v.advance((.5,.5) if v.now<16 else
                  ((202.,1.) if v.live[1][0]>200 else (195.,1.)))
    result=session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
        count=64,stopping=lambda:False,wait=wait,publish=rows.append,
        progress=lambda:None,worker_budget=32,rotate_at=20)
    ok=(result['restored'] and result['rotations']>=2 and len(starts)==result['rotations']+1 and result['samples']==64 and
        result['commits']==1 and result['gain_confirmations']==1 and
        v.writes==[(0,205.),(0,200.)] and not v.path.exists() and
        v.policy.sequence==1 and [r['sequence'] for r in rows]==list(range(1,65)) and
        all(r['baseline_ready'] for r in rows[16:]) and
        all(rates==[205000,40000] and holds[0]>=1800. and
            journal['initial']==[200.,40.] and journal['allowed']==[[205.,40.]] and
            'unconfirmed_increase' not in journal and seq==1
            for _,rates,holds,journal,seq in starts[1:]))
    return dict(match=ok,samples=result['samples'],rotations=result['rotations'],
                virtual_writes=len(v.writes),journal_retained=v.path.exists())


def inherited(tmp):
    path=Path(tmp)/'supervisor.lock'
    code=("import sys; from pathlib import Path; "
          "sys.path.insert(0,sys.argv[1]); sys.path.insert(0,sys.argv[2]); "
          "import native_backend as b; "
          "check=b.inherited_supervisor(int(sys.argv[3]),int(sys.argv[4]),Path(sys.argv[5])); check()")
    with sqm.open_lock(path) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        child=subprocess.run([sys.executable,'-I','-S','-c',code,str(ROOT),
            str(ROOT/'contrib/experimental'),str(lock.fileno()),str(os.getpid()),str(path)],
            pass_fds=(lock.fileno(),),capture_output=True,timeout=5,
            env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
        with sqm.open_lock(path) as other:
            try:
                fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                excluded=True
            else:
                excluded=False
        return dict(match=child.returncode==0 and excluded,parent_lease_retained=excluded)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    args=parser.parse_args()
    report=dict(schema=1,ok=False,cases={})
    try:
        user=pwd.getpwnam(args.fixture_user)
        if (platform.system()!='FreeBSD' or os.geteuid()!=0 or user.pw_uid<=0 or
                user.pw_gid<=0 or user.pw_shell not in
                ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false')):
            raise ValueError('Native non-root fixture required')
        for kind in ('budget','stop','fault','inherited_lock','rotation'):
            with tempfile.TemporaryDirectory(prefix='asqm-lifecycle-') as tmp:
                report['cases'][kind]=(inherited(tmp) if kind=='inherited_lock' else
                    rotation(user.pw_uid,user.pw_gid,tmp) if kind=='rotation' else
                    scenario(user.pw_uid,user.pw_gid,tmp,kind))
        report['ok']=all(row['match'] for row in report['cases'].values())
    except (OSError,ValueError,KeyError,RuntimeError,EOFError,subprocess.SubprocessError):
        report['error']='fixture_failed'
    report['note']='Disposable journals and locks, real Capsicum worker, virtual kernel operations only.'
    print(json.dumps(report,sort_keys=True,indent=2))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

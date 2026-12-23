#!/usr/bin/env python3
"""Operator-only native smoke checks. No service restart or shaper writes."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import adaptive_sqm as sqm
import upgrade

SERVICE=('/usr/sbin/service','adaptive_sqm')
CONFIGCTL=('/usr/local/sbin/configctl','adaptivesqm')
CHECKS={
    'health':SERVICE+('health',),
    'doctor':SERVICE+('doctor',),
    'overview':CONFIGCTL+('overview',),
    'settings':CONFIGCTL+('settings_get',),
    'events':CONFIGCTL+('diagnostics_events',),
    'overview_live':CONFIGCTL+('overview_live',),
    'history_day':CONFIGCTL+('overview_day',),
}
MAX_OUTPUT=2*1024*1024


def read_result(command):
    p=subprocess.run(command,stdin=subprocess.DEVNULL,capture_output=True,timeout=30)
    if p.returncode or len(p.stdout)>MAX_OUTPUT:
        raise ValueError('Native check failed')
    data=json.loads(p.stdout)
    if not isinstance(data,dict):
        raise ValueError('Invalid diagnostic response')
    return data


def lock_check():
    # A temporary isolated filesystem tree, never the installed lock/state.
    with tempfile.TemporaryDirectory(prefix='asqm-native-') as directory:
        root=Path(directory)
        path=upgrade.prepare_installer_lock(root)
        helper=Path(upgrade.__file__).resolve()
        # Exercise descriptor inheritance through the same shell redirection
        # as install.sh, and prove that a second open cannot take the lock.
        code=('import sys; sys.path.insert(0,sys.argv[1]); '
              'import upgrade; upgrade.acquire_installer_lock(9,sys.argv[2])')
        contention=('import fcntl,sys; f=open(sys.argv[1],"r+"); '
                    '\ntry: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)'
                    '\nexcept BlockingIOError: sys.exit(0)'
                    '\nelse: sys.exit(1)')
        shell=('exec 9<>"$1"; "$2" -c "$3" "$4" "$5" || exit 1; '
               '"$2" -c "$6" "$1"')
        p=subprocess.run(['/bin/sh','-c',shell,'native-lock-test',str(path),sys.executable,
                          code,str(helper.parent),str(root),contention],
                         stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
        if p.returncode!=0:
            return False
        with sqm.open_lock(path) as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return True


def evaluate(name,row):
    if name=='health':
        return row.get('schema')==1 and row.get('ready') is True and row.get('phase')=='running' and row.get('probe_quorum') is True and row.get('baseline_ready') is True
    if name=='doctor':
        checks=row.get('checks')
        return row.get('ok') is True and isinstance(checks,dict) and all(isinstance(checks.get(k),dict) and checks[k].get('ok') is True for k in ('interface','route','shaper','counters','bounds'))
    if name=='settings':
        return row.get('status')=='ok' and isinstance(row.get('settings'),dict)
    if row.get('schema')!=1:
        return False
    if name=='overview':
        return row.get('available') is True and isinstance(row.get('sample'),dict)
    if name=='overview_live':
        return (row.get('available') is True and isinstance(row.get('sample'),dict)
                and row.get('history_range')=='live' and row.get('history')==[]
                and row.get('history_available') is False)
    if name=='history_day':
        return row.get('history_range')=='day' and row.get('history_available') is True
    if name=='events':
        return row.get('available') is True and isinstance(row.get('events'),list)
    return False


def collect(read=read_result, lock=lock_check):
    result={}
    for name,command in CHECKS.items():
        try:
            result[name]=bool(evaluate(name,read(command)))
        except (OSError,ValueError,TypeError,KeyError,RecursionError,subprocess.SubprocessError):
            result[name]=False
    try:
        result['installer_lock']=bool(lock())
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        result['installer_lock']=False
    try:
        # Validate actual rc fingerprints, but never emit them or file content.
        upgrade.resume_config(Path('/'))
        result['resume_config_readable']=True
    except (OSError,ValueError,RuntimeError):
        result['resume_config_readable']=False
    return dict(schema=1,checks=result,ok=all(result.values()),
                note='Read-only service checks plus temporary lock fixture; not native security or load acceptance.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD')
    row=collect()
    print(json.dumps(row,indent=2))
    return 0 if row['ok'] else 1


if __name__=='__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Fixed-path automatic upgrade steps; no configuration shell evaluation."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

import adaptive_sqm as sqm
import install_guard
import management as mg
import deploy_ui as ui

ROOT=Path('/')
SOURCE=Path(__file__).resolve().parent
BASE='usr/local/opnsense/scripts/adaptive_sqm'
STATE='var/db/adaptive_sqm'
RC='etc/rc.conf.d/adaptive_sqm'
RECEIPT='upgrade-pending.json'
# Only additive steps that can run on any supported starting version.
# Runtime fallback for old missing values stays in rc.subr, except active
# defaults to NO. Do not shadow /etc/rc.conf or shell-derived settings.
MIGRATIONS=('core-atomic-replacement-v1','ui-sha256-ownership-v1')
CORE_FILES={
    **{f'{BASE}/{name}':(name,0o750) for name in (
        'adaptive_sqm.py','supervise.py','overview.py','management.py','diagnostics.py',
        'stage_shaper.php','activate_shaper.php')},
    'usr/local/etc/rc.d/adaptive_sqm':('contrib/freebsd/adaptive_sqm',0o555),
    'usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf':('contrib/freebsd/newsyslog.conf',0o644),
}
LIMIT=2*1024*1024

def existing(path):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as stream:
        st=os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or
                st.st_mode&0o022 or st.st_nlink!=1 or st.st_size>LIMIT):
            raise ValueError('Unsafe upgrade file: '+str(path))
        data=stream.read(LIMIT+1)
        if len(data)>LIMIT:
            raise ValueError('Oversized upgrade file')
        return data,stat.S_IMODE(st.st_mode)

def digest(value):
    return None if value is None else hashlib.sha256(value[0]).hexdigest()

def plan(root=ROOT,source=SOURCE):
    """Validate existing and candidate files before stopping the old service."""
    root=Path(root)
    source=Path(source)
    install_guard.check(root)
    rc=existing(root/RC)
    pending=existing(root/STATE/RECEIPT)
    if pending is not None:
        raise ValueError('Interrupted core upgrade; inspect receipt before retrying')
    if rc is not None:
        # The rc fragment is preserved byte-for-byte. The parser is only a
        # compatibility preflight for settings we know how to manage.
        mg.settings(rc[0])
    changes={}
    for dst,(src,mode) in CORE_FILES.items():
        data=(source/src).read_bytes()
        if not data or len(data)>LIMIT:
            raise ValueError('Invalid candidate core file: '+src)
        old=existing(root/dst)
        new=(data,mode)
        if old!=new:
            changes[dst]=(old,new)
    return changes

def save(path,value):
    ui.replace_file(path,value[0],value[1])

def assert_stopped(root):
    if root==ROOT and (root/'usr/local/etc/rc.d/adaptive_sqm').exists() and mg.running():
        raise ValueError('Stop service before core upgrade')
    journal=root/STATE/'recovery.json'
    if journal.exists() or journal.is_symlink():
        raise ValueError('Unresolved recovery journal')

def apply(root=ROOT,source=SOURCE,stamp=None):
    """Replace only fixed owned files, restore on ordinary write failure.

    A durable receipt blocks another upgrade after abrupt interruption.
    Backups are retained; no recovery journal or runtime history is migrated.
    Caller has already stopped the old service.
    """
    root=Path(root)
    state=root/STATE
    base=root/BASE
    if not isinstance(stamp,str) or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9]+',stamp):
        raise ValueError('Invalid backup stamp')
    with sqm.open_lock(state/'management.lock') as ml, sqm.open_lock(state/'supervisor.lock') as sl, \
            sqm.open_lock(root/'var/run/adaptive_sqm_trial.lock') as wl:
        for lock in (ml,sl,wl):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert_stopped(root)
        changes=plan(root,source)
        if not changes:
            return []
        records=[]
        for dst,(old,new) in changes.items():
            backup=base/(Path(dst).name+'.'+stamp+'.bak')
            if backup.exists() or backup.is_symlink():
                raise ValueError('Backup collision')
            records.append(dict(path=dst,backup=backup.name if old is not None else None,
                                before_sha256=digest(old),after_sha256=digest(new),
                                before_mode=old[1] if old is not None else None,after_mode=new[1]))
        # Exclusive creation of backups: never overwrite even on a race.
        for record,(old,new) in zip(records,changes.values()):
            if old is not None:
                backup=base/record['backup']
                fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'wb') as stream:
                    stream.write(old[0]); stream.flush(); os.fsync(stream.fileno())
        receipt=state/RECEIPT
        sqm.atomic_json(receipt,dict(schema=1,stamp=stamp,files=records))
        applied=[]
        try:
            for dst,(old,new) in changes.items():
                path=root/dst
                if existing(path)!=old:
                    raise ValueError('Core file changed during upgrade')
                applied.append(dst)
                save(path,new)
                if existing(path)!=new:
                    raise ValueError('Core replacement verification failed')
        except Exception:
            for dst in reversed(applied):
                old,new=changes[dst]
                path=root/dst
                current=existing(path)
                if current==old:
                    continue
                if current!=new:
                    raise RuntimeError('Uncertain core replacement; retain upgrade receipt')
                if old is None:
                    path.unlink()
                else:
                    save(path,old)
                if existing(path)!=old:
                    raise RuntimeError('Core rollback verification failed')
            receipt.unlink()
            raise
        receipt.unlink()
        return list(changes)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('check','apply'))
    parser.add_argument('--stamp')
    args=parser.parse_args()
    if os.geteuid()!=0 or not sys.platform.startswith('freebsd'):
        parser.error('Run as root on FreeBSD')
    try:
        if args.action=='check':
            changes=plan()
            print(json.dumps(dict(steps=MIGRATIONS,changed_files=len(changes),settings='preserved')))
        else:
            print(json.dumps(dict(changed=apply(stamp=args.stamp),settings='preserved')))
        return 0
    except (OSError,ValueError,RuntimeError,argparse.ArgumentTypeError) as exc:
        print('AdaptiveSQM upgrade: '+str(exc),file=sys.stderr)
        return 1

if __name__=='__main__':
    sys.exit(main())

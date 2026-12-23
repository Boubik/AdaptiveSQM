#!/usr/bin/env python3
"""Install the fixed AdaptiveSQM UI manifest; adopt only exact 1.7.0 files."""
import argparse
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from adaptive_sqm import open_lock, private_dir

LEGACY = {
    'service/conf/actions.d/actions_adaptivesqm.conf':'523a162b4c6d003250a34183ffdf60003d520204e19c469aa7f3cc538ea939a1',
    'mvc/app/controllers/OPNsense/AdaptiveSQM/IndexController.php':'7a4c9ad32e8e7fa19edf83cc323feb7be9a72edec7d86578ba627953b2d6c698',
    'mvc/app/controllers/OPNsense/AdaptiveSQM/Api/OverviewController.php':'897f3cf50cd355cb9576a8f9ecca59f8465664ab7b5e0a22531cf2b1b3692d20',
    'mvc/app/models/OPNsense/AdaptiveSQM/ACL/ACL.xml':'d897a4bad730505ac9d3a6aa3697c673b16923e3416d9d5da7c784f04da6d4e6',
    'mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml':'c8874495a6f17d0d88797c6b05f198b3928abb7f15dbc9a64dce0310e4b1222b',
    'mvc/app/controllers/OPNsense/AdaptiveSQM/Api/ManagementController.php':None,
    'mvc/app/views/OPNsense/AdaptiveSQM/settings.volt':None,
    'mvc/app/controllers/OPNsense/AdaptiveSQM/Api/DiagnosticsController.php':None,
    'mvc/app/views/OPNsense/AdaptiveSQM/diagnostics.volt':None,
    'mvc/app/views/OPNsense/AdaptiveSQM/logs.volt':None,
    'mvc/app/views/OPNsense/AdaptiveSQM/index.volt':'d88b87f84b725c942c0406f6643c32d90510ff808be2a22fcf5a2123d62a4a57',
}
ACTION = next(iter(LEGACY))
SOURCE = Path(__file__).resolve().parent/'contrib/opnsense'
BASE = Path('/usr/local/opnsense')
MANIFEST = BASE/'scripts/adaptive_sqm/ui-manifest.json'
ACTIVATION = BASE/'scripts/adaptive_sqm/ui-activation-pending.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def existing(path):
    try:
        info=path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022 or info.st_nlink!=1:
        raise ValueError('Unsafe or non-owned file: '+str(path))
    if info.st_size>1024*1024:
        raise ValueError('Unexpected file size: '+str(path))
    return path.read_bytes()


def check_parents(base,path):
    for p in reversed(path.relative_to(base).parents):
        # All relative components are fixed; reject symbolic links in the destination.
        full=base/p
        try:
            info=full.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022:
            raise ValueError('Unsafe destination directory: '+str(full))


def plan(source,base,manifest):
    check_parents(base,manifest)
    saved=existing(manifest)
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError('Duplicate UI ownership field')
            result[key]=value
        return result
    known=json.loads(saved,object_pairs_hook=unique) if saved is not None else {}
    if not isinstance(known,dict) or any(k not in LEGACY or not isinstance(v,str) or not re.fullmatch(r'[0-9a-f]{64}',v) for k,v in known.items()):
        raise ValueError('Invalid UI ownership manifest')
    changes={}
    hashes={}
    for rel,legacy in LEGACY.items():
        data=(source/rel).read_bytes()
        dst=base/rel
        check_parents(base,dst)
        old=existing(dst)
        hashes[rel]=digest(data)
        if old==data:
            continue
        if old is not None and digest(old)!=known.get(rel) and digest(old)!=legacy:
            raise ValueError('Modified or unrelated UI file: '+str(dst))
        changes[rel]=(old,data)
    return changes,hashes


def replace_file(path,data,mode=0o644):
    path.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.adaptivesqm-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(stream.fileno(),mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def deploy(source,base,manifest):
    changes,hashes=plan(source,base,manifest)
    applied=[]
    try:
        for rel,(old,new) in changes.items():
            dst=base/rel
            if existing(dst)!=old:
                raise ValueError('UI file changed during deployment: '+str(dst))
            replace_file(dst,new)
            applied.append((dst,old))
        replace_file(manifest,(json.dumps(hashes,sort_keys=True)+'\n').encode(),0o600)
    except Exception:
        for dst,old in reversed(applied):
            if old is None:
                dst.unlink()
            else:
                replace_file(dst,old)
        raise
    return list(changes)


def probe():
    try:
        p=subprocess.run(['/usr/local/sbin/configctl','adaptivesqm','overview'],capture_output=True,text=True,timeout=15)
        if p.returncode!=0 or json.loads(p.stdout).get('schema')!=1:
            return False
        p=subprocess.run(['/usr/local/sbin/configctl','adaptivesqm','settings_get'],capture_output=True,text=True,timeout=15)
        if p.returncode!=0 or json.loads(p.stdout).get('status') not in ('ok','failed'):
            return False
        p=subprocess.run(['/usr/local/sbin/configctl','adaptivesqm','diagnostics_events'],capture_output=True,text=True,timeout=15)
        if p.returncode!=0 or json.loads(p.stdout).get('schema')!=1:
            return False
        p=subprocess.run(['/usr/local/sbin/configctl','adaptivesqm','overview_day'],capture_output=True,text=True,timeout=15)
        if p.returncode or json.loads(p.stdout).get('history_range')!='day':
            return False
        p=subprocess.run(['/usr/local/sbin/configctl','adaptivesqm','overview_live'],capture_output=True,text=True,timeout=15)
        live=json.loads(p.stdout)
        return (p.returncode==0 and live.get('schema')==1 and live.get('history_range')=='live'
                and live.get('history')==[] and live.get('history_available') is False)
    except (OSError,ValueError,AttributeError,subprocess.SubprocessError):
        return False


CACHE_DIRS = (Path('/var/lib/php/tmp'), Path('/tmp'))
CACHE_NAMES = ('opnsense_menu_cache.xml', 'opnsense_acl_cache.json')


def invalidate_caches(directories=CACHE_DIRS):
    """Current MVC tempDir plus legacy location; never remove other cache files."""
    for directory in directories:
        for name in CACHE_NAMES:
            (directory/name).unlink(missing_ok=True)


def activation_receipt(manifest_bytes):
    return (json.dumps(dict(schema=1,manifest_sha256=digest(manifest_bytes)),sort_keys=True)+'\n').encode()


def pending_activation(path,manifest_bytes):
    raw=existing(path)
    if raw is not None and raw!=activation_receipt(manifest_bytes):
        raise ValueError('Invalid UI activation receipt; review installer state')
    return raw


def finish_activation(path,receipt):
    if receipt is None:
        return
    if existing(path)!=receipt:
        raise ValueError('UI activation receipt changed during activation')
    path.unlink()
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def activate_configd(path,receipt,reload=False,defer=False):
    invalidate_caches()
    if defer:
        return False
    if receipt is not None or reload or not probe():
        subprocess.run(['/usr/sbin/service','configd','restart'],check=True,timeout=60)
    if not probe():
        raise RuntimeError('configd overview unavailable after installation')
    finish_activation(path,receipt)
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--no-restart',action='store_true')
    parser.add_argument('--activate-only',action='store_true',help='verify installed GUI; do not copy files')
    parser.add_argument('--reload',action='store_true',help='reload configd after transactional update')
    args=parser.parse_args()
    if os.geteuid()!=0 or not sys.platform.startswith('freebsd'):
        parser.error('Run as root on OPNsense')
    try:
        pending=Path('/var/db/adaptive_sqm/upgrade-pending.json')
        if pending.exists() or pending.is_symlink():
            raise RuntimeError('Incomplete upgrade; rerun install.sh')
        changes,hashes=plan(SOURCE,BASE,MANIFEST)
        for rel in LEGACY:
            if rel.endswith('.php'):
                subprocess.run(['/usr/local/bin/php','-l',str(SOURCE/rel)],check=True,stdout=subprocess.DEVNULL)
        if args.check:
            return 0
        if not args.activate_only:
            raise RuntimeError('GUI deployment is part of install.sh; run the installer')
        with open_lock(private_dir('/var/db/adaptive_sqm')/'management.lock') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if pending.exists() or pending.is_symlink():
                raise RuntimeError('Incomplete upgrade; rerun install.sh')
            changes,hashes=plan(SOURCE,BASE,MANIFEST)
            expected=(json.dumps(hashes,sort_keys=True)+'\n').encode()
            if changes or existing(MANIFEST)!=expected:
                raise RuntimeError('GUI files or ownership manifest incomplete; rerun install.sh')
            receipt=pending_activation(ACTIVATION,expected)
            if activate_configd(ACTIVATION,receipt,args.reload,args.no_restart):
                print('AdaptiveSQM GUI ready: Services > AdaptiveSQM > Overview')
            else:
                print('AdaptiveSQM GUI installed; configd activation deferred.')
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print('AdaptiveSQM GUI: '+str(exc),file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())

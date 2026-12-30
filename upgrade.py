#!/usr/bin/env python3
"""Fixed-path automatic upgrade steps; no configuration shell evaluation."""
import argparse
from datetime import datetime,timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import subprocess

import adaptive_sqm as sqm
import install_guard
import management as mg
import deploy_ui as ui
import release_check

ROOT=Path('/')
SOURCE=Path(__file__).resolve().parent
BASE='usr/local/opnsense/scripts/adaptive_sqm'
STATE='var/db/adaptive_sqm'
RC='etc/rc.conf.d/adaptive_sqm'
RECEIPT='upgrade-pending.json'
RESUME='install-resume.json'
INSTALL_LOCK='installer.lock'
# Only additive steps that can run on any supported starting version.
# Runtime fallback for old missing values stays in rc.subr, except active
# defaults to NO. Do not shadow /etc/rc.conf or shell-derived settings.
CORE_STEPS=('core-atomic-replacement-v1',)
CORE_FILES={
    # Install the receipt-aware rc guard before touching worker files.
    'usr/local/etc/rc.d/adaptive_sqm':('contrib/freebsd/adaptive_sqm',0o555),
    **{f'{BASE}/{name}':(name,0o750) for name in (
        'sqm_controller.py','adaptive_sqm.py','supervise.py','overview.py','management.py','diagnostics.py','release_check.py',
        'stage_shaper.php','activate_shaper.php')},
    'usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf':('contrib/freebsd/newsyslog.conf',0o644),
}
CORE_FILES.update({f'{BASE}/{name}':('scripts/'+name,0o750) for name in
                   ('native_operating_review.py','native_operating_save.php')})
CORE_FILES.update({f'{BASE}/{name}':(name,0o750) for name in install_guard.BUNDLE_PATHS})
if install_guard.BETA_SHA256 is not None:
    name='contrib/experimental/asqm-worker'
    CORE_FILES[f'{BASE}/{name}']=(name,0o755)
BUNDLE_MANIFEST=f'{BASE}/{install_guard.BUNDLE_MANIFEST}'
UI_BASE='usr/local/opnsense'
UI_MANIFEST=f'{BASE}/ui-manifest.json'
INSTALL_METADATA=f'{BASE}/installed.json'
UI_ACTIVATION=f'{BASE}/ui-activation-pending.json'
LIMIT=2*1024*1024

def target_modes():
    return {**{dst:mode for dst,(_,mode) in CORE_FILES.items()},
            **{f'{UI_BASE}/{rel}':0o644 for rel in ui.LEGACY},
            UI_MANIFEST:0o600,UI_ACTIVATION:0o600,INSTALL_METADATA:0o600,BUNDLE_MANIFEST:0o600}

def backup_name(dst,stamp):
    if dst in CORE_FILES or dst in (INSTALL_METADATA,BUNDLE_MANIFEST):
        return Path(dst).name+'.'+stamp+'.bak'
    return 'ui-'+hashlib.sha256(dst.encode()).hexdigest()+'.'+stamp+'.bak'

def check_destination(root,dst):
    if dst not in target_modes():
        raise ValueError('Unknown upgrade target')
    path=root/dst
    if dst in CORE_FILES or dst==BUNDLE_MANIFEST:
        for parent in reversed(path.relative_to(root).parents):
            install_guard.inspect(root/parent,True,os.geteuid())
    else:
        ui.check_parents(root/UI_BASE,path)
    return path

def existing(path):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as stream:
        st=os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or
                st.st_mode&0o7022 or st.st_nlink!=1 or st.st_size>LIMIT):
            raise ValueError('Unsafe upgrade file: '+str(path))
        data=stream.read(LIMIT+1)
        if len(data)>LIMIT:
            raise ValueError('Oversized upgrade file')
        return data,stat.S_IMODE(st.st_mode)

VERSION_RE=release_check.VERSION_RE


def metadata_version(root=ROOT):
    record=existing(check_destination(Path(root),INSTALL_METADATA))
    if record is None:
        return None
    if len(record[0])>4096:
        raise ValueError('Oversized installed metadata')
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError('Duplicate installed metadata field')
            result[key]=value
        return result
    data=json.loads(record[0],object_pairs_hook=unique)
    if (not isinstance(data,dict) or not isinstance(data.get('version'),str) or
            not VERSION_RE.fullmatch(data['version'])):
        raise ValueError('Invalid installed version metadata')
    return data['version']


def missing_controller_version(root=ROOT):
    """Do not treat a damaged existing installation as a new installation."""
    root=Path(root)
    install_guard.check(root)
    version=metadata_version(root)
    if version is not None:
        return version
    if any(existing(check_destination(root,dst)) is not None for dst in target_modes()):
        raise ValueError('Existing installation without version evidence; review before repair')
    if existing(root/RC) is not None:
        raise ValueError('Existing rc settings without version evidence; review before repair')
    return 'none'


def metadata_matches(version,root=ROOT):
    try:
        return metadata_version(root)==version
    except (OSError,ValueError,TypeError,RecursionError):
        return False


def digest(value):
    return None if value is None else hashlib.sha256(value[0]).hexdigest()

def candidate_core(source):
    """Generate a deterministic manifest from the exact planned source bytes."""
    values={}
    for dst,(src,mode) in CORE_FILES.items():
        data=(source/src).read_bytes()
        if not data or len(data)>LIMIT:
            raise ValueError('Invalid candidate core file: '+src)
        values[dst]=(data,mode)
    hashes={name:digest(values[f'{BASE}/{name}']) for name in install_guard.BUNDLE_PATHS}
    if (install_guard.BETA_SHA256 is not None and
            hashes['contrib/experimental/asqm-worker']!=install_guard.BETA_SHA256):
        raise ValueError('Unexpected Rust worker build')
    values[BUNDLE_MANIFEST]=((json.dumps(dict(schema=1,files=hashes),
                              sort_keys=True,separators=(',',':'))+'\n').encode(),0o600)
    return values


def plan(root=ROOT,source=SOURCE,with_ui=False):
    """Validate existing and candidate files before stopping the old service."""
    root=Path(root)
    source=Path(source)
    install_guard.check(root)
    sqm.require_no_reload(root/STATE)
    rc=existing(root/RC)
    pending=existing(root/STATE/RECEIPT)
    if pending is not None:
        raise ValueError('Interrupted core upgrade; inspect receipt before retrying')
    if rc is not None:
        # The rc fragment is preserved byte-for-byte. The parser is only a
        # compatibility preflight for settings we know how to manage.
        if len(rc[0])>32768:
            raise ValueError('Oversized rc configuration file')
        mg.settings(rc[0])
    changes={}
    for dst,new in candidate_core(source).items():
        old=existing(check_destination(root,dst))
        if old!=new:
            changes[dst]=(old,new)
    if with_ui:
        base=root/UI_BASE
        manifest=root/UI_MANIFEST
        manifest_before=existing(check_destination(root,UI_MANIFEST))
        ui_changes,hashes=ui.plan(source/'contrib/opnsense',base,manifest)
        for rel in ui.LEGACY:
            dst=f'{UI_BASE}/{rel}'
            old=existing(check_destination(root,dst))
            if rel in ui_changes:
                previous,data=ui_changes[rel]
                if (old[0] if old is not None else None)!=previous:
                    raise ValueError('UI changed during preflight')
            else:
                if old is None or digest(old)!=hashes[rel]:
                    raise ValueError('UI changed during preflight')
                data=old[0]
            if not data or len(data)>LIMIT:
                raise ValueError('Invalid candidate UI file')
            if old!=(data,0o644):
                changes[dst]=(old,(data,0o644))
        old=existing(check_destination(root,UI_MANIFEST))
        if old!=manifest_before:
            raise ValueError('UI ownership manifest changed during preflight')
        new=((json.dumps(hashes,sort_keys=True)+'\n').encode(),0o600)
        if old!=new:
            changes[UI_MANIFEST]=(old,new)
        activation=check_destination(root,UI_ACTIVATION)
        previous=existing(activation)
        if previous is not None:
            # A retained activation receipt is scoped to the previously
            # installed manifest, not a new uncommitted file set.
            if old is None or previous!=(ui.activation_receipt(old[0]),0o600):
                raise ValueError('Invalid UI activation receipt; review installer state')
        if changes:
            expected=(ui.activation_receipt(new[0]),0o600)
            if previous!=expected:
                changes[UI_ACTIVATION]=(previous,expected)
    return changes

def sync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def remove(path):
    path.unlink()
    sync_directory(path.parent)


def save(path,value):
    # Newly created directories also need durable directory entries.
    missing=[]
    parent=path.parent
    while not parent.exists():
        missing.append(parent)
        parent=parent.parent
    ui.replace_file(path,value[0],value[1])
    sync_directory(path.parent)
    for directory in missing:
        sync_directory(directory.parent)

def prepare_installer_lock(root=ROOT):
    root=Path(root)
    install_guard.check(root)
    state=sqm.private_dir(root/STATE)
    with sqm.open_lock(state/INSTALL_LOCK):
        pass
    return state/INSTALL_LOCK


def acquire_installer_lock(fd,root=ROOT):
    """Lock the shell's inherited open description, not a separate open."""
    root=Path(root)
    install_guard.check(root)
    path=root/STATE/INSTALL_LOCK
    info=os.fstat(fd)
    with sqm.open_lock(path) as verified:
        if not os.path.samestat(info,os.fstat(verified.fileno())):
            raise ValueError('Inherited installer lock does not match fixed path')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    # Do not unlock fd: parent shell retains the same open description.


def resume_config(root):
    # Only hashes; never store system rc contents in the receipt.
    return {name:digest(existing(root/name)) for name in
            (RC,'etc/rc.conf','etc/rc.conf.local')}


def resume_intent(root=ROOT):
    root=Path(root)
    path=root/STATE/RESUME
    if not path.exists() and not path.is_symlink():
        return None
    row=sqm.bounded_private_json(path,4096)
    if (not isinstance(row,dict) or set(row)!={'schema','previous','target','rc_hashes'} or
            type(row['schema']) is not int or row['schema']!=1):
        raise ValueError('Invalid installer resume receipt')
    if row['previous']=='none' or release_check.compare(row['previous'],row['target'])=='older':
        raise ValueError('Invalid installer resume versions')
    hashes=row['rc_hashes']
    if (not isinstance(hashes,dict) or set(hashes)!={RC,'etc/rc.conf','etc/rc.conf.local'} or
            any(v is not None and (not isinstance(v,str) or not re.fullmatch(r'[0-9a-f]{64}',v)) for v in hashes.values())):
        raise ValueError('Invalid installer resume configuration fingerprint')
    if hashes!=resume_config(root):
        raise ValueError('Configuration changed after interrupted update; cancel resume or review')
    return row


def prepare_resume(previous,target,root=ROOT):
    root=Path(root)
    if previous=='none' or release_check.compare(previous,target)=='older':
        raise ValueError('Resume requires an existing non-downgrade installation')
    install_guard.check(root)
    sqm.require_no_reload(root/STATE)
    if resume_intent(root) is not None:
        raise ValueError('Existing installer resume receipt')
    state=sqm.private_dir(root/STATE)
    if root==ROOT and not mg.running():
        raise ValueError('Resume requires a running service before stop')
    sqm.atomic_json(state/RESUME,dict(schema=1,previous=previous,target=target,
                                    rc_hashes=resume_config(root)))


def validate_resume(installed,candidate,root=ROOT):
    row=resume_intent(root)
    if row is None:
        return False
    if (installed=='none' or release_check.compare(row['previous'],installed)=='older' or
            release_check.compare(row['target'],candidate)=='older' or
            release_check.compare(installed,candidate)=='older'):
        raise ValueError('Interrupted upgrade requires matching or newer source')
    return True


def start_resume(root=ROOT):
    root=Path(root)
    row=resume_intent(root)
    if row is None:
        raise ValueError('Missing installer resume receipt')
    state=root/STATE
    sqm.require_no_reload(state)
    if (state/RECEIPT).exists() or (state/RECEIPT).is_symlink():
        raise ValueError('Incomplete file transaction')
    installed=metadata_version(root)
    if installed is None or release_check.compare(row['target'],installed)=='older':
        raise ValueError('Installed version does not satisfy resume target')
    if mg.running():
        return False
    assert_stopped(root)
    # A confirmed stopped service may be started, not an uncertain status.
    p=mg.run_service('onestart')
    if p.returncode!=0:
        raise RuntimeError('Service restart failed; resume retained')
    if not mg.running():
        raise RuntimeError('Service start not confirmed; resume retained')
    return True


def complete_resume(root=ROOT):
    root=Path(root)
    row=resume_intent(root)
    if row is None:
        return
    installed=metadata_version(root)
    if installed is None or release_check.compare(row['target'],installed)=='older':
        raise ValueError('Installed version does not satisfy resume target')
    if (root/STATE/RECEIPT).exists() or (root/STATE/RECEIPT).is_symlink():
        raise ValueError('Incomplete file transaction')
    sqm.require_no_reload(root/STATE)
    if root==ROOT and not mg.running():
        raise ValueError('Service start not confirmed; resume retained')
    remove(root/STATE/RESUME)


def cancel_resume(root=ROOT):
    root=Path(root)
    install_guard.check(root)
    assert_stopped(root)
    if (root/STATE/RECEIPT).exists() or (root/STATE/RECEIPT).is_symlink():
        raise ValueError('Recover interrupted file transaction first')
    path=root/STATE/RESUME
    if path.exists() or path.is_symlink():
        # Do not require matching rc hashes to cancel; do require private file.
        sqm.bounded_private_json(path,4096)
        remove(path)


def assert_stopped(root):
    sqm.require_no_reload(root/STATE)
    if root==ROOT and (root/'usr/local/etc/rc.d/adaptive_sqm').exists() and mg.running():
        raise ValueError('Stop service before core upgrade')
    journal=root/STATE/'recovery.json'
    if journal.exists() or journal.is_symlink():
        raise ValueError('Unresolved recovery journal')

def uninstall_plan(root=ROOT,source=SOURCE):
    """Remove only exact source-owned files or manifest-verified GUI files."""
    root=Path(root)
    source=Path(source)
    install_guard.check(root)
    sqm.require_no_reload(root/STATE)
    if existing(root/STATE/RECEIPT) is not None:
        raise ValueError('Interrupted upgrade; recover before removal')
    if (root/STATE/RESUME).exists() or (root/STATE/RESUME).is_symlink():
        raise ValueError('Interrupted installation resume pending; cancel before removal')
    changes={}
    # Refuse unrecognized core files, including locally modified files.
    for dst,new in candidate_core(source).items():
        old=existing(check_destination(root,dst))
        if old is not None:
            if old[0]!=new[0]:
                raise ValueError('Core differs from this checkout; use matching release to uninstall')
            changes[dst]=(old,None)
    base=root/UI_BASE
    manifest=existing(check_destination(root,UI_MANIFEST))
    # plan verifies fixed names, legacy hashes and saved ownership hashes.
    ui_changes,hashes=ui.plan(source/'contrib/opnsense',base,root/UI_MANIFEST)
    if existing(check_destination(root,UI_MANIFEST))!=manifest:
        raise ValueError('UI manifest changed during removal preflight')
    for rel in ui.LEGACY:
        dst=f'{UI_BASE}/{rel}'
        old=existing(check_destination(root,dst))
        if rel in ui_changes:
            if (old[0] if old is not None else None)!=ui_changes[rel][0]:
                raise ValueError('UI changed during removal preflight')
        elif old is None or digest(old)!=hashes[rel]:
            raise ValueError('UI changed during removal preflight')
        if old is not None:
            changes[dst]=(old,None)
    activation=existing(check_destination(root,UI_ACTIVATION))
    if activation is not None:
        if manifest is None or activation!=(ui.activation_receipt(manifest[0]),0o600):
            raise ValueError('Invalid UI activation receipt')
        changes[UI_ACTIVATION]=(activation,None)
    if manifest is not None:
        changes[UI_MANIFEST]=(manifest,None)
    # Preserve version metadata so reinstall is repair, not fresh setup.
    if changes and metadata_version(root) is None:
        raise ValueError('Missing installed metadata; repair installation first')
    # Remove configd action file first, rc script last. No shaper, logs,
    # settings, runtime state or unowned files are removed.
    return dict(sorted(changes.items(),key=lambda item:
        0 if item[0]==f'{UI_BASE}/{ui.ACTION}' else
        2 if item[0]=='usr/local/etc/rc.d/adaptive_sqm' else 1))


def apply(root=ROOT,source=SOURCE,stamp=None,with_ui=False,metadata=None,uninstall=False):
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
    install_guard.check(root)
    sqm.private_dir(state)
    with sqm.open_lock(state/'management.lock') as ml, sqm.open_lock(state/'supervisor.lock') as sl, \
            sqm.open_lock(root/'var/run/adaptive_sqm_trial.lock') as wl:
        for lock in (ml,sl,wl):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert_stopped(root)
        changes=uninstall_plan(root,source) if uninstall else plan(root,source,with_ui)
        if uninstall and metadata is not None:
            raise ValueError('Removal cannot change install metadata')
        if metadata is not None:
            old=existing(check_destination(root,INSTALL_METADATA))
            data=(json.dumps(metadata,sort_keys=True)+'\n').encode()
            if len(data)>4096: raise ValueError('Invalid installed metadata')
            if old!=(data,0o600): changes[INSTALL_METADATA]=(old,(data,0o600))
        if not changes:
            return []
        records=[]
        for dst,(old,new) in changes.items():
            backup=base/backup_name(dst,stamp)
            if backup.exists() or backup.is_symlink():
                raise ValueError('Backup collision')
            records.append(dict(path=dst,backup=backup.name if old is not None else None,
                                before_sha256=digest(old),after_sha256=digest(new),
                                before_mode=old[1] if old is not None else None,after_mode=new[1] if new is not None else None))
        # Exclusive creation of backups: never overwrite even on a race.
        for record,(old,new) in zip(records,changes.values()):
            if old is not None:
                backup=base/record['backup']
                fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'wb') as stream:
                    stream.write(old[0]); stream.flush(); os.fsync(stream.fileno())
        sync_directory(base)
        receipt=state/RECEIPT
        sqm.atomic_json(receipt,dict(schema=2 if uninstall else 1,stamp=stamp,files=records))
        applied=[]
        try:
            for dst,(old,new) in changes.items():
                path=check_destination(root,dst)
                if existing(path)!=old:
                    raise ValueError('Core file changed during upgrade')
                applied.append(dst)
                if new is None: remove(path)
                else: save(path,new)
                if existing(path)!=new:
                    raise ValueError('Core replacement verification failed')
        except Exception:
            for dst in reversed(applied):
                old,new=changes[dst]
                path=check_destination(root,dst)
                current=existing(path)
                if current==old:
                    continue
                if current!=new:
                    raise RuntimeError('Uncertain core replacement; retain upgrade receipt')
                if old is None:
                    remove(path)
                else:
                    save(path,old)
                if existing(path)!=old:
                    raise RuntimeError('Core rollback verification failed')
            remove(receipt)
            raise
        remove(receipt)
        return list(changes)

def recover(root=ROOT):
    """Automatically roll back a provably interrupted core copy; fail closed."""
    root=Path(root)
    state=root/STATE
    receipt=state/RECEIPT
    install_guard.check(root)
    if existing(receipt) is None:
        return False
    sqm.private_dir(state)
    with sqm.open_lock(state/'management.lock') as ml, sqm.open_lock(state/'supervisor.lock') as sl, \
            sqm.open_lock(root/'var/run/adaptive_sqm_trial.lock') as wl:
        for lock in (ml,sl,wl):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert_stopped(root)
        raw=existing(receipt)
        if raw is None:
            return False
        def unique(pairs):
            values={}
            for key,value in pairs:
                if key in values: raise ValueError('Duplicate upgrade receipt field')
                values[key]=value
            return values
        doc=json.loads(raw[0],object_pairs_hook=unique)
        modes=target_modes()
        if (not isinstance(doc,dict) or set(doc)!={'schema','stamp','files'} or
                type(doc['schema']) is not int or doc['schema'] not in (1,2) or
                not isinstance(doc['stamp'],str) or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9]+',doc['stamp']) or
                not isinstance(doc['files'],list) or not 1<=len(doc['files'])<=len(modes)):
            raise ValueError('Invalid upgrade receipt')
        changes={}
        def valid_hash(v):
            return isinstance(v,str) and re.fullmatch(r'[0-9a-f]{64}',v)
        for rec in doc['files']:
            if not isinstance(rec,dict) or set(rec)!={'path','backup','before_sha256','after_sha256','before_mode','after_mode'}:
                raise ValueError('Invalid upgrade record')
            dst=rec['path']
            if (not isinstance(dst,str) or dst not in modes or dst in changes or
                    (doc['schema']==1 and (not valid_hash(rec['after_sha256']) or rec['after_mode']!=modes[dst])) or
                    (doc['schema']==2 and (dst==INSTALL_METADATA or rec['after_sha256'] is not None or rec['after_mode'] is not None or rec['before_sha256'] is None))):
                raise ValueError('Unknown upgrade target')
            old=None
            if rec['before_sha256'] is not None:
                expected=backup_name(dst,doc['stamp'])
                mode=rec['before_mode']
                if (rec['backup']!=expected or not valid_hash(rec['before_sha256']) or
                        type(mode) is not int or not 0<=mode<=0o777 or mode&0o022):
                    raise ValueError('Invalid upgrade backup reference')
                backup=existing(root/BASE/expected)
                if backup is None or digest(backup)!=rec['before_sha256']:
                    raise ValueError('Upgrade backup missing or changed')
                old=(backup[0],mode)
            elif rec['backup'] is not None or rec['before_mode'] is not None:
                raise ValueError('Unexpected upgrade backup')
            current=existing(check_destination(root,dst))
            after_matches=(current is None if doc['schema']==2 else current is not None and digest(current)==rec['after_sha256'] and current[1]==rec['after_mode'])
            if current!=old and not after_matches:
                raise ValueError('Core changed after interrupted upgrade; review required')
            changes[dst]=(old,current)
        # Verify all targets/backups before touching any destination.
        for dst in reversed(list(modes)):
            if dst not in changes:
                continue
            old,current=changes[dst]
            path=check_destination(root,dst)
            if existing(path)!=current:
                raise ValueError('Core changed during rollback')
            if current!=old:
                if old is None: remove(path)
                else: save(path,old)
            if existing(path)!=old:
                raise RuntimeError('Core rollback verification failed')
        remove(receipt)
        return True


def backup_candidates(root=ROOT,now=None):
    """Opt-in pruning: retain newest five backup groups and all recent files."""
    root=Path(root)
    install_guard.check(root)
    state=root/STATE
    sqm.require_no_reload(state)
    if any((state/n).exists() or (state/n).is_symlink() for n in (RECEIPT,'recovery.json',RESUME)):
        raise ValueError('Resolve pending transactions before pruning')
    now=time.time() if now is None else now
    base=root/BASE
    groups={}
    names={backup_name(dst,'STAMP').removesuffix('.STAMP.bak') for dst in target_modes()}|{'rc.conf'}
    for index,path in enumerate(base.glob('*.bak')):
        if index>=4096:
            raise ValueError('Too many backup files; review manually')
        m=re.fullmatch(r'(.+)\.([0-9]{8}-[0-9]{6}-[0-9]+)\.bak',path.name)
        if not m or m[1] not in names:
            continue
        old=existing(path)
        if old is None: continue
        info=path.lstat()
        groups.setdefault(m[2],[]).append((path,(digest(old),old[1]),info.st_mtime_ns,info.st_ino))
    # Sort by newest actual modification time per group, not a user-set name.
    ordered=sorted(groups.values(),key=lambda rows:max(row[2] for row in rows),reverse=True)
    return [row for group in ordered[5:] if all(0<=row[2]/1e9<now-30*86400 for row in group) for row in group]


def prune_backups(root=ROOT,now=None):
    root=Path(root)
    state=root/STATE
    install_guard.check(root)
    sqm.private_dir(state)
    with sqm.open_lock(state/'management.lock') as ml, sqm.open_lock(state/'supervisor.lock') as sl, \
            sqm.open_lock(root/'var/run/adaptive_sqm_trial.lock') as wl:
        for lock in (ml,sl,wl):
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert_stopped(root)
        rows=backup_candidates(root,now)
        for path,old,mtime,ino in rows:
            info=path.lstat()
            current=existing(path)
            if current is None or (digest(current),current[1])!=old or (info.st_mtime_ns,info.st_ino)!=(mtime,ino):
                raise ValueError('Backup changed during pruning')
        for path,old,mtime,ino in rows:
            info=path.lstat()
            current=existing(path)
            if current is None or (digest(current),current[1])!=old or (info.st_mtime_ns,info.st_ino)!=(mtime,ino):
                raise ValueError('Backup changed during pruning')
            remove(path)
        return [p.name for p,*_ in rows]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('check','apply','recover','detect-missing-controller','uninstall-check','uninstall','backup-check','prune-backups','lock-prepare','lock-acquire','resume-prepare','resume-check','resume-start','resume-complete','resume-cancel'))
    parser.add_argument('--stamp')
    parser.add_argument('--with-ui',action='store_true',help='include fixed GUI files and ownership manifest')
    parser.add_argument('--previous-version')
    parser.add_argument('--source-commit')
    parser.add_argument('--target-version')
    args=parser.parse_args()
    if os.geteuid()!=0 or not sys.platform.startswith('freebsd'):
        parser.error('Run as root on FreeBSD')
    try:
        if args.action=='lock-prepare':
            print(prepare_installer_lock())
        elif args.action=='lock-acquire':
            acquire_installer_lock(9)
        elif args.action=='resume-prepare':
            prepare_resume(args.previous_version,args.target_version)
        elif args.action=='resume-check':
            print('YES' if validate_resume(args.previous_version,args.target_version) else 'NO')
        elif args.action=='resume-start':
            start_resume()
        elif args.action=='resume-complete':
            complete_resume()
        elif args.action=='resume-cancel':
            cancel_resume()
        elif args.action=='detect-missing-controller':
            print(missing_controller_version())
        elif args.action=='uninstall-check':
            print(json.dumps(dict(remove=list(uninstall_plan()),settings='preserved')))
        elif args.action=='uninstall':
            removed=apply(stamp=args.stamp,uninstall=True)
            # Retry also when removal is already committed. Never restart
            # configd if another installation has recreated the action file.
            with sqm.open_lock(ROOT/STATE/'management.lock') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if existing(ROOT/f'{UI_BASE}/{ui.ACTION}') is not None:
                    raise ValueError('GUI reinstalled during removal; inspect state')
                if removed or metadata_version() is not None:
                    ui.invalidate_caches()
                    subprocess.run(['/usr/sbin/service','configd','restart'],check=True,timeout=60)
            print(json.dumps(dict(removed=removed,settings='preserved')))
        elif args.action=='backup-check':
            print(json.dumps(dict(eligible=[p.name for p,*_ in backup_candidates()],retain_groups=5,minimum_age_days=30)))
        elif args.action=='prune-backups':
            print(json.dumps(dict(removed=prune_backups())))
        elif args.action=='check':
            changes=plan(with_ui=args.with_ui)
            print(json.dumps(dict(steps=CORE_STEPS+('ui-atomic-replacement-v1',) if args.with_ui else CORE_STEPS,changed_files=len(changes),settings='preserved')))
        elif args.action=='recover':
            if recover(): print('Recovered interrupted core upgrade; retrying from restored version.')
        else:
            metadata=None
            if args.previous_version is not None or args.source_commit is not None:
                if (args.previous_version!='none' and not VERSION_RE.fullmatch(args.previous_version or '')) or not re.fullmatch(r'(?:unknown|[0-9a-f]{40})',args.source_commit or ''):
                    raise ValueError('Invalid installation version or source commit')
                metadata=dict(version=sqm.VERSION,previous_version=args.previous_version,source_commit=args.source_commit,installed_at=datetime.now(timezone.utc).isoformat())
            print(json.dumps(dict(changed=apply(stamp=args.stamp,with_ui=args.with_ui,metadata=metadata),settings='preserved')))
        return 0
    except (OSError,ValueError,RuntimeError,argparse.ArgumentTypeError,TypeError,KeyError,RecursionError,subprocess.SubprocessError) as exc:
        print('AdaptiveSQM upgrade: '+str(exc),file=sys.stderr)
        return 1

if __name__=='__main__':
    sys.exit(main())

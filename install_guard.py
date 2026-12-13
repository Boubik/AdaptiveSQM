#!/usr/bin/env python3
"""Read-only installer preflight for fixed privileged destinations."""
import os
from pathlib import Path
import stat
import sys

DIRECTORIES=('/usr/local/opnsense/scripts/adaptive_sqm','/usr/local/etc/rc.d',
             '/usr/local/etc/newsyslog.conf.d','/etc/rc.conf.d',
             '/var/db/adaptive_sqm','/var/log/adaptive_sqm')
FILES=('/etc/rc.conf.d/adaptive_sqm','/usr/local/etc/rc.d/adaptive_sqm',
       '/usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf')
CORE=('sqm_controller.py','adaptive_sqm.py','supervise.py','overview.py','management.py','diagnostics.py',
      'stage_shaper.php','activate_shaper.php','release_check.py','installed.json','ui-manifest.json','ui-activation-pending.json')

def inspect(path, directory, uid):
    try:
        st=path.lstat()
    except FileNotFoundError:
        return
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode) or st.st_uid!=uid or st.st_mode&0o022 or (not directory and st.st_nlink!=1):
        raise ValueError('Unsafe installation destination: '+str(path))

def check(root=Path('/'),uid=None):
    uid=os.geteuid() if uid is None else uid
    root=Path(root)
    paths=[(p,True) for p in DIRECTORIES]+[(p,False) for p in FILES]
    paths.extend((DIRECTORIES[0]+'/'+name,False) for name in CORE)
    for relative,directory in paths:
        path=root/relative.lstrip('/')
        for parent in reversed(path.relative_to(root).parents):
            inspect(root/parent,True,uid)
        inspect(path,directory,uid)
    # Existing backups are never overwritten or adopted.
    base=root/DIRECTORIES[0].lstrip('/')
    if base.exists():
        for p in base.glob('*.bak'):
            inspect(p,False,uid)
    for name in ('recovery.json','supervisor.lock','management.lock','upgrade-pending.json','reload-pending.json','installer.lock','install-resume.json','service-identity.json','service-identity.lock'):
        inspect(root/'var/db/adaptive_sqm'/name,False,uid)

if __name__=='__main__':
    try:
        check()
    except (OSError,ValueError) as exc:
        print('AdaptiveSQM preflight: '+str(exc),file=sys.stderr)
        sys.exit(1)

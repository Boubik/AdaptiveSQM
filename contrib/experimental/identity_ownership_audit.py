"""Bounded, read-only residual numeric ownership audit.

Not an allocation authorization. Fixed sensitive roots only; no ACL, dataset
or external-storage inventory. Never follow symlinks or cross device boundaries.
"""
import os
from pathlib import Path
import stat
import time

ROOTS=('/etc','/conf','/usr/local/etc','/var/db/adaptive_sqm',
       '/usr/local/opnsense/scripts/adaptive_sqm')
MAX_ENTRIES=50000
MAX_SECONDS=10.
MAX_DEPTH=64


def audit(uid,gid,*,roots=ROOTS,limit=MAX_ENTRIES,seconds=MAX_SECONDS,
          clock=time.monotonic):
    if (type(uid) is not int or type(gid) is not int or
            not 0<uid<2**32-1 or not 0<gid<2**32-1 or
            type(limit) is not int or not 1<=limit<=MAX_ENTRIES or
            type(seconds) not in (int,float) or not 0<seconds<=MAX_SECONDS):
        raise ValueError('Invalid ownership audit scope')
    result=dict(schema=1,entries=0,uid_matches=0,gid_matches=0,
                symlinks=0,other_devices=0,missing_roots=0,errors=0,
                complete=True,scope='fixed_sensitive_roots',acl_checked=False)
    end=clock()+seconds

    def visit(st):
        if result['entries']>=limit or clock()>=end:
            result['complete']=False
            return False
        result['entries']+=1
        result['uid_matches']+=int(st.st_uid==uid)
        result['gid_matches']+=int(st.st_gid==gid)
        result['symlinks']+=int(stat.S_ISLNK(st.st_mode))
        return True

    def walk(fd,device,depth):
        if depth>MAX_DEPTH:
            result['complete']=False
            return
        try:
            with os.scandir(fd) as entries:
                for entry in entries:
                    if result['entries']>=limit or clock()>=end:
                        result['complete']=False
                        return
                    try:
                        st=entry.stat(follow_symlinks=False)
                        if not visit(st):
                            return
                        if st.st_dev!=device:
                            result['other_devices']+=1
                            result['complete']=False
                            continue
                        if stat.S_ISDIR(st.st_mode):
                            child=os.open(entry.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,
                                          dir_fd=fd)
                            try:
                                if not os.path.samestat(st,os.fstat(child)):
                                    raise ValueError('Directory replaced')
                                walk(child,device,depth+1)
                            finally:
                                os.close(child)
                    except (OSError,ValueError):
                        result['errors']+=1
                        result['complete']=False
        except OSError:
            result['errors']+=1
            result['complete']=False

    for root in roots:
        if result['entries']>=limit or clock()>=end:
            result['complete']=False
            break
        try:
            # Refuse symlink ancestors as well as the final directory.
            path=Path(root)
            for parent in path.parents:
                if not stat.S_ISDIR(parent.lstat().st_mode):
                    raise ValueError('Unsafe root ancestor')
            st=path.lstat()
            if not visit(st):
                break
            if not stat.S_ISDIR(st.st_mode):
                raise ValueError('Audit root is not directory')
            fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                if not os.path.samestat(st,os.fstat(fd)):
                    raise ValueError('Audit root replaced')
                walk(fd,st.st_dev,0)
            finally:
                os.close(fd)
        except FileNotFoundError:
            result['missing_roots']+=1
            result['complete']=False
        except (OSError,ValueError):
            result['errors']+=1
            result['complete']=False
    result['clear_in_scope']=bool(result['complete'] and not
                                  (result['uid_matches'] or result['gid_matches']))
    result['authorization']=False
    return result

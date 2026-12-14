#!/usr/bin/env python3
"""Reserved installed broker entry point; development checkout refuses launch.

Installed as dormant source by the development installer; no activation.
"""
import hashlib
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

BASE=Path('/usr/local/opnsense/scripts/adaptive_sqm')
ENTRY=BASE/'contrib/experimental/supervised_entry.py'
STATE=Path('/var/db/adaptive_sqm')
CORE=('adaptive_sqm.py','sqm_controller.py','upgrade.py','install_guard.py',
      'release_check.py','deploy_ui.py','management.py')
MODULES=('broker_evidence.py','broker_policy.py','broker_ipc.py',
         'controller_channel.py','controller_client.py','controller_bridge.py',
         'gain_guard.py','identity_system.py','service_identity.py',
         'launch_identity.py','native_backend.py','regulation_cycle.py',
         'session_lifecycle.py','supervised_runtime.py','trusted_measurements.py',
         'worker_runtime.py','isolated_telemetry.py','binding_migration.py','identity_ownership_audit.py',
    'migration_coordinator.py','supervised_entry.py')


def protected(path,directory):
    info=path.lstat()
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022 or
            (not directory and info.st_nlink!=1)):
        raise ValueError('Unsafe supervised source bundle')


def read_pinned(path,uid,mode,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        before=os.fstat(f.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=uid or
                stat.S_IMODE(before.st_mode)!=mode or before.st_nlink!=1 or
                not 0<before.st_size<=limit):
            raise ValueError('Unsafe pinned bundle file')
        data=f.read(limit+1)
        after=os.fstat(f.fileno())
        if (len(data)!=before.st_size or
                (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                not os.path.samestat(after,path.lstat())):
            raise ValueError('Pinned bundle file changed')
    return data


def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('Duplicate bundle field')
        result[k]=v
    return result


def pinned_sources(base,uid=0):
    paths=CORE+tuple('contrib/experimental/'+name for name in MODULES)
    manifest=read_pinned(base/'isolated-bundle.json',uid,0o600,16384)
    row=json.loads(manifest,object_pairs_hook=unique)
    if (type(row) is not dict or set(row)!={'schema','files'} or
            type(row['schema']) is not int or row['schema']!=1 or
            type(row['files']) is not dict or set(row['files'])!=set(paths)):
        raise ValueError('Invalid installed bundle manifest')
    result={}
    for name in paths:
        path=base/name
        data=read_pinned(path,uid,0o750,2*1024*1024)
        if hashlib.sha256(data).hexdigest()!=row['files'][name]:
            raise ValueError('Installed bundle digest mismatch')
        result[path.stem]=(path,data)
    if read_pinned(base/'isolated-bundle.json',uid,0o600,16384)!=manifest:
        raise ValueError('Installed manifest changed')
    return result


class PinnedLoader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
    """Load exact verified source bytes, ignoring local bytecode and extra files."""
    def __init__(self,sources):
        self.sources=sources

    def find_spec(self,fullname,path=None,target=None):
        if fullname not in self.sources:
            return None
        file,_=self.sources[fullname]
        return importlib.util.spec_from_file_location(fullname,file,loader=self)

    def create_module(self,spec):
        return None

    def exec_module(self,module):
        file,data=self.sources[module.__name__]
        exec(compile(data,str(file),'exec'),module.__dict__)  # nosec B102: verified fixed sources


def verify_bundle():
    if (Path(__file__).absolute()!=ENTRY or os.geteuid()!=0 or
            not sys.flags.isolated or not sys.flags.no_site):
        raise ValueError('Installed isolated broker bundle required')
    for path in reversed(ENTRY.parents):
        protected(path,True)
    sources=pinned_sources(BASE)
    if set(sources)&set(sys.modules):
        raise ValueError('Bundle module already imported')
    return sources


def migration_request(args):
    """Fixed administrator-only commands. No mutation without reviewed token."""
    import re
    if args==['--migration-review']:
        return None,False
    if (len(args)==3 and args[0]=='--migration-commit' and
            re.fullmatch(r'[0-9a-f]{64}',args[1]) and
            args[2]=='--reviewed-ownership-scope'):
        return args[1],True
    raise ValueError('Invalid migration command')


def main():
    # Import no project code before verifying protected installed paths.
    try:
        sources=verify_bundle()
        if sys.argv[1:2] in (['--migration-review'],['--migration-commit']):
            token,reviewed=migration_request(sys.argv[1:])
            sys.meta_path.insert(0,PinnedLoader(sources))
            import migration_coordinator
            def check():
                for path in reversed(ENTRY.parents):
                    protected(path,True)
                if pinned_sources(BASE)!=sources:
                    raise ValueError('Installed migration bundle changed')
            result=migration_coordinator.native_operation(token,scope_reviewed=reviewed,
                                                         bundle_check=check)
            print(json.dumps(result,sort_keys=True))
            return 0
        if len(sys.argv)!=4 or not all(v.isascii() and v.isdigit() and len(v)<=10
                                     for v in sys.argv[1:3]):
            raise ValueError('Invalid supervisor handoff')
        fd,parent_pid=map(int,sys.argv[1:3])
        sys.meta_path.insert(0,PinnedLoader(sources))
        import platform
        import signal
        import adaptive_sqm as sqm
        import supervised_runtime
        import worker_runtime
        import isolated_telemetry
        worker_runtime.PINNED_CONTROLLER=tuple(sources[name][1].decode('utf-8')
            for name in ('sqm_controller','controller_channel'))
        if platform.system()!='FreeBSD' or os.getppid()!=parent_pid:
            raise ValueError('Native supervisor required')
        config=supervised_runtime.Config.decode(sys.argv[3])
        stopping=False
        import time
        session=os.environ.get('ADAPTIVE_SQM_ISOLATED_SESSION','')
        profile=os.environ.get('ADAPTIVE_SQM_ISOLATED_PROFILE','')
        publisher=isolated_telemetry.Publisher(STATE,session,os.getpid(),parent_pid,profile)
        def stop(_signal,_frame):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGTERM,stop)
        signal.signal(signal.SIGINT,stop)
        # Parent must explicitly select this exact child and session. Allow
        # bounded startup synchronization, not discovery of an arbitrary run.
        deadline=time.monotonic()+5
        while True:
            if stopping or os.getppid()!=parent_pid:
                raise ValueError('Supervisor stopped before selection')
            try:
                publisher.selected()
                break
            except (OSError,ValueError,KeyError,TypeError):
                if time.monotonic()>=deadline:
                    raise ValueError('Supervisor did not select broker session')
                time.sleep(.05)
        result=supervised_runtime.run(config,fd,parent_pid,stopping=lambda:stopping,
            publish=publisher.publish,progress=publisher.progress,selection_check=publisher.selected,
            rotate_workers=True,rebase=publisher.rebase)
        print(json.dumps(result,sort_keys=True))
        return 0
    except Exception:
        # Do not include config, account records, arguments or exception
        # details in a supervisor log. Recovery is the parent's responsibility.
        print('{"schema":1,"ok":false,"error":"isolated_runtime_refused_or_fault"}')
        return 2


if __name__=='__main__':
    raise SystemExit(main())

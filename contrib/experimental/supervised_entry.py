#!/usr/bin/env python3
"""Reserved installed broker entry point; development checkout refuses launch.

Not included in the RC4 installer. No general-purpose commands or paths.
"""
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
         'worker_runtime.py','supervised_entry.py')


def protected(path,directory):
    info=path.lstat()
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022 or
            (not directory and info.st_nlink!=1)):
        raise ValueError('Unsafe supervised source bundle')


def verify_bundle():
    if Path(__file__).absolute()!=ENTRY or os.geteuid()!=0 or not sys.flags.isolated:
        raise ValueError('Installed isolated broker bundle required')
    for path in reversed(ENTRY.parents):
        protected(path,True)
    for name in CORE:
        protected(BASE/name,False)
    for name in MODULES:
        protected(ENTRY.parent/name,False)


def main():
    # Import no project code before verifying protected installed paths.
    try:
        verify_bundle()
        if len(sys.argv)!=4 or not all(v.isascii() and v.isdigit() and len(v)<=10
                                     for v in sys.argv[1:3]):
            raise ValueError('Invalid supervisor handoff')
        fd,parent_pid=map(int,sys.argv[1:3])
        sys.path.insert(0,str(BASE))
        sys.path.insert(0,str(ENTRY.parent))
        import json
        import platform
        import signal
        import time
        import adaptive_sqm as sqm
        import supervised_runtime
        if platform.system()!='FreeBSD' or os.getppid()!=parent_pid:
            raise ValueError('Native supervisor required')
        config=supervised_runtime.Config.decode(sys.argv[3])
        stopping=False
        def stop(_signal,_frame):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGTERM,stop)
        signal.signal(signal.SIGINT,stop)
        def publish(row):
            # Distinct schema/file until legacy GUI integration is validated.
            # No worker-controlled digests, reasons, paths or configuration.
            sqm.atomic_json(STATE/'isolated-metrics.json',dict(schema=1,
                updated_at=time.time(),broker_pid=os.getpid(),
                supervisor_pid=parent_pid,**row))
        def progress():
            sqm.atomic_json(STATE/'heartbeat',dict(schema=1,broker_pid=os.getpid()))
        result=supervised_runtime.run(config,fd,parent_pid,stopping=lambda:stopping,
                                      publish=publish,progress=progress)
        print(json.dumps(result,sort_keys=True))
        return 0
    except Exception:
        # Do not include config, account records, arguments or exception
        # details in a supervisor log. Recovery is the parent's responsibility.
        print('{"schema":1,"ok":false,"error":"isolated_runtime_refused_or_fault"}')
        return 2


if __name__=='__main__':
    raise SystemExit(main())

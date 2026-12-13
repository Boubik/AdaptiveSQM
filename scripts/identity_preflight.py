#!/usr/bin/env python3
"""Explicit operator identity preview or provisioning; no service activation."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import install_guard
import service_identity as identity
import identity_system

STATE=Path('/var/db/adaptive_sqm')


def main():
    provision=sys.argv[1:]==['--provision']
    stage='invocation'
    try:
        if (sys.argv[1:] not in ([],['--provision']) or
                platform.system()!='FreeBSD' or os.geteuid()!=0):
            raise ValueError('Native root identity operation required')
        stage='installation_paths'
        install_guard.check()
        system=identity_system.System()
        if provision:
            stage='installer_lock'
            import upgrade
            upgrade.acquire_installer_lock(9)
            install_guard.check()
            for name in ('upgrade-pending.json','install-resume.json','reload-pending.json'):
                if os.path.lexists(STATE/name):
                    raise ValueError('Pending lifecycle transaction')
            stage='locked_provisioning'
            with identity.IdentityStore(STATE) as store:
                row=system.provision(store)
            result=dict(schema=1,ok=True,status='owned',read_only=False,
                        uid=row['uid'],gid=row['gid'],service_activation=False)
        else:
            stage='account_sources_and_allocation'
            status=identity.preview(STATE,system.records,system.validate_preview)
            ok=status in ('absent','owned','planned_absent','recoverable_complete')
            result=dict(schema=1,ok=ok,status=status,read_only=True,
                        note='Advisory identity snapshot; no account mutation or launch authorization.')
            if system.candidate is not None:
                result.update(candidate_uid=system.candidate,candidate_gid=system.candidate)
    except identity_system.IdentitySourceError as exc:
        result=dict(schema=1,ok=False,status='unverified',read_only=not provision,stage=stage,
                    reason=exc.code,note='Identity source validation failed; no raw account data reported.')
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError):
        result=dict(schema=1,ok=False,status='unverified',read_only=not provision,stage=stage,
                    note='Identity operation refused or incomplete; inspect before retrying.')
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

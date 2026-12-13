#!/usr/bin/env python3
"""Explicit operator read-only identity preview; no service activation."""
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
    stage='invocation'
    try:
        # The mutation adapter exists for alternate-database validation,
        # but there is deliberately no live CLI in this release candidate.
        if sys.argv[1:] or platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Native root read-only identity operation required')
        stage='installation_paths'
        install_guard.check()
        system=identity_system.System()
        stage='account_sources_and_allocation'
        status=identity.preview(STATE,system.records,system.validate_preview)
        ok=status in ('absent','owned','planned_absent','recoverable_complete')
        result=dict(schema=1,ok=ok,status=status,read_only=True,
                    note='Advisory identity snapshot; no account mutation or launch authorization.')
        if system.candidate is not None:
            result.update(candidate_uid=system.candidate,candidate_gid=system.candidate)
    except identity_system.IdentitySourceError as exc:
        result=dict(schema=1,ok=False,status='unverified',read_only=True,stage=stage,
                    reason=exc.code,note='Identity source validation failed; no raw account data reported.')
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError):
        result=dict(schema=1,ok=False,status='unverified',read_only=True,stage=stage,
                    note='Identity operation refused; inspect before retrying.')
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

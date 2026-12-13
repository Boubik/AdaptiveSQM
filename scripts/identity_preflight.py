#!/usr/bin/env python3
"""Operator-only read-only identity preflight; never invokes pw."""
import json
import os
from pathlib import Path
import platform
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import install_guard
import service_identity as identity

STATE='/var/db/adaptive_sqm'


def main():
    try:
        if len(sys.argv)!=1 or platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Native root preview required')
        install_guard.check()
        status=identity.preview(STATE,identity.system_records)
        # Advisory only: a future locked installer must revalidate all
        # account and allocation evidence, including native account class.
        ok=status in ('absent','owned','planned_absent','recoverable_complete')
        result=dict(schema=1,ok=ok,status=status,read_only=True,
                    note='Advisory identity snapshot; no account mutation or launch authorization.')
    except (OSError,ValueError,KeyError,RuntimeError):
        result=dict(schema=1,ok=False,status='unverified',read_only=True)
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

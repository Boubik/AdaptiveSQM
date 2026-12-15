#!/usr/bin/env python3
"""Read-only target capability check; never prints the kernel boot ID."""
import json
import os
from pathlib import Path
import platform
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
from supervised_runtime import kernel_boot_token


def collect(read=kernel_boot_token):
    first=read()
    second=read()
    ok=first is not None and first==second
    return dict(schema=1,ok=ok,boot_id_supported=first is not None and second is not None,
                boot_id_stable=ok,production_authorization=False)


def main():
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or len(sys.argv)!=1:
        print(json.dumps(dict(schema=1,ok=False,error='native_root_required')))
        return 2
    row=collect()
    print(json.dumps(row,sort_keys=True))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

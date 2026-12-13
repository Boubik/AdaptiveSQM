#!/usr/bin/env python3
"""Native Capsicum worker + complete trusted cycle; only virtual kernel writes."""
import argparse
import json
import os
import platform
import pwd
import subprocess
import tempfile
import time

from virtual_regulation_fixture import Virtual,trace,RATES,FLOORS,CAPS,THRESHOLDS
import worker_runtime


def probe(uid,gid):
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or uid<=0 or gid<=0:
        raise ValueError('Native non-root fixture required')
    results={}
    for outcome in ('gain','rollback','decrease'):
        try:
            with tempfile.TemporaryDirectory(prefix='asqm-cycle-') as tmp:
                virtual=Virtual(tmp)
                started=time.monotonic()
                with worker_runtime.session(uid,gid,32,list(RATES),list(FLOORS),
                                            list(CAPS),THRESHOLDS) as (client,alive):
                    result=trace(virtual,client,alive,outcome)
                result['fixture_elapsed_ms']=round((time.monotonic()-started)*1000,3)
                results[outcome]=result
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            results[outcome]={'match':False}
            break
    return dict(schema=1,ok=len(results)==3 and all(v['match'] for v in results.values()),
                cases=results,note='Native isolated worker, actual disposable journal, virtual counters/RTT/kernel writes only.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    args=parser.parse_args()
    try:
        user=pwd.getpwnam(args.fixture_user)
        if user.pw_shell not in ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false'):
            raise ValueError('Non-login fixture required')
        report=probe(user.pw_uid,user.pw_gid)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        report=dict(schema=1,ok=False,error='fixture_unavailable')
    print(json.dumps(report,sort_keys=True,indent=2))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

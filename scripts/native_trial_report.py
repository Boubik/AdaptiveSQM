#!/usr/bin/env python3
"""One bounded, read-only local report for a manual isolated-runtime trial.

No extra network probes, configuration changes, recovery or service actions.
The last sample is historical evidence only, never current health.
"""
import json
import math
import os
from pathlib import Path
import platform
import re
import stat
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import adaptive_sqm as sqm
import diagnostics

STATE=Path('/var/db/adaptive_sqm')
METADATA=Path('/usr/local/opnsense/scripts/adaptive_sqm/installed.json')


def read(path,limit=16384):
    try:
        row=sqm.bounded_private_json(path,limit)
        return row if type(row) is dict else {}
    except (OSError,ValueError,TypeError,RecursionError,OverflowError):
        return {}


def age(value,now):
    if type(value) in (int,float) and math.isfinite(value) and 0<=now-value<=10**10:
        return round(now-value,1)
    return None


def pair(value):
    if (type(value) is list and len(value)==2 and
            all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=100000 for v in value)):
        return value
    return None


def sample_projection(row,now):
    result={'age_seconds':age(row.get('updated_at'),now)}
    for name in ('limit_mbps','traffic_mbps'):
        result[name]=pair(row.get(name))
    for name in ('samples_total','writes_total','independently_confirmed_gains'):
        v=row.get(name)
        result[name]=v if type(v) is int and 0<=v<=2**53-1 else None
    for name in ('baseline_ready','probe_quorum'):
        v=row.get(name)
        result[name]=v if type(v) is bool else None
    v=row.get('excess_rtt_ms')
    result['excess_rtt_ms']=v if type(v) in (int,float) and math.isfinite(v) and 0<=v<=60000 else None
    return result


def report(state=STATE,metadata=METADATA,now=None):
    now=time.time() if now is None else now
    state=Path(state)
    info=state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('Unsafe state directory')
    installed=read(metadata)
    commit=installed.get('source_commit')
    if type(commit) is not str or not re.fullmatch(r'[a-f0-9]{40}',commit):
        commit=None
    version=installed.get('version')
    if type(version) is not str or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?',version):
        version=None
    health=sqm.runtime_health(state,now)
    status=read(state/'status.json')
    phase=status.get('phase')
    envelope=read(state/'isolated-metrics.json')
    last=envelope.get('metrics')
    sample=None
    if (status.get('runtime')=='isolated' and
            type(status.get('runtime_session')) is str and
            re.fullmatch(r'[a-f0-9]{64}',status['runtime_session']) and
            envelope.get('session')==status['runtime_session'] and
            type(status.get('supervisor_pid')) is int and status['supervisor_pid']>1 and
            envelope.get('supervisor_pid')==status['supervisor_pid'] and
            type(last) is dict and last.get('version')==status.get('version')):
        sample=sample_projection(last,now)
    journal_path=state/'recovery.json'
    recovery={'present':os.path.lexists(journal_path)}
    if recovery['present']:
        journal=read(journal_path,65536)
        allowed=journal.get('allowed')
        recovery.update(initial_mbps=pair(journal.get('initial')),
                        authorized_mbps=pair(allowed[0]) if type(allowed) is list and len(allowed)==1 else None,
                        allowed_count=len(allowed) if type(allowed) is list and 1<=len(allowed)<=2 else None,
                        unconfirmed_increase='unconfirmed_increase' in journal,
                        readable=bool(journal))
    try:
        events=diagnostics.read_events()['events'][-10:]
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError):
        events=None
    return dict(schema=1,installed_version=version,installed_commit=commit,
                health=health,last_reported_phase=phase if phase in ('starting','waiting_wan','running','fault','stopped') else None,
                status_age_seconds=age(status.get('updated_at'),now),
                last_sample=sample,recovery=recovery,events=events,
                note='Read-only. Last sample may be stale; journal presence is normal during active service. No live shaper or reload authorization.')


def main():
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or sys.argv[1:]:
        print(json.dumps(dict(schema=1,error='native_root_report_required')))
        return 2
    try:
        row=report()
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError):
        print(json.dumps(dict(schema=1,error='report_refused')))
        return 2
    print(json.dumps(row,indent=2,sort_keys=True,allow_nan=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

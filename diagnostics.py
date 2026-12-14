#!/usr/bin/env python3
"""Read-only, bounded diagnostics. Do not expose raw logs or configuration."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import adaptive_sqm as sqm

LOG=Path('/var/log/adaptive_sqm/service.jsonl')
MAX_BYTES=512*1024
MAX_EVENTS=200
EVENTS=frozenset(('startup','preflight_ready','supervisor_started','supervisor_finished',
    'supervisor_fatal','waiting_for_shaper','wan_wait_retry','wan_reconnect_wait',
    'wan_suspended','wan_unavailable','probe_quorum_missing','probe_quorum_restored','wan_readiness_restored',
    'baseline_cache','applied','probe_result','decrease_result','external_change','interrupted_probe_resolved',
    'watchdog_timeout','watchdog_recovery_timeout','recovery','restored','restore_failed',
    'active_finished','observe_finished','fatal','sample_error','metrics_error','history_error','availability_error',
    'isolated_runtime_fault','isolated_worker_exit','isolated_configured_reset',
    'isolated_measurement_resync','isolated_worker_ready','isolated_worker_rotation','isolated_baseline',
    'isolated_learned_rates'))
LABEL=re.compile(r'[a-z][a-z0-9_]{0,63}\Z')
STAMP=re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\Z')

def num(x):
    return x if type(x) in (int,float) and math.isfinite(x) else None

def project_event(row):
    if not isinstance(row,dict) or row.get('event') not in EVENTS:
        return None
    ts=row.get('ts')
    if not isinstance(ts,str) or not STAMP.fullmatch(ts):
        return None
    out=dict(ts=ts,event=row['event'])
    for key in ('reason','outcome','direction'):
        value=row.get(key)
        if isinstance(value,str) and LABEL.fullmatch(value):
            out[key]=value
    for key in ('retry_seconds','consecutive','missed_samples','before_mbps','after_mbps','valid_samples','duration_seconds'):
        value=num(row.get(key))
        if value is not None: out[key]=value
    for key in ('limit_mbps','expected_mbps','observed_mbps','initial_mbps'):
        value=row.get(key)
        if isinstance(value,list) and len(value)==2 and all(num(v) is not None for v in value):
            out[key]=value
    if row['event'] in ('isolated_baseline','applied','probe_result') and type(row.get('samples_total')) is int and 0<=row['samples_total']<=sqm.ISOLATED_COUNTER_MAX:
        out['samples_total']=row['samples_total']
    if row['event'] in ('applied','probe_result'):
        traffic=row.get('traffic_mbps')
        if type(traffic) is list and len(traffic)==2 and all(num(v) is not None and 0<=v<=100000 for v in traffic):
            out['traffic_mbps']=traffic
        delay=num(row.get('excess_rtt_ms'))
        if delay is not None and 0<=delay<=60000:
            out['excess_rtt_ms']=delay
        replies=row.get('probe_replies')
        if type(replies) is int and 0<=replies<=3:
            out['probe_replies']=replies
    if row['event']=='isolated_learned_rates':
        hints=row.get('learned_mbps')
        if (type(hints) is list and len(hints)==2 and all(
                v is None or (type(v) in (int,float) and .001<=v<=sqm.TECH_MAX)
                for v in hints)):
            out['learned_mbps']=hints
    if row['event']=='isolated_worker_exit' and type(row.get('exit_status')) is int and -128<=row['exit_status']<=255:
        out['exit_status']=row['exit_status']
    if row['event']=='isolated_runtime_fault' and row.get('module') in ('supervised_entry','supervised_runtime','native_backend','session_lifecycle','regulation_cycle','trusted_measurements','broker_policy','broker_evidence','gain_guard','worker_runtime','controller_client','controller_bridge','controller_channel','isolated_telemetry','identity_system','launch_identity','adaptive_sqm','upgrade','install_guard','broker_ipc','management','service_identity'):
        out['module']=row['module']
    if type(row.get('accepted')) is bool: out['accepted']=row['accepted']
    if type(row.get('mixed_load')) is bool: out['mixed_load']=row['mixed_load']
    return out

def read_events(path=LOG):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022 or info.st_nlink!=1:
            raise ValueError('Unsafe log file')
        offset=max(0,info.st_size-MAX_BYTES)
        stream.seek(offset)
        data=stream.read(MAX_BYTES)
    lines=data.splitlines(keepends=True)
    if offset: lines=lines[1:]
    rows=[]
    for line in lines:
        if not line.endswith(b'\n') or len(line)>16384: continue
        try:
            item=project_event(json.loads(line))
            if item is not None: rows.append(item)
        except (ValueError,TypeError,OverflowError): continue
    return dict(schema=1,available=True,tail_bytes=len(data),tail_truncated=offset>0,
                events=rows[-MAX_EVENTS:])

def check(name):
    if name not in ('doctor','setup'): raise ValueError('Unknown diagnostic')
    p=subprocess.run(['/usr/sbin/service','adaptive_sqm','one'+name],capture_output=True,text=True,timeout=25)
    if len(p.stdout)>262144: raise ValueError('Unexpected diagnostic output')
    row=json.loads(p.stdout)
    if not isinstance(row,dict): raise ValueError('Invalid diagnostic output')
    if name=='doctor':
        checks=row.get('checks',{})
        result={key: checks.get(key,{}).get('ok') is True for key in ('interface','route','shaper','counters','bounds')}
        return dict(schema=1,available=True,ok=p.returncode==0 and row.get('ok') is True,checks=result,
                    recovery_journal_present=row.get('recovery_journal_present') is True)
    return dict(schema=1,available=True,ready=p.returncode==0 and row.get('ready') is True,
                state=row.get('state') if row.get('state') in ('ready','review_required','setup_required','unavailable') else 'unknown',
                proposed_action=row.get('proposed_action') if row.get('proposed_action') in ('reuse_existing_pair','create_dedicated_pair') else None)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=('events','doctor','setup'))
    a=p.parse_args()
    try:
        result=read_events() if a.action=='events' else check(a.action)
    except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
        result=dict(schema=1,available=False)
    print(json.dumps(result,allow_nan=False))
    return 0

if __name__=='__main__':
    raise SystemExit(main())

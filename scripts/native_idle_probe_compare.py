#!/usr/bin/env python3
"""Compare separately measured stopped idle trials, offline and read-only."""
import argparse
import json
import math
from pathlib import Path
from native_observation_suite import unique,invalid_constant

MAX_BYTES=65536
COMMANDS=('route','ifconfig','netstat','ping','ipfw')


def number(v,lo,hi):
    return type(v) in (int,float) and lo<=v<=hi and math.isfinite(v)


def project(row,mode):
    if (type(row) is not dict or type(row.get('schema')) is not int or row['schema']!=1 or
            row.get('ok') is not True or row.get('production_authorization') is not False or
            row.get('native_backend_active') is not False or row.get('mode')!=mode):
        raise ValueError('Invalid stopped idle report')
    n=row.get('cycles')
    period=row.get('idle_seconds')
    if type(n) is not int or not 30<=n<=120 or type(period) is not int or not 2<=period<=5:
        raise ValueError('Invalid idle trial budget')
    fields=('active_rounds','skipped_idle_cycles','idle_cycles','nonidle_cycles',
            'current_quorum_rounds','counter_reads','icmp_requests_planned',
            'always_probe_requests_reference','saved_planned_requests','active_start_deadline_misses')
    if any(type(row.get(k)) is not int or not 0<=row[k]<=3*n+1 for k in fields):
        raise ValueError('Invalid idle counters')
    a,s,idle,loaded,quorum,reads,planned,reference,saved,misses=(row[k] for k in fields)
    if (not 1<=a<=n or a+s!=n or idle+loaded!=n or s>idle or quorum!=a or
            reads!=n+1 or planned!=3*a or reference!=3*n or saved!=3*s or misses>=a or
            type(row.get('baseline_ready')) is not bool or s and not row['baseline_ready'] or
            mode=='always_probe' and s):
        raise ValueError('Inconsistent idle accounting')
    for key in ('max_active_start_gap_seconds','max_active_completion_gap_seconds'):
        if not number(row.get(key),0,310):
            raise ValueError('Invalid probe timing')
    # A recorded deadline miss is compatible with a completed experiment,
    # but not with a claim that the configured start deadline was met.
    if misses==0 and row['max_active_start_gap_seconds']>period:
        raise ValueError('Inconsistent deadline accounting')
    if misses and row['max_active_start_gap_seconds']<period:
        raise ValueError('Inconsistent deadline accounting')
    if not number(row.get('max_collection_ms'),0,2000):
        raise ValueError('Invalid collection duration')
    for key in ('traffic_mean_mbps','traffic_peak_mbps'):
        values=row.get(key)
        if type(values) is not list or len(values)!=2 or not all(number(v,0,100000) for v in values):
            raise ValueError('Invalid traffic summary')
    if any(a>b for a,b in zip(row['traffic_mean_mbps'],row['traffic_peak_mbps'])):
        raise ValueError('Invalid traffic peak')
    elapsed,cpu=row.get('elapsed_seconds'),row.get('combined_cpu_seconds')
    if not number(elapsed,n-.5,n+10) or not number(cpu,0,10000):
        raise ValueError('Invalid measurement duration')
    commands=row.get('external_commands')
    if (type(commands) is not dict or set(commands)!=set(COMMANDS) or
            any(type(v) is not int or not 0<=v<=2**31-1 for v in commands.values())):
        raise ValueError('Invalid command counts')
    return dict(cycles=n,idle_seconds=period,idle_cycles=idle,active_rounds=a,
        skipped_idle_cycles=s,baseline_ready=row['baseline_ready'],
        traffic_mean_mbps=row['traffic_mean_mbps'],traffic_peak_mbps=row['traffic_peak_mbps'],
        elapsed_seconds=elapsed,cpu_ms_per_cycle=round(cpu*1000/n,3),
        commands_per_cycle=round(sum(commands.values())/n,3),
        icmp_requests_planned=planned,active_start_deadline_misses=misses,
        max_active_start_gap_seconds=row['max_active_start_gap_seconds'],
        max_active_completion_gap_seconds=row['max_active_completion_gap_seconds'])


def compare(reference,adaptive):
    base=project(reference,'always_probe')
    other=project(adaptive,'idle_adaptive')
    reasons=[]
    if any(base[k]!=other[k] for k in ('cycles','idle_seconds')):
        reasons.append('settings')
    if not base['baseline_ready'] or not other['baseline_ready']:
        reasons.append('calibration')
    if abs(base['idle_cycles']-other['idle_cycles'])>2:
        reasons.append('idle_mix')
    for key in ('traffic_mean_mbps','traffic_peak_mbps'):
        if any(abs(a-b)>max(.5,.10*max(a,b)) for a,b in zip(base[key],other[key])):
            reasons.append(key)
    if abs(base['elapsed_seconds']-other['elapsed_seconds'])>.10*max(base['elapsed_seconds'],other['elapsed_seconds']):
        reasons.append('duration')
    if base['active_start_deadline_misses'] or other['active_start_deadline_misses']:
        reasons.append('deadline_miss')
    result=dict(schema=1,ok=True,production_authorization=False,matched_load_proven=False,
        comparable=not reasons,differences=reasons,reference=base,adaptive=other,
        note='Sequential stopped measurements; similar aggregate load is screening only. No fault coverage or production equivalence proof. Planned ICMP counts are not packet captures.')
    if not reasons:
        for key,label in (('cpu_ms_per_cycle','cpu_reduction_percent'),
                          ('commands_per_cycle','command_reduction_percent'),
                          ('icmp_requests_planned','planned_request_reduction_percent')):
            result[label]=round(100*(1-other[key]/base[key]),2) if base[key]>0 else None
    return result


def read(path):
    with path.open('rb') as stream:
        data=stream.read(MAX_BYTES+1)
    if not 1<=len(data)<=MAX_BYTES:
        raise ValueError('Invalid report length')
    row=json.loads(data,object_pairs_hook=unique,parse_constant=invalid_constant)
    json.dumps(row,allow_nan=False)
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference',type=Path)
    parser.add_argument('adaptive',type=Path)
    args=parser.parse_args()
    try:
        row=compare(read(args.reference),read(args.adaptive))
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        print(json.dumps(dict(schema=1,ok=False,error='idle_comparison_refused')))
        return 2
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

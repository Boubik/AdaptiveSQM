#!/usr/bin/env python3
"""Offline comparison of sanitized stopped-profile reports.

No live measurement, network traffic, state access or deployment action.
Similar sample summaries are a screening condition, not matched-load proof.
"""
import json
import sys
import argparse
from pathlib import Path
from native_observation_suite import profile_projection,PROFILE_FLAGS,unique,invalid_constant

MAX_BYTES=256*1024
BASELINE='guarded_cli'
CANDIDATES=('guarded_echo','guarded_counter','guarded_counter_full',
            'guarded_native','guarded_native_strict','guarded_native_scope')


def compare_profiles(stages):
    if type(stages) is not list or len(stages)>64:
        raise ValueError('Invalid profile stage list')
    profiles={}
    for stage in stages:
        if type(stage) is not dict or type(stage.get('stage')) is not str:
            raise ValueError('Invalid stage')
        name=stage['stage']
        if name not in PROFILE_FLAGS:
            continue
        if name in profiles:
            raise ValueError('Duplicate profile stage')
        profiles[name]=None
        if stage.get('ok') is not True:
            continue
        raw=stage.get('collector_profile')
        if type(raw) is not dict or stage.get('samples')!=20 or type(stage.get('samples')) is not int:
            continue
        # The suite's projection intentionally omits the redundant mode.
        row=profile_projection(dict(raw,measurement_mode=name),name,20)
        if row is not None:
            profiles[name]=row
    base=profiles.get(BASELINE)
    result=[]
    for name in CANDIDATES:
        other=profiles.get(name)
        if base is None or other is None:
            result.append(dict(profile=name,comparable=False,reason='missing_or_failed_profile'))
            continue
        reasons=[]
        for key in ('traffic_mean_mbps','traffic_peak_mbps'):
            # Both directions must be similar. Small idle traffic differences
            # below 0.5 Mbit/s are not grounds for claiming a load mismatch.
            if any(abs(a-b)>max(.5,.10*max(a,b)) for a,b in zip(base[key],other[key])):
                reasons.append(key)
        if any(abs(base['observations'][k]-other['observations'][k])>2
               for k in ('full','idle','low_demand')):
            reasons.append('observation_mix')
        elapsed_a=base['measurement_elapsed_seconds']
        elapsed_b=other['measurement_elapsed_seconds']
        if abs(elapsed_a-elapsed_b)>.10*max(elapsed_a,elapsed_b):
            reasons.append('duration')
        item=dict(profile=name,comparable=not reasons,
                  reason='similar_summary_only' if not reasons else 'different_workload',
                  differences=reasons,baseline_cpu_ms_per_sample=base['cpu_ms_per_sample'],
                  candidate_cpu_ms_per_sample=other['cpu_ms_per_sample'],
                  baseline_commands_per_sample=base['commands_per_sample'],
                  candidate_commands_per_sample=other['commands_per_sample'])
        if not reasons:
            cpu=base['cpu_ms_per_sample']
            calls=base['commands_per_sample']
            item['cpu_reduction_percent']=round(100*(1-other['cpu_ms_per_sample']/cpu),2) if cpu>0 else None
            item['command_reduction_percent']=round(100*(1-other['commands_per_sample']/calls),2) if calls>0 else None
        result.append(item)
    return dict(schema=1,production_authorization=False,matched_load_proven=False,
                baseline=BASELINE,comparisons=result,
                note='Sequential 20-sample profiles. Similar means, peaks, observation mix and duration are only screening criteria; no controlled or paired workload proof.')


def from_report(row):
    if (type(row) is not dict or type(row.get('schema')) is not int or row['schema']!=1 or
            row.get('production_authorization') is not False or
            row.get('core_ok') is not True or row.get('experimental_ok') is not True or
            row.get('ok') is not True or row.get('service_mode')!='stopped' or
            type(row.get('integrity')) is not dict or row['integrity'].get('unchanged') is not True):
        raise ValueError('Invalid acceptance report')
    if 'experimental_stages' in row:
        stages=row['experimental_stages']
    else:
        shadows=row.get('native_shadows')
        if type(shadows) is not dict:
            raise ValueError('Missing experimental stages')
        stages=shadows.get('stages')
    return compare_profiles(stages)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path,help='Saved successful stopped development acceptance JSON report')
    args=parser.parse_args()
    try:
        with args.report.open('rb') as stream:
            data=stream.read(MAX_BYTES+1)
        if not 1<=len(data)<=MAX_BYTES:
            raise ValueError('Invalid report length')
        row=json.loads(data,object_pairs_hook=unique,parse_constant=invalid_constant)
        json.dumps(row,allow_nan=False)
        result=from_report(row)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        print(json.dumps(dict(schema=1,ok=False,error='profile_report_refused')))
        return 2
    print(json.dumps(result,sort_keys=True,allow_nan=False))
    return 0


if __name__=='__main__':
    sys.exit(main())

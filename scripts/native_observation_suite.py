#!/usr/bin/env python3
"""Run fixed, independent stopped-service shadows; never activate a backend."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
STAGES=(
    ('counters','native_counter_shadow.py',20),
    ('route','native_route_shadow.py',5),
    ('addresses','native_address_shadow.py',5),
    ('bandwidth','native_bandwidth_shadow.py',5),
    ('topology','native_topology_shadow.py',5),
    ('fq_codel','native_fq_shadow.py',5),
    ('rules','native_rule_shadow.py',5),
    ('queues','native_queue_shadow.py',5),
    ('combined','native_combined_shadow.py',5),
    ('original_probe','native_api_shadow.py',5),
)
LATENCY_STAGES=(('echo','native_echo_shadow.py',10),('passive','native_passive_shadow.py',40))
COMPATIBILITY_STAGES=tuple(stage for stage in STAGES if stage[0] in
    ('counters','route','addresses','rules','combined'))+LATENCY_STAGES[:1]
PROFILE_FLAGS={'guarded_cli':'--guarded-cli-poll','guarded_counter':'--native-counter-poll',
               'guarded_echo':'--native-echo-poll','guarded_counter_full':'--native-counter-full-poll',
               'guarded_native':'--native-poll'}
PROFILE_STAGES=tuple((mode,'native_trusted_measurements.py',20) for mode in PROFILE_FLAGS)
PASSIVE_COMPARISON={
    'passive_timer_250':(250,False),'passive_event_250':(250,True),
    'passive_timer_500':(500,False),'passive_event_500':(500,True)}
PASSIVE_COMPARISON_STAGES=tuple((name,'native_passive_shadow.py',20)
                                for name in PASSIVE_COMPARISON)
PASSIVE_STAGES=('passive',)+tuple(PASSIVE_COMPARISON)
COUNTER_OWNER_STAGES=(('counter_owner','native_counter_shadow.py',20),)
COUNTER_OWNER_EPOCHS=4
COUNTER_PROFILES=('guarded_counter','guarded_counter_full','guarded_native')
ECHO_PROFILES=('guarded_echo','guarded_native')
ENV={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'}


def unique(items):
    result={}
    for key,value in items:
        if key in result:
            raise ValueError('Duplicate report field')
        result[key]=value
    return result


def invalid_constant(value):
    raise ValueError('Non-finite report field')


def echo_target_projection(row,count):
    """Fixed slot numbers only; validate accounting against global totals."""
    targets=row.get('target_comparison')
    if type(targets) is not list or len(targets)!=3:
        return None
    keys=('paired','native_only','cli_only','neither')
    projected=[]
    for slot,item in enumerate(targets,1):
        if (type(item) is not dict or set(item)!=set(keys)|{'slot','median_difference_ms','max_difference_ms'} or
                type(item['slot']) is not int or item['slot']!=slot or
                any(type(item[k]) is not int or not 0<=item[k]<=count for k in keys) or
                sum(item[k] for k in keys)!=count):
            return None
        lo,hi=item['median_difference_ms'],item['max_difference_ms']
        if item['paired']:
            if any(type(v) not in (int,float) or not 0<=v<=60000 for v in (lo,hi)) or lo>hi:
                return None
        elif lo is not None or hi is not None:
            return None
        projected.append(dict(item))
    paired=sum(v['paired'] for v in projected)
    expected=dict(paired_replies=paired,
        native_replies=paired+sum(v['native_only'] for v in projected),
        cli_replies=paired+sum(v['cli_only'] for v in projected))
    if any(type(row.get(k)) is not int or row[k]!=v for k,v in expected.items()):
        return None
    return projected


def passive_cost_projection(row,count):
    cadence=row.get('cadence')
    commands=row.get('collection_commands')
    guards=row.get('collection_guard_calls')
    keys=('period_ms','reference_stride','empty_header_windows','cycles_over_period',
          'median_start_gap_ms','max_start_gap_ms','cpu_percent_of_one_core')
    if (type(cadence) is not dict or set(cadence)!=set(keys) or
            type(cadence['period_ms']) is not int or cadence['period_ms'] not in (250,500) or
            type(cadence['reference_stride']) is not int or
            cadence['reference_stride']!=1000//cadence['period_ms'] or
            any(type(cadence[k]) is not int or not 0<=cadence[k]<=count
                for k in ('empty_header_windows','cycles_over_period')) or
            type(guards) is not int or not 2*count<=guards<=10000 or
            type(commands) is not dict or set(commands)-{'route','ifconfig','netstat','ping','ipfw'} or
            any(type(v) is not int or not 1<=v<=100000 for v in commands.values())):
        return None
    gaps=(cadence['median_start_gap_ms'],cadence['max_start_gap_ms'])
    if (count==1 and gaps!=(None,None)) or (count>1 and (
            any(type(v) not in (int,float) or not 0<=v<=60000 for v in gaps) or gaps[0]>gaps[1])):
        return None
    cpu=cadence['cpu_percent_of_one_core']
    if cpu is not None and (type(cpu) not in (int,float) or not 0<=cpu<=100000):
        return None
    if commands.get('ping',0)!=row.get('reference_echo_requests',0):
        return None
    return dict(cadence=cadence,collection_commands=commands,collection_guard_calls=guards)


def passive_comparison_projection(row,name,count):
    """Fixed no-reference sandbox profiles; never infer matched traffic."""
    period,event=PASSIVE_COMPARISON[name]
    cost=passive_cost_projection(row,count)
    coverage=passive_coverage_projection(row,count)
    if (cost is None or coverage is None or cost['cadence']['period_ms']!=period or
            row.get('sandboxed') is not True or row.get('final_scope_verified') is not True or
            any(k in row for k in ('reference_rounds','reference_echo_requests',
                'reference_quorum_rounds','paired_fresh_windows','reference_exclusions',
                'paired_changes')) or cost['collection_commands'].get('ping',0)):
        return None
    checks=row.get('collection_scope_checks')
    total=row.get('native_scope_checks')
    parity=row.get('collection_scope_parity_checks')
    if (type(checks) is not int or checks!=cost['collection_guard_calls'] or
            type(total) is not int or not checks<=total<=10000 or
            type(parity) is not int or not 0<=parity<=checks or
            # At most nine unchecked calls before the next count bracket.
            parity<checks//10):
        return None
    elapsed=row.get('elapsed_seconds')
    if type(elapsed) not in (int,float) or not 0<elapsed<=60:
        return None
    out=dict(period_ms=period,event_driven=event,elapsed_seconds=elapsed,
        collection_scope_checks=checks,native_scope_checks=total,
        collection_scope_parity_checks=parity,final_scope_verified=True)
    if event:
        wait=row.get('event_wait')
        if (type(wait) is not dict or set(wait)!={'timeout_ms','min_pause_ms','ready_wakes',
                'timeout_wakes','phase_timing'} or type(wait['timeout_ms']) is not int or
                wait['timeout_ms']!=period or type(wait['min_pause_ms']) is not int or
                wait['min_pause_ms']!=100 or any(type(wait[k]) is not int or
                not 0<=wait[k]<=count for k in ('ready_wakes','timeout_wakes')) or
                wait['ready_wakes']+wait['timeout_wakes']!=count):
            return None
        timing=wait['phase_timing']
        if (type(timing) is not dict or set(timing)!={'readiness','lease_acquire','guarded_drain'} or
                any(type(v) is not dict or set(v)!={'median_ms','max_ms'} or
                    any(type(x) not in (int,float) or not 0<=x<=60000 for x in v.values()) or
                    v['median_ms']>v['max_ms'] for v in timing.values())):
            return None
        out['event_wait']=wait
    elif 'event_wait' in row:
        return None
    return out


def passive_coverage_projection(row,count):
    """Reconcile overlapping-window coverage, never export raw RTT series."""
    coverage=row.get('coverage_breakdown')
    keys=('empty','stale_only','sparse','aged','fresh')
    if (type(coverage) is not dict or set(coverage)!=set(keys) or
            any(type(v) is not int or not 0<=v<=count for v in coverage.values()) or
            sum(coverage.values())!=count):
        return None
    expected=dict(windows_with_rtt=count-coverage['empty'],
                  windows_with_recent_rtt=coverage['sparse']+coverage['aged']+coverage['fresh'],
                  stale_only_windows=coverage['stale_only'],
                  windows_with_fresh_coverage=coverage['fresh'])
    if any(type(row.get(k)) is not int or row[k]!=v for k,v in expected.items()):
        return None
    percent=row.get('fresh_coverage_percent')
    if type(percent) not in (int,float) or percent!=round(100*coverage['fresh']/count,2):
        return None
    summary=row.get('fresh_rtt_summary')
    fields=('median_of_medians_ms','median_of_p90_ms','median_p90_spread_ms')
    if type(summary) is not dict or set(summary)!=set(fields):
        return None
    if coverage['fresh']:
        if (any(type(summary[k]) not in (int,float) or not 0<=summary[k]<=2000 for k in fields) or
                summary[fields[0]]>summary[fields[1]]):
            return None
    elif any(v is not None for v in summary.values()):
        return None
    return dict(coverage_breakdown=coverage,fresh_rtt_summary=summary)


def echo_pair_projection(row,count):
    """Quorum confusion matrix and sequential timing, no raw samples."""
    q=row.get('quorum_comparison')
    t=row.get('pair_timing')
    if (type(q) is not dict or set(q)!={'both','native_only','cli_only','neither'} or
            any(type(v) is not int or not 0<=v<=count for v in q.values()) or sum(q.values())!=count):
        return None
    expected=dict(native_quorum_samples=q['both']+q['native_only'],
                  cli_quorum_samples=q['both']+q['cli_only'],
                  matching_quorum_samples=q['both']+q['neither'])
    if any(type(row.get(k)) is not int or row[k]!=v for k,v in expected.items()):
        return None
    keys=('median_gap_ms','max_gap_ms','median_span_ms','max_span_ms')
    if (type(t) is not dict or set(t)!=set(keys)|{'pairs'} or
            type(t['pairs']) is not int or t['pairs']!=count or
            any(type(t[k]) not in (int,float) or not 0<=t[k]<=30000 for k in keys) or
            t['median_gap_ms']>t['max_gap_ms'] or t['median_span_ms']>t['max_span_ms'] or
            t['median_gap_ms']>t['median_span_ms'] or t['max_gap_ms']>t['max_span_ms']):
        return None
    return dict(quorum_comparison=q,pair_timing=t)


def profile_projection(row,name,count):
    """Bounded benchmark fields, never grant native runtime authority."""
    keys=('native_counter_reads_including_final','counter_cli_parity_checks','probe_rounds')
    if (name not in PROFILE_FLAGS or row.get('measurement_mode')!=name or
            any(type(row.get(k)) is not int or not 0<=row[k]<=100 for k in keys) or
            row['probe_rounds']!=count):
        return None
    reads,checks=(row[k] for k in keys[:2])
    if ((name in COUNTER_PROFILES and not count+2<=reads<=2*count+2) or
            (name in COUNTER_PROFILES and not 2<=checks<=reads) or
            (name not in COUNTER_PROFILES and (reads or checks))):
        return None
    out={k:row[k] for k in keys}
    for key in ('measurement_combined_cpu_ms','measurement_elapsed_seconds'):
        v=row.get(key)
        if type(v) not in (int,float) or not 0<=v<=360000:
            return None
        out[key]=v
    if not 1<=out['measurement_elapsed_seconds']<=90:
        return None
    commands=row.get('measurement_commands')
    if (type(commands) is not dict or set(commands)-{'route','ifconfig','netstat','ping','ipfw'} or
            any(type(v) is not int or not 0<=v<=100000 for v in commands.values())):
        return None
    if name in ECHO_PROFILES and commands.get('ping',0)!=0:
        return None
    if name not in ECHO_PROFILES and commands.get('ping',0)!=3*count:
        return None
    out['measurement_commands']=commands
    for key in ('traffic_mean_mbps','traffic_peak_mbps'):
        values=row.get(key)
        if (type(values) is not list or len(values)!=2 or
                any(type(v) not in (int,float) or not 0<=v<=100000 for v in values)):
            return None
        out[key]=values
    if any(a>b for a,b in zip(out['traffic_mean_mbps'],out['traffic_peak_mbps'])):
        return None
    observations=row.get('observations')
    if (type(observations) is not dict or set(observations)!={'full','idle','low_demand'} or
            any(type(v) is not int or not 0<=v<=count for v in observations.values()) or
            sum(observations.values())!=count):
        return None
    out['observations']=observations
    if name in COUNTER_PROFILES:
        coverage=row.get('counter_endpoint_coverage')
        if (type(coverage) is not dict or set(coverage)!=set(observations)):
            return None
        for kind,counts in coverage.items():
            if (type(counts) is not dict or set(counts)!={'both','previous_only','current_only','neither'} or
                    any(type(v) is not int or not 0<=v<=count for v in counts.values()) or
                    sum(counts.values())!=observations[kind]):
                return None
        # A verified endpoint contributes to at most two adjacent intervals.
        if sum(2*c['both']+c['previous_only']+c['current_only'] for c in coverage.values())>2*(checks-1):
            return None
        if name=='guarded_counter_full' and (coverage['full']['neither'] or coverage['full']['previous_only']):
            return None
        out['counter_endpoint_coverage']=coverage
    elif 'counter_endpoint_coverage' in row:
        return None
    return out


def counter_owner_projection(row,count):
    expected=dict(epochs=COUNTER_OWNER_EPOCHS,native_reads=count,cli_parity_checks=count,
                  cli_counter_reads=2*count,library_contexts=1)
    if any(type(row.get(k)) is not int or row[k]!=v for k,v in expected.items()):
        return None
    wall=row.get('bracket_wall')
    if (type(wall) is not dict or set(wall)!={'median_ms','max_ms'} or
            any(type(v) not in (int,float) or not 0<=v<=10000 for v in wall.values()) or
            wall['median_ms']>wall['max_ms']):
        return None
    return dict(expected,bracket_wall=wall)


def run(*,include_latency=False,guard=None,continue_on_failure=False,sandbox_user=None,
        include_profiles=False,include_passive_comparison=False,include_counter_owner=False,compatibility=False):
    if type(compatibility) is not bool or (compatibility and (guard is None or
            include_latency or include_profiles or include_passive_comparison or
            include_counter_owner or continue_on_failure or sandbox_user is not None)):
        raise ValueError('Compatibility requires an independent stopped guard')
    if type(include_counter_owner) is not bool or (include_counter_owner and guard is None):
        raise ValueError('Counter ownership shadow requires stopped-state guard')
    if (type(include_passive_comparison) is not bool or
            (include_passive_comparison and (guard is None or sandbox_user is None or not include_latency))):
        raise ValueError('Passive comparison requires explicit guarded sandbox policy')
    if (type(include_profiles) is not bool or (include_profiles and guard is None) or
            type(include_latency) is not bool or type(continue_on_failure) is not bool) or (
            guard is not None and not callable(guard)) or (continue_on_failure and guard is None) or (
            sandbox_user is not None and (not include_latency or type(sandbox_user) is not str or
                                         not sandbox_user or len(sandbox_user)>64 or sandbox_user.startswith('-'))):
        raise ValueError('Invalid observation suite policy')
    results=[]
    report=dict(schema=1,ok=False,production_authorization=False,
                native_backend_active=False,stages=results,
                note='Independent stopped-service checks; not a continuous lease or production authorization.')
    stages=(STAGES+(LATENCY_STAGES if include_latency else ())+
            (PROFILE_STAGES if include_profiles else ())+
            (PASSIVE_COMPARISON_STAGES if include_passive_comparison else ())+
            (COUNTER_OWNER_STAGES if include_counter_owner else ()))
    if compatibility:
        stages=COMPATIBILITY_STAGES
    for name,script,count in stages:
        # A failed experimental decoder need not prevent the next independent
        # experiment, but changed stopped state always does.
        if guard is not None and guard() is not True:
            results.append(dict(stage=name,ok=False,error='stopped_state_changed'))
            return report
        started=time.monotonic()
        item=dict(stage=name,ok=False)
        results.append(item)
        try:
            argv=[sys.executable,'-E','-s','-B',str(ROOT/'scripts'/script),'--samples',str(count)]
            if compatibility and name=='combined':
                argv.extend(('--burst','5'))
            if name in PROFILE_FLAGS:
                argv=argv[:-2]+[PROFILE_FLAGS[name]]
            if name=='echo' and sandbox_user is not None:
                argv.append('--idle-cadence')
            if name=='passive':
                argv.append('--compare-active')
                if sandbox_user is not None:
                    argv.append('--sandbox-user='+sandbox_user)
            if name in PASSIVE_COMPARISON:
                period,event=PASSIVE_COMPARISON[name]
                argv.extend(('--sandbox-user='+sandbox_user,'--native-scope-guard','--period-ms',str(period)))
                if event:
                    argv.append('--event-driven')
            if name=='counter_owner':
                argv.extend(('--owner-epochs',str(COUNTER_OWNER_EPOCHS)))
            proc=subprocess.run(argv,cwd=ROOT,env=ENV,stdin=subprocess.DEVNULL,
                capture_output=True,timeout=180,close_fds=True)
            if not 1<=len(proc.stdout)<=16384:
                raise ValueError('Invalid report length')
            row=json.loads(proc.stdout,object_pairs_hook=unique,parse_constant=invalid_constant)
            # Overflowed numeric literals are not handled by parse_constant.
            # Reject the entire report before projecting any success fields.
            json.dumps(row,allow_nan=False)
            if (type(row) is not dict or type(row.get('schema')) is not int or row['schema']!=1 or
                    type(row.get('ok')) is not bool or row.get('production_authorization') is not False or
                    row.get('native_backend_active') is not False):
                raise ValueError('Invalid report schema')
            # Child output is produced by these exact fixed scripts. Still
            # expose only expected stage/failure labels and numeric metrics.
            item['ok']=(proc.returncode==0 and row['ok'] is True and
                        type(row.get('samples')) is int and row['samples']==count)
            if compatibility and item['ok']:
                if name in ('rules','combined'):
                    item['ok']=row.get('selected_queue_semantics') is True
                if name=='combined':
                    item['ok']=(item['ok'] and row.get('fast_pair_only') is True and
                                type(row.get('native_samples')) is int and row['native_samples']==count*5)
                if name=='echo':
                    item['ok']=(echo_pair_projection(row,count) is not None and
                                echo_target_projection(row,count) is not None and
                                row['quorum_comparison']['both']==count)
                if not item['ok']:
                    item['error']='compatibility_not_verified'
            if name in PASSIVE_STAGES and sandbox_user is not None:
                item['sandboxed']=row.get('sandboxed') is True
                item['ok']=item['ok'] and item['sandboxed']
            if name=='counter_owner':
                owner=counter_owner_projection(row,count)
                item['ok']=item['ok'] and owner is not None
                if item['ok']:
                    item['counter_owner']=owner
            if name in PROFILE_FLAGS:
                profile=profile_projection(row,name,count)
                item['ok']=item['ok'] and profile is not None
                if profile is not None:
                    item['collector_profile']=profile
            for key in ('samples','address_count','bandwidth_bits','maximum_rounding_bps',
                        'lookups_per_sample','subprocesses_per_native_lookup','subprocesses_per_native_read',
                        'dummynet_inventory_dumps_per_batch',
                        'counter_mean_ms','cli_counter_mean_ms','bandwidth_mean_ms',
                        'native_replies','cli_replies','native_quorum_samples','cli_quorum_samples',
                        'matching_quorum_samples','paired_replies','median_absolute_rtt_difference_ms',
                        'max_absolute_rtt_difference_ms','accepted_headers','windows_with_rtt',
                        'windows_with_fresh_coverage','last_window_median_ms','cpu_seconds',
                        'median_collect_wall_ms','max_collect_wall_ms','reference_rounds',
                        'reference_quorum_rounds','paired_fresh_windows','reference_quorum_without_fresh_pair',
                        'reference_echo_requests','median_absolute_reference_difference_ms',
                        'windows_with_recent_rtt','stale_only_windows','fresh_coverage_percent',
                        'median_absolute_recent_reference_difference_ms','reference_fresh_pair_percent'):
                value=row.get(key)
                if type(value) in (int,float) and 0<=value<=10**12:
                    item[key]=value
            for key in ('native','cli','native_batch','cli_batch','full_cli_snapshot'):
                value=row.get(key)
                if type(value) is dict and set(value)=={'median_ms','max_ms'} and all(
                        type(v) in (int,float) and 0<=v<=10**9 for v in value.values()):
                    item[key]=value
            if name in PASSIVE_STAGES:
                if row.get('datalink') in ('raw','null'):
                    item['datalink']=row['datalink']
                else:
                    item['ok']=False
            if name in PASSIVE_STAGES and (sandbox_user is not None or 'cadence' in row):
                cost=passive_cost_projection(row,count)
                item['ok']=item['ok'] and cost is not None and cost['cadence']['period_ms']==PASSIVE_COMPARISON.get(name,(250,False))[0]
                if cost is not None:
                    item.update(cost)
            if name in PASSIVE_STAGES and (sandbox_user is not None or 'coverage_breakdown' in row or 'fresh_rtt_summary' in row):
                coverage=passive_coverage_projection(row,count)
                item['ok']=item['ok'] and coverage is not None
                if coverage is not None:
                    item.update(coverage)
            if name in PASSIVE_COMPARISON:
                comparison=passive_comparison_projection(row,name,count)
                item['ok']=item['ok'] and comparison is not None
                if comparison is not None:
                    item['passive_comparison']=comparison
            if name=='passive' and (sandbox_user is not None or 'reference_exclusions' in row):
                exclusions=row.get('reference_exclusions')
                keys=('no_quorum','insufficient_freshness','reference_too_slow','capture_too_late')
                counters=('reference_rounds','reference_quorum_rounds','paired_fresh_windows',
                          'reference_quorum_without_fresh_pair')
                valid=(type(exclusions) is dict and set(exclusions)==set(keys) and
                    all(type(exclusions[k]) is int and 0<=exclusions[k]<=count for k in keys) and
                    all(type(row.get(k)) is int and 0<=row[k]<=count for k in counters) and
                    row['reference_rounds']==(count+3)//4 and
                    exclusions['no_quorum']==row['reference_rounds']-row['reference_quorum_rounds'] and
                    sum(exclusions[k] for k in keys[1:])==row['reference_quorum_without_fresh_pair'] and
                    row['paired_fresh_windows']+row['reference_quorum_without_fresh_pair']==row['reference_quorum_rounds'])
                item['ok']=item['ok'] and valid
                if valid:
                    item['reference_exclusions']=exclusions
            changes=row.get('paired_changes')
            if name=='passive' and type(changes) is dict:
                keys=('pairs','overlapping_pairs','discontinuities','disjoint_changes',
                      'active_rises','passive_rises','both_rises','active_only_rises','passive_only_rises')
                error=changes.get('median_absolute_change_difference_ms')
                if (set(changes)==set(keys)|{'median_absolute_change_difference_ms'} and
                        all(type(changes[k]) is int and 0<=changes[k]<=60 for k in keys) and
                        changes['disjoint_changes']+changes['overlapping_pairs']<=changes['pairs'] and
                        changes['active_rises']==changes['both_rises']+changes['active_only_rises'] and
                        changes['passive_rises']==changes['both_rises']+changes['passive_only_rises'] and
                        changes['both_rises']+changes['active_only_rises']+changes['passive_only_rises']<=changes['disjoint_changes'] and
                        (error is None if not changes['disjoint_changes'] else
                         type(error) in (int,float) and 0<=error<=62000)):
                    item['paired_changes']=changes
            if name=='echo' and (sandbox_user is not None or 'target_comparison' in row):
                targets=echo_target_projection(row,count)
                item['ok']=item['ok'] and targets is not None
                if targets is not None:
                    item['target_comparison']=targets
            if name=='echo' and (sandbox_user is not None or 'quorum_comparison' in row or 'pair_timing' in row):
                pairs=echo_pair_projection(row,count)
                item['ok']=item['ok'] and pairs is not None
                if pairs is not None:
                    item.update(pairs)
            timing=row.get('timing')
            if (name=='echo' and type(timing) is dict and set(timing)=={'native','cli'} and
                    all(type(v) is dict and set(v)=={'median_wall_ms','max_wall_ms','cpu_seconds'} and
                        all(type(x) in (int,float) and 0<=x<=10**9 for x in v.values())
                        for v in timing.values())):
                item['timing']=timing
            if name=='echo' and sandbox_user is not None:
                lab=row.get('idle_cadence')
                keys=('samples','idle_samples','active_cycles','skipped_cycles','quorum_cycles',
                      'nominal_echo_requests','avoided_echo_requests')
                valid=(type(lab) is dict and all(type(lab.get(k)) is int and 0<=lab[k]<=60 for k in keys)
                    and lab['samples']==20 and lab['active_cycles']>=1
                    and lab['active_cycles']+lab['skipped_cycles']==20
                    and lab['skipped_cycles']<=lab['idle_samples']<=20
                    and lab['quorum_cycles']<=lab['active_cycles']
                    and lab['nominal_echo_requests']==3*lab['active_cycles']
                    and lab['avoided_echo_requests']==3*lab['skipped_cycles']
                    and all(type(lab.get(k)) in (int,float) and 0<=lab[k]<=360
                            for k in ('elapsed_seconds','cpu_seconds'))
                    and 0<lab['elapsed_seconds']<=90
                    and type(lab.get('traffic_peak_mbps')) is list and len(lab['traffic_peak_mbps'])==2
                    and all(type(v) in (int,float) and 0<=v<=100000 for v in lab['traffic_peak_mbps']))
                item['ok']=item['ok'] and valid
                if valid:
                    item['idle_cadence']={k:lab[k] for k in keys+(
                        'elapsed_seconds','cpu_seconds','traffic_peak_mbps')}
            if row.get('failed_stage') in ('platform','identity','lease','initial_state','source','compile','load',
                    'observation','decoder_selftest','counter_observation','bandwidth_observation',
                    'capture_open','capture_read','final_state','setup','measurement','scope_setup'):
                item['failed_stage']=row['failed_stage']
            if (name in COUNTER_PROFILES or name=='counter_owner') and not item['ok'] and row.get('counter_failure') in (
                    'cli_before','native_read','native_schema','native_epoch','cli_after','cli_parity'):
                item['counter_failure']=row['counter_failure']
            if (name in ECHO_PROFILES and not item['ok'] and
                    row.get('probe_failure') in ('echo_setup','echo_scope','echo_transport','echo_result')):
                item['probe_failure']=row['probe_failure']
            if name in PROFILE_FLAGS and row.get('measurement_failure') in (
                    'trusted_state','local_settings','native_epoch','projection_benchmark','measurement_epoch'):
                item['measurement_failure']=row['measurement_failure']
            if item.get('failed_stage')=='compile' and row.get('failure_code') in (
                    'compiler_timeout','compiler_unavailable','missing_header','missing_member',
                    'undeclared_identifier','type_mismatch','signedness','unused_declaration',
                    'link_failure','compiler_rejected'):
                item['failure_code']=row['failure_code']
            if name in PASSIVE_STAGES and item.get('failed_stage')=='capture_open' and row.get('failure_code') in (
                    'bpf_scope','bpf_version','bpf_buffer','bpf_attach','bpf_datalink',
                    'bpf_direction','bpf_timestamp','bpf_filter','bpf_rights','bpf_device','bpf_unknown',
                    'bpf_layout_changed','bpf_descriptor_metadata','bpf_reject_filter','bpf_buffer_mode',
                    'bpf_buffer_set','bpf_immediate','bpf_buffer_readback','bpf_interface_changed',
                    'bpf_lock','bpf_ioctl_limit','bpf_cap_limit','bpf_cap_verify',
                    'sandbox_stage','sandbox_reader','sandbox_guard','sandbox_descriptor',
                    'sandbox_spawn','sandbox_ready','sandbox_child_identity','sandbox_child_limits',
                    'sandbox_child_import','sandbox_child_library','sandbox_child_pair',
                    'sandbox_child_capsicum','sandbox_child_rights','sandbox_child_namespace'):
                item['failure_code']=row['failure_code']
            if name in PASSIVE_STAGES and item.get('failed_stage')=='capture_read' and row.get('failure_code') in (
                    'bpf_read_scope','bpf_stats_before','bpf_read_io','bpf_stats_after','bpf_drop','bpf_decode',
                    'bpf_read_unknown','capture_record','capture_drop','capture_batch','capture_timestamp',
                    'capture_budget','capture_drain','capture_merge','capture_internal','capture_wait'):
                item['failure_code']=row['failure_code']
            if name in PASSIVE_STAGES and not item['ok'] and row.get('scope_failure') in (
                    'scope_clock','scope_cli_before','scope_native','scope_changed',
                    'scope_cli_after','scope_parity','scope_deadline'):
                item['scope_failure']=row['scope_failure']
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,subprocess.SubprocessError):
            item.clear()
            item.update(stage=name,ok=False,error='shadow_failed_or_invalid_report')
        item['elapsed_seconds']=round(time.monotonic()-started,3)
        if not item['ok'] and not continue_on_failure:
            return report
    if guard is not None and guard() is not True:
        results.append(dict(stage='final_state',ok=False,error='stopped_state_changed'))
        return report
    return dict(report,ok=all(item['ok'] for item in results))


def compatibility_report(check):
    initial=check()
    key=initial.get('fingerprint') if type(initial) is dict else None
    if (type(key) is not str or len(key)!=64 or any(c not in '0123456789abcdef' for c in key)
            or initial.get('ok') is not True):
        return dict(schema=1,ok=False,production_authorization=False,native_backend_active=False,
                    stages=[],error='stopped_state_not_verified')
    result=run(guard=lambda:check()==initial,compatibility=True)
    result.update(kernel_release=platform.release(),machine=platform.machine())
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    choice=parser.add_mutually_exclusive_group()
    choice.add_argument('--compatibility',action='store_true',help='check stopped native paths before install')
    choice.add_argument('--include-latency',action='store_true',
                        help='also run native echo and passive BPF diagnostics')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD and a clean stopped service')
    if args.compatibility:
        from native_rc5_acceptance import stopped_state
        row=compatibility_report(stopped_state)
    else:
        row=run(include_latency=args.include_latency)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

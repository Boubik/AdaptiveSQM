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
    ('selected_shaper','native_selected_shaper.py',5),
)
LATENCY_STAGES=(('echo','native_echo_shadow.py',10),('passive','native_passive_shadow.py',40))
PROFILE_FLAGS={'guarded_cli':'--guarded-cli-poll','guarded_counter':'--native-counter-poll',
               'guarded_echo':'--native-echo-poll','guarded_counter_full':'--native-counter-full-poll',
               'guarded_native':'--native-poll','guarded_native_strict':'--native-strict-poll',
               'guarded_native_scope':'--native-scope-poll'}
PROFILE_STAGES=tuple((mode,'native_trusted_measurements.py',20) for mode in PROFILE_FLAGS)
COUNTER_PROFILES=('guarded_counter','guarded_counter_full','guarded_native','guarded_native_strict','guarded_native_scope')
ECHO_PROFILES=('guarded_echo','guarded_native','guarded_native_strict','guarded_native_scope')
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
    if (type(count) is not int or not 1<=count<=98 or
            name not in PROFILE_FLAGS or row.get('measurement_mode')!=name or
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
    out['cpu_ms_per_sample']=round(out['measurement_combined_cpu_ms']/count,3)
    out['commands_per_sample']=round(sum(commands.values())/count,3)
    out['commands_per_second']=round(sum(commands.values())/out['measurement_elapsed_seconds'],3)
    timing=row.get('collection_timing')
    if timing is not None:
        if (type(timing) is not dict or set(timing)!={'median_ms','max_ms'} or
                any(type(v) not in (int,float) or not 0<=v<=90000 for v in timing.values()) or
                timing['median_ms']>timing['max_ms']):
            return None
        out['collection_timing']=dict(timing)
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
        if name in ('guarded_native_strict','guarded_native_scope') and (checks!=reads or any(
                counts['both']!=observations[kind] for kind,counts in coverage.items())):
            return None
        out['counter_endpoint_coverage']=coverage
    elif 'counter_endpoint_coverage' in row:
        return None
    scope_keys=('native_scope_reads','native_scope_cli_parity_checks','native_echo_address_checks')
    if name=='guarded_native_scope':
        if any(type(row.get(k)) is not int for k in scope_keys):
            return None
        if (not 2*count+2<=row[scope_keys[0]]<=4*count+40 or
                row[scope_keys[1]]!=2 or row[scope_keys[2]]!=2*count+2):
            return None
        out.update({k:row[k] for k in scope_keys})
    elif any(k in row for k in scope_keys):
        return None
    return out


def run(*,include_latency=False,guard=None,continue_on_failure=False,sandbox_user=None,
        include_profiles=False):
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
    stages=STAGES+(LATENCY_STAGES if include_latency else ())+(PROFILE_STAGES if include_profiles else ())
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
            if name in PROFILE_FLAGS:
                argv=argv[:-2]+[PROFILE_FLAGS[name]]
            if name=='echo' and sandbox_user is not None:
                argv.append('--idle-cadence')
            if name=='passive':
                argv.append('--compare-active')
                if sandbox_user is not None:
                    argv.append('--sandbox-user='+sandbox_user)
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
            if name=='passive' and sandbox_user is not None:
                item['sandboxed']=row.get('sandboxed') is True
                item['ok']=item['ok'] and item['sandboxed']
            if name=='selected_shaper':
                expected=dict(shaper_native_reads=count+2,shaper_cli_anchor_checks=2,
                              shaper_inner_ipfw_commands=0,dummynet_inventory_dumps_per_batch=4,
                              subprocesses_per_native_read=0)
                valid=all(type(row.get(k)) is int and row[k]==v for k,v in expected.items())
                valid=valid and all(type(row.get(k)) is dict and
                    set(row[k])=={'median_ms','max_ms'} and all(
                    type(v) in (int,float) and 0<=v<=10**9 for v in row[k].values()) and
                    row[k]['median_ms']<=row[k]['max_ms'] for k in ('native','full_cli_snapshot'))
                item['ok']=item['ok'] and valid
                if valid:
                    item.update(expected)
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
            if name=='passive':
                if row.get('datalink') in ('raw','null'):
                    item['datalink']=row['datalink']
                else:
                    item['ok']=False
            if name=='passive' and (sandbox_user is not None or 'cadence' in row):
                cost=passive_cost_projection(row,count)
                item['ok']=item['ok'] and cost is not None and cost['cadence']['period_ms']==250
                if cost is not None:
                    item.update(cost)
            if name=='passive' and (sandbox_user is not None or 'coverage_breakdown' in row or 'fresh_rtt_summary' in row):
                coverage=passive_coverage_projection(row,count)
                item['ok']=item['ok'] and coverage is not None
                if coverage is not None:
                    item.update(coverage)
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
                    'capture_open','capture_read','final_state','setup','measurement'):
                item['failed_stage']=row['failed_stage']
            if name in COUNTER_PROFILES and row.get('counter_failure') in (
                    'cli_before','native_read','native_schema','native_epoch','cli_after','cli_parity'):
                item['counter_failure']=row['counter_failure']
            if (name in ECHO_PROFILES and not item['ok'] and
                    row.get('probe_failure') in ('echo_setup','echo_scope','echo_transport','echo_result')):
                item['probe_failure']=row['probe_failure']
            if (name=='guarded_native_scope' and not item['ok'] and row.get('scope_failure') in (
                    'scope_unpinned','scope_cli_before','scope_address','scope_route',
                    'scope_cli_after','scope_parity','scope_epoch')):
                item['scope_failure']=row['scope_failure']
            if name in PROFILE_FLAGS and row.get('measurement_failure') in (
                    'trusted_state','local_settings','native_epoch','projection_benchmark','measurement_epoch'):
                item['measurement_failure']=row['measurement_failure']
            if item.get('failed_stage')=='compile' and row.get('failure_code') in (
                    'compiler_timeout','compiler_unavailable','missing_header','missing_member',
                    'undeclared_identifier','type_mismatch','signedness','unused_declaration',
                    'link_failure','compiler_rejected'):
                item['failure_code']=row['failure_code']
            if name=='passive' and item.get('failed_stage')=='capture_open' and row.get('failure_code') in (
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
            if name=='passive' and item.get('failed_stage')=='capture_read' and row.get('failure_code') in (
                    'bpf_read_scope','bpf_stats_before','bpf_read_io','bpf_stats_after','bpf_drop','bpf_decode',
                    'bpf_read_unknown','capture_record','capture_drop','capture_batch','capture_timestamp',
                    'capture_budget','capture_drain','capture_merge','capture_internal','capture_wait'):
                item['failure_code']=row['failure_code']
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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--include-latency',action='store_true',
                        help='also run native echo and passive BPF diagnostics')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD and a clean stopped service')
    row=run(include_latency=args.include_latency)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

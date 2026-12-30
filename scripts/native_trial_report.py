#!/usr/bin/env python3
"""One bounded, read-only local report for a manual isolated-runtime trial.

No extra network probes, configuration changes, recovery or service actions.
The last sample is historical evidence only, never current health.
"""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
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
    if type(value) in (int,float) and now-10**10<=value<=now and math.isfinite(value):
        return round(now-value,1)
    return None


def pair(value):
    if (type(value) is list and len(value)==2 and
            all(type(v) in (int,float) and 0<=v<=100000 and math.isfinite(v) for v in value)):
        return value
    return None


COMMANDS=('route','ifconfig','netstat','ping','ipfw')


def performance_projection(row):
    def number(value,cap):
        return value if type(value) in (int,float) and 0<=value<=cap and math.isfinite(value) else None
    elapsed=number(row.get('worker_elapsed_seconds'),10**10)
    cpu=number(row.get('worker_cpu_seconds'),10**10)
    calls=row.get('subprocess_calls_total')
    counts=None
    if type(calls) is dict and set(calls)==set(COMMANDS) and all(
            type(v) is int and 0<=v<=2**53-1 for v in calls.values()):
        counts={k:calls[k] for k in COMMANDS}
    durations=row.get('subprocess_wall_seconds_total')
    wall=None
    if (counts is not None and type(durations) is dict and set(durations)==set(COMMANDS) and
            all(number(v,10**10) is not None and (counts[k]>0 or v==0)
                for k,v in durations.items())):
        wall={k:round(durations[k],3) for k in COMMANDS}
    samples=row.get('samples_total')
    valid_samples=type(samples) is int and 0<samples<=2**53-1
    # Current IPv4 ping command requests one default-size echo. Counts
    # are process invocations, not packets proven to have crossed WAN.
    # Assume 20-byte IPv4 + 8-byte ICMP + 56-byte data, one reply each.
    nominal=None
    if counts is not None:
        light=sqm.project_native_light(row) or {}
        octets=(counts['ping']+light.get('echo_sent',0))*84
        nominal=dict(request_ipv4_bytes=octets,reply_ipv4_bytes_if_all_reply=octets,
            average_request_kbit_per_second=round(octets*8/elapsed/1000,4)
                if elapsed and elapsed>=1 else None,
            average_reply_kbit_per_second_if_all_reply=round(octets*8/elapsed/1000,4)
                if elapsed and elapsed>=1 else None,
            note=('CLI ping invocations plus native sends. ' if 'echo_sent' in light else 'CLI ping invocations only. ')+
                 'Estimated IPv4 bytes assuming 84 bytes per request, excluding link framing.')
    return dict(elapsed_seconds=elapsed,broker_and_reaped_children_cpu_seconds=cpu,
                average_cpu_percent_of_one_core=round(cpu/elapsed*100,2)
                    if elapsed and elapsed>=1 and cpu is not None and cpu/elapsed<=1024 else None,
                native_command_counts=counts,
                nominal_icmp_traffic=nominal,
                native_commands_per_second=round(sum(counts.values())/elapsed,2)
                    if counts is not None and elapsed and elapsed>=1 else None,
                native_calls_per_sample={k:round(counts[k]/samples,3) for k in COMMANDS}
                    if counts is not None and valid_samples else None,
                native_total_calls_per_sample=round(sum(counts.values())/samples,3)
                    if counts is not None and valid_samples else None,
                average_samples_per_minute=round(samples*60/elapsed,2)
                    if valid_samples and elapsed and elapsed>=1 else None,
                native_command_wall_seconds=wall,
                native_mean_command_ms={k:round(durations[k]*1000/counts[k],3) if counts[k] else None
                                        for k in COMMANDS} if wall is not None else None,
                note='Session averages; command wall times include waits and may overlap. CPU excludes supervisor and unreaped children.')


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
    result['excess_rtt_ms']=v if type(v) in (int,float) and 0<=v<=60000 and math.isfinite(v) else None
    result['performance']=performance_projection(row)
    for key,projector in (('rate_writes',sqm.project_rate_writes),('native_light',sqm.project_native_light),('publication',sqm.project_publication)):
        if key=='native_light' and key in row:
            issues=[]
            value=projector(row,trace=issues)
            if issues:
                result['native_issue']=issues[-1]
        else:
            value=projector(row)
        if value is not None:
            result[key]=value
    fast=result.get('native_light',{})
    if 'retry_cause' in fast:
        names=('none','wan','index','address','scope','route_lookup','route_identity','route_cli',
               'transition','bracket','shaper','native_epoch','native_read','cli_parity',
               'transport','quorum','echo','counter','combined')
        result['native_recovery']=dict(last_cause=names[fast['retry_cause']],
            attempts=fast['retry_attempts'],recoveries=fast['recoveries'],
            delay_seconds=fast['retry_seconds'],ipfw_cli=bool(fast['shaper_cli']),
            icmp_cli=bool(fast['echo_cli']))
    if 'rule_reads' in fast:
        result['load_costs']=dict(ipfw_list_avoided=fast['rule_reads']-fast['rule_checks'],
            rule_snapshot_wall_ms=round(fast['rule_wall_us']/1000,3),
            counter_and_route_wall_ms=round(fast['counter_wall_us']/1000,3),
            note='Cumulative load-path wall time, including failed attempts and command waits.')
        reads=fast['rule_reads']
        costs=result['load_costs']
        costs['reference_share_percent']=round(100*fast['rule_checks']/reads,3) if reads else None
        # Both cost counters include failed attempts. Normalize by all
        # controller samples, never label the result as successful-call time.
        samples=result.get('samples_total')
        if samples:
            costs['rule_wall_us_per_sample']=round(fast['rule_wall_us']/samples,3)
            costs['counter_route_wall_us_per_sample']=round(fast['counter_wall_us']/samples,3)
            if 'route_entries' in fast:
                costs['adapter_cpu_us_per_sample']={
                    k:round(fast[k+'_cpu_us']/samples,3) for k in ('route','shaper','echo')}
        if 'long_rule_checks' in fast:
            result['load_costs']['long_rule_checks']=fast['long_rule_checks']
        if 'shaper_fast_reads' in fast:
            result['load_costs'].update(
                ipfw_commands_avoided=fast['rule_reads']-fast['rule_checks']+2*fast['shaper_fast_reads'],
                transition_route_commands_avoided=3*fast['transition_exits'])
        if 'route_entries' in fast:
            result['load_costs'].update(
                boundary_route_commands_avoided=3*(fast['route_entries']+fast['route_exits']-fast['route_entry_checks']),
                broker_thread_cpu_ms={k:round(fast[k+'_cpu_us']/1000,3) for k in ('route','shaper','echo')},
                cpu_scope='Selected adapter calls only. Excludes children, waits and other broker work.')
    if 'publication' in result:
        pub=result['publication']
        elapsed=result['performance']['elapsed_seconds']
        if elapsed and 'heartbeat_refreshes' in pub:
            pub['heartbeat_refreshes_per_minute']=round(60*pub['heartbeat_refreshes']/elapsed,2)
        if elapsed and 'heartbeat_replacements' in pub:
            pub['metrics_replacements_per_minute']=round(60*pub['metrics_replacements']/elapsed,2)
            pub['combined_replacements_per_hour']=round(3600*(pub['metrics_replacements']+
                pub['heartbeat_replacements'])/elapsed,2)
            pub['heartbeat_replacements_per_minute']=round(60*pub['heartbeat_replacements']/elapsed,2)
        if 'write_bytes' in pub:
            total=sum(pub['write_bytes'].values())
            pub['broker_payload_bytes']=total
            if elapsed:
                pub['broker_mib_per_hour_by_sink']={
                    k:round(v*3600/elapsed/1048576,5) for k,v in pub['write_bytes'].items()}
            pub['broker_payload_mib_per_hour']=round(total*3600/elapsed/1048576,3) if elapsed else None
            pub['scope']='Completed broker atomic JSON and recent history before this sample. Excludes logs, supervisor and storage overhead.'
        pub['coalesced_samples']=result['samples_total']-pub['metrics_replacements']
        pub['coalesced_percent']=round(100*pub['coalesced_samples']/result['samples_total'],2)
    advice=sqm.project_learned_advice(row.get('learned_advice'))
    if advice is not None:
        result['active_learned_advice']=dict(advice,
            note='Current broker memory; advisory target only, not live limit or proof of worker use.')
        if advice.get('reason')=='scope_changed':
            result['active_learned_advice']['note']='Stored advice belongs to a different scope. Current shaper limits are reported separately.'
    obs=row.get('observation')
    basic={'full_samples','idle_samples','last_full'}
    extended=basic|{'low_demand_samples','last_low_demand'}
    if type(obs) is dict and set(obs) in (basic,extended):
        low=obs.get('low_demand_samples',0)
        last_low=obs.get('last_low_demand',False)
        if (type(obs['last_full']) is bool and type(last_low) is bool and
                not (obs['last_full'] and last_low) and
                all(type(v) is int and 0<=v<=2**53-1
                    for v in (obs['full_samples'],obs['idle_samples'],low)) and
                obs['full_samples']+obs['idle_samples']+low==result['samples_total'] and
                (obs['full_samples'] if obs['last_full'] else low if last_low else obs['idle_samples'])>0):
            result['observation']=dict(obs,
                idle_share_percent=round(100*obs['idle_samples']/result['samples_total'],2),
                telemetry_only_percent=round(100*(obs['idle_samples']+low)/result['samples_total'],2),
                scope='last verified rates; telemetry-only sample has no fresh full native snapshot')
            if set(obs)==extended:
                result['observation']['low_demand_share_percent']=round(100*low/result['samples_total'],2)
    replies=row.get('probe_replies')
    result['probe_replies']=replies if type(replies) is int and 2<=replies<=3 else None
    return result


ROUTINE_EVENTS=frozenset(('applied','probe_result','decrease_result'))
START_EVENTS=frozenset(('preflight_ready','isolated_worker_ready','isolated_baseline'))
FAULT_EVENTS=frozenset(('fatal','supervisor_fatal','isolated_runtime_fault','isolated_worker_exit',
    'restore_failed','watchdog_timeout','watchdog_recovery_timeout'))


def fallback_summary(events):
    # This is bounded log history, possibly spanning several sessions.
    reasons={}
    from datetime import datetime
    transports={}
    phases={}
    # Group only unambiguous recovery intervals by sanitized transport kind.
    transport_start=None
    transport_durations={}
    phase_durations={}
    breakdown={}
    by_pair={}
    last_transport=None
    durations={}
    last_pair={}
    pending={}
    unmatched=0
    # A recovered incident from a previous run can appear in the same
    # tail. Track the newest visible segment separately. The union clock
    # runs while any reason is open, including overlapping transport and
    # quorum events. Never extrapolate past the last paired observation.
    boundary=None
    segment_counts={}
    segment_pairs=segment_unmatched=0
    segment_ok=True
    previous_stamp=None
    covered=0.
    # Constant storage per sanitized category, including repeated outages.
    longest_transport=None
    def record(table,key,seconds):
        item=table.get(key)
        if item is None:
            table[key]=[1,seconds,seconds]
        else:
            item[0]+=1
            item[1]+=seconds
            item[2]=max(item[2],seconds)
    for event in events:
        if event.get('event') in ('isolated_rate_bounds','supervisor_finished','isolated_runtime_fault'):
            pending.clear()
            transport_start=None
            boundary=event['event']
            segment_counts.clear()
            segment_pairs=segment_unmatched=0
            segment_ok=True
            previous_stamp=None
            covered=0.
        if event.get('event')!='isolated_native_light' or event.get('outcome') not in ('fallback','recovered'):
            continue
        safe=diagnostics.project_event(event)
        if not safe:
            continue
        reason=safe['reason']
        try:
            stamp=datetime.fromisoformat(safe['ts'].replace('Z','+00:00'))
        except (ValueError,OverflowError):
            stamp=None
        if stamp is None or (previous_stamp is not None and stamp<previous_stamp):
            segment_ok=False
        elif segment_ok and pending and previous_stamp is not None:
            covered+=(stamp-previous_stamp).total_seconds()
        previous_stamp=stamp
        if safe['outcome']=='recovered':
            start=pending.pop(reason,None)
            if reason=='transport':
                origin=transport_start
                transport_start=None
            if start is None or stamp is None or stamp<start:
                unmatched+=1
                segment_unmatched+=1
                segment_ok=False
                continue
            segment_pairs+=1
            seconds=(stamp-start).total_seconds()
            record(durations,reason,seconds)
            last_pair[reason]=dict(seconds=round(seconds,3),recovered_at=safe['ts'])
            if reason=='transport' and origin is not None:
                record(transport_durations,origin['kind'],seconds)
                record(phase_durations,origin['phase'],seconds)
                record(by_pair,(origin['phase'],origin['kind']),seconds)
                last_transport=dict(origin,**last_pair[reason])
                if longest_transport is None or last_transport['seconds']>longest_transport['seconds']:
                    longest_transport=last_transport
            continue
        # A second start without an end makes the original interval ambiguous.
        if reason in pending:
            segment_ok=False
        segment_counts[reason]=segment_counts.get(reason,0)+1
        pending[reason]=stamp if reason not in pending else None
        reasons[reason]=reasons.get(reason,0)+1
        if reason=='transport':
            kind=safe.get('transport_kind','unspecified')
            transports[kind]=transports.get(kind,0)+1
            phase=safe.get('transport_phase','unspecified')
            phases[phase]=phases.get(phase,0)+1
            counts=breakdown.setdefault(phase,{})
            counts[kind]=counts.get(kind,0)+1
            transport_start=(dict(kind=kind,phase=phase,started_at=safe['ts'])
                             if pending[reason] is not None else None)
    def intervals(samples,count):
        paired,total,longest=samples or (0,None,None)
        return dict(paired=paired,unpaired=count-paired,
            total_seconds=round(total,3) if paired else None,
            longest_seconds=round(longest,3) if paired else None)
    timing={k:intervals(durations.get(k,[]),n) for k,n in reasons.items()}
    by_kind={k:intervals(transport_durations.get(k,[]),n) for k,n in transports.items()}
    latest=dict(after=boundary,counts=segment_counts,paired=segment_pairs,
                unmatched_recoveries=segment_unmatched,
                union_seconds=round(covered,3) if segment_ok and segment_pairs and not pending else None)
    return dict(counts=reasons,last_paired_recovery=last_pair,transport_kinds=transports,
                latest_segment=latest,
                last_paired_transport=last_transport,longest_paired_transport=longest_transport,
                transport_timing=by_kind,
                transport_by_phase_kind={phase:{kind:intervals(by_pair.get((phase,kind)),count)
                    for kind,count in kinds.items()} for phase,kinds in breakdown.items()},
                transport_phases=phases,timing=timing,unmatched_recoveries=unmatched,
                transport_phase_timing={k:intervals(phase_durations.get(k,[]),n)
                                        for k,n in phases.items()},
                # Only unmatched starts since the last visible boundary.
                # This log tail cannot establish the current adapter state.
                pending_in_tail={k:v.isoformat() if v is not None else None
                                 for k,v in pending.items()},
                repeated=sorted(k for k,n in reasons.items() if n>=2),
                scope='Bounded log tail. Same-reason event pairs between observed session boundaries. Per-reason intervals may overlap. Latest segment counts from the last visible boundary or tail start. Its union covers complete pairs only. No live state or CPU attribution.')


def compact_events(events):
    """Keep recent exceptional/lifecycle events, plus last regulation evidence.

    The bounded log tail can span service sessions. Never infer a fault-free
    session from absence of a fault in this projection.
    """
    significant=[row for row in events if row['event'] not in ROUTINE_EVENTS|START_EVENTS|{'isolated_learned_decision'}]
    routine=[row for row in events if row['event'] in ROUTINE_EVENTS]
    startup=[row for row in events if row['event'] in START_EVENTS]
    bounds=[row for row in events if row['event']=='isolated_rate_bounds']
    fault=[row for row in events if row['event'] in FAULT_EVENTS or
           (row['event']=='supervisor_finished' and row.get('fault') is True)]
    learned=[row for direction in ('down','up') for row in [next((v for v in reversed(events)
             if v['event']=='isolated_learned_decision' and v.get('direction')==direction),None)] if row is not None]
    runtime=[row for row in fault if row['event']=='isolated_runtime_fault']
    transport=[r for r in events if r['event']=='isolated_native_light' and
               r.get('outcome')=='fallback' and r.get('reason')=='transport']
    keep={id(row) for row in transport[-1:]+significant[-6:]+routine[-2:]+startup[-1:]+bounds[-1:]+fault[-1:]+runtime[-1:]+learned}
    return [row for row in events if id(row) in keep]


def learned_projection(state,now):
    """Stored advice only; no live scope, current bounds or worker proof."""
    path=state/'learned-rates.json'
    result=dict(present=os.path.lexists(path),readable=False,
                directions=[None,None],note='Stored advice only; live scope and worker use not verified.')
    if not result['present']:
        return result
    row=read(path,4096)
    def token(v):
        return type(v) is str and re.fullmatch(r'[a-f0-9]{64}',v) is not None
    if (type(row) is not dict or type(row.get('schema')) is not int or
            not ((row['schema']==1 and set(row)=={'schema','identity','route','entries'} and
                  all(token(row[k]) for k in ('identity','route'))) or
                 (row['schema']==2 and set(row)=={'schema','scope','entries'} and token(row['scope'])) or
                 (row['schema']==3 and set(row)=={'schema','scope','entries','last_confirmed'} and token(row['scope']) and
                  type(row['last_confirmed']) is list and len(row['last_confirmed'])==2)) or
            type(row['entries']) is not list or len(row['entries'])!=2):
        return result
    result['readable']=True
    def project(entries):
        directions=[None,None]
        for i,entry in enumerate(entries):
            fields={'rate_kbit','confirmed_at'}
            if row['schema'] in (2,3):
                fields|={'identity','route'}
            if (type(entry) is not dict or set(entry)!=fields or
                    (row['schema'] in (2,3) and not all(token(entry[k]) for k in ('identity','route'))) or
                    type(entry['rate_kbit']) is not int or not 1<=entry['rate_kbit']<=sqm.TECH_MAX*1000 or
                    type(entry['confirmed_at']) not in (int,float) or
                    not now-10**10<=entry['confirmed_at']<=now):
                continue
            seconds=now-entry['confirmed_at']
            directions[i]=dict(rate_mbps=entry['rate_kbit']/1000,
                age_seconds=round(seconds,1),within_age_limit=seconds<=sqm.LEARNED_RATE_MAX_AGE)
            if row['schema'] in (2,3):
                directions[i]['within_changed_epoch_age_limit']=seconds<=sqm.LEARNED_RATE_CHANGED_EPOCH_MAX_AGE
        return directions
    result['directions']=project(row['entries'])
    if row['schema']==3:
        result['last_confirmed_steps']=project(row['last_confirmed'])
    return result


def operating_projection(state,now):
    """Bounded persisted operating rates, not proof of current resume eligibility."""
    path=state/'operating-rates.json'
    result=dict(present=os.path.lexists(path),readable=False,directions=[None,None],
                note='Stored settled operating rates; live scope, bounds and resume readiness not verified.')
    if not result['present']:
        return result
    row=read(path,4096)
    if (type(row) is not dict or set(row)!={'schema','scope','entries'} or
            type(row['schema']) is not int or row['schema']!=1 or
            type(row['scope']) is not str or not re.fullmatch(r'[a-f0-9]{64}',row['scope']) or
            type(row['entries']) is not list or len(row['entries'])!=2):
        return result
    result['readable']=True
    for i,entry in enumerate(row['entries']):
        if (type(entry) is not dict or set(entry)!={'rate_kbit','confirmed_at'} or
                type(entry['rate_kbit']) is not int or not 1<=entry['rate_kbit']<=sqm.TECH_MAX*1000 or
                (entry['rate_kbit']>=1000000 and entry['rate_kbit']%1000)):
            continue
        seconds=age(entry['confirmed_at'],now)
        if seconds is not None:
            result['directions'][i]=dict(rate_mbps=entry['rate_kbit']/1000,age_seconds=seconds,
                within_age_limit=seconds<=sqm.LEARNED_RATE_MAX_AGE)
    return result


def isolated_status_identity(status):
    """Private identity of the last reported isolated session, not liveness."""
    session=status.get('runtime_session')
    pid=status.get('supervisor_pid')
    version=status.get('version')
    if (status.get('runtime')!='isolated' or
            type(session) is not str or not re.fullmatch(r'[a-f0-9]{64}',session) or
            type(pid) is not int or pid<=1 or
            type(version) is not str or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?',version)):
        return None
    return session,pid,version


def last_stop_projection(state,now,status=None):
    """Last completed monitor outcome, not proof of the current service state."""
    path=state/'last-isolated-stop.json'
    result=dict(present=os.path.lexists(path),readable=False)
    if not result['present']:
        return result
    row=read(path,4096)
    if (type(row.get('schema')) is not int or row['schema']!=1 or
            row.get('event')!='supervisor_finished' or
            type(row.get('runtime_session')) is not str or
            not re.fullmatch(r'[a-f0-9]{64}',row['runtime_session']) or
            type(row.get('supervisor_pid')) is not int or row['supervisor_pid']<=1 or
            type(row.get('version')) is not str or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?',row['version'])):
        return result
    projected=diagnostics.project_event(row)
    if projected is None or 'fault' not in projected:
        return result
    from datetime import datetime
    try:
        stamp=datetime.fromisoformat(projected['ts'].replace('Z','+00:00')).timestamp()
    except (ValueError,OverflowError,OSError):
        return result
    identity=isolated_status_identity(status) if type(status) is dict else None
    matches=None if identity is None else identity==(
        row['runtime_session'],row['supervisor_pid'],row['version'])
    return dict(result,readable=True,version=row['version'],age_seconds=age(stamp,now),
                matches_last_reported_session=matches,
                outcome=projected,note='Historical terminal outcome only; comparison is to the reported session, not current health or sender verification.')


def recent_performance(state,status,now):
    """Difference cumulative CPU and command counters over contiguous minutes."""
    try:
        if status.get('phase')!='running' or status.get('version')!=sqm.VERSION:
            return None
        rows=[]
        for row in reversed(sqm.read_history(state,16)):
            if (row.get('version')!=sqm.VERSION or row.get('mode')!='apply_service' or
                    any(type(row.get(k)) is not int or row[k]<=1 or row[k]!=status.get(k)
                        for k in ('worker_pid','supervisor_pid')) or
                    not 0<=now-row['updated_at']<=1200 or
                    (not rows and now-row['updated_at']>90) or
                    (rows and not 55<=rows[-1]['updated_at']-row['updated_at']<=75)):
                break
            calls=row['subprocess_calls_total']
            if type(calls) is not dict or set(calls)!=set(sqm.NATIVE_COMMANDS):
                break
            nums=[row[k] for k in ('worker_elapsed_seconds','worker_cpu_seconds')]
            counts=[row['samples_total'],row['writes_total']]+[calls[k] for k in sqm.NATIVE_COMMANDS]
            if (any(type(x) not in (int,float) or not 0<=x<=2**53-1 for x in nums) or
                    any(type(x) is not int or not 0<=x<=2**53-1 for x in counts)):
                break
            values=nums+counts
            if rows and (not 55<=previous[0]-values[0]<=75 or previous[2]<=values[2] or
                         any(a<b for a,b in zip(previous,values))):
                break
            if not rows:
                newest=values
            previous=values
            rows.append(row)
        if len(rows)<2:
            return None
        elapsed,cpu,samples,writes,*counts=[a-b for a,b in zip(newest,previous)]
        total=sum(counts)
        return dict(cpu_ms_per_sample=round(cpu*1000/samples,3),
                    samples_per_minute=round(samples*60/elapsed,2),
                    commands_per_sample=round(total/samples,3),
                    command_share_percent={k:round(v*100/total,2) if total else 0
                                           for k,v in zip(sqm.NATIVE_COMMANDS,counts)},
                    windows=len(rows),elapsed_seconds=round(elapsed,2),
                    cpu_percent_one_core=round(100*cpu/elapsed,2),samples=samples,writes=writes,
                    commands_per_second=round(sum(counts)/elapsed,3),
                    calls_per_second={k:round(v/elapsed,3) for k,v in zip(sqm.NATIVE_COMMANDS,counts)})
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        return None


def metrics_recheck(state,status,now):
    # Diagnostic second observation only. The original health verdict wins.
    trace=[]
    try:
        if sqm.isolated_metrics(state,status,now,trace=trace) is not None:
            return 'valid_on_recheck'
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        pass
    return trace[-1] if trace else 'unknown'


def report(state=STATE,metadata=METADATA,now=None,*,compact=False):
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
    mismatch=version is not None and version!=sqm.VERSION
    health=(dict(state='report_version_mismatch',ready=False,phase=None,baseline_ready=None,
                 probe_quorum=None,version=sqm.VERSION,schema=1,wait_reason=None)
            if mismatch else sqm.runtime_health(state,now))
    status=read(state/'status.json')
    phase=status.get('phase')
    envelope=read(state/'isolated-metrics.json')
    last=sqm.expand_command_costs(envelope.get('metrics'))
    sample=None
    identity=isolated_status_identity(status)
    if (identity is not None and envelope.get('session')==identity[0] and
            type(envelope.get('supervisor_pid')) is int and
            envelope['supervisor_pid']==identity[1] and
            type(last) is dict and last.get('version')==identity[2]):
        sample=sample_projection(last,now)
    journal_path=state/'recovery.json'
    recovery={'present':os.path.lexists(journal_path),
              'boot_provenance':False,
              'journal_boot_relation':'unknown',
              'boot_archive_present':os.path.lexists(state/'last-boot-recovery.json')}
    if recovery['present']:
        journal=read(journal_path,65536)
        allowed=journal.get('allowed')
        recovery.update(initial_mbps=pair(journal.get('initial')),
                        authorized_mbps=pair(allowed[0]) if type(allowed) is list and len(allowed)==1 else None,
                        allowed_count=len(allowed) if type(allowed) is list and 1<=len(allowed)<=2 else None,
                        unconfirmed_increase='unconfirmed_increase' in journal,
                        readable=bool(journal),
                        boot_provenance=sqm.valid_boot_epoch(journal.get('boot_epoch')))
        if recovery['boot_provenance']:
            boot=sqm.kernel_boot_token()
            if boot is not None:
                recovery['journal_boot_relation']='current_boot' if journal['boot_epoch']['boot']==boot else 'previous_boot'
    recovery['boot_relation_note']='Kernel boot comparison only; previous boot does not authorize retirement or identify the reboot cause.'
    pause_history=fallback_history=None
    try:
        log=diagnostics.read_events()
        tail=log['events']
        fallback_history=fallback_summary(tail)
        # The diagnostics reader already computed this over the full tail.
        # Do not repeat timestamp parsing in the trial report.
        pause_history=log['pause_history'] if 'pause_history' in log else diagnostics.pause_history(tail)
        events=compact_events(tail) if compact else tail[-10:]
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError):
        events=None
    return dict(schema=1,installed_version=version,installed_commit=commit,
                report_version=sqm.VERSION,report_version_matches=None if version is None else version==sqm.VERSION,
                metrics_recheck=(metrics_recheck(state,status,now) if health.get('state')=='waiting_metrics'
                                 and status.get('runtime')=='isolated' else None),
                health=health,last_reported_phase=phase if phase in ('starting','waiting_wan','running','fault','stopped') else None,
                status_age_seconds=age(status.get('updated_at'),now),
                last_sample=sample,recovery=recovery,events=events,fallback_history=fallback_history,last_fault=diagnostics.fault_summary(state),last_stop=last_stop_projection(state,now,status),
                learned_rates=learned_projection(state,now),operating_rates=operating_projection(state,now),
                warning='Use the report from the installed release. Health is unknown.' if mismatch else None,
                recent_performance=None if mismatch else recent_performance(state,status,now),
                stop_progress=None if mismatch else sqm.stop_progress(state,now),
                stop_save=sqm.stop_result_projection(state,now),
                pause_history=pause_history,promotion_handoff=sqm.promotion_handoff_projection(state),
                note='Read-only. Last sample may be stale; journal presence is normal during active service. No live shaper or reload authorization.')


def restart_review(row,state):
    """Summarize private receipt presence without exposing IDs or authorizing action.
    Called only after report() checks the state directory.
    """
    import management
    flags=[]
    if row.get('report_version_matches') is not True:
        flags.append('report_version_unverified')
    if row.get('expected_commit_matches') is not True:
        flags.append('installed_commit_unverified')
    for name,label in (('upgrade-pending.json','upgrade_pending'),
                       ('install-resume.json','install_resume'),
                       ('broker-pending.json','broker_pending'),
                       ('setup-receipt.json','setup_receipt'),
                       (sqm.RELOAD_RECEIPT,'reload_pending'),('recovery.json','recovery')):
        try:
            (state/name).lstat()
        except FileNotFoundError:
            continue
        except OSError:
            flags.append(label+'_unknown')
        else:
            if label=='recovery':
                recovery=row['recovery']
                relation=recovery['journal_boot_relation'] if recovery.get('readable') else 'unknown'
                flags.append('recovery_'+relation)
            else:
                flags.append(label)
    auto=save=apply=None
    try:
        data=management.read_rc()
        auto=management.settings(data)['enable']=='YES'
        policy=management.policy_view(state,data)
        save=policy['active']
        apply=save and policy['auto_apply']
    except (OSError,ValueError,TypeError,AttributeError,RecursionError,OverflowError):
        flags.append('settings_or_policy_unknown')
    if auto:
        flags.append('autostart_configured')
    if save:
        flags.append('explicit_stop_may_save')
    if apply:
        flags.append('explicit_stop_may_reload_ipfw')
    return dict(schema=1,installed_commit=row['installed_commit'],installed_version=row['installed_version'],
                report_version=row['report_version'],expected_commit_matches=row['expected_commit_matches'],
                health_state=row['health']['state'],rc_autostart=auto,stop_save_bound=save,
                stop_auto_apply_bound=apply,stop_progress=row.get('stop_progress'),flags=flags,
                note='Advisory only. A current boot journal can be normal while running. Verify service status and pending receipts separately. No restart, installation or recovery authorization.')


def soak_summary(row):
    """Evaluate the current broker session only. Never authorize installation."""
    sample=row.get('last_sample') or {}
    perf=sample.get('performance') or {}
    native=sample.get('native_light') or {}
    recent=row.get('recent_performance') or {}
    elapsed=perf.get('elapsed_seconds')
    rate=perf.get('average_samples_per_minute')
    cpu=perf.get('average_cpu_percent_of_one_core')
    alerts=[]
    def valid(n):
        return type(n) in (float,int) and math.isfinite(n) and n>=0
    if row.get('report_version_matches') is not True or row.get('expected_commit_matches') is False:
        alerts.append('version')
    if (row.get('health') or {}).get('ready') is not True:
        alerts.append('not_ready')
    if sample.get('native_issue') in sqm.NATIVE_ISSUES:
        alerts.append(sample['native_issue'])
    failures=native.get('fallbacks',0)
    active=(native.get('state')=='active' and all(
        type(native.get(k)) is int and native[k]==0 for k in ('retry_seconds','shaper_cli','echo_cli')))
    recovered=(active and type(failures) is int and failures>0 and
               type(native.get('recoveries')) is int and native['recoveries']==failures)
    # Stable native publication may intentionally wait 20 seconds. Only
    # a ready, version-matched sample can use the longer advisory budget.
    coalesced=(active and (failures==0 or recovered) and not alerts and
               sample.get('baseline_ready') is True and sample.get('probe_quorum') is True and
               sample.get('probe_replies')==3 and
               (sample.get('publication') or {}).get('minimum_interval_seconds')==2)
    age_budget=20 if coalesced else 15
    if not valid(sample.get('age_seconds')) or sample['age_seconds']>age_budget:
        alerts.append('stale_sample')
    if failures and not recovered:
        alerts.append('native_fallback')
    if row.get('promotion_handoff') or (row.get('last_stop') or {}).get('matches_last_reported_session'):
        alerts.append('session_review')
    # Startup includes source verification, native compilation and warm-up.
    # Retain raw figures and all health alerts while waiting for one minute.
    startup=valid(elapsed) and elapsed<60
    if not startup and valid(rate) and rate<50:
        alerts.append('low_cadence')
    if not startup and valid(cpu) and cpu>5:
        alerts.append('cpu_budget')
    fault=row.get('last_fault')
    historic=(type(fault) is dict and fault.get('matches_reported_session') is False
              and type(fault.get('version')) is str and type(row.get('installed_version')) is str
              and fault['version']!=row['installed_version'] and
              all(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?',v)
                  for v in (fault['version'],row['installed_version'])))
    complete=(all(valid(n) for n in (elapsed,cpu,rate)) and elapsed>=86400 and
              recent.get('windows',0)>=10 and valid(recent.get('cpu_percent_one_core')))
    window=recent.get('elapsed_seconds')
    short=recent.get('cpu_percent_one_core')
    comparison='insufficient_history'
    if (all(valid(x) for x in (cpu,elapsed,window,short)) and 60<=window<=elapsed
            and type(recent.get('windows')) is int and recent['windows']>=2):
        comparison=(('both_high' if short>5 else 'session_high_only') if cpu>5 else
                    ('recent_high_only' if short>5 else 'within_budget'))
    if complete and recent['cpu_percent_one_core']>5:
        alerts.append('recent_cpu_budget')
    return dict(state='review' if alerts else 'within_budget' if complete else 'collecting',
                startup_window=startup,performance_minimum_seconds=60,
                fault_scope='other_version' if historic else 'none' if fault is None else 'review',
                sample_age_budget_seconds=age_budget,
                recovered_fallbacks=failures if recovered else 0,
                ready_for_72h_review=bool(complete and elapsed>=72*3600 and not alerts and active and
                    (recovered or type(failures) is int and native.get('fallbacks')==0) and
                    row.get('expected_commit_matches') is True and (fault is None or historic)),
                reached_hours=[h for h in (24,48,72) if valid(elapsed) and elapsed>=3600*h],
                alerts=alerts,session_hours=round(elapsed/3600,2) if valid(elapsed) else None,
                cpu_comparison=comparison,recent_seconds=window,recent_cpu_percent=short,
                session_cpu_percent=cpu,minimum_hours=24,cpu_budget_percent=5,
                scope='Current session averages and recent history only. No uptime or release guarantee.')


def brief_report(row):
    """Smaller human support projection; same health, recovery and commit verdict.

    No additional reads. Keep exceptions, lifecycle boundaries and newest
    learned decisions without exporting private session identifiers.
    """
    keys=('schema','installed_version','installed_commit','expected_commit_matches',
          'report_version','report_version_matches',
          'health','metrics_recheck','last_reported_phase','status_age_seconds','recovery','learned_rates',
          'pause_history','fallback_history','last_fault','last_stop','operating_rates','promotion_handoff','stop_save','stop_progress','recent_performance','soak','warning','error')
    out={k:row[k] for k in keys if k in row}
    sample=row.get('last_sample')
    out['last_sample']=None
    if type(sample) is dict:
        fields=('age_seconds','limit_mbps','traffic_mbps','samples_total','writes_total',
                'independently_confirmed_gains','baseline_ready','probe_quorum','probe_replies',
                'excess_rtt_ms','active_learned_advice','observation','rate_writes','publication','native_light','native_issue','native_recovery','load_costs')
        out['last_sample']={k:sample[k] for k in fields if k in sample}
        p=sample.get('performance',{})
        out['last_sample']['performance']={k:p[k] for k in (
            'elapsed_seconds','average_cpu_percent_of_one_core','native_commands_per_second',
            'native_total_calls_per_sample','average_samples_per_minute','native_command_counts')
            if k in p}
    events=row.get('events')
    out['events']=None if events is None else compact_events(events)
    out['note']='Brief read-only report; last sample may be stale and events can predate this session. Use full report for detailed command timing. No write or recovery authority.'
    return out


class WatchIdentityChanged(ValueError):
    """Confirmed identity drift must never be treated as a missing observation."""


def interval_snapshot(state=STATE,metadata=METADATA,now=None,*,watch=False):
    """Private in-memory identity plus a fresh, validated metrics snapshot."""
    live_clock=now is None
    now=time.time() if live_clock else now
    state=Path(state)
    info=state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('Unsafe state directory')
    def identity():
        status=read(state/'status.json')
        installed=read(metadata)
        commit=installed.get('source_commit')
        selected=isolated_status_identity(status)
        if (selected is None or status.get('phase')!='running' or
                type(commit) is not str or not re.fullmatch(r'[a-f0-9]{40}',commit) or
                installed.get('version')!=selected[2] or
                type(status.get('worker_pid')) is not int or status['worker_pid']<=1):
            raise ValueError('No selected installed session')
        return (selected[0],status['worker_pid'],selected[1],commit,selected[2])
    key=identity()
    metrics=sqm.load_metrics(state,now)
    # Keep the three-second freshness requirement. Only a live
    # endpoint may wait for publication. Never cross a session boundary.
    if live_clock:
        # A quarter-hour watch can wait through a complete 20s GUI
        # publication cycle. Short interval comparisons retain their
        # tighter timing budget. Never count the old snapshot itself.
        for _ in range(21 if watch else 18):
            if type(metrics) is not dict:
                break
            obs=metrics.get('observation')
            seconds=age(metrics.get('updated_at'),now)
            if (seconds is None or not 3<seconds<=(24 if watch else 13) or type(obs) is not dict or
                    type(obs.get('last_full')) is not bool or type(obs.get('last_low_demand',False)) is not bool or
                    (obs['last_full'] and ((not watch and seconds>7) or obs.get('last_low_demand') or
                     metrics.get('probe_quorum') is not True))):
                break
            time.sleep(1. if watch else .5)
            if identity()!=key:
                raise WatchIdentityChanged('Session changed during publication wait')
            now=time.time()
            metrics=sqm.load_metrics(state,now)
    if identity()!=key:
        raise WatchIdentityChanged('Installed session changed')
    if (type(metrics) is not dict or
            type(metrics.get('worker_pid')) is not int or metrics['worker_pid']!=key[1] or
            type(metrics.get('supervisor_pid')) is not int or metrics['supervisor_pid']!=key[2] or
            metrics.get('version')!=key[4] or metrics.get('probe_quorum') is not True or
            age(metrics.get('updated_at'),now) is None or age(metrics['updated_at'],now)>3):
        raise ValueError('No fresh selected measurement')
    return key,metrics


def interval_delta(first,second):
    """Exact differences of session counters, not differences of averages."""
    key,a=first
    other,b=second
    if key!=other:
        raise ValueError('Installed session changed')
    pa,pb=performance_projection(a),performance_projection(b)
    def delta(x,y):
        if (type(x) not in (int,float) or type(y) not in (int,float) or
                not 0<=x<=y<=2**53-1):
            raise ValueError('Missing or regressed interval counter')
        return y-x
    elapsed=delta(pa['elapsed_seconds'],pb['elapsed_seconds'])
    if not 1<=elapsed<=310 or not 1<=delta(a.get('updated_at'),b.get('updated_at'))<=310:
        raise ValueError('Invalid interval duration')
    cpu=delta(pa['broker_and_reaped_children_cpu_seconds'],pb['broker_and_reaped_children_cpu_seconds'])
    samples=delta(a.get('samples_total'),b.get('samples_total'))
    writes=delta(a.get('writes_total'),b.get('writes_total'))
    gains=delta(a.get('independently_confirmed_gains'),b.get('independently_confirmed_gains'))
    if (not all(type(v) is int for v in (samples,writes,gains)) or
            not 0<samples or gains>samples or cpu/elapsed>1024 or
            pa['native_command_counts'] is None or pb['native_command_counts'] is None):
        raise ValueError('Incomplete interval accounting')
    write_counts=None
    sample_writes=writes
    if 'rate_writes' in a or 'rate_writes' in b:
        wa,wb=sqm.project_rate_writes(a),sqm.project_rate_writes(b)
        if wa is None or wb is None:
            raise ValueError('Missing rate write breakdown')
        write_counts={k:delta(wa[k],wb[k]) for k in wa}
        if sum(write_counts.values())!=writes:
            raise ValueError('Inconsistent interval write breakdown')
        sample_writes=write_counts['sample']
    if sample_writes>samples:
        raise ValueError('Inconsistent interval sample writes')
    native=None
    if 'native_light' in a or 'native_light' in b:
        first_light,last_light=sqm.project_native_light(a),sqm.project_native_light(b)
        if first_light is None or last_light is None:
            raise ValueError('Missing native telemetry accounting')
        native={k:delta(first_light.get(k,0),last_light.get(k,0)) for k in
                ('rounds','reads','checks','fallbacks','load_rounds','route_sets')}
        if 'proof_calls' in first_light or 'proof_calls' in last_light:
            for k in sqm.OPERATION_FIELDS:
                if k not in first_light or k not in last_light:
                    raise ValueError('Broker profiling changed')
                native[k]=delta(first_light[k],last_light[k])
            if (native['proof_verified']+native['proof_cli']>native['proof_calls'] or
                    native['paired_primes']>native['proof_calls']):
                raise ValueError('Inconsistent broker proofs')
            if 'proof_renewed' in first_light or 'proof_renewed' in last_light:
                for k in sqm.DETAIL_FIELDS:
                    if k not in first_light or k not in last_light:
                        raise ValueError('Broker detail changed')
                    native[k]=delta(first_light[k],last_light[k])
                if 'entry_native' in first_light or 'entry_native' in last_light:
                    for k in sqm.COMMIT_FIELDS:
                        if k not in first_light or k not in last_light:
                            raise ValueError('Commit profiling changed')
                        native[k]=delta(first_light[k],last_light[k])
                if not sqm.valid_proof_detail(native):
                    raise ValueError('Inconsistent proof breakdown')
        if 'light_route_sets' in first_light or 'light_route_sets' in last_light:
            if 'light_route_sets' not in first_light or 'light_route_sets' not in last_light:
                raise ValueError('Light route accounting changed')
            for k in ('light_route_sets','light_cli_sets'):
                native[k]=delta(first_light[k],last_light[k])
            if native['light_cli_sets']>native['light_route_sets'] or native['light_route_sets']>native['checks']:
                raise ValueError('Inconsistent light route counts')
            if 'light_shared_sets' in first_light or 'light_shared_sets' in last_light:
                shared=delta(first_light.get('light_shared_sets',0),last_light.get('light_shared_sets',0))
                if shared+native['light_cli_sets']>native['light_route_sets']:
                    raise ValueError('Inconsistent shared reference counts')
                native['light_shared_sets']=shared
            native['light_route_commands_avoided']=3*(native['light_route_sets']-native['light_cli_sets'])
        if 'address_reads' in first_light or 'address_reads' in last_light:
            if 'address_reads' not in first_light or 'address_reads' not in last_light:
                raise ValueError('Address accounting changed')
            for k in ('address_reads','address_references'):
                native[k]=delta(first_light[k],last_light[k])
            if 'fused_reads' in first_light or 'fused_reads' in last_light:
                if 'fused_reads' not in first_light or 'fused_reads' not in last_light:
                    raise ValueError('Fused accounting changed')
                fused=delta(first_light['fused_reads'],last_light['fused_reads'])
                if fused>min(native['address_reads'],native['reads']):
                    raise ValueError('Inconsistent fused reads')
                native['fused_reads']=fused
            native['ifconfig_calls_avoided']=delta(native['address_references'],native['address_reads'])
        if 'rule_reads' in first_light or 'rule_reads' in last_light:
            if 'rule_reads' not in first_light or 'rule_reads' not in last_light:
                raise ValueError('Fast profile changed')
            for k in ('rule_reads','rule_checks','load_references','rule_wall_us','counter_wall_us'):
                native[k]=delta(first_light[k],last_light[k])
            native['ipfw_list_avoided']=delta(native['rule_checks'],native['rule_reads'])
        if 'shaper_fast_reads' in first_light or 'shaper_fast_reads' in last_light:
            for k in ('shaper_fast_reads','transition_exits'):
                if k not in first_light or k not in last_light:
                    raise ValueError('Native inventory accounting changed')
                native[k]=delta(first_light[k],last_light[k])
            if native['shaper_fast_reads']>native['ipfw_list_avoided']:
                raise ValueError('Invalid native inventory count')
            native['ipfw_commands_avoided']=native['ipfw_list_avoided']+2*native['shaper_fast_reads']
            native['transition_route_commands_avoided']=3*native['transition_exits']
        if 'route_entries' in first_light or 'route_entries' in last_light:
            for k in ('route_entries','route_exits','route_entry_checks','route_cpu_us','shaper_cpu_us','echo_cpu_us'):
                if k not in first_light or k not in last_light:
                    raise ValueError('Boundary profile changed')
                native[k]=delta(first_light[k],last_light[k])
            native['boundary_route_commands_avoided']=3*(delta(native['route_entry_checks'],native['route_entries'])+native['route_exits'])
        if 'echo_sent' in first_light or 'echo_sent' in last_light:
            if 'echo_sent' not in first_light or 'echo_sent' not in last_light:
                raise ValueError('Echo accounting changed')
            for k in ('echo_sent','echo_matched'):
                native[k]=delta(first_light[k],last_light[k])
            if 'echo_c_rounds' in first_light or 'echo_c_rounds' in last_light:
                if 'echo_c_rounds' not in first_light or 'echo_c_rounds' not in last_light:
                    raise ValueError('Echo codec changed')
                native['echo_c_rounds']=delta(first_light['echo_c_rounds'],last_light['echo_c_rounds'])
                if 3*native['echo_c_rounds']>native['echo_sent']:
                    raise ValueError('Invalid native codec count')
            if 'echo_io_rounds' in first_light or 'echo_io_rounds' in last_light:
                if 'echo_io_rounds' not in first_light or 'echo_io_rounds' not in last_light:
                    raise ValueError('Echo transport changed')
                native['echo_io_rounds']=delta(first_light['echo_io_rounds'],last_light['echo_io_rounds'])
                if native['echo_io_rounds']>native['echo_c_rounds']:
                    raise ValueError('Invalid native transport count')
            if 'transition_rounds' in first_light or 'transition_rounds' in last_light:
                if 'transition_rounds' not in first_light or 'transition_rounds' not in last_light:
                    raise ValueError('Transition accounting changed')
                native['transition_rounds']=delta(first_light['transition_rounds'],last_light['transition_rounds'])
            if 'cli_echo_rounds' in first_light or 'cli_echo_rounds' in last_light:
                for k in ('cli_echo_rounds','retry_attempts','recoveries'):
                    native[k]=delta(first_light[k],last_light[k])
            total=delta(native.get('cli_echo_rounds',0),native['rounds'])+native.get('transition_rounds',0)
            if native['echo_matched']>native['echo_sent'] or native['echo_sent']<3*total:
                raise ValueError('Inconsistent echo accounting')
        if 'retry_cause' in last_light:
            native['partial_cli']=any(v['shaper_cli'] or v['echo_cli'] for v in (first_light,last_light))
        native.update(start_state=first_light['state'],end_state=last_light['state'])
    publications=None
    if 'publication' in a or 'publication' in b:
        va,vb=sqm.project_publication(a),sqm.project_publication(b)
        if va is None or vb is None or va['minimum_interval_seconds']!=vb['minimum_interval_seconds']:
            raise ValueError('Publication accounting changed')
        replacements=delta(va['metrics_replacements'],vb['metrics_replacements'])
        if not 1<=replacements<=samples:
            raise ValueError('Inconsistent interval publication counts')
        publications=dict(metrics_replacements=replacements,
            minimum_interval_seconds=vb['minimum_interval_seconds'])
        if 'heartbeat_replacements' in va or 'heartbeat_replacements' in vb:
            if 'heartbeat_replacements' not in va or 'heartbeat_replacements' not in vb:
                raise ValueError('Heartbeat accounting changed')
            publications['heartbeat_replacements']=delta(va['heartbeat_replacements'],vb['heartbeat_replacements'])
        if 'heartbeat_refreshes' in va or 'heartbeat_refreshes' in vb:
            if 'heartbeat_refreshes' not in va or 'heartbeat_refreshes' not in vb:
                raise ValueError('Heartbeat refresh accounting changed')
            publications['heartbeat_refreshes']=delta(va['heartbeat_refreshes'],vb['heartbeat_refreshes'])
        for field in sqm.IO_FIELDS+('emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes'):
            if field in va and field in vb:
                publications[field]=delta(va[field],vb[field])
        if 'write_bytes' in va or 'write_bytes' in vb:
            publications['write_bytes']={k:delta(va['write_bytes'][k],vb['write_bytes'][k])
                                         for k in sqm.WRITE_BYTES}
    calls={k:delta(pa['native_command_counts'][k],pb['native_command_counts'][k]) for k in COMMANDS}
    load=None
    def traffic_sums(row):
        values=row.get('traffic_sample_sum_milli_mbps')
        if (type(values) is not list or len(values)!=2 or
                any(type(v) is not int or not 0<=v<=min(2**53-1,row['samples_total']*100000000)
                    for v in values)):
            raise ValueError('Invalid interval traffic accounting')
        return values
    if 'traffic_sample_sum_milli_mbps' in a and 'traffic_sample_sum_milli_mbps' in b:
        sums=[delta(x,y) for x,y in zip(traffic_sums(a),traffic_sums(b))]
        if max(sums)>samples*100000000:
            raise ValueError('Inconsistent interval traffic accounting')
        load=[round(v/samples/1000,3) for v in sums]
    wall=None
    if pa['native_command_wall_seconds'] is not None and pb['native_command_wall_seconds'] is not None:
        # Use original unrounded cumulative values, not projected lifetime
        # averages. A completion can belong to a command started before
        # the first endpoint; wall times may overlap and are not CPU time.
        wall={k:round(delta(a['subprocess_wall_seconds_total'][k],
                           b['subprocess_wall_seconds_total'][k]),6) for k in COMMANDS}
    observation=None
    oa,ob=(sample_projection(v,v['updated_at']).get('observation') for v in (a,b))
    if oa is not None and ob is not None:
        counts={k:delta(oa.get(k,0),ob.get(k,0)) for k in
                ('full_samples','idle_samples','low_demand_samples')}
        if sum(counts.values())!=samples or counts['full_samples']<sample_writes:
            raise ValueError('Inconsistent interval observation counts')
        observation=dict(counts,telemetry_only_percent=round(
            100*(counts['idle_samples']+counts['low_demand_samples'])/samples,2))
    return dict(schema=1,ok=True,installed_commit=key[3],installed_version=key[4],
        interval_seconds=round(elapsed,3),samples=samples,writes=writes,confirmed_gains=gains,
        **({'rate_writes':write_counts} if write_counts is not None else {}),
        **({'native_light':native} if native is not None else {}),
        **({'publication':publications} if publications is not None else {}),
        cpu_seconds=round(cpu,6),cpu_percent_of_one_core=round(cpu/elapsed*100,2),
        native_command_counts=calls,native_commands_per_second=round(sum(calls.values())/elapsed,3),
        native_calls_per_sample=round(sum(calls.values())/samples,3),
        native_calls_per_sample_by_command={k:round(v/samples,3) for k,v in calls.items()},
        native_command_wall_seconds=wall,
        traffic_sample_mean_mbps=load,
        samples_per_minute=round(samples*60/elapsed,2),observation=observation,
        nominal_icmp_request_kbit_per_second=round((calls['ping']+(native or {}).get('echo_sent',0))*84*8/elapsed/1000,4),
        initial_limit_mbps=pair(a.get('limit_mbps')),final_limit_mbps=pair(b.get('limit_mbps')),
        note='Same broker session counter deltas, including any pauses and reaped child CPU. Traffic mean is over successful measured samples, not elapsed time or byte totals. Not a matched-load benchmark. No extra network traffic or session identifiers exported.')


def process_rows(raw,pids,*,uids=None):
    """Fixed ps projection; keep start identity private, not in report."""
    if type(raw) is not bytes or not 0<len(raw)<=4096:
        raise ValueError('Invalid process observation')
    uids=dict.fromkeys(pids,0) if uids is None else uids
    if set(uids)!=set(pids):
        raise ValueError('Invalid process UID scope')
    rows={}
    for line in raw.decode('ascii').splitlines():
        fields=line.split(maxsplit=5)
        if len(fields)!=6 or not all(re.fullmatch(r'[0-9]{1,12}',v) for v in fields[:5]):
            raise ValueError('Invalid process row')
        pid,ppid,uid,rss,vsz=map(int,fields[:5])
        start=' '.join(fields[5].split())
        if (pid not in pids or pid in rows or uid!=uids[pid] or not 0<rss<=vsz<=2**40 or
                not re.fullmatch(r'[A-Za-z]{3} [A-Za-z]{3} +[0-9]{1,2} [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}',start)):
            raise ValueError('Unverified process row')
        rows[pid]=dict(ppid=ppid,start=start,rss_kib=rss,vsz_kib=vsz)
    if set(rows)!=set(pids):
        raise ValueError('Missing process observation')
    return rows


def descriptor_count(raw,pid):
    """Count numeric descriptors, not cwd/root/text or path rows."""
    if type(raw) is not bytes or not 0<len(raw)<=1048576:
        raise ValueError('Invalid descriptor observation')
    lines=raw.splitlines()
    if not lines or lines[0].split()[:4]!=[b'PID',b'COMM',b'FD',b'T']:
        raise ValueError('Invalid descriptor header')
    seen=set()
    pseudo=set()
    for line in lines[1:]:
        fields=line.split(maxsplit=4)
        if len(fields)<4 or fields[0]!=str(pid).encode('ascii'):
            raise ValueError('Unverified descriptor row')
        fd=fields[2]
        if re.fullmatch(rb'[0-9]{1,10}',fd):
            value=int(fd)
            if value in seen or value>2**31-1 or len(seen)>=8192:
                raise ValueError('Invalid descriptor number')
            seen.add(value)
        elif fd in (b'cwd',b'root',b'jail',b'text',b'ctty',b'trace'):
            if fd in pseudo:
                raise ValueError('Repeated descriptor metadata')
            pseudo.add(fd)
        else:
            raise ValueError('Unknown descriptor row')
    if not seen:
        raise ValueError('No numeric descriptors observed')
    return len(seen)


def worker_identity_receipt(state=STATE):
    """Read the existing private receipt; do not take the service lock."""
    from contrib.experimental import service_identity
    fd=os.open(state,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
            raise ValueError('Unsafe identity directory')
        row=service_identity.read_record(fd)
        if row is None or row['phase']!='owned' or not 1500<=row['uid']<=1999:
            raise ValueError('No selected worker identity')
        if not os.path.samestat(info,Path(state).lstat()):
            raise ValueError('Identity directory replaced')
        return row
    finally:
        os.close(fd)


def process_resources(key,*,run=subprocess.run,worker_receipt=None):
    """Read selected privileged processes and optionally a single controller candidate."""
    broker,supervisor=key[1:3]
    if (any(type(v) is not int or not 1<v<=2**31-1 for v in (broker,supervisor)) or
            broker==supervisor):
        raise ValueError('Invalid resource process identity')
    roles=[('broker',broker),('supervisor',supervisor)]
    pids=(broker,supervisor)
    uids=dict.fromkeys(pids,0)
    def command(argv):
        result=run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=3,
            close_fds=True,check=True,env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin',
                                         'LC_ALL':'C','TZ':'UTC'})
        return result.stdout
    def select_worker(uid):
        raw=command(('/usr/bin/pgrep','-P',str(broker),'-u',str(uid)))
        if type(raw) is not bytes or not re.fullmatch(rb'[1-9][0-9]{0,9}\n?',raw):
            raise ValueError('No unique controller candidate')
        pid=int(raw)
        if not 1<pid<=2**31-1 or pid in (broker,supervisor):
            raise ValueError('Invalid controller candidate')
        return pid
    receipt=None
    if worker_receipt is not None:
        receipt=worker_receipt()
        from contrib.experimental import service_identity
        service_identity.valid_record(receipt)
        if receipt['phase']!='owned' or not 1500<=receipt['uid']<=1999:
            raise ValueError('No selected worker identity')
        worker=select_worker(receipt['uid'])
        pids=(*pids,worker)
        roles.append(('controller',worker))
        uids[worker]=receipt['uid']
    def observe():
        rows=process_rows(command(('/bin/ps','-p',','.join(map(str,pids)),
            '-o','pid=','-o','ppid=','-o','uid=','-o','rss=','-o','vsz=','-o','lstart=')),pids,uids=uids)
        if rows[broker]['ppid']!=supervisor or (receipt is not None and rows[worker]['ppid']!=broker):
            raise ValueError('Broker parent changed')
        return rows
    before=observe()
    counts={pid:descriptor_count(command(('/usr/bin/procstat','-f',str(pid))),pid)
            for pid in pids}
    after=observe()
    def identity(rows):
        return tuple((rows[pid]['ppid'],rows[pid]['start']) for pid in pids)
    if identity(before)!=identity(after):
        raise ValueError('Process identity changed')
    private_identity=identity(after)
    if receipt is not None:
        if select_worker(receipt['uid'])!=worker or worker_receipt()!=receipt:
            raise ValueError('Controller candidate or identity receipt changed')
        private_identity=(*private_identity,(worker,receipt['uid'],receipt['gid'],receipt['nonce']))
    return private_identity,{role:dict(rss_kib=after[pid]['rss_kib'],vsz_kib=after[pid]['vsz_kib'],
        open_descriptors=counts[pid]) for role,pid in roles}


def resource_snapshot(*,capture=interval_snapshot,observe=process_resources,expected=None):
    first=capture()
    if expected is not None and first[0][3]!=expected:
        raise WatchIdentityChanged('Installed commit mismatch')
    identity,resources=observe(first[0])
    last=capture()
    if last[0]!=first[0]:
        raise WatchIdentityChanged('Installed session changed during resource observation')
    if last[1]['updated_at']<first[1]['updated_at']:
        raise ValueError('Measurement timestamp regressed')
    return last,identity,resources


def rss_trend(series):
    """Compare four consecutive hourly medians, ignoring isolated spikes."""
    if len(series)<16:
        return None
    tail=series[-16:]
    medians=[sum(sorted(tail[i:i+4])[1:3])/2 for i in range(0,16,4)]
    steps=[b-a for a,b in zip(medians,medians[1:])]
    return dict(hourly_medians_kib=medians,change_kib=sum(steps),
                sustained=min(steps)>=512 and sum(steps)>=4096)


def rss_long_growth(hourly):
    """First and last six-hour medians plus persistence across the run."""
    def center(values):
        group=sorted(values)
        return (group[2]+group[3])/2
    if len(hourly)<18:
        raise ValueError('Short RSS series')
    start,end=center(hourly[:6]),center(hourly[-6:])
    delta=end-start
    rising=sum(a<b for a,b in zip(hourly,hourly[1:]))
    return dict(first_six_median_kib=start,last_six_median_kib=end,
                median_growth_kib=delta,rising_hours=rising,
                sustained_growth=delta>=4096 and 4*rising>=3*(len(hourly)-1))


def watch_progress(expected,slot,missed,points,counters,degraded,*,adjacent=False):
    """Numeric partial evidence only. Never a completed watch or a resume token."""
    span,cpu,count=(b-a for a,b in zip(points[0][0],points[-1][0]))
    def delta(name):
        # Do not interpolate absent accounting or carry a total across a gap.
        if missed or any(row[name] is None for row in counters):
            return None
        return counters[-1][name]-counters[0][name]
    recent=None
    if adjacent:
        keys={k for k in counters[-1] if counters[-1][k] is not None and counters[-2][k] is not None}
        if {'full_samples','fallbacks','recoveries'}<=keys:
            window=observation_costs(points[-2:],counters[-2:],degraded[-2:],keys)
            label,values=next(iter(window.items()))
            recent=dict(group=label,**values)
    return dict(schema=1,kind='watch_progress',partial=True,installed_commit=expected,
                recent_interval=recent,
                scheduled_minutes=slot*15,observations=len(points),missed=missed,
                elapsed_seconds=round(span,2),samples=count,
                cpu_percent_one_core=round(100*cpu/span,3) if span else None,
                samples_per_minute=round(count*60/span,2) if span else None,
                broker_rss_kib=points[-1][1]['broker']['rss_kib'],
                native_degraded_observations=sum(degraded),
                changes={k:delta(k) for k in ('ipfw','route','netstat','fallbacks','recoveries',
                                              'metrics_replacements','heartbeat_replacements')})


def emit_progress(row):
    print(json.dumps(row,separators=(',',':'),allow_nan=False),file=sys.stderr,flush=True)


def observation_costs(points,counters,degraded,totals):
    """Classify whole adjacent intervals, only for uninterrupted watches."""
    groups={}
    tracked=tuple('bytes_'+k for k in sqm.WRITE_BYTES)+(
        'emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes')
    outputs=tuple(k for k in sqm.IO_FIELDS if k.endswith('_oublock'))
    for i in range(1,len(points)):
        span,cpu,count=(b-a for a,b in zip(points[i-1][0],points[i][0]))
        delta={k:counters[i][k]-counters[i-1][k] for k in totals}
        full=delta['full_samples']
        if full>count:
            raise ValueError('Invalid interval observation count')
        affected=degraded[i-1] or degraded[i] or delta['fallbacks'] or delta['recoveries']
        key=('affected' if affected else 'mostly_telemetry' if 5*full<count else
             'mostly_full' if 5*full>=4*count else 'mixed')
        group=groups.setdefault(key,dict(intervals=0,seconds=0.,cpu=0.,samples=0,
                                         sums=dict.fromkeys(totals,0)))
        group['intervals']+=1
        group['seconds']+=span
        group['cpu']+=cpu
        group['samples']+=count
        for k,v in delta.items():
            group['sums'][k]+=v
    for group in groups.values():
        summed=group.pop('sums')
        span=group['seconds']
        count=group['samples']
        cpu=group.pop('cpu')
        group.update(seconds=round(span,3),cpu_percent_one_core=round(100*cpu/span,3),
            cpu_ms_per_sample=round(1000*cpu/count,3),
            full_sample_percent=round(100*summed['full_samples']/count,3),
            calls_per_second={k:round(summed[k]/span,4) for k in COMMANDS if k in summed})
        if all(k in summed for k in COMMANDS):
            group['commands_per_second']=round(sum(summed[k] for k in COMMANDS)/span,4)
        if all(k in summed for k in tracked):
            group['tracked_bytes_per_sample']=round(sum(summed[k] for k in tracked)/count,2)
        if outputs and all(k in summed for k in outputs):
            group['output_blocks_per_1000_samples']=round(sum(summed[k] for k in outputs)*1000/count,3)
        if 'metrics_replacements' in summed:
            group['metrics_per_hour']=round(3600*summed['metrics_replacements']/span,2)
    return groups


def resource_watch(hours,expected,*,capture=None,clock=time.monotonic,sleep=time.sleep,
                   progress=None):
    """Fixed quarter-hour observations. Hold only bounded numeric data in RAM."""
    if type(hours) is not int or hours not in (1,24,48,72,168) or not re.fullmatch('[a-f0-9]{40}',expected or ''):
        raise ValueError('Invalid watch')
    if capture is None:
        def capture():
            return resource_snapshot(capture=lambda:interval_snapshot(watch=True),expected=expected)
    start=clock()
    first=None
    points=[]
    missed=0
    alerts=[]
    counters=[]
    degraded=[]
    milestones=[]
    last_slot=None
    def gap(reason):
        if progress is not None and (i==1 or i%4==0):
            progress(dict(schema=1,kind='watch_gap',partial=True,installed_commit=expected,
                scheduled_minutes=i*15,observations=len(points),missed=missed,reason=reason))
    for i in range(4*hours+1):
        due=start+i*900
        if i:
            sleep(max(0,due-clock()))
        if clock()-due>60:
            missed+=1
            gap('late')
            continue
        try:
            (key,m),identity,resources=capture()
            if key[3]!=expected or (first is not None and first!=(key,identity)):
                raise WatchIdentityChanged('Watch session changed')
        except WatchIdentityChanged:
            if progress is not None:
                progress(dict(schema=1,kind='watch_stopped',partial=True,installed_commit=expected,
                    scheduled_minutes=i*15,observations=len(points),missed=missed,reason='identity_changed'))
            raise
        except (OSError,ValueError,subprocess.SubprocessError):
            if not i:
                raise
            missed+=1
            gap('capture')
            continue
        first=(key,identity)
        if type(m['samples_total']) is not int:
            raise ValueError('Invalid watch sample count')
        values=(m['worker_elapsed_seconds'],m['worker_cpu_seconds'],m['samples_total'])
        if (any(type(v) not in (int,float) or not 0<=v<=2**53-1 for v in values)
                or points and (values[0]<=points[-1][0][0] or values[1]<points[-1][0][1]
                               or values[2]<=points[-1][0][2])):
            raise ValueError('Invalid watch counters')
        native=m.get('native_light') or {}
        pub=sqm.project_publication(m) or {}
        commands=m.get('subprocess_calls_total') or {}
        current={k:pub.get(k) for k in ('metrics_replacements','heartbeat_replacements','heartbeat_refreshes')}
        current.update({k:pub.get(k) for k in sqm.IO_FIELDS+('emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes')})
        current.update({'bytes_'+k:pub.get('write_bytes',{}).get(k) for k in sqm.WRITE_BYTES})
        current.update({k:native.get(k) for k in ('fallbacks','recoveries','rounds','load_rounds','echo_sent','echo_matched','echo_c_rounds','echo_io_rounds','long_rule_checks')})
        current.update({k:native.get(k) for k in ('route_cpu_us','shaper_cpu_us','echo_cpu_us',
                                                  'rule_reads','rule_checks','shaper_fast_reads','route_entries','route_entry_checks',
                                                  'light_route_sets','light_cli_sets','route_sets')})
        observation=m.get('observation')
        current['full_samples']=observation.get('full_samples') if type(observation) is dict else None
        sums=m.get('traffic_sample_sum_milli_mbps')
        if sums is not None and (type(sums) is not list or len(sums)!=2 or
                any(type(x) is not int or not 0<=x<=values[2]*100000000 for x in sums)):
            raise ValueError('Invalid watch traffic')
        current.update(traffic_down=sums[0] if sums else None,traffic_up=sums[1] if sums else None)
        current.update({k:commands.get(k) for k in COMMANDS})
        for name,value in current.items():
            previous=counters[-1][name] if counters else None
            if value is not None and (type(value) is not int or not 0<=value<2**53 or
                                      previous is not None and value<previous):
                raise ValueError('Invalid watch accounting')
        counters.append(current)
        degraded.append(native.get('state')!='active' or bool(native.get('shaper_cli') or native.get('echo_cli')))
        if (native.get('state')!='active' or native.get('shaper_cli') or native.get('echo_cli')
                or native.get('fallbacks')!=counters[0]['fallbacks']):
            if 'native_review' not in alerts:
                alerts.append('native_review')
        points.append((values,resources))
        # Reuse successful scheduled reads, without new kernel calls or timers.
        if progress is not None and (i==1 or i%4==0):
            progress(watch_progress(expected,i,missed,points,counters,degraded,adjacent=last_slot==i-1))
        last_slot=i
        if i in (96,192,288,672):
            span,used,count=(b-a for a,b in zip(points[0][0],values))
            milestones.append(dict(hours=i//4,elapsed_seconds=round(span,2),missed=missed,
                cpu_percent_one_core=round(100*used/span,3),samples_per_minute=round(count*60/span,2),
                broker_rss_kib=resources['broker']['rss_kib'],
                supervisor_rss_kib=resources['supervisor']['rss_kib'],
                review=bool(alerts or missed or span<i*900-60 or used*100>5*span or count*60<50*span)))
    if len(points)<2:
        raise ValueError('Insufficient observations')
    if missed:
        alerts.append('incomplete')
    trends={}
    for role in ('broker','supervisor'):
        trends[role]={}
        trend=None if missed else rss_trend([r[role]['rss_kib'] for _,r in points])
        if trend:
            trends[role]['rss_recent']=trend
            if trend['sustained']:
                alerts.append(role+'_rss_sustained')
        if not missed and len(points)>=97:
            # Drop startup and compare complete, non-overlapping hourly windows.
            rss=[r[role]['rss_kib'] for _,r in points[5:]]
            hourly=[sum(sorted(rss[j:j+4])[1:3])/2 for j in range(0,len(rss),4)]
            growth=hourly[-1]-hourly[0]
            pattern=rss_long_growth(hourly)
            if pattern['sustained_growth']:
                alerts.append(role+'_rss_long_growth')
            trends[role]['rss_after_warmup']=dict(hours=len(hourly),change_kib=growth,
                kib_per_hour=round(growth/(len(hourly)-1),2),
                **pattern)
        for field in ('rss_kib','vsz_kib','open_descriptors'):
            series=[r[role][field] for _,r in points]
            trends[role][field]=dict(first=series[0],last=series[-1],peak=max(series),
                                    change=series[-1]-series[0])
            if field=='rss_kib':
                ordered=sorted(series)
                trends[role][field].update(median_kib=(ordered[(len(series)-1)//2]+ordered[len(series)//2])/2,
                    p95_kib=ordered[math.ceil(.95*len(series))-1],peak_above_start_kib=max(series)-series[0])
            threshold={'rss_kib':8192,'open_descriptors':4}.get(field)
            if threshold and min(series[-3:])-series[0]>=threshold:
                alerts.append(role+'_'+field+'_growth')
    elapsed,cpu,samples=(b-a for a,b in zip(points[0][0],points[-1][0]))
    # Omit incomplete series rather than treating missing observations as zero.
    totals={k:counters[-1][k]-counters[0][k] for k in counters[0]
            if all(row[k] is not None for row in counters)}
    costs=dict(deltas=totals,prior_fallbacks=counters[0]['fallbacks'],
               cpu_ms_per_sample=round(cpu*1000/samples,3),
               note='Observed interval only. Replacements count metrics and heartbeat files, not physical disk writes.')
    if not missed and 'fallbacks' in totals and 'recoveries' in totals:
        if 'full_samples' in totals:
            costs['observation_windows']=observation_costs(points,counters,degraded,totals)
            costs['observation_scope']=('Quarter-hours grouped by full sample share (<20%, 20 to <80%, >=80%). '
                'Degraded endpoints or fallback/recovery changes take priority. Not link utilization. '
                'Logical bytes and OS blocks are not physical writes.')
        # Keep whole adjacent intervals. No interpolation through missed
        # captures or attribution of CPU seconds to individual faults.
        groups={}
        for i in range(1,len(points)):
            changed=any(counters[i][k]!=counters[i-1][k] for k in ('fallbacks','recoveries'))
            key='affected' if changed or degraded[i-1] or degraded[i] else 'quiet'
            bucket=groups.setdefault(key,[0,0.,0.,0,0])
            bucket[0]+=1
            for j,(a,b) in enumerate(zip(points[i-1][0],points[i][0]),1):
                bucket[j]+=b-a
            if all(k in totals for k in COMMANDS):
                bucket[4]+=sum(counters[i][k]-counters[i-1][k] for k in COMMANDS)
        costs['fallback_windows']={key:dict(intervals=n,seconds=round(span,3),samples=count,
            cpu_percent_one_core=round(100*used/span,3),cpu_ms_per_sample=round(1000*used/count,3),
            commands_per_sample=round(calls/count,3) if all(k in totals for k in COMMANDS) else None)
            for key,(n,span,used,count,calls) in groups.items()}
        costs['fallback_scope']='Quarter-hour windows with a counter change or degraded endpoint. Includes unrelated work and traffic.'
    if 'full_samples' in totals:
        if totals['full_samples']>samples:
            raise ValueError('Invalid full observation count')
        costs['full_sample_percent']=round(totals['full_samples']*100/samples,3)
    if 'traffic_down' in totals and 'traffic_up' in totals:
        traffic=[totals[k] for k in ('traffic_down','traffic_up')]
        if max(traffic)>samples*100000000:
            raise ValueError('Invalid watch traffic delta')
        costs['mean_mbps']=[round(n/samples/1000,3) for n in traffic]
    if all(k+'_cpu_us' in totals for k in ('route','shaper','echo')):
        costs['adapter_cpu_us_per_sample']={k:round(totals[k+'_cpu_us']/samples,3)
                                           for k in ('route','shaper','echo')}
        costs['adapter_cpu_ms_per_hour']={k:round(totals[k+'_cpu_us']*3.6/elapsed,3)
                                           for k in ('route','shaper','echo')}
        if cpu>0:
            costs['adapter_cpu_share_percent']={k:round(totals[k+'_cpu_us']/(cpu*10000),4)
                                                for k in ('route','shaper','echo')}
        costs['adapter_scope']='Timed broker thread sections only. Excludes command children and waits.'
    # Compare independent CLI checks to fresh adapter observations.
    # Exclude strict transactions and never infer counts from absent fields.
    for key,checks,reads in (('shaper','rule_checks','rule_reads'),
                             ('boundary','route_entry_checks','route_entries'),
                             ('light','light_cli_sets','light_route_sets')):
        if checks in totals and reads in totals:
            if totals[checks]>totals[reads]:
                raise ValueError('Inconsistent watch references')
            if totals[reads]:
                costs[key+'_reference_percent']=round(100*totals[checks]/totals[reads],3)
    if 'echo_io_rounds' in totals and 'echo_sent' in totals and totals['echo_sent']:
        if 3*totals['echo_io_rounds']>totals['echo_sent']:
            raise ValueError('Inconsistent watch transport')
        costs['native_io_percent']=round(300*totals['echo_io_rounds']/totals['echo_sent'],3)
    if 'echo_sent' in totals and 'ping' in totals and totals['echo_sent']+totals['ping']:
        costs['native_probe_percent']=round(100*totals['echo_sent']/(totals['echo_sent']+totals['ping']),3)
        costs['probe_scope']='Native echo sends and CLI ping invocations. Not a packet loss estimate.'
    if 'rounds' in totals and 'load_rounds' in totals and totals['rounds']>0:
        if totals['load_rounds']<=totals['rounds']:
            costs['native_load_share_percent']=round(totals['load_rounds']*100/totals['rounds'],2)
    if 'heartbeat_refreshes' in totals:
        costs['heartbeat_refreshes_per_hour']=round(3600*totals['heartbeat_refreshes']/elapsed,2)
    if {'metrics_replacements','heartbeat_replacements'}<=totals.keys():
        costs['combined_replacements_per_hour']=round(3600*(
            totals['metrics_replacements']+totals['heartbeat_replacements'])/elapsed,2)
    if all('bytes_'+k in totals for k in sqm.WRITE_BYTES):
        payload=sum(totals['bytes_'+k] for k in sqm.WRITE_BYTES)
        costs['broker_mib_per_hour_by_sink']={k:round(totals['bytes_'+k]*3600/elapsed/1048576,5)
                                               for k in sqm.WRITE_BYTES}
        costs['broker_bytes_by_sink']={k:totals['bytes_'+k] for k in sqm.WRITE_BYTES}
        costs['broker_bytes_per_sample']=round(payload/samples,2)
        costs.update(broker_payload_bytes=payload,broker_payload_mib_per_hour=round(
            payload*3600/elapsed/1048576,3),
            byte_scope='Completed broker atomic JSON and recent history. Excludes logs, supervisor and physical storage overhead.')
    for field in sqm.IO_FIELDS+('fallbacks','recoveries'):
        if field in totals:
            costs[field+'_per_hour']=round(3600*totals[field]/elapsed,3)
    if any(field in totals for field in sqm.IO_FIELDS):
        costs['io_scope']='getrusage block counters per process group. OS units, no physical byte conversion.'
    extra=('emit_bytes','supervisor_atomic_bytes','supervisor_emit_bytes')
    if 'broker_payload_bytes' in costs and all(k in totals for k in extra):
        costs['tracked_mib_per_hour']=round((payload+sum(totals[k] for k in extra))*3600/elapsed/1048576,3)
        costs['tracked_scope']='Broker payload plus supervisor atomic JSON and both emit streams. Logical bytes only.'
    if all(k in totals for k in COMMANDS):
        costs['commands_per_sample']=round(sum(totals[k] for k in COMMANDS)/samples,3)
        costs['command_calls_per_1000_samples']={k:round(totals[k]*1000/samples,3) for k in COMMANDS}
        costs['command_calls_per_minute']={k:round(totals[k]*60/elapsed,3) for k in COMMANDS}
        costs['most_frequent_command']=max(COMMANDS,key=totals.get) if any(totals[k] for k in COMMANDS) else None
    for direction,suffix in (('input','_inblock'),('output','_oublock')):
        fields=[k for k in sqm.IO_FIELDS if k.endswith(suffix)]
        if fields and all(k in totals for k in fields):
            costs[direction+'_ops_per_1000_by_role']={
                k[:-len(suffix)]:round(totals[k]*1000/samples,3) for k in fields}
    outputs=[k for k in sqm.IO_FIELDS if k.endswith('_oublock')]
    if outputs and all(k in totals for k in outputs):
        costs['output_blocks_per_1000_samples']=round(sum(totals[k] for k in outputs)*1000/samples,3)
        costs['output_scope']='Process resource counters. No conversion to physical device bytes.'
        costs['output_blocks_per_hour']=round(sum(totals[k] for k in outputs)*3600/elapsed,3)
    if elapsed<hours*3600-60:
        alerts.append('short_span')
    if cpu*100/elapsed>5:
        alerts.append('cpu_budget')
    if samples*60/elapsed<50:
        alerts.append('low_cadence')
    return dict(schema=1,ok=True,installed_commit=expected,installed_version=first[0][4],
                hours=hours,milestones=milestones,observations=len(points),missed=missed,resources=trends,watch_costs=costs,
                cpu_percent_one_core=round(cpu*100/elapsed,3),samples_per_minute=round(samples*60/elapsed,2),
                state='review' if alerts else 'within_budget',alerts=alerts,
                note='Sampled broker and supervisor only. Growth flags do not prove a leak. Gaps may hide events.')


def resource_report(seconds,expected=None,*,capture=resource_snapshot,sleep=time.sleep):
    """Optional two-endpoint resource trend, not a continuous leak detector."""
    if seconds is not None and (type(seconds) is not int or not 10<=seconds<=300):
        raise ValueError('Interval must be 10–300 seconds')
    first=capture()
    key=first[0][0]
    if expected is not None and key[3]!=expected:
        raise ValueError('Installed commit mismatch')
    result=dict(schema=1,ok=True,installed_commit=key[3],installed_version=key[4],
                resources=first[2])
    if seconds is not None:
        sleep(seconds)
        second=capture()
        if first[1]!=second[1]:
            raise ValueError('Resource process identity changed')
        result=interval_delta(first[0],second[0])
        result['resources']=second[2]
        result['resource_delta']={role:{k:second[2][role][k]-first[2][role][k]
            for k in ('rss_kib','vsz_kib','open_descriptors')} for role in first[2]}
    result['resource_note']=('Broker, supervisor and single controller candidate; diagnostic UID/parent match, not proof of Capsicum or executable identity. ' if 'controller' in result['resources'] else 'Broker and supervisor only; excludes isolated worker. ')+'Excludes other children and kernel allocations. RSS includes shared pages; endpoints are sequential, not atomic. A delta is not proof of a leak. No paths, process IDs, start times or network probes exported.'
    return result


def interval_report(seconds,expected=None,*,capture=interval_snapshot,sleep=time.sleep):
    if type(seconds) is not int or not 10<=seconds<=300:
        raise ValueError('Interval must be 10–300 seconds')
    first=capture()
    if expected is not None and first[0][3]!=expected:
        raise ValueError('Installed commit mismatch')
    sleep(seconds)
    return interval_delta(first,capture())


def compare_intervals(first,second):
    """Compare two saved interval reports without touching router state."""
    def scalar(n,cap=10**12):
        if type(n) not in (int,float) or not 0<=n<=cap:
            raise ValueError('Invalid interval field')
        return n

    def summary(row):
        if (type(row) is not dict or row.get('ok') is not True or
                type(row.get('schema')) is not int or row['schema']!=1 or
                not re.fullmatch(r'[0-9a-f]{40}',row['installed_commit']) or
                not re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+(?:-rc[0-9]+)?',row['installed_version'])):
            raise ValueError('Missing candidate identity')
        seconds=scalar(row['interval_seconds'],600)
        samples=row['samples']
        if seconds<5 or type(samples) is not int or not 1<=samples<=10000:
            raise ValueError('Invalid interval length')
        counts=row['native_command_counts']
        if set(counts)!=set(COMMANDS) or any(type(v) is not int or not 0<=v<=10**7 for v in counts.values()):
            raise ValueError('Invalid commands')
        traffic=row['traffic_sample_mean_mbps']
        if type(traffic) is not list or len(traffic)!=2:
            raise ValueError('Unknown workload')
        native=row['native_light']
        if native['start_state']!='active' or native['end_state']!='active' or scalar(native['fallbacks']) or native.get('partial_cli',False) is not False:
            raise ValueError('Different backend')
        metrics=scalar(row['publication']['metrics_replacements'])
        if metrics>samples:
            raise ValueError('Invalid publication')
        heartbeat=row['publication'].get('heartbeat_replacements')
        io={}
        if 'write_bytes' in row['publication']:
            sinks=row['publication']['write_bytes']
            if (type(sinks) is not dict or sinks.keys()!=sqm.WRITE_BYTES.keys() or
                    any(type(v) is not int or not 0<=v<=2**53-1 for v in sinks.values())):
                raise ValueError('Invalid interval payload')
            io={k+'_bytes_per_sample':round(v/samples,4) for k,v in sinks.items()}
            io['broker_bytes_per_sample']=round(sum(sinks.values())/samples,4)
        return dict(**io,heartbeat_per_minute=None if heartbeat is None else round(scalar(heartbeat)*60/seconds,2),
            netstat_per_sample=round(counts['netstat']/samples,4),
            ifconfig_per_sample=round(counts['ifconfig']/samples,4),
            ping_per_sample=round(counts['ping']/samples,4),
            version=row['installed_version'],commit=row['installed_commit'],seconds=seconds,
            mean_mbps=[scalar(v,100000) for v in traffic],
            telemetry_pct=scalar(row['observation']['telemetry_only_percent'],100),
            cpu_ms_per_sample=round(1000*scalar(row['cpu_seconds'])/samples,4),
            commands_per_sample=round(sum(counts.values())/samples,4),
            route_per_sample=round(counts['route']/samples,4),
            ipfw_per_sample=round(counts['ipfw']/samples,4),
            samples_per_minute=round(samples*60/seconds,2),
            metrics_per_minute=round(metrics*60/seconds,2),
            writes=scalar(row['writes']))

    a,b=summary(first),summary(second)
    flags=[]
    if min(a['seconds'],b['seconds'])<60:
        flags.append('short_window')
    if max(a['seconds'],b['seconds'])>1.2*min(a['seconds'],b['seconds']):
        flags.append('different_duration')
    if abs(a['telemetry_pct']-b['telemetry_pct'])>5:
        flags.append('different_sample_mix')
    if any(abs(x-y)>max(1,.15*max(x,y)) for x,y in zip(a['mean_mbps'],b['mean_mbps'])):
        flags.append('different_load')
    if a['writes']!=b['writes']:
        flags.append('different_writes')
    if min(a['samples_per_minute'],b['samples_per_minute'])<50:
        flags.append('low_cadence')
    fields=('cpu_ms_per_sample','commands_per_sample','route_per_sample','ipfw_per_sample',
            'samples_per_minute','metrics_per_minute')
    fields+=('netstat_per_sample','ifconfig_per_sample','ping_per_sample')
    if None not in (a['heartbeat_per_minute'],b['heartbeat_per_minute']):
        fields+=('heartbeat_per_minute',)
    if 'broker_bytes_per_sample' in a and 'broker_bytes_per_sample' in b:
        fields+=('broker_bytes_per_sample',)+tuple(k+'_bytes_per_sample' for k in sqm.WRITE_BYTES)
    alerts=[]
    if not flags:
        for field in ('cpu_ms_per_sample','commands_per_sample','metrics_per_minute','heartbeat_per_minute'):
            if field in fields and b[field]>1.1*a[field]:
                alerts.append(field)
    return dict(schema=1,ok=True,before=a,after=b,review=flags,
        increases_over_10_percent=None if flags else alerts,
        delta={k:round(b[k]-a[k],4) for k in fields},
        cpu_change_percent=None if flags or not a['cpu_ms_per_sample'] else
            round((b['cpu_ms_per_sample']/a['cpu_ms_per_sample']-1)*100,2),
        note='After minus before. Logical broker bytes only. Short windows may miss archive batches. Session reports cannot prove identical workloads.')


def _observation_comparison(first,second):
    """Match complete quarter-hour groups. Never mix degraded and clean windows."""
    labels=('mostly_telemetry','mixed','mostly_full','affected')
    def checked(report):
        rows=report.get('watch_costs',{}).get('observation_windows')
        if rows is None:
            return {}
        if type(rows) is not dict or not rows or not set(rows)<=set(labels):
            raise ValueError('Invalid observation groups')
        result={}
        for label,row in rows.items():
            if type(row) is not dict:
                raise ValueError('Invalid observation group')
            n=row['intervals']
            if type(n) is not int or not 1<=n<=4*report['hours']:
                raise ValueError('Invalid observation count')
            metrics={key:row[key] for key in ('full_sample_percent','cpu_ms_per_sample',
                'metrics_per_hour','tracked_bytes_per_sample','output_blocks_per_1000_samples') if key in row}
            calls=row.get('calls_per_second',{})
            if type(calls) is not dict or not set(calls)<=set(COMMANDS):
                raise ValueError('Invalid observation commands')
            metrics.update({k+'_per_second':v for k,v in calls.items()})
            if (any(type(v) not in (int,float) or not 0<=v<2**53 for v in metrics.values())
                    or metrics.get('full_sample_percent',101)>100):
                raise ValueError('Invalid observation cost')
            result[label]=(n,metrics)
        if sum(n for n,_ in result.values())!=4*report['hours']:
            raise ValueError('Partial observation groups')
        return result
    old,new=checked(first),checked(second)
    out={}
    for label in labels:
        if label not in old and label not in new:
            continue
        a,x=old.get(label,(None,{}))
        b,y=new.get(label,(None,{}))
        reason=('missing_group' if a is None or b is None else
                'affected' if label=='affected' else
                'short_group' if min(a,b)<4 else
                'different_mix' if abs(x['full_sample_percent']-y['full_sample_percent'])>10 else 'matched')
        out[label]=dict(intervals=[a,b],reason=reason,
            delta={k:round(y[k]-v,5) for k,v in x.items() if k in y} if reason=='matched' else None)
    return out


def compare_watches(first,second):
    # Allow RC12 reports without payload counters. Never impute zero.
    def summary(row):
        if (type(row) is not dict or row.get('ok') is not True or
                type(row.get('schema')) is not int or row['schema']!=1 or
                not re.fullmatch(r'[0-9a-f]{40}',row['installed_commit']) or
                not re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+(?:-rc[0-9]+)?',row['installed_version']) or
                type(row['hours']) is not int or row['hours'] not in (1,24,48,72,168) or
                type(row['missed']) is not int or row['missed']!=0 or
                type(row['observations']) is not int or row['observations']!=4*row['hours']+1 or
                row['state'] not in ('review','within_budget') or type(row['alerts']) is not list or
                'short_span' in row['alerts'] or 'incomplete' in row['alerts']):
            raise ValueError('Incomplete watch')
        values={k:row[k] for k in ('cpu_percent_one_core','samples_per_minute')}
        costs=row.get('watch_costs',{})
        if type(costs) is not dict:
            raise ValueError('Invalid watch costs')
        resources=row.get('resources',{})
        if type(resources) is not dict:
            raise ValueError('Invalid resource summary')
        for role in ('broker','supervisor'):
            resource=resources.get(role,{})
            if type(resource) is not dict:
                raise ValueError('Invalid process summary')
            if 'rss_kib' in resource:
                rss=resource['rss_kib']
                if type(rss) is not dict:
                    raise ValueError('Invalid RSS summary')
                for field in ('p95_kib','peak','median_kib'):
                    if field in rss:
                        values[role+'_rss_'+('peak_kib' if field=='peak' else field)]=rss[field]
            if 'rss_after_warmup' in resource:
                warm=resource['rss_after_warmup']
                if type(warm) is not dict:
                    raise ValueError('Invalid RSS trend')
                if 'hours' in warm:
                    if type(warm['hours']) is not int or row['hours']<24 or warm['hours']!=row['hours']-1:
                        raise ValueError('Invalid RSS window')
                    values[role+'_rss_hours']=warm['hours']
                for edge in ('first','last'):
                    field=edge+'_six_median_kib'
                    if field in warm:
                        values[role+'_rss_'+field]=warm[field]
        for direction,suffix in (('input','_inblock'),('output','_oublock')):
            field=direction+'_ops_per_1000_by_role'
            if field in costs:
                roles=costs[field]
                if type(roles) is not dict or set(roles)!={k[:-len(suffix)] for k in sqm.IO_FIELDS if k.endswith(suffix)}:
                    raise ValueError('Invalid block operation breakdown')
                for role,n in roles.items():
                    values[role+'_'+direction+'_ops_per_1000_samples']=n
        if 'full_sample_percent' in costs:
            v=costs['full_sample_percent']
            if type(v) not in (int,float) or not 0<=v<=100:
                raise ValueError('Invalid full observation share')
            values['full_sample_percent']=v
        for metric in ('shaper_reference_percent','boundary_reference_percent',
                       'light_reference_percent','native_io_percent'):
            if metric in costs:
                value=costs[metric]
                if type(value) not in (int,float) or not 0<=value<=100:
                    raise ValueError('Invalid native coverage')
                values[metric]=value
        if 'native_probe_percent' in costs:
            v=costs['native_probe_percent']
            if type(v) not in (int,float) or not 0<=v<=100:
                raise ValueError('Invalid probe mix')
            values['native_probe_percent']=v
        if 'command_calls_per_1000_samples' in costs:
            calls=costs['command_calls_per_1000_samples']
            if type(calls) is not dict or set(calls)!=set(COMMANDS):
                raise ValueError('Invalid normalized command counts')
            for name in COMMANDS:
                values[name+'_calls_per_1000_samples']=calls[name]
        if 'command_calls_per_minute' in costs:
            calls=costs['command_calls_per_minute']
            if type(calls) is not dict or set(calls)!=set(COMMANDS):
                raise ValueError('Invalid command breakdown')
            for name in COMMANDS:
                values[name+'_calls_per_minute']=calls[name]
        if 'broker_mib_per_hour_by_sink' in costs:
            sinks=costs['broker_mib_per_hour_by_sink']
            if type(sinks) is not dict or set(sinks)!=set(sqm.WRITE_BYTES):
                raise ValueError('Invalid broker byte counters')
            for name in sqm.WRITE_BYTES:
                values[name+'_mib_per_hour']=sinks[name]
        if 'adapter_cpu_us_per_sample' in costs:
            adapters=costs['adapter_cpu_us_per_sample']
            if type(adapters) is not dict or set(adapters)!={'echo','route','shaper'}:
                raise ValueError('Invalid adapter costs')
            for name in ('echo','route','shaper'):
                values[name+'_cpu_us_per_sample']=adapters[name]
        for k in ('heartbeat_refreshes_per_hour','cpu_ms_per_sample','commands_per_sample','combined_replacements_per_hour','output_blocks_per_hour',
                  'broker_bytes_per_sample','output_blocks_per_1000_samples',
                  'broker_payload_mib_per_hour','tracked_mib_per_hour')+tuple(
                      field+'_per_hour' for field in sqm.IO_FIELDS+('fallbacks','recoveries')):
            if k in costs:
                values[k]=costs[k]
        if any(type(n) not in (int,float) or not 0<=n<2**53 for n in values.values()):
            raise ValueError('Invalid cost')
        return values
    a,b=summary(first),summary(second)
    if first['hours']!=second['hours']:
        raise ValueError('Watch durations differ')
    workloads=[r.get('watch_costs',{}).get('mean_mbps') for r in (first,second)]
    for pair in workloads:
        if pair is not None and (type(pair) is not list or len(pair)!=2 or
                any(type(v) not in (int,float) or not 0<=v<=100000 for v in pair)):
            raise ValueError('Invalid watch workload')
    workload='unknown' if None in workloads else ('different' if any(
        abs(x-y)>max(1,.15*max(x,y)) for x,y in zip(*workloads)) else 'similar')
    mix_delta=(round(b['full_sample_percent']-a['full_sample_percent'],3)
               if 'full_sample_percent' in a and 'full_sample_percent' in b else None)
    if mix_delta is not None and abs(mix_delta)>10:
        workload='different'
    # Compare like-for-like growth after the first hour. A higher
    # startup footprint is independent of growth during the watch.
    memory={}
    for role in ('broker','supervisor'):
        keys=[role+'_rss_'+field for field in ('hours','first_six_median_kib','last_six_median_kib')]
        if workload!='similar' or not all(k in a and k in b for k in keys):
            memory[role]=None
            continue
        hours,start,end=keys
        previous=a[end]-a[start]
        current=b[end]-b[start]
        memory[role]=dict(hours=a[hours],before_growth_kib=previous,
            after_growth_kib=current,delta_growth_kib=current-previous)
    regressions=[]
    for key in ('cpu_percent_one_core','commands_per_sample','combined_replacements_per_hour',
                'broker_payload_mib_per_hour','tracked_mib_per_hour','broker_rss_p95_kib','broker_bytes_per_sample','output_blocks_per_1000_samples'):
        if key in a and key in b and b[key]-a[key]>max(.15*a[key],.5 if key=='cpu_percent_one_core' else 0):
            regressions.append(key)
    if workload=='similar':
        # Flag multi-hour shifts separately from instantaneous peaks.
        for role in ('broker','supervisor'):
            key=role+'_rss_last_six_median_kib'
            if key in a and key in b and b[key]-a[key]>max(4096,.15*a[key]):
                regressions.append(key)
        # Only paired counters on comparable workloads. Avoid raising
        # review on small absolute fluctuations or absent adapter data.
        # A drop in one sink can hide a regression in another. Keep
        # logical bytes and OS block operations in their original units.
        for name in sqm.WRITE_BYTES:
            key=name+'_mib_per_hour'
            if key in a and key in b and b[key]-a[key]>max(.25,.20*a[key]):
                regressions.append(key)
        for field in sqm.IO_FIELDS:
            if field.endswith('_oublock'):
                key=field.removesuffix('_oublock')+'_output_ops_per_1000_samples'
                if key in a and key in b and b[key]-a[key]>max(10,.20*a[key]):
                    regressions.append(key)
        for key in ('route_cpu_us_per_sample','shaper_cpu_us_per_sample','echo_cpu_us_per_sample'):
            if key in a and key in b and b[key]-a[key]>max(50,.20*a[key]):
                regressions.append(key)
        if 'native_probe_percent' in a and 'native_probe_percent' in b and a['native_probe_percent']-b['native_probe_percent']>10:
            regressions.append('native_probe_percent')
        if 'native_io_percent' in a and 'native_io_percent' in b and a['native_io_percent']-b['native_io_percent']>10:
            regressions.append('native_io_percent')
        for name in COMMANDS:
            key=name+'_calls_per_1000_samples'
            if key in a and key in b and b[key]-a[key]>max(50,.2*a[key]):
                regressions.append(key)
            metric=name+'_calls_per_minute'
            if metric in a and metric in b and b[metric]-a[metric]>max(3,.2*a[metric]):
                regressions.append(metric)
    if b['samples_per_minute']<.9*a['samples_per_minute']:
        regressions.append('samples_per_minute')
    savings={k:round((a[k]-b[k])*100/a[k],3) for k in
             ('cpu_ms_per_sample','cpu_percent_one_core','commands_per_sample','combined_replacements_per_hour',
              'tracked_mib_per_hour','broker_payload_mib_per_hour','output_blocks_per_hour',
              'broker_bytes_per_sample','output_blocks_per_1000_samples',
              'broker_rss_p95_kib','supervisor_rss_p95_kib',
              'broker_rss_last_six_median_kib','supervisor_rss_last_six_median_kib',
              'echo_cpu_us_per_sample','route_cpu_us_per_sample','shaper_cpu_us_per_sample')+tuple(
                  name+suffix for name in COMMANDS for suffix in ('_calls_per_minute','_calls_per_1000_samples'))
             +tuple(name+'_mib_per_hour' for name in sqm.WRITE_BYTES)
             +tuple(role+'_'+direction+'_ops_per_1000_samples'
                    for direction in ('input','output') for role in ('broker','children','supervisor'))
             if workload=='similar' and k in a and k in b and a[k]>0}
    # Do not let a change in sampling cadence masquerade as cheaper
    # measurement. A missing command breakdown stays unknown, including
    # when only one report predates per-sample accounting.
    focus=('ipfw','route','netstat')
    keys=tuple(k+'_calls_per_1000_samples' for k in focus)
    complete=all(k in a and k in b for k in keys)
    comparable=complete and workload=='similar'
    impact=dict(commands=list(focus),comparable=comparable,
                reason='missing_breakdown' if not complete else
                       'workload_'+workload if not comparable else 'matched')
    if comparable:
        old=sum(a[k] for k in keys)
        new=sum(b[k] for k in keys)
        impact.update(before_per_1000=round(old,3),after_per_1000=round(new,3),
                      avoided_per_1000=round(old-new,3),
                      avoided_by_command_per_1000={name:round(a[k]-b[k],3)
                                                   for name,k in zip(focus,keys)},
                      savings_percent=round(100*(old-new)/old,3) if old else None,
                      increased=[name for name,k in zip(focus,keys) if b[k]>a[k]])
    # Keep the original three-command view for existing consumers.
    # A shift back to ping or ifconfig must count in the overall verdict.
    overall=dict(comparable=comparable,reason=impact['reason'])
    if comparable:
        deltas={name:round(a[name+'_calls_per_1000_samples']-
                           b[name+'_calls_per_1000_samples'],3) for name in COMMANDS}
        overall.update(avoided_per_1000=round(sum(deltas.values()),3),
                       avoided_by_command_per_1000=deltas,
                       increased=[name for name in COMMANDS if deltas[name]<0])
    resources=dict(scope='Per 1000 samples, before minus after. Payload and OS block counts are not physical disk bytes.')
    for source,label,factor in (
            ('cpu_ms_per_sample','cpu_seconds',1),
            ('broker_bytes_per_sample','broker_payload_kib',1000/1024),
            ('output_blocks_per_1000_samples','output_blocks',1)):
        resources[label]=(round((a[source]-b[source])*factor,4)
                          if workload=='similar' and source in a and source in b else None)
    review=(workload!='similar' or bool(regressions) or
            any(r['state']=='review' or bool(r['alerts']) for r in (first,second)))
    # Do not award a win for fewer polls, unknown payload or a partial
    # command breakdown. Report trade-offs even below alert thresholds.
    outcome='review' if review else 'insufficient_data'
    if not review and comparable and all(resources[k] is not None for k in
                                         ('cpu_seconds','broker_payload_kib','output_blocks')):
        gains=(resources['cpu_seconds'],resources['broker_payload_kib'],
               resources['output_blocks'],impact['avoided_per_1000'],overall['avoided_per_1000'])
        outcome=('unchanged' if not any(gains) else 'lower_cost' if min(gains)>=0
                 else 'higher_cost' if max(gains)<=0 else 'tradeoff')
    return dict(schema=1,ok=True,hours=first['hours'],regressions=regressions,
        observation_comparison=_observation_comparison(first,second),
        cost_outcome=outcome,rss_growth_comparison=memory,
        command_impact=impact,all_command_impact=overall,resource_impact=resources,
        savings_percent=savings,
        workload=workload,mean_mbps=workloads,full_sample_delta_points=mix_delta,
        versions=[r['installed_version'] for r in (first,second)],
        review_required=review,
        commits=[r['installed_commit'] for r in (first,second)],
        relative_percent={k:round((b[k]-a[k])*100/a[k],3) for k in a if k in b and a[k]>0},
        before=a,after=b,delta={k:round(b[k]-a[k],4) for k in a if k in b},
        note='After minus before. Traffic mixes may differ. Only shared metrics have deltas.')


def _comparison_object(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError('Duplicate comparison field')
    return result


def _comparison_number(token):
    number=float(token)
    if not math.isfinite(number):
        raise ValueError('Nonfinite comparison number')
    return number


def compare_stream(stream,*,watches=False):
    decoder=json.JSONDecoder(object_pairs_hook=_comparison_object,
                             parse_constant=_comparison_number,parse_float=_comparison_number)
    if watches:
        data=stream.read(131073)
        if len(data)>131072:
            raise ValueError('Oversize watch input')
        text=data.decode('utf-8').strip()
        before,end=decoder.raw_decode(text)
        after=decoder.decode(text[end:].lstrip())
        return compare_watches(before,after)
    rows=[]
    for _ in range(2):
        data=stream.readline(65537)
        if not data or len(data)>65536:
            raise ValueError('Expected two bounded compact reports')
        rows.append(decoder.decode(data.decode('utf-8')))
    if stream.read(1):
        raise ValueError('Unexpected trailing input')
    return compare_intervals(*rows)


def device_window(stream,device,seconds,count):
    """Read one bounded FreeBSD iostat -x capture. Never launch a process."""
    if (type(device) is not str or not re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]{0,30}',device)
            or type(seconds) is not int or not 1<=seconds<=300
            or type(count) is not int or not 2<=count<=361):
        raise ValueError('Invalid device window')
    raw=stream.read(262145)
    if len(raw)>262144 or not raw.endswith(b'\n'):
        raise ValueError('Incomplete device capture')
    header=None
    rows=0
    totals=[0.]*4
    peak=0.
    pending=False
    for line in raw.decode('ascii').splitlines():
        fields=line.split()
        if not fields or line.strip()=='extended device statistics':
            continue
        if fields[0]=='device':
            if (pending or fields[:5]!=['device','r/s','w/s','kr/s','kw/s'] or
                    len(fields)!=len(set(fields)) or (header is not None and header!=fields)):
                raise ValueError('Incompatible device columns')
            header=fields
            pending=True
            continue
        if (header is None or fields[0]!=device or len(fields)!=len(header) or
                any(not re.fullmatch(r'[0-9]{1,14}(?:\.[0-9]{1,9})?',v) for v in fields[1:])):
            raise ValueError('Unexpected device row')
        pending=False
        rows+=1
        if rows==1:
            continue  # since boot
        for i,v in enumerate(fields[1:5]):
            totals[i]+=float(v)
        peak=max(peak,float(fields[4]))
    if rows!=count or pending:
        raise ValueError('Device sample count mismatch')
    reads,writes,kr,kw=(round(n/(rows-1),4) for n in totals)
    return dict(ok=True,schema=1,device=device,intervals=rows-1,nominal_seconds=seconds*(rows-1),
                reads_per_second=reads,writes_per_second=writes,read_kib_s=kr,write_kib_s=kw,
                peak_interval_write_kib_s=peak,estimated_write_mib=round(totals[3]*seconds/1024,4),
                scope='Device-wide rounded rates over nominal intervals. Includes other processes. '
                      'Guest I/O does not measure host storage or SSD wear.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare-watches',action='store_true',help='two complete watch JSON reports on stdin')
    parser.add_argument('--compare-intervals',action='store_true',help='offline comparison of two compact interval reports on stdin')
    parser.add_argument('--compact',action='store_true')
    parser.add_argument('--restart-review',action='store_true',
                        help='read-only rc policy and receipt hints, requires --expect-commit')
    parser.add_argument('--brief',action='store_true',help='short status projection; interval reports unchanged')
    parser.add_argument('--expect-commit',help='exact installed source commit; exit 2 on mismatch')
    parser.add_argument('--interval-seconds',type=int,help='read-only 10–300 second same-session counter comparison')
    parser.add_argument('--resources',action='store_true',
                        help='opt-in selected broker/supervisor RSS, VSZ and numeric descriptor observation')
    parser.add_argument('--include-controller',action='store_true',
                        help='also select a unique dedicated-UID direct controller child')
    parser.add_argument('--watch-progress',action='store_true',
                        help='flush partial JSON lines to stderr at start, 15 minutes and hourly')
    parser.add_argument('--watch-hours',type=int,choices=(1,24,48,72,168),
                        help='foreground resource trend, one read per 15 min, requires --expect-commit')
    parser.add_argument('--device-window',nargs=3,metavar=('DEVICE','SECONDS','COUNT'),
                        help='offline single-device FreeBSD iostat -x capture from stdin, including boot row')
    args=parser.parse_args()
    if args.watch_progress and not args.watch_hours:
        parser.error('Progress requires --watch-hours')
    if args.restart_review and (not args.expect_commit or any(
            v is not None and v is not False for k,v in vars(args).items()
            if k not in ('restart_review','expect_commit','compact'))):
        parser.error('Restart review requires --expect-commit and a separate report')
    if args.device_window:
        if any(v is not None and v is not False for k,v in vars(args).items()
               if k not in ('device_window','compact')):
            parser.error('Separate device report only')
        device,seconds,count=args.device_window
        try:
            result=device_window(sys.stdin.buffer,device,int(seconds),int(count))
        except (ValueError,OSError):
            print(json.dumps(dict(ok=False,error='invalid_device_window')))
            return 2
        print(json.dumps(result,allow_nan=False,indent=None if args.compact else 2))
        return 0
    if args.watch_hours and (not args.expect_commit or args.interval_seconds is not None or
            args.brief or args.compare_intervals or args.resources or args.include_controller):
        parser.error('Watch requires a commit and a separate report')
    if args.compare_watches and (args.compare_intervals or args.watch_hours):
        parser.error('Choose a single comparison')
    if args.compare_intervals or args.compare_watches:
        if args.resources or args.include_controller or args.brief or args.expect_commit or args.interval_seconds is not None:
            parser.error('Offline comparison only accepts --compact')
        try:
            print(json.dumps(compare_stream(sys.stdin.buffer,watches=args.compare_watches),allow_nan=False,indent=None if args.compact else 2))
            return 0
        except (ValueError,TypeError,KeyError,RecursionError,OverflowError,OSError,AttributeError):
            print(json.dumps(dict(ok=False,error='invalid_or_incompatible_watches' if args.compare_watches else 'invalid_or_incompatible_intervals')))
            return 2
    if args.include_controller and not args.resources:
        parser.error('Controller resource observation requires --resources')
    if args.resources and args.brief:
        parser.error('Resource observation is separate from brief status')
    if args.expect_commit is not None and not re.fullmatch(r'[a-f0-9]{40}',args.expect_commit):
        parser.error('Expected a full lowercase Git commit SHA')
    if args.interval_seconds is not None and not 10<=args.interval_seconds<=300:
        parser.error('Interval must be 10–300 seconds')
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        print(json.dumps(dict(schema=1,error='native_root_report_required')))
        return 2
    try:
        if args.watch_hours or args.resources or args.interval_seconds is not None:
            if args.watch_hours:
                row=resource_watch(args.watch_hours,args.expect_commit,
                                   progress=emit_progress if args.watch_progress else None)
            elif args.resources:
                def observe(key):
                    return process_resources(key,worker_receipt=worker_identity_receipt if args.include_controller else None)
                row=resource_report(args.interval_seconds,args.expect_commit,
                    capture=lambda:resource_snapshot(observe=observe,expected=args.expect_commit))
            else:
                row=interval_report(args.interval_seconds,args.expect_commit)
            print(json.dumps(row,sort_keys=True,allow_nan=False,
                             separators=(',',':') if args.compact else None,
                             indent=None if args.compact else 2))
            return 0
        row=report(compact=args.compact or args.brief or args.restart_review)
        if args.restart_review:
            row['expected_commit_matches']=row['installed_commit']==args.expect_commit
            result=restart_review(row,STATE)
            print(json.dumps(result,sort_keys=True,allow_nan=False,indent=None if args.compact else 2))
            return 2 if not row['expected_commit_matches'] or row['report_version_matches'] is not True else 0
    except (OSError,ValueError,TypeError,KeyError,RecursionError,OverflowError,subprocess.SubprocessError):
        print(json.dumps(dict(schema=1,error='report_refused')))
        return 2
    if args.expect_commit is not None:
        row['expected_commit_matches']=row['installed_commit']==args.expect_commit
    row['soak']=soak_summary(row)
    if args.brief:
        row=brief_report(row)
        print(json.dumps(row,separators=(',',':'),sort_keys=True,allow_nan=False))
    elif args.compact:
        row['note']+=' Compact events are selected from the bounded log tail and may predate this session.'
        print(json.dumps(row,separators=(',',':'),sort_keys=True,allow_nan=False))
    else:
        print(json.dumps(row,indent=2,sort_keys=True,allow_nan=False))
    return 2 if row.get('expected_commit_matches') is False else 0


if __name__=='__main__':
    raise SystemExit(main())

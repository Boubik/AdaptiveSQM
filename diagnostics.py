#!/usr/bin/env python3
"""Read-only, bounded diagnostics. Do not expose raw logs or configuration."""
import argparse
from datetime import datetime, timezone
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
    'supervisor_stop_requested','supervisor_fatal','waiting_for_shaper','wan_wait_retry','wan_reconnect_wait',
    'wan_suspended','wan_unavailable','probe_quorum_missing','probe_quorum_restored','wan_readiness_restored',
    'baseline_cache','applied','probe_result','decrease_result','external_change','interrupted_probe_resolved',
    'watchdog_timeout','watchdog_recovery_timeout','recovery','restored','restore_failed',
    'active_finished','observe_finished','fatal','sample_error','metrics_error','history_error','history_recovered','availability_error',
    'isolated_runtime_fault','isolated_worker_exit','isolated_reload_recheck','isolated_configured_reset','isolated_wan_rebind','isolated_boot_recovery','isolated_boot_recovery_wait',
    'isolated_measurement_resync','isolated_controller_retry','isolated_worker_ready','isolated_worker_rotation','isolated_baseline',
    'isolated_learned_rates','isolated_rate_bounds','isolated_learned_decision','isolated_probe_rollback','isolated_calibration_recovery','isolated_calibration_checkpoint',
    'isolated_operating_checkpoint','isolated_operating_resume','isolated_native_light'))
LABEL=re.compile(r'[a-z][a-z0-9_]{0,63}\Z')
STAMP=re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\Z')

def num(x):
    try:
        return x if type(x) in (int,float) and math.isfinite(x) else None
    except OverflowError:
        return None

def project_event(row):
    if not isinstance(row,dict) or type(row.get('event')) is not str or row['event'] not in EVENTS:
        return None
    ts=row.get('ts')
    if not isinstance(ts,str) or not STAMP.fullmatch(ts):
        return None
    out=dict(ts=ts,event=row['event'])
    if row['event']=='isolated_native_light':
        reason=row.get('reason')
        outcome=row.get('outcome')
        if outcome=='active' and reason=='telemetry':
            fields=('rounds','direct_reads','parity_checks')
        elif outcome=='fallback' and reason=='setup':
            fields=()
        elif outcome in ('scheduled','fallback','recovered') and reason in (
                'counter','echo','quorum','wan','index','address','scope','route_lookup',
                'route_identity','route_cli','transition','bracket','shaper','native_epoch','native_read','cli_parity','transport','combined'):
            fields=('seconds',) if outcome=='scheduled' else ('rounds',)
        else:
            return None
        if any(type(row.get(k)) is not int or not 0<=row[k]<2**53 for k in fields):
            return None
        if outcome in ('fallback','scheduled') and reason=='transport' and (
                row.get('transport_phase') in ('open','probe','transition') and
                row.get('transport_kind') in ('buffer','network','timeout','busy','socket','timing','validation',
                                               'size','resources','endpoint','interrupted','descriptor','peer','permission','io')):
            out.update(transport_phase=row['transport_phase'],transport_kind=row['transport_kind'])
        return dict(out,outcome=outcome,reason=reason,**{k:row[k] for k in fields})
    if row['event']=='supervisor_stop_requested':
        reason=row.get('reason')
        if reason not in ('sigterm','sigint','stop_requested'):
            return None
        return dict(out,reason=reason)
    if row['event']=='supervisor_finished' and 'runtime_session' in row:
        # Project fixed lifecycle evidence only; never export session tokens,
        # process identifiers, raw exception data or signal sender guesses.
        reason,outcome,received,requested,fault,code=(row.get(k) for k in
            ('reason','outcome','stop_signal','requested_stop','fault','worker_status'))
        clean=('sigterm','sigint','stop_requested','finite_completed')
        failures=('watchdog_timeout','finite_budget_timeout','forced_kill',
                  'unresolved_recovery','broker_exit_nonzero','unexpected_broker_exit')
        if (type(fault) is not bool or type(requested) is not bool or
                outcome!=('fault' if fault else 'stopped') or
                reason not in (failures if fault else clean) or
                received not in (None,'sigterm','sigint') or
                (received is not None and not requested) or
                type(code) is not int or not -128<=code<=255 or
                (not fault and (code!=0 or
                 (reason=='finite_completed' and requested) or
                 (reason!='finite_completed' and (not requested or reason!=(received or 'stop_requested')))))):
            return None
        return dict(out,reason=reason,outcome=outcome,stop_signal=received,
                    requested_stop=requested,fault=fault,worker_status=code)
    if row['event'] in ('isolated_operating_checkpoint','isolated_operating_resume'):
        if row['event']=='isolated_operating_checkpoint' and row.get('outcome')=='storage_unavailable':
            return dict(out,outcome='storage_unavailable')
        if row['event']=='isolated_operating_resume' and row.get('outcome')=='deferred':
            if row.get('reason')!='evidence_freshness_expired' or row.get('retry_seconds')!=30:
                return None
            return dict(out,outcome='deferred',reason='evidence_freshness_expired',retry_seconds=30)
        outcomes=('saved',) if row['event']=='isolated_operating_checkpoint' else ('completed','interrupted')
        limit=row.get('limit_mbps')
        if (row.get('outcome') not in outcomes or type(limit) is not list or len(limit)!=2 or
                any(num(v) is None or not .001<=v<=sqm.TECH_MAX for v in limit)):
            return None
        return dict(out,outcome=row['outcome'],limit_mbps=limit)
    if row['event']=='isolated_boot_recovery_wait':
        if row.get('outcome')!='waiting' or row.get('reason') not in (
                'wan_interface_missing','wan_no_ipv4','probe_route_mismatch',
                'probe_quorum_lost','route_changed','evidence_freshness_expired'):
            return None
        return dict(out,outcome='waiting',reason=row['reason'])
    if row['event']=='isolated_controller_retry':
        if (row.get('outcome')!='waiting' or row.get('reason') not in
                ('worker_launch_resource','worker_launch_timeout','worker_launch_sigkill') or
                num(row.get('retry_seconds')) not in (2.,5.,15.,30.,60.,120.,300.)):
            return None
        return dict(out,outcome='waiting',reason=row['reason'],retry_seconds=row['retry_seconds'])
    if row['event']=='isolated_calibration_checkpoint':
        if row.get('outcome') not in ('saved','restored'):
            return None
        return dict(out,outcome=row['outcome'])
    if row['event']=='isolated_calibration_recovery':
        reason,outcome=(row.get(k) for k in ('reason','outcome'))
        if (reason not in ('probe_quorum_lost','counter_interval_short','counter_interval_long')+sqm.CONTROLLER_RECOVERY_REASONS or
                outcome not in ('preserved','relearn')):
            return None
        return dict(out,reason=reason,outcome=outcome)
    if row['event']=='isolated_probe_rollback':
        reason,outcome,direction=(row.get(k) for k in ('reason','outcome','direction'))
        before,after,limit=(row.get(k) for k in ('before_mbps','after_mbps','limit_mbps'))
        if (reason not in ('probe_quorum_lost',)+sqm.CONTROLLER_RECOVERY_REASONS or outcome!='completed' or direction not in ('down','up') or
                num(before) is None or num(after) is None or not .001<=after<before<=sqm.TECH_MAX or
                type(limit) is not list or len(limit)!=2 or
                any(num(v) is None or not .001<=v<=sqm.TECH_MAX for v in limit) or
                limit[('down','up').index(direction)]!=after):
            return None
        return dict(out,reason=reason,outcome=outcome,direction=direction,
                    before_mbps=before,after_mbps=after,limit_mbps=limit)
    if row['event']=='isolated_learned_decision':
        outcomes={'retained':('rollback_clean_load_ended','rollback_inconclusive'),
                  'revoked':('verified_reduction','advice_expired_or_out_of_bounds',
                             'rollback_demand_or_traffic_uncertain','rollback_uncertain_or_congested'),
                  'confirmed':('independent_gain',),
                  'lowered':('rollback_confirmed_step',)}
        outcome,reason,direction=(row.get(k) for k in ('outcome','reason','direction'))
        if (type(outcome) is not str or outcome not in outcomes or
                reason not in outcomes[outcome] or direction not in ('down','up') or
                type(row.get('writable')) is not bool):
            return None
        prior,hint,rate=(row.get(k) for k in ('prior_hint_mbps','hint_mbps','verified_rate_mbps'))
        if (not all(k in row for k in ('prior_hint_mbps','hint_mbps','verified_rate_mbps')) or
                any(v is not None and (num(v) is None or not .001<=v<=sqm.TECH_MAX)
                    for v in (prior,hint)) or
                num(rate) is None or not .001<=rate<=sqm.TECH_MAX or
                (outcome=='revoked' and (hint is not None or prior is None or prior<=rate)) or
                (outcome=='retained' and (prior is None or hint!=prior)) or
                (outcome=='confirmed' and hint!=rate) or
                (outcome=='lowered' and (prior is None or prior<=rate or hint!=rate))):
            return None
        return dict(out,direction=direction,outcome=outcome,reason=reason,
                    prior_hint_mbps=prior,hint_mbps=hint,verified_rate_mbps=rate,
                    writable=row['writable'])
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
    if row['event']=='isolated_rate_bounds':
        floor,limit,cap,auto=(row.get(k) for k in ('floor_mbps','limit_mbps','cap_mbps','cap_auto'))
        if (all(type(p) is list and len(p)==2 and all(
                type(v) in (int,float) and .001<=v<=sqm.TECH_MAX for v in p)
                for p in (floor,limit,cap)) and type(auto) is list and len(auto)==2 and
                all(type(v) is bool for v in auto) and
                all(lo<=r<=hi and (not a or hi==sqm.TECH_MAX)
                    for lo,r,hi,a in zip(floor,limit,cap,auto))):
            out.update(floor_mbps=floor,cap_mbps=cap,cap_auto=auto)
        else:
            return None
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
        stage=row.get('transaction_stage')
        if stage in ('authorization','prepare','pre_dispatch','dispatch','cancel','readback','settlement'):
            out['transaction_stage']=stage
        fn=row.get('function')
        line=row.get('line')
        kind=row.get('exception_type')
        if type(fn) is str and fn.isascii() and fn.isidentifier() and len(fn)<=80:
            out['function']=fn
        if type(line) is int and 1<=line<=100000:
            out['line']=line
        if kind in ('ValueError','RuntimeError','TimeoutError','EOFError','OSError',
                    'TypeError','NameError','AttributeError','KeyError','IndexError',
                    'AssertionError','MemoryError','FileNotFoundError','PermissionError',
                    'OtherError','EvidenceFreshnessExpired'):
            out['exception_type']=kind
    if row['event'] in ('history_error','history_recovered') and row.get('history_kind') in ('recent','archive'):
        out['history_kind']=row['history_kind']
    if type(row.get('accepted')) is bool: out['accepted']=row['accepted']
    if type(row.get('mixed_load')) is bool: out['mixed_load']=row['mixed_load']
    return out

PAUSE_REASONS=('probe_quorum_lost','wan_route_unavailable','config_lock_busy','firewall_reload_pending','controller_recovery')
PAUSE_BOUNDARIES=frozenset(('startup','preflight_ready','supervisor_started',
    'supervisor_finished','supervisor_fatal','isolated_runtime_fault','fatal',
    'restored','active_finished','observe_finished','isolated_configured_reset','isolated_wan_rebind','isolated_boot_recovery'))


def pause_history(events):
    """Pair only explicit pause events in this bounded log tail.

    These are observed regulation pauses, not WAN uptime or outage proof.
    Missing endpoints, session boundaries and backward wall time never
    produce an invented duration. No new probes or file writes.
    """
    result={reason:dict(completed=0,total_seconds=0.,last_seconds=None,
                        longest_seconds=None,incomplete=0) for reason in PAUSE_REASONS}
    pending=None
    previous=None
    unmatched=0
    last_reload=None
    def abandon():
        nonlocal pending
        if pending is not None:
            result['controller_recovery' if pending[0] in sqm.CONTROLLER_RECOVERY_REASONS else pending[0]]['incomplete']+=1
            pending=None
    for row in events:
        try:
            at=datetime.fromisoformat(row['ts'].replace('Z','+00:00'))
            if at.tzinfo is None:
                raise ValueError('missing offset')
            stamp=at.timestamp()
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,OSError):
            abandon()
            previous=None
            continue
        if previous is not None and stamp<previous:
            abandon()
        previous=stamp
        if row.get('event') in PAUSE_BOUNDARIES:
            abandon()
        if row.get('event')!='isolated_measurement_resync':
            continue
        reason=row.get('reason')
        outcome=row.get('outcome')
        if reason not in PAUSE_REASONS+sqm.CONTROLLER_RECOVERY_REASONS:
            # A different recovery cannot be paired with a previous pause.
            abandon()
            continue
        if outcome=='started':
            abandon()
            pending=(reason,stamp)
        elif outcome=='completed':
            if pending is None or pending[0]!=reason:
                abandon()
                unmatched+=1
                continue
            seconds=stamp-pending[1]
            if not 0<=seconds<=86400*30:
                abandon()
                unmatched+=1
                continue
            item=result['controller_recovery' if reason in sqm.CONTROLLER_RECOVERY_REASONS else reason]
            if reason=='firewall_reload_pending':
                # Use normalized UTC only, even when crossing local midnight.
                try:
                    last_reload=dict(started_at=datetime.fromtimestamp(pending[1],timezone.utc).isoformat(),
                                     completed_at=datetime.fromtimestamp(stamp,timezone.utc).isoformat(),
                                     seconds=round(seconds,1))
                except (ValueError,OverflowError,OSError):
                    last_reload=None
            item['completed']+=1
            item['total_seconds']+=seconds
            item['last_seconds']=seconds
            item['longest_seconds']=max(seconds,item['longest_seconds'] or 0.)
            pending=None
    abandon()
    for item in result.values():
        for key in ('total_seconds','last_seconds','longest_seconds'):
            if item[key] is not None:
                item[key]=round(item[key],1)
    return dict(reasons=result,unmatched_completions=unmatched,last_completed_firewall_reload=last_reload,
                note='Observed regulation pauses in bounded log tail, not WAN uptime. Unpaired events have no duration.')


def unique_fields(items):
    result={}
    for key,value in items:
        if key in result:
            raise ValueError('Duplicate diagnostic field')
        result[key]=value
    return result


def invalid_constant(value):
    raise ValueError('Nonfinite diagnostic constant')


def read_events(path=LOG):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022 or info.st_nlink!=1:
            raise ValueError('Unsafe log file')
        offset=max(0,info.st_size-MAX_BYTES)
        # A bounded tail can start exactly at a complete record. Inspect
        # one preceding byte so that record is not silently discarded.
        partial=False
        if offset:
            stream.seek(offset-1)
            partial=stream.read(1)!=b'\n'
        stream.seek(offset)
        data=stream.read(MAX_BYTES)
    lines=data.splitlines(keepends=True)
    if partial: lines=lines[1:]
    from collections import deque
    rows=deque(maxlen=MAX_EVENTS)
    for line in lines:
        if not line.endswith(b'\n') or len(line)>16384: continue
        try:
            item=project_event(json.loads(line,object_pairs_hook=unique_fields,
                                          parse_constant=invalid_constant))
            if item is not None: rows.append(item)
        except (ValueError,TypeError,OverflowError,RecursionError): continue
    tail=list(rows)
    return dict(schema=1,available=True,tail_bytes=len(data),tail_truncated=offset>0,
                events=tail,pause_history=pause_history(tail))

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

def fault_summary(state=Path('/var/db/adaptive_sqm')):
    """Historical evidence only. Never correlate by PID or timestamp alone."""
    def read(name,limit=4096):
        try:
            row=sqm.bounded_private_json(state/name,limit)
            return row if type(row) is dict else {}
        except (ValueError,OSError,RecursionError,OverflowError,TypeError):
            return {}

    def identity(row):
        session,pid,version=(row.get(k) for k in ('runtime_session','supervisor_pid','version'))
        if (type(session) is str and re.fullmatch('[a-f0-9]{64}',session) and
                type(pid) is int and pid>1 and type(version) is str and
                re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?',version)):
            return session,pid,version

    record=read('last-isolated-fault.json')
    key=identity(record)
    if not key or type(record.get('schema')) is not int or record['schema']!=1:
        return None
    raw=record.get('fault')
    if type(raw) is not dict or raw.get('event')!='isolated_runtime_fault':
        return None
    try:
        fault=project_event(raw)
        if not fault or 'reason' not in fault:
            return None
        datetime.fromisoformat(fault['ts'].replace('Z','+00:00'))
    except (ValueError,TypeError,OverflowError):
        return None
    status=read('status.json',16384)
    reported=identity(status) if status.get('runtime')=='isolated' else None
    fields=('ts','reason','module','exception_type','transaction_stage','function','line')
    result=dict(version=key[2],matches_reported_session=None if not reported else reported==key,
                fault={k:fault[k] for k in fields if k in fault})
    stop=read('last-isolated-stop.json')
    if (identity(stop)==key and stop.get('event')=='supervisor_finished' and
            type(stop.get('schema')) is int and stop['schema']==1):
        terminal=project_event(stop)
        if terminal and terminal.get('fault') is True:
            result['supervisor_reason']=terminal['reason']
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=('events','doctor','setup'))
    a=p.parse_args()
    try:
        result=read_events() if a.action=='events' else check(a.action)
    except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
        result=dict(schema=1,available=False)
    if a.action=='events':
        result['last_fault']=fault_summary()
    print(json.dumps(result,allow_nan=False))
    return 0

if __name__=='__main__':
    raise SystemExit(main())

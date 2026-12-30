#!/usr/bin/env python3
"""Fixed read-only configd entry point; never accepts request parameters."""
import json
import math
import re
import os
import time
import sys
from pathlib import Path
import adaptive_sqm as sqm

BETA_BUILD = None
STATE = Path('/var/db/adaptive_sqm')

def number(value):
    return value if type(value) in (int,float) and math.isfinite(value) else None

def pair(value):
    if not isinstance(value,(list,tuple)) or len(value)!=2:
        return [None,None]
    return [number(value[0]),number(value[1])]

def nonnegative(value):
    value=number(value)
    return value if value is not None and value>=0 else None


def ratio(a,b):
    a,b=nonnegative(a),nonnegative(b)
    return nonnegative(a/b) if a is not None and b is not None and b>0 else None


def activity_rates(row):
    v=sqm.activity_window(row)
    if v:
        ms,reads,writes,falls,returns=v[:5]
        out=dict(seconds=ms/1000,inputs=reads*60000/ms,outputs=writes*60000/ms,
                    fallbacks=falls,recoveries=returns)
        if len(v)>=9:
            out.update({k:n*60000/ms for k,n in zip(('rounds','load','rules','fast'),v[5:])})
        if len(v)>=11:
            out.update(native_sends=v[9]*1000/ms,ping_calls=v[10]*1000/ms)
        if len(v)>=11 and v[9]+v[10]:
            out.update(native_pct=100*v[9]/(v[9]+v[10]),cli_pct=100*v[10]/(v[9]+v[10]))
        if len(v)>=13:
            out.update(route_calls=v[11]*1000/ms,ipfw_calls=v[12]*1000/ms)
        if len(v)==15:
            out["total_calls"]=sum(v[10:15])*1000/ms
            out.update(ifconfig_calls=v[13]*1000/ms,netstat_calls=v[14]*1000/ms)
        return out


def resource_rates(row):
    values=sqm.resource_window(row)
    if not values:
        return None
    ms,cpu,payload,rss,route,shaper,echo=values
    return dict(seconds=ms/1000,payload_bytes=payload,cpu=cpu/(10*ms),payload=payload*3600000/(ms*1048576),
                peak=rss/1024,route=route/(10*ms),shaper=shaper/(10*ms),echo=echo/(10*ms))


def diagnostics(row):
    elapsed=nonnegative(row.get('worker_elapsed_seconds'))
    calls=row.get('subprocess_calls_total')
    calls=calls if isinstance(calls,dict) else {}
    names=('route','ifconfig','netstat','ping','ipfw')
    measured=(all(type(calls.get(k)) is int and 0<=calls[k]<=2**53-1 for k in names))
    return dict(activity=activity_rates(row),resources=resource_rates(row),native_calls_per_second=ratio(sum(calls[k] for k in names),elapsed) if measured else None,
                worker_elapsed_seconds=elapsed,
                cpu_core_fraction=ratio(row.get('worker_cpu_seconds'),elapsed),
                ipfw_calls_per_second=ratio(calls.get('ipfw'),elapsed),
                samples_total=nonnegative(row.get('samples_total')),
                missed_quorum_total=nonnegative(row.get('missed_quorum_total')),
                writes_total=nonnegative(row.get('writes_total')),
                rate_writes=sqm.project_rate_writes(row),
                native_light=sqm.project_native_light(row),
                publication=sqm.project_publication(row),
                independently_confirmed_gains=nonnegative(row.get('independently_confirmed_gains')))


def aggregate(row):
    data=row.get('aggregate')
    if not isinstance(data,dict) or not nonnegative(data.get('samples')):
        return None
    return dict(samples=nonnegative(data.get('samples')),
                delay_samples=nonnegative(data.get('delay_samples')),
                traffic_mean_mbps=pair(data.get('traffic_mean_mbps')),
                traffic_peak_mbps=pair(data.get('traffic_peak_mbps')),
                limit_min_mbps=pair(data.get('limit_min_mbps')),
                limit_max_mbps=pair(data.get('limit_max_mbps')),
                excess_rtt_peak_ms=nonnegative(data.get('excess_rtt_peak_ms')),
                raw_excess_rtt_peak_ms=nonnegative(data.get('raw_excess_rtt_peak_ms')))


def queue_projection(value):
    if not isinstance(value,dict):
        return None
    age=nonnegative(value.get('age_seconds'))
    dirs=value.get('directions')
    if age is None or age>7 or not isinstance(dirs,list) or len(dirs)!=2:
        return None
    keys=('queued_packets','queued_bytes','drop_delta','packet_delta','interval_seconds')
    return dict(age_seconds=age,directions=[
        {key:nonnegative(item.get(key)) for key in keys} if isinstance(item,dict) else None
        for item in dirs])


def episode_projection(value):
    if not isinstance(value,dict):
        return None
    keys=('completed','completed_seconds','last_seconds','longest_seconds','ongoing_seconds')
    return {key:nonnegative(value.get(key)) for key in keys}


def supervisor_status(state,now=None):
    """Best effort live status even when the worker is unavailable."""
    now=time.time() if now is None else now
    try:
        fd=sqm.history_file(Path(state)/'status.json',os.O_RDONLY)
        with os.fdopen(fd,'rb') as stream:
            data=stream.read(16385)
        if len(data)>16384: return None
        row=json.loads(data)
        phase=row.get('phase')
        age=now-row['updated_at']
        pid=row['supervisor_pid']
        if (row.get('version')!=sqm.VERSION or phase not in ('starting','waiting_wan','running') or
                not 0<=age<=30 or type(pid) is not int or pid<=1):
            return None
        os.kill(pid,0)
        reason=row.get('wait_reason')
        if reason not in ('setup_required','interface_discovery','shaper_readiness','route_readiness','counter_readiness',
                          'probe_quorum_pending','probe_quorum_lost','route_changed','wan_no_ipv4',
                          'probe_route_mismatch','route_check_failed','wan_unverified'): reason=None
        pause_reason=sqm.isolated_pause_reason(state,row,now)
        return dict(phase=phase,age_seconds=round(age,1),wait_reason=pause_reason or reason,
                    reconnect_wait=episode_projection(row.get('reconnect_wait')),
                    degraded=pause_reason is not None)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        return None


def regulation_projection(value):
    if not isinstance(value,dict) or not value:
        return None
    result={}
    for name,kinds in (('writes',sqm.RegulationEvidence.WRITE_KINDS),
                       ('probes',sqm.RegulationEvidence.PROBE_KINDS),
                       ('feedback',sqm.RegulationEvidence.FEEDBACK_KINDS)):
        source=value.get(name)
        source=source if isinstance(source,dict) else {}
        result[name]={key:pair(source.get(key)) for key in kinds}
    result['last_write_age_seconds']=nonnegative(value.get('last_write_age_seconds'))
    return result


def observation_projection(row):
    """Expose the last measurement scope, not a new native verification."""
    obs=row.get('observation')
    basic={'full_samples','idle_samples','last_full'}
    extended=basic|{'low_demand_samples','last_low_demand'}
    if type(obs) is not dict or set(obs) not in (basic,extended):
        return None
    full,idle,low=obs['full_samples'],obs['idle_samples'],obs.get('low_demand_samples',0)
    total=row.get('samples_total')
    last_full,last_low=obs['last_full'],obs.get('last_low_demand',False)
    if (type(total) is not int or not 1<=total<=sqm.ISOLATED_COUNTER_MAX or
            any(type(v) is not int or not 0<=v<=total for v in (full,idle,low)) or
            full+idle+low!=total or type(last_full) is not bool or type(last_low) is not bool or
            (last_full and last_low) or (full if last_full else low if last_low else idle)<1):
        return None
    return dict(last_kind='full' if last_full else 'low_demand' if last_low else 'idle',
                full_samples=full,idle_samples=idle,low_demand_samples=low,
                telemetry_only_percent=round(100*(idle+low)/total,2))


def project(row):
    """Do not export internal PIDs, IP addresses, config, journal or raw logs."""
    windows=row.get('latency_windows')
    windows=windows if isinstance(windows,dict) else {}
    stats=row.get('probe_stats')
    stats=stats if isinstance(stats,dict) else {}
    return dict(updated_at=number(row.get('updated_at')),
                learned_advice=sqm.project_learned_advice(row.get('learned_advice')),
                observation=observation_projection(row),
                aggregate=aggregate(row),
                bucket_start=nonnegative(row.get('bucket_start')),
                probe_increase_allowed=stats.get('increase_allowed') if type(stats.get('increase_allowed')) is bool else None,
                probe_attempts=nonnegative(stats.get('probe_attempts')),
                probe_no_reply_pct=nonnegative(stats.get('probe_no_reply_pct')),
                rtt_variation_ms=nonnegative(stats.get('rtt_variation_ms')),
                limit_mbps=pair(row.get('limit_mbps')),
                traffic_mbps=pair(row.get('traffic_mbps')),
                excess_rtt_ms=number(row.get('excess_rtt_ms')),
                raw_excess_rtt_ms=nonnegative(row.get('raw_excess_rtt_ms')),
                latency_p90_ms=[nonnegative(windows.get(key)) for key in ('rtt_p90_10s','rtt_p90_30s','rtt_p90_120s')],
                observed_capacity_mbps=pair(windows.get('observed_capacity_p90_15m')),
                sustained_latest_mbps=pair(windows.get('sustained_latest_mbps')),
                sustained_peak_15m_mbps=pair(windows.get('sustained_peak_15m_mbps')),
                sustained_age_seconds=pair(windows.get('sustained_age_seconds')),
                sustained_windows_15m=pair(windows.get('sustained_windows_15m')),
                sustained_decline=[x if type(x) is bool else None for x in windows['sustained_decline']] if isinstance(windows.get('sustained_decline'),list) and len(windows['sustained_decline'])==2 else [None,None],
                queue_stats=queue_projection(row.get('queue_stats')),
                quorum_episodes=episode_projection(row.get('quorum_episodes')),
                regulation_stats=regulation_projection(row.get('regulation_stats')),
                increase_scale=pair(windows.get('increase_scale')),
                diagnostics=diagnostics(row),
                baseline_ready=row.get('baseline_ready') is True,
                probe_quorum=row.get('probe_quorum') is True,
                probe_replies=number(row.get('probe_replies')),
                snapshot_interval_seconds=number(row.get('snapshot_interval_seconds')),
                profile=row.get('profile') if isinstance(row.get('profile'),str) and row['profile'] in sqm.PROFILES else None,
                mode=row.get('mode') if row.get('mode') in ('apply_service','observe') else None)

# Only locally projected JSON scalars, lists and dictionaries are encoded.
# Reuse encoder settings across batches, never cache a response or input.
_encode=json.JSONEncoder(allow_nan=False,separators=(',',':')).encode


def interval_cpu(rows,sample,now):
    """Last complete minute in the same broker session. Display only."""
    if not sample or len(rows)<2:
        return None
    a,b=rows[-2:]
    for row in (a,b,sample):
        if row.get('version')!=sqm.VERSION or row.get('mode')!='apply_service':
            return None
        for key in ('worker_pid','supervisor_pid'):
            if type(row.get(key)) is not int or row[key]<=1 or row[key]!=sample.get(key):
                return None
        for key in ('updated_at','worker_elapsed_seconds','worker_cpu_seconds','samples_total'):
            if nonnegative(row.get(key)) is None or row[key]>2**53-1:
                return None
            if row is sample and not a[key]<=b[key]<=sample[key]:
                return None
    duration=b['worker_elapsed_seconds']-a['worker_elapsed_seconds']
    if (55<=duration<=75 and 55<=b['updated_at']-a['updated_at']<=75 and
            0<=now-b['updated_at']<=90 and a['samples_total']<b['samples_total']):
        result=dict(percent=100*(b['worker_cpu_seconds']-a['worker_cpu_seconds'])/duration,
                    seconds=duration,ended=b['updated_at'])
        samples=b['samples_total']-a['samples_total']
        result['samples_per_minute']=60*samples/duration
        names=('route','ipfw','netstat','ping','ifconfig')
        counters=[r.get('subprocess_calls_total') for r in (a,b,sample)]
        if (all(type(c) is dict and all(type(c.get(k)) is int for k in names) for c in counters)
                and all(0<=counters[0][k]<=counters[1][k]<=counters[2][k]<=2**53-1 for k in names)):
            counts={k:counters[1][k]-counters[0][k] for k in names}
            result['commands_per_sample']=sum(counts.values())/samples
            result['commands']=counts
        return result


def overview(state=STATE,range_name='recent',*,_chunks=None):
    if range_name not in ('recent','live') and range_name not in sqm.ARCHIVE_RANGES:
        raise ValueError('Unknown overview range')
    sample=sqm.load_metrics(state,display_only=True)
    result=dict(schema=1,version=sqm.VERSION,available=sample is not None,
                sample=project(sample) if sample is not None else None,
                supervisor=supervisor_status(state),
                history_available=True,history=[],history_range=range_name,
                history_step_seconds=60 if range_name in ('recent','live') else sqm.ARCHIVE_RANGES[range_name][1])
    if BETA_BUILD is not None:
        result['beta_build']=BETA_BUILD
    if sample is not None:
        if sample.get('native_issue') in sqm.NATIVE_ISSUES:
            result['sample']['native_issue']=sample['native_issue']
        calls=sample.get('subprocess_calls_total')
        elapsed=sample.get('worker_elapsed_seconds')
        if result['sample']['diagnostics']['native_calls_per_second'] is not None:
            names=('ping','netstat','route','ifconfig','ipfw')
            detail=result['sample']['diagnostics']
            detail['command_rates']={name:ratio(calls[name],elapsed) for name in names}
            wall=sample.get('subprocess_wall_seconds_total')
            if (isinstance(wall,dict) and all(type(wall.get(k)) in (int,float)
                    and 0<=wall[k]<=10**10 and (calls[k] or wall[k]==0) for k in names)):
                detail['command_mean_ms']={k:ratio(wall[k]*1000,calls[k]) for k in names}
    if range_name=='live':
        result['history_available']=False
        return result
    try:
        result['availability_history']=sqm.availability_summary(state)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        result['availability_history']=None
    try:
        history=[]
        def consume(rows):
            # Preserve raw records in storage/diagnostics; only chart projection
            # selects the latest physical row for each exact timestamp.
            if range_name=='recent':
                latest={row['updated_at']:row for row in rows}
                rows=(latest.pop(stamp) for stamp in sorted(latest))
            # archive_document already proves strictly increasing, distinct
            # timestamps across all selected days. Skip a second sort.
            for raw in rows:
                point=project(raw)
                # Archive buckets may mix versions. Never label them with
                # the last writer or infer a missing historical version.
                version=raw.get('version')
                if (range_name=='recent' and point['diagnostics']['resources'] and
                        type(version) is str and len(version)<=32 and
                        re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){2}(?:-rc[0-9]{1,4})?',version)):
                    point['release']=version
                history.append(point)
                if _chunks is not None and len(history)==32:
                    _chunks.append(_encode(history)[1:-1])
                    history.clear()
        if range_name=='recent':
            rows=sqm.read_history(state,120)
            consume(rows)
            if BETA_BUILD is not None:
                result['interval_cpu']=interval_cpu(rows,sample,time.time())
        elif _chunks is None:
            consume(sqm.read_archive(state,range_name))
        else:
            for day in sqm.archive_days(state,range_name):
                consume(day)
                del day
        if _chunks is None:
            result['history']=history
        elif history:
            _chunks.append(_encode(history)[1:-1])
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        if _chunks is not None:
            _chunks.clear()
        result['history_available']=False
    return result

def main():
    if len(sys.argv)>2 or (len(sys.argv)==2 and sys.argv[1]!='live' and sys.argv[1] not in sqm.ARCHIVE_RANGES):
        return 2
    # Keep one bounded projected batch at a time. Finish validation
    # and encoding before sending any bytes to configd.
    chunks=[]
    data=overview(range_name=sys.argv[1] if len(sys.argv)==2 else 'recent',_chunks=chunks)
    del data['history']
    header=_encode(data)
    sys.stdout.write(header[:-1]+',"history":[')
    for i,chunk in enumerate(chunks):
        if i:
            sys.stdout.write(',')
        sys.stdout.write(chunk)
    sys.stdout.write(']}\n')
    return 0

if __name__=='__main__':
    sys.exit(main())

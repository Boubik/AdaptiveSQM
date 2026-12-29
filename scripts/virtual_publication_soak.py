"""Accelerated publisher replay. No firewall, sockets or installed state."""
from pathlib import Path
import argparse
import json
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'contrib/experimental')]
import adaptive_sqm as sqm
import isolated_telemetry as telemetry


def replay(hours,stress=False,compound=False,recoveries=False,*,bursts=False,advice=False,backoff=False):
    if backoff and (bursts or stress or compound or recoveries):
        raise ValueError("Backoff uses its own schedule")
    if bursts and (stress or compound or recoveries):
        raise ValueError('Burst cadence requires the ordinary pause schedule')
    now=sequence=minutes=archived=interruptions=0
    batches=largest=0
    peak_table=peak_expanded=0
    hourly=[]
    peak_pending=0
    rates_saved=progress_saved=saved=command_saved=signal_saved=total_saved=usage_saved=advice_saved=latency_saved=0
    payload={'heartbeat':0,'isolated-metrics.json':0}
    def sink(state,name,value,*,refresh=False):
        nonlocal rates_saved,progress_saved,saved,command_saved,signal_saved,total_saved,usage_saved,advice_saved,latency_saved
        # Model the supported private-fd path with unchanged session bytes.
        if refresh and name=='heartbeat' and payload[name]:
            return True
        if name=='isolated-metrics.json':
            metrics=value['metrics']
            named=sqm.expand_command_costs(metrics)
            if named is None or sqm.pack_command_costs(named)!=metrics:
                raise ValueError('Command costs round trip failed')
            if 'rates_v1' in metrics:
                packed_size=len(json.dumps(metrics,separators=(',',':')))
                metrics=dict(metrics,**{k:named[k] for k in sqm._RATES_V1})
                del metrics['rates_v1']
                rates_saved+=len(json.dumps(metrics,separators=(',',':')))-packed_size
            if 'progress_v1' in metrics:
                packed_size=len(json.dumps(metrics,separators=(',',':')))
                metrics=dict(metrics,**{k:named[k] for k in sqm._PROGRESS_V1})
                del metrics['progress_v1']
                progress_saved+=len(json.dumps(metrics,separators=(',',':')))-packed_size
            if 'latency_v1' in metrics:
                packed_size=len(json.dumps(metrics,separators=(',',':')))
                metrics=dict(metrics,**{k:named[k] for k in sqm._LATENCY_V1})
                del metrics['latency_v1']
                latency_saved+=len(json.dumps(metrics,separators=(',',':')))-packed_size
            if 'advice_v1' in metrics:
                packed_size=len(json.dumps(metrics,separators=(',',':')))
                metrics=dict(metrics,learned_advice=named['learned_advice'])
                del metrics['advice_v1']
                advice_saved+=len(json.dumps(metrics,separators=(',',':')))-packed_size
            compact=metrics
            if 'usage_v1' in metrics:
                compact=dict(metrics,**{k:named[k] for k in sqm._USAGE_V1})
                del compact['usage_v1']
                usage_saved+=len(json.dumps(compact,separators=(',',':')))-len(json.dumps(metrics,separators=(',',':')))
            prior=compact
            if 'totals_v1' in metrics:
                prior=dict(compact,rate_writes=named['rate_writes'],
                           traffic_sample_sum_milli_mbps=named['traffic_sample_sum_milli_mbps'])
                del prior['totals_v1']
                total_saved+=len(json.dumps(prior,separators=(',',':')))-len(json.dumps(compact,separators=(',',':')))
            previous=prior
            if 'signals_v1' in metrics:
                previous=dict(prior,probe_stats=named['probe_stats'],observation=named['observation'])
                del previous['signals_v1']
            size=len(json.dumps(previous,separators=(',',':')))
            command_saved+=len(json.dumps(named,separators=(',',':')))-size
            signal_saved+=size-len(json.dumps(prior,separators=(',',':')))
            expanded=sqm.project_publication(metrics)
            if expanded is None or sqm.pack_publication(expanded)!=metrics['publication']:
                raise ValueError('Publication round trip failed')
            saved+=len(json.dumps(expanded,separators=(',',':')))-len(
                json.dumps(metrics['publication'],separators=(',',':')))
            if named['probe_stats']['increase_allowed'] is not value['probe_quality']:
                raise ValueError('Inconsistent published probe guard')
        payload[name]+=len(json.dumps(value,separators=(',',':'),allow_nan=False).encode())
    def history(kind,writer,row,at):
        nonlocal minutes,archived,batches,largest
        if kind=='recent':
            minutes+=1
        else:
            batches+=1
            largest=max(largest,len(row))
            archived+=len(row)
    with tempfile.TemporaryDirectory() as state, \
            patch.object(sqm,'emit',lambda **kw:None), \
            patch.object(sqm,'publish_ephemeral_json',sink):
        pub=telemetry.Publisher(state,'f'*64,101,100,'performance',
            clock=lambda:now,metrics_interval=2,archive_batch=sqm.ARCHIVE_BATCH)
        pub.selected=lambda *args:True
        pub.write_history=history
        pub.light_stats['state']='active'
        # Slower sampling under load, with repeated full / light edges.
        for tick in range(hours*(2400 if bursts else 3600)):
            now=tick*1.5 if bursts else tick
            t=now%3600
            if not t:
                import resource
                hourly.append(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            phase=t%600 if stress else t
            wan,reload_at=(120,300) if stress else (1200,3000)
            if compound and phase in (wan+10,wan+20):
                # WAN still unavailable while configuration and reload overlap.
                pub.pause_notice('started','config_lock_busy' if phase==wan+10 else 'firewall_reload_pending')
                interruptions+=1
            if phase in (wan,reload_at):
                interruptions+=1
                pub.pause_notice('started','wan_route_unavailable' if phase==wan else 'firewall_reload_pending')
            if pub.paused:
                if phase not in (wan+30,reload_at+60):
                    continue
                pub.rebase()
            if recoveries and phase in (wan+35,wan+65):
                # Simulate adapter state transitions after the overlap.
                failed=phase==wan+35
                pub.light_stats['state']='wan' if failed else 'active'
                key='fallbacks' if failed else 'recoveries'
                pub.light_stats[key]=pub.light_stats.get(key,0)+1
            # Two minutes of otherwise healthy CLI fallback per hour.
            # No change to sampling, loss detection or recovery timing.
            transition=backoff and t in (900,1020)
            if transition:
                failed=t==900
                pub.light_stats['state']='wan' if failed else 'active'
                key='fallbacks' if failed else 'recoveries'
                pub.light_stats[key]=pub.light_stats.get(key,0)+1
            full=t%30<12 if bursts else 600<=t<2400
            sequence+=1
            row=dict(sequence=sequence,observed_rates_kbit=[206600,35300],
                     verified_rates_kbit=[206600,35300],traffic_mbps=[190.,5.] if full else [.1,.1],
                     raw_excess_ms=4.,excess_ms=2.,baseline_ready=True,probe_quality=not (compound and wan+30<=phase<wan+34),
                     full_observation=full,low_demand_observation=not full and t>=3100,
                     probe_replies_ms=[10.,11.,12.],committed=False,gain_confirmed=False)
            if advice:
                row['learned_advice']=dict(target_kbit=[None,35300],reason='exact_epoch_advice',writable=True)
            pub.publish(row,now=1700000000+now)
            pub.progress()
            if pub.last_metrics!=now and (transition or (compound and phase in (wan+30,wan+34,reload_at+60)) or
                                          (recoveries and phase in (wan+35,wan+65))):
                raise ValueError('Stale publication after recovery')
            if len(pub.archive_pending)>peak_pending:
                peak_pending=len(pub.archive_pending)
                shapes={id(p[0]):p[0] for p in pub.archive_pending}
                peak_table=sum(sys.getsizeof(k) for k in shapes.values())+sum(
                    sys.getsizeof(pair) for pair in pub.archive_pending)
                peak_expanded=sum(sys.getsizeof(dict(zip(p[0],p[1:],strict=True))) for p in pub.archive_pending)
            if peak_pending>=sqm.ARCHIVE_BATCH:
                raise ValueError('Archive backlog exceeded')
            if (now-pub.last_metrics>(20 if pub.stable_view>=10 or pub.fallback_samples==60 else 15 if pub.stable_view>=5 or pub.fallback_samples>=30 else 12) or
                    now-pub.last_heartbeat>(15 if pub.stable_view>=5 else 12)):
                raise ValueError('Publication deadline missed')
        pub.finish()
        if pub.projector.sequence!=sequence or minutes!=archived or pub.paused or sequence!=hours*(3060 if stress else 2340 if bursts else 3510):
            raise ValueError('Incomplete publication replay')
        return dict(mode='offline_publisher',rates_key_bytes_saved=rates_saved,progress_key_bytes_saved=progress_saved,latency_key_bytes_saved=latency_saved,advice_key_bytes_saved=advice_saved,usage_key_bytes_saved=usage_saved,total_key_bytes_saved=total_saved,signal_key_bytes_saved=signal_saved,command_key_bytes_saved=command_saved,publication_key_bytes_saved=saved,hours=hours,samples=sequence,simulated_pauses=interruptions,
                    simulated_recoveries=pub.light_stats.get('recoveries',0),simulated_json_bytes=payload,archive_batches=batches,
                    pending_container_bytes=peak_table,equivalent_dict_bytes=peak_expanded,
                    process_maxrss_hourly=hourly,
                    peak_pending=peak_pending,largest_batch=largest,
                    archived_minutes=archived,metrics=pub.metrics_replacements,heartbeats=pub.heartbeat_replacements+pub.heartbeat_refreshes,
                    heartbeat_refreshes=pub.heartbeat_refreshes,
                    heartbeat_replacements=pub.heartbeat_replacements)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--hours',type=int,choices=(1,24,72,168),default=1)
    parser.add_argument('--stress',action='store_true')
    parser.add_argument('--advice',action='store_true',help='Include a settled upload advisory')
    parser.add_argument('--compound',action='store_true')
    parser.add_argument('--recoveries',action='store_true',help='Include compound pauses and simulated native adapter recovery')
    parser.add_argument('--backoff',action='store_true',help='Include a 120-second full-load fallback each hour')
    parser.add_argument('--bursts',action='store_true',help='12 s full / 18 s light at 1.5 s sample spacing')
    args=parser.parse_args()
    if args.backoff and (args.bursts or args.stress or args.compound or args.recoveries):
        parser.error('--backoff uses its own schedule')
    if args.bursts and (args.stress or args.compound or args.recoveries):
        parser.error('--bursts uses its own schedule')
    args.compound=args.compound or args.recoveries
    print(json.dumps(replay(args.hours,args.stress or args.compound,args.compound,args.recoveries,bursts=args.bursts,advice=args.advice,backoff=args.backoff),sort_keys=True))

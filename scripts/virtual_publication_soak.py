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


def replay(hours):
    now=sequence=minutes=archived=interruptions=0
    batches=[]
    peak_pending=0
    payload={'heartbeat':0,'isolated-metrics.json':0}
    def sink(state,name,value):
        payload[name]+=len(json.dumps(value,separators=(',',':'),allow_nan=False).encode())
    def history(kind,writer,row,at):
        nonlocal minutes,archived
        if kind=='recent':
            minutes+=1
        else:
            batches.append(len(row))
            archived+=len(row)
    with tempfile.TemporaryDirectory() as state, \
            patch.object(sqm,'emit',lambda **kw:None), \
            patch.object(sqm,'publish_ephemeral_json',sink):
        pub=telemetry.Publisher(state,'f'*64,101,100,'performance',
            clock=lambda:now,metrics_interval=2,archive_batch=sqm.ARCHIVE_BATCH)
        pub.selected=lambda *args:True
        pub.write_history=history
        pub.light_stats['state']='active'
        for now in range(hours*3600):
            t=now%3600
            if t in (1200,3000):
                interruptions+=1
                pub.pause_notice('started','wan_route_unavailable' if t==1200 else 'firewall_reload_pending')
            if pub.paused:
                if t not in (1230,3060):
                    continue
                pub.rebase()
            full=600<=t<2400
            sequence+=1
            row=dict(sequence=sequence,observed_rates_kbit=[206600,35300],
                     verified_rates_kbit=[206600,35300],traffic_mbps=[190.,5.] if full else [.1,.1],
                     raw_excess_ms=4.,excess_ms=2.,baseline_ready=True,probe_quality=True,
                     full_observation=full,low_demand_observation=t>=3100,
                     probe_replies_ms=[10.,11.,12.],committed=False,gain_confirmed=False)
            pub.publish(row,now=1700000000+now)
            pub.progress()
            peak_pending=max(peak_pending,len(pub.archive_pending))
            if peak_pending>=sqm.ARCHIVE_BATCH:
                raise ValueError('Archive backlog exceeded')
            if now-pub.last_metrics>12 or now-pub.last_heartbeat>8:
                raise ValueError('Publication deadline missed')
        pub.finish()
        if pub.projector.sequence!=sequence or minutes!=archived or pub.paused or sequence!=hours*3510:
            raise ValueError('Incomplete publication replay')
        return dict(mode='offline_publisher',hours=hours,samples=sequence,simulated_pauses=interruptions,
                    simulated_json_bytes=payload,archive_batches=len(batches),
                    peak_pending=peak_pending,largest_batch=max(batches),
                    archived_minutes=archived,metrics=pub.metrics_replacements,heartbeats=pub.heartbeat_replacements)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--hours',type=int,choices=(1,24,72),default=1)
    print(json.dumps(replay(parser.parse_args().hours),sort_keys=True))

"""One synthetic UTC day and a fixed projection trace. Uses temporary state only."""
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'contrib/experimental')]
import adaptive_sqm as sqm
import isolated_telemetry as telemetry


def history():
    aggregate=sqm.HistoryAggregate()
    for i in range(60):
        aggregate.add([i+.123456789,2.1],[206.6,36.1],.314159,1.1)
    minute=dict(version=sqm.VERSION,worker_pid=55232,supervisor_pid=38964,
        mode='apply_service',profile='performance',snapshot_interval_seconds=1,
        limit_mbps=[206.6,36.1],traffic_mbps=[1.234567890123,2.345678901234],
        excess_rtt_ms=.2544159960970269,raw_excess_rtt_ms=.3141592653589793,
        probe_replies=3,probe_quorum=True,baseline_ready=True,
        missed_quorum_total=None,writes_total=31,worker_cpu_seconds=541.9140625,
        subprocess_calls_total=dict(ipfw=63832,route=44385,ping=19740,netstat=18377,ifconfig=14783),
        probe_stats=dict(probe_attempts=360,probe_no_reply_pct=0.0,
                         rtt_variation_ms=.28716199164465,increase_allowed=True),
        resource_window=[60000,2100000,16384,76000,32000,17000,20000],
        activity_window=[60000,0,2,0,0,50,5,9,7,150,30,22,32],
        aggregate=aggregate.summary())
    payload=0
    with tempfile.TemporaryDirectory() as state:
        path=sqm.archive_path(state,20000)
        start=time.process_time_ns()
        for first in range(0,1440,30):
            rows=[dict(minute,updated_at=20000*86400+i*60+.125,samples_total=(i+1)*60,
                       worker_elapsed_seconds=(i+1)*60.) for i in range(first,first+30)]
            sqm.append_archive_batch(state,rows)
            payload+=path.stat().st_size
        elapsed=time.process_time_ns()-start
        tiers=sqm.archive_document(path,20000)['tiers']
        for step,records in tiers.items():
            if (len(records)!=86400//int(step) or
                    sum(r['aggregate']['samples'] for r in records)!=86400 or
                    sum(r['resource_window'][0] for r in records)!=86400000 or
                    sum(r['activity_window'][-1] for r in records)!=1440*32):
                raise ValueError('History coverage mismatch')
        return dict(archive_process_ms=round(elapsed/1e6,3),day_bytes=path.stat().st_size,
                    replacement_bytes=payload,replacements=48)


def projection():
    p=telemetry.Projection()
    row=dict(observed_rates_kbit=[206600,36100],verified_rates_kbit=[206600,36100],
             traffic_mbps=[70.,2.],raw_excess_ms=4.,excess_ms=2.,baseline_ready=True,
             probe_quality=True,full_observation=True,low_demand_observation=False,
             probe_replies_ms=[10.,11.,12.],committed=False,gain_confirmed=False)
    start=time.process_time_ns()
    for n in range(1,20001):
        row['sequence']=n
        p.project(row,now=n)
    return round((time.process_time_ns()-start)/20000000,3)


if __name__=='__main__':
    print(json.dumps(dict(mode='offline',projection_us=projection(),**history()),sort_keys=True))

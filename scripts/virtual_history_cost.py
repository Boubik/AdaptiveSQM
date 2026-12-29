"""One synthetic UTC day and a fixed projection trace. Uses temporary state only."""
import json
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
import statistics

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
        activity_window=[60000,0,2,0,0,50,5,9,7,150,30,22,32,8,11],
        aggregate=aggregate.summary())
    payload=0
    with tempfile.TemporaryDirectory() as state:
        path=sqm.archive_path(state,20000)
        trace_ns=0
        start=time.process_time_ns()
        batches=0
        for first in range(0,1440,sqm.ARCHIVE_BATCH):
            batches+=1
            rows=[dict(minute,updated_at=20000*86400+i*60+.125,samples_total=(i+1)*60,
                       worker_elapsed_seconds=(i+1)*60.) for i in range(first,min(first+sqm.ARCHIVE_BATCH,1440))]
            sqm.append_archive_batch(state,rows)
            payload+=path.stat().st_size
            if first==0:
                trace_start=time.process_time_ns()
                tracemalloc.start()
                try:
                    sqm.archive_document(path,20000)
                    early_peak=tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                trace_ns=time.process_time_ns()-trace_start
        elapsed=time.process_time_ns()-start-trace_ns
        tiers=sqm.archive_document(path,20000)['tiers']
        for step,records in tiers.items():
            if (len(records)!=86400//int(step) or
                    sum(r['aggregate']['samples'] for r in records)!=86400 or
                    sum(r['resource_window'][0] for r in records)!=86400000 or
                    any(sum(r['activity_window'][i] for r in records)!=1440*per_minute
                        for i,per_minute in enumerate((22,32,8,11),11))):
                raise ValueError('History coverage mismatch')
        return dict(archive_process_ms=round(elapsed/1e6,3),day_bytes=path.stat().st_size,
                    first_batch_read_peak_bytes=early_peak,replacement_bytes=payload,replacements=batches)


def tail_cost():
    # Keep setup and tracing out of CPU figures. Measure retained Python
    # allocations with the same 720 rows alive in both revisions.
    import gc
    with tempfile.TemporaryDirectory() as state:
        for i in range(720):
            sqm.append_history(state,dict(updated_at=i,version=sqm.VERSION,worker_pid=1,
                supervisor_pid=2,profile='performance',mode='apply_service',
                snapshot_interval_seconds=1,limit_mbps=[206.6,36.1],traffic_mbps=[1.,2.],
                excess_rtt_ms=None,probe_replies=3,probe_quorum=True,baseline_ready=True,
                samples_total=i*60,missed_quorum_total=None,writes_total=1,
                worker_cpu_seconds=i*2.,worker_elapsed_seconds=i*60.,
                subprocess_calls_total=dict(ipfw=i,route=i,netstat=i,ping=i,ifconfig=i)))
        times=[]
        for i in range(8):
            start=time.process_time_ns()
            rows=sqm.read_history(state,720)
            times.append(time.process_time_ns()-start)
            if [r['updated_at'] for r in rows]!=list(range(720)):
                raise ValueError('History order or coverage changed')
            del rows
        gc.collect()
        tracemalloc.start()
        try:
            rows=sqm.read_history(state,720)
            retained,peak=tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        payload=sum(path.stat().st_size for path in Path(state).glob('history*.jsonl'))
        return dict(rows=len(rows),jsonl_bytes=payload,median_cpu_ms=statistics.median(times[1:])/1e6,
                    python_retained_bytes=retained,python_peak_bytes=peak)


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
    print(json.dumps(dict(mode='offline',recent=tail_cost(),projection_us=projection(),**history()),sort_keys=True))

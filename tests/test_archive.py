import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
from test_history import sample

def row(ts, traffic, rates, count=1, raw=None):
    a=sqm.HistoryAggregate()
    for i in range(count):
        a.add(traffic,rates,raw,raw)
    return dict(sample(ts),traffic_mbps=traffic,limit_mbps=rates,aggregate=a.summary())

class ArchiveTests(unittest.TestCase):
    def test_weighted_peaks_and_rollup(self):
        with tempfile.TemporaryDirectory() as d:
            sqm.append_archive(d,row(60,[180,1],[205,41],10,20))
            sqm.append_archive(d,row(120,[0,40],[200,38.9],30,60))
            sqm.append_archive(d,row(960,[3,2],[200,41],20,None))
            day=sqm.read_archive(d,'day',now=1000)
            self.assertEqual(len(day),2)
            a=day[0]['aggregate']
            self.assertEqual(a['samples'],40)
            self.assertEqual(a['traffic_mean_mbps'],[45,30.25])
            self.assertEqual(a['traffic_peak_mbps'],[180,40])
            self.assertEqual(a['limit_min_mbps'],[200,38.9])
            self.assertEqual(a['limit_max_mbps'],[205,41])
            self.assertEqual(a['raw_excess_rtt_peak_ms'],60)
            hour=sqm.read_archive(d,'month',now=1000)
            self.assertEqual(len(hour),1)
            self.assertEqual(hour[0]['aggregate']['samples'],60)
            self.assertEqual(hour[0]['aggregate']['traffic_mean_mbps'],[31,20.833333333333332])
            self.assertEqual(hour[0]['aggregate']['traffic_peak_mbps'],[180,40])
            self.assertEqual(hour[0]['aggregate']['delay_samples'],40)
            self.assertEqual(hour[0]['bucket_start'],0)

    def test_duplicate_and_restart_safe(self):
        with tempfile.TemporaryDirectory() as d:
            r=row(61,[1,2],[200,41],3)
            sqm.append_archive(d,r)
            sqm.append_archive(d,r)
            sqm.append_archive(d,row(60,[99,99],[200,41]))
            sqm.append_archive(d,row(121,[4,5],[200,41],3))
            a=sqm.read_archive(d,'day',now=180)[0]['aggregate']
            self.assertEqual(a['samples'],6)
            self.assertEqual(a['traffic_mean_mbps'],[2.5,3.5])

    def test_retention_and_gaps(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            unrelated=p/'history-day-unrelated.json'
            unrelated.write_text('keep')
            for day in range(35):
                sqm.append_archive(d,row(day*86400+60,[day,2],[200,41]))
            files=[f for f in p.glob('history-day-*.json') if sqm.ARCHIVE_NAME.fullmatch(f.name)]
            self.assertEqual(len(files),31)
            self.assertTrue(all(f.stat().st_size<=sqm.ARCHIVE_BYTES for f in files))
            self.assertTrue(unrelated.exists())
            result=sqm.read_archive(d,'month',now=34*86400+61)
            self.assertEqual(len(result),30)
            self.assertEqual(result[0]['traffic_mbps'][0],5)
            self.assertEqual(len(sqm.read_archive(d,'week',now=34*86400+61)),7)
            sqm.append_archive(d,row(60,[1,2],[200,41]))
            self.assertEqual(len([f for f in p.glob('history-day-*.json') if sqm.ARCHIVE_NAME.fullmatch(f.name)]),31)

    def test_no_old_snapshot_backfill(self):
        with tempfile.TemporaryDirectory() as d:
            sqm.append_archive(d,sample(60))
            self.assertEqual(sqm.read_archive(d,'day',now=120),[])

    def test_archive_error_keeps_short_history_and_live(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'append_archive',side_effect=OSError('full')),patch.object(sqm,'emit') as log:
            p=sqm.MetricsPublisher(d)
            p.aggregate.add([1,2],[200,41])
            p.publish(sample(60),0)
            self.assertEqual(len(sqm.read_history(d,10)),1)
            self.assertTrue((Path(d)/'metrics.json').exists())
            self.assertEqual(log.call_args.kwargs['event'],'history_error')

    def test_unsafe_and_oversize_archive(self):
        with tempfile.TemporaryDirectory() as d:
            p=sqm.archive_path(d,0)
            target=Path(d)/'unrelated'
            target.write_text('secret')
            p.symlink_to(target)
            with self.assertRaises(OSError): sqm.append_archive(d,row(60,[1,2],[200,41]))
            self.assertEqual(target.read_text(),'secret')
            p.unlink()
            p.write_bytes(b'x'*(sqm.ARCHIVE_BYTES+1))
            p.chmod(0o600)
            with self.assertRaises(ValueError): sqm.read_archive(d,'day',now=120)

    def test_archive_size_at_full_day(self):
        with tempfile.TemporaryDirectory() as d:
            for bucket in range(96):
                r=row(bucket*900+60,[188.88,40],[205,41],60,50)
                r['probe_stats']=dict(probe_attempts=360,probe_no_reply_pct=0,rtt_variation_ms=.2)
                r['latency_windows']=dict(rtt_p90_10s=1,rtt_p90_30s=2,rtt_p90_120s=3,observed_capacity_p90_15m=[180,40])
                sqm.append_archive(d,r)
            p=sqm.archive_path(d,0)
            doc=json.loads(p.read_text())
            self.assertEqual(len(doc['tiers']['900']),96)
            self.assertEqual(len(doc['tiers']['3600']),24)
            self.assertLessEqual(p.stat().st_size,sqm.ARCHIVE_BYTES)

    def test_unknown_range(self):
        with self.assertRaises(ValueError): sqm.read_archive('/unused','anything')

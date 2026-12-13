import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm

def sample(ts=1):
    return dict(updated_at=ts,version=sqm.VERSION,worker_pid=10,supervisor_pid=20,
        mode='apply_service',profile='performance',snapshot_interval_seconds=3,
        limit_mbps=[200,41],traffic_mbps=[1,2],excess_rtt_ms=None,probe_replies=2,
        probe_quorum=True,baseline_ready=False,samples_total=10,missed_quorum_total=0,
        writes_total=0,worker_cpu_seconds=.3,worker_elapsed_seconds=10,
        subprocess_calls_total={'ipfw':12},secret='not stored')

class HistoryTests(unittest.TestCase):
    def test_period_and_projection(self):
        with tempfile.TemporaryDirectory() as d:
            p=sqm.MetricsPublisher(d)
            p.publish(sample(1),0)
            p.publish(sample(2),10)
            p.publish(sample(3),60)
            rows=sqm.read_history(d,10)
            self.assertEqual([r['updated_at'] for r in rows],[1,3])
            self.assertNotIn('secret',rows[0])
            self.assertIsNone(rows[0]['excess_rtt_ms'])
            self.assertEqual(json.loads((Path(d)/'metrics.json').read_text())['updated_at'],3)

    def test_rotation_bounded_and_ordered(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'HISTORY_BYTES',1200):
            for i in range(20): sqm.append_history(d,sample(i))
            files=list(Path(d).glob('history*.jsonl'))
            self.assertEqual(len(files),2)
            self.assertTrue(all(f.stat().st_size<=1200 for f in files))
            rows=sqm.read_history(d,2)
            self.assertEqual([x['updated_at'] for x in rows],[18,19])

    def test_corrupt_partial_lines_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sqm.read_history(d,5),[])
            sqm.append_history(d,sample())
            p=Path(d)/'history.jsonl'
            with p.open('ab') as f: f.write(b'bad\n{"updated_at":9')
            self.assertEqual(len(sqm.read_history(d,5)),1)

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            target=p/'untouched'
            target.write_text('untouched')
            (p/'history.jsonl').symlink_to(target)
            with self.assertRaises(OSError): sqm.append_history(p,sample())
            self.assertEqual(target.read_text(),'untouched')

    def test_history_failure_does_not_break_snapshot(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'append_history',side_effect=OSError('full')),patch.object(sqm,'emit') as log:
            sqm.MetricsPublisher(d).publish(sample(),0)
            self.assertTrue((Path(d)/'metrics.json').exists())
            self.assertEqual(log.call_args.kwargs['event'],'history_error')

    def test_limits(self):
        for limit in (0,1441,True):
            with self.assertRaises(ValueError): sqm.read_history('/unused',limit)

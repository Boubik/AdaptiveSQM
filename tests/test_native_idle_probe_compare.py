"""Offline stopped idle report comparison and strict accounting tests."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_idle_probe_compare as compare


def fixture(adaptive=False):
    a=30 if adaptive else 60
    return dict(schema=1,ok=True,production_authorization=False,native_backend_active=False,
        mode='idle_adaptive' if adaptive else 'always_probe',cycles=60,idle_seconds=3,
        active_rounds=a,skipped_idle_cycles=60-a,idle_cycles=60,nonidle_cycles=0,
        current_quorum_rounds=a,counter_reads=61,icmp_requests_planned=3*a,
        always_probe_requests_reference=180,saved_planned_requests=3*(60-a),
        baseline_ready=True,max_active_start_gap_seconds=3. if adaptive else 1.,
        max_active_completion_gap_seconds=3.1 if adaptive else 1.1,
        active_start_deadline_misses=0,max_collection_ms=100.,
        traffic_mean_mbps=[.1,.1],traffic_peak_mbps=[.5,.4],
        elapsed_seconds=60.,combined_cpu_seconds=3. if adaptive else 4.,
        external_commands=dict.fromkeys(compare.COMMANDS,12))


class IdleCompareTests(unittest.TestCase):
    def test_similar_summary_has_descriptive_deltas_only(self):
        row=compare.compare(fixture(),fixture(True))
        self.assertTrue(row['comparable'])
        self.assertFalse(row['matched_load_proven'])
        self.assertFalse(row['production_authorization'])
        self.assertAlmostEqual(row['cpu_reduction_percent'],25.,places=1)
        self.assertEqual(row['command_reduction_percent'],0.)
        self.assertEqual(row['planned_request_reduction_percent'],50.)

    def test_different_load_and_missed_deadline_suppress_reduction(self):
        for changes,reason in (
            (dict(traffic_peak_mbps=[3.,.4]),'traffic_peak_mbps'),
            (dict(idle_cycles=55,nonidle_cycles=5),'idle_mix'),
            (dict(active_start_deadline_misses=1,max_active_start_gap_seconds=3.2),'deadline_miss'),
            (dict(idle_seconds=4),'settings')):
            other=dict(fixture(True),**changes)
            row=compare.compare(fixture(),other)
            self.assertFalse(row['comparable'])
            self.assertIn(reason,row['differences'])
            self.assertNotIn('cpu_reduction_percent',row)
            self.assertNotIn('planned_request_reduction_percent',row)

    def test_malformed_or_unauthorized_reports_refuse(self):
        for changes in (dict(schema=True),dict(ok=1),dict(production_authorization=True),
                dict(native_backend_active=True),dict(active_rounds=True),
                dict(current_quorum_rounds=29),dict(counter_reads=60),
                dict(saved_planned_requests=0),dict(baseline_ready=False),
                dict(max_active_start_gap_seconds=3.1),dict(max_collection_ms=2001),
                dict(traffic_mean_mbps=[1.,.1]),dict(combined_cpu_seconds=float('nan')),
                dict(external_commands={'private':1}),dict(elapsed_seconds=0)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                compare.compare(fixture(),dict(fixture(True),**changes))
        with self.assertRaises(ValueError):
            compare.compare(fixture(True),fixture())

    def test_reader_refuses_duplicates_and_oversized_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'report.json'
            for data in (b'{"schema":1,"schema":1}',b'{"x":NaN}',b' '*65537):
                p.write_bytes(data)
                with self.assertRaises(ValueError):
                    compare.read(p)

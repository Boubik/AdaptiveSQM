import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from compare_beta_monitors import compare


class MonitorComparison(unittest.TestCase):
    def setUp(self):
        self.row=dict(installed='a'*40,seconds=60,samples=54,writes=4,
                      check='review',alerts=['broker_cpu_budget'],rust_fds=3,
                      capsicum_at_both_ends=True,native_start='active',native_end='active',
                      native_rounds=43,fallbacks=0,broker_and_reaped_children_cpu_pct=9,
                      mean_traffic_mbps=[80,15],starting_limits_mbps=[180,37],
                      interval_costs=dict(cli_counts=dict(route=150,ipfw=170,ifconfig=50,ping=30,netstat=20)))

    def test_normalize_and_keep_missing_distinct(self):
        costs=dict(self.row['interval_costs'],commands_by_phase=dict(poll=100,prime=40,commit=280))
        result=compare(self.row,dict(self.row,seconds=63,interval_costs=costs))
        delta=result['delta_after_minus_before']
        self.assertAlmostEqual(delta['route_per_minute'],-7.1429)
        self.assertNotIn('commit_per_minute',delta)
        self.assertEqual(result['after']['alerts'],['broker_cpu_budget'])

    def test_different_workload_has_no_delta(self):
        result=compare(self.row,dict(self.row,writes=5,mean_traffic_mbps=[25,15]))
        self.assertEqual(result['mismatches'],['write_count','down_traffic'])
        self.assertIsNone(result['delta_after_minus_before'])

    def test_reject_incomplete_or_unstable(self):
        for changes in (dict(fallbacks=1),dict(capsicum_at_both_ends=False),dict(seconds=float('nan')),
                        dict(writes=True),dict(interval_costs=dict(cli_counts={})),dict(alerts=['other'])):
            with self.assertRaises(ValueError):
                compare(self.row,dict(self.row,**changes))

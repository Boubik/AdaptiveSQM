"""Offline multi-epoch regression; no native command or real worker spawn."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import virtual_soak


class VirtualSoakTests(unittest.TestCase):
    def test_multi_epoch_mixed_traffic_and_recovery(self):
        report=virtual_soak.run(4200)
        self.assertTrue(report['ok'] and report['restored'])
        self.assertEqual(report['samples'],4200)
        self.assertGreater(report['gain_confirmations'],0)
        self.assertGreater(report['decreases'],0)
        self.assertGreater(report['fault_injections'],0)
        self.assertGreaterEqual(report['rotations'],2)
        self.assertEqual(report['events']['counter_interval_long:completed'],
                         report['events']['counter_interval_long:started'])
        self.assertEqual(report['events']['probe_quorum_lost:completed'],
                         report['events']['probe_quorum_lost:started'])

    def test_normal_sample_budget_rotation(self):
        report=virtual_soak.run(3600,inject_recovery=False)
        self.assertTrue(report['restored'])
        self.assertEqual(report['samples'],3600)
        self.assertEqual(report['worker_starts'],2)
        self.assertEqual(report['events']['isolated_worker_rotation:completed'],1)

    def test_measurement_comparison_keeps_verified_regulation_and_reports_counts(self):
        result=virtual_soak.compare(900,inject_recovery=False)
        strict,lean=result['strict'],result['lean']
        for report in (strict,lean):
            self.assertTrue(report['ok'] and report['restored'])
            self.assertEqual(report['samples'],900)
            self.assertEqual(sum(report['observations'].values()),900)
            self.assertGreater(report['decreases'],0)
            self.assertGreater(report['gain_confirmations'],0)
        self.assertEqual(strict['observations']['full'],900)
        self.assertGreater(lean['observations']['idle'],0)
        self.assertGreater(lean['observations']['low_demand'],0)
        self.assertGreater(result['operations_saved']['reader_snapshots'],0)
        self.assertGreater(result['operations_saved']['reader_routes'],0)

    def test_invalid_budgets(self):
        for budget in (0,True,86401,1.5):
            with self.subTest(budget=budget),self.assertRaises(ValueError):
                virtual_soak.run(budget)

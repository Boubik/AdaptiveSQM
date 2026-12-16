"""Capacity changes must not relax administrator-selected caps."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import virtual_capacity


class CapacityTransitionTests(unittest.TestCase):
    def test_fixed_cap_stays_fixed_after_upgrade(self):
        result=virtual_capacity.run(200.)
        self.assertEqual(result['cap_kbit'],200000)
        self.assertEqual(result['phase_rates'][1500],200.)
        self.assertLess(result['phase_rates'][2000],160.)
        self.assertTrue(result['restored'])

    def test_auto_cap_allows_capacity_above_previous_200_mbps(self):
        result=virtual_capacity.run(None)
        self.assertEqual(result['cap_kbit'],2000000)
        self.assertGreater(result['phase_rates'][1500],230.)
        self.assertLess(result['phase_rates'][2000],160.)
        self.assertGreater(result['phase_rates'][3200],200.)
        self.assertGreater(result['gains'],0)
        self.assertTrue(result['restored'])
        phases=result['phase_metrics']
        self.assertEqual(list(phases),[400,1500,2000,3200])
        self.assertEqual([p['samples'] for p in phases.values()],[400,1100,500,1200])
        self.assertEqual(sum(p['gains'] for p in phases.values()),result['gains'])
        self.assertEqual(sum(p['rollbacks'] for p in phases.values()),result['rollbacks'])
        self.assertEqual(phases[400]['loaded_samples'],370)
        self.assertLess(phases[1500]['above_capacity_samples'],phases[1500]['loaded_samples'])
        self.assertGreater(phases[2000]['high_delay_samples'],0)
        self.assertEqual(phases[2000]['high_delay_samples'],phases[2000]['above_capacity_samples'])
        for phase in phases.values():
            self.assertLessEqual(phase['near_target_samples'],phase['loaded_samples'])
            self.assertGreaterEqual(phase['writes'],phase['rollbacks'])
            self.assertGreaterEqual(phase['mean_delivered_mbps'],0.)
            if phase['first_settled_near_target_sample'] is not None:
                self.assertTrue(1<=phase['first_settled_near_target_sample']<=phase['samples'])
                self.assertGreater(phase['near_target_samples'],0)
        self.assertIsNotNone(phases[1500]['first_settled_near_target_sample'])
        self.assertIsNotNone(phases[2000]['first_settled_near_target_sample'])

    def test_lean_worker_matches_full_controller_through_capacity_transitions(self):
        self.assertEqual(virtual_capacity.run(None,diagnostic_history=False),
                         virtual_capacity.run(None,diagnostic_history=True))

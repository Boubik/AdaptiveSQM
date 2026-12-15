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

    def test_lean_worker_matches_full_controller_through_capacity_transitions(self):
        self.assertEqual(virtual_capacity.run(None,diagnostic_history=False),
                         virtual_capacity.run(None,diagnostic_history=True))

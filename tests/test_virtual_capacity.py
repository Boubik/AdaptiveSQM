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

    def test_upload_drop_and_stop(self):
        row=virtual_capacity.run(None,upload=True)
        self.assertTrue(row['restored'])
        rates=row['phase_rates']
        self.assertLess(rates[2000],rates[1500])
        self.assertLessEqual(max(rates.values()),41.)

    def test_experimental_upload_retraces_with_same_broker(self):
        import virtual_upload_probe
        result=virtual_upload_probe.compare()
        ref=result['reference']
        candidate=result['experimental']
        self.assertTrue(candidate['restored'])
        self.assertEqual(candidate['cap_kbit'],ref['cap_kbit'])
        self.assertGreater(candidate['phase_rates'][3200],candidate['phase_rates'][2000])
        self.assertGreater(candidate['phase_rates'][3200],ref['phase_rates'][3200])
        self.assertLessEqual(candidate['phase_rates'][3200],41.)

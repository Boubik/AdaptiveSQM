"""Reboot advice must accelerate only independently confirmed gains."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import virtual_restart_learning as fixture


class VirtualRestartTests(unittest.TestCase):
    def test_warm_retrace_with_new_route_never_bypasses_current_evidence(self):
        result=fixture.run()
        cold,warm,idle,reduced=(result[k] for k in ('cold','warm','idle','reduced'))
        self.assertEqual(cold['hints_kbit'],[None,None])
        for report in (warm,idle,reduced):
            self.assertEqual(report['hints_kbit'],[fixture.TARGET,None])
            self.assertTrue(report['restored'])
        self.assertIsNotNone(cold['target_confirmed_at_sample'])
        self.assertIsNotNone(warm['target_confirmed_at_sample'])
        self.assertLess(warm['target_confirmed_at_sample'],cold['target_confirmed_at_sample'])
        legacy=result['warm_legacy']
        self.assertLess(warm['target_confirmed_at_sample'],legacy['target_confirmed_at_sample'])
        self.assertEqual(warm['gains'],legacy['gains'])
        self.assertTrue(legacy['restored'])
        self.assertEqual(warm['last_rates_kbit'][0],fixture.TARGET)
        self.assertGreater(warm['gains'],0)
        self.assertEqual(idle['writes'],0)
        self.assertEqual(idle['last_rates_kbit'],list(fixture.INITIAL))
        self.assertIsNone(reduced['target_confirmed_at_sample'])
        self.assertLess(reduced['last_rates_kbit'][0],fixture.INITIAL[0])

    def test_upload_warm_retrace_does_not_increase_download_or_trust_expired_advice(self):
        result=fixture.run(1)
        cold,warm,idle,reduced,expired=(result[k] for k in
                                      ('cold','warm','idle','reduced','expired'))
        self.assertEqual(cold['hints_kbit'],[None,None])
        for row in (warm,idle,reduced):
            self.assertEqual(row['hints_kbit'],[None,fixture.UPLOAD_CAPS[1]])
            self.assertTrue(row['restored'])
            self.assertEqual(row['last_rates_kbit'][0],fixture.INITIAL[0])
        self.assertIsNotNone(cold['target_confirmed_at_sample'])
        self.assertIsNotNone(warm['target_confirmed_at_sample'])
        self.assertLess(warm['target_confirmed_at_sample'],cold['target_confirmed_at_sample'])
        legacy=result['warm_legacy']
        self.assertLess(warm['target_confirmed_at_sample'],legacy['target_confirmed_at_sample'])
        self.assertEqual(warm['gains'],legacy['gains'])
        self.assertTrue(legacy['restored'])
        self.assertEqual(warm['last_rates_kbit'][1],fixture.UPLOAD_CAPS[1])
        self.assertEqual(idle['writes'],0)
        self.assertEqual(expired['hints_kbit'],[None,None])
        self.assertEqual(expired['writes'],0)
        self.assertTrue(expired['restored'])
        self.assertIsNone(reduced['target_confirmed_at_sample'])
        self.assertLess(reduced['last_rates_kbit'][1],fixture.INITIAL[1])


    def test_interrupted_demand_retraces_with_retained_hint_in_same_worker(self):
        import tempfile
        from unittest.mock import patch
        for direction in (0,1):
            for uncertain in (False,True):
                with self.subTest(direction=direction,uncertain=uncertain), \
                        tempfile.TemporaryDirectory() as tmp, \
                        patch.object(fixture.sqm,'run',side_effect=ValueError('Native I/O prohibited')):
                    row=fixture.interrupted_warm_retrace(tmp,direction,uncertain=uncertain)
                    expected=(fixture.TARGET,fixture.UPLOAD_CAPS[1])[direction]
                    self.assertEqual(row['launch_hint_kbit'],expected)
                    self.assertEqual(row['broker_after_kbit'],None if uncertain else expected)
                    self.assertEqual(row['worker_after_mbps'],None if uncertain else expected/1000)
                    self.assertGreaterEqual(row['resumed_gain_at'],row['rollback_at']+35)
                    self.assertEqual(row['gains'],1)
                    self.assertGreaterEqual(row['rollback_hold'],row['rollback_at']+1800.)
                    self.assertGreaterEqual(row['planned_hold'],row['rollback_hold'])
                    self.assertTrue(row['restored'])

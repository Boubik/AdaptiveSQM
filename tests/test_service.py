import argparse
import unittest
from unittest.mock import patch
import supervise


class ServiceTests(unittest.TestCase):
    def args(self, timeout=120):
        return argparse.Namespace(interface='pppoe0', startup_timeout=timeout)

    def test_preflight_ready(self):
        with patch.object(supervise.sqm, 'snapshot', return_value=((10000,10001),(200,41),())), patch.object(supervise.sqm, 'route_identity'), patch.object(supervise.sqm, 'run'), patch.object(supervise.sqm, 'parse_counters'), patch.object(supervise, 'emit') as log:
            self.assertTrue(supervise.wait_for_shaper(self.args(), lambda: False))
            self.assertEqual(log.call_args.kwargs['event'], 'preflight_ready')

    def test_preflight_waits_for_delayed_shaper(self):
        with patch.object(supervise.sqm, 'snapshot', side_effect=[ValueError('not ready'), ((10000,10001),(200,41),())]), patch.object(supervise.sqm, 'route_identity'), patch.object(supervise.sqm, 'run'), patch.object(supervise.sqm, 'parse_counters'), patch.object(supervise.time, 'sleep') as sleep, patch.object(supervise, 'emit'):
            self.assertTrue(supervise.wait_for_shaper(self.args(), lambda: False))
            sleep.assert_called_once()

    def test_preflight_timeout(self):
        with patch.object(supervise.sqm, 'snapshot', side_effect=ValueError('not ready')):
            with self.assertRaisesRegex(RuntimeError, 'readiness timeout'):
                supervise.wait_for_shaper(self.args(0), lambda: False)

    def test_preflight_cancellation(self):
        with patch.object(supervise.sqm, 'snapshot') as snapshot:
            self.assertFalse(supervise.wait_for_shaper(self.args(), lambda: True))
            snapshot.assert_not_called()

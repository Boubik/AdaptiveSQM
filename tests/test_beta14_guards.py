"""Negative controls for Beta 14 readback and sampling."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_beta11 import prime
from test_native_backend import Fixture, sqm


class Controls(unittest.TestCase):
    def test_no_retry_after_increase_or_receipt_change(self):
        for rollback in (False,True):
            with self.subTest(rollback=rollback),tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                f.baseline()
                if rollback:
                    f.execute(203000)
                    f.now+=2
                def lose(route):
                    if len(f.writes)==1+rollback:
                        if rollback:
                            j=sqm.read_recovery(f.path)
                            j['allowed']=j['allowed'][:1]
                            sqm.atomic_json(f.path,j)
                        raise sqm.WANInterrupted('lost','probe_quorum_lost')
                    f.online(route)
                f.reader.verify_online=lose
                with patch.object(sqm,'verify_online') as retry:
                    with self.assertRaises((ValueError,sqm.WANInterrupted)):
                        f.execute(200000 if rollback else 203000,1+rollback,recover_freshness=True)
                    retry.assert_not_called()
                self.assertTrue(f.policy.closed)
                self.assertTrue(f.path.exists())
                self.assertEqual(len(f.writes),1+rollback)

    def test_unpaired_forced_poll_is_unchanged(self):
        self.assertEqual(prime.bracket(False,True,compact=True,adaptive=True,paired_gain=True),
                         prime.bracket(False,True,compact=True,adaptive=True))

    def test_cold_route_cannot_use_forced_pair(self):
        def cold(adapter,link):
            adapter.route_matches=1
        self.assertEqual(prime.bracket(True,True,cold,compact=True,adaptive=True,paired_gain=True),
                         prime.bracket(True,True,cold,compact=True,adaptive=True))

    def test_cli_rate(self):
        from test_beta13_monitor import monitor
        row=dict(samples=50,interval_seconds=61,native_command_counts=dict(
            route=33,ipfw=25,netstat=9,ping=36,ifconfig=11))
        self.assertEqual(monitor.interval_costs(row,{})['ipfw_route_per_minute'],57.049)
        del row['native_command_counts']['route']
        self.assertIsNone(monitor.interval_costs(row,{})['ipfw_route_per_minute'])

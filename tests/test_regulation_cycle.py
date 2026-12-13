"""End-to-end trusted cycle tests; no real interface or kernel changes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,trace


class CycleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Virtual(tmp.name)
        self.client=LocalClient()
        self.cycle=self.v.cycle(self.client,lambda:None)

    def test_full_gain(self):
        self.assertTrue(trace(self.v,self.client,lambda:None,'gain')['match'])

    def test_full_rollback(self):
        self.assertTrue(trace(self.v,self.client,lambda:None,'rollback')['match'])

    def test_full_congestion(self):
        self.assertTrue(trace(self.v,self.client,lambda:None,'decrease')['match'])

    def test_counter_reset_closes_session(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        self.cycle.step()
        self.v.advance((1.,1.))
        self.v.counts=(0,0)
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertTrue(self.client.closed and self.v.policy.closed)
        self.assertEqual(self.v.writes,[])

    def test_route_change_rejected_before_worker(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        self.v.route='d'*64
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertEqual(self.client.sequence,0)
        self.assertEqual(self.v.writes,[])

    def test_source_change_during_probe_rejected(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        def probes():
            self.v.source='d'*64
            return self.v.rtts
        self.v.collector.probes=probes
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertEqual(self.client.sequence,0)
        self.assertEqual(self.v.writes,[])

    def test_lost_quorum_retains_pending_probe_marker(self):
        self.cycle.start()
        for i in range(1,22):
            self.v.advance((1.,1.) if i<=16 else (195.,1.))
            self.cycle.step()
        self.assertEqual(self.v.writes,[(0,205.)])
        self.v.advance((195.,1.),(None,None,14.))
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_forged_clean_reduction_refused(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        reply=dict(schema=1,kind='proposal',sequence=1,
                   decision=[0,190000,'decrease_down_severe'],state='a'*64)
        with patch.object(self.client,'exchange',return_value=reply):
            with self.assertRaises(ValueError):
                self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])

    def test_forged_increase_without_demand_refused(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        reply=dict(schema=1,kind='proposal',sequence=1,
                   decision=[0,205000,'increase_down'],state='a'*64)
        with patch.object(self.client,'exchange',return_value=reply):
            with self.assertRaises(ValueError):
                self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])

    def test_telemetry_uses_only_trusted_projection(self):
        self.cycle.start()
        self.v.advance((1.,1.))
        reply=dict(schema=1,kind='proposal',sequence=1,decision=None,state='a'*64)
        with patch.object(self.client,'exchange',return_value=reply):
            result=self.cycle.step()
        self.assertEqual(result['traffic_mbps'],[1.,1.])
        self.assertEqual(result['verified_rates_kbit'],[200000,40000])
        self.assertNotIn('state',result)
        self.assertNotIn('decision',result)
        self.assertFalse(result['committed'])

    def test_unprimed_or_long_counter_interval_refused(self):
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed)

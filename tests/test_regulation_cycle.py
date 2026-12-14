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
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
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

    def test_honest_increase_waits_for_five_independently_clean_samples(self):
        from dataclasses import replace
        self.cycle.start()
        original=self.v.collector.poll
        def poll(rates):
            sample=original(rates)
            # Controller history previously retained this low-RTT but
            # low-quality sample; the independent gain history clears it.
            return replace(sample,quality=False) if self.v.now==18. else sample
        self.v.collector.poll=poll
        for i in range(1,23):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            result=self.cycle.step()
            self.assertFalse(result['committed'])
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.policy.closed)
        self.assertEqual(self.v.policy.sequence,0)
        self.assertEqual(self.v.journal()['allowed'],[[200.,40.]])
        self.assertNotIn('unconfirmed_increase',self.v.journal())
        self.v.advance((195.,1.))
        self.assertTrue(self.cycle.step()['committed'])
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())

    def test_trusted_gate_is_not_write_authorization(self):
        self.cycle.start()
        for i in range(1,20):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            self.cycle.step()
        original=self.v.backend.prepare
        def prepare(intent):
            self.v.backend.gain.before.clear()
            original(intent)
        self.v.backend.prepare=prepare
        self.v.advance((195.,1.))
        with self.assertRaisesRegex(ValueError,'Insufficient trusted pre-increase'):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(self.v.journal()['allowed'],[[200.,40.]])
        self.assertNotIn('unconfirmed_increase',self.v.journal())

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

    def test_stale_original_sample_after_prepare_blocks_write(self):
        self.cycle.start()
        for i in range(1,20):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            self.cycle.step()
        original=self.v.backend.prepare
        def prepare(intent):
            original(intent)
            self.v.now+=2.001
        self.v.backend.prepare=prepare
        self.v.advance((195.,1.))
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.v.journal()['allowed']),2)

    def test_commit_discards_mixed_counter_interval(self):
        self.cycle.start()
        for i in range(1,20):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            self.cycle.step()
        original=self.v.backend.ops.write_rate
        def write(live,i,rate):
            result=original(live,i,rate)
            self.v.counts=(self.v.counts[0]+10**8,self.v.counts[1])
            return result
        self.v.backend.ops.write_rate=write
        self.v.advance((195.,1.))
        self.assertTrue(self.cycle.step()['committed'])
        self.v.advance((202.,1.))
        self.assertEqual(self.cycle.step()['traffic_mbps'],[202.,1.])

    def test_unprimed_cycle_refused(self):
        with self.assertRaises(ValueError):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed)


    def test_realistic_155_30_start_gain_and_rollback_respect_exact_envelope(self):
        rates=(155000,30000)
        floors=(31000,6000)
        caps=(200000,41000)
        for outcome in ('gain','rollback'):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp,rates=rates,floors=floors,caps=caps)
                client=LocalClient(rates=rates,floors=floors,caps=caps)
                cycle=v.cycle(client,lambda:None)
                cycle.start()
                confirmed=0
                for i in range(1,33):
                    traffic=(.5,.5) if i<=16 else (150.,1.)
                    if outcome=='gain' and v.live[1][0]>155.:
                        traffic=(155.,1.)
                    v.advance(traffic)
                    result=cycle.step()
                    confirmed+=int(result['gain_confirmed'])
                expected=[(0,159.65)] if outcome=='gain' else [(0,159.65),(0,155.)]
                self.assertEqual(v.writes,expected)
                self.assertEqual(confirmed,int(outcome=='gain'))
                self.assertEqual(v.journal()['allowed'],[list(v.live[1])])
                self.assertNotIn('unconfirmed_increase',v.journal())
                self.assertFalse(v.policy.closed)

    def test_forged_rounded_over_envelope_proposal_still_refused(self):
        rates=(155000,30000)
        floors=(31000,6000)
        caps=(200000,41000)
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp,rates=rates,floors=floors,caps=caps)
            client=LocalClient(rates=rates,floors=floors,caps=caps)
            cycle=v.cycle(client,lambda:None)
            cycle.start()
            for i in range(1,20):
                v.advance((.5,.5) if i<=16 else (150.,1.))
                cycle.step()
            self.assertEqual(v.writes,[])
            v.advance((150.,1.))
            reply=dict(schema=1,kind='proposal',sequence=20,
                       decision=[0,159700,'increase_down'],state='a'*64)
            with patch.object(client,'exchange',return_value=reply):
                with self.assertRaisesRegex(ValueError,'envelope'):
                    cycle.step()
            self.assertEqual(v.writes,[])
            self.assertTrue(v.policy.closed)

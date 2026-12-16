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

    def test_gigabit_download_and_upload_gain_are_observable(self):
        for direction in (0,1):
            with self.subTest(direction=direction),tempfile.TemporaryDirectory() as tmp:
                rates=(1500000,40000) if direction==0 else (200000,1500000)
                floors=tuple(v//5 for v in rates)
                caps=(2000000,2000000)
                v=Virtual(tmp,rates,floors,caps)
                client=LocalClient(rates,floors=floors,caps=caps)
                cycle=v.cycle(client,lambda:None)
                cycle.start()
                gains=0
                for i in range(1,33):
                    traffic=[.4,.2]
                    if i>16:
                        traffic[direction]=v.live[1][direction]*.98
                    v.advance(tuple(traffic))
                    row=cycle.step()
                    gains+=int(row['gain_confirmed'])
                self.assertGreater(gains,0)
                self.assertEqual(v.writes,[(direction,1505.)])
                self.assertNotIn('unconfirmed_increase',v.journal())
                cycle.close()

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

    def start_upward_probe(self):
        self.cycle.start()
        for i in range(1,21):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            self.cycle.step()
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIsNotNone(self.v.backend.gain.probe)
        self.assertIsNotNone(self.client.engine.ctl.probe)

    def test_single_failed_trusted_observation_rolls_back_without_fault(self):
        self.start_upward_probe()
        self.v.advance((1.,1.))
        row=self.cycle.step()
        self.assertTrue(row['verified_rollback'])
        self.assertFalse(row['gain_confirmed'])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertNotIn('unconfirmed_increase',self.v.journal())
        self.assertIsNone(self.client.engine.ctl.probe)
        self.assertFalse(self.v.policy.closed)
        self.v.advance((1.,1.))
        self.cycle.step()

    def test_failed_probe_waits_for_minimum_write_interval(self):
        self.start_upward_probe()
        self.v.advance((1.,1.))
        self.v.now-=.25
        row=self.cycle.step()
        self.assertFalse(row['committed'])
        self.assertTrue(self.v.backend.gain.failed)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.v.advance((1.,1.))
        row=self.cycle.step()
        self.assertTrue(row['verified_rollback'])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.policy.closed)

    def test_worker_waits_for_independent_gain_confirmation(self):
        self.start_upward_probe()
        guard=self.v.backend.gain
        original=guard.confirmed
        with patch.object(guard,'confirmed',side_effect=lambda intent:
                self.v.now>=24. and original(intent)):
            for _ in range(3):
                self.v.advance((202.,1.))
                row=self.cycle.step()
                self.assertFalse(row['gain_confirmed'])
                self.assertIsNotNone(self.client.engine.ctl.probe)
                self.assertIn('unconfirmed_increase',self.v.journal())
            self.v.advance((202.,1.))
            row=self.cycle.step()
            self.assertTrue(row['gain_confirmed'])
        self.assertIsNone(self.client.engine.ctl.probe)
        self.assertIsNone(guard.probe)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertNotIn('unconfirmed_increase',self.v.journal())
        self.assertFalse(self.v.policy.closed)

    def test_independent_confirmation_does_not_override_local_disagreement(self):
        self.start_upward_probe()
        # The worker's baseline can be higher than the independent baseline.
        # Even valid independent gain evidence must not force local success.
        self.client.engine.ctl.probe['before']=202.
        for _ in range(3):
            self.v.advance((202.,1.))
            row=self.cycle.step()
        self.assertTrue(row['verified_rollback'])
        self.assertFalse(row['gain_confirmed'])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertNotIn('unconfirmed_increase',self.v.journal())
        self.assertFalse(self.v.policy.closed)

    def test_failed_confirmation_deadline_requests_exact_rollback(self):
        self.start_upward_probe()
        guard=self.v.backend.gain
        with patch.object(guard,'confirmed',return_value=False):
            for _ in range(8):
                self.v.advance((202.,1.))
                row=self.cycle.step()
        self.assertTrue(row['verified_rollback'])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertNotIn('unconfirmed_increase',self.v.journal())
        self.assertFalse(self.v.policy.closed)

    def test_clean_no_gain_uses_exponential_retry_backoff(self):
        self.start_upward_probe()
        for _ in range(8):
            self.v.advance((195.,1.))
            row=self.cycle.step()
        self.assertTrue(row['verified_rollback'])
        ctl=self.client.engine.ctl
        self.assertEqual(ctl.retry_delay[0],600)
        self.assertGreaterEqual(ctl.blocked_until[0],self.v.now+300)
        before=len(self.v.writes)
        for _ in range(60):
            self.v.advance((195.,1.))
            self.cycle.step()
        self.assertEqual(len(self.v.writes),before)
        self.assertNotIn('unconfirmed_increase',self.v.journal())

    def test_required_rollback_cannot_be_ignored_by_worker(self):
        self.start_upward_probe()
        self.v.advance((1.,1.))
        reply=dict(schema=1,kind='proposal',sequence=21,decision=None,state='a'*64)
        with patch.object(self.client,'exchange',return_value=reply):
            with self.assertRaisesRegex(ValueError,'Required gain rollback'):
                self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())

    def test_confirmation_loss_keeps_marker_and_closes_epoch(self):
        self.start_upward_probe()
        for _ in range(2):
            self.v.advance((202.,1.))
            self.cycle.step()
        self.v.advance((202.,1.))
        with patch.object(self.v.backend,'confirm_gain',return_value=False):
            with self.assertRaisesRegex(ValueError,'Independent gain confirmation changed'):
                self.cycle.step()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())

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


    def test_observation_scope_ends_before_worker_and_native_write(self):
        from contextlib import contextmanager
        active=[False]
        scopes=[]
        @contextmanager
        def observation():
            self.assertFalse(active[0])
            active[0]=True
            scopes.append('enter')
            try:
                yield
            finally:
                active[0]=False
                scopes.append('exit')
        self.cycle.observation=observation
        poll=self.v.collector.poll
        step=self.client.step
        prepare=self.v.backend.prepare
        write=self.v.backend.write
        confirm=self.v.backend.confirm_gain
        def measured(*a,**kw):
            self.assertTrue(active[0])
            return poll(*a,**kw)
        def outside(fn):
            def wrapped(*a,**kw):
                self.assertFalse(active[0])
                return fn(*a,**kw)
            return wrapped
        with patch.object(self.v.collector,'poll',side_effect=measured), \
                patch.object(self.client,'step',side_effect=outside(step)), \
                patch.object(self.v.backend,'prepare',side_effect=outside(prepare)) as prepared, \
                patch.object(self.v.backend,'write',side_effect=outside(write)) as written, \
                patch.object(self.v.backend,'confirm_gain',side_effect=outside(confirm)) as confirmed:
            self.cycle.start()
            for i in range(1,26):
                traffic=(.5,.5) if i<=16 else (195.,1.)
                if self.v.live[1][0]>200.:
                    traffic=(202.,1.)
                self.v.advance(traffic)
                self.cycle.step()
            self.assertGreater(prepared.call_count,0)
            self.assertGreater(written.call_count,0)
            self.assertEqual(confirmed.call_count,1)
            self.assertEqual(self.v.writes,[(0,205.)])
        self.assertEqual(scopes,['enter','exit']*25)
        self.assertFalse(active[0])

    def test_observation_scope_closes_before_fault_cleanup(self):
        from contextlib import contextmanager
        active=[False]
        @contextmanager
        def observation():
            active[0]=True
            try:
                yield
            finally:
                active[0]=False
        self.cycle.observation=observation
        self.cycle.start()
        self.v.advance((1.,1.))
        close=self.client.close
        def closed():
            self.assertFalse(active[0])
            close()
        with patch.object(self.v.collector,'poll',side_effect=ValueError('fixture')), \
                patch.object(self.client,'close',side_effect=closed):
            with self.assertRaisesRegex(ValueError,'fixture'):
                self.cycle.step()
        self.assertFalse(active[0])


    def test_compact_poll_two_fresh_routes_and_two_native_snapshots(self):
        self.v.collector.compact_poll=True
        self.cycle.start()
        self.v.advance((1.,1.))
        calls=[]
        route=self.v.reader.route
        snapshot=self.v.reader.snapshot
        sources=self.v.reader.sources
        probes=self.v.collector.probes
        def trace(name,fn):
            def wrapped():
                calls.append(name)
                return fn()
            return wrapped
        with patch.object(self.v.reader,'route',side_effect=trace('route',route)), \
                patch.object(self.v.reader,'snapshot',side_effect=trace('snapshot',snapshot)), \
                patch.object(self.v.reader,'sources',side_effect=trace('source',sources)), \
                patch.object(self.v.collector,'probes',side_effect=trace('probes',probes)):
            self.cycle.step()
        self.assertEqual(calls,['source','route','snapshot','source',
                                'probes','source','snapshot','route','source'])
        self.assertEqual(self.v.writes,[])

    def test_compact_poll_route_change_during_probes_fails_before_dispatch(self):
        self.v.collector.compact_poll=True
        self.cycle.start()
        self.v.advance((1.,1.))
        def probes():
            self.v.route='d'*64
            return self.v.rtts
        self.v.collector.probes=probes
        with self.assertRaisesRegex(ValueError,'Verified WAN epoch changed'):
            self.cycle.step()
        self.assertEqual(self.client.sequence,0)
        self.assertEqual(self.v.writes,[])

    def test_compact_poll_native_or_source_change_during_probes_refused(self):
        for change in ('native','source'):
            with self.subTest(change=change):
                self.setUp()
                self.v.collector.compact_poll=True
                self.cycle.start()
                self.v.advance((1.,1.))
                def probes():
                    if change=='native':
                        self.v.live=(self.v.live[0],(199.,41.),self.v.live[2])
                    else:
                        self.v.source='d'*64
                    return self.v.rtts
                self.v.collector.probes=probes
                with self.assertRaises(ValueError):
                    self.cycle.step()
                self.assertEqual(self.client.sequence,0)
                self.assertEqual(self.v.writes,[])

    def test_compact_poll_does_not_reduce_prime_recovery_or_backend_evidence(self):
        self.v.collector.compact_poll=True
        with patch.object(self.v.reader,'route',wraps=self.v.reader.route) as route:
            self.cycle.start()
            self.assertEqual(route.call_count,4)
            route.reset_mock()
            self.v.collector.quorum_check(self.v.policy.rates,self.v.counts)
            self.assertEqual(route.call_count,4)
            route.reset_mock()
            self.v.backend.evidence()
            self.assertEqual(route.call_count,2)
        self.assertEqual(self.v.writes,[])


    def test_compact_poll_preserves_full_gain_rollback_and_congestion_traces(self):
        for scenario in ('gain','rollback','decrease'):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.v.collector.compact_poll=True
                self.assertTrue(trace(self.v,self.client,lambda:None,scenario)['match'])


    def test_warm_upload_still_requires_native_gain_confirmation(self):
        for success in (True,False):
            with self.subTest(success=success):
                self.setUp()
                self.client.engine.ctl.learned_hint[1]=45.
                self.cycle.start()
                for _ in range(16):
                    self.v.advance((.5,.5))
                    self.cycle.step()
                for _ in range(5):
                    self.v.advance((1.,39.5))
                    self.cycle.step()
                self.assertEqual(self.v.writes,[(1,41.2)])
                self.assertIn('unconfirmed_increase',self.v.journal())
                for _ in range(9):
                    self.v.advance((1.,41.4 if success else 39.5))
                    row=self.cycle.step()
                    if row['gain_confirmed'] or row['verified_rollback']:
                        break
                self.assertEqual(row['gain_confirmed'],success)
                self.assertEqual(row['verified_rollback'],not success)
                self.assertNotIn('unconfirmed_increase',self.v.journal())
                expected=[(1,41.2)] if success else [(1,41.2),(1,40.)]
                self.assertEqual(self.v.writes,expected)
                self.assertEqual(self.v.policy.rates,(200000,41200 if success else 40000))

    def test_counter_reset_after_verified_write_keeps_recovery_marker(self):
        self.cycle.start()
        for i in range(1,20):
            self.v.advance((.5,.5) if i<=16 else (195.,1.))
            self.cycle.step()
        original=self.v.backend.ops.write_rate
        def write(live,i,rate):
            result=original(live,i,rate)
            self.v.counts=(0,0)
            return result
        self.v.backend.ops.write_rate=write
        self.v.advance((195.,1.))
        with self.assertRaisesRegex(ValueError,'Counter regressed'):
            self.cycle.step()
        self.assertTrue(self.v.policy.closed and self.client.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertEqual(self.v.journal()['allowed'],[[205.,40.]])
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertIsNone(self.v.collector.previous)

    def test_probe_renewal_boundary_from_worker_dispatch_is_terminal(self):
        from trusted_measurements import ProbeTransportBoundary
        self.cycle.start()
        self.v.advance((.1,.1))
        def fail(row):
            raise ProbeTransportBoundary(self.v.counts)
        self.client.step=fail
        receipt=self.v.journal()
        with self.assertRaises(ProbeTransportBoundary):
            self.cycle.step(allow_probe_renewal=True)
        self.assertTrue(self.v.policy.closed and self.client.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(self.v.journal(),receipt)
        self.assertEqual(self.cycle.sequence,0)

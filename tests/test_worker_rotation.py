"""Rotating worker epochs with real disposable journal, no native writes."""
from contextlib import contextmanager
from pathlib import Path
import sys
import signal
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient
import session_lifecycle
import worker_runtime


class RotationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Virtual(tmp.name)
        self.clients=[]
        self.rows=[]
        self.starts=[]
        self.exits=[]
        self.stop=False
        self.fail=False
        self.original=self.v.policy.session

    @contextmanager
    def worker(self,rates,holds,budget):
        if self.fail and self.clients:
            raise ValueError('Replacement launch failed')
        if self.clients:
            self.assertTrue(self.clients[-1].closed)
        self.starts.append((self.v.now,tuple(rates),tuple(holds),self.v.journal(),
                            self.v.policy.sequence))
        client=LocalClient(rates,holds)
        self.clients.append(client)
        def alive():
            if client.closed or client.sequence>=budget:
                raise ValueError('Worker unavailable')
        try:
            yield client,alive
        finally:
            client.close()
            self.exits.append(client.sequence)

    def wait(self):
        self.v.advance((.5,.5) if self.v.now<16 else
                       ((202.,1.) if self.v.live[1][0]>200 else (195.,1.)))

    def run_cycle(self,count=64,**kwargs):
        return session_lifecycle.run_rotating(self.v.policy,self.v.backend,self.v.collector,
            self.worker,count=count,stopping=lambda:self.stop,wait=self.wait,
            publish=self.rows.append,progress=lambda:None,worker_budget=kwargs.pop("worker_budget",32),rotate_at=kwargs.pop("rotate_at",20),**kwargs)

    def test_continuous_light_transitions_across_rotations(self):
        from unittest.mock import Mock
        c=self.v.collector
        c.lean_idle=c.lean_demand=c.compact_poll=True
        c.native_light=Mock(closed=False)
        c.native_light.read.side_effect=lambda old:self.v.counts
        c.native_light.probe.return_value=(10.,12.,14.)
        def wait():
            self.v.advance((30.,2.) if self.v.now%43==22 else (.5,.5))
            self.stop=self.v.now>=501
        self.wait=wait
        result=self.run_cycle(None,worker_budget=72,rotate_at=60)
        self.assertTrue(result['restored'])
        self.assertGreater(len(self.clients),5)
        self.assertGreater(c.native_light.probe.call_count,300)
        self.assertLess(len(self.rows),500)
        self.assertEqual(len(self.rows),sum(self.exits))
        self.assertFalse(self.v.writes)

    def test_idle_startup_resumes_checkpoint_after_fresh_baseline_and_restores_anchor(self):
        self.enable_local_shutdown_fixture()
        notices=[]
        transitions=[]
        def wait():
            self.v.advance((.1,.1))
            if self.v.now>=40:
                self.stop=True
        self.wait=wait
        # The fixture has no cached latency baseline yet. No speedtest or
        # busy sample is provided. Restoration happens after fresh idle RTT.
        result=self.run_cycle(count=None,local_shutdown=True,
            resume_target=lambda:(220000,45000),
            resume_notice=lambda before,after:transitions.append((before,after)),
            lifecycle_notice=lambda **row:notices.append(row))
        self.assertEqual(self.v.writes,[(0,220.),(1,45.),(0,200.),(1,40.)])
        self.assertEqual(result['commits'],2)
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(transitions,[((200000,40000),(220000,45000))])
        self.assertEqual(self.starts[1][1],(220000,45000))
        self.assertEqual(self.starts[1][3]['initial'],[200.,40.])
        self.assertGreaterEqual(self.starts[1][0],15)
        self.assertTrue(any(r['baseline_ready'] and r['verified_rates_kbit']==[220000,45000]
                            for r in self.rows))
        self.assertEqual([r['sequence'] for r in self.rows],list(range(1,len(self.rows)+1)))
        self.assertEqual([n['outcome'] for n in notices if n['event']=='isolated_operating_resume'],['completed'])
        self.assertFalse(self.v.path.exists())

    def test_startup_resume_retries_only_preprepare_expiry_and_retains_anchor(self):
        from broker_evidence import EvidenceFreshnessExpired
        for expire_at in (1,2):
            with self.subTest(expire_at=expire_at):
                # Each run gets an independent disposable native fixture.
                if expire_at==2:
                    self.setUp()
                self.enable_local_shutdown_fixture()
                notices=[]
                transitions=[]
                calls=0
                original=self.v.reader.collect
                def collect():
                    nonlocal calls
                    calls+=1
                    if calls==expire_at:
                        raise EvidenceFreshnessExpired('coherent slow fixture')
                    return original()
                def wait():
                    self.v.advance((.1,.1))
                    if self.v.now>=80:
                        self.stop=True
                    if notices and any(n.get('outcome')=='deferred' for n in notices) and self.v.now<45:
                        self.assertEqual(self.v.writes,[])
                self.wait=wait
                with patch.object(self.v.reader,'collect',side_effect=collect):
                    result=self.run_cycle(count=None,local_shutdown=True,
                        worker_budget=100,rotate_at=88,
                        resume_target=lambda:(220000,45000),
                        resume_notice=lambda before,after:transitions.append((before,after)),
                        lifecycle_notice=lambda **row:notices.append(row))
                self.assertEqual([n['outcome'] for n in notices
                    if n['event']=='isolated_operating_resume'],['deferred','completed'])
                self.assertEqual(transitions,[((200000,40000),(220000,45000))])
                self.assertEqual(self.v.writes,[(0,220.),(1,45.),(0,200.),(1,40.)])
                self.assertEqual(result['commits'],2)
                self.assertFalse(self.v.path.exists())

    def test_scheduled_rotation_defers_readonly_expiry_before_reaping(self):
        from broker_evidence import EvidenceFreshnessExpired
        self.wait=lambda:self.v.advance((.1,.1))
        original=self.v.reader.collect
        calls=0
        def collect():
            nonlocal calls
            calls+=1
            if calls in (1,3):
                # First rotation proof and first replacement proof.
                raise EvidenceFreshnessExpired('coherent slow fixture')
            return original()
        with patch.object(self.v.reader,'collect',side_effect=collect):
            result=self.run_cycle(count=32)
        self.assertEqual(result['rotations'],1)
        self.assertEqual(self.exits[0],21)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_startup_checkpoint_waits_without_current_baseline(self):
        self.enable_local_shutdown_fixture()
        def wait():
            self.v.advance((195.,1.))
            if self.v.now>=40:
                self.stop=True
        self.wait=wait
        result=self.run_cycle(count=None,local_shutdown=True,
            resume_target=lambda:(220000,45000),
            resume_notice=lambda *_:self.fail('No idle reference'))
        self.assertEqual(result['commits'],0)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_learned_ceiling_is_applied_before_dispatch_and_across_rotation(self):
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                client.engine.ctl.learned_hint=[220.,45.]
                yield client,alive
        self.worker=worker
        self.wait=lambda:self.v.advance((.1,.1))
        def ceiling():
            return (220000,45000) if self.v.now<5 else (None,None)
        result=self.run_cycle(count=45,learned_ceiling=ceiling)
        self.assertGreaterEqual(result['rotations'],1)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(all(c.engine.ctl.learned_hint==[None,None] for c in self.clients))

    def test_rotates_without_restoring_until_final_stop(self):
        result=self.run_cycle()
        self.assertGreaterEqual(result['rotations'],2)
        self.assertEqual(result['samples'],64)
        self.assertEqual(result['commits'],1)
        self.assertEqual(result['gain_confirmations'],1)
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual(self.v.policy.session,self.original)
        self.assertEqual(self.v.policy.sequence,1)
        self.assertEqual([r['sequence'] for r in self.rows],list(range(1,65)))
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[16:]))
        self.assertFalse(self.v.path.exists())
        self.assertTrue(all(c.closed for c in self.clients))
        for at,rates,holds,journal,sequence in self.starts[1:]:
            self.assertEqual(rates,(205000,40000))
            self.assertEqual(journal['initial'],[200.,40.])
            self.assertEqual(journal['allowed'],[[205.,40.]])
            self.assertNotIn('unconfirmed_increase',journal)
            self.assertGreaterEqual(holds[0],1800.)
            self.assertEqual(sequence,1)

    def test_unchanged_vendor_generations_preserve_adapted_pair_and_receipt(self):
        notices=[]
        changed=[False]
        injected=0
        original=self.wait
        def wait():
            nonlocal injected
            original()
            if self.v.writes and self.v.backend.gain.probe is None and injected<2:
                changed[0]=True
                injected+=1
        @contextmanager
        def sample_boundary():
            yield changed[0]
            changed[0]=False
        self.wait=wait
        result=session_lifecycle.run_rotating(self.v.policy,self.v.backend,self.v.collector,
            self.worker,count=40,stopping=lambda:False,wait=wait,
            publish=self.rows.append,progress=lambda:None,worker_budget=64,rotate_at=50,
            sample_boundary=sample_boundary,lifecycle_notice=lambda **row:notices.append(row))
        self.assertEqual(injected,2)
        self.assertEqual(result['rotations'],2)
        self.assertEqual(result['commits'],1)
        self.assertEqual(result['gain_confirmations'],1)
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual([r['sequence'] for r in self.rows],list(range(1,41)))
        for at,rates,holds,journal,sequence in self.starts[1:]:
            self.assertEqual(rates,(205000,40000))
            self.assertEqual(journal['initial'],[200.,40.])
            self.assertEqual(journal['allowed'],[[205.,40.]])
            self.assertGreaterEqual(holds[0],1800.)
        self.assertEqual([r['outcome'] for r in notices
                          if r.get('reason')=='vendor_generation_unchanged'],
                         ['started','completed','started','completed'])
        self.assertFalse(self.v.path.exists())

    def test_unchanged_vendor_generation_refuses_pending_gain(self):
        @contextmanager
        def sample_boundary():
            yield self.v.backend.gain.probe is not None
        with self.assertRaisesRegex(ValueError,'Vendor reconciliation requires settled state'):
            self.run_cycle(count=40,sample_boundary=sample_boundary)
        self.assertEqual(len(self.clients),1)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_unchanged_vendor_generation_refuses_changed_receipt(self):
        import adaptive_sqm as sqm
        @contextmanager
        def sample_boundary():
            j=self.v.journal()
            j['initial']=[199.,40.]
            sqm.atomic_json(self.v.path,j)
            yield True
        with self.assertRaises(ValueError):
            self.run_cycle(count=4,sample_boundary=sample_boundary)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.clients),1)
        self.assertTrue(self.v.path.exists())

    def test_generation_at_rotation_reuses_settled_pair_and_recalibrates(self):
        self.wait=lambda:self.v.advance((.1,.1))
        changes=[]
        notices=[]
        @contextmanager
        def rotation_boundary():
            changed=not changes
            changes.append(changed)
            yield changed
        result=self.run_cycle(count=45,rotation_boundary=rotation_boundary,
            lifecycle_notice=lambda **row:notices.append(row))
        self.assertEqual(result['samples'],45)
        self.assertEqual(result['rotations'],2)
        self.assertEqual(changes,[True,False])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.rows[19]['baseline_ready'])
        self.assertFalse(self.rows[20]['baseline_ready'])
        self.assertEqual([r['outcome'] for r in notices if
            r.get('reason')=='vendor_generation_unchanged'],['started','completed'])
        self.assertFalse(self.v.path.exists())

    def test_verified_generation_preserves_idle_reference_after_rotation(self):
        changed=[]
        self.wait=lambda:self.v.advance((.1,.1) if self.v.now<20 else (100.,1.))
        @contextmanager
        def rotation_boundary():
            first=not changed
            changed.append(first)
            yield first
        result=self.run_cycle(count=45,rotation_boundary=rotation_boundary,
            preserve_calibration=True,resync_notice=lambda *a:None)
        self.assertEqual(result['samples'],45)
        self.assertEqual(result['rotations'],2)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[19:]))
        self.assertFalse(self.v.path.exists())

    def test_generation_at_rotation_refuses_pending_gain(self):
        @contextmanager
        def rotation_boundary():
            yield True
        with self.assertRaisesRegex(ValueError,'Vendor reconciliation requires settled state'):
            self.run_cycle(count=40,rotation_boundary=rotation_boundary)
        self.assertEqual(len(self.clients),1)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_local_stop_can_take_current_generation_but_not_adopt_external_rates(self):
        from native_backend import ReloadBoundary
        for drift in (False,True):
            with self.subTest(drift=drift):
                self.setUp()
                self.enable_local_shutdown_fixture()
                def wait():
                    type(self).wait(self)
                    if self.v.writes and self.v.backend.gain.probe is None:
                        self.stop=True
                        if drift:
                            self.v.live=(self.v.live[0],(207.,40.),self.v.live[2])
                self.wait=wait
                @contextmanager
                def boundary():
                    if self.stop:
                        raise ReloadBoundary('new generation')
                    yield
                calls=[]
                @contextmanager
                def stop_boundary():
                    calls.append(True)
                    yield
                options=dict(count=None,local_shutdown=True,boundary=boundary,
                             stop_boundary=stop_boundary)
                if drift:
                    with self.assertRaises(ValueError):
                        self.run_cycle(**options)
                    self.assertTrue(self.v.path.exists())
                    self.assertEqual(self.v.writes,[(0,205.)])
                else:
                    self.assertTrue(self.run_cycle(**options)['restored'])
                    self.assertFalse(self.v.path.exists())
                    self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
                self.assertEqual(calls,[True])

    def test_pending_probe_defers_rotation(self):
        self.run_cycle(count=40)
        self.assertGreater(self.exits[0],20)
        self.assertGreaterEqual(self.starts[1][0],23.)
        self.assertNotIn('unconfirmed_increase',self.starts[1][3])

    def test_failed_replacement_retains_original_journal_no_restore(self):
        self.fail=True
        with self.assertRaisesRegex(ValueError,'Replacement launch failed'):
            self.run_cycle()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertEqual(self.v.journal()['initial'],[200.,40.])
        self.assertEqual(self.v.journal()['allowed'],[[205.,40.]])
        self.assertTrue(self.clients[0].closed)

    def test_external_rate_change_during_replacement_refused(self):
        original=self.worker
        @contextmanager
        def changed(rates,holds,budget):
            with original(rates,holds,budget) as pair:
                if len(self.clients)>1:
                    self.v.live=(self.v.live[0],(207.,40.),self.v.live[2])
                yield pair
        self.worker=changed
        with self.assertRaises(ValueError):
            self.run_cycle()
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertTrue(self.v.path.exists())

    def test_timing_gap_replaces_live_worker_and_discards_calibration(self):
        notices=[]
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5))
            if calls[0]==17:
                self.v.now+=2.
        self.wait=wait
        result=self.run_cycle(count=20,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(notices,[('started','counter_interval_long'),
                                  ('completed','counter_interval_long')])
        self.assertEqual(len(self.clients),2)
        self.assertEqual(self.exits,[16,4])
        self.assertTrue(self.rows[15]['baseline_ready'])
        self.assertFalse(self.rows[16]['baseline_ready'])
        self.assertEqual([row['sequence'] for row in self.rows],list(range(1,21)))
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_gap_with_counter_regression_is_not_resynchronized(self):
        notices=[]
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5))
            if calls[0]==2:
                self.v.now+=2.
                self.v.counts=(0,0)
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'counter_regressed'):
            self.run_cycle(count=4,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_gap_during_pending_gain_remains_terminal(self):
        notices=[]
        original=self.wait
        def wait():
            original()
            if self.v.backend.gain.probe is not None:
                self.v.now+=2.
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'resync requires settled state'):
            self.run_cycle(count=40,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_consecutive_timing_faults_stop_without_loop(self):
        notices=[]
        def wait():
            self.v.advance((.5,.5))
            self.v.now+=2.
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'resync budget exhausted'):
            self.run_cycle(count=3,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(len(notices),2)
        self.assertEqual(len(self.clients),2)
        self.assertEqual(self.rows,[])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_three_resyncs_per_five_minutes_are_maximum(self):
        notices=[]
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5))
            if calls[0]%2:
                self.v.now+=2.
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'resync budget exhausted'):
            self.run_cycle(count=10,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(len(notices),6)
        self.assertEqual(len(self.clients),4)
        self.assertEqual(len(self.rows),3)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_resync_keeps_confirmed_gain_and_trusted_cooldowns(self):
        notices=[]
        injected=[False]
        original=self.wait
        def wait():
            original()
            if self.v.writes and self.v.backend.gain.probe is None and not injected[0]:
                injected[0]=True
                self.v.now+=2.
        result=session_lifecycle.run_rotating(self.v.policy,self.v.backend,self.v.collector,
            self.worker,count=40,stopping=lambda:False,wait=wait,
            publish=self.rows.append,progress=lambda:None,worker_budget=64,rotate_at=50,
            resync_notice=lambda *row:notices.append(row))
        self.assertTrue(injected[0])
        self.assertEqual(result['gain_confirmations'],1)
        self.assertEqual(len(self.clients),2)
        self.assertEqual(self.starts[1][1],(205000,40000))
        self.assertGreaterEqual(self.starts[1][2][0],1800.)
        self.assertEqual(self.starts[1][3]['allowed'],[[205.,40.]])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.path.exists())

    def test_resync_refuses_changed_native_pair_on_replacement(self):
        notices=[]
        original=self.worker
        @contextmanager
        def changed(rates,holds,budget):
            with original(rates,holds,budget) as pair:
                if len(self.clients)>1:
                    self.v.live=(self.v.live[0],(207.,40.),self.v.live[2])
                yield pair
        self.worker=changed
        def wait():
            self.v.advance((.5,.5))
            self.v.now+=2.
        self.wait=wait
        with self.assertRaises(ValueError):
            self.run_cycle(count=3,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(notices,[('started','counter_interval_long')])
        self.assertEqual(self.rows,[])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_quorum_pause_reaps_worker_and_recalibrates_without_writes(self):
        notices=[]
        waits=[0]
        polls=[0]
        def wait():
            waits[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if waits[0]==17 else (10.,12.,14.))
        def paused():
            self.assertTrue(self.clients[-1].closed)
            self.assertEqual(self.v.writes,[])
            self.assertIsNone(self.v.collector.previous)
            polls[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if polls[0]==1 else (10.,12.,14.))
        self.wait=wait
        result=self.run_cycle(count=20,resync_notice=lambda *r:notices.append(r),quorum_wait=paused)
        self.assertEqual(notices,[('started','probe_quorum_lost'),('completed','probe_quorum_lost')])
        self.assertEqual(polls,[3])
        self.assertEqual(self.exits,[16,4])
        self.assertTrue(self.rows[15]['baseline_ready'])
        self.assertFalse(self.rows[16]['baseline_ready'])
        self.assertEqual([r['sequence'] for r in self.rows],list(range(1,21)))
        self.assertEqual(result['samples'],20)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_quorum_recovery_retains_idle_reference_during_sustained_load(self):
        calls=[]
        events=[]
        notices=[]
        def wait():
            calls.append(1)
            loaded=len(calls)>16
            rtts=(None,None,39.) if len(calls)==17 else (35.,37.,39.) if loaded else (10.,12.,14.)
            self.v.advance((100.,2.) if loaded else (.5,.5),rtts)
        def paused():
            self.assertTrue(self.clients[-1].closed)
            self.assertEqual(self.v.writes,[])
            self.assertIsNone(self.v.collector.previous)
            self.assertEqual(len(self.v.collector.recent),0)
            self.assertEqual(len(self.v.collector.quality),0)
            self.assertEqual([len(b) for b in self.v.collector.baseline],[16]*3)
            self.v.advance((100.,2.),(35.,37.,39.))
        self.wait=wait
        result=self.run_cycle(count=640,resync_notice=lambda *r:notices.append(r),
            quorum_wait=paused,preserve_calibration=True,
            lifecycle_notice=lambda **r:events.append(r))
        self.assertEqual(result['samples'],640)
        self.assertEqual(notices,[('started','probe_quorum_lost'),('completed','probe_quorum_lost')])
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[16:]))
        self.assertEqual(self.rows[16]['raw_excess_ms'],25.)
        self.assertIsNone(self.rows[16]['excess_ms'])
        self.assertFalse(self.rows[16]['probe_quality'])
        self.assertEqual(self.rows[18]['excess_ms'],25.)
        self.assertTrue(self.rows[20]['probe_quality'])
        self.assertEqual([list(b) for b in self.v.collector.baseline],[[10.]*16,[12.]*16,[14.]*16])
        self.assertEqual(self.v.writes,[])
        self.assertIn(dict(event='isolated_calibration_recovery',reason='probe_quorum_lost',
                           outcome='preserved'),events)

    def test_retained_calibration_can_reduce_congestion_and_refresh_at_idle(self):
        calls=[]
        def wait():
            calls.append(1)
            n=len(calls)
            if n<=16:
                self.v.advance((.5,.5),(10.,12.,14.))
            elif n==17:
                self.v.advance((195.,1.),(None,None,94.))
            elif n<=27:
                self.v.advance((195.,1.),(90.,92.,94.))
            else:
                self.v.advance((.1,.1),(5.,7.,9.))
        def paused():
            self.assertEqual(self.v.writes,[])
            self.v.advance((195.,1.),(90.,92.,94.))
        self.wait=wait
        self.run_cycle(count=48,resync_notice=lambda *_:None,quorum_wait=paused,
                       preserve_calibration=True)
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[16:]))
        self.assertEqual(self.rows[16]['raw_excess_ms'],80.)
        self.assertTrue(any(r['committed'] and r['verified_rates_kbit'][0]<
                            r['observed_rates_kbit'][0] for r in self.rows[16:26]))
        self.assertEqual([self.v.collector.base(b) for b in self.v.collector.baseline],
                         [5.,7.,9.])
        self.assertFalse(any(v>=90. for b in self.v.collector.baseline for v in b))

    def test_timing_recovery_retains_reference_but_not_recent_samples(self):
        calls=[]
        def wait():
            calls.append(1)
            loaded=len(calls)>16
            self.v.advance((100.,2.) if loaded else (.5,.5),
                           (35.,37.,39.) if loaded else (10.,12.,14.))
            if len(calls)==17:
                self.v.now+=2.
        self.wait=wait
        result=self.run_cycle(count=20,resync_notice=lambda *_:None,
                              preserve_calibration=True)
        self.assertEqual(result['rotations'],1)
        self.assertTrue(self.rows[16]['baseline_ready'])
        self.assertEqual(self.rows[16]['raw_excess_ms'],25.)
        self.assertIsNone(self.rows[16]['excess_ms'])
        self.assertFalse(self.rows[16]['probe_quality'])
        self.assertEqual(self.v.writes,[])

    def test_extended_quorum_pause_retains_reference_without_age_limit(self):
        calls=[]
        polls=[]
        events=[]
        def wait():
            calls.append(1)
            self.v.advance((.5,.5) if len(calls)<=16 else (100.,2.),
                           (None,None,39.) if len(calls)==17 else (35.,37.,39.)
                           if len(calls)>16 else (10.,12.,14.))
        def paused(seconds):
            polls.append(seconds)
            self.v.advance((100.,2.),(35.,37.,39.))
            if len(polls)==1:
                self.v.now+=7*86400.
        self.wait=wait
        self.run_cycle(count=20,resync_notice=lambda *_:None,quorum_wait=lambda:None,
            extended_quorum_wait=paused,preserve_calibration=True,
            lifecycle_notice=lambda **r:events.append(r))
        self.assertTrue(self.rows[15]['baseline_ready'])
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[16:]))
        self.assertEqual(self.rows[16]['raw_excess_ms'],25.)
        self.assertEqual([list(b) for b in self.v.collector.baseline],[[10.]*16,[12.]*16,[14.]*16])
        self.assertIn(dict(event='isolated_calibration_recovery',reason='probe_quorum_lost',
                           outcome='preserved'),events)
        self.assertEqual(self.v.writes,[])

    def test_continuous_quorum_reference_requires_original_generation_and_counter_epoch(self):
        for fault in ('none','first_generation','later_generation','counter_reset','missing_generation'):
            with self.subTest(fault=fault):
                self.setUp()
                self.enable_local_shutdown_fixture()
                calls=[]
                polls=[]
                accepted=[]
                def wait():
                    calls.append(1)
                    self.v.advance((.5,.5) if len(calls)<=16 else (100.,2.),
                                   (None,None,39.) if len(calls)==17 else (35.,37.,39.)
                                   if len(calls)>16 else (10.,12.,14.))
                    if len(self.rows)>=20:
                        self.stop=True
                def paused(seconds):
                    polls.append(seconds)
                    self.v.advance((100.,2.),(35.,37.,39.))
                    if fault=='counter_reset' and len(polls)==1:
                        self.v.counts=(0,0)
                @contextmanager
                def pause_boundary():
                    yield 'new' if fault=='first_generation' or (
                        fault=='later_generation' and len(polls)>1) else 'old'
                self.wait=wait
                result=self.run_cycle(count=None,local_shutdown=True,continuous_wan_wait=True,
                    wan_wait=paused,quorum_wait=lambda:paused(2.),extended_quorum_wait=paused,
                    resync_notice=lambda *_:None,pause_boundary=pause_boundary,
                    accept_pause_generation=accepted.append,preserve_calibration=True,
                    calibration_generation=None if fault=='missing_generation' else lambda:'old')
                self.assertEqual(result['rotations'],1)
                self.assertTrue(self.rows[15]['baseline_ready'])
                self.assertEqual([r['baseline_ready'] for r in self.rows[16:]],
                                 [fault=='none']*4)
                self.assertEqual(self.rows[16]['raw_excess_ms'],25. if fault=='none' else None)
                self.assertEqual(self.v.writes,[])
                self.assertEqual(len(accepted),1)

    def test_pause_generation_change_requires_two_new_quorums(self):
        for kind in ('quorum','wan'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                self.setUp()
                self.enable_local_shutdown_fixture()
                lost=self.wan_loss_fixture() if kind=='wan' else None
                polls=[]
                accepted=[]
                held=[False]
                def wait():
                    self.v.advance((.1,.1),(None,None,14.) if kind=='quorum' and
                        not polls else (10.,12.,14.))
                    if lost is not None and len(self.clients)==1 and self.clients[0].sequence==2:
                        lost[0]=True
                    if len(self.clients)>1 and self.clients[-1].sequence>=2:
                        self.stop=True
                def paused(seconds):
                    self.assertFalse(held[0])
                    self.assertTrue(self.clients[0].closed)
                    self.assertEqual(self.v.writes,[])
                    polls.append(seconds)
                    self.v.advance((.1,.1))
                    if lost is not None:
                        lost[0]=False
                @contextmanager
                def boundary():
                    held[0]=True
                    try:
                        yield 'first' if len(polls)==1 else 'second'
                    finally:
                        held[0]=False
                def accept(stamp):
                    self.assertTrue(held[0])
                    self.assertEqual(len(polls),3)
                    accepted.append(stamp)
                self.wait=wait
                result=self.run_cycle(count=None,local_shutdown=True,continuous_wan_wait=True,
                    wan_wait=paused,quorum_wait=lambda:paused(2.),extended_quorum_wait=paused,
                    resync_notice=lambda *_:None,pause_boundary=boundary,accept_pause_generation=accept)
                self.assertEqual(accepted,['second'])
                self.assertEqual(result['rotations'],1)
                self.assertEqual(self.v.writes,[])
                self.assertFalse(self.v.path.exists())

    def generation_storm(self,mode):
        self.enable_local_shutdown_fixture()
        held=[False]
        polls=[]
        accepted=[]
        notices=[]
        def wait():
            self.v.advance((.1,.1))
            self.stop=(len(self.clients)>7 and len(self.rows)>=3) or self.v.now>400
        @contextmanager
        def boundary():
            self.assertFalse(held[0])
            held[0]=True
            try:
                yield len(self.clients)<=7
            finally:
                held[0]=False
        @contextmanager
        def guard():
            with boundary():
                yield len(polls) if mode=='churn' else 'settled'
        def paused(seconds):
            self.assertFalse(held[0])
            self.assertEqual(len(self.clients),7)
            self.assertTrue(self.clients[-1].closed)
            self.assertEqual(self.v.writes,[])
            polls.append(seconds)
            for _ in range(int(seconds)):
                self.v.advance((.1,.1))
            if mode=='stop':
                self.stop=True
            if mode=='loss':
                self.v.rtts=(None,None,11.)
            if mode=='drift':
                self.v.live=(self.v.live[0],(190.,40.),self.v.live[2])
        def accept(stamp):
            self.assertTrue(held[0])
            self.assertGreaterEqual(sum(polls),295)
            self.assertEqual(mode,'stable')
            accepted.append(stamp)
        self.wait=wait
        result=self.run_cycle(count=None,local_shutdown=True,continuous_wan_wait=True,
            wan_wait=paused,config_wait=paused,sample_boundary=boundary,stop_boundary=guard,
            pause_boundary=guard,accept_pause_generation=accept,
            resync_notice=lambda *a:notices.append(a))
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())
        self.assertEqual(notices[0],('started','firewall_reload_pending'))
        if mode=='stable':
            self.assertEqual(accepted,['settled'])
            self.assertEqual(notices[-1],('completed','firewall_reload_pending'))
            self.assertEqual(result['rotations'],7)
            self.assertEqual(len(self.rows),3)
            self.assertFalse(self.rows[0]['baseline_ready'])
        else:
            self.assertEqual(len(self.clients),7)
            self.assertFalse(accepted)

    def test_storm_settles_without_reusing_worker(self):
        self.generation_storm('stable')

    def test_storm_local_stop_during_backoff(self):
        self.generation_storm('stop')

    def test_storm_refuses_unavailable_quorum(self):
        with self.assertRaisesRegex(ValueError,'Vendor pause quorum'):
            self.generation_storm('loss')
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.clients),7)

    def test_storm_refuses_drift(self):
        with self.assertRaises(ValueError):
            self.generation_storm('drift')
        self.assertEqual(len(self.clients),7)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_storm_refuses_unsettled_generation(self):
        with self.assertRaisesRegex(ValueError,'Excessive unchanged'):
            self.generation_storm('churn')
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.clients),7)

    def test_pause_generation_churn_never_accepts_or_starts_new_worker(self):
        self.enable_local_shutdown_fixture()
        self.wait=lambda:self.v.advance((.1,.1),(None,None,14.))
        polls=[]
        def paused(seconds):
            polls.append(seconds)
            self.v.advance((.1,.1))
        @contextmanager
        def boundary():
            yield len(polls)
        with self.assertRaisesRegex(ValueError,'Excessive unchanged vendor generations'):
            self.run_cycle(count=None,local_shutdown=True,continuous_wan_wait=True,
                wan_wait=paused,quorum_wait=lambda:paused(2.),extended_quorum_wait=paused,
                resync_notice=lambda *_:None,pause_boundary=boundary,
                accept_pause_generation=lambda _:self.fail('unverified generation'))
        self.assertEqual(len(self.clients),1)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_quorum_pause_does_not_hold_vendor_lock_while_waiting(self):
        notices=[]
        held=[False]
        calls=[0]
        @contextmanager
        def boundary():
            self.assertFalse(held[0])
            held[0]=True
            try:
                yield
            finally:
                held[0]=False
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if calls[0]==2 else (10.,12.,14.))
        def paused():
            self.assertFalse(held[0])
            self.assertTrue(self.clients[-1].closed)
            self.v.advance((.5,.5))
        self.wait=wait
        self.run_cycle(count=4,boundary=boundary,resync_notice=lambda *r:notices.append(r),quorum_wait=paused)
        self.assertEqual(len(notices),2)
        self.assertEqual(self.v.writes,[])

    def test_quorum_pause_timeout_keeps_journal(self):
        notices=[]
        self.wait=lambda:self.v.advance((.5,.5),(None,None,14.))
        def paused():
            self.v.advance((.5,.5),(None,None,14.))
            self.v.now+=2.
        with self.assertRaisesRegex(ValueError,'Quorum pause deadline exceeded'):
            self.run_cycle(count=4,resync_notice=lambda *r:notices.append(r),quorum_wait=paused)
        self.assertEqual(notices,[('started','probe_quorum_lost')])
        self.assertEqual(len(self.clients),1)
        self.assertEqual(self.rows,[])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_quorum_pause_refuses_counter_reset(self):
        self.wait=lambda:self.v.advance((.5,.5),(None,None,14.))
        def paused():
            self.v.advance((.5,.5))
            self.v.counts=(0,0)
        with self.assertRaisesRegex(ValueError,'Counter regressed during quorum pause'):
            self.run_cycle(count=4,resync_notice=lambda *r:None,quorum_wait=paused)
        self.assertEqual(len(self.clients),1)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_quorum_pause_refuses_route_or_native_pair_change(self):
        for field in ('route','live'):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                @contextmanager
                def worker(rates,holds,budget):
                    client=LocalClient(rates,holds)
                    try:
                        yield client,lambda:None
                    finally:
                        client.close()
                def paused():
                    v.advance((.5,.5))
                    if field=='route':
                        v.route='d'*64
                    else:
                        v.live=(v.live[0],(207.,40.),v.live[2])
                with self.assertRaises(ValueError):
                    session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
                        count=4,stopping=lambda:False,wait=lambda:v.advance((.5,.5),(None,None,14.)),
                        publish=lambda r:self.fail('invalid sample'),progress=lambda:None,
                        resync_notice=lambda *r:None,quorum_wait=paused)
                self.assertEqual(v.writes,[])
                self.assertTrue(v.path.exists())

    def test_quorum_pause_refuses_pending_gain(self):
        original=self.wait
        def wait():
            original()
            if self.v.backend.gain.probe is not None:
                self.v.rtts=(None,None,14.)
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'Quorum pause requires settled state'):
            self.run_cycle(count=40,resync_notice=lambda *r:self.fail('unsafe pause'),
                           quorum_wait=lambda:self.fail('unsafe wait'))
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_expired_rollback_recovers_without_replaying_worker_proposal(self):
        notices=[]
        rollbacks=[]
        expired=[]
        original=self.v.backend.prepare
        def prepare(intent):
            original(intent)
            if intent.desired[0]<intent.previous[0] and len(expired)<2:
                # First expiry during the worker proposal, second during
                # trusted paused gain rollback; neither may dispatch.
                expired.append(True)
                self.v.now+=2.01
        self.v.backend.prepare=prepare
        def wait():
            traffic=(.5,.5) if self.v.now<16 or self.v.live[1][0]>200 or expired else (195.,1.)
            self.v.advance(traffic)
        self.wait=wait
        result=self.run_cycle(count=40,resync_notice=lambda *r:notices.append(r),
            quorum_wait=lambda:self.v.advance((.1,.1)),recover_pending_quorum=True,
            recover_controller_fault=True,preserve_calibration=True,
            pending_rollback_notice=rollbacks.append)
        self.assertTrue(result['ok'])
        self.assertEqual(expired,[True,True])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual(result['commits'],2)
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(len(rollbacks),1)
        self.assertEqual(notices,[('started','controller_transaction_expired'),
                                  ('completed','controller_transaction_expired')])
        self.assertFalse(self.v.path.exists())

    def test_expired_gain_confirmation_reverts_unconfirmed_probe(self):
        from broker_policy import EvidenceFreshnessExpired
        notices=[]
        expired=[]
        original=self.v.backend.evidence
        def evidence():
            if self.v.backend.gain.probe is not None and not expired:
                # The next proof at independent confirmation expires.
                expired.append(True)
                raise EvidenceFreshnessExpired('fixture slow confirmation')
            return original()
        self.v.backend.evidence=evidence
        def wait():
            traffic=(.5,.5) if self.v.now<16 or expired else (
                (202.,1.) if self.v.live[1][0]>200 else (195.,1.))
            self.v.advance(traffic)
        self.wait=wait
        result=self.run_cycle(count=40,resync_notice=lambda *r:notices.append(r),
            quorum_wait=lambda:self.v.advance((.1,.1)),recover_pending_quorum=True,
            recover_controller_fault=True,preserve_calibration=True)
        self.assertTrue(result['ok'])
        self.assertEqual(expired,[True])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(notices,[('started','controller_transaction_expired'),
                                  ('completed','controller_transaction_expired')])

    def test_controller_gap_after_verified_rollback_recovers_at_same_rates(self):
        notices=[]
        events=[]
        slowed=[]
        original=LocalClient.exchange
        def exchange(client,row):
            result=original(client,row)
            if row['kind']=='applied' and row['rates']==[200000,40000] and not slowed:
                slowed.append(True)
                self.v.now+=5.5
            return result
        def wait():
            traffic=(.5,.5) if self.v.now<16 or self.v.live[1][0]>200 or slowed else (195.,1.)
            self.v.advance(traffic)
        self.wait=wait
        with patch.object(LocalClient,'exchange',exchange):
            result=self.run_cycle(count=40,worker_budget=40,rotate_at=28,resync_notice=lambda *r:notices.append(r),
                quorum_wait=lambda:self.v.advance((.1,.1)),recover_pending_quorum=True,
                recover_controller_fault=True,preserve_calibration=True,
                lifecycle_notice=lambda **r:events.append(r))
        self.assertEqual(slowed,[True])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual(result['commits'],2)
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(notices,[('started','controller_sample_gap'),('completed','controller_sample_gap')])
        self.assertIn(dict(event='isolated_calibration_recovery',
                           reason='controller_sample_gap',outcome='preserved'),events)
        self.assertTrue(all(r['baseline_ready'] for r in self.rows[15:]))
        self.assertFalse(self.v.path.exists())

    def test_controller_ack_loss_after_gain_rolls_back_exactly_once(self):
        notices=[]
        rollbacks=[]
        lost=[]
        original=LocalClient.exchange
        def exchange(client,row):
            if row['kind']=='applied' and row['rates'][0]>200000 and not lost:
                lost.append(True)
                raise EOFError('fixture worker died after native commit')
            return original(client,row)
        def wait():
            traffic=(.5,.5) if self.v.now<16 or lost else (195.,1.)
            self.v.advance(traffic)
        self.wait=wait
        with patch.object(LocalClient,'exchange',exchange):
            result=self.run_cycle(count=40,resync_notice=lambda *r:notices.append(r),
                quorum_wait=lambda:self.v.advance((.1,.1)),recover_pending_quorum=True,
                recover_controller_fault=True,preserve_calibration=True,
                pending_rollback_notice=rollbacks.append)
        self.assertEqual(lost,[True])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertEqual(result['commits'],2)
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(len(rollbacks),1)
        self.assertEqual(notices,[('started','controller_ack_eof'),('completed','controller_ack_eof')])
        self.assertFalse(self.v.path.exists())

    def test_controller_sample_loss_and_invalid_response_are_distinct(self):
        original=LocalClient.exchange
        for error,recover in ((TimeoutError('fixture stall'),True),
                              (ValueError('fixture malformed response'),False)):
            with self.subTest(recover=recover):
                self.setUp()
                attempts=[]
                notices=[]
                self.wait=lambda:self.v.advance((.5,.5))
                def exchange(client,row):
                    if row['kind']=='sample' and not attempts and self.v.now>=17:
                        attempts.append(True)
                        raise error
                    return original(client,row)
                def run():
                    return self.run_cycle(count=40,resync_notice=lambda *r:notices.append(r),
                        quorum_wait=lambda:self.v.advance((.1,.1)),recover_pending_quorum=True,
                        recover_controller_fault=True,preserve_calibration=True)
                with patch.object(LocalClient,'exchange',exchange):
                    if recover:
                        self.assertTrue(run()['ok'])
                        self.assertEqual(notices,[('started','controller_sample_timeout'),
                                                  ('completed','controller_sample_timeout')])
                        self.assertFalse(self.v.path.exists())
                    else:
                        with self.assertRaisesRegex(ValueError,'fixture malformed'):
                            run()
                        self.assertEqual(notices,[])
                        self.assertTrue(self.v.path.exists())
                self.assertEqual(attempts,[True])
                self.assertEqual(self.v.writes,[])

    def test_controller_recovery_retries_transient_launch_with_backoff(self):
        notices=[]
        events=[]
        launches=[]
        failures=[]
        original=LocalClient.exchange
        worker=self.worker
        @contextmanager
        def flaky_worker(*args):
            launches.append(self.v.now)
            if self.clients and len(failures)<2:
                failures.append('worker_launch_timeout' if failures else 'worker_launch_resource')
                raise worker_runtime.WorkerLaunchUnavailable(failures[-1])
            with worker(*args) as pair:
                yield pair
        def exchange(client,row):
            if row['kind']=='sample' and self.v.now>=17 and not failures:
                raise EOFError('fixture worker lost')
            return original(client,row)
        def paused(seconds):
            self.v.advance((.1,.1))
            self.v.now+=seconds-1
        self.worker=flaky_worker
        self.wait=lambda:self.v.advance((.5,.5))
        with patch.object(LocalClient,'exchange',exchange):
            result=self.run_cycle(count=20,resync_notice=lambda *r:notices.append(r),
                quorum_wait=lambda:self.v.advance((.1,.1)),extended_quorum_wait=paused,
                recover_pending_quorum=True,recover_controller_fault=True,
                lifecycle_notice=lambda **r:events.append(r))
        self.assertTrue(result['ok'])
        self.assertEqual(len(failures),2)
        self.assertEqual([x['reason'] for x in events if x['event']=='isolated_controller_retry'],failures)
        self.assertGreaterEqual(launches[2]-launches[1],5.)
        self.assertGreaterEqual(launches[3]-launches[2],15.)
        self.assertEqual([x['retry_seconds'] for x in events if x['event']=='isolated_controller_retry'],[5.,15.])
        self.assertEqual(notices,[('started','controller_sample_eof'),('completed','controller_sample_eof')])
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_controller_recovery_refuses_changed_journal(self):
        original=LocalClient.exchange
        def exchange(client,row):
            if row['kind']=='sample' and self.v.now>=17:
                raise EOFError('fixture worker lost')
            return original(client,row)
        def paused():
            from adaptive_sqm import atomic_json
            row=self.v.journal()
            row['allowed']=[[190.,40.]]
            atomic_json(self.v.path,row)
            self.v.advance((.1,.1))
        self.wait=lambda:self.v.advance((.5,.5))
        with patch.object(LocalClient,'exchange',exchange):
            with self.assertRaises(ValueError):
                self.run_cycle(count=40,resync_notice=lambda *r:None,quorum_wait=paused,
                    recover_pending_quorum=True,recover_controller_fault=True)
        self.assertEqual(len(self.clients),1)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_pending_gain_quorum_loss_rolls_back_after_fresh_quorum(self):
        for direction in (0,1):
            with self.subTest(direction=direction):
                self.setUp()
                notices=[]
                events=[]
                rollbacks=[]
                polls=[]
                def wait():
                    if polls:
                        self.v.advance((.1,.1))
                        return
                    traffic=(.5,.5) if self.v.now<16 else (
                        (195.,1.) if direction==0 else (1.,39.))
                    self.v.advance(traffic,(None,None,14.) if self.v.backend.gain.probe
                                   is not None else (10.,12.,14.))
                def paused():
                    self.assertTrue(self.clients[-1].closed)
                    self.assertEqual(len(self.v.writes),1)
                    self.assertIn('unconfirmed_increase',self.v.journal())
                    self.assertTrue(self.v.backend.gain.failed)
                    polls.append(1)
                    self.v.advance((.1,.1),(None,None,14.) if len(polls)<=3 else (10.,12.,14.))
                self.wait=wait
                result=self.run_cycle(count=40,resync_notice=lambda *r:notices.append(r),
                    quorum_wait=paused,recover_pending_quorum=True,preserve_calibration=True,
                    lifecycle_notice=lambda **r:events.append(r),
                    pending_rollback_notice=rollbacks.append)
                self.assertEqual(polls,[1]*5)
                self.assertEqual(notices,[('started','probe_quorum_lost'),('completed','probe_quorum_lost')])
                self.assertEqual(result['samples'],40)
                self.assertEqual(result['commits'],2)
                self.assertEqual(result['gain_confirmations'],0)
                self.assertEqual(len(self.v.writes),2)
                self.assertEqual(self.v.writes[0][0],direction)
                self.assertEqual(self.v.writes[1],(direction,(200.,40.)[direction]))
                self.assertEqual(len(rollbacks),1)
                self.assertEqual(rollbacks[0].desired,(200000,40000))
                self.assertEqual([r['sequence'] for r in self.rows],list(range(1,41)))
                self.assertEqual(sum(r['committed'] for r in self.rows),1)
                self.assertEqual(sum(r['gain_confirmed'] for r in self.rows),0)
                self.assertEqual(len([r for r in events if r['event']=='isolated_probe_rollback']),1)
                self.assertIn(dict(event='isolated_calibration_recovery',
                                   reason='probe_quorum_lost',outcome='preserved'),events)
                self.assertTrue(all(r['baseline_ready'] for r in self.rows[15:]))
                recovered=[start for start in self.starts if start[4]==2]
                self.assertTrue(recovered)
                for _,rates,holds,journal,_ in recovered:
                    self.assertEqual(rates,(200000,40000))
                    self.assertNotIn('unconfirmed_increase',journal)
                    self.assertGreaterEqual(holds[0],1800.)
                self.assertTrue(all(c.closed for c in self.clients))
                self.assertFalse(self.v.path.exists())

    def test_pending_gain_quorum_recovery_refuses_drift_and_uncertain_writes(self):
        from adaptive_sqm import atomic_json
        for field in ('route','native','source','counter','journal','postwrite'):
            with self.subTest(field=field):
                self.setUp()
                def wait():
                    RotationTests.wait(self)
                    if self.v.backend.gain.probe is not None:
                        self.v.rtts=(None,None,14.)
                self.wait=wait
                calls=[]
                write=self.v.backend.ops.write_rate
                def uncertain(*args):
                    result=write(*args)
                    if len(self.v.writes)==2:
                        self.v.rtts=(None,None,14.)
                    return result
                if field=='postwrite':
                    self.v.backend.ops.write_rate=uncertain
                def paused():
                    calls.append(1)
                    self.assertTrue(self.clients[-1].closed)
                    self.assertEqual(self.v.writes,[(0,205.)])
                    self.v.advance((.1,.1))
                    if field=='route':
                        self.v.route='d'*64
                    elif field=='native':
                        self.v.live=(self.v.live[0],(206.,40.),self.v.live[2])
                    elif field=='source':
                        self.v.source='e'*64
                    elif field=='counter':
                        self.v.counts=(0,0)
                    elif field=='journal':
                        j=self.v.journal()
                        j['initial']=[199.,40.]
                        atomic_json(self.v.path,j)
                with self.assertRaises(ValueError):
                    self.run_cycle(count=40,resync_notice=lambda *_:None,quorum_wait=paused,
                                   recover_pending_quorum=True,
                                   pending_rollback_notice=lambda _:self.fail('unsafe rollback receipt'))
                self.assertTrue(calls)
                self.assertEqual(self.v.writes,[(0,205.),(0,200.)] if field=='postwrite' else [(0,205.)])
                self.assertTrue(self.v.path.exists())
                self.assertIn('unconfirmed_increase',self.v.journal())
                self.assertTrue(all(c.closed for c in self.clients))

    def test_pending_gain_quorum_timeout_or_stop_keeps_receipt(self):
        for stop in (False,True):
            with self.subTest(stop=stop):
                self.setUp()
                def wait():
                    RotationTests.wait(self)
                    if self.v.backend.gain.probe is not None:
                        self.v.rtts=(None,None,14.)
                self.wait=wait
                calls=[]
                def paused():
                    calls.append(1)
                    self.assertTrue(self.clients[-1].closed)
                    self.assertEqual(self.v.writes,[(0,205.)])
                    self.v.advance((.1,.1),(None,None,14.))
                    self.v.now+=2.
                    if stop:
                        self.stop=True
                with self.assertRaisesRegex(ValueError,'Quorum pause (interrupted by stop|deadline exceeded)'):
                    self.run_cycle(count=40,resync_notice=lambda *_:None,quorum_wait=paused,
                                   recover_pending_quorum=True)
                self.assertTrue(calls)
                self.assertEqual(self.v.writes,[(0,205.)])
                self.assertIn('unconfirmed_increase',self.v.journal())
                self.assertTrue(all(c.closed for c in self.clients))

    def test_quorum_pause_stop_retains_receipt_without_writes(self):
        self.wait=lambda:self.v.advance((.5,.5),(None,None,14.))
        def paused():
            self.stop=True
        with self.assertRaisesRegex(ValueError,'Quorum pause interrupted by stop'):
            self.run_cycle(count=4,resync_notice=lambda *r:None,quorum_wait=paused)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.clients),1)

    def test_quorum_pause_budget_blocks_repeated_episodes(self):
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if calls[0]%2 else (10.,12.,14.))
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'Quorum pause budget exhausted'):
            self.run_cycle(count=10,resync_notice=lambda *r:None,quorum_wait=lambda:self.v.advance((.5,.5)))
        self.assertEqual(len(self.clients),4)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_bad_rotation_budget_refused(self):
        with self.assertRaises(ValueError):
            session_lifecycle.run_rotating(self.v.policy,self.v.backend,self.v.collector,
                self.worker,count=64,stopping=lambda:False,wait=self.wait,publish=self.rows.append,
                progress=lambda:None,worker_budget=32,rotate_at=25)
        self.assertEqual(self.clients,[])
        self.assertEqual(self.v.writes,[])

    def test_untrusted_proposal_cannot_bypass_rotation_hold(self):
        original=self.worker
        @contextmanager
        def forged(rates,holds,budget):
            with original(rates,holds,budget) as pair:
                client,_=pair
                if len(self.clients)>1:
                    reply=dict(schema=1,kind='proposal',sequence=1,
                               decision=[0,210000,'increase_down'],state='a'*64)
                    with patch.object(client,'exchange',return_value=reply):
                        yield pair
                else:
                    yield pair
        self.worker=forged
        with self.assertRaisesRegex(ValueError,'rotation cooldown'):
            self.run_cycle()
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertTrue(self.v.policy.closed)
        self.assertTrue(self.v.path.exists())

    def test_rotation_holds_do_not_extend_without_new_verified_write(self):
        client=LocalClient()
        cycle=self.v.cycle(client,lambda:None)
        self.v.now=5.*365*86400
        self.v.policy.last_write=self.v.now-10.
        holds=cycle.rotation_holds()
        self.assertEqual(holds,(self.v.now+1790.,self.v.now+20.))
        cycle.holds=holds
        for _ in range(100):
            self.v.now+=3500.
            self.assertEqual(cycle.rotation_holds(),holds)
        self.assertLess(holds[0],self.v.now)
        cycle.close()

    def test_holds_strictly_validated(self):
        self.assertEqual(worker_runtime.validate_holds((1800.,30.)),[1800.,30.])
        for value in ((0.,30.),(float('inf'),0.),(True,0.),(0.,),(-1.,0.)):
            with self.assertRaises(ValueError):
                worker_runtime.validate_holds(value)


    def test_worker_feedback_cannot_shorten_initial_rotation_hold(self):
        client=LocalClient(holds=(1800.,30.))
        # Model a later controller feedback update replacing its own timers.
        client.engine.ctl.blocked_until=[1.,1.]
        client.engine.ctl.down_until=[1.,1.]
        for sequence in range(1,7):
            reply=client.step(dict(schema=1,kind='sample',sequence=sequence,
                at=30.+sequence,rates=[200000,40000],traffic=[195.,1.],
                delay=1.,raw=1.,ready=True,quality=True,quorum=True))
            self.assertIsNone(reply['decision'])
            self.assertGreaterEqual(min(client.engine.ctl.blocked_until),1800.)
        client.close()


    def test_continuous_mode_rotates_until_explicit_stop(self):
        def publish(row):
            self.rows.append(row)
            if row['sequence']==64:
                self.stop=True
        result=session_lifecycle.run_rotating(self.v.policy,self.v.backend,self.v.collector,
            self.worker,count=None,stopping=lambda:self.stop,wait=self.wait,publish=publish,
            progress=lambda:None,worker_budget=32,rotate_at=20)
        self.assertEqual(result['reason'],'stopped')
        self.assertEqual(result['samples'],64)
        self.assertGreaterEqual(result['rotations'],2)
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertTrue(all(c.closed for c in self.clients))
        self.assertFalse(self.v.path.exists())

    def test_continuous_mode_replacement_failure_remains_terminal(self):
        self.fail=True
        with self.assertRaisesRegex(ValueError,'Replacement launch failed'):
            self.run_cycle(count=None)
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertTrue(self.v.path.exists())

    def test_vendor_boundary_reaps_worker_and_preserves_journal_without_restore(self):
        import native_backend
        calls=[0]
        @contextmanager
        def boundary():
            calls[0]+=1
            if calls[0]==3:
                raise native_backend.ReloadBoundary('fixture reload')
            yield
        with self.assertRaises(native_backend.ReloadBoundary):
            self.run_cycle(count=None,boundary=boundary)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())
        self.assertTrue(self.v.policy.closed)
        self.assertTrue(all(c.closed for c in self.clients))
        self.assertEqual(len(self.exits),1)


    def test_lifecycle_notices_after_verified_rotation_and_stop(self):
        notices=[]
        result=self.run_cycle(count=64,lifecycle_notice=lambda **row:notices.append(row))
        self.assertEqual(notices[0],dict(event='isolated_worker_ready',limit_mbps=[200.,40.]))
        rotations=[r for r in notices if r['event']=='isolated_worker_rotation']
        self.assertEqual([r['outcome'] for r in rotations],['started','completed']*result['rotations'])
        self.assertEqual(notices[-1],dict(event='restored',reason='isolated_clean_stop',limit_mbps=[200.,40.]))
        self.assertFalse(self.v.path.exists())


    def test_extended_quorum_pause_recovers_after_minutes_without_writes(self):
        notices=[]
        intervals=[]
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if calls[0]==1 else (10.,12.,14.))
        def paused(seconds):
            intervals.append(seconds)
            self.assertTrue(self.clients[-1].closed)
            self.assertEqual(self.v.writes,[])
            self.v.advance((.5,.5),(None,None,14.) if self.v.now<180. else (10.,12.,14.))
            self.v.now+=seconds
        self.wait=wait
        result=self.run_cycle(count=4,resync_notice=lambda *r:notices.append(r),
                              quorum_wait=lambda:self.fail('short pause used'),
                              extended_quorum_wait=paused)
        self.assertEqual(result['samples'],4)
        self.assertEqual(notices,[('started','probe_quorum_lost'),('completed','probe_quorum_lost')])
        self.assertGreater(self.v.now,180.)
        self.assertIn(5.,intervals)
        self.assertEqual(intervals[0],2.)
        self.assertEqual(len(self.clients),2)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_mixed_fault_types_share_automatic_recovery_budget(self):
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5),(None,None,14.) if calls[0] in (3,7) else (10.,12.,14.))
            if calls[0] in (1,5):
                self.v.now+=2.
        self.wait=wait
        notices=[]
        with self.assertRaisesRegex(ValueError,'Quorum pause budget exhausted'):
            self.run_cycle(count=10,resync_notice=lambda *r:notices.append(r),
                           quorum_wait=lambda:self.v.advance((.5,.5)))
        self.assertEqual(len(notices),6)
        self.assertEqual(len(self.clients),4)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())


    def exit_fixture(self,status,when):
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                def checked():
                    if len(self.clients)==1 and when(client):
                        raise worker_runtime.WorkerExited(status)
                    alive()
                yield client,checked
        self.worker=worker

    def test_predispatch_sigkill_recovery_preserves_receipt_and_recalibrates(self):
        self.wait=lambda:self.v.advance((.5,.5))
        self.exit_fixture(-signal.SIGKILL,lambda c:c.sequence==16)
        notices=[]
        result=self.run_cycle(count=19,recover_worker_exit=True,
                              resync_notice=lambda *r:notices.append(r))
        self.assertEqual(result['rotations'],1)
        self.assertEqual(notices,[('started','worker_sigkill'),('completed','worker_sigkill')])
        self.assertEqual(self.exits,[16,3])
        self.assertEqual(self.starts[1][3]['initial'],[200.,40.])
        self.assertEqual(self.starts[1][3]['allowed'],[[200.,40.]])
        self.assertTrue(self.rows[15]['baseline_ready'])
        self.assertFalse(self.rows[16]['baseline_ready'])
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_unclassified_exit_or_security_signal_remains_terminal(self):
        for status in (0,1,-signal.SIGTERM,-signal.SIGXCPU,-signal.SIGSYS):
            with self.subTest(status=status):
                self.setUp()
                self.exit_fixture(status,lambda c:c.sequence==2)
                notices=[]
                with self.assertRaises(worker_runtime.WorkerExited):
                    self.run_cycle(count=5,recover_worker_exit=True,
                                   resync_notice=lambda *r:notices.append(r))
                self.assertEqual(notices,[])
                self.assertEqual(len(self.clients),1)
                self.assertTrue(self.v.path.exists())
                self.assertEqual(self.v.writes,[])

    def test_sigkill_during_pending_gain_is_terminal(self):
        armed=[False]
        original=self.wait
        def wait():
            original()
            armed[0]=self.v.backend.gain.probe is not None
        self.wait=wait
        self.exit_fixture(-signal.SIGKILL,lambda c:armed[0])
        notices=[]
        with self.assertRaisesRegex(ValueError,'requires settled state'):
            self.run_cycle(count=40,recover_worker_exit=True,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_sigkill_during_dispatch_is_not_replayed(self):
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                def exchange(row):
                    raise worker_runtime.WorkerExited(-signal.SIGKILL)
                client.exchange=exchange
                yield client,alive
        self.worker=worker
        notices=[]
        with self.assertRaises(worker_runtime.WorkerExited):
            self.run_cycle(count=5,recover_worker_exit=True,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_sigkill_with_regressed_counters_is_refused(self):
        self.exit_fixture(-signal.SIGKILL,lambda c:c.sequence==2)
        def wait():
            self.v.advance((.5,.5))
            if self.clients[-1].sequence==2:
                self.v.counts=(0,0)
        self.wait=wait
        notices=[]
        with self.assertRaisesRegex(ValueError,'Counter regressed'):
            self.run_cycle(count=5,recover_worker_exit=True,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])


    def test_sigkill_recovery_shares_budget_and_never_loops(self):
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                def checked():
                    if client.sequence==2:
                        raise worker_runtime.WorkerExited(-signal.SIGKILL)
                    alive()
                yield client,checked
        self.worker=worker
        self.wait=lambda:self.v.advance((.5,.5))
        notices=[]
        with self.assertRaisesRegex(ValueError,'Worker recovery budget exhausted'):
            self.run_cycle(count=12,recover_worker_exit=True,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[('started','worker_sigkill'),('completed','worker_sigkill')]*3)
        self.assertEqual(len(self.clients),4)
        self.assertEqual(len(self.rows),8)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_sigkill_with_missing_quorum_does_not_spawn_replacement(self):
        self.exit_fixture(-signal.SIGKILL,lambda c:c.sequence==2)
        def wait():
            self.v.advance((.5,.5),(None,None,14.) if self.clients[-1].sequence==2 else (10.,12.,14.))
        self.wait=wait
        notices=[]
        with self.assertRaisesRegex(ValueError,'Worker recovery evidence unavailable'):
            self.run_cycle(count=5,recover_worker_exit=True,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[])
        self.assertEqual(len(self.clients),1)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])


    def config_contention_fixture(self):
        from identity_system import IdentitySourceError
        busy=[False]
        source=self.v.reader.sources
        def sources():
            if busy[0]:
                raise IdentitySourceError('config_read:config_lock_busy')
            return source()
        self.v.reader.sources=sources
        def wait():
            self.v.advance((.5,.5))
            if len(self.clients)==1 and self.clients[0].sequence==2:
                busy[0]=True
        self.wait=wait
        return busy

    def test_config_pause_reaps_worker_then_revalidates_without_writes(self):
        busy=self.config_contention_fixture()
        notices=[]
        waits=[]
        def config_wait(seconds):
            self.assertTrue(self.clients[0].closed)
            self.assertEqual(self.v.writes,[])
            waits.append(seconds)
            self.v.advance((.5,.5))
            self.v.now+=seconds-1
            if len(waits)==3:
                busy[0]=False
        result=self.run_cycle(count=5,config_wait=config_wait,
                              resync_notice=lambda *r:notices.append(r))
        self.assertEqual(result['rotations'],1)
        self.assertEqual(waits,[2.,2.,2.])
        self.assertEqual(notices,[('started','config_lock_busy'),('completed','config_lock_busy')])
        self.assertEqual(self.exits,[2,3])
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_config_pause_timeout_retains_journal_without_writes(self):
        self.config_contention_fixture()
        notices=[]
        def config_wait(seconds):
            self.v.now+=seconds
        with self.assertRaisesRegex(ValueError,'Config pause deadline exceeded'):
            self.run_cycle(count=5,config_wait=config_wait,
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[('started','config_lock_busy')])
        self.assertEqual(len(self.clients),1)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_config_pause_refuses_changed_source_or_rate(self):
        for kind in ('source','rate'):
            with self.subTest(kind=kind):
                self.setUp()
                busy=self.config_contention_fixture()
                def config_wait(seconds):
                    self.v.now+=seconds
                    busy[0]=False
                    if kind=='source':
                        self.v.source='d'*64
                    else:
                        self.v.live=(self.v.live[0],(199.,40.),self.v.live[2])
                with self.assertRaises(ValueError):
                    self.run_cycle(count=5,config_wait=config_wait,resync_notice=lambda *r:None)
                self.assertEqual(len(self.clients),1)
                self.assertEqual(self.v.writes,[])
                self.assertTrue(self.v.path.exists())

    def test_config_contention_during_dispatch_is_not_replayed(self):
        from identity_system import IdentitySourceError
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                def exchange(row):
                    raise IdentitySourceError('config_read:config_lock_busy')
                client.exchange=exchange
                yield client,alive
        self.worker=worker
        notices=[]
        with self.assertRaisesRegex(ValueError,'Config pause requires settled state'):
            self.run_cycle(count=5,config_wait=lambda _:self.fail('unexpected wait'),
                           resync_notice=lambda *r:notices.append(r))
        self.assertEqual(notices,[])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())


    def test_config_pause_wait_releases_vendor_boundary_and_stop_never_restores_blindly(self):
        busy=self.config_contention_fixture()
        held=[False]
        @contextmanager
        def boundary():
            self.assertFalse(held[0])
            held[0]=True
            try:
                yield
            finally:
                held[0]=False
        def config_wait(seconds):
            self.assertFalse(held[0])
            self.assertTrue(busy[0])
            self.assertTrue(self.clients[0].closed)
            self.stop=True
        with self.assertRaisesRegex(ValueError,'Config pause interrupted by stop'):
            self.run_cycle(count=5,boundary=boundary,config_wait=config_wait,
                           resync_notice=lambda *r:None)
        self.assertFalse(held[0])
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())

    def test_config_contention_with_pending_gain_never_pauses(self):
        from identity_system import IdentitySourceError
        busy=[False]
        source=self.v.reader.sources
        original=self.wait
        def sources():
            if busy[0]:
                raise IdentitySourceError('config_recheck:config_lock_busy')
            return source()
        self.v.reader.sources=sources
        def wait():
            original()
            busy[0]=self.v.backend.gain.probe is not None
        self.wait=wait
        with self.assertRaisesRegex(ValueError,'Config pause requires settled state'):
            self.run_cycle(count=40,config_wait=lambda _:self.fail('unexpected wait'),
                           resync_notice=lambda *r:self.fail('unexpected recovery'))
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())


    def wan_loss_fixture(self,reason='wan_no_ipv4'):
        from adaptive_sqm import RouteUnavailable
        lost=[False]
        route=self.v.reader.route
        def read_route():
            if lost[0]:
                raise RouteUnavailable('fixture WAN unavailable',reason)
            return route()
        self.v.reader.route=read_route
        def wait():
            self.v.advance((.5,.5))
            if len(self.clients)==1 and self.clients[0].sequence==2:
                lost[0]=True
        self.wait=wait
        return lost

    def enable_local_shutdown_fixture(self):
        from adaptive_sqm import atomic_json
        import adaptive_sqm as sqm
        for field,value in (('BINDING',{'fixture':True}),('BINDING_TOKEN','a'*64)):
            p=patch.object(sqm,field,value)
            p.start()
            self.addCleanup(p.stop)
        self.v.backend.ops.BINDING_TOKEN=sqm.BINDING_TOKEN
        j=self.v.journal()
        j['binding_token']=sqm.BINDING_TOKEN
        atomic_json(self.v.path,j)

    def test_continuous_wan_wait_survives_long_outage_then_resumes(self):
        self.enable_local_shutdown_fixture()
        lost=self.wan_loss_fixture()
        waits=[]
        original=self.wait
        def wait():
            original()
            if len(self.clients)>1 and self.clients[-1].sequence>=3:
                self.stop=True
        self.wait=wait
        def wan_wait(seconds):
            self.assertTrue(self.clients[0].closed)
            self.assertEqual(self.v.writes,[])
            self.assertTrue(self.v.path.exists())
            waits.append(seconds)
            self.v.now+=seconds
            if len(waits)==150:
                lost[0]=False
        result=self.run_cycle(count=None,wan_wait=wan_wait,resync_notice=lambda *_:None,
                              local_shutdown=True,continuous_wan_wait=True)
        self.assertEqual(result['reason'],'stopped')
        self.assertEqual(result['rotations'],1)
        self.assertGreater(len(waits),149)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_local_shutdown_refuses_changed_source_or_native_pair(self):
        for field in ('source','native'):
            with self.subTest(field=field):
                self.setUp()
                self.enable_local_shutdown_fixture()
                def wait():
                    self.v.advance((.5,.5))
                    self.stop=True
                    if field=='source':
                        self.v.source='e'*64
                    else:
                        self.v.live=(self.v.live[0],(201.,40.),self.v.live[2])
                self.wait=wait
                with self.assertRaises(ValueError):
                    self.run_cycle(count=None,local_shutdown=True)
                self.assertEqual(self.v.writes,[])
                self.assertTrue(self.v.path.exists())
                self.assertTrue(all(c.closed for c in self.clients))

    def test_stop_during_measurement_does_not_dispatch_new_sample(self):
        self.enable_local_shutdown_fixture()
        original=self.v.collector.poll
        def poll(rates):
            row=original(rates)
            self.stop=True
            return row
        self.v.collector.poll=poll
        result=self.run_cycle(count=None,local_shutdown=True)
        self.assertEqual(result['reason'],'stopped')
        self.assertEqual(result['samples'],0)
        self.assertEqual(self.clients[0].sequence,0)
        self.assertTrue(self.clients[0].closed)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_continuous_wan_counter_reset_requires_new_quorums(self):
        self.enable_local_shutdown_fixture()
        lost=self.wan_loss_fixture()
        original=self.wait
        waits=[]
        def wait():
            original()
            if len(self.clients)>1 and self.clients[-1].sequence>=3:
                self.stop=True
        self.wait=wait
        def wan_wait(seconds):
            self.assertEqual(len(self.clients),1)
            self.assertEqual(self.v.writes,[])
            waits.append(seconds)
            self.v.now+=seconds
            lost[0]=False
            if len(waits)==1:
                self.v.counts=(1,1)
            elif len(waits)==2:
                self.v.counts=(0,0)
            else:
                self.v.counts=(2,2)
        result=self.run_cycle(count=None,wan_wait=wan_wait,resync_notice=lambda *_:None,
                              local_shutdown=True,continuous_wan_wait=True)
        self.assertEqual(len(waits),3)
        self.assertEqual(result['rotations'],1)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])
        self.assertTrue(all(not row['baseline_ready'] for row in self.rows))

    def test_shutdown_during_long_offline_pause_restores_adapted_pair(self):
        self.enable_local_shutdown_fixture()
        from adaptive_sqm import RouteUnavailable
        original=self.wait
        route=self.v.reader.route
        lost=[False]
        def read_route():
            if lost[0]:
                raise RouteUnavailable('fixture WAN unavailable','wan_no_ipv4')
            return route()
        def wait():
            original()
            if self.v.policy.rates!=(200000,40000) and self.v.backend.gain.probe is None:
                lost[0]=True
        self.wait=wait
        self.v.reader.route=read_route
        def wan_wait(seconds):
            self.assertTrue(all(c.closed for c in self.clients))
            self.assertEqual(self.v.writes,[(0,205.)])
            self.v.now+=seconds
            self.stop=True
        result=self.run_cycle(count=None,wan_wait=wan_wait,resync_notice=lambda *_:None,
                              local_shutdown=True,continuous_wan_wait=True)
        self.assertEqual(result['reason'],'stopped')
        self.assertTrue(result['restored'])
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.path.exists())
        self.assertTrue(all(c.closed for c in self.clients))

    def test_wan_pause_same_route_resumes_after_two_fresh_quorums(self):
        for reason in ('wan_no_ipv4','probe_route_mismatch','wan_interface_missing'):
            with self.subTest(reason=reason):
                self.setUp()
                lost=self.wan_loss_fixture(reason)
                notices=[]
                waits=[]
                def wan_wait(seconds):
                    self.assertTrue(self.clients[0].closed)
                    self.assertEqual(self.v.writes,[])
                    waits.append(seconds)
                    self.v.advance((.5,.5))
                    self.v.now+=seconds-1
                    if len(waits)==3:
                        lost[0]=False
                result=self.run_cycle(count=5,wan_wait=wan_wait,resync_notice=lambda *r:notices.append(r))
                self.assertEqual(result['rotations'],1)
                self.assertEqual(waits,[2.]*4)
                self.assertEqual(notices,[('started','wan_route_unavailable'),
                                          ('completed','wan_route_unavailable')])
                self.assertEqual(self.exits,[2,3])
                self.assertEqual(self.v.writes,[])
                self.assertFalse(self.v.path.exists())

    def test_wan_pause_never_accepts_changed_route_counter_or_native_rate(self):
        for kind in ('route','counter','rate','source','journal'):
            with self.subTest(kind=kind):
                self.setUp()
                lost=self.wan_loss_fixture()
                def wan_wait(seconds):
                    self.v.now+=seconds
                    lost[0]=False
                    if kind=='route':
                        self.v.route='d'*64
                    elif kind=='counter':
                        self.v.counts=(0,0)
                    elif kind=='rate':
                        self.v.live=(self.v.live[0],(199.,40.),self.v.live[2])
                    elif kind=='source':
                        self.v.source='d'*64
                    else:
                        self.v.path.unlink()
                with self.assertRaises((ValueError,OSError)):
                    self.run_cycle(count=5,wan_wait=wan_wait,resync_notice=lambda *r:None)
                self.assertEqual(len(self.clients),1)
                self.assertEqual(self.v.writes,[])
                if kind!='journal':
                    self.assertTrue(self.v.path.exists())

    def test_wan_pause_timeout_and_stop_never_write(self):
        for stop in (False,True):
            with self.subTest(stop=stop):
                self.setUp()
                self.wan_loss_fixture()
                held=[False]
                @contextmanager
                def boundary():
                    self.assertFalse(held[0])
                    held[0]=True
                    try:
                        yield
                    finally:
                        held[0]=False
                def wan_wait(seconds):
                    self.assertFalse(held[0])
                    self.assertTrue(self.clients[0].closed)
                    self.v.now+=seconds
                    self.stop=stop
                message='WAN pause interrupted by stop' if stop else 'WAN pause deadline exceeded'
                with self.assertRaisesRegex(ValueError,message):
                    self.run_cycle(count=5,boundary=boundary,wan_wait=wan_wait,resync_notice=lambda *r:None)
                self.assertFalse(held[0])
                self.assertEqual(self.v.writes,[])
                self.assertTrue(self.v.path.exists())

    def test_wan_pause_refuses_unknown_reason_and_pending_gain(self):
        self.wan_loss_fixture('unclassified')
        with self.assertRaisesRegex(ValueError,'fixture WAN unavailable'):
            self.run_cycle(count=5,wan_wait=lambda _:self.fail('unexpected wait'),resync_notice=lambda *r:None)
        self.assertEqual(self.v.writes,[])
        self.setUp()
        from adaptive_sqm import RouteUnavailable
        route=self.v.reader.route
        busy=[False]
        original=lambda:RotationTests.wait(self)
        def read():
            if busy[0]:
                raise RouteUnavailable('fixture WAN unavailable','wan_no_ipv4')
            return route()
        def wait():
            original()
            busy[0]=self.v.backend.gain.probe is not None
        self.wait=wait
        self.v.reader.route=read
        with self.assertRaisesRegex(ValueError,'WAN pause requires settled state'):
            self.run_cycle(count=40,wan_wait=lambda _:self.fail('unexpected wait'),resync_notice=lambda *r:None)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())

    def test_continuous_pending_wan_loss_backs_off_before_single_rollback(self):
        from adaptive_sqm import RouteUnavailable
        self.enable_local_shutdown_fixture()
        route=self.v.reader.route
        waits=[]
        rollbacks=[]
        missing=False
        def read():
            if missing:
                raise RouteUnavailable('fixture WAN unavailable','wan_no_ipv4')
            return route()
        def wait():
            nonlocal missing
            if waits:
                self.v.advance((.5,.5))
                self.stop=self.clients[-1].sequence>=3
            else:
                RotationTests.wait(self)
                missing=self.v.backend.gain.probe is not None
        def pause(seconds):
            nonlocal missing
            self.assertTrue(self.clients[0].closed)
            self.assertEqual(self.v.writes,[(0,205.)])
            waits.append(seconds)
            self.v.now+=seconds
            missing=len(waits)<150
        self.wait=wait
        self.v.reader.route=read
        result=self.run_cycle(count=None,wan_wait=lambda _:self.fail('unsafe rebind'),
            resync_notice=lambda *_:None,local_shutdown=True,continuous_wan_wait=True,
            quorum_wait=lambda:self.fail('expected backoff'),extended_quorum_wait=pause,
            recover_pending_quorum=True,pending_rollback_notice=rollbacks.append)
        self.assertEqual(result['reason'],'stopped')
        self.assertEqual(waits,[2.]*30+[5.]*121)
        self.assertEqual(len(rollbacks),1)
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.path.exists())

    def test_pending_wan_loss_requires_same_epoch_and_two_fresh_polls(self):
        from adaptive_sqm import RouteUnavailable,atomic_json
        for scenario in ('down','up','quorum_first','source','marker','native','route',
                         'counter','mismatch','timeout','stop'):
            with self.subTest(scenario=scenario):
                self.setUp()
                v=self.v
                direction=int(scenario=='up')
                polls=[]
                rollbacks=[]
                route=v.reader.route
                missing=False
                def read():
                    if missing:
                        reason='probe_route_mismatch' if scenario=='mismatch' else 'wan_interface_missing'
                        raise RouteUnavailable('fixture WAN unavailable',reason)
                    return route()
                def wait():
                    nonlocal missing
                    pending=v.backend.gain.probe is not None
                    missing=pending and scenario!='quorum_first'
                    load=(.5,.5) if v.now<16 or polls else ((195.,1.),(1.,39.))[direction]
                    v.advance(load,(None,None,14.) if pending else (10.,12.,14.))
                def paused():
                    nonlocal missing
                    self.assertTrue(self.clients[-1].closed)
                    self.assertEqual(len(v.writes),1)
                    self.assertIn('unconfirmed_increase',v.journal())
                    polls.append(1)
                    missing=len(polls) in (1,3) or scenario=='timeout'
                    v.advance((.1,.1),(None,None,14.) if len(polls)==5 else (10.,12.,14.))
                    if scenario=='source':
                        v.source='e'*64
                    elif scenario=='marker':
                        row=v.journal()
                        row.pop('unconfirmed_increase')
                        atomic_json(v.path,row)
                    elif scenario=='native':
                        v.live=(v.live[0],(206.,40.),v.live[2])
                    elif scenario=='route':
                        v.route='d'*64
                    elif scenario=='counter':
                        v.counts=(0,0)
                    elif scenario=='stop':
                        self.stop=True
                self.wait=wait
                v.reader.route=read
                def run():
                    return self.run_cycle(count=40,resync_notice=lambda *_:None,quorum_wait=paused,
                        wan_wait=lambda _:self.fail('settled rebind during gain'),
                        recover_pending_quorum=True,pending_rollback_notice=rollbacks.append)
                if scenario in ('down','up','quorum_first'):
                    result=run()
                    self.assertEqual((len(polls),len(rollbacks),result['gain_confirmations']),(7,1,0))
                    self.assertEqual(len(v.writes),2)
                    self.assertEqual(v.writes[-1],(direction,(200.,40.)[direction]))
                    self.assertFalse(v.path.exists())
                else:
                    with self.assertRaises(ValueError):
                        run()
                    self.assertEqual(len(polls),0 if scenario=='mismatch' else
                                     30 if scenario=='timeout' else 2 if scenario in ('route','counter') else 1)
                    self.assertEqual(v.writes,[(0,205.)])
                    self.assertTrue(v.path.exists())
                    self.assertFalse(rollbacks)

    def test_wan_error_after_dispatch_does_not_pause_or_replay(self):
        from adaptive_sqm import RouteUnavailable
        original=self.worker
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as (client,alive):
                def exchange(row):
                    raise RouteUnavailable('fixture WAN unavailable','wan_no_ipv4')
                client.exchange=exchange
                yield client,alive
        self.worker=worker
        with self.assertRaisesRegex(ValueError,'WAN pause requires settled state'):
            self.run_cycle(count=5,wan_wait=lambda _:self.fail('unexpected wait'),resync_notice=lambda *r:None)
        self.assertEqual(self.v.writes,[])
        self.assertTrue(self.v.path.exists())


    def test_planned_rotation_after_confirmed_gain_does_not_block_for_thirty_minutes(self):
        def wait():
            rate=self.v.live[1][0]
            self.v.advance((.5,.5) if self.v.now<16 else (rate*.98,.5))
        self.wait=wait
        result=self.run_cycle(count=85,shorten_confirmed_rotation_hold=True)
        self.assertGreaterEqual(result['gain_confirmations'],2)
        self.assertGreaterEqual(result['rotations'],2)
        self.assertLess(self.starts[1][2][0],100.)
        self.assertGreaterEqual(self.starts[1][2][0],self.starts[1][0]+29.)
        self.assertTrue(result['restored'])
        self.assertFalse(self.v.path.exists())

    def test_planned_rotation_preserves_adverse_and_unknown_holds(self):
        client=LocalClient()
        cycle=self.v.cycle(client,lambda:None)
        self.v.now=100.
        self.v.policy.last_write=90.
        self.assertEqual(cycle.rotation_holds(planned=True),(1890.,120.))
        cycle.confirmed_rotation_write=90.
        cycle.confirmed_rotation_at=94.
        self.assertEqual(cycle.rotation_holds(planned=True),(124.,120.))
        self.assertEqual(cycle.rotation_holds(),(1890.,120.))
        cycle.adverse_rotation_until=1850.
        self.assertEqual(cycle.rotation_holds(planned=True),(1850.,120.))
        cycle.holds=(1900.,130.)
        self.assertEqual(cycle.rotation_holds(planned=True),(1900.,130.))
        cycle.close()

    def test_owned_sources_span_planned_rotation_and_terminal_fault_keeps_receipt(self):
        import trusted_measurements as tm
        from broker_policy import ProbeEpochFault
        from unittest.mock import Mock
        # A real virtual policy/journal and controller rotation; only
        # measurement callbacks substitute for native adapters.
        counters=Mock(side_effect=lambda:self.v.counts)
        probes=Mock(side_effect=lambda:self.v.rtts)
        self.wait=lambda:self.v.advance((.1,.1))
        with tm.owned_sources(counters,probes) as sources:
            self.v.collector=sources.collector(self.v.reader,self.v.policy.identity,
                self.v.policy.route,self.v.policy.floors)
            original=self.worker
            @contextmanager
            def worker(rates,holds,budget):
                with original(rates,holds,budget) as (client,alive):
                    self.assertFalse(sources.closed)
                    if len(self.clients)==2:
                        probes.side_effect=ProbeEpochFault('echo_transport')
                    yield client,alive
            self.worker=worker
            with self.assertRaises(ProbeEpochFault):
                self.run_cycle(count=45)
            self.assertTrue(sources.closed)
            self.assertTrue(self.v.collector.retired)
            self.assertEqual(len(self.clients),2)
            self.assertTrue(all(c.closed for c in self.clients))
            self.assertTrue(self.v.policy.closed)
            self.assertTrue(self.v.path.exists())
            self.assertEqual(self.v.writes,[])
            self.assertEqual(self.v.journal()['initial'],[200.,40.])
            self.assertEqual(self.v.journal()['allowed'],[[200.,40.]])
            self.assertEqual(len(self.rows),20)

    def test_planned_rotation_rejects_counter_reset_before_replacement_dispatch(self):
        original=self.worker
        self.wait=lambda:self.v.advance((.1,.1))
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as pair:
                if len(self.clients)==2:
                    self.v.counts=(0,0)
                yield pair
        self.worker=worker
        with self.assertRaisesRegex(ValueError,'Counter regressed'):
            self.run_cycle(count=45)
        self.assertEqual(len(self.rows),20)
        self.assertEqual(self.clients[1].sequence,0)
        self.assertTrue(all(c.closed for c in self.clients))
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(self.v.journal()['initial'],[200.,40.])
        self.assertEqual(self.v.journal()['allowed'],[[200.,40.]])

    def test_owned_sources_span_two_successful_planned_rotations(self):
        import trusted_measurements as tm
        from unittest.mock import Mock
        counters=Mock(side_effect=lambda:self.v.counts)
        probes=Mock(side_effect=lambda:self.v.rtts)
        self.wait=lambda:self.v.advance((.1,.1))
        with tm.owned_sources(counters,probes) as sources:
            collector=sources.collector(self.v.reader,self.v.policy.identity,
                self.v.policy.route,self.v.policy.floors)
            self.v.collector=collector
            original=self.worker
            @contextmanager
            def worker(rates,holds,budget):
                with original(rates,holds,budget) as pair:
                    self.assertFalse(sources.closed)
                    self.assertFalse(collector.retired)
                    yield pair
            self.worker=worker
            result=self.run_cycle(count=45)
            self.assertEqual((result['rotations'],result['samples']),(2,45))
            self.assertTrue(result['restored'])
            self.assertEqual(self.exits,[20,20,5])
            self.assertFalse(sources.closed)
            self.assertEqual(self.v.policy.session,self.original)
            self.assertEqual(self.v.writes,[])
            self.assertFalse(self.v.path.exists())
            self.assertEqual([r['sequence'] for r in self.rows],list(range(1,46)))
            self.assertEqual(counters.call_count,48)  # initial/2 replacement primes + 45 samples
            self.assertEqual(probes.call_count,45)
            self.assertTrue(all(r['baseline_ready'] for r in self.rows[16:]))
        self.assertTrue(sources.closed and collector.retired)
        self.assertTrue(all(c.closed for c in self.clients))

    def test_timing_resync_refuses_reset_between_fault_and_replacement_prime(self):
        original=self.worker
        notices=[]
        calls=[0]
        def wait():
            calls[0]+=1
            self.v.advance((.5,.5))
            if calls[0]==17:
                self.v.now+=2.
        self.wait=wait
        @contextmanager
        def worker(rates,holds,budget):
            with original(rates,holds,budget) as pair:
                if len(self.clients)==2:
                    self.v.counts=(0,0)
                yield pair
        self.worker=worker
        with self.assertRaisesRegex(ValueError,'Counter regressed'):
            self.run_cycle(count=20,resync_notice=lambda *row:notices.append(row))
        self.assertEqual(notices,[('started','counter_interval_long')])
        self.assertEqual(len(self.rows),16)
        self.assertEqual(self.clients[1].sequence,0)
        self.assertTrue(all(c.closed for c in self.clients))
        self.assertTrue(self.v.policy.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(self.v.journal()['allowed'],[[200.,40.]])

    def test_native_counter_and_echo_adapters_share_virtual_rotating_journal(self):
        import struct
        from collections import deque
        from unittest.mock import Mock
        import native_counter_source as native
        import native_library
        import native_echo as echo
        import trusted_measurements as tm
        from broker_policy import CounterEpochFault,ProbeEpochFault
        # Exercise the actual counter bracket, echo codec/round, owned
        # source, journal, controller protocol and planned rotation.
        # Only the kernel counter reader and raw-socket I/O are simulated.
        local=bytes((192,0,2,10))
        targets=tuple(bytes((198,51,100,i)) for i in (1,2,3))
        for fault in ('none','stale','counter_reset','echo_transport'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                clients=[]
                rows=[]
                queue=deque()
                old=[]
                offset=[0.]
                round_no=[0]
                sent=[0]
                reader=Mock()
                reader.collect.side_effect=lambda iface:dict(schema=1,ifindex=7,counters=list(v.counts))
                cli=Mock(side_effect=lambda:v.counts)
                owner=native_library.CounterEpochOwner(Mock())
                random=iter(range(1,1000))
                def reply(request,i):
                    body=b'\0\0\0\0'+request[4:]
                    body=body[:2]+struct.pack('!H',echo.checksum(body))+body[4:]
                    return struct.pack('!BBHHHBBH4s4s',0x45,0,20+len(body),
                        0,0,64,1,0,targets[i],local)+body
                class Transport:
                    def send(self,i,data):
                        if i==0:
                            round_no[0]+=1
                            if fault=='echo_transport' and round_no[0]==21:
                                raise OSError('fixture transport fault')
                        sent[0]+=1
                        packet=(i,reply(data,i))
                        if round_no[0]==20:
                            old.append(packet)
                        queue.append(packet)
                    def receive(self,timeout):
                        if not queue:
                            offset[0]+=timeout
                            return None
                        offset[0]+=.01
                        return queue.popleft()
                rounds=echo.EchoRounds(local,targets,clock=lambda:v.now+offset[0],
                    random_bytes=lambda n:next(random).to_bytes(n,'big'))
                probe=echo.EchoSource(rounds,Transport())
                def wait():
                    v.advance((.1,.1))
                    offset[0]=0.
                @contextmanager
                def worker(rates,holds,budget):
                    if clients:
                        self.assertTrue(clients[-1].closed)
                    client=LocalClient(rates,holds)
                    clients.append(client)
                    if len(clients)==2:
                        if fault=='stale':
                            queue.extend(old)
                        if fault=='counter_reset':
                            v.counts=(0,0)
                    try:
                        yield client,lambda:None
                    finally:
                        client.close()
                def run():
                    try:
                        with owner.open('pppoe0',cli,lambda:None) as counter:
                            with tm.owned_sources(counter,probe) as sources:
                                collector=sources.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                                result=session_lifecycle.run_rotating(v.policy,v.backend,collector,worker,
                                    count=45,stopping=lambda:False,wait=wait,publish=rows.append,
                                    progress=lambda:None,worker_budget=32,rotate_at=20)
                                self.assertEqual((counter.native_reads,counter.parity_checks),(48,48))
                                return result
                    finally:
                        probe.retire()
                with patch.object(native,'CounterReader',return_value=reader):
                    if fault in ('counter_reset','echo_transport'):
                        with self.assertRaises(CounterEpochFault if fault=='counter_reset' else ProbeEpochFault):
                            run()
                        self.assertEqual(len(rows),20)
                        self.assertEqual(clients[1].sequence,0)
                        self.assertTrue(owner.closed)
                        self.assertEqual(v.journal()['initial'],[200.,40.])
                        self.assertEqual(v.journal()['allowed'],[[200.,40.]])
                    else:
                        result=run()
                        self.assertEqual((result['rotations'],result['samples']),(2,45))
                        self.assertTrue(result['restored'])
                        self.assertEqual(reader.collect.call_count,48)
                        self.assertEqual(cli.call_count,96)
                        self.assertEqual(sent[0],135)
                        self.assertEqual(probe.completed,45)
                        self.assertFalse(v.path.exists())
                        self.assertEqual([r['sequence'] for r in rows],list(range(1,46)))
                        expected=(40.,50.,60.) if fault=='stale' else (10.,20.,30.)
                        self.assertEqual(tuple(round(x,3) for x in rows[20]['probe_replies_ms']),expected)
                self.assertEqual(v.writes,[])
                self.assertTrue(v.policy.closed)
                self.assertTrue(probe.closed)
                self.assertTrue(all(c.closed for c in clients))
                owner.retire()

    def test_planned_measurement_renewal_uses_fresh_collectors_and_exact_receipt(self):
        import trusted_measurements as tm
        for fault in ('none','reset','setup','dirty','receipt','stop','quorum','teardown_receipt','teardown_stop','late_reset'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                clients=[]
                collectors=[]
                sources=[]
                rows=[]
                events=[]
                stopped=[False]
                original=v.journal()
                @contextmanager
                def measurements(rates):
                    self.assertEqual(rates,(200000,40000))
                    if clients:
                        self.assertTrue(clients[-1].closed)
                        self.assertTrue(collectors[-1].retired)
                        self.assertTrue(sources[-1].closed)
                    events.append('source_enter')
                    with tm.owned_sources(lambda:v.counts,lambda:((None,None,14.) if fault=='quorum' and len(collectors)==2 else v.rtts)) as pair:
                        sources.append(pair)
                        c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                        collectors.append(c)
                        try:
                            if len(collectors)==2:
                                if fault=='reset':
                                    v.counts=(0,0)
                                elif fault=='setup':
                                    raise ValueError('fixture setup')
                                elif fault=='dirty':
                                    c.baseline[0].append(10.)
                                elif fault=='receipt':
                                    import adaptive_sqm as sqm
                                    sqm.atomic_json(v.path,dict(original,suspended=True))
                                elif fault=='stop':
                                    stopped[0]=True
                            yield c
                        finally:
                            events.append('source_exit')
                            if len(collectors)==1 and clients:
                                if fault=='teardown_receipt':
                                    import adaptive_sqm as sqm
                                    sqm.atomic_json(v.path,dict(original,suspended=True))
                                if fault=='teardown_stop':
                                    stopped[0]=True
                @contextmanager
                def worker(rates,holds,budget):
                    self.assertFalse(collectors[-1].retired)
                    client=LocalClient(rates,holds)
                    clients.append(client)
                    events.append('worker_enter')
                    if len(clients)==2 and fault=='late_reset':
                        v.counts=(0,0)
                    try:
                        yield client,lambda:None
                    finally:
                        client.close()
                        events.append('worker_exit')
                def wait(c):
                    self.assertIs(c,collectors[-1])
                    self.assertFalse(c.retired)
                    v.advance((.1,.1))
                def run():
                    return session_lifecycle.run_rotating(v.policy,v.backend,None,worker,
                        count=45,stopping=lambda:stopped[0],wait=wait,publish=rows.append,
                        progress=lambda:None,worker_budget=32,rotate_at=20,
                        measurement_epochs=measurements)
                if fault=='none':
                    out=run()
                    self.assertEqual((out['samples'],out['rotations']),(45,2))
                    self.assertEqual(len(clients),3)
                    self.assertEqual(events,['source_enter','worker_enter','worker_exit','source_exit']*3)
                    self.assertTrue(rows[19]['baseline_ready'])
                    self.assertFalse(rows[20]['baseline_ready'])
                    self.assertTrue(rows[39]['baseline_ready'])
                    self.assertFalse(rows[40]['baseline_ready'])
                    self.assertFalse(v.path.exists())
                elif fault in ('stop','teardown_stop'):
                    out=run()
                    self.assertTrue(out['restored'])
                    self.assertEqual(out['samples'],20)
                    self.assertEqual(len(clients),1)
                    self.assertFalse(v.path.exists())
                else:
                    with self.assertRaises(ValueError):
                        run()
                    self.assertEqual(len(rows),20)
                    self.assertEqual(len(clients),2 if fault=='late_reset' else 1)
                    self.assertEqual(v.journal(),dict(original,suspended=True) if fault in ('receipt','teardown_receipt') else original)
                    if fault in ('teardown_receipt','teardown_stop'):
                        self.assertEqual(len(collectors),1)
                    if fault=='late_reset':
                        self.assertEqual(clients[-1].sequence,0)
                self.assertEqual(v.writes,[])
                self.assertTrue(v.policy.closed)
                self.assertTrue(all(c.closed for c in clients))
                self.assertTrue(all(c.retired for c in collectors))
                self.assertTrue(all(s.closed for s in sources))

    def test_measurement_renewal_rejects_unbounded_or_ambiguous_modes(self):
        from unittest.mock import Mock
        factory=Mock()
        for count,collector,options in ((None,None,{}),(101,None,{}),(20,None,{}),
                (45,self.v.collector,{}),(45,None,dict(local_shutdown=True)),
                (45,None,dict(resync_notice=lambda *a:None)),
                (45,None,dict(learned_ceiling=lambda:(None,None))),
                (45,None,dict(rotation_boundary=lambda:None))):
            with self.assertRaisesRegex(ValueError,'bounded measurement renewal'):
                session_lifecycle.run_rotating(self.v.policy,self.v.backend,collector,self.worker,
                    count=count,stopping=lambda:False,wait=Mock(),publish=Mock(),progress=Mock(),
                    worker_budget=32,rotate_at=20,measurement_epochs=factory,**options)
        factory.assert_not_called()
        self.assertEqual(self.clients,[])

    def test_native_owner_reuses_library_across_fresh_rotating_measurement_contexts(self):
        import struct
        import errno
        from collections import deque
        from unittest.mock import Mock
        import native_counter_source as native
        import native_library
        import native_echo as echo
        import trusted_measurements as tm
        from broker_policy import CounterEpochFault,ProbeEpochFault
        local=bytes((192,0,2,10))
        targets=tuple(bytes((198,51,100,i)) for i in (1,2,3))
        for fault in ('none','stale','counter','echo','recover'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                owner=native_library.CounterEpochOwner(Mock())
                adapters=[]
                collectors=[]
                probes=[]
                clients=[]
                rows=[]
                events=[]
                stale=[]
                offset=[0.]
                sent=[0]
                random=iter(range(1,1000))
                cli=Mock(side_effect=lambda:v.counts)
                readers=[]
                def create_reader(_library):
                    reader=Mock()
                    reader.collect.side_effect=lambda iface:dict(schema=1,
                        ifindex=8 if fault=='counter' and len(adapters)==2 else 7,
                        counters=list(v.counts))
                    readers.append(reader)
                    return reader
                def reply(request,i):
                    body=b'\0\0\0\0'+request[4:]
                    body=body[:2]+struct.pack('!H',echo.checksum(body))+body[4:]
                    return struct.pack('!BBHHHBBH4s4s',0x45,0,20+len(body),
                        0,0,64,1,0,targets[i],local)+body
                class Transport:
                    def __init__(self,epoch):
                        self.epoch=epoch
                        self.rounds=0
                        self.queue=deque(stale if fault=='stale' and epoch==2 else [])
                    def send(self,i,data):
                        if i==0:
                            self.rounds+=1
                            if fault=='recover' and self.epoch==1 and self.rounds==7:
                                raise OSError(errno.ENOBUFS,'fixture exhausted buffer')
                        if fault=='echo' and self.epoch==2:
                            raise OSError('fixture new echo transport fault')
                        sent[0]+=1
                        packet=(i,reply(data,i))
                        if self.epoch==1:
                            if i==0:
                                stale.clear()
                            stale.append(packet)
                        self.queue.append(packet)
                    def receive(self,timeout):
                        if not self.queue:
                            offset[0]+=timeout
                            return None
                        offset[0]+=.01
                        return self.queue.popleft()
                @contextmanager
                def measurements(rates):
                    self.assertEqual(rates,(200000,40000))
                    if adapters:
                        self.assertTrue(adapters[-1].closed)
                        self.assertTrue(probes[-1].closed)
                        self.assertTrue(collectors[-1].retired)
                        self.assertTrue(clients[-1].closed)
                    with owner.open('pppoe0',cli,lambda:None) as counter:
                        adapters.append(counter)
                        epoch=len(adapters)
                        transport=Transport(epoch)
                        rounds=echo.EchoRounds(local,targets,clock=lambda:v.now+offset[0],
                            random_bytes=lambda n:next(random).to_bytes(n,'big'))
                        probe=echo.EchoSource(rounds,transport)
                        probes.append(probe)
                        events.append('source_enter')
                        try:
                            with tm.owned_sources(counter,probe) as pair:
                                c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                                collectors.append(c)
                                yield c
                        finally:
                            probe.retire()
                            events.append('source_exit')
                @contextmanager
                def worker(rates,holds,budget):
                    self.assertEqual(probes[-1].completed,1)  # preflight, before IPC
                    client=LocalClient(rates,holds)
                    clients.append(client)
                    events.append('worker_enter')
                    try:
                        yield client,lambda:None
                    finally:
                        client.close()
                        events.append('worker_exit')
                def wait(c):
                    self.assertIs(c,collectors[-1])
                    v.advance((.1,.1))
                    offset[0]=0.
                def run():
                    return session_lifecycle.run_rotating(v.policy,v.backend,None,worker,
                        count=45,stopping=lambda:False,wait=wait,publish=rows.append,
                        progress=lambda:None,worker_budget=32,rotate_at=20,
                        measurement_epochs=measurements,recover_probe_transport=fault=='recover')
                with patch.object(native,'CounterReader',side_effect=create_reader):
                    if fault in ('counter','echo'):
                        with self.assertRaises(CounterEpochFault if fault=='counter' else ProbeEpochFault):
                            run()
                        self.assertEqual(len(clients),1)
                        self.assertEqual(len(rows),20)
                        self.assertEqual(len(adapters),2)
                        self.assertTrue(owner.closed)
                        self.assertEqual(v.journal()['allowed'],[[200.,40.]])
                    else:
                        result=run()
                        self.assertEqual((result['rotations'],result['samples']),(2,45))
                        self.assertTrue(result['restored'])
                        self.assertEqual(events,['source_enter','worker_enter','worker_exit','source_exit']*3)
                        expected_reads=[8,22,22] if fault=='recover' else [22,22,7]
                        self.assertEqual([a.native_reads for a in adapters],expected_reads)
                        self.assertEqual([a.parity_checks for a in adapters],expected_reads)
                        self.assertEqual([p.completed for p in probes],[6,21,21] if fault=='recover' else [21,21,6])
                        self.assertEqual(cli.call_count,2*sum(expected_reads))
                        self.assertEqual(sent[0],144)
                        if fault=='recover':
                            self.assertTrue(result['probe_transport_recovered'])
                            self.assertFalse(rows[5]['baseline_ready'])
                            self.assertFalse(rows[25]['baseline_ready'])
                        else:
                            self.assertFalse(rows[20]['baseline_ready'])
                            self.assertFalse(rows[40]['baseline_ready'])
                        # Stale packets were consumed in the new source's
                        # preflight, never turned into a traffic sample.
                        self.assertEqual(tuple(round(x,3) for x in rows[20]['probe_replies_ms']),
                                         (10.,20.,30.))
                        self.assertFalse(v.path.exists())
                        self.assertFalse(owner.closed)
                        self.assertEqual(owner._minimum,v.counts)
                self.assertEqual(v.writes,[])
                self.assertTrue(v.policy.closed)
                self.assertTrue(all(c.closed for c in clients))
                self.assertTrue(all(c.retired for c in collectors))
                self.assertTrue(all(a.closed for a in adapters))
                self.assertTrue(all(p.closed for p in probes))
                self.assertEqual(len(readers),len(adapters))
                owner.retire()

    def test_bounded_probe_transport_recovery_is_one_shot_and_predispatch_only(self):
        import errno
        import trusted_measurements as tm
        from broker_policy import ProbeEpochFault,ProbeBufferFault
        for fault in ('once','twice','disabled','unknown','scope','reset','pending','unclassified'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                clients=[]
                collectors=[]
                rows=[]
                events=[]
                attempts=[0]
                @contextmanager
                def measurements(rates):
                    epoch=len(collectors)+1
                    if clients:
                        self.assertTrue(clients[-1].closed)
                        self.assertTrue(collectors[-1].retired)
                    def probe():
                        should_fail=(epoch==1 and attempts[0]==(21 if fault=='pending' else 6)
                                     or fault=='twice' and epoch==2 and attempts[0]==9)
                        if should_fail:
                            try:
                                raise OSError(errno.EIO if fault=='unknown' else errno.ENOBUFS,'fixture')
                            except OSError as exc:
                                if fault not in ('unknown','scope','unclassified'):
                                    raise ProbeBufferFault() from exc
                                raise ProbeEpochFault('echo_scope' if fault=='scope' else 'echo_transport') from exc
                        return v.rtts
                    if epoch==2 and fault=='reset':
                        v.counts=(0,0)
                    with tm.owned_sources(lambda:v.counts,probe) as sources:
                        c=sources.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                        collectors.append(c)
                        yield c
                @contextmanager
                def worker(rates,holds,budget):
                    client=LocalClient(rates,holds)
                    clients.append(client)
                    try:
                        yield client,lambda:None
                    finally:
                        client.close()
                def wait(c):
                    self.assertIs(c,collectors[-1])
                    attempts[0]+=1
                    v.advance((195.,1.) if fault=='pending' and attempts[0]>16 else (.1,.1))
                def run():
                    return session_lifecycle.run_rotating(v.policy,v.backend,None,worker,
                        count=25 if fault=='pending' else 12,stopping=lambda:False,wait=wait,
                        publish=rows.append,progress=lambda:None,worker_budget=40 if fault=='pending' else 32,
                        rotate_at=23 if fault=='pending' else 10,measurement_epochs=measurements,
                        recover_probe_transport=fault!='disabled',
                        lifecycle_notice=lambda **row:events.append(row))
                if fault=='once':
                    out=run()
                    self.assertTrue(out['probe_transport_recovered'])
                    self.assertEqual((out['samples'],out['rotations']),(12,1))
                    self.assertEqual(attempts[0],13)
                    self.assertEqual([r['sequence'] for r in rows],list(range(1,13)))
                    self.assertEqual(len(clients),2)
                    self.assertFalse(rows[5]['baseline_ready'])
                    self.assertFalse(v.path.exists())
                    self.assertEqual([r['outcome'] for r in events if r.get('reason')=='probe_transport'],
                                     ['started','completed'])
                else:
                    with self.assertRaises(ValueError):
                        run()
                    self.assertTrue(v.path.exists())
                    self.assertEqual(len(clients),2 if fault=='twice' else 1)
                    self.assertEqual(len(collectors),2 if fault in ('twice','reset') else 1)
                    if fault=='pending':
                        self.assertEqual(attempts[0],21)
                        self.assertEqual(len(rows),20)
                        self.assertEqual(v.writes,[(0,205.)])
                        self.assertIn('unconfirmed_increase',v.journal())
                    else:
                        self.assertEqual(v.journal()['allowed'],[[200.,40.]])
                if fault!='pending':
                    self.assertEqual(v.writes,[])
                self.assertTrue(v.policy.closed)
                self.assertTrue(all(c.closed for c in clients))
                self.assertTrue(all(c.retired for c in collectors))

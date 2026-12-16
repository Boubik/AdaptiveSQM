"""Source-only supervisor adapter, identity and handoff tests; no live mutation."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import launch_identity
import service_identity as identity
import supervise
import supervised_runtime as runtime


def args():
    return argparse.Namespace(active=True,duration=0,state_dir='/var/db/adaptive_sqm',
        resolved_interface='pppoe0',probe_targets=sqm.DEFAULT_TARGETS,
        min_down=None,min_up=8.,max_down=300.,max_up=None,profile='performance',
        increase_rtt=None,decrease_rtt=None,severe_rtt=None)


class SupervisorConfigTests(unittest.TestCase):
    def config(self):
        return runtime.from_supervisor(args(),'a'*64,32)

    def test_effective_settings_roundtrip(self):
        cfg=self.config()
        self.assertEqual(cfg.thresholds,(20.,30.,50.))
        self.assertEqual(cfg.bounds((200000,40000)),((40000,8000),(300000,2000000)))
        self.assertEqual(runtime.Config.decode(cfg.encode()),cfg)

    def test_broker_budget_can_span_multiple_worker_epochs(self):
        cfg=runtime.from_supervisor(args(),'a'*64,86400)
        self.assertEqual(runtime.Config.decode(cfg.encode()),cfg)
        lock=Mock()
        lock.fileno.return_value=9
        cmd,_=supervise.isolated_child_spec(args(),'a'*64,86400,lock)
        self.assertEqual(runtime.Config.decode(cmd[-1]),cfg)

    def test_continuous_handoff_is_explicit_null(self):
        cfg=runtime.from_supervisor(args(),'a'*64,None)
        self.assertIsNone(json.loads(cfg.encode())['count'])
        self.assertEqual(runtime.Config.decode(cfg.encode()),cfg)
        lock=Mock()
        lock.fileno.return_value=9
        cmd,_=supervise.isolated_child_spec(args(),'a'*64,None,lock)
        self.assertEqual(runtime.Config.decode(cmd[-1]),cfg)

    def test_single_worker_mode_refuses_multi_epoch_budget(self):
        for budget in (86400,None):
            cfg=runtime.from_supervisor(args(),'a'*64,budget)
            with patch.object(runtime.native_backend,'native_preflight') as preflight:
                with self.assertRaises(ValueError):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=Mock(),progress=Mock())
                preflight.assert_not_called()

    def test_invalid_config_rejected(self):
        cfg=self.config()
        for item in (replace(cfg,binding='legacy'),replace(cfg,interface='auto'),
                     replace(cfg,count=True),replace(cfg,count=86401),
                     replace(cfg,floor_specs=(0.,8.)),replace(cfg,caps=(float('inf'),None)),
                     replace(cfg,thresholds=(20.,10.,50.))):
            with self.subTest(item=item),self.assertRaises(ValueError):
                item.validate()
        with self.assertRaises(ValueError):
            cfg.bounds((350000,40000))

    def test_invalid_handoff_fields_rejected(self):
        cfg=self.config()
        row=json.loads(cfg.encode())
        for data in (json.dumps(dict(row,path='/tmp/other')),cfg.encode().replace(
                     '"schema":1','"schema":1,"schema":1'),json.dumps(dict(row,schema=True)),
                     'x'*2049):
            with self.assertRaises(ValueError):
                runtime.Config.decode(data)

    def test_supervisor_handoff_matches_config_and_only_passes_lock(self):
        lock=Mock()
        lock.fileno.return_value=9
        cmd,kwargs=supervise.isolated_child_spec(args(),'a'*64,32,lock)
        self.assertEqual(runtime.Config.decode(cmd[-1]),self.config())
        self.assertEqual(cmd[1:5],['-I','-S','-B','-u'])
        self.assertEqual(kwargs['pass_fds'],(9,))
        self.assertTrue(kwargs['close_fds'])
        self.assertEqual(kwargs['cwd'],'/')
        self.assertEqual(kwargs['env'],supervise.child_environment())

    def test_legacy_or_observe_mode_cannot_prepare_handoff(self):
        lock=Mock()
        lock.fileno.return_value=9
        for a,b in ((args(),'legacy'),(argparse.Namespace(**dict(vars(args()),active=False)),'a'*64)):
            with self.assertRaises(ValueError):
                supervise.isolated_child_spec(a,b,32,lock)

    def test_checkout_entry_refuses_launch(self):
        p=subprocess.run([sys.executable,'-I','-S','-B',
            str(ROOT/'contrib/experimental/supervised_entry.py'),'9','2',self.config().encode()],
            capture_output=True,text=True,timeout=5)
        self.assertEqual(p.returncode,2)
        self.assertFalse(json.loads(p.stdout)['ok'])

    def test_identity_refusal_never_opens_backend_or_worker(self):
        with patch.object(runtime.native_backend,'native_preflight'), \
                patch.object(runtime.native_backend,'inherited_supervisor',return_value=Mock()), \
                patch.object(runtime.sqm,'configure_targets'), \
                patch.object(runtime.sqm,'configure_binding'), \
                patch.object(runtime.sqm,'IFACE','fixture'), \
                patch.object(runtime.native_backend,'lifecycle_guard'), \
                patch.object(runtime.launch_identity,'authorized_identity',
                             side_effect=ValueError('No owned identity')), \
                patch.object(runtime.native_backend,'supervised_backend') as backend, \
                patch.object(runtime.worker_runtime,'session') as worker:
            with self.assertRaises(ValueError):
                runtime.run(self.config(),9,2,stopping=lambda:False,publish=Mock(),progress=Mock())
        backend.assert_not_called()
        worker.assert_not_called()

    def test_wait_uses_latest_counter_epoch(self):
        collector=Mock()
        collector.previous=(10.,(0,0),(200000,40000))
        times=[10.]
        def sleep(seconds):
            times[0]+=seconds
        runtime.wait_next(collector,lambda:False,clock=lambda:times[0],sleep=sleep)
        self.assertAlmostEqual(times[0],11.)
        collector.previous=(11.7,(0,0),(205000,40000))
        times[0]=12.
        runtime.wait_next(collector,lambda:False,clock=lambda:times[0],sleep=sleep)
        self.assertAlmostEqual(times[0],12.7)


class StartupObservationTests(unittest.TestCase):
    def setUp(self):
        from contextlib import contextmanager
        self.now=0.
        self.stop=False
        self.held=False
        self.gate=Mock()
        self.gate.path=Path('/tmp/rules.debug')
        self.reader=Mock()
        self.progress=Mock()
        self.gate_calls=0
        self.errors=[]
        @contextmanager
        def hold(epoch,**kwargs):
            self.gate_calls+=1
            if self.errors:
                raise self.errors.pop(0)
            self.assertFalse(self.held)
            self.held=True
            try:
                yield 'stamp'
            finally:
                self.held=False
        self.gate.hold.side_effect=hold

    def sleep(self,seconds):
        self.assertFalse(self.held)
        self.now+=seconds

    def context(self,retry=True):
        return runtime.startup_observation(self.gate,None,self.reader,
            stopping=lambda:self.stop,progress=self.progress,retry=retry,
            clock=lambda:self.now,sleep=self.sleep)

    def test_waits_for_boot_firewall_and_network_without_holding_vendor_lock(self):
        self.errors=[FileNotFoundError(2,'missing','/tmp/rules.debug'),
                     ValueError('Vendor reload lock busy')]
        self.reader.collect.side_effect=[
            sqm.RouteUnavailable('fixture','wan_no_ipv4'),
            sqm.WANInterrupted('fixture','probe_quorum_lost'),
            runtime.broker_evidence.RouteObservationChanged('fixture'),
            'evidence']
        with self.context() as result:
            self.assertTrue(self.held)
            self.assertEqual(result,('stamp','evidence'))
        self.assertFalse(self.held)
        self.assertEqual(self.gate_calls,6)
        self.assertEqual(self.now,10.)

    def test_unknown_source_or_vendor_failure_is_not_retried(self):
        for exc in (ValueError('Trusted configuration changed'),
                    sqm.WANInterrupted('fixture','route_check_failed')):
            self.reader.collect.side_effect=exc
            with self.assertRaises(type(exc)):
                with self.context():
                    self.fail('must not yield')
        self.assertEqual(self.now,0.)
        self.assertFalse(self.held)
        self.errors=[FileNotFoundError(2,'missing','/tmp/other')]
        with self.assertRaises(FileNotFoundError):
            with self.context():
                self.fail('must not yield')

    def test_post_yield_network_error_never_retries_or_replays_mutation(self):
        self.reader.collect.return_value='evidence'
        with self.assertRaises(sqm.WANInterrupted):
            with self.context():
                self.assertTrue(self.held)
                raise sqm.WANInterrupted('fixture','probe_quorum_lost')
        self.assertEqual(self.gate_calls,1)
        self.reader.collect.assert_called_once()
        self.assertFalse(self.held)

    def test_stop_while_waiting_yields_no_evidence(self):
        self.reader.collect.side_effect=sqm.RouteUnavailable('fixture','wan_no_ipv4')
        def sleep(seconds):
            self.assertFalse(self.held)
            self.now+=seconds
            self.stop=True
        with runtime.startup_observation(self.gate,None,self.reader,
                stopping=lambda:self.stop,progress=self.progress,retry=True,
                clock=lambda:self.now,sleep=sleep) as result:
            self.assertEqual(result,(None,None))
        self.assertFalse(self.held)

    def test_finite_acceptance_does_not_retry(self):
        self.reader.collect.side_effect=sqm.RouteUnavailable('fixture','wan_no_ipv4')
        with self.assertRaises(sqm.RouteUnavailable):
            with self.context(False):
                self.fail('must not yield')
        self.assertEqual(self.gate_calls,1)


class LaunchIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.system=Mock()
        self.system.verify_row.side_effect=lambda row:None
        self.store=identity.IdentityStore(self.path)
        self.store.__enter__()
        self.addCleanup(self.store.__exit__,None,None,None)
        self.row=self.store.plan([],[],1998,1998)
        self.users=[(identity.NAME,1998,1998,identity.SHELL,identity.HOME,'*',
                     identity.marker(self.row))]
        self.groups=[(identity.NAME,1998,[])]
        self.system.records.return_value=(self.users,self.groups,[1998])

    def test_planned_identity_cannot_launch_even_with_matching_account(self):
        with self.assertRaises(ValueError):
            launch_identity.owned_record(self.store,self.system)

    def test_owned_identity_and_changed_receipt(self):
        row=self.store.confirm(self.users,self.groups,[1998])
        self.assertEqual(launch_identity.owned_record(self.store,self.system),row)
        with self.assertRaises(ValueError):
            launch_identity.owned_record(self.store,self.system,dict(row,nonce='b'*32))

    def test_missing_or_privileged_group_evidence_refused(self):
        self.store.confirm(self.users,self.groups,[1998])
        for extra in (None,[1998,0]):
            self.system.records.return_value=(self.users,self.groups,extra)
            with self.assertRaises(ValueError):
                launch_identity.owned_record(self.store,self.system)

    def test_replaced_identity_lock_refused(self):
        launch_identity.verify_store(self.store,self.path)
        (self.path/identity.LOCK).rename(self.path/'old.lock')
        (self.path/identity.LOCK).touch(mode=0o600)
        with self.assertRaises(ValueError):
            launch_identity.verify_store(self.store,self.path)


class LearnedRatesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'learned-rates.json'
        self.now=100000.
        self.policy=runtime.broker_policy.Policy('a'*64,'b'*64,'c'*64,
            (155000,30000),(31000,6000),(200000,41000),active=True)
        self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now)

    def event(self,before,after,*,committed=False,confirmed=False):
        self.policy.rates=after
        return self.learned.observe(dict(observed_rates_kbit=list(before),verified_rates_kbit=list(after),
                                 committed=committed,gain_confirmed=confirmed))

    def test_only_independently_confirmed_gain_persists_and_latest_wins(self):
        self.event((155000,30000),(159650,30000),committed=True)
        self.assertFalse(self.path.exists())
        self.event((159650,30000),(159650,30000),confirmed=True)
        self.assertEqual(self.learned.hints(),(159650,None))
        self.now+=10
        self.event((159650,30000),(164400,30000),committed=True)
        self.event((164400,30000),(164400,30000),confirmed=True)
        self.now+=10
        self.event((164400,30000),(164400,30500),committed=True)
        self.event((164400,30500),(164400,30500),confirmed=True)
        self.assertEqual(self.learned.hints(),(164400,30500))
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now)
        self.assertEqual(restored.hints(),(164400,30500))
        self.now+=runtime.LearnedRates.MAX_AGE-5
        self.assertEqual(restored.hints(),(None,30500))
        self.now+=6
        self.assertEqual(restored.hints(),(None,None))

    def test_rollback_or_reduction_invalidates_higher_hint_without_learning_trial(self):
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(159650,30000),confirmed=True)
        self.event((159650,30000),(164400,30000),committed=True)
        self.event((164400,30000),(159650,30000),committed=True)
        self.assertEqual(self.learned.hints(),(159650,None))
        self.event((159650,30000),(150000,30000),committed=True)
        self.assertEqual(self.learned.hints(),(None,None))
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now).hints(),(None,None))

    def test_route_scope_bounds_and_future_timestamp_reject_hints(self):
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(159650,30000),confirmed=True)
        for field,value in (('route','d'*64),('identity','e'*64),('caps',(155000,41000))):
            old=getattr(self.policy,field)
            setattr(self.policy,field,value)
            self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now).hints(),(None,None))
            setattr(self.policy,field,old)
        self.now-=1
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now).hints(),(None,None))

    def test_stable_source_hint_survives_reboot_and_keeps_provenance(self):
        scope='d'*64
        self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        self.event((155000,30000),(189300,30000),committed=True)
        self.event((189300,30000),(189300,30000),confirmed=True)
        self.event((189300,30000),(189300,31000),committed=True)
        self.event((189300,31000),(189300,31000),confirmed=True)
        old=runtime.sqm.bounded_private_json(self.path,4096)
        self.policy.identity='e'*64
        self.policy.route='f'*64
        self.policy.rates=(155000,30000)
        self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        self.assertEqual(self.learned.hints(),(189300,31000))
        self.assertEqual(self.learned.load_reason,'revalidated_advice')
        self.assertEqual(self.policy.rates,(155000,30000))
        self.now+=10
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(159650,30000),confirmed=True)
        self.assertEqual(self.learned.hints(),(189300,31000))
        partial=runtime.sqm.bounded_private_json(self.path,4096)
        self.assertEqual(partial['schema'],3)
        self.assertEqual(partial['entries'],old['entries'])
        self.assertEqual(partial['last_confirmed'][0]['rate_kbit'],159650)
        self.event((159650,30000),(189300,30000),committed=True)
        self.event((189300,30000),(189300,30000),confirmed=True)
        saved=runtime.sqm.bounded_private_json(self.path,4096)
        self.assertEqual(saved['entries'][1],old['entries'][1])
        self.assertEqual(saved['entries'][0]['route'],'f'*64)
        self.now+=runtime.LearnedRates.CHANGED_EPOCH_MAX_AGE-5
        self.assertEqual(self.learned.hints(),(189300,None))
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,
            clock=lambda:self.now,scope='0'*64).hints(),(None,None))

    def test_legacy_same_identity_new_route_requires_explicit_scope(self):
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(159650,30000),confirmed=True)
        legacy=runtime.sqm.bounded_private_json(self.path,4096)
        self.policy.route='f'*64
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope='d'*64)
        self.assertEqual(restored.hints(),(159650,None))
        migrated=runtime.sqm.bounded_private_json(self.path,4096)
        self.assertEqual(migrated['schema'],2)
        self.assertEqual(migrated['entries'][0],dict(legacy['entries'][0],
            identity=legacy['identity'],route=legacy['route']))
        self.policy.identity='e'*64
        # The migrated source-bound record can survive a changed live
        # identity, but the original legacy record cannot.
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,
            clock=lambda:self.now,scope='d'*64).hints(),(159650,None))
        runtime.sqm.atomic_json(self.path,legacy)
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope='d'*64)
        self.assertEqual(restored.hints(),(None,None))
        self.assertEqual(restored.load_reason,'scope_changed')

    def test_retracing_rollback_invalidates_higher_saved_hint(self):
        self.event((155000,30000),(189300,30000),committed=True)
        self.event((189300,30000),(189300,30000),confirmed=True)
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(155000,30000),committed=True)
        self.assertEqual(self.learned.hints(),(None,None))

    def test_clean_early_load_end_retains_old_target_but_congestion_invalidates(self):
        for outcome in ('load_ended','prior_congestion','bad_quality','loaded','actual_reduction','unknown'):
            with self.subTest(outcome=outcome):
                self.setUp()
                self.event((155000,30000),(189300,30000),committed=True)
                self.event((189300,30000),(189300,30000),confirmed=True)
                old=self.path.read_bytes()
                self.policy.rates=(159650,30000)
                clean=dict(full_observation=True,baseline_ready=True,probe_quality=True,
                    raw_excess_ms=2.,excess_ms=1.,traffic_mbps=[154.,1.])
                self.learned.observe(dict(clean,observed_rates_kbit=[155000,30000],
                    verified_rates_kbit=[159650,30000],committed=True,gain_confirmed=False))
                observation=dict(clean,observed_rates_kbit=[159650,30000],
                    verified_rates_kbit=[159650,30000],committed=False,gain_confirmed=False)
                if outcome=='prior_congestion':
                    observation['raw_excess_ms']=80.
                if outcome=='bad_quality':
                    observation['probe_quality']=False
                if outcome=='unknown':
                    observation.pop('full_observation')
                self.learned.observe(observation)
                self.policy.rates=(155000,30000)
                rollback=dict(clean,observed_rates_kbit=[159650,30000],
                    verified_rates_kbit=[155000,30000],committed=True,gain_confirmed=False,
                    verified_rollback=outcome!='actual_reduction',
                    traffic_mbps=[150.,1.] if outcome=='loaded' else [.1,.1])
                decision=self.learned.observe(rollback)
                self.assertEqual(decision['direction'],'down')
                self.assertEqual(decision['prior_hint_mbps'],189.3)
                self.assertEqual(decision['verified_rate_mbps'],155.)
                if outcome=='load_ended':
                    self.assertEqual((decision['outcome'],decision['reason'],decision['hint_mbps']),
                                     ('retained','rollback_clean_load_ended',189.3))
                    self.assertEqual(self.learned.hints(),(189300,None))
                    self.assertEqual(self.path.read_bytes(),old)
                else:
                    expected=('verified_reduction' if outcome=='actual_reduction' else
                              'rollback_demand_or_traffic_uncertain' if outcome=='loaded' else
                              'rollback_uncertain_or_congested')
                    self.assertEqual((decision['outcome'],decision['reason'],decision['hint_mbps']),
                                     ('revoked',expected,None))
                    self.assertEqual(self.learned.hints(),(None,None))
                    self.assertNotEqual(self.path.read_bytes(),old)

    def test_unsafe_or_malformed_advisory_cache_is_ignored(self):
        self.path.write_text('not-json')
        self.path.chmod(0o600)
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now)
        self.assertEqual(restored.hints(),(None,None))
        self.assertFalse(restored.writable)
        restored.save()
        self.assertEqual(self.path.read_text(),'not-json')


    def refresh_fixture(self):
        self.policy.clock=lambda:self.now
        self.event((155000,30000),(159650,30000),committed=True)
        self.event((159650,30000),(159650,30000),confirmed=True)
        self.now+=self.learned.REFRESH_INTERVAL
        return dict(observed_rates_kbit=list(self.policy.rates),
                    verified_rates_kbit=list(self.policy.rates),
                    committed=False,gain_confirmed=False,baseline_ready=True,
                    full_observation=True,probe_quality=True,raw_excess_ms=4.,excess_ms=3.,
                    traffic_mbps=[155.,1.])

    def feed_refresh(self,row,count):
        for _ in range(count):
            self.learned.observe(row)
            self.now+=1

    def test_confirmed_capacity_is_renewed_only_under_sustained_clean_load(self):
        row=self.refresh_fixture()
        before=self.path.read_bytes()
        self.feed_refresh(row,9)
        self.assertEqual(self.path.read_bytes(),before)
        decision=self.learned.observe(row)
        self.now+=1
        self.assertEqual(decision,dict(event='isolated_learned_decision',direction='down',
            outcome='refreshed',reason='sustained_clean_load',prior_hint_mbps=159.65,
            hint_mbps=159.65,verified_rate_mbps=159.65,writable=True))
        self.assertNotEqual(self.path.read_bytes(),before)
        confirmed_at=self.learned.entries[0]['confirmed_at']
        self.assertEqual(confirmed_at,self.now-1)
        self.assertEqual(self.learned.hints(),(159650,None))
        with patch.object(runtime.sqm,'atomic_json') as save:
            self.feed_refresh(row,40)
            save.assert_not_called()
        self.now=confirmed_at+self.learned.MAX_AGE-1
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now).hints(),
                         (159650,None))

    def test_learned_refresh_requires_explicit_full_sample_and_reports_save_failure(self):
        row=self.refresh_fixture()
        before=self.path.read_bytes()
        for invalid in (dict(row,full_observation=False),dict(row,full_observation=1),
                        {k:v for k,v in row.items() if k!='full_observation'}):
            self.feed_refresh(invalid,20)
            self.assertEqual(self.path.read_bytes(),before)
        self.feed_refresh(row,9)
        with patch.object(runtime.sqm,'atomic_json',side_effect=OSError('private')):
            decision=self.learned.observe(row)
        self.assertEqual(decision['outcome'],'refreshed')
        self.assertFalse(decision['writable'])
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.learned.hints(),(159650,None))

    def test_expired_advice_cannot_be_revived_by_clean_load(self):
        for changed in (False,True):
            for near_expiry in (False,True):
                with self.subTest(changed=changed,near_expiry=near_expiry):
                    self.setUp()
                    row=self.refresh_fixture()
                    if changed:
                        self.learned.provenance[0]=('e'*64,'f'*64)
                    age=(self.learned.CHANGED_EPOCH_MAX_AGE if changed
                         else self.learned.MAX_AGE)
                    self.now=self.learned.entries[0]['confirmed_at']+age+(-4 if near_expiry else 1)
                    before=self.path.read_bytes()
                    self.feed_refresh(row,20)
                    self.assertEqual(self.path.read_bytes(),before)
                    self.assertEqual(self.learned.hints(),(None,None))
                    self.assertEqual(self.learned.loaded,[None,None])

    def test_wall_clock_jump_requires_new_refresh_window(self):
        for jump in (-120.,120.):
            with self.subTest(jump=jump):
                self.setUp()
                row=self.refresh_fixture()
                self.now+=600.
                mono=[10.]
                self.policy.clock=lambda:mono[0]
                before=self.path.read_bytes()
                def feed(n):
                    for _ in range(n):
                        self.learned.observe(row)
                        mono[0]+=1
                        self.now+=1
                feed(9)
                self.now+=jump
                feed(1)
                self.assertEqual(self.path.read_bytes(),before)
                feed(8)
                self.assertEqual(self.path.read_bytes(),before)
                feed(1)
                self.assertNotEqual(self.path.read_bytes(),before)
                self.assertEqual(self.learned.entries[0]['confirmed_at'],self.now-1)

    def test_idle_mixed_load_gap_and_bad_quality_cannot_renew_hint(self):
        row=self.refresh_fixture()
        before=self.path.read_bytes()
        for invalid in (dict(traffic_mbps=[.1,.1]),dict(traffic_mbps=[155.,25.]),
                        dict(baseline_ready=False),dict(probe_quality=False),
                        dict(raw_excess_ms=21.),dict(excess_ms=None),
                        dict(verified_rates_kbit=[155000,30000])):
            self.feed_refresh(row,9)
            self.feed_refresh(dict(row,**invalid),1)
            self.assertEqual(self.path.read_bytes(),before)
        self.feed_refresh(row,9)
        self.now+=3
        self.feed_refresh(row,1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_no_new_hint_without_independent_gain_and_pending_probe_never_refreshes(self):
        row=self.refresh_fixture()
        self.learned.entries=[None,None]
        self.feed_refresh(row,20)
        self.assertEqual(self.learned.hints(),(None,None))
        row=self.refresh_fixture()
        before=self.path.read_bytes()
        self.learned.pending=(0,159650)
        self.feed_refresh(row,20)
        self.assertEqual(self.path.read_bytes(),before)

    def test_extreme_timestamp_and_nested_json_do_not_break_advisory_load(self):
        row=self.refresh_fixture()
        stored=runtime.sqm.bounded_private_json(self.path,4096)
        stored['entries'][0]['confirmed_at']=10**400
        runtime.sqm.atomic_json(self.path,stored)
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now).hints(),
                         (None,None))
        self.path.write_text('['*1500+'0'+']'*1500)
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now)
        self.assertEqual(restored.hints(),(None,None))
        self.assertFalse(restored.writable)


    def test_decision_reports_only_independently_confirmed_direction(self):
        self.assertIsNone(self.event((155000,30000),(155000,31000),committed=True))
        decision=self.event((155000,31000),(155000,31000),confirmed=True)
        self.assertEqual(decision,dict(event='isolated_learned_decision',direction='up',
            outcome='confirmed',reason='independent_gain',prior_hint_mbps=None,hint_mbps=31.,
            verified_rate_mbps=31.,writable=True))
        self.assertIsNone(self.event((155000,31000),(155000,31000)))


    def test_clean_ambiguous_rollback_demotes_high_hint_to_exact_confirmed_step(self):
        for direction in (0,1):
            for fault in ('none','congestion','epoch','expired','actual_reduction'):
                with self.subTest(direction=direction,fault=fault):
                    self.setUp()
                    scope='d'*64
                    self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                    initial=(155000,30000)
                    high=list(initial)
                    high[direction]=(189300,39000)[direction]
                    high=tuple(high)
                    self.event(initial,high,committed=True)
                    self.event(high,high,confirmed=True)
                    self.policy.rates=initial
                    self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                    self.now+=10
                    lower=list(initial)
                    lower[direction]=(179300,30900)[direction]
                    lower=tuple(lower)
                    self.event(initial,lower,committed=True)
                    self.event(lower,lower,confirmed=True)
                    stamp=self.now
                    self.assertEqual(self.learned.hints()[direction],high[direction])
                    trial=list(lower)
                    trial[direction]+=1000
                    trial=tuple(trial)
                    clean=dict(full_observation=True,baseline_ready=True,probe_quality=True,
                        raw_excess_ms=8.,excess_ms=7.,traffic_mbps=[93.,16.])
                    self.policy.rates=trial
                    self.learned.observe(dict(clean,observed_rates_kbit=list(lower),
                        verified_rates_kbit=list(trial),committed=True,gain_confirmed=False))
                    if fault=='congestion':
                        self.learned.observe(dict(clean,raw_excess_ms=80.,
                            observed_rates_kbit=list(trial),verified_rates_kbit=list(trial),
                            committed=False,gain_confirmed=False))
                    if fault=='epoch':
                        self.policy.route='f'*64
                    if fault=='expired':
                        self.now+=self.learned.MAX_AGE+1
                    self.policy.rates=lower
                    decision=self.learned.observe(dict(clean,observed_rates_kbit=list(trial),
                        verified_rates_kbit=list(lower),committed=True,gain_confirmed=False,
                        verified_rollback=fault!='actual_reduction'))
                    if fault=='none':
                        self.assertEqual(decision['outcome'],'lowered')
                        self.assertEqual(self.learned.hints()[direction],lower[direction])
                        self.assertEqual(self.learned.entries[direction]['confirmed_at'],stamp)
                        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                        self.assertEqual(restored.hints()[direction],lower[direction])
                    else:
                        self.assertIsNone(self.learned.hints()[direction])
                    self.assertIsNone(self.learned.hints()[1-direction])


    def test_scoped_secondary_step_survives_restart_without_becoming_startup_target(self):
        scope='d'*64
        self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        initial=(155000,30000)
        high=(186900,30000)
        lower=(179300,30000)
        self.event(initial,high,committed=True)
        self.event(high,high,confirmed=True)
        self.policy.rates=initial
        self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        self.now+=10
        self.event(initial,lower,committed=True)
        self.event(lower,lower,confirmed=True)
        stamp=self.now
        stored=runtime.sqm.bounded_private_json(self.path,4096)
        self.assertEqual(stored['schema'],3)
        self.assertEqual(stored['entries'][0]['rate_kbit'],186900)
        self.assertEqual(stored['last_confirmed'][0]['rate_kbit'],179300)
        restored=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        self.assertEqual(restored.hints(),(186900,None))
        self.assertEqual(restored.last_confirmed[0][0]['confirmed_at'],stamp)
        self.assertEqual(runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,
            scope='e'*64).last_confirmed,[None,None])
        self.policy.route='f'*64
        changed=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
        self.assertEqual(changed.last_confirmed,[None,None])
        self.assertEqual(changed.hints(),(186900,None))


    def test_persisted_secondary_can_only_be_selected_by_verified_clean_exact_rollback(self):
        scope='d'*64
        for fault in ('none','wrong_rate','congestion','reduction'):
            with self.subTest(fault=fault):
                self.setUp()
                self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                self.event((155000,30000),(186900,30000),committed=True)
                self.event((186900,30000),(186900,30000),confirmed=True)
                self.policy.rates=(155000,30000)
                self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                self.event((155000,30000),(179300,30000),committed=True)
                self.event((179300,30000),(179300,30000),confirmed=True)
                stamp=self.now
                self.learned=runtime.LearnedRates(self.path,self.policy,clock=lambda:self.now,scope=scope)
                before=(179300,30000) if fault!='wrong_rate' else (178000,30000)
                trial=(181100,30000)
                clean=dict(full_observation=True,baseline_ready=True,probe_quality=True,
                    raw_excess_ms=8.,excess_ms=7.,traffic_mbps=[93.,16.])
                self.policy.rates=trial
                self.learned.observe(dict(clean,observed_rates_kbit=list(before),
                    verified_rates_kbit=list(trial),committed=True,gain_confirmed=False))
                self.policy.rates=before
                decision=self.learned.observe(dict(clean,
                    raw_excess_ms=80. if fault=='congestion' else 8.,
                    observed_rates_kbit=list(trial),verified_rates_kbit=list(before),
                    committed=True,gain_confirmed=False,verified_rollback=fault!='reduction'))
                if fault=='none':
                    self.assertEqual(decision['outcome'],'lowered')
                    self.assertEqual(self.learned.hints(),(179300,None))
                    self.assertEqual(self.learned.entries[0]['confirmed_at'],stamp)
                else:
                    self.assertEqual(self.learned.hints(),(None,None))
                self.assertEqual(runtime.sqm.bounded_private_json(self.path,4096)['schema'],2)


class PreparedCounterTests(unittest.TestCase):
    def test_continuous_or_rotating_injection_refused_before_preflight(self):
        for count,rotate,factory in ((None,True,Mock()),(32,True,Mock()),(32,False,True)):
            cfg=runtime.from_supervisor(args(),'a'*64,count)
            with patch.object(runtime.native_backend,'native_preflight') as preflight:
                with self.assertRaisesRegex(ValueError,'explicit finite trial'):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=Mock(),progress=Mock(),
                                rotate_workers=rotate,counter_source_factory=factory)
                preflight.assert_not_called()

    def test_preparation_guard_before_after_and_retire_on_failure(self):
        from contextlib import ExitStack,contextmanager
        from types import SimpleNamespace
        evidence=SimpleNamespace(identity='a'*64,route='b'*64,rates=(155000,30000))
        changed=SimpleNamespace(identity=evidence.identity,route='c'*64,rates=evidence.rates)
        for fault in ('none','guard','route','source','journal','counter','invalid'):
            reader=Mock()
            reader.collect.return_value=evidence
            entered=[]
            retired=[]
            counter=Mock(return_value=(100,200))
            if fault=='counter':
                counter.side_effect=ValueError('fixture')
            if fault=='invalid':
                counter.return_value=(True,200)
            @contextmanager
            def factory(interface,cli,guard):
                entered.append(interface)
                guard()
                if fault=='source':
                    raise ValueError('fixture source')
                try:
                    yield counter
                finally:
                    retired.append(True)
            if fault=='route':
                reader.collect.side_effect=[evidence,evidence,changed]
            verify=Mock(side_effect=[None,None,ValueError('fixture')] if fault=='guard' else None)
            with patch.object(runtime.native_backend,'lifecycle_guard'), \
                    patch.object(runtime.os.path,'lexists',return_value=fault=='journal'):
                if fault=='none':
                    with ExitStack() as stack:
                        self.assertIs(runtime.prepare_counter_epoch(stack,factory,'pppoe0',Mock(),
                            reader,evidence,verify,lambda:False),counter)
                        self.assertEqual(retired,[])
                    self.assertEqual(retired,[True])
                    self.assertEqual(reader.collect.call_count,3)
                else:
                    with self.assertRaises(ValueError):
                        with ExitStack() as stack:
                            runtime.prepare_counter_epoch(stack,factory,'pppoe0',Mock(),
                                reader,evidence,verify,lambda:False)
                    if fault=='journal':
                        self.assertEqual(entered,[])
                    elif fault!='source':
                        self.assertEqual(retired,[True])


    def test_run_wires_prepared_source_and_never_journals_failed_preparation(self):
        from contextlib import ExitStack,contextmanager,nullcontext
        from types import SimpleNamespace
        evidence=SimpleNamespace(identity='a'*64,route='b'*64,rates=(155000,30000))
        for fault in (False,True):
            with self.subTest(fault=fault), ExitStack() as patches:
                reader=Mock()
                reader.collect.return_value=evidence
                events=[]
                gate=Mock()
                gate.hold.return_value=nullcontext('stamp')
                counter=Mock(return_value=(100,200))
                if fault:
                    counter.side_effect=ValueError('fixture native read')
                @contextmanager
                def factory(interface,cli,guard):
                    self.assertEqual(interface,'pppoe0')
                    guard()
                    events.append('source_enter')
                    try:
                        yield counter
                    finally:
                        events.append('source_exit')
                @contextmanager
                def backend(*_args,**_kwargs):
                    self.assertEqual(counter.call_count,1)
                    events.append('journal')
                    yield Mock()
                def drive(cycle,**_kwargs):
                    self.assertIn('boundary',_kwargs)
                    with _kwargs['boundary']():
                        gate.hold.assert_called_once_with('stamp')
                    events.append('drive')
                    self.assertEqual(cycle.collector.read_counters(),(100,200))
                    return dict(ok=True)
                def cycle(_client,_policy,_backend,collector,_alive):
                    return SimpleNamespace(collector=collector)
                for obj,name,kw in (
                    (runtime.native_backend,'native_preflight',{}),
                    (runtime.native_backend,'inherited_supervisor',dict(return_value=Mock())),
                    (runtime.native_backend,'lifecycle_guard',{}),
                    (runtime.native_backend,'supervised_lease',dict(return_value=nullcontext(Mock()))),
                    (runtime.native_backend,'begin_backend',dict(side_effect=backend)),
                    (runtime.native_backend,'FirewallEpoch',dict(return_value=gate)),
                    (runtime.launch_identity,'authorized_identity',dict(return_value=nullcontext((1,1,Mock())))),
                    (runtime.broker_evidence,'Reader',dict(return_value=reader)),
                    (runtime,'startup_observation',dict(return_value=nullcontext(('stamp',evidence)))),
                    (runtime.sqm,'configure_targets',{}),
                    (runtime.sqm,'configure_binding',{}),
                    (runtime.sqm,'IFACE',dict(new='fixture')),
                    (runtime.sqm,'emit',{}),
                    (runtime.sqm,'run',dict(side_effect=AssertionError('unexpected CLI counter read'))),
                    (runtime.os.path,'lexists',dict(return_value=False)),
                    (runtime.worker_runtime,'session',dict(return_value=nullcontext((Mock(),Mock())))),
                    (runtime.regulation_cycle,'Cycle',dict(side_effect=cycle)),
                    (runtime.session_lifecycle,'run',dict(side_effect=drive))):
                    patches.enter_context(patch.object(obj,name,**kw))
                def run():
                    return runtime.run(runtime.from_supervisor(args(),'a'*64,32),9,2,
                        stopping=lambda:False,publish=Mock(),progress=Mock(),
                        counter_source_factory=factory)
                if fault:
                    with self.assertRaisesRegex(ValueError,'fixture native read'):
                        run()
                    runtime.native_backend.begin_backend.assert_not_called()
                    runtime.worker_runtime.session.assert_not_called()
                    self.assertEqual(events,['source_enter','source_exit'])
                else:
                    self.assertTrue(run()['ok'])
                    self.assertEqual(events,['source_enter','journal','drive','source_exit'])
                    self.assertEqual(counter.call_count,2)


    def test_opt_in_fallback_restarts_only_once_with_remaining_budget(self):
        from contextlib import ExitStack,contextmanager,nullcontext
        from types import SimpleNamespace
        for fault in ('none','restore','second_fault','new_epoch','disabled'):
            with self.subTest(fault=fault),ExitStack() as patches:
                evidence=SimpleNamespace(identity='a'*64,route='b'*64,rates=(155000,30000))
                reader=Mock()
                reader.collect.return_value=evidence
                gate=Mock()
                gate.hold.side_effect=lambda *a,**kw:nullcontext('stamp')
                events=[]
                policies=[]
                budgets=[]
                counters=Mock(return_value=(100,200))
                @contextmanager
                def factory(interface,cli,guard):
                    events.append('native_enter')
                    try:
                        yield counters
                    finally:
                        events.append('native_exit')
                @contextmanager
                def backend(policy,*a,**kw):
                    policies.append(policy)
                    events.append('journal')
                    try:
                        yield SimpleNamespace(policy=policy)
                    finally:
                        policy.close()
                @contextmanager
                def worker(uid,gid,budget,rates,floors,caps,thresholds,**kw):
                    budgets.append((budget,kw))
                    events.append('worker_enter')
                    try:
                        yield Mock(),Mock()
                    finally:
                        events.append('worker_exit')
                def cycle(client,policy,backend,collector,alive):
                    return SimpleNamespace(policy=policy,collector=collector,holds=(0.,0.))
                def drive(cycle,**kw):
                    if len(policies)==1:
                        kw['publish'](dict(committed=True,gain_confirmed=True))
                        cycle.policy.close()
                        raise runtime.regulation_cycle.CounterSourceBoundary('native_read')
                    self.assertEqual(cycle.holds,(1800.,30.))
                    self.assertIsNone(cycle.collector.previous)
                    if fault=='second_fault':
                        raise runtime.regulation_cycle.CounterSourceBoundary('native_epoch')
                    for _ in range(kw['count']):
                        kw['publish'](dict(committed=False,gain_confirmed=False))
                    return dict(ok=True,samples=kw['count'],commits=0,gain_confirmations=0,restored=True)
                def restore(old,initial,**kw):
                    self.assertEqual(events[-2:],['worker_exit','native_exit'])
                    self.assertTrue(old.policy.closed)
                    self.assertEqual(kw,dict(closed_epoch=True))
                    events.append('restore')
                    if fault=='restore':
                        raise ValueError('fixture restore')
                    if fault=='new_epoch':
                        reader.collect.return_value=SimpleNamespace(identity=evidence.identity,
                            route='c'*64,rates=evidence.rates)
                for obj,name,kw in (
                    (runtime.native_backend,'native_preflight',{}),
                    (runtime.native_backend,'inherited_supervisor',dict(return_value=Mock())),
                    (runtime.native_backend,'lifecycle_guard',{}),
                    (runtime.native_backend,'supervised_lease',dict(return_value=nullcontext(Mock()))),
                    (runtime.native_backend,'begin_backend',dict(side_effect=backend)),
                    (runtime.native_backend,'FirewallEpoch',dict(return_value=gate)),
                    (runtime.launch_identity,'authorized_identity',dict(return_value=nullcontext((1,1,Mock())))),
                    (runtime.broker_evidence,'Reader',dict(return_value=reader)),
                    (runtime,'startup_observation',dict(side_effect=lambda *a,**kw:nullcontext(
                        ('stamp',reader.collect())))),
                    (runtime.sqm,'configure_targets',{}),
                    (runtime.sqm,'configure_binding',{}),
                    (runtime.sqm,'IFACE',dict(new='fixture')),
                    (runtime.sqm,'emit',{}),
                    (runtime.os.path,'lexists',dict(return_value=False)),
                    (runtime.worker_runtime,'session',dict(side_effect=worker)),
                    (runtime.regulation_cycle,'Cycle',dict(side_effect=cycle)),
                    (runtime.session_lifecycle,'run',dict(side_effect=drive)),
                    (runtime.session_lifecycle,'restore_clean',dict(side_effect=restore))):
                    patches.enter_context(patch.object(obj,name,**kw))
                publish=Mock()
                rebase=Mock()
                def run():
                    return runtime.run(runtime.from_supervisor(args(),'a'*64,32),9,2,
                        stopping=lambda:False,publish=publish,progress=Mock(),rebase=rebase,
                        counter_source_factory=factory,counter_fault_fallback=fault!='disabled')
                if fault=='none':
                    result=run()
                    self.assertEqual(result,dict(ok=True,samples=32,commits=1,gain_confirmations=1,
                        restored=True,counter_fallback=True))
                    self.assertEqual(publish.call_count,32)
                    self.assertEqual([c.args[0]['sequence'] for c in publish.call_args_list],list(range(1,33)))
                else:
                    with self.assertRaises(ValueError):
                        run()
                self.assertEqual(events.count('native_enter'),1)
                self.assertEqual(events.count('native_exit'),1)
                self.assertEqual(events.count('restore'),int(fault!='disabled'))
                if fault in ('none','second_fault'):
                    self.assertEqual(budgets,[(32,{}),(31,dict(holds=(1800.,30.)))])
                    self.assertNotEqual(policies[0].session,policies[1].session)
                    rebase.assert_called_once()
                else:
                    self.assertEqual(budgets,[(32,{})])


    def test_native_probe_rejects_continuous_rotation_and_mixed_fallback(self):
        for count,rotate,probe,counter,fallback in (
                (None,True,Mock(),None,False),(32,True,Mock(),None,False),
                (32,False,True,None,False),(32,False,Mock(),Mock(),True)):
            cfg=runtime.from_supervisor(args(),'a'*64,count)
            with patch.object(runtime.native_backend,'native_preflight') as preflight:
                with self.assertRaisesRegex(ValueError,'Native probe source requires'):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=Mock(),progress=Mock(),
                        rotate_workers=rotate,probe_source_factory=probe,
                        counter_source_factory=counter,counter_fault_fallback=fallback)
                preflight.assert_not_called()

    def test_native_rotation_trial_rejects_unbounded_or_ambiguous_activation(self):
        for count,rotate,counter,probe,fallback,trial in (
                (None,True,Mock(),Mock(),False,True),
                (20,True,Mock(),Mock(),False,True),
                (121,True,Mock(),Mock(),False,True),
                (32,False,Mock(),Mock(),False,True),
                (32,True,None,Mock(),False,True),
                (32,True,Mock(),None,False,True),
                (32,True,Mock(),Mock(),True,True),
                (32,True,Mock(),Mock(),False,1)):
            cfg=runtime.from_supervisor(args(),'a'*64,count)
            with patch.object(runtime.native_backend,'native_preflight') as preflight:
                with self.assertRaisesRegex(ValueError,'Invalid native rotation trial'):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=Mock(),progress=Mock(),
                        rotate_workers=rotate,counter_source_factory=counter,
                        probe_source_factory=probe,counter_fault_fallback=fallback,
                        native_rotation_trial=trial)
                preflight.assert_not_called()

    def test_probe_preparation_refuses_invalid_quorum_and_changed_scope(self):
        from contextlib import ExitStack,contextmanager
        from types import SimpleNamespace
        evidence=SimpleNamespace(identity='a'*64,route='b'*64,rates=(155000,30000))
        targets=('1.1.1.1','8.8.8.8','9.9.9.9')
        for replies in ((1.,2.,None),(None,None,1.),(True,2.,3.),
                        (float('nan'),2.,3.),[1.,2.,3.],(1.,2.)):
            reader=Mock()
            reader.collect.return_value=evidence
            probe=Mock(return_value=replies)
            exited=[]
            @contextmanager
            def factory(interface,names,guard):
                self.assertEqual((interface,names),('pppoe0',targets))
                guard()
                try:
                    yield probe
                finally:
                    exited.append(True)
            with patch.object(runtime.native_backend,'lifecycle_guard'), \
                    patch.object(runtime.os.path,'lexists',return_value=False):
                with ExitStack() as stack:
                    if replies==(1.,2.,None):
                        self.assertIs(runtime.prepare_probe_epoch(stack,factory,'pppoe0',targets,
                            reader,evidence,Mock(),lambda:False),probe)
                    else:
                        with self.assertRaisesRegex(ValueError,'Unverified prepared probe quorum'):
                            runtime.prepare_probe_epoch(stack,factory,'pppoe0',targets,
                                reader,evidence,Mock(),lambda:False)
                self.assertEqual(exited,[True])
                probe.assert_called_once()
        reader=Mock()
        reader.collect.side_effect=[evidence,evidence,SimpleNamespace(
            identity=evidence.identity,route='c'*64,rates=evidence.rates)]
        probe=Mock(return_value=(1.,2.,3.))
        with patch.object(runtime.native_backend,'lifecycle_guard'), \
                patch.object(runtime.os.path,'lexists',return_value=False):
            with self.assertRaisesRegex(ValueError,'Native probe preparation epoch changed'):
                with ExitStack() as stack:
                    runtime.prepare_probe_epoch(stack,factory,'pppoe0',targets,
                        reader,evidence,Mock(),lambda:False)


    def test_run_uses_owned_native_probe_without_cli_pool_and_refuses_bad_setup(self):
        from contextlib import ExitStack,contextmanager,nullcontext
        from types import SimpleNamespace
        evidence=SimpleNamespace(identity='a'*64,route='b'*64,rates=(155000,30000))
        cases=[(f,b) for f in ('none','setup','runtime','generation') for b in (False,True)]+[
            (f,True) for f in ('counter_runtime','unverified_setup','unverified_runtime')]
        for fault,combined,rotating in [(f,b,False) for f,b in cases]+[
                (f,True,True) for f,b in cases if b]:
            with self.subTest(fault=fault,combined=combined,rotating=rotating),ExitStack() as patches:
                events=[]
                reader=Mock()
                reader.collect.return_value=evidence
                gate=Mock()
                gate.hold.side_effect=lambda *a,**kw:nullcontext('stamp')
                if fault=='generation':
                    gate.hold.side_effect=runtime.native_backend.ReloadBoundary('Vendor generation changed')
                counter=Mock(return_value=(100,200))
                counter.last_bracketed=fault!='unverified_setup'
                if fault=='counter_runtime':
                    counter.side_effect=[(100,200),runtime.broker_policy.CounterEpochFault('native_read')]
                probe=Mock(return_value=(10.,12.,14.))
                if fault=='setup':
                    probe.return_value=(None,None,14.)
                elif fault=='runtime':
                    probe.side_effect=[(10.,12.,14.),runtime.broker_policy.ProbeEpochFault('echo_transport')]
                @contextmanager
                def factory(interface,targets,guard):
                    self.assertEqual(interface,'pppoe0')
                    self.assertEqual(targets,tuple(sqm.DEFAULT_TARGETS))
                    guard()
                    events.append('source_enter')
                    try:
                        yield probe
                    finally:
                        events.append('source_exit')
                @contextmanager
                def counter_factory(interface,cli,guard):
                    self.assertEqual(interface,'pppoe0')
                    guard()
                    events.append('counter_enter')
                    try:
                        yield counter
                    finally:
                        events.append('counter_exit')
                @contextmanager
                def backend(*_args,**_kwargs):
                    self.assertEqual(probe.call_count,1)
                    self.assertEqual(counter.call_count,int(combined))
                    events.append('journal')
                    yield Mock()
                def drive(cycle,**kw):
                    self.assertIn('boundary',kw)
                    events.append('drive')
                    with kw['boundary']():
                        if combined:
                            if fault=='unverified_runtime':
                                counter.last_bracketed=False
                            self.assertEqual(cycle.collector.read_counters(verify=True),(100,200))
                        self.assertEqual(cycle.collector.probe_replies(),(10.,12.,14.))
                    return dict(ok=True)
                def drive_rotating(policy,_backend,collector,worker,**kw):
                    self.assertTrue(collector.require_verified_intervals)
                    self.assertEqual((kw['worker_budget'],kw['rotate_at'],kw['count']),(32,20,32))
                    self.assertIsNone(kw['resync_notice'])
                    self.assertFalse(kw['recover_worker_exit'])
                    result=drive(SimpleNamespace(collector=collector),**kw)
                    for _ in range(2):
                        with worker(list(policy.rates),(30.,30.),32):
                            self.assertEqual(events.count('source_enter'),1)
                            self.assertNotIn('source_exit',events)
                    return result
                def cycle(_client,_policy,_backend,collector,_alive):
                    return SimpleNamespace(collector=collector)
                for obj,name,kw in (
                    (runtime.native_backend,'native_preflight',{}),
                    (runtime.native_backend,'inherited_supervisor',dict(return_value=Mock())),
                    (runtime.native_backend,'lifecycle_guard',{}),
                    (runtime.native_backend,'supervised_lease',dict(return_value=nullcontext(Mock()))),
                    (runtime.native_backend,'begin_backend',dict(side_effect=backend)),
                    (runtime.native_backend,'FirewallEpoch',dict(return_value=gate)),
                    (runtime.launch_identity,'authorized_identity',dict(return_value=nullcontext((1,1,Mock())))),
                    (runtime.broker_evidence,'Reader',dict(return_value=reader)),
                    (runtime,'startup_observation',dict(return_value=nullcontext(('stamp',evidence)))),
                    (runtime.sqm,'configure_targets',{}),
                    (runtime.sqm,'configure_binding',{}),
                    (runtime.sqm,'IFACE',dict(new='fixture')),
                    (runtime.sqm,'emit',{}),
                    (runtime.os.path,'lexists',dict(return_value=False)),
                    (runtime.worker_runtime,'session',dict(return_value=nullcontext((Mock(),Mock())))),
                    (runtime.regulation_cycle,'Cycle',dict(side_effect=cycle)),
                    (runtime.session_lifecycle,'run',dict(side_effect=drive)),
                    (runtime.session_lifecycle,'run_rotating',dict(side_effect=drive_rotating)),
                    (runtime.trusted_measurements,'cli_sources',dict(side_effect=AssertionError('unexpected CLI pool')))):
                    patches.enter_context(patch.object(obj,name,**kw))
                def run():
                    return runtime.run(runtime.from_supervisor(args(),'a'*64,32),9,2,
                        stopping=lambda:False,publish=Mock(),progress=Mock(),probe_source_factory=factory,
                        counter_source_factory=counter_factory if combined else None,
                        rotate_workers=rotating,native_rotation_trial=rotating)
                if fault=='none':
                    self.assertTrue(run()['ok'])
                else:
                    with self.assertRaises(ValueError):
                        run()
                expected=['source_enter','source_exit'] if fault=='setup' else ['source_enter','journal','drive','source_exit']
                self.assertEqual(events,['counter_enter','counter_exit'] if fault=='unverified_setup' else
                    (['counter_enter']+expected+['counter_exit']) if combined else expected)
                if fault in ('setup','unverified_setup'):
                    runtime.native_backend.begin_backend.assert_not_called()
                    runtime.worker_runtime.session.assert_not_called()
                self.assertEqual(probe.call_count,0 if fault=='unverified_setup' else
                    1 if fault in ('setup','generation','counter_runtime','unverified_runtime') else 2)
                if fault not in ('setup','unverified_setup'):
                    gate.hold.assert_called_once_with('stamp')
                if fault=='generation':
                    self.assertEqual(counter.call_count,int(combined))
                runtime.trusted_measurements.cli_sources.assert_not_called()


class RenewalCancellationTests(unittest.TestCase):
    def test_wan_and_reload_refuse_stop_or_expiry_during_observation(self):
        from contextlib import nullcontext
        for mode in ('wan','reload'):
            for fault in ('stop','expiry'):
                for trigger in (1,2):
                    with self.subTest(mode=mode,fault=fault,trigger=trigger):
                        now=[0.]
                        stopped=[False]
                        count=[0]
                        gate=Mock()
                        gate.hold.side_effect=lambda *a,**k:nullcontext('new')
                        def observe(*args,**kwargs):
                            count[0]+=1
                            if count[0]==trigger:
                                if fault=='stop':
                                    stopped[0]=True
                                else:
                                    now[0]+=121.
                            return ({},{},())
                        def sleep(seconds):
                            now[0]+=seconds
                        with patch.object(runtime,'route_rebind_observation',side_effect=observe), \
                             patch.object(runtime,'reset_observation',side_effect=observe), \
                             patch.object(runtime,'archive_reset') as archive, \
                             patch.object(runtime,'restore_rebound_pair') as restore:
                            fn=runtime.settle_route_rebind if mode=='wan' else runtime.settle_reset
                            with self.assertRaises(ValueError):
                                fn(gate,'old',Mock(),Mock(),(155000,30000),
                                    stopping=lambda:stopped[0],progress=Mock(),
                                    clock=lambda:now[0],sleep=sleep)
                            archive.assert_not_called()
                            restore.assert_not_called()
                        self.assertEqual(count[0],trigger)

    def test_continuous_wan_stop_during_final_observation_is_precommit_stop(self):
        from contextlib import nullcontext
        now=[0.]
        stopped=[False]
        count=[0]
        gate=Mock()
        gate.hold.side_effect=lambda *a,**k:nullcontext('old')
        def observe(*args,**kwargs):
            count[0]+=1
            if count[0]==2:
                stopped[0]=True
            return ({},{},())
        def sleep(seconds):
            now[0]+=seconds
        with patch.object(runtime,'route_rebind_observation',side_effect=observe), \
             patch.object(runtime,'archive_reset') as archive, \
             patch.object(runtime,'restore_rebound_pair') as restore:
            with self.assertRaises(runtime.WanRenewalStopped):
                runtime.settle_route_rebind(gate,'old',Mock(),Mock(),(155000,30000),
                    stopping=lambda:stopped[0],progress=Mock(),clock=lambda:now[0],
                    sleep=sleep,continuous=True,follow_generation=True)
            archive.assert_not_called()
            restore.assert_not_called()

    def test_archive_cancellation_preserves_original_journal(self):
        for fault in ('before_archive','final_guard','none'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'recovery.json'
                journal=dict(initial=[155.,30.],allowed=[[155.,30.]])
                path.write_text(json.dumps(journal))
                backend=Mock(path=path)
                stopped=[fault=='before_archive']
                def guard():
                    if fault=='final_guard':
                        stopped[0]=True
                backend.guard.side_effect=guard
                def check():
                    if stopped[0]:
                        raise ValueError('cancelled')
                observation=(journal,{'route':'fixture'},())
                with patch.object(runtime,'sync_dir') as sync, \
                     patch.object(runtime.sqm,'atomic_json',side_effect=lambda p,row:p.write_text(json.dumps(row))), \
                     patch.object(runtime.sqm,'bounded_private_json',side_effect=lambda p,n:json.loads(p.read_text())):
                    if fault=='none':
                        runtime.archive_reset(backend,observation,lambda:observation,check=check)
                        self.assertFalse(path.exists())
                        sync.assert_called_once_with(path.parent)
                    else:
                        with self.assertRaises(ValueError):
                            runtime.archive_reset(backend,observation,lambda:observation,check=check)
                        self.assertEqual(json.loads(path.read_text()),journal)
                        sync.assert_not_called()
                self.assertEqual((path.parent/'last-reload-recovery.json').exists(),fault!='before_archive')


class PairedRuntimeTests(unittest.TestCase):
    def test_paired_mode_refuses_unbounded_mixed_or_nonrotating_selection(self):
        for count,changes in ((None,{}),(20,{}),(121,{}),(32,dict(rotate_workers=False)),
                (32,dict(native_rotation_trial=False)),(32,dict(counter_source_factory=Mock())),
                (32,dict(probe_source_factory=Mock())),(32,dict(counter_fault_fallback=True))):
            options=dict(rotate_workers=True,native_rotation_trial=True,paired_source_factory=Mock())
            options.update(changes)
            with patch.object(runtime.native_backend,'native_preflight') as preflight:
                with self.assertRaises(ValueError):
                    runtime.run(runtime.from_supervisor(args(),'a'*64,count),9,2,
                        stopping=lambda:False,publish=Mock(),progress=Mock(),**options)
                preflight.assert_not_called()
                options['paired_source_factory'].assert_not_called()

    def test_shared_pair_preparation_runtime_and_teardown(self):
        from contextlib import ExitStack,contextmanager,nullcontext
        import native_library as lib
        import native_measurement_epoch as paired
        import native_counter_source as counters
        import native_echo as echo
        local=b'\xc0\x00\x02\x0a'
        for fault in ('none','quorum','parity','scope','callback','cleanup','final_generation'):
            with self.subTest(fault=fault),ExitStack() as patches:
                events=[]
                journal=[False]
                evidence=Mock(identity='a'*64,route='b'*64,rates=(155000,30000))
                reader=Mock(source='c'*64)
                reader.collect.return_value=evidence
                reader.sources.return_value=reader.source
                reader.route.return_value=evidence.route
                gate=Mock()
                held=[]
                @contextmanager
                def hold(*a,**kw):
                    if fault=='final_generation' and 'drive' in events and not held and gate.hold.call_count>1:
                        raise runtime.native_backend.ReloadBoundary('fixture generation')
                    held.append(True)
                    try:
                        yield 'stamp'
                    finally:
                        held.pop()
                gate.hold.side_effect=hold
                owner=lib.CounterEpochOwner(Mock(),Mock(),1)
                native_reader=Mock()
                native_reader.collect.return_value=dict(schema=1,ifindex=7,
                    counters=[101,201] if fault=='parity' else [100,200])
                rounds=Mock()
                rounds.collect.return_value=(None,None,10.) if fault=='quorum' else (10.,11.,12.)
                @contextmanager
                def transport(*args):
                    events.append('socket_open')
                    try:
                        yield Mock()
                    finally:
                        events.append('socket_close')
                        if fault=='none':
                            self.assertTrue(held)
                        if fault=='cleanup':
                            raise ValueError('fixture cleanup')
                @contextmanager
                def factory(interface,targets,cli,guard):
                    with paired.measurement_epoch(owner,interface,targets,local,
                            Mock(return_value=local),cli,guard) as pair:
                        yield pair
                @contextmanager
                def backend(*args,**kwargs):
                    self.assertEqual(native_reader.collect.call_count,1)
                    self.assertEqual(rounds.collect.call_count,1)
                    journal[0]=True
                    events.append('journal')
                    yield Mock()
                    journal[0]=False
                def drive(policy,_backend,collector,worker,**kwargs):
                    self.assertTrue(journal[0])
                    self.assertTrue(collector.require_verified_intervals)
                    self.assertEqual((kwargs['count'],kwargs['rotate_at'],kwargs['worker_budget']),(32,20,32))
                    events.append('drive')
                    with kwargs['boundary']():
                        if fault=='scope':
                            reader.route.return_value='d'*64
                        elif fault=='callback':
                            rounds.collect.side_effect=OSError('fixture')
                        self.assertEqual(collector.read_counters(verify=True),(100,200))
                        self.assertEqual(collector.probe_replies(),(10.,11.,12.))
                    for _ in range(2):
                        with worker(list(policy.rates),(30.,30.),32):
                            self.assertEqual(events.count('socket_open'),1)
                            self.assertNotIn('socket_close',events)
                    return dict(ok=True)
                for obj,name,kw in (
                    (runtime.native_backend,'native_preflight',{}),
                    (runtime.native_backend,'inherited_supervisor',dict(return_value=Mock())),
                    (runtime.native_backend,'lifecycle_guard',{}),
                    (runtime.native_backend,'supervised_lease',dict(return_value=nullcontext(Mock()))),
                    (runtime.native_backend,'begin_backend',dict(side_effect=backend)),
                    (runtime.native_backend,'FirewallEpoch',dict(return_value=gate)),
                    (runtime.launch_identity,'authorized_identity',dict(return_value=nullcontext((1,1,Mock())))),
                    (runtime.broker_evidence,'Reader',dict(return_value=reader)),
                    (runtime,'startup_observation',dict(return_value=nullcontext(('stamp',evidence)))),
                    (runtime.sqm,'configure_targets',{}),(runtime.sqm,'configure_binding',{}),
                    (runtime.sqm,'IFACE',dict(new='fixture')),(runtime.sqm,'emit',{}),
                    (runtime.sqm,'run',dict(return_value='fixture')),
                    (runtime.sqm,'parse_counters',dict(return_value=(100,200))),
                    (runtime.os.path,'lexists',dict(side_effect=lambda _:journal[0])),
                    (runtime.worker_runtime,'session',dict(return_value=nullcontext((Mock(),Mock())))),
                    (runtime.session_lifecycle,'run_rotating',dict(side_effect=drive)),
                    (runtime.trusted_measurements,'cli_sources',dict(side_effect=AssertionError('unexpected CLI pool'))),
                    (counters,'CounterReader',dict(return_value=native_reader)),
                    (echo,'freebsd_echo_transport',dict(side_effect=transport)),
                    (echo,'EchoRounds',dict(return_value=rounds))):
                    patches.enter_context(patch.object(obj,name,**kw))
                def run():
                    return runtime.run(runtime.from_supervisor(args(),'a'*64,32),9,2,
                        stopping=lambda:False,publish=Mock(),progress=Mock(),
                        paired_source_factory=factory,rotate_workers=True,native_rotation_trial=True)
                if fault=='none':
                    self.assertTrue(run()['ok'])
                else:
                    with self.assertRaises(ValueError):
                        run()
                self.assertEqual(events,['socket_open','socket_close'] if fault in ('quorum','parity')
                                 else ['socket_open','journal','drive','socket_close'])
                self.assertIsNone(owner.active)
                self.assertFalse(owner.busy)
                self.assertFalse(held)
                if fault=='cleanup':
                    self.assertTrue(owner.closed)
                if fault in ('quorum','parity'):
                    runtime.native_backend.begin_backend.assert_not_called()
                    runtime.worker_runtime.session.assert_not_called()
                runtime.trusted_measurements.cli_sources.assert_not_called()
                owner.retire()

"""Offline route epoch transition; real disposable journal, no kernel mutation."""
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile
import hashlib
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,sqm
import supervised_runtime as runtime
import regulation_cycle
import session_lifecycle

INITIAL=(200000,40000)
BINDING='a'*64
NEW_ROUTE='d'*64


class WanEpochTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Virtual(tmp.name)
        self.v.backend.ops.BINDING_TOKEN=BINDING
        j=self.v.journal()
        j['binding_token']=BINDING
        sqm.atomic_json(self.v.path,j)
        self.config=runtime.Config('pppoe0',BINDING,sqm.DEFAULT_TARGETS,
                                  (None,None),(300.,60.),(20.,30.,50.),None)
        self.configured=dict(binding_token=BINDING,interface='pppoe0',
                             probe_targets=list(sqm.DEFAULT_TARGETS),
                             rates_mbps=[200.,40.],route=NEW_ROUTE,
                             config_sha256=hashlib.sha256(b'fixture').hexdigest())
        self.v.policy.close()
        self.v.route=NEW_ROUTE
        for key,value in (('config_bytes',b'fixture'),('binding_rules',('a','b')),
                          ('collect_inventory',{}),('reload_evidence',self.configured)):
            p=patch.object(sqm,key,return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.held=False
        self.gate=Mock()
        @contextmanager
        def hold(epoch,**kw):
            self.assertFalse(self.held)
            self.assertEqual(epoch,'epoch')
            self.held=True
            try:
                yield epoch
            finally:
                self.held=False
        self.gate.hold.side_effect=hold

    def sleep(self,seconds):
        self.assertFalse(self.held)
        self.v.now+=seconds

    def settle(self,stopping=lambda:False):
        return runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,
            self.config,INITIAL,stopping=stopping,progress=lambda:None,
            clock=lambda:self.v.now,sleep=self.sleep)

    def continuous_settle(self,*,stopping=lambda:False,sleep=None):
        # Model real reload_evidence: the fresh route is part of the proof,
        # not a persistent configuration value.
        sqm.reload_evidence.side_effect=lambda data,live,binding,route,**kw:dict(
            self.configured,route=route)
        return runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,
            self.config,INITIAL,stopping=stopping,progress=lambda:None,
            clock=lambda:self.v.now,sleep=sleep or self.sleep,continuous=True)

    def follow_generation(self,stopping=lambda:False,sleep=None):
        sqm.reload_evidence.side_effect=lambda data,live,binding,route,**kw:dict(
            self.configured,route=route)
        return runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,
            self.config,INITIAL,stopping=stopping,progress=lambda:None,
            clock=lambda:self.v.now,sleep=sleep or self.sleep,continuous=True,
            follow_generation=True)

    def generation_gate(self,generation):
        @contextmanager
        def hold(expected=None,**kw):
            self.assertIsNone(expected)
            self.assertFalse(self.held)
            self.held=True
            try:
                yield generation()
            finally:
                self.held=False
        self.gate.hold.side_effect=hold

    def test_concurrent_generation_change_restarts_quiet_proof(self):
        old=self.adapted()
        self.generation_gate(lambda:'second' if self.v.now>=4. else 'first')
        def sleep(seconds):
            self.assertEqual(self.v.journal(),old)
            self.assertEqual(self.v.writes,[])
            self.sleep(seconds)
        self.assertEqual(self.follow_generation(sleep=sleep),('second',NEW_ROUTE))
        self.assertGreaterEqual(self.v.now,30.)
        self.assertEqual(self.v.writes,[(0,200.),(1,40.)])
        self.assertFalse(self.v.path.exists())

    def test_concurrent_configured_reset_and_new_route_archives_without_writes(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        self.assertEqual(self.follow_generation(),('new',NEW_ROUTE))
        self.assertGreaterEqual(self.v.now,15.)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())
        archive=sqm.bounded_private_json(self.v.path.parent/'last-wan-recovery.json',131072)
        self.assertEqual(archive['journal'],old)
        self.assertEqual(archive['evidence']['rates_mbps'],[200.,40.])
        self.assertEqual(archive['evidence']['route'],NEW_ROUTE)

    def test_reset_first_accepts_fresh_route_after_temporary_outage(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        sqm.reload_evidence.side_effect=lambda data,live,binding,route,**kw:dict(
            self.configured,route=route)
        online=self.v.reader.verify_online
        def temporary(route):
            if self.v.now<4.:
                raise sqm.WANInterrupted('fixture','probe_quorum_lost')
            online(route)
        self.v.reader.verify_online=temporary
        self.assertEqual(runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
            stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,
            sleep=self.sleep,follow_route=True),('new',NEW_ROUTE,INITIAL))
        self.assertGreaterEqual(self.v.now,19.)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])
        archive=sqm.bounded_private_json(self.v.path.parent/'last-reload-recovery.json',131072)
        self.assertEqual(archive['journal'],old)
        self.assertEqual(archive['evidence']['route'],NEW_ROUTE)

    def test_continuous_reset_waits_past_midnight_deadline_without_writes(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:str(int(min(self.v.now,135)//10)))
        progress=Mock()
        def sleep(seconds):
            self.assertEqual(self.v.journal(),old)
            self.assertFalse(self.v.writes)
            self.sleep(seconds)
        self.assertEqual(runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
            stopping=lambda:False,progress=progress,clock=lambda:self.v.now,sleep=sleep,
            follow_route=True,continuous=True),('13',NEW_ROUTE,INITIAL))
        self.assertGreaterEqual(self.v.now,145.)
        self.assertGreater(progress.call_count,120)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_xml_digest_changes_trigger_fresh_quiet_interval_even_after_archive(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        calls=[]
        def evidence(*args,**kwargs):
            calls.append(self.v.now)
            self.assertEqual(self.v.journal(),old)
            return dict(self.configured,config_sha256=('0' if len(calls)<4 else '1')*64)
        sqm.reload_evidence.side_effect=evidence
        self.assertEqual(runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
            stopping=lambda:False,progress=Mock(),clock=lambda:self.v.now,sleep=self.sleep,
            follow_route=True,continuous=True),('new',NEW_ROUTE,INITIAL))
        self.assertEqual(len(calls),8)
        self.assertGreaterEqual(self.v.now,30.)
        self.assertFalse(self.v.path.exists())
        self.assertFalse(self.v.writes)
        archive=sqm.bounded_private_json(self.v.path.parent/'last-reload-recovery.json',131072)
        self.assertEqual(archive['evidence']['config_sha256'],'1'*64)

    def test_route_changes_at_final_read_restart_quiet_proof(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        original=runtime.route_rebind_observation
        calls=[]
        def observation(*args,**kwargs):
            calls.append(self.v.now)
            if len(calls)==4:
                self.v.route='e'*64
            self.assertEqual(self.v.journal(),old)
            return original(*args,**kwargs)
        sqm.reload_evidence.side_effect=lambda data,live,binding,route,**kw:dict(self.configured,route=route)
        with patch.object(runtime,'route_rebind_observation',side_effect=observation):
            self.assertEqual(runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:False,progress=Mock(),clock=lambda:self.v.now,sleep=self.sleep,
                follow_route=True,continuous=True),('new','e'*64,INITIAL))
        self.assertEqual(len(calls),8)
        self.assertGreaterEqual(self.v.now,30.)
        self.assertFalse(self.v.writes)

    def test_continuous_reset_waits_for_config_lock_and_quorum(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        original=self.v.reader.verify_online
        def temporary(route):
            if self.v.now<70.:
                raise runtime.IdentitySourceError('config_read:config_lock_busy')
            if self.v.now<170.:
                raise sqm.WANInterrupted('fixture','probe_quorum_lost')
            original(route)
        self.v.reader.verify_online=temporary
        self.assertEqual(runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
            stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,sleep=self.sleep,
            follow_route=True,continuous=True),('new',NEW_ROUTE,INITIAL))
        self.assertGreaterEqual(self.v.now,185.)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())
        self.assertEqual(sqm.bounded_private_json(self.v.path.parent/'last-reload-recovery.json',131072)['journal'],old)

    def test_continuous_reset_stop_retains_unreconciled_receipt(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:str(int(self.v.now//10)))
        with self.assertRaisesRegex(ValueError,'stopped with unreconciled receipt'):
            runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:self.v.now>=180.,progress=lambda:None,clock=lambda:self.v.now,
                sleep=self.sleep,follow_route=True,continuous=True)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_continuous_reset_does_not_retry_archive_mutation_failure(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        self.generation_gate(lambda:'new')
        with patch.object(runtime,'archive_reset',side_effect=ValueError('Vendor reload lock busy')) as archive:
            with self.assertRaisesRegex(ValueError,'Vendor reload lock busy'):
                runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                    stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,
                    sleep=self.sleep,follow_route=True,continuous=True)
        archive.assert_called_once()
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_continuous_reset_retries_entry_contention_but_not_unsafe_lock(self):
        old=self.adapted()
        self.v.live=(self.v.live[0],(200.,40.),self.v.live[2])
        @contextmanager
        def hold(**kw):
            if self.v.now<130.:
                raise ValueError('Vendor reload lock busy')
            raise ValueError('Unsafe vendor reload lock')
            yield
        self.gate.hold.side_effect=hold
        with self.assertRaisesRegex(ValueError,'Unsafe vendor reload lock'):
            runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,
                sleep=self.sleep,follow_route=True,continuous=True)
        self.assertGreaterEqual(self.v.now,130.)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_reset_first_never_calls_adapted_pair_a_reset(self):
        old=self.adapted()
        self.generation_gate(lambda:'new')
        with self.assertRaisesRegex(ValueError,'configured pair not restored'):
            runtime.settle_reset(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,
                sleep=self.sleep,follow_route=True)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_configured_reset_requires_changed_generation_and_full_pair(self):
        for generation,pair in (('epoch',(200.,40.)),('new',(200.,39.))):
            with self.subTest(generation=generation,pair=pair):
                old=self.adapted()
                self.v.live=(self.v.live[0],pair,self.v.live[2])
                self.generation_gate(lambda:generation)
                with self.assertRaisesRegex(ValueError,'WAN rebind evidence mismatch'):
                    self.follow_generation()
                self.assertEqual(self.v.journal(),old)
                self.assertEqual(self.v.writes,[])

    def test_generation_churn_is_bounded_and_preserves_receipt(self):
        old=self.adapted()
        self.generation_gate(lambda:str(int(self.v.now//15)))
        with self.assertRaisesRegex(ValueError,'Excessive firewall generations'):
            self.follow_generation()
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_changed_pair_on_new_generation_is_not_adopted(self):
        old=self.adapted()
        self.generation_gate(lambda:'second' if self.v.now>=4. else 'first')
        def sleep(seconds):
            self.sleep(seconds)
            self.v.live=(self.v.live[0],(207.,39.),self.v.live[2])
        with self.assertRaisesRegex(ValueError,'WAN rebind evidence mismatch'):
            self.follow_generation(sleep=sleep)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_stop_during_concurrent_generation_wait_retains_receipt(self):
        old=self.adapted()
        self.generation_gate(lambda:'second' if self.v.now>=2. else 'first')
        with self.assertRaises(runtime.WanRenewalStopped):
            self.follow_generation(stopping=lambda:self.v.now>=3.)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_continuous_wan_churn_waits_until_stable_even_if_original_ip_returns(self):
        old=self.v.journal()
        old_route=old['route']
        calls=[]
        original=self.v.reader.verify_online
        def online(route):
            calls.append(route)
            if len(calls)<=80:
                raise sqm.WANInterrupted('fixture','probe_quorum_lost')
            original(route)
        self.v.reader.verify_online=online
        started=[None]
        def sleep(seconds):
            self.assertEqual(self.v.journal(),old)
            self.assertEqual(self.v.writes,[])
            self.sleep(seconds)
            if len(calls)>80:
                if started[0] is None:
                    started[0]=self.v.now
                elapsed=self.v.now-started[0]
                self.v.route='e'*64 if elapsed<18 else old_route
        self.assertEqual(self.continuous_settle(sleep=sleep),old_route)
        self.assertGreater(self.v.now,120.)
        self.assertFalse(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_continuous_wan_renewal_stops_before_mutation_and_can_restore_locally(self):
        old=self.adapted()
        sqm.reload_evidence.side_effect=lambda data,live,binding,route,**kw:dict(
            self.configured,route=route)
        with self.assertRaises(runtime.WanRenewalStopped):
            self.continuous_settle(stopping=lambda:self.v.now>=3.)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])
        # Native fixture is explicitly bound; old worker and policy closed.
        with patch.object(sqm,'BINDING',{'fixture':True}):
            with self.gate.hold('epoch'):
                session_lifecycle.restore_clean(self.v.backend,INITIAL,
                    local_stop=True,closed_epoch=True)
        self.assertEqual(self.v.writes,[(0,200.),(1,40.)])
        self.assertFalse(self.v.path.exists())

    def test_continuous_renewal_does_not_retry_config_or_shaper_drift(self):
        self.adapted()
        def sleep(seconds):
            self.sleep(seconds)
            self.configured['config_sha256']='f'*64
        with self.assertRaisesRegex(ValueError,'evidence changed during quiet interval'):
            self.continuous_settle(sleep=sleep)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_original_pair_is_archived_after_quiet_new_route_without_writes(self):
        old=self.v.journal()
        self.assertEqual(self.settle(),NEW_ROUTE)
        self.assertGreaterEqual(self.v.now,15.)
        self.assertFalse(self.v.path.exists())
        archive=sqm.bounded_private_json(self.v.path.parent/'last-wan-recovery.json',131072)
        self.assertEqual(archive['journal'],old)
        self.assertEqual(archive['evidence']['route'],NEW_ROUTE)
        self.assertTrue(archive['automatic'])
        self.assertEqual(self.v.writes,[])

    def test_refuses_open_policy_unverified_rate_pending_or_changed_source(self):
        p=self.v.policy
        for field,value in (('closed',False),('rates',(205000,40000)),
                            ('pending',object())):
            old=getattr(p,field)
            setattr(p,field,value)
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.settle()
            setattr(p,field,old)
        self.v.source='e'*64
        with self.assertRaises(ValueError):
            self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def adapted(self,rates=(205000,39000)):
        self.v.policy.rates=rates
        self.v.live=(self.v.live[0],tuple(v/1000 for v in rates),self.v.live[2])
        row=self.v.journal()
        row['allowed']=[list(self.v.live[1])]
        sqm.atomic_json(self.v.path,row)
        patcher=patch.object(sqm,'BINDING_TOKEN',BINDING)
        patcher.start()
        self.addCleanup(patcher.stop)
        return row

    def test_adapted_pair_restores_original_under_new_route_receipt(self):
        old=self.adapted()
        write=self.v.write
        receipts=[]
        def checked_write(live,i,rate):
            self.assertTrue(self.held)
            row=self.v.journal()
            self.assertEqual(row['route'],NEW_ROUTE)
            self.assertEqual(row['initial'],[200.,40.])
            self.assertIn(list(live[1]),row['allowed'])
            receipts.append(row)
            return write(live,i,rate)
        self.v.write=checked_write
        self.assertEqual(self.settle(),NEW_ROUTE)
        self.assertEqual(self.v.writes,[(0,200.),(1,40.)])
        self.assertEqual(len(receipts),2)
        self.assertEqual(self.v.live[1],(200.,40.))
        self.assertFalse(self.v.path.exists())
        archive=sqm.bounded_private_json(self.v.path.parent/'last-wan-adapted-recovery.json',131072)
        self.assertEqual(archive['journal'],old)

    def test_replacement_failure_preserves_old_receipt(self):
        old=self.adapted()
        atomic=sqm.atomic_json
        def fail(path,row):
            if Path(path)==self.v.path:
                raise OSError('fixture replacement failed')
            atomic(path,row)
        with patch.object(sqm,'atomic_json',side_effect=fail):
            with self.assertRaises(OSError):
                self.settle()
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(self.v.writes,[])

    def test_interrupted_restore_retains_new_route_receipt(self):
        self.adapted()
        original=self.v.write
        def fail_second(live,i,rate):
            if i==1:
                raise OSError('fixture write interrupted')
            return original(live,i,rate)
        self.v.write=fail_second
        with self.assertRaises(OSError):
            self.settle()
        row=self.v.journal()
        self.assertEqual(row['route'],NEW_ROUTE)
        self.assertEqual(row['initial'],[200.,40.])
        self.assertEqual(row['allowed'],[[200.,39.],[200.,40.]])
        self.assertEqual(self.v.writes,[(0,200.)])
        # Original recovery routine can still complete on the new route.
        self.v.write=original
        self.assertEqual(self.v.restore(self.v.path),(200.,40.))
        self.assertFalse(self.v.path.exists())

    def test_config_drift_after_first_restore_write_blocks_second(self):
        self.adapted()
        original=self.v.write
        def change(live,i,rate):
            result=original(live,i,rate)
            sqm.config_bytes.return_value=b'changed fixture'
            return result
        self.v.write=change
        with self.assertRaisesRegex(ValueError,'WAN adapted recovery source or route changed'):
            self.settle()
        self.assertEqual(self.v.writes,[(0,200.)])
        row=self.v.journal()
        self.assertEqual(row['route'],NEW_ROUTE)
        self.assertEqual(row['initial'],[200.,40.])
        self.assertIn(list(self.v.live[1]),row['allowed'])

    def test_changed_route_after_atomic_replacement_never_writes(self):
        self.adapted()
        atomic=sqm.atomic_json
        def drift(path,row):
            atomic(path,row)
            if Path(path)==self.v.path:
                self.v.route='e'*64
        with patch.object(sqm,'atomic_json',side_effect=drift):
            with self.assertRaises(ValueError):
                self.settle()
        self.assertEqual(self.v.journal()['route'],NEW_ROUTE)
        self.assertEqual(self.v.journal()['initial'],[200.,40.])
        self.assertEqual(self.v.journal()['allowed'],[[205.,39.]])
        self.assertEqual(self.v.writes,[])

    def test_unresolved_or_externally_changed_pair_never_rebinds(self):
        self.adapted()
        row=self.v.journal()
        row['allowed'].append([200.,40.])
        sqm.atomic_json(self.v.path,row)
        with self.assertRaises(ValueError):
            self.settle()
        self.assertEqual(self.v.journal(),row)
        self.assertEqual(self.v.writes,[])

    def test_refuses_changed_native_configuration_or_pending_gain(self):
        self.configured['rates_mbps']=[199.,40.]
        with self.assertRaises(ValueError):
            self.settle()
        self.configured['rates_mbps']=[200.,40.]
        self.v.backend.gain.probe=object()
        with self.assertRaises(ValueError):
            self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_refuses_route_drift_or_stop_during_quiet_interval(self):
        def change(seconds):
            self.sleep(seconds)
            self.v.route='e'*64
        with self.assertRaises(ValueError):
            runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,sleep=change)
        self.v.route=NEW_ROUTE
        start=self.v.now
        with self.assertRaises(ValueError):
            self.settle(stopping=lambda:self.v.now>start)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_typed_missing_quorum_retries_only_before_first_proof(self):
        original=self.v.reader.verify_online
        calls=[]
        def online(route):
            calls.append(route)
            if len(calls)<=3:
                raise sqm.WANInterrupted('fixture','probe_quorum_lost')
            original(route)
        self.v.reader.verify_online=online
        self.assertEqual(self.settle(),NEW_ROUTE)
        self.assertGreaterEqual(self.v.now,21.)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_unknown_native_error_never_retries(self):
        self.v.reader.verify_online=Mock(side_effect=sqm.WANInterrupted('fixture','route_check_failed'))
        with self.assertRaises(sqm.WANInterrupted):
            self.settle()
        self.v.reader.verify_online.assert_called_once()
        self.assertEqual(self.v.now,0.)
        self.assertTrue(self.v.path.exists())

    def test_quorum_unavailable_is_bounded(self):
        self.v.reader.verify_online=Mock(side_effect=sqm.WANInterrupted('fixture','probe_quorum_lost'))
        with self.assertRaisesRegex(ValueError,'WAN rebind interrupted or expired'):
            self.settle()
        self.assertLessEqual(self.v.reader.verify_online.call_count,60)
        self.assertLessEqual(self.v.now,120.)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_read_recovery_refuses_replaced_inode_and_oversized_file(self):
        original=self.v.path.read_bytes()
        with patch.object(sqm.os.path,'samestat',return_value=False):
            with self.assertRaisesRegex(ValueError,'changed during read'):
                self.v.journal()
        self.assertEqual(self.v.path.read_bytes(),original)
        self.v.path.write_bytes(b'x'*65537)
        with self.assertRaisesRegex(ValueError,'Oversized recovery journal'):
            self.v.journal()

    def test_archive_failure_retains_active_receipt(self):
        with patch.object(sqm,'atomic_json',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_drift_after_durable_archive_keeps_active_receipt(self):
        old=self.v.journal()
        first=runtime.route_rebind_observation(self.v.backend,self.config,INITIAL)
        reads=Mock(side_effect=[first,ValueError('fixture changed after archive')])
        with self.assertRaises(ValueError):
            runtime.archive_reset(self.v.backend,first,reads,wan=True)
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(sqm.bounded_private_json(
            self.v.path.parent/'last-wan-recovery.json',131072)['journal'],old)
        self.assertEqual(self.v.writes,[])

    def test_unrecognized_existing_archive_is_never_overwritten(self):
        archive=self.v.path.parent/'last-wan-recovery.json'
        sqm.atomic_json(archive,{'unknown':True})
        before=archive.read_bytes()
        with self.assertRaises(ValueError):
            self.settle()
        self.assertEqual(archive.read_bytes(),before)
        self.assertTrue(self.v.path.exists())


class RouteBoundaryTests(unittest.TestCase):
    def test_pre_dispatch_change_reaps_worker_and_preserves_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            clients=[]
            @contextmanager
            def worker(rates,holds,budget):
                client=LocalClient(rates,holds)
                clients.append(client)
                try:
                    yield client,lambda:None
                finally:
                    client.close()
            def wait():
                v.advance((.5,.5))
                v.route=NEW_ROUTE
            with self.assertRaises(regulation_cycle.RouteRebindBoundary):
                session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
                    count=4,stopping=lambda:False,wait=wait,publish=lambda _:None,
                    progress=lambda:None)
            self.assertTrue(v.policy.closed)
            self.assertTrue(all(c.closed for c in clients))
            self.assertEqual(clients[0].sequence,0)
            self.assertEqual(v.writes,[])
            self.assertTrue(v.path.exists())

    def test_new_route_after_wan_pause_leaves_old_epoch_without_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            clients=[]
            @contextmanager
            def worker(rates,holds,budget):
                client=LocalClient(rates,holds)
                clients.append(client)
                try:
                    yield client,lambda:None
                finally:
                    client.close()
            lost=[False]
            def route():
                if lost[0]:
                    raise sqm.RouteUnavailable('fixture','wan_no_ipv4')
                return v.route
            v.reader.route=route
            def wait():
                v.advance((.5,.5))
                lost[0]=True
            def wan_wait(seconds):
                self.assertTrue(clients[0].closed)
                v.now+=seconds
                lost[0]=False
                v.route=NEW_ROUTE
            with self.assertRaises(regulation_cycle.RouteRebindBoundary):
                session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
                    count=4,stopping=lambda:False,wait=wait,publish=lambda _:None,
                    progress=lambda:None,wan_wait=wan_wait,resync_notice=lambda *_:None)
            self.assertEqual(len(clients),1)
            self.assertTrue(v.policy.closed)
            self.assertEqual(v.writes,[])
            self.assertTrue(v.path.exists())

    def test_route_change_after_dispatch_is_not_rebind_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            client=LocalClient()
            cycle=v.cycle(client,lambda:None)
            cycle.start()
            original=client.exchange
            def exchange(row):
                v.route=NEW_ROUTE
                # Simulate a route failure outside the trusted acquisition.
                v.collector.state(v.policy.rates)
                return original(row)
            client.exchange=exchange
            v.advance((.5,.5))
            with self.assertRaises(ValueError) as exc:
                cycle.step()
            self.assertNotIsInstance(exc.exception,regulation_cycle.RouteRebindBoundary)
            self.assertTrue(v.path.exists())
            self.assertEqual(v.writes,[])

"""Vendor-lock and configured-reset boundary tests; no live shaper operations."""
from contextlib import contextmanager, nullcontext
import fcntl
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
sys.path.insert(0,str(ROOT/'scripts'))
import adaptive_sqm as sqm
import native_backend as native
import supervised_runtime as runtime
from test_setup import config,live


class VendorLeaseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'rules.debug'
        self.path.write_bytes(b'original')
        self.path.chmod(0o600)
        self.now=0.
        self.gate=native.FirewallEpoch(self.path,uid=os.geteuid(),
            clock=lambda:self.now,sleep=lambda t:setattr(self,'now',self.now+t))

    def test_shared_lease_excludes_exclusive_writer_without_modification(self):
        with self.gate.hold() as first:
            with self.path.open('rb') as other:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.assertEqual(self.path.read_bytes(),b'original')
        with self.gate.hold(first):
            pass
        self.path.write_bytes(b'changed generation')
        with self.assertRaises(native.ReloadBoundary):
            with self.gate.hold(first):
                self.fail('old generation entered')

    def test_vendor_chmod_before_exclusive_flock_is_not_content_drift(self):
        # Reproduce FileObject's chmod-before-flock ordering. A real ctime
        # change must not fault on release, but remains a boundary on reentry.
        with self.gate.hold() as first:
            before=self.path.stat()
            self.path.chmod(0o600)
            after=self.path.stat()
            self.assertEqual((before.st_mtime_ns,before.st_size),
                             (after.st_mtime_ns,after.st_size))
            with self.path.open('rb') as other:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # Simulate the pending vendor reload completing under its own lease.
        with self.path.open('r+b') as other:
            fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
            other.write(b'new rules, new generation')
            other.flush()
        with self.assertRaises(native.ReloadBoundary):
            with self.gate.hold(first):
                self.fail('stale stamp accepted')

    def test_ctime_only_drift_at_exit_requires_next_boundary(self):
        with self.gate.hold() as original:
            pass
        changed=original[:-1]+(original[-1]+1,)
        with patch.object(self.gate,'generation',side_effect=[original,original,changed]):
            with self.gate.hold(original):
                pass
        with patch.object(self.gate,'generation',return_value=changed):
            with self.assertRaises(native.ReloadBoundary):
                with self.gate.hold(original):
                    self.fail('ctime boundary skipped on reentry')

    def test_content_drift_under_shared_lease_remains_fatal(self):
        with self.assertRaisesRegex(ValueError,'changed under shared lock'):
            with self.gate.hold():
                self.path.write_bytes(b'changed content')
        # Same length with changed mtime also fails.
        with self.assertRaisesRegex(ValueError,'changed under shared lock'):
            with self.gate.hold():
                st=self.path.stat()
                os.utime(self.path,ns=(st.st_atime_ns,st.st_mtime_ns+1000000000))

    def test_unsafe_metadata_and_replacement_under_shared_lease_still_fail(self):
        with self.assertRaisesRegex(ValueError,'Unsafe vendor reload lock'):
            with self.gate.hold():
                self.path.chmod(0o644)
        self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError,'Unsafe vendor reload lock'):
            with self.gate.hold():
                self.path.rename(self.path.with_name('old'))
                self.path.write_bytes(b'new')
                self.path.chmod(0o600)

    def test_exclusive_reload_contention_is_bounded(self):
        with self.path.open('rb') as other:
            fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,'busy'):
                with self.gate.hold():
                    self.fail('exclusive lock bypassed')
        self.assertGreaterEqual(self.now,8.)

    def test_replaced_inode_and_symlink_refused(self):
        with self.gate.hold():
            pass
        self.path.rename(self.path.with_name('original'))
        self.path.write_bytes(b'new')
        self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError,'replaced'):
            with self.gate.hold():
                self.fail('new inode adopted')
        self.path.unlink()
        self.path.symlink_to(self.path.with_name('original'))
        with self.assertRaises(OSError):
            with self.gate.hold():
                self.fail('symlink followed')


class ResetTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.data=config()
        self.inventory=live()
        plan=sqm.setup_plan(sqm.persistent_shaper(self.data),self.inventory)
        self.binding=sqm.binding_from_plan(plan)
        self.token=sqm.binding_token(self.binding)
        self.cfg=runtime.Config('igc0',self.token,tuple(sqm.TARGETS),
                                (None,None),(None,None),(20.,30.,50.),None)
        self.snapshot=((10000,10001),(200.,41.),(('a',),('b',)))
        self.journal=dict(schema=1,route='route',binding_token=self.token,
             identity=sqm.normalized((self.snapshot[0],self.snapshot[2])),
             initial=[200.,41.],allowed=[[205.,41.]],probe_targets=list(sqm.TARGETS))
        self.initial=(200000,41000)
        self.backend=Mock(path=self.state/'recovery.json',prepared=None)
        self.backend.policy=Mock(pending=None,rates=(205000,41000),route='route')
        self.backend.gain.probe=None
        self.backend.snapshot.return_value=self.snapshot
        self.backend.journal.return_value=self.journal
        self.backend.reader.collect.return_value=SimpleNamespace(rates=(200000,41000))
        self.backend.reader.sources.return_value='source'
        self.backend.reader.source='source'
        self.backend.reader.route.return_value='route'
        self.backend.ops.read_recovery.return_value=self.journal
        sqm.atomic_json(self.backend.path,self.journal)
        for name,value in (('BINDING',self.binding),('config_bytes',Mock(return_value=self.data)),
                           ('collect_inventory',Mock(return_value=self.inventory))):
            p=patch.object(sqm,name,value)
            p.start()
            self.addCleanup(p.stop)

    def observation(self):
        return runtime.reset_observation(self.backend,self.cfg,self.initial)

    def test_unchanged_generation_classifies_without_writes(self):
        p=self.backend.policy
        p.closed=False
        p.rates=(205000,41000)
        self.backend.evidence.return_value=SimpleNamespace(rates=p.rates,route=p.route)
        runtime.verify_unchanged_generation(self.backend)
        p.verify.assert_called_once()
        for change in (dict(rates=self.initial,route=p.route),
                       dict(rates=p.rates,route='changed')):
            self.backend.evidence.return_value=SimpleNamespace(**change)
            with self.assertRaises(native.ReloadBoundary):
                runtime.verify_unchanged_generation(self.backend)
        self.backend.evidence.reset_mock()
        self.backend.gain.probe=object()
        with self.assertRaises(native.ReloadBoundary):
            runtime.verify_unchanged_generation(self.backend)
        self.backend.evidence.assert_not_called()
        self.backend.prepare.assert_not_called()
        self.assertTrue(self.backend.path.exists())

    def test_simultaneous_wan_hint_is_not_write_evidence(self):
        from virtual_regulation_fixture import Virtual
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            v.route='d'*64
            before=v.journal()
            with self.assertRaises(runtime.regulation_cycle.RouteRebindBoundary):
                runtime.verify_unchanged_generation(v.backend,allow_wan_boundary=True)
            self.assertEqual(v.journal(),before)
            self.assertEqual(v.writes,[])
            v.reader.verify_online=Mock(side_effect=sqm.WANInterrupted('fixture','probe_quorum_lost'))
            with self.assertRaises(runtime.regulation_cycle.RouteRebindBoundary):
                runtime.verify_unchanged_generation(v.backend,allow_wan_boundary=True)
            v.reader.verify_online=Mock(side_effect=sqm.WANInterrupted('fixture','route_check_failed'))
            with self.assertRaises(sqm.WANInterrupted):
                runtime.verify_unchanged_generation(v.backend,allow_wan_boundary=True)
            v.reader.verify_online=Mock()
            v.live=(v.live[0],(207.,40.),v.live[2])
            with self.assertRaises(native.ReloadBoundary):
                runtime.verify_unchanged_generation(v.backend,allow_wan_boundary=True)
            self.assertEqual(v.journal(),before)
            self.assertEqual(v.writes,[])

    def test_only_exact_configured_rates_can_be_adopted(self):
        obs=self.observation()
        self.assertEqual(obs[1]['rates_mbps'],[200.,41.])
        self.backend.reader.collect.return_value.rates=(199000,41000)
        with self.assertRaisesRegex(ValueError,'configured pair'):
            self.observation()

    def test_pending_or_foreign_source_never_retires(self):
        self.backend.prepared=object()
        with self.assertRaisesRegex(ValueError,'unresolved'):
            self.observation()
        self.backend.prepared=None
        self.journal['unconfirmed_increase']={}
        with self.assertRaisesRegex(ValueError,'not settled'):
            self.observation()
        self.journal.pop('unconfirmed_increase')
        self.backend.reader.sources.return_value='foreign'
        with self.assertRaisesRegex(ValueError,'source changed'):
            self.observation()
        self.assertTrue(self.backend.path.exists())

    def test_archive_before_remove_no_write_and_bounded_file(self):
        obs=self.observation()
        with patch.object(sqm,'write_rate') as write:
            runtime.archive_reset(self.backend,obs,lambda:obs)
            write.assert_not_called()
        self.assertFalse(self.backend.path.exists())
        archived=sqm.bounded_private_json(self.state/'last-reload-recovery.json',131072)
        self.assertEqual(archived['journal'],self.journal)
        self.assertTrue(archived['automatic'])
        sqm.atomic_json(self.backend.path,self.journal)
        runtime.archive_reset(self.backend,obs,lambda:obs)
        self.assertEqual(list(self.state.iterdir()),[self.state/'last-reload-recovery.json'])

    def test_archive_failure_or_late_change_preserves_active_receipt(self):
        obs=self.observation()
        with patch.object(sqm,'atomic_json',side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                runtime.archive_reset(self.backend,obs,lambda:obs)
        self.assertTrue(self.backend.path.exists())
        with self.assertRaisesRegex(ValueError,'after archive'):
            runtime.archive_reset(self.backend,obs,Mock(side_effect=[obs,None]))
        self.assertTrue(self.backend.path.exists())

    def test_wan_interrupt_after_reload_archive_preserves_receipt(self):
        obs=self.observation()
        before=self.backend.path.read_bytes()
        read=Mock(side_effect=[obs,sqm.WANInterrupted('fixture','route_check_failed')])
        with patch.object(sqm,'write_rate') as write,self.assertRaises(sqm.WANInterrupted):
            runtime.archive_reset(self.backend,obs,read)
        write.assert_not_called()
        self.assertEqual(read.call_count,2)
        self.assertEqual(self.backend.path.read_bytes(),before)
        self.assertTrue((self.state/'last-reload-recovery.json').exists())

    def test_foreign_archive_not_overwritten(self):
        obs=self.observation()
        path=self.state/'last-reload-recovery.json'
        sqm.atomic_json(path,{'foreign':True})
        with self.assertRaisesRegex(ValueError,'Unrecognized'):
            runtime.archive_reset(self.backend,obs,lambda:obs)
        self.assertTrue(self.backend.path.exists())
        self.assertEqual(sqm.bounded_private_json(path,4096),{'foreign':True})

    def test_quiet_period_restarts_on_new_generation_and_releases_lock(self):
        now=[0.]
        held=[False]
        stamps=iter(['new','newer','newer','newer'])
        @contextmanager
        def hold(**kwargs):
            held[0]=True
            try:
                yield next(stamps)
            finally:
                held[0]=False
        def sleep(t):
            self.assertFalse(held[0])
            now[0]+=t
        def archive(*args):
            self.assertTrue(held[0])
        with patch.object(runtime,'archive_reset',side_effect=archive) as save:
            stamp,rates=runtime.settle_reset(SimpleNamespace(hold=hold),'old',
                self.backend,self.cfg,self.initial,stopping=lambda:False,
                progress=Mock(),clock=lambda:now[0],sleep=sleep)
        self.assertEqual(stamp,'newer')
        self.assertEqual(rates,self.initial)
        self.assertGreaterEqual(now[0],30.)
        save.assert_called_once()

    def test_missing_generation_change_blocks_automatic_retirement(self):
        @contextmanager
        def hold(**kwargs):
            yield 'old'
        with patch.object(runtime,'archive_reset') as archive:
            with self.assertRaisesRegex(ValueError,'Missing vendor'):
                runtime.settle_reset(SimpleNamespace(hold=hold),'old',self.backend,
                    self.cfg,self.initial,stopping=lambda:False,progress=Mock())
        archive.assert_not_called()


class RuntimeRestartTests(unittest.TestCase):
    def exercise(self,wrong=False,initial_mismatch=False,learned_pair=False):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state=Path(tmp.name)
        cfg=runtime.Config('igc0','a'*64,tuple(sqm.DEFAULT_TARGETS),
                           (None,None),(None,None),(20.,30.,50.),None)
        first=SimpleNamespace(identity='b'*64,route='c'*64,rates=(205000 if initial_mismatch else 200000,41000))
        second=SimpleNamespace(identity=first.identity,route=first.route,
                               rates=(199000 if wrong else 200000,41000))
        reader=Mock(source='a'*64)
        reader.collect.side_effect=[first,second]
        gate=Mock()
        gate.hold.side_effect=lambda expected=None,**kw:nullcontext(
            'first' if expected is None else expected)
        policies=[]
        def begin(policy,*args,**kwargs):
            policies.append(policy)
            return nullcontext(Mock(policy=policy))
        rows=[]
        rebase=Mock()
        def identity_check():
            return 'd'*64
        identity_check.observation=nullcontext
        identity_check.persistent=lambda: {'pipes':[]}

        def rotating(*args,**kw):
            self.assertIs(kw['observation'],identity_check.observation)
            kw['publish'](dict(sequence=1,observed_rates_kbit=list(policies[-1].rates),
                verified_rates_kbit=list(policies[-1].rates),committed=False,gain_confirmed=False))
            if len(policies)==1:
                if learned_pair:
                    current=policies[-1].rates
                    next_pair=(210000,current[1])
                    policies[-1].rates=next_pair
                    kw['publish'](dict(observed_rates_kbit=list(current),verified_rates_kbit=list(next_pair),
                        committed=True,gain_confirmed=False))
                    kw['publish'](dict(observed_rates_kbit=list(next_pair),verified_rates_kbit=list(next_pair),
                        committed=False,gain_confirmed=True))
                raise native.ReloadBoundary('fixture generation')
            if learned_pair:
                self.assertEqual(kw['resume_target'](),(210000,41000))
            return {'ok':True}
        with patch.object(runtime,'STATE',state), \
                patch.object(runtime.native_backend,'native_preflight'), \
                patch.object(runtime.native_backend,'inherited_supervisor',return_value=Mock()), \
                patch.object(runtime.native_backend,'lifecycle_guard'), \
                patch.object(runtime.native_backend,'supervised_lease',
                             return_value=nullcontext(Mock())) as lease, \
                patch.object(runtime.native_backend,'FirewallEpoch',return_value=gate), \
                patch.object(runtime.native_backend,'begin_backend',side_effect=begin), \
                patch.object(runtime.launch_identity,'authorized_identity',
                             return_value=nullcontext((1998,1998,identity_check))), \
                patch.object(runtime.broker_evidence,'Reader',return_value=reader), \
                patch.object(runtime.trusted_measurements,'Collector',return_value=Mock()), \
                patch.object(runtime.sqm,'configure_targets'), \
                patch.object(runtime.sqm,'configure_binding'), \
                patch.object(runtime.sqm,'configured_binding_rates',return_value=(200000,41000)), \
                patch.object(runtime.sqm,'IFACE','fixture'), \
                patch.object(runtime,'settle_reset',return_value=('second',first.route,(200000,41000))), \
                patch.object(runtime.session_lifecycle,'run_rotating',side_effect=rotating), \
                patch.object(runtime.sqm,'emit'):
            if initial_mismatch:
                with self.assertRaisesRegex(ValueError,'Initial live rates differ'):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=rows.append,
                                progress=Mock(),rotate_workers=True,rebase=rebase)
                self.assertEqual(policies,[])
                self.assertEqual(rows,[])
                rebase.assert_not_called()
                return
            if wrong:
                with self.assertRaisesRegex(ValueError,'restart evidence changed'):
                    runtime.run(cfg,9,2,stopping=lambda:False,publish=rows.append,
                                progress=Mock(),rotate_workers=True,rebase=rebase)
            else:
                result=runtime.run(cfg,9,2,stopping=lambda:False,publish=rows.append,
                                   progress=Mock(),rotate_workers=True,rebase=rebase)
                self.assertTrue(result['ok'])
        lease.assert_called_once()
        rebase.assert_called_once()
        self.assertEqual(len(policies),1 if wrong else 2)
        self.assertEqual([r['sequence'] for r in rows],[1] if wrong else [1,2,3,4] if learned_pair else [1,2])
        if not wrong:
            self.assertEqual(policies[1].rates,(200000,41000))
            self.assertNotEqual(policies[0].session,policies[1].session)

    def test_verified_reset_starts_fresh_policy_under_same_lease(self):
        self.exercise()

    def test_verified_reset_reloads_independently_confirmed_operating_checkpoint(self):
        self.exercise(learned_pair=True)

    def test_changed_rates_before_new_journal_fail_closed(self):
        self.exercise(wrong=True)

    def test_wrong_initial_rate_never_opens_native_backend(self):
        self.exercise(initial_mismatch=True)

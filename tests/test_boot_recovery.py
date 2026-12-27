"""Power-loss restart regressions using real disposable receipts, no kernel writes."""
from pathlib import Path
import hashlib
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,sqm
import supervised_runtime as runtime

OLD_BOOT='e'*64
NEW_BOOT='f'*64
BINDING='a'*64
INITIAL=(200000,40000)


class BootRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.v=Virtual(tmp.name)
        self.config=runtime.Config('pppoe0',BINDING,sqm.DEFAULT_TARGETS,
                                  (None,None),(300.,60.),(20.,30.,50.),None)
        row=self.v.journal()
        row['binding_token']=BINDING
        row['boot_epoch']=dict(boot=OLD_BOOT,source=self.v.source)
        self.v.backend.ops.BINDING_TOKEN=BINDING
        sqm.atomic_json(self.v.path,row)
        self.v.route='d'*64
        self.configured=dict(binding_token=BINDING,interface='pppoe0',
            probe_targets=list(sqm.DEFAULT_TARGETS),rates_mbps=[200.,40.],
            route=self.v.route,config_sha256=hashlib.sha256(b'fixture').hexdigest())
        for key,value in (('config_bytes',b'fixture'),('binding_rules',('a','b')),
                          ('collect_inventory',{}),('reload_evidence',self.configured)):
            p=patch.object(sqm,key,return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.guard=Mock()
        self.boot=NEW_BOOT
        self.stopping=False

    def retire(self):
        with patch.object(sqm,'write_rate') as write:
            try:
                return runtime.retire_boot_recovery(self.state,self.v.reader,
                    self.config,self.boot,self.guard,lambda:self.stopping,
                    boot_check=lambda:self.boot)
            finally:
                write.assert_not_called()

    def test_actual_reboot_accepts_settled_and_interrupted_transactions_without_writes(self):
        original=self.v.journal()
        for allowed,marker in (
            ([[205.,40.]],None),
            ([[200.,40.],[195.,40.]],None),
            ([[200.,40.],[205.,40.]],dict(direction=0,before=[200.,40.],after=[205.,40.])),
            ([[205.,40.]],dict(direction=0,before=[200.,40.],after=[205.,40.])),
            ([[200.,39.],[200.,40.]],None)):
            with self.subTest(allowed=allowed,marker=marker):
                row=dict(original,allowed=allowed)
                if marker is not None:
                    row['unconfirmed_increase']=marker
                sqm.atomic_json(self.v.path,row)
                result=self.retire()
                self.assertEqual(result[1:],(self.v.route,INITIAL))
                self.assertFalse(self.v.path.exists())
                archive=sqm.bounded_private_json(self.state/'last-boot-recovery.json',262144)
                self.assertEqual(archive['journal'],row)
                self.assertEqual(archive['reason'],'verified_new_boot_configured_pair')
                self.assertEqual(self.v.writes,[])
        self.assertEqual(len(list(self.state.glob('last-boot-recovery*'))),1)

    def test_same_boot_missing_provenance_or_invalid_source_refused(self):
        old=self.v.journal()
        for change in ('same','missing','source','unsupported'):
            with self.subTest(change=change):
                row=dict(old)
                self.boot=NEW_BOOT
                if change=='same':
                    self.boot=OLD_BOOT
                elif change=='missing':
                    row.pop('boot_epoch')
                elif change=='source':
                    row['boot_epoch']=dict(boot=OLD_BOOT,source='c'*64)
                else:
                    self.boot=None
                sqm.atomic_json(self.v.path,row)
                with self.assertRaises(ValueError):
                    self.retire()
                self.assertEqual(self.v.journal(),row)
        self.assertFalse((self.state/'last-boot-recovery.json').exists())

    def test_foreign_pair_changed_binding_or_invalid_marker_refused(self):
        original=self.v.journal()
        native=self.v.live
        for kind in ('native_rate','native_signature','binding','targets','initial','marker','allowed'):
            with self.subTest(kind=kind):
                row=dict(original)
                self.v.live=native
                if kind=='native_rate':
                    self.v.live=(native[0],(205.,40.),native[2])
                elif kind=='native_signature':
                    self.v.live=(native[0],native[1],(('different',),native[2][1]))
                elif kind=='binding':
                    row['binding_token']='d'*64
                elif kind=='targets':
                    row['probe_targets']=['192.0.2.1',*row['probe_targets'][1:]]
                elif kind=='initial':
                    row['initial']=[199.,40.]
                elif kind=='marker':
                    row['unconfirmed_increase']=dict(direction=True,before=[200.,40.],after=[205.,40.])
                else:
                    row['allowed']=[[199.,39.],[200.,40.]]
                sqm.atomic_json(self.v.path,row)
                with self.assertRaises(ValueError):
                    self.retire()
                self.assertEqual(self.v.journal(),row)
        self.assertEqual(self.v.writes,[])

    def test_process_exit_at_durable_boot_archive_boundaries(self):
        # Child uses actual file operations and virtual native observations.
        # A process exit is not a physical power-loss/fs test.
        code=r"""
import json, os, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path.cwd()/'scripts'))
from virtual_regulation_fixture import sqm,broker_evidence
import supervised_runtime as runtime
state=Path(sys.argv[1])
stage=sys.argv[2]
journal=sqm.read_recovery(state/'recovery.json')
live=(tuple(journal['identity'][0]),tuple(journal['initial']),
      tuple(tuple(v) for v in journal['identity'][1]))
source=journal['boot_epoch']['source']
route='d'*64
reader=broker_evidence.Reader(lambda:source,lambda:live,lambda:route,
                             lambda _:None,clock=lambda:0.)
config=runtime.Config('pppoe0',journal['binding_token'],tuple(journal['probe_targets']),
                      (None,None),(300.,60.),(20.,30.,50.),None)
configured=dict(binding_token=config.binding,interface=config.interface,
                probe_targets=list(config.targets),rates_mbps=list(live[1]),
                route=route,config_sha256='c'*64)
atomic=sqm.atomic_json
sync=runtime.sync_dir
def archive(path,row):
    atomic(path,row)
    if stage=='archive' and Path(path).name=='last-boot-recovery.json':
        os._exit(91)
def directory_sync(path):
    if stage=='unlink':
        os._exit(91)
    sync(path)
    os._exit(91)
with patch.object(sqm,'config_bytes',return_value=b'fixture'), \
        patch.object(sqm,'binding_rules',return_value=('a','b')), \
        patch.object(sqm,'collect_inventory',return_value={}), \
        patch.object(sqm,'reload_evidence',return_value=configured), \
        patch.object(sqm,'atomic_json',side_effect=archive), \
        patch.object(runtime,'sync_dir',side_effect=directory_sync), \
        patch.object(sqm,'write_rate',side_effect=AssertionError('native write forbidden')):
    runtime.retire_boot_recovery(state,reader,config,'f'*64,lambda:None,
                                 lambda:False,boot_check=lambda:'f'*64)
os._exit(92)
"""
        old=self.v.journal()
        root=Path(__file__).resolve().parents[1]
        for stage in ('archive','unlink','sync'):
            with self.subTest(stage=stage):
                sqm.atomic_json(self.v.path,old)
                result=subprocess.run([sys.executable,'-B','-c',code,str(self.state),stage],
                    cwd=root,stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
                self.assertEqual(result.returncode,91,result.stderr.decode(errors='replace'))
                archive=sqm.bounded_private_json(self.state/'last-boot-recovery.json',262144)
                self.assertEqual(archive['journal'],old)
                self.assertEqual(self.v.path.exists(),stage=='archive')
                if stage=='archive':
                    self.assertEqual(self.v.journal(),old)
                    self.retire()
                    self.assertFalse(self.v.path.exists())

    def test_archive_failure_leaves_active_receipt(self):
        old=self.v.journal()
        with patch.object(sqm,'atomic_json',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.retire()
        self.assertEqual(self.v.journal(),old)

    def test_source_change_after_durable_archive_leaves_active_receipt(self):
        old=self.v.journal()
        atomic=sqm.atomic_json
        def drift(path,row):
            atomic(path,row)
            self.v.source='c'*64
        with patch.object(sqm,'atomic_json',side_effect=drift):
            with self.assertRaises(ValueError):
                self.retire()
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(sqm.bounded_private_json(
            self.state/'last-boot-recovery.json',262144)['journal'],old)

    def test_stop_or_unrecognized_archive_retains_active_journal(self):
        old=self.v.journal()
        self.stopping=True
        with self.assertRaises(ValueError):
            self.retire()
        self.stopping=False
        archive=self.state/'last-boot-recovery.json'
        sqm.atomic_json(archive,{'unknown':True})
        with self.assertRaises(ValueError):
            self.retire()
        self.assertEqual(self.v.journal(),old)
        self.assertEqual(sqm.bounded_private_json(archive,262144),{'unknown':True})

    def startup_review(self):
        return runtime.BootStartupReview(self.state,self.v.reader,self.config,self.guard,
            lambda:self.stopping,Mock(),boot_check=lambda:self.boot)

    def interrupted(self):
        self.boot=OLD_BOOT
        row=self.v.journal()
        row.update(route=self.v.route,allowed=[[204.1,31.7]])
        sqm.atomic_json(self.v.path,row)
        record=dict(schema=1,automatic=True,retired_at=100.,
            reason='configured_reset_after_vendor_generation_change',
            journal=row,evidence=dict(self.configured,config_sha256='0'*64))
        path=self.state/'last-reload-recovery.json'
        sqm.atomic_json(path,record)
        return path,record

    def test_interrupted_recovery_rechecks_evidence_on_each_attempt(self):
        path,record=self.interrupted()
        with patch.object(sqm,'write_rate') as write:
            for _ in range(3):
                sqm.atomic_json(path,dict(record,reason='unknown'))
                with self.assertRaises((ValueError,RuntimeError)):
                    self.startup_review()(self.v.reader.collect())
                self.assertTrue(self.v.path.exists())
            sqm.atomic_json(path,record)
            self.assertEqual(self.startup_review()(self.v.reader.collect()).rates,INITIAL)
            self.assertFalse(self.v.path.exists())
            write.assert_not_called()

    def test_resume_interrupted_archive_with_fresh_proof_and_no_writes(self):
        path,record=self.interrupted()
        with patch.object(sqm,'write_rate') as write:
            result=self.startup_review()(self.v.reader.collect())
            self.assertEqual(result.rates,INITIAL)
            write.assert_not_called()
        self.assertFalse(self.v.path.exists())
        self.assertFalse((self.state/'last-boot-recovery.json').exists())
        self.assertEqual(sqm.bounded_private_json(path,131072),record)

    def test_interrupted_reload_cannot_launder_unknown_receipts_or_route(self):
        for kind in ('foreign','pending','route','archive','pair','late','stale'):
            with self.subTest(kind=kind):
                path,record=self.interrupted()
                row=record['journal']
                if kind=='foreign':
                    record['reason']='unknown'
                if kind=='pending':
                    row['allowed'].append([205.,31.7])
                    sqm.atomic_json(self.v.path,row)
                if kind=='route':
                    record['evidence']['route']='1'*64
                if kind=='archive':
                    record['journal']=dict(row,allowed=[[199.,39.]])
                if kind=='pair':
                    record['evidence']['rates_mbps']=[204.1,31.7]
                sqm.atomic_json(path,record)
                if kind=='stale':
                    import os
                    os.utime(path,(1,1))
                def progress():
                    if kind=='late':
                        path.unlink()
                reviewer=self.startup_review()
                reviewer.progress=progress
                with self.assertRaises(ValueError):
                    reviewer(self.v.reader.collect())
                self.assertEqual(self.v.journal(),row)
                self.assertFalse(self.v.writes)

    def test_management_offer_pins_receipt_and_rechecks_after_doctor(self):
        import management as mg
        path,record=self.interrupted()
        data=b'adaptive_sqm_runtime="isolated"\nadaptive_sqm_active="YES"\n'
        with patch.object(mg,'read_rc',return_value=data),patch.object(mg,'running',return_value=False), \
                patch.object(sqm,'kernel_boot_token',return_value=OLD_BOOT), \
                patch.object(sqm,'load_binding',return_value={'fixture':True}), \
                patch.object(sqm,'binding_token',return_value=BINDING),patch.object(mg,'run_service') as run:
            offer=mg.recovery_offer(self.state,data)
            self.assertEqual(offer['kind'],'interrupted_reload')
            request=dict(offer,operation='recovery_start')
            with self.assertRaises(ValueError):
                mg.start(self.state)
            with self.assertRaises(ValueError):
                mg.recovery_start(self.state,dict(request,revision='invalid'))
            run.assert_not_called()
            run.return_value.returncode=0
            self.assertEqual(mg.recovery_start(self.state,request)['status'],'ok')
            self.assertEqual([c.args[0] for c in run.call_args_list],['onedoctor','onestart'])
            run.reset_mock()
            def doctor(action):
                path.unlink()
                return SimpleNamespace(returncode=0)
            run.side_effect=doctor
            with self.assertRaises(ValueError):
                mg.recovery_start(self.state,request)
            run.assert_called_once_with('onedoctor')
            self.assertEqual(self.v.journal(),record['journal'])

    def test_startup_waits_through_second_read_quorum_failure_before_archive(self):
        from contextlib import contextmanager
        old=self.v.journal()
        prior=self.v.reader.collect
        calls=[]
        time=[0.]
        held=[False]
        waits=[]
        @contextmanager
        def hold(*args,**kwargs):
            self.assertFalse(held[0])
            held[0]=True
            try:
                yield 'vendor'
            finally:
                held[0]=False
        def collect():
            self.assertTrue(held[0])
            calls.append(1)
            if len(calls)==3:  # first outer read, first proof, second proof
                raise sqm.WANInterrupted('fixture lost quorum','probe_quorum_lost')
            return prior()
        def sleep(seconds):
            self.assertFalse(held[0])
            self.assertEqual(self.v.journal(),old)
            self.assertFalse((self.state/'last-boot-recovery.json').exists())
            waits.append(seconds)
            time[0]+=seconds
        gate=SimpleNamespace(hold=hold)
        review=self.startup_review()
        with patch.object(self.v.reader,'collect',side_effect=collect),                 patch.object(sqm,'write_rate') as write,patch.object(sqm,'emit') as emit:
            with runtime.startup_observation(gate,None,self.v.reader,
                    stopping=lambda:False,progress=Mock(),retry=True,boot_review=review,
                    clock=lambda:time[0],sleep=sleep) as (stamp,evidence):
                self.assertEqual(stamp,'vendor')
                self.assertEqual(evidence.rates,INITIAL)
                self.assertFalse(self.v.path.exists())
                self.assertTrue(held[0])
            write.assert_not_called()
            self.assertEqual([r.kwargs['event'] for r in emit.call_args_list],
                             ['isolated_boot_recovery_wait','isolated_boot_recovery'])
        self.assertEqual(sum(waits),2.)
        self.assertEqual(len(calls),8)
        self.assertEqual(sqm.bounded_private_json(self.state/'last-boot-recovery.json',262144)['journal'],old)

    def test_boot_freshness_deferral_pins_exact_receipt_and_never_adopts_drift(self):
        old=self.v.journal()
        read=self.v.reader.collect
        evidence=read()
        review=self.startup_review()
        with patch.object(self.v.reader,'collect',
                          side_effect=runtime.broker_evidence.EvidenceFreshnessExpired('slow')):
            with self.assertRaises(runtime.BootRecoveryDeferred) as exc:
                review(evidence)
            self.assertEqual(exc.exception.reason,'evidence_freshness_expired')
        self.assertEqual(self.v.journal(),old)
        self.assertFalse((self.state/'last-boot-recovery.json').exists())
        sqm.atomic_json(self.v.path,dict(old,allowed=[[205.,40.]]))
        with patch.object(self.v.reader,'collect',side_effect=AssertionError('no new proof')):
            with self.assertRaisesRegex(ValueError,'Boot recovery observation changed'):
                review(evidence)
        self.assertEqual(self.v.writes,[])

    def test_boot_archive_era_readiness_failure_is_terminal_and_retains_receipt(self):
        old=self.v.journal()
        original=self.v.reader.collect
        evidence=original()
        review=self.startup_review()
        with patch.object(self.v.reader,'collect',side_effect=[
                original(),original(),sqm.WANInterrupted('fixture','probe_quorum_lost')]):
            # Third read follows durable archive, not a read-only deferral.
            with self.assertRaises(sqm.WANInterrupted):
                review(evidence)
        self.assertEqual(self.v.journal(),old)
        self.assertTrue((self.state/'last-boot-recovery.json').exists())
        self.assertEqual(self.v.writes,[])

    def test_same_boot_cannot_be_deferred_even_if_wan_is_unavailable(self):
        self.boot=OLD_BOOT
        evidence=self.v.reader.collect()
        review=self.startup_review()
        with patch.object(self.v.reader,'collect',
                          side_effect=AssertionError('must refuse before polling')):
            with self.assertRaisesRegex(ValueError,'Boot recovery provenance not verified'):
                review(evidence)
        self.assertTrue(self.v.path.exists())

    def test_stop_during_boot_readiness_wait_preserves_old_receipt(self):
        old=self.v.journal()
        read=self.v.reader.collect
        def sleep(seconds):
            self.stopping=True
        review=self.startup_review()
        with patch.object(self.v.reader,'collect',side_effect=[
                read(),sqm.WANInterrupted('fixture','probe_quorum_lost')]):
            with runtime.startup_observation(None,None,self.v.reader,
                    stopping=lambda:self.stopping,progress=Mock(),retry=True,
                    boot_review=review,sleep=sleep) as result:
                self.assertEqual(result,(None,None))
        self.assertEqual(self.v.journal(),old)
        self.assertFalse((self.state/'last-boot-recovery.json').exists())

    def test_kernel_boot_token_accepts_only_fixed_binary_payload(self):
        good=bytes(range(1,17))
        with patch.object(runtime.subprocess,'run',return_value=SimpleNamespace(stdout=good,stderr=b'')) as run:
            self.assertEqual(runtime.kernel_boot_token(),hashlib.sha256(good).hexdigest())
            self.assertEqual(run.call_args.args[0],['/sbin/sysctl','-b','kern.boot_id'])
            self.assertEqual(run.call_args.kwargs['timeout'],3)
        for data in (b'',b'0'*15,b'0'*17,bytes(16)):
            with patch.object(runtime.subprocess,'run',return_value=SimpleNamespace(stdout=data,stderr=b'')):
                self.assertIsNone(runtime.kernel_boot_token())
        with patch.object(runtime.subprocess,'run',side_effect=subprocess.TimeoutExpired('fixture',3)):
            self.assertIsNone(runtime.kernel_boot_token())

    def test_boot_provenance_is_atomically_created_and_survives_native_writes(self):
        self.v.path.unlink()
        self.v.route=self.v.policy.route
        boot=dict(boot=NEW_BOOT,source=self.v.source)
        with patch.object(sqm,'BINDING_TOKEN',BINDING):
            sqm.begin_journal(self.v.path,self.v.route,self.v.live,boot_epoch=boot)
        self.assertEqual(self.v.journal()['boot_epoch'],boot)
        client=LocalClient()
        cycle=self.v.cycle(client,lambda:None)
        cycle.start()
        for i in range(1,33):
            self.v.advance((.5,.5) if i<=16 else (195.,1.) if not self.v.writes else (202.,1.))
            cycle.step()
            self.assertEqual(self.v.journal()['boot_epoch'],boot)
        self.assertTrue(self.v.writes)
        self.assertEqual(cycle.pause_receipt(INITIAL)['boot_epoch'],boot)
        cycle.close()

    def test_malformed_boot_provenance_rejected_by_journal_reader(self):
        row=self.v.journal()
        for bad in (None,True,{},dict(boot=OLD_BOOT,source=True),
                    dict(boot=OLD_BOOT,source='z'*64),dict(boot=OLD_BOOT,source=self.v.source,extra=True)):
            sqm.atomic_json(self.v.path,dict(row,boot_epoch=bad))
            with self.assertRaises(ValueError):
                self.v.journal()

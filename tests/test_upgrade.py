import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import upgrade
import management as mg

STAMP='20261213-120000-123'

class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'root'
        self.source=Path(self.tmp.name)/'source'
        for name in upgrade.install_guard.DIRECTORIES:
            (self.root/name.lstrip('/')).mkdir(parents=True,exist_ok=True)
        (self.root/upgrade.STATE).chmod(0o700)
        (self.root/'var/run').mkdir()
        for dst,(src,mode) in upgrade.CORE_FILES.items():
            path=self.source/src
            path.parent.mkdir(parents=True,exist_ok=True)
            if src == 'contrib/experimental/asqm-worker':
                path.write_bytes((upgrade.SOURCE/src).read_bytes())
            else:
                path.write_bytes(('new '+src).encode())
        self.rc=self.root/upgrade.RC
        self.rc.write_bytes(b'# retained\nadaptive_sqm_active="YES"\nadaptive_sqm_enable="YES"\nadaptive_sqm_profile="balanced"\n')
        self.original=self.rc.read_bytes()
        self.receipt=self.root/upgrade.STATE/upgrade.RECEIPT

    def old(self,dst):
        p=self.root/dst
        p.write_bytes(('old '+dst).encode())
        p.chmod(0o750)
        return p

    def test_direct_upgrade_and_idempotence(self):
        for dst in upgrade.CORE_FILES: self.old(dst)
        self.assertEqual(set(upgrade.plan(self.root,self.source)),set(upgrade.CORE_FILES)|{upgrade.BUNDLE_MANIFEST})
        self.assertEqual(set(upgrade.apply(self.root,self.source,STAMP)),set(upgrade.CORE_FILES)|{upgrade.BUNDLE_MANIFEST})
        self.assertEqual(upgrade.plan(self.root,self.source),{})
        self.assertEqual(upgrade.apply(self.root,self.source,STAMP),[])
        self.assertEqual(self.rc.read_bytes(),self.original)
        self.assertFalse(self.receipt.exists())
        self.assertEqual(len(list((self.root/upgrade.BASE).glob('*.bak'))),len(upgrade.CORE_FILES))

    def test_legacy_sparse_and_modern_rc_fragments_preserved(self):
        for data in (b'adaptive_sqm_enable="YES"\n',
                     b'adaptive_sqm_enable="NO"\nadaptive_sqm_active="NO"\n',
                     self.original+b'adaptive_sqm_log_interval="30"\nadaptive_sqm_snapshot_interval="3"\n'):
            with self.subTest(data=data):
                self.rc.write_bytes(data)
                upgrade.plan(self.root,self.source)
                self.assertEqual(self.rc.read_bytes(),data)

    def test_same_version_missing_component_repaired(self):
        upgrade.apply(self.root,self.source,STAMP)
        dst=next(iter(upgrade.CORE_FILES))
        (self.root/dst).unlink()
        self.assertEqual(list(upgrade.plan(self.root,self.source)),[dst])
        self.assertEqual(upgrade.apply(self.root,self.source,'20261213-120001-123'),[dst])
        self.assertEqual(upgrade.plan(self.root,self.source),{})

    def test_fresh_install_does_not_create_settings(self):
        self.rc.unlink()
        upgrade.apply(self.root,self.source,STAMP)
        self.assertFalse(self.rc.exists())
        self.assertEqual(upgrade.plan(self.root,self.source),{})

    def test_preflight_refuses_unsafe_or_unparseable_rc(self):
        self.rc.write_bytes(b'adaptive_sqm_profile="$(id)"\n')
        with self.assertRaises(ValueError): upgrade.plan(self.root,self.source)
        self.assertFalse(self.receipt.exists())

    def test_backup_collision_before_any_copy(self):
        dst=next(iter(upgrade.CORE_FILES))
        p=self.old(dst)
        backup=self.root/upgrade.BASE/(p.name+'.'+STAMP+'.bak')
        backup.write_bytes(b'untouched')
        before=p.read_bytes()
        with self.assertRaisesRegex(ValueError,'collision'):
            upgrade.apply(self.root,self.source,STAMP)
        self.assertEqual(p.read_bytes(),before)
        self.assertEqual(backup.read_bytes(),b'untouched')

    def test_recovery_journal_blocks_changes(self):
        (self.root/upgrade.STATE/'recovery.json').touch()
        with self.assertRaisesRegex(ValueError,'recovery'):
            upgrade.apply(self.root,self.source,STAMP)
        self.assertFalse(self.receipt.exists())

    def test_partial_failure_restores_existing_and_removes_new(self):
        destinations=list(upgrade.CORE_FILES)
        p=self.old(destinations[0])
        before=p.read_bytes()
        original=upgrade.save
        def fail(path,value):
            if path==self.root/destinations[2]: raise OSError('mock write failure')
            original(path,value)
        with patch.object(upgrade,'save',side_effect=fail):
            with self.assertRaises(OSError): upgrade.apply(self.root,self.source,STAMP)
        self.assertEqual(p.read_bytes(),before)
        self.assertFalse((self.root/destinations[1]).exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.rc.read_bytes(),self.original)

    def interrupted(self):
        destinations=list(upgrade.CORE_FILES)
        p=self.old(destinations[0])
        before=p.read_bytes()
        original=upgrade.save
        def interrupt(path,value):
            if path==self.root/destinations[2]: raise KeyboardInterrupt()
            original(path,value)
        with patch.object(upgrade,'save',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt): upgrade.apply(self.root,self.source,STAMP)
        self.assertTrue(self.receipt.exists())
        return p,before,destinations

    def test_interrupted_copy_automatically_recovered(self):
        p,before,dst=self.interrupted()
        with self.assertRaisesRegex(ValueError,'Interrupted'): upgrade.plan(self.root,self.source)
        self.assertTrue(upgrade.recover(self.root))
        self.assertEqual(p.read_bytes(),before)
        self.assertFalse((self.root/dst[1]).exists())
        self.assertFalse(upgrade.recover(self.root))
        self.assertEqual(set(upgrade.apply(self.root,self.source,'20261213-120001-123')),set(dst)|{upgrade.BUNDLE_MANIFEST})

    def test_interrupted_copy_external_change_refused(self):
        p,before,dst=self.interrupted()
        # Simulate a privileged atomic replacement even for mode 0555.
        upgrade.save(p,(b'external edit',0o555))
        with self.assertRaisesRegex(ValueError,'changed'):
            upgrade.recover(self.root)
        self.assertEqual(p.read_bytes(),b'external edit')
        self.assertTrue(self.receipt.exists())

    def test_receipt_cannot_redirect_backup_or_destination(self):
        p,before,dst=self.interrupted()
        doc=json.loads(self.receipt.read_text())
        doc['files'][0]['path']='etc/passwd'
        self.receipt.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError,'Unknown upgrade target'):
            upgrade.recover(self.root)
        self.assertTrue(self.receipt.exists())

    def ui_sources(self):
        for rel in upgrade.ui.LEGACY:
            p=self.source/'contrib/opnsense'/rel
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(('new UI '+rel).encode())

    def test_combined_upgrade_is_idempotent_and_preserves_rc(self):
        self.ui_sources()
        changed=upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        self.assertEqual(set(changed),set(upgrade.target_modes())-{upgrade.INSTALL_METADATA})
        self.assertEqual(upgrade.plan(self.root,self.source,with_ui=True),{})
        self.assertEqual(self.rc.read_bytes(),self.original)
        manifest=self.root/upgrade.UI_MANIFEST
        self.assertEqual(manifest.stat().st_mode&0o777,0o600)
        for rel in upgrade.ui.LEGACY:
            self.assertEqual(json.loads(manifest.read_text())[rel],
                             upgrade.ui.digest((self.root/upgrade.UI_BASE/rel).read_bytes()))

    def test_combined_upgrade_refuses_foreign_ui_before_core_write(self):
        self.ui_sources()
        rel=next(iter(upgrade.ui.LEGACY))
        p=self.root/upgrade.UI_BASE/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b'unrelated file')
        with self.assertRaisesRegex(ValueError,'Modified or unrelated'):
            upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        self.assertEqual(p.read_bytes(),b'unrelated file')
        self.assertFalse(self.receipt.exists())
        self.assertFalse((self.root/next(iter(upgrade.CORE_FILES))).exists())

    def test_interrupted_combined_upgrade_restores_manifest_and_files(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        rel=next(iter(upgrade.ui.LEGACY))
        path=self.root/upgrade.UI_BASE/rel
        manifest=self.root/upgrade.UI_MANIFEST
        old=path.read_bytes()
        old_manifest=manifest.read_bytes()
        dst, (src,mode)=next(iter(upgrade.CORE_FILES.items()))
        old_core=(self.root/dst).read_bytes()
        (self.source/src).write_bytes(b'changed core')
        (self.source/'contrib/opnsense'/rel).write_bytes(b'changed UI')
        original=upgrade.save
        def interrupt(p,value):
            original(p,value)
            if p==manifest: raise KeyboardInterrupt()
        with patch.object(upgrade,'save',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                upgrade.apply(self.root,self.source,'20261213-120001-123',with_ui=True)
        self.assertTrue(self.receipt.exists())
        self.assertNotEqual(manifest.read_bytes(),old_manifest)
        self.assertTrue(upgrade.recover(self.root))
        self.assertEqual(path.read_bytes(),old)
        self.assertEqual(manifest.read_bytes(),old_manifest)
        self.assertEqual((self.root/dst).read_bytes(),old_core)
        self.assertEqual(self.rc.read_bytes(),self.original)

    def test_without_ui_keeps_existing_manifest_and_files(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        rel=next(iter(upgrade.ui.LEGACY))
        p=self.root/upgrade.UI_BASE/rel
        old=p.read_bytes()
        (self.source/'contrib/opnsense'/rel).write_bytes(b'changed UI')
        self.assertEqual(upgrade.apply(self.root,self.source,'20261213-120001-123'),[])
        self.assertEqual(p.read_bytes(),old)

    def test_metadata_in_same_transaction_and_rollback(self):
        self.ui_sources()
        old_meta=dict(version='1.15.1',previous_version='1.13.0')
        upgrade.apply(self.root,self.source,STAMP,with_ui=True,metadata=old_meta)
        path=self.root/upgrade.INSTALL_METADATA
        self.assertEqual(json.loads(path.read_text()),old_meta)
        old=path.read_bytes()
        original=upgrade.save
        def interrupt(p,value):
            original(p,value)
            if p==path: raise KeyboardInterrupt()
        with patch.object(upgrade,'save',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                upgrade.apply(self.root,self.source,'20261213-120001-123',with_ui=True,metadata=dict(version='1.16.0'))
        self.assertTrue(upgrade.recover(self.root))
        self.assertEqual(path.read_bytes(),old)

    def test_owned_ui_mode_repair(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        rel=next(iter(upgrade.ui.LEGACY))
        p=self.root/upgrade.UI_BASE/rel
        p.chmod(0o600)
        self.assertEqual(list(upgrade.plan(self.root,self.source,with_ui=True)),[f'{upgrade.UI_BASE}/{rel}'])
        upgrade.apply(self.root,self.source,'20261213-120001-123',with_ui=True)
        self.assertEqual(p.stat().st_mode&0o777,0o644)

    def test_pending_activation_survives_idempotent_retry(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True)
        path=self.root/upgrade.UI_ACTIVATION
        manifest=(self.root/upgrade.UI_MANIFEST).read_bytes()
        receipt=upgrade.ui.pending_activation(path,manifest)
        self.assertIsNotNone(receipt)
        self.assertEqual(upgrade.plan(self.root,self.source,with_ui=True),{})
        upgrade.ui.finish_activation(path,receipt)
        self.assertFalse(path.exists())
        self.assertEqual(upgrade.plan(self.root,self.source,with_ui=True),{})
        rel=next(iter(upgrade.ui.LEGACY))
        (self.source/'contrib/opnsense'/rel).write_bytes(b'new UI change')
        upgrade.apply(self.root,self.source,'20261213-120001-123',with_ui=True)
        self.assertIsNotNone(upgrade.ui.pending_activation(path,(self.root/upgrade.UI_MANIFEST).read_bytes()))

    def test_missing_controller_uses_verified_version_metadata(self):
        path=self.root/upgrade.INSTALL_METADATA
        upgrade.save(path,(b'{"version":"1.13.0"}',0o600))
        self.assertEqual(upgrade.missing_controller_version(self.root),'1.13.0')
        self.assertTrue(upgrade.metadata_matches('1.13.0',self.root))
        self.assertFalse(upgrade.metadata_matches('1.16.0',self.root))
        self.assertEqual(self.rc.read_bytes(),self.original)

    def test_missing_controller_without_version_not_fresh(self):
        with self.assertRaisesRegex(ValueError,'Existing rc settings'):
            upgrade.missing_controller_version(self.root)
        self.rc.unlink()
        self.assertEqual(upgrade.missing_controller_version(self.root),'none')
        self.old(next(iter(upgrade.CORE_FILES)))
        with self.assertRaisesRegex(ValueError,'without version evidence'):
            upgrade.missing_controller_version(self.root)

    def test_invalid_or_duplicate_metadata_refused(self):
        path=self.root/upgrade.INSTALL_METADATA
        for raw in (b'{"version":1}',b'{"version":"1.13.0","version":"1.16.0"}',b'{"version":"invalid"}'):
            upgrade.save(path,(raw,0o600))
            self.assertFalse(upgrade.metadata_matches('1.13.0',self.root))
            with self.assertRaises(ValueError):
                upgrade.missing_controller_version(self.root)

    def test_reload_hold_refuses_upgrade(self):
        (self.root/upgrade.STATE/upgrade.sqm.RELOAD_RECEIPT).touch()
        with self.assertRaisesRegex(RuntimeError,'reload handoff'):
            upgrade.plan(self.root,self.source)
        with self.assertRaisesRegex(RuntimeError,'reload handoff'):
            upgrade.apply(self.root,self.source,STAMP)

    def test_uninstall_preserves_settings_history_and_version(self):
        self.ui_sources()
        meta=dict(version='1.15.1')
        upgrade.apply(self.root,self.source,STAMP,with_ui=True,metadata=meta)
        history=self.root/upgrade.STATE/'history.jsonl'
        history.write_bytes(b'history')
        unrelated=self.root/upgrade.BASE/'custom.txt'
        unrelated.write_bytes(b'keep')
        plan=upgrade.uninstall_plan(self.root,self.source)
        self.assertEqual(set(plan),set(upgrade.target_modes())-{upgrade.INSTALL_METADATA})
        removed=upgrade.apply(self.root,self.source,'20261213-120001-123',uninstall=True)
        self.assertEqual(set(removed),set(plan))
        self.assertTrue(all(not (self.root/dst).exists() for dst in removed))
        self.assertEqual(self.rc.read_bytes(),self.original)
        self.assertEqual(history.read_bytes(),b'history')
        self.assertEqual(unrelated.read_bytes(),b'keep')
        self.assertEqual(upgrade.missing_controller_version(self.root),'1.15.1')
        self.assertEqual(upgrade.uninstall_plan(self.root,self.source),{})
        self.assertTrue(upgrade.apply(self.root,self.source,'20261213-120002-123',with_ui=True,metadata=meta))
        self.assertEqual(self.rc.read_bytes(),self.original)

    def test_uninstall_refuses_modified_core_and_foreign_gui(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True,metadata=dict(version='1.15.1'))
        dst=next(iter(upgrade.CORE_FILES))
        path=self.root/dst
        old=upgrade.existing(path)
        upgrade.save(path,(b'foreign core',old[1]))
        with self.assertRaisesRegex(ValueError,'Core differs'):
            upgrade.apply(self.root,self.source,'20261213-120001-123',uninstall=True)
        upgrade.save(path,old)
        rel=next(iter(upgrade.ui.LEGACY))
        foreign=self.root/upgrade.UI_BASE/rel
        upgrade.save(foreign,(b'foreign GUI',0o644))
        with self.assertRaisesRegex(ValueError,'Modified or unrelated'):
            upgrade.apply(self.root,self.source,'20261213-120001-123',uninstall=True)
        self.assertEqual(foreign.read_bytes(),b'foreign GUI')
        self.assertEqual(upgrade.existing(path),old)
        self.assertFalse(self.receipt.exists())

    def test_interrupted_uninstall_restores_all_removed_files(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True,metadata=dict(version='1.15.1'))
        plan=upgrade.uninstall_plan(self.root,self.source)
        target=self.root/list(plan)[2]
        original=upgrade.remove
        def interrupt(path):
            original(path)
            if path==target: raise KeyboardInterrupt()
        with patch.object(upgrade,'remove',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                upgrade.apply(self.root,self.source,'20261213-120001-123',uninstall=True)
        self.assertEqual(json.loads(self.receipt.read_text())['schema'],2)
        self.assertFalse(target.exists())
        self.assertTrue(upgrade.recover(self.root))
        for dst,(old,_) in plan.items():
            self.assertEqual(upgrade.existing(self.root/dst),old)
        self.assertEqual(self.rc.read_bytes(),self.original)

    def test_uninstall_ordinary_error_rolls_back(self):
        self.ui_sources()
        upgrade.apply(self.root,self.source,STAMP,with_ui=True,metadata=dict(version='1.15.1'))
        plan=upgrade.uninstall_plan(self.root,self.source)
        original=upgrade.remove
        def fail(path):
            if path==self.root/list(plan)[2]: raise OSError('mock failure')
            original(path)
        with patch.object(upgrade,'remove',side_effect=fail):
            with self.assertRaises(OSError):
                upgrade.apply(self.root,self.source,'20261213-120001-123',uninstall=True)
        self.assertFalse(self.receipt.exists())
        for dst,(old,_) in plan.items():
            self.assertEqual(upgrade.existing(self.root/dst),old)

    def test_backup_retention_preserves_recent_and_unknown_files(self):
        import os
        now=1800000000
        base=self.root/upgrade.BASE
        files=[]
        for i in range(8):
            p=base/('adaptive_sqm.py.20261001-120000-'+str(i)+'.bak')
            p.write_bytes(b'old')
            t=now-(90-i)*86400
            os.utime(p,(t,t))
            files.append(p)
        recent=base/'rc.conf.20261212-120000-9.bak'
        recent.write_bytes(b'rc')
        os.utime(recent,(now-1,now-1))
        unknown=base/'custom.20261001-120000-0.bak'
        unknown.write_bytes(b'keep')
        eligible={p for p,*_ in upgrade.backup_candidates(self.root,now)}
        self.assertEqual(eligible,set(files[:4]))
        self.assertTrue(all(p.exists() for p in files))
        self.assertEqual(set(upgrade.prune_backups(self.root,now)),{p.name for p in eligible})
        self.assertTrue(all(not p.exists() for p in eligible))
        self.assertTrue(all(p.exists() for p in files[4:]))
        self.assertTrue(recent.exists())
        self.assertTrue(unknown.exists())

    def test_pruning_keeps_group_with_recent_member(self):
        import os
        now=1800000000
        base=self.root/upgrade.BASE
        for i in range(7):
            p=base/('adaptive_sqm.py.20261001-120000-'+str(i)+'.bak')
            p.write_bytes(b'old')
            t=now-(90-i)*86400
            os.utime(p,(t,t))
        recent=base/'rc.conf.20261001-120000-0.bak'
        recent.write_bytes(b'rc')
        os.utime(recent,(now-1,now-1))
        names={p.name for p,*_ in upgrade.backup_candidates(self.root,now)}
        self.assertNotIn('adaptive_sqm.py.20261001-120000-0.bak',names)
        self.assertNotIn(recent.name,names)
        self.assertEqual(len(names),2)

    def test_pruning_blocked_by_pending_receipt(self):
        self.receipt.touch()
        with self.assertRaisesRegex(ValueError,'pending transactions'):
            upgrade.backup_candidates(self.root)
        with self.assertRaisesRegex(ValueError,'pending transactions'):
            upgrade.prune_backups(self.root)
        self.assertTrue(self.receipt.exists())

    def test_duplicate_receipt_fields_rejected(self):
        self.interrupted()
        original=self.receipt.read_text()
        self.receipt.write_text('{"schema":1,'+original[1:])
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            upgrade.recover(self.root)
        self.assertTrue(self.receipt.exists())

    def test_installer_lock_serializes_mutations(self):
        import fcntl
        path=upgrade.prepare_installer_lock(self.root)
        self.assertEqual(path,self.root/upgrade.STATE/upgrade.INSTALL_LOCK)
        with upgrade.sqm.open_lock(path) as first,upgrade.sqm.open_lock(path) as second:
            fcntl.flock(first,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(second,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with upgrade.sqm.open_lock(path) as third:
            fcntl.flock(third,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_inherited_installer_lock_survives_helper_exit(self):
        import fcntl
        import subprocess
        import sys
        path=upgrade.prepare_installer_lock(self.root)
        code='import sys,upgrade; upgrade.acquire_installer_lock(int(sys.argv[1]),sys.argv[2])'
        with upgrade.sqm.open_lock(path) as inherited:
            fd=inherited.fileno()
            subprocess.run([sys.executable,'-B','-c',code,str(fd),str(self.root)],
                           cwd=Path(upgrade.__file__).parent,pass_fds=(fd,),check=True,timeout=10)
            with upgrade.sqm.open_lock(path) as other:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.rc.open('rb') as foreign:
                with self.assertRaisesRegex(ValueError,'does not match'):
                    upgrade.acquire_installer_lock(foreign.fileno(),self.root)
        with upgrade.sqm.open_lock(path) as after:
            fcntl.flock(after,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_restart_intent_survives_file_recovery(self):
        upgrade.prepare_resume('1.15.1','1.16.0-rc2',self.root)
        self.interrupted()
        self.assertTrue(upgrade.recover(self.root))
        self.assertTrue(upgrade.validate_resume('1.15.1','1.16.0-rc2',self.root))
        self.assertTrue(upgrade.validate_resume('1.16.0-rc2','1.16.0-rc3',self.root))
        with self.assertRaisesRegex(ValueError,'matching or newer'):
            upgrade.validate_resume('1.15.1','1.16.0-rc1',self.root)
        self.assertEqual(self.rc.read_bytes(),self.original)
        self.assertTrue((self.root/upgrade.STATE/upgrade.RESUME).exists())

    def test_resume_rejects_changed_rc_and_can_cancel_while_stopped(self):
        upgrade.prepare_resume('1.15.1','1.16.0-rc2',self.root)
        path=self.root/upgrade.STATE/upgrade.RESUME
        self.rc.write_bytes(self.original+b'adaptive_sqm_log_interval="20"\n')
        with self.assertRaisesRegex(ValueError,'Configuration changed'):
            upgrade.validate_resume('1.15.1','1.16.0-rc2',self.root)
        self.assertTrue(path.exists())
        upgrade.cancel_resume(self.root)
        self.assertFalse(path.exists())
        self.assertFalse(upgrade.validate_resume('1.15.1','1.16.0-rc2',self.root))

    def test_resume_requires_committed_target_and_known_service_status(self):
        upgrade.prepare_resume('1.15.1','1.16.0-rc2',self.root)
        with patch.object(mg,'running') as running,patch.object(mg,'run_service') as service:
            with self.assertRaisesRegex(ValueError,'resume target'):
                upgrade.start_resume(self.root)
            running.assert_not_called()
            upgrade.save(self.root/upgrade.INSTALL_METADATA,(b'{"version":"1.16.0-rc2"}',0o600))
            running.side_effect=RuntimeError('unknown service')
            with self.assertRaisesRegex(RuntimeError,'unknown service'):
                upgrade.start_resume(self.root)
            service.assert_not_called()
            running.side_effect=None
            running.return_value=True
            self.assertFalse(upgrade.start_resume(self.root))
            service.assert_not_called()
            running.side_effect=[False,True]
            service.return_value.returncode=0
            self.assertTrue(upgrade.start_resume(self.root))
            service.assert_called_once_with('onestart')
        upgrade.complete_resume(self.root)
        self.assertFalse((self.root/upgrade.STATE/upgrade.RESUME).exists())

    def test_managed_start_does_not_capture_daemon_pipes(self):
        import subprocess
        with patch.object(mg.subprocess,'run') as run:
            mg.run_service('onestart')
            run.assert_called_once_with(
                ['/usr/sbin/service','adaptive_sqm','onestart'],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,text=True,timeout=45,close_fds=True)
            run.reset_mock()
            mg.run_service('onestatus')
            run.assert_called_once_with(
                ['/usr/sbin/service','adaptive_sqm','onestatus'],
                stdin=subprocess.DEVNULL,capture_output=True,text=True,
                timeout=45,close_fds=True)

    def test_start_returns_without_waiting_for_inherited_daemon_output(self):
        import subprocess
        import sys
        # Short-lived synthetic descendant holds inherited stdio open.
        # The managed start must not wait for its pipe EOF.
        original=subprocess.run
        code='import subprocess,sys; subprocess.Popen([sys.executable,"-c","import time; time.sleep(2)"])'
        def launch(command,**kwargs):
            return original([sys.executable,'-c',code],**kwargs)
        with patch.object(mg.subprocess,'run',side_effect=launch):
            self.assertEqual(mg.run_service('onestart',timeout=1).returncode,0)

    def test_resume_never_starts_with_unresolved_recovery(self):
        upgrade.prepare_resume('1.15.1','1.16.0-rc2',self.root)
        upgrade.save(self.root/upgrade.INSTALL_METADATA,(b'{"version":"1.16.0-rc2"}',0o600))
        (self.root/upgrade.STATE/'recovery.json').touch()
        with patch.object(mg,'running',return_value=False),patch.object(mg,'run_service') as service:
            with self.assertRaisesRegex(ValueError,'Unresolved recovery'):
                upgrade.start_resume(self.root)
            service.assert_not_called()
        with self.assertRaisesRegex(ValueError,'pending transactions'):
            upgrade.backup_candidates(self.root)

    def test_resume_rejects_newer_system_rc_fingerprint(self):
        upgrade.prepare_resume('1.15.1','1.16.0-rc2',self.root)
        (self.root/'etc/rc.conf.local').write_text('changed=YES')
        with self.assertRaisesRegex(ValueError,'Configuration changed'):
            upgrade.resume_intent(self.root)

    def test_management_blocked_with_pending_receipt(self):
        self.receipt.touch()
        with self.assertRaisesRegex(ValueError,'Incomplete core upgrade'):
            mg.stopped_clean(self.root/upgrade.STATE)


    def test_nested_bundle_interruption_recovers_manifest_and_files(self):
        upgrade.apply(self.root,self.source,STAMP)
        manifest=self.root/upgrade.BUNDLE_MANIFEST
        before=manifest.read_bytes()
        name='contrib/experimental/worker_runtime.py'
        dst=self.root/upgrade.BASE/name
        old=dst.read_bytes()
        (self.source/name).write_bytes(b'changed worker')
        original=upgrade.save
        def interrupt(path,value):
            original(path,value)
            if path==manifest:
                raise KeyboardInterrupt()
        with patch.object(upgrade,'save',side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                upgrade.apply(self.root,self.source,'20261213-120001-123')
        self.assertNotEqual(manifest.read_bytes(),before)
        self.assertTrue(upgrade.recover(self.root))
        self.assertEqual(manifest.read_bytes(),before)
        self.assertEqual(dst.read_bytes(),old)
        self.assertEqual(self.rc.read_bytes(),self.original)

    def test_nested_bundle_symlink_refused_before_copy(self):
        directory=self.root/upgrade.BASE/'contrib/experimental'
        directory.rmdir()
        outside=self.root/'outside'
        outside.mkdir()
        directory.symlink_to(outside,target_is_directory=True)
        with self.assertRaises(ValueError):
            upgrade.plan(self.root,self.source)
        self.assertEqual(list(outside.iterdir()),[])

if __name__=='__main__': unittest.main()

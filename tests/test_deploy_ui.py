import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import deploy_ui as ui

class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.src=root/'source'
        self.dst=root/'destination'
        self.dst.mkdir()
        self.manifest=self.dst/'scripts/adaptive_sqm/ui-manifest.json'
        self.rel='mvc/test.txt'
        self.rel2='service/test.conf'
        self.legacy=b'legacy version'
        patcher=patch.object(ui,'LEGACY',{self.rel:ui.digest(self.legacy),self.rel2:ui.digest(self.legacy)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for rel in ui.LEGACY:
            (self.src/rel).parent.mkdir(parents=True,exist_ok=True)
            (self.src/rel).write_bytes(b'new version')

    def put(self,rel,data):
        p=self.dst/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(data)

    def test_fresh_and_idempotent(self):
        self.assertEqual(set(ui.deploy(self.src,self.dst,self.manifest)),set(ui.LEGACY))
        self.assertEqual(ui.deploy(self.src,self.dst,self.manifest),[])
        self.assertEqual(self.manifest.stat().st_mode&0o777,0o600)

    def test_adopt_exact_legacy_and_upgrade(self):
        self.put(self.rel,self.legacy)
        ui.deploy(self.src,self.dst,self.manifest)
        (self.src/self.rel).write_bytes(b'next version')
        self.assertEqual(ui.deploy(self.src,self.dst,self.manifest),[self.rel])
        self.assertEqual((self.dst/self.rel).read_bytes(),b'next version')

    def test_conflict_refused_before_writes(self):
        self.put(self.rel2,b'unknown edit')
        with self.assertRaisesRegex(ValueError,'Modified or unrelated'):
            ui.deploy(self.src,self.dst,self.manifest)
        self.assertFalse((self.dst/self.rel).exists())
        self.assertFalse(self.manifest.exists())

    def test_modified_owned_file_refused(self):
        ui.deploy(self.src,self.dst,self.manifest)
        self.put(self.rel,b'locally edited')
        with self.assertRaises(ValueError):
            ui.deploy(self.src,self.dst,self.manifest)

    def test_symlink_parent_refused(self):
        outside=Path(self.tmp.name)/'outside'
        outside.mkdir()
        (self.dst/'mvc').symlink_to(outside,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'Unsafe destination directory'):
            ui.deploy(self.src,self.dst,self.manifest)
        self.assertFalse((outside/'test.txt').exists())

    def test_rollback_on_partial_failure(self):
        self.put(self.rel,self.legacy)
        original=ui.replace_file
        def fail_once(path,data,mode=0o644):
            if path==self.dst/self.rel2:
                raise OSError('simulated write failure')
            original(path,data,mode)
        with patch.object(ui,'replace_file',side_effect=fail_once):
            with self.assertRaises(OSError):
                ui.deploy(self.src,self.dst,self.manifest)
        self.assertEqual((self.dst/self.rel).read_bytes(),self.legacy)
        self.assertFalse(self.manifest.exists())

    def test_failed_or_deferred_activation_retains_receipt(self):
        ui.deploy(self.src,self.dst,self.manifest)
        pending=self.manifest.with_name('ui-activation-pending.json')
        expected=ui.activation_receipt(self.manifest.read_bytes())
        ui.replace_file(pending,expected,0o600)
        with patch.object(ui,'invalidate_caches'),patch.object(ui.subprocess,'run') as run,patch.object(ui,'probe',return_value=False):
            self.assertFalse(ui.activate_configd(pending,expected,defer=True))
            run.assert_not_called()
            with self.assertRaises(RuntimeError):
                ui.activate_configd(pending,expected)
            run.assert_called_once()
            self.assertEqual(pending.read_bytes(),expected)
        with patch.object(ui,'invalidate_caches'),patch.object(ui.subprocess,'run') as run,patch.object(ui,'probe',return_value=True):
            self.assertTrue(ui.activate_configd(pending,expected))
            run.assert_called_once()
        self.assertFalse(pending.exists())

    def test_activation_receipt_must_match_manifest(self):
        ui.deploy(self.src,self.dst,self.manifest)
        pending=self.manifest.with_name('ui-activation-pending.json')
        ui.replace_file(pending,ui.activation_receipt(b'other manifest'),0o600)
        with self.assertRaisesRegex(ValueError,'Invalid UI activation'):
            ui.pending_activation(pending,self.manifest.read_bytes())
        self.assertTrue(pending.exists())

    def test_menu_under_services(self):
        import xml.etree.ElementTree as ET
        root=Path(__file__).resolve().parents[1]/'contrib/opnsense'
        menu=ET.parse(root/'mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml')
        self.assertIsNotNone(menu.find('./Services/AdaptiveSQM/Overview'))
        self.assertIsNone(menu.find('./Firewall/AdaptiveSQM'))

    def test_invalidate_only_exact_cache_files(self):
        root=Path(self.tmp.name)
        current=root/'current'
        legacy=root/'legacy'
        for directory in (current,legacy):
            directory.mkdir()
            for name in ui.CACHE_NAMES:
                (directory/name).write_text('cached')
            (directory/'unrelated.cache').write_text('keep')
        ui.invalidate_caches((current,legacy,root/'missing'))
        for directory in (current,legacy):
            self.assertEqual([p.name for p in directory.iterdir()],['unrelated.cache'])
        ui.invalidate_caches((current,legacy))
        self.assertEqual(ui.CACHE_DIRS,(Path('/var/lib/php/tmp'),Path('/tmp')))

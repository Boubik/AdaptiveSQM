"""Verify generated installation manifest and fixed-source loader in a temp tree."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import upgrade
import install_guard
import supervised_entry as entry
import worker_runtime


class BundleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.uid=os.geteuid()
        self.paths=install_guard.BUNDLE_PATHS
        self.values=upgrade.candidate_core(ROOT)
        for name in self.paths:
            path=self.base/name
            path.parent.mkdir(parents=True,exist_ok=True)
            data,mode=self.values[f'{upgrade.BASE}/{name}']
            path.write_bytes(data)
            path.chmod(mode)
        self.manifest=self.base/install_guard.BUNDLE_MANIFEST
        data,mode=self.values[upgrade.BUNDLE_MANIFEST]
        self.manifest.write_bytes(data)
        self.manifest.chmod(mode)

    def read(self):
        return entry.pinned_sources(self.base,self.uid)

    def test_manifest_matches_exact_candidate_sources(self):
        sources=self.read()
        self.assertEqual(set(sources),{Path(name).stem for name in self.paths})
        doc=json.loads(self.manifest.read_bytes())
        self.assertEqual(doc['files'],{name:hashlib.sha256((self.base/name).read_bytes()).hexdigest()
                                       for name in self.paths})

    def test_changed_source_and_missing_file_refused(self):
        path=self.base/'contrib/experimental/worker_runtime.py'
        path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.read()
        path.unlink()
        with self.assertRaises(OSError):
            self.read()

    def test_wrong_mode_symlink_and_hardlink_refused(self):
        path=self.base/'contrib/experimental/worker_runtime.py'
        original=path.read_bytes()
        path.chmod(0o777)
        with self.assertRaises(ValueError):
            self.read()
        path.unlink()
        other=self.base/'other'
        other.write_bytes(original)
        other.chmod(0o750)
        path.symlink_to(other)
        with self.assertRaises(OSError):
            self.read()
        path.unlink()
        os.link(other,path)
        with self.assertRaises(ValueError):
            self.read()

    def test_manifest_rejects_added_missing_and_duplicate_keys(self):
        raw=self.manifest.read_bytes()
        doc=json.loads(raw)
        for bad in (dict(doc,schema=True),dict(doc,extra=1),
                    dict(doc,files=dict(doc['files'],other='a'*64)),
                    dict(doc,files={}),):
            self.manifest.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                self.read()
        self.manifest.write_bytes(b'{"schema":1,'+raw[1:])
        with self.assertRaises(ValueError):
            self.read()

    def test_loader_uses_pinned_bytes_not_subsequent_disk_change(self):
        path=self.base/'probe.py'
        path.write_text('answer=1')
        loader=entry.PinnedLoader({'probe':(path,b'answer=42')})
        spec=loader.find_spec('probe')
        module=importlib.util.module_from_spec(spec)
        path.write_text('answer=0')
        loader.exec_module(module)
        self.assertEqual(module.answer,42)
        self.assertIsNone(loader.find_spec('unlisted'))

    def test_worker_bootstrap_uses_pinned_controller(self):
        sources=self.read()
        pinned=tuple(sources[name][1].decode('utf-8')
                     for name in ('sqm_controller','controller_channel'))
        with patch.object(worker_runtime,'PINNED_CONTROLLER',pinned), \
                patch.object(worker_runtime,'read_fixed',side_effect=AssertionError('unexpected read')):
            compile(worker_runtime.child_source(),'<worker>','exec')


    def test_complete_pinned_bundle_imports_in_isolated_python(self):
        # The bootstrap is trusted test code. No runtime main or native I/O.
        code=("import runpy,sys; from pathlib import Path; "
              "ns=runpy.run_path(sys.argv[1]); "
              "sources=ns['pinned_sources'](Path(sys.argv[2]),int(sys.argv[3])); "
              "sys.meta_path.insert(0,ns['PinnedLoader'](sources)); "
              "import supervised_runtime,isolated_telemetry,worker_runtime,migration_coordinator; "
              "assert supervised_runtime.Config and isolated_telemetry.Publisher and migration_coordinator.native_operation; "
              "worker_runtime.PINNED_CONTROLLER=tuple(sources[n][1].decode('utf-8') "
              "for n in ('sqm_controller','controller_channel')); "
              "compile(worker_runtime.child_source(),'<worker>','exec')")
        result=subprocess.run([sys.executable,'-I','-S','-B','-c',code,
                str(self.base/'contrib/experimental/supervised_entry.py'),
                str(self.base),str(self.uid)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_recovery_faults_have_fixed_codes_without_exception_text(self):
        for message,code in (
                ('Reload configured pair not restored','reload_pair_not_restored'),
                ('Vendor generation changed under shared lock','vendor_generation_during_lease'),
                ('Vendor generation changed','vendor_generation_changed'),
                ('Unsafe vendor lock directory','vendor_lock_directory_unsafe'),
                ('Stop requested before vendor lease','vendor_lease_stopped'),
                ('Excessive unchanged vendor generations','vendor_generation_budget'),
                ('Vendor reconciliation evidence unavailable','vendor_reconciliation_evidence'),
                ('Clean stop journal changed','local_stop_journal_changed')):
            row=entry.fault_report(ValueError(message))
            self.assertEqual(row['reason'],code)
            self.assertNotIn(message,str(row))
        self.assertEqual(entry.fault_report(ValueError('private config path'))['reason'],'unclassified_fault')


    def test_native_assets_are_digest_pinned_but_never_python_modules(self):
        sources=self.read()
        path,data=sources['native_counter_api']
        self.assertEqual(path.suffix,'.c')
        self.assertIn(b'asqm_read_counters',data)
        loader=entry.PinnedLoader(sources)
        self.assertIsNone(loader.find_spec('native_counter_api'))
        self.assertIsNone(loader.find_spec('native_route_api'))
        self.assertIsNone(loader.find_spec('native_address_api'))
        self.assertIn(b'asqm_read_addresses',sources['native_address_api'][1])
        self.assertIn(b'asqm_route_lookup',sources['native_route_api'][1])
        from types import SimpleNamespace
        with self.assertRaises(ValueError):
            loader.exec_module(SimpleNamespace(__name__='native_counter_api'))
        for module in ('native_library','native_counter_source'):
            self.assertIsNotNone(loader.find_spec(module))
        self.assertIsNotNone(loader.find_spec('native_echo'))
        self.assertIsNotNone(loader.find_spec('native_light'))
        path.write_bytes(data+b'\n')
        with self.assertRaises(ValueError):
            self.read()

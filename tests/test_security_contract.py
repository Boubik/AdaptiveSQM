import configparser
import hashlib
import os
from pathlib import Path
import re
import tempfile
import unittest
import install_guard as guard

ROOT=Path(__file__).resolve().parents[1]

class SecurityContractTests(unittest.TestCase):
    def test_release_marker_matches_runtime(self):
        import adaptive_sqm
        self.assertEqual((ROOT/"RELEASE_VERSION").read_text().strip(),adaptive_sqm.VERSION)

    def test_workflows_pin_actions(self):
        for p in (ROOT/'.github/workflows').glob('*.yml'):
            for line in p.read_text().splitlines():
                if re.search(r'\buses:\s+[^.]',line):
                    self.assertRegex(line,r'uses:\s+[\w./-]+@[a-f0-9]{40}(?:\s+#.*)?$')
        release=(ROOT/'.github/workflows/release.yml').read_text()
        self.assertIn('needs: [test, security]',release)
        self.assertIn("if: github.ref == 'refs/heads/main'",release)

    def test_secret_scan_is_redacted_and_release_gated(self):
        for name in ('ci.yml', 'release.yml'):
            workflow=(ROOT/'.github/workflows'/name).read_text()
            security=workflow.split('  security:\n',1)[1].split('\n  package:',1)[0]
            self.assertIn('fetch-depth: 0',security)
            self.assertIn('go install github.com/zricethezav/gitleaks/v8@v8.24.3',security)
            self.assertIn('GOSUMDB: sum.golang.org',security)
            self.assertIn('git --redact=100 --no-banner --log-opts=--all .',security)
            self.assertNotIn('continue-on-error',security)
            self.assertNotIn('|| true',security)

    def test_secret_scan_exception_is_exact_historical_fingerprint(self):
        entries=[line.strip() for line in (ROOT/'.gitleaksignore').read_text().splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
        # Only these individually reviewed historical lines may be excluded.
        self.assertEqual(entries,[
            'f35761eaf7a2c89006349fd38e2624d21cd1a5cf'
            ':docs/TODO.md:generic-api-key:103',
            '880f9e9b66c20ea5afe5d594d070b71d72281ac9'
            ':rust/beta/manage.py:generic-api-key:26'])
        public = (ROOT/'rust/beta/download/Beta3-lab.pem').read_bytes() if (ROOT/'.git').exists() else None
        if public is not None:
            self.assertTrue(public.startswith(b'-----BEGIN PUBLIC KEY-----'))
            self.assertEqual(hashlib.sha256(public).hexdigest(),
                             '2aac02c14da6e0dfa5ff9bcdfecd05a0081ee557c6e5bc5581fa8667041a5920')
        self.assertFalse((ROOT/'.gitleaks.toml').exists())

    def test_configd_exact_commands(self):
        cfg=configparser.ConfigParser(interpolation=None)
        cfg.read(ROOT/'contrib/opnsense/service/conf/actions.d/actions_adaptivesqm.conf')
        expected={'overview':('overview.py','')}
        expected.update({'overview_'+r:('overview.py '+r,'') for r in ('day','week','month','live')})
        expected.update({'settings_'+r:('management.py '+r,'%s' if r=='save' else '') for r in ('get','save')})
        expected.update({'service_'+r:('management.py '+r,'') for r in ('start','stop','restart')})
        expected.update({'diagnostics_'+r:('diagnostics.py '+r,'') for r in ('doctor','setup','events')})
        self.assertEqual(set(cfg.sections()),set(expected))
        for name,(command,param) in expected.items():
            flags='-E -S -B ' if name.startswith('overview') else ''
            self.assertEqual(cfg[name]['command'],'/usr/local/bin/python3 '+flags+'/usr/local/opnsense/scripts/adaptive_sqm/'+command)
            self.assertEqual(cfg[name]['parameters'],param)
            self.assertEqual(cfg[name]['type'],'script_output')
            self.assertEqual(set(cfg[name]),{'command','parameters','type','message'})

    def test_fresh_and_safe_destinations(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            guard.check(root)
            for name in guard.DIRECTORIES:
                (root/name.lstrip('/')).mkdir(parents=True,exist_ok=True)
            rc=root/'etc/rc.conf.d/adaptive_sqm'
            rc.write_text('adaptive_sqm_enable="YES"\n')
            guard.check(root)
            self.assertEqual(rc.read_text(),'adaptive_sqm_enable="YES"\n')

    def test_reject_unsafe_targets(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            rc=root/'etc/rc.conf.d/adaptive_sqm'
            rc.parent.mkdir(parents=True)
            victim=root/'victim'
            victim.write_text('unchanged')
            for kind in ('symlink','hardlink','fifo','writable'):
                with self.subTest(kind=kind):
                    if kind=='symlink': rc.symlink_to(victim)
                    elif kind=='hardlink': os.link(victim,rc)
                    elif kind=='fifo': os.mkfifo(rc)
                    else:
                        rc.touch()
                        rc.chmod(0o666)
                    with self.assertRaises(ValueError): guard.check(root)
                    rc.unlink()
            self.assertEqual(victim.read_text(),'unchanged')

    def test_reject_unsafe_ancestor_and_backup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            base=root/guard.DIRECTORIES[0].lstrip('/')
            base.mkdir(parents=True)
            base.parent.chmod(0o777)
            with self.assertRaises(ValueError): guard.check(root)
            base.parent.chmod(0o755)
            (base/'unsafe.bak').symlink_to(root/'missing')
            with self.assertRaises(ValueError): guard.check(root)

    def test_all_fixed_runtime_state_paths_refuse_unsafe_install_destinations(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            state=root/'var/db/adaptive_sqm'
            state.mkdir(parents=True)
            victim=root/'outside'
            victim.write_text('unchanged')
            for name in guard.STATE_FILES:
                with self.subTest(name=name):
                    path=state/name
                    path.symlink_to(victim)
                    with self.assertRaises(ValueError):
                        guard.check(root)
                    path.unlink()
                    path.write_text('{}')
                    path.chmod(0o666)
                    with self.assertRaises(ValueError):
                        guard.check(root)
                    path.chmod(0o600)
                    guard.check(root)
                    path.unlink()
            self.assertEqual(victim.read_text(),'unchanged')

    def test_special_mode_bits_refused_on_privileged_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            path=root/'var/db/adaptive_sqm/broker-pending.json'
            path.parent.mkdir(parents=True)
            path.touch()
            for mode in (0o4600,0o2600,0o1600):
                path.chmod(mode)
                with self.assertRaises(ValueError):
                    guard.check(root)

    def test_research_capture_and_cadence_are_not_installed(self):
        import upgrade
        installed={Path(v).name for v in upgrade.target_modes()}
        research={'native_passive_reader.py','native_passive_bpf.c',
                  'passive_sandbox.py','passive_rtt.py','passive_ipv4.py',
                  'passive_capture_batch.py','passive_stream_merge.py',
                  'hybrid_probe_shadow.py','native_echo_shadow.py','native_passive_shadow.py'}
        self.assertFalse(installed & research)
        self.assertFalse({Path(v).name for v in guard.BUNDLE_PATHS} & research)

    def test_pinned_light_bundle_build_and_echo_are_confined_to_adapter(self):
        import ast
        import upgrade
        installed={Path(v).name for v in upgrade.target_modes()}
        self.assertTrue({'native_library.py','native_counter_api.c','native_route_api.c','native_counter_source.py','native_light.py','native_echo.py'}<=installed)
        beta = ('asqm-worker',) if guard.BETA_SHA256 is not None else ()
        self.assertEqual(guard.BUNDLE_ASSETS,('native_counter_api.c','native_route_api.c','native_address_api.c','native_rule_api.c','native_topology_api.c','native_fq_api.c','native_echo_api.c') + beta)
        for relative in ('contrib/experimental/supervised_entry.py',
                         'contrib/experimental/supervised_runtime.py','upgrade.py',
                         'supervise.py'):
            tree=ast.parse((ROOT/relative).read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.Import):
                    self.assertFalse({a.name for a in node.names}&{'native_library','native_counter_source','native_echo'})
                elif isinstance(node,ast.ImportFrom):
                    self.assertNotIn(node.module,('native_library','native_counter_source','native_echo'))
        self.assertNotIn('/usr/bin/cc',(ROOT/'install.sh').read_text())

    def test_installer_ignores_inherited_python_import_overrides(self):
        script=(ROOT/'install.sh').read_text()
        self.assertIn('PATH=/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/sbin:/usr/local/bin\nexport PATH',script)
        launches=re.findall(r'"\$python" ([^\n]+)',script)
        self.assertGreater(len(launches),20)
        for launch in launches:
            self.assertTrue(launch.startswith(('-E -s -B ','-I -B ','-I -S -B ')),launch)

    def test_candidate_package_job_cannot_publish(self):
        workflow=(ROOT/'.github/workflows/ci.yml').read_text()
        if '  candidate-package:' not in workflow:
            self.fail('Missing candidate packaging gate')
        job=workflow.split('  candidate-package:',1)[1]
        self.assertIn('needs: [test, security]',job)
        self.assertIn('contents: read',job)
        self.assertIn('scripts/package_release.sh',job)
        self.assertNotIn('contents: write',job)
        self.assertNotIn('gh release',job)

    def test_installed_sources_are_covered_by_ci_and_release_gates(self):
        import upgrade
        required = {src for src, _ in upgrade.CORE_FILES.values()}
        python_required = {src for src in required if src.endswith('.py')}
        compile_sets = []
        scan_sets = []
        for name in ('ci.yml', 'release.yml'):
            workflow = (ROOT / '.github/workflows' / name).read_text()
            compile_line = re.search(r'^\s*- run: python -m py_compile (.+)$',
                                     workflow, re.M)
            scan_line = re.search(r'^\s*run: python -m bandit --severity-level high -r (.+)$',
                                  workflow, re.M)
            self.assertIsNotNone(compile_line, name)
            self.assertIsNotNone(scan_line, name)
            compiled = set(compile_line.group(1).split())
            scanned = set(scan_line.group(1).split())
            self.assertFalse(python_required - compiled, (name, python_required - compiled))
            self.assertFalse(python_required - scanned, (name, python_required - scanned))
            for path in compiled | scanned:
                self.assertTrue((ROOT / path).is_file(), (name, path))
            compile_sets.append(compiled)
            scan_sets.append(scanned)
        self.assertEqual(*compile_sets)
        self.assertEqual(*scan_sets)

        package = (ROOT / 'scripts/package_release.sh').read_text()
        compile_line = re.search(r'^\s*python3 -m py_compile (.+)$', package, re.M)
        required_line = re.search(r'^\s*for f in (.+); do$', package, re.M)
        self.assertIsNotNone(compile_line)
        self.assertIsNotNone(required_line)
        packaged_compile = set(compile_line.group(1).split())
        packaged_required = set(required_line.group(1).split())
        self.assertEqual(packaged_compile, compile_sets[0])
        # Only the separate lab archive can add this one digest-pinned ELF.
        worker = 'contrib/experimental/asqm-worker'
        self.assertNotIn(worker, packaged_required)
        if guard.BETA_SHA256 is not None:
            import hashlib
            import json
            self.assertEqual(required - packaged_required, {worker})
            self.assertEqual(upgrade.CORE_FILES[f'{upgrade.BASE}/{worker}'], (worker, 0o755))
            digest = hashlib.sha256((ROOT/worker).read_bytes()).hexdigest()
            self.assertEqual(guard.BETA_SHA256, digest)
            self.assertEqual(json.loads((ROOT/'BETA.json').read_text())['worker_sha256'], digest)
            self.assertIn(f'{digest}  {worker}', (ROOT/'BETA.SHA256').read_text().splitlines())
        else:
            self.assertFalse(required - packaged_required, required - packaged_required)
        self.assertFalse(packaged_compile - packaged_required)
        for path in packaged_required:
            self.assertTrue((ROOT / path).is_file(), path)

    def test_last_isolated_stop_receipt_is_explicitly_guarded(self):
        # Keep independent of STATE_FILES iteration so dropping the receipt
        # from the list cannot silently remove its negative test coverage.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / 'var/db/adaptive_sqm/last-isolated-stop.json'
            path.parent.mkdir(parents=True)
            victim = root / 'outside'
            victim.write_text('unchanged')
            for kind in ('symlink', 'hardlink', 'fifo', 'writable', 'special'):
                with self.subTest(kind=kind):
                    if kind == 'symlink':
                        path.symlink_to(victim)
                    elif kind == 'hardlink':
                        os.link(victim, path)
                    elif kind == 'fifo':
                        os.mkfifo(path)
                    else:
                        path.write_text('{}')
                        path.chmod(0o666 if kind == 'writable' else 0o4600)
                    with self.assertRaises(ValueError):
                        guard.check(root)
                    path.unlink()
            path.write_text('{}')
            path.chmod(0o600)
            guard.check(root)
            self.assertEqual(victim.read_text(), 'unchanged')

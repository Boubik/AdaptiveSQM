"""Explicit activation/migration gates; no installed commands or native writes."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import supervised_entry as entry
import supervise


def args(**changes):
    values=dict(runtime='isolated',active=True,duration=0,snapshot_interval=1,
                state_dir='/var/db/adaptive_sqm')
    values.update(changes)
    return argparse.Namespace(**values)


class ActivationTests(unittest.TestCase):
    def test_legacy_default_does_not_require_native_identity_or_path(self):
        supervise.validate_runtime(args(runtime='legacy',active=False))
        self.assertFalse(supervise.select_isolated(args(runtime='legacy'),'legacy',Mock()))

    def test_explicit_isolated_requires_native_installed_supported_settings(self):
        with patch.object(supervise,'__file__','/usr/local/opnsense/scripts/adaptive_sqm/supervise.py'), \
                patch.object(supervise.os,'geteuid',return_value=0), \
                patch('platform.system',return_value='FreeBSD'):
            supervise.validate_runtime(args())
            for changes in (dict(active=False),dict(duration=10),dict(snapshot_interval=2),
                            dict(state_dir='/tmp/other'),dict(runtime='unknown')):
                with self.subTest(changes=changes),self.assertRaises(ValueError):
                    supervise.validate_runtime(args(**changes))
        with self.assertRaises(ValueError):
            supervise.validate_runtime(args())

    def test_binding_and_pending_recovery_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'recovery.json'
            self.assertTrue(supervise.select_isolated(args(),'a'*64,path))
            with self.assertRaises(ValueError):
                supervise.select_isolated(args(),'legacy',path)
            path.symlink_to(Path(tmp)/'missing')
            with self.assertRaises(ValueError):
                supervise.select_isolated(args(),'a'*64,path)

    def test_migration_requires_explicit_reviewed_token(self):
        self.assertEqual(entry.migration_request(['--migration-review']),(None,False))
        self.assertEqual(entry.migration_request(['--migration-commit','a'*64,
            '--reviewed-ownership-scope']),('a'*64,True))
        for argv in ([],['--migration-commit','a'*64],
                     ['--migration-commit','bad','--reviewed-ownership-scope'],
                     ['--migration-review','extra']):
            with self.subTest(argv=argv),self.assertRaises(ValueError):
                entry.migration_request(argv)

    def test_checkout_migration_refuses_before_importing_coordinator(self):
        for argv in (['--migration-review'],['--migration-commit','a'*64,
                                               '--reviewed-ownership-scope']):
            p=subprocess.run([sys.executable,'-I','-S','-B',str(ROOT/
                'contrib/experimental/supervised_entry.py'),*argv],
                capture_output=True,text=True,timeout=5)
            self.assertEqual(p.returncode,2)

    def test_complete_shell_scripts_parse_before_early_exit_tests(self):
        for script in ('install.sh','contrib/freebsd/adaptive_sqm'):
            result=subprocess.run(['/bin/sh','-n',str(ROOT/script)],
                capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_invalid_installer_migration_options_fail_before_native_checks(self):
        for argv in (['--migration-commit='+'a'*64],
                     ['--migration-commit=bad','--reviewed-ownership-scope'],
                     ['--migration-review','--force'],['--reviewed-ownership-scope']):
            p=subprocess.run(['/bin/sh',str(ROOT/'install.sh'),*argv],
                             capture_output=True,text=True,timeout=5)
            self.assertEqual(p.returncode,2)

    def test_rc_has_explicit_legacy_default(self):
        source=(ROOT/'contrib/freebsd/adaptive_sqm').read_text()
        self.assertIn('${adaptive_sqm_runtime:=legacy}',source)
        self.assertIn('if [ "$adaptive_sqm_runtime" = isolated ]; then set -- "$@" --runtime isolated; fi',source)


    def test_main_isolated_launch_failure_never_spawns_legacy_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            for outcome in (1,OSError('fixture launch failure')):
                with self.subTest(outcome=outcome), \
                        patch.object(supervise.sys,'argv',['supervise.py','--active',
                            '--runtime','isolated','--state-dir',tmp]), \
                        patch.object(supervise,'validate_runtime'), \
                        patch.object(supervise.os,'geteuid',return_value=0), \
                        patch.object(supervise,'private_dir',return_value=state), \
                        patch.object(supervise.sqm,'open_lock',return_value=Mock(
                            __enter__=Mock(return_value=Mock()),__exit__=Mock(return_value=False))), \
                        patch.object(supervise.fcntl,'flock'), \
                        patch.object(supervise.sqm,'configure_binding',return_value='a'*64), \
                        patch.object(supervise.sqm,'require_no_reload'), \
                        patch.object(supervise.sqm,'require_setup_finalized'), \
                        patch.object(supervise.signal,'signal'), \
                        patch.object(supervise,'wait_for_shaper',return_value=True), \
                        patch.object(supervise,'wait_online',return_value=True), \
                        patch.object(supervise.sqm,'atomic_json') as status, \
                        patch.object(supervise.sqm,'availability_record'), \
                        patch.object(supervise.sqm,'load_metrics',return_value=None), \
                        patch.object(supervise.subprocess,'Popen') as legacy, \
                        patch.object(supervise,'run_isolated_child') as isolated:
                    if isinstance(outcome,Exception):
                        isolated.side_effect=outcome
                    else:
                        isolated.return_value=outcome
                    self.assertEqual(supervise.main(),1)
                    isolated.assert_called_once()
                    legacy.assert_not_called()
                    self.assertTrue(all(call.args[1]['runtime']=='isolated'
                                        for call in status.call_args_list))


    def test_onestatus_reports_persistent_autostart_not_one_prefix_override(self):
        source=(ROOT/'contrib/freebsd/adaptive_sqm').read_text()
        # Substitute rc.subr only in this test. No native service or filesystem
        # changes. FreeBSD's one* prefix temporarily forces rcvar to YES.
        shim="""load_rc_config() {
    adaptive_sqm_enable=$FIXTURE_ENABLE
    adaptive_sqm_active=YES
    adaptive_sqm_python=/bin/true
}
checkyesno() {
    case "$1" in
        adaptive_sqm_active) [ "$adaptive_sqm_active" = YES ] ;;
        adaptive_sqm_enable) [ "$adaptive_sqm_enable" = YES ] ;;
        adaptive_sqm_configured_enable) [ "$adaptive_sqm_configured_enable" = YES ] ;;
        *) return 1 ;;
    esac
}
check_pidfile() { return 1; }
run_rc_command() {
    adaptive_sqm_enable=YES
    adaptive_sqm_status
}
"""
        for flag,label in (('NO','disabled'),('YES','enabled')):
            with self.subTest(flag=flag):
                script='FIXTURE_ENABLE='+flag+'\n'+source.replace('. /etc/rc.subr',shim,1)
                result=subprocess.run(['/bin/sh','-s','onestatus'],input=script,
                    capture_output=True,text=True,timeout=5)
                self.assertEqual(result.returncode,1,result.stderr)
                self.assertIn('Configured mode: active; autostart: '+label,result.stdout)


    def test_fault_report_classifies_typed_freshness_and_location(self):
        from broker_policy import EvidenceFreshnessExpired
        ns={'EvidenceFreshnessExpired':EvidenceFreshnessExpired}
        exec(compile("def collect():\n    raise EvidenceFreshnessExpired('private')",
                     str(entry.BASE/'contrib/experimental/broker_evidence.py'),'exec'),ns)
        try:
            ns['collect']()
        except EvidenceFreshnessExpired as exc:
            exc.transaction_stage='readback'
            row=entry.fault_report(exc)
        self.assertEqual(row['transaction_stage'],'readback')
        self.assertEqual(row['reason'],'evidence_freshness_expired')
        self.assertEqual(row['module'],'broker_evidence')
        self.assertEqual(row['function'],'collect')
        self.assertEqual(row['line'],2)
        self.assertEqual(row['exception_type'],'EvidenceFreshnessExpired')
        self.assertNotIn('private',str(row))

    def test_fault_report_only_fixed_codes_and_no_exception_details(self):
        for exc,reason in (
            (ValueError('Broker step exceeds approved envelope'),'proposal_step_envelope'),
            (ValueError('Measurement quorum unavailable'),'probe_quorum_lost'),
            (ValueError('secret=/conf/config.xml'),'unclassified_fault'),
            (ValueError('Broker step exceeds approved envelope','secret'),'unclassified_fault'),
            (EOFError('private message'),'ipc_eof'),
            (TimeoutError('private message'),'operation_timeout'),
            (OSError(5,'secret','/conf/config.xml'),'os_error')):
            with self.subTest(reason=reason):
                row=entry.fault_report(exc)
                self.assertEqual(row,dict(schema=1,ok=False,
                    error='isolated_runtime_refused_or_fault',reason=reason))
                self.assertNotIn('secret',str(row))
                self.assertNotIn('/conf/config.xml',str(row))

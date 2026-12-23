import argparse
import base64
import configparser
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
import management as mg

BASE=b'# test settings\nadaptive_sqm_enable="YES"\nadaptive_sqm_active="YES"\nadaptive_sqm_snapshot_interval="3"\nadaptive_sqm_log_interval="10"\n'

class ManagementTests(unittest.TestCase):
    def test_stop_policy_is_scoped_and_session_bound(self):
        from test_setup import config,live
        data=BASE.replace(b'enable="YES"',b'enable="NO"')+b'adaptive_sqm_runtime="isolated"\n'
        with tempfile.TemporaryDirectory() as folder, patch.object(mg,'read_rc',return_value=data):
            state=Path(folder)
            plan=mg.sqm.setup_plan(mg.sqm.persistent_shaper(config()),live())
            mg.sqm.atomic_json(state/'binding.json',mg.sqm.binding_from_plan(plan))
            initial=mg.policy_view(state,data)
            self.assertFalse(initial['enabled'])
            request=dict(operation='stop_policy',enabled=True,revision=initial['revision'])
            mg.set_stop_policy(state,request)
            self.assertTrue(mg.policy_view(state,data)['active'])
            with self.assertRaises(ValueError):
                mg.set_stop_policy(state,request)
            self.assertFalse(mg.policy_view(state,BASE)['active'])
            self.assertIsNone(mg.selected_stop_session(state))
            mg.sqm.atomic_json(state/'status.json',dict(phase='running',version=mg.sqm.VERSION,runtime_session='a'*64))
            self.assertEqual(mg.selected_stop_session(state),('a'*64,mg.policy_view(state,data)['revision']))
            self.assertFalse(mg.policy_view(state,data)['auto_apply'])
            request.update(auto_apply=True,revision=mg.policy_view(state,data)['revision'])
            mg.set_stop_policy(state,request)
            self.assertTrue(mg.policy_view(state,data)['auto_apply'])
            request.pop('auto_apply')
            request.update(enabled=False,revision=mg.policy_view(state,data)['revision'])
            mg.set_stop_policy(state,request)
            self.assertIsNone(mg.selected_stop_session(state))
            mg.sqm.atomic_json(state/'stop-policy.json',dict(enabled=1))
            self.assertIsNone(mg.display_stop_policy(state,data))
            self.assertIsNone(mg.selected_stop_session(state))

    def test_only_explicit_stop_dispatches_after_unlock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as folder, patch.object(mg,'STATE',Path(folder)), \
                patch.object(mg,'os',wraps=mg.os) as system,patch.object(mg.sqm,'private_dir',return_value=Path(folder)), \
                patch.object(mg,'stop',return_value=dict(status='ok')),patch.object(mg,'start',return_value=dict(status='ok')), \
                patch.object(mg,'running',return_value=True),patch.object(mg,'selected_stop_session',return_value=('b'*64,'c'*64)), \
                patch.object(mg,'stop_promotion') as promote,patch('builtins.print'):
            def check(state,session,revision):
                with mg.sqm.open_lock(state/'management.lock') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                return dict(status='ok')
            system.geteuid.return_value=0
            promote.side_effect=check
            with patch.object(mg.sys,'argv',['management','restart']):
                mg.main()
            promote.assert_not_called()
            with patch.object(mg.sys,'argv',['management','stop']):
                mg.main()
            promote.assert_called_once_with(Path(folder),'b'*64,'c'*64)

    def test_save_diagnostics_redacted_and_pending_dominates(self):
        for i in range(4):
            result=mg.subprocess.CompletedProcess([],1,json.dumps(dict(reason='apply_uncertain_'+str(i))))
            self.assertEqual(mg.classify_save(result,True),'step_'+str(i))
        result.stdout='{"reason":"stable_history_required"}'
        self.assertEqual(mg.classify_save(result,False),'unstable')
        self.assertEqual(mg.classify_save(result,True),'uncertain')
        result.stdout='{"reason":["invalid"]}'
        self.assertEqual(mg.classify_save(result,True),'refused')
        result.returncode=0
        result.stdout='{"ok":true,"state":"handoff_completed","resolved_anchor":"promoted_anchor_verified"}'
        self.assertEqual(mg.classify_save(result,False),'verified')
        self.assertEqual(mg.classify_save(result,True),'refused')
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)
            path=state/'last-stop-save.json'
            for code in mg.sqm.STOP_RESULTS:
                mg.sqm.atomic_json(path,dict(schema=1,at=10,code=code))
                self.assertEqual(mg.sqm.stop_result_projection(state,70)['age_seconds'],60)
                self.assertIsNone(mg.sqm.stop_result_projection(state,9))
            mg.sqm.atomic_json(path,dict(schema=1,at=10,code='verified',token='private'))
            self.assertIsNone(mg.sqm.stop_result_projection(state,70))

    def test_missing_active_defaults_observe(self):
        self.assertEqual(mg.settings(b'')['active'],'NO')
        self.assertEqual(mg.settings(BASE)['active'],'YES')
        rc=Path(__file__).resolve().parents[1]/'contrib/freebsd/adaptive_sqm'
        self.assertIn(': ${adaptive_sqm_active:=NO}',rc.read_text())

    def test_read_only_rate_policy_metadata_matches_runtime_defaults(self):
        self.assertEqual(mg.settings(b'')['max_down'],'')
        self.assertEqual(mg.settings(b'')['max_up'],'')
        policy=mg.rate_policy_info()
        self.assertEqual(policy['automatic_max_mbps'],mg.sqm.TECH_MAX)
        self.assertEqual(policy['no_gain_max_seconds'],1800)
        self.assertEqual(policy['native_bandwidth_bits'],32)
        self.assertNotIn('rate_policy',mg.DEFAULTS)
        with self.assertRaises(ValueError):
            mg.validate(dict(mg.DEFAULTS,rate_policy=policy))

    def test_defaults_and_preserve_extra_settings(self):
        values=mg.settings(BASE)
        self.assertEqual(values['snapshot_interval'],'3')
        self.assertEqual(values['profile'],'performance')
        self.assertEqual(values['max_up'],'')
        values['profile']='balanced'
        rendered=mg.render(BASE,values)
        self.assertEqual(mg.settings(rendered),values)
        self.assertIn(b'adaptive_sqm_log_interval="10"',rendered)
        self.assertIn(b'# test settings',rendered)
        self.assertEqual(rendered.count(b'adaptive_sqm_enable='),1)

    def test_reject_shell_syntax_and_duplicate(self):
        for data in (BASE+b'echo foo\n',BASE+b'adaptive_sqm_profile="$(id)"\n',
                     BASE+b'adaptive_sqm_enable=NO\n',BASE+b'bad="a; b"\n'):
            with self.subTest(data=data),self.assertRaises(ValueError):
                mg.settings(data)

    def test_reject_invalid_settings(self):
        for changes in (dict(enable='maybe'),dict(interface='pppoe0;id'),dict(profile='x'),
                        dict(probe_targets='1.1.1.1,1.1.1.1,9.9.9.9'),
                        dict(probe_targets='1.1.1.1, 8.8.8.8,9.9.9.9'),
                        dict(snapshot_interval='6'),dict(min_down='0'),
                        dict(max_up='auto'),dict(min_down='200',max_down='100'),
                        dict(max_down='2001'),dict(min_up='1e2'),dict(extra='x')):
            with self.subTest(changes=changes),self.assertRaises((ValueError,argparse.ArgumentTypeError)):
                mg.validate(dict(mg.DEFAULTS,**changes))

    def test_save_stale_or_running_does_not_write(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            rc=state/'rc'
            rc.write_bytes(BASE)
            request=dict(revision=mg.revision(BASE),settings=mg.settings(BASE))
            with patch.object(mg,'running',return_value=True):
                with self.assertRaisesRegex(ValueError,'Stop the service'):
                    mg.save(request,state,rc)
            with self.assertRaisesRegex(ValueError,'changed'):
                mg.save(dict(request,revision='bad'),state,rc)
            self.assertEqual(rc.read_bytes(),BASE)

    def test_save_requires_no_journal_and_locks(self):
        import fcntl
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            rc=state/'rc'
            rc.write_bytes(BASE)
            request=dict(revision=mg.revision(BASE),settings=dict(mg.settings(BASE),profile='balanced'))
            with patch.object(mg,'running',return_value=False),patch.object(mg.sqm,'WRITER_LOCK',str(state/'writer.lock')):
                (state/'recovery.json').touch()
                with self.assertRaisesRegex(ValueError,'journal'):
                    mg.save(request,state,rc)
                (state/'recovery.json').unlink()
                with open(state/'supervisor.lock','a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    with self.assertRaises(BlockingIOError):
                        mg.save(request,state,rc)
                self.assertEqual(mg.save(request,state,rc)['status'],'ok')
                self.assertEqual(mg.settings(rc.read_bytes())['profile'],'balanced')
                self.assertEqual(rc.stat().st_mode&0o777,0o600)

    def test_start_preflight_and_no_automatic_retry(self):
        import subprocess
        with patch.object(mg,'stopped_clean'),patch.object(mg.sqm,'require_setup_finalized'),patch.object(mg,'read_rc',return_value=BASE),patch.object(mg,'run_service',return_value=subprocess.CompletedProcess([],1)) as run:
            with self.assertRaisesRegex(ValueError,'Doctor'):
                mg.start(Path('/unused'))
            run.assert_called_once_with('onedoctor')

    def test_stop_unknown_state_does_not_call_stop(self):
        import subprocess
        with patch.object(mg,'run_service',return_value=subprocess.CompletedProcess([],2,'','')) as run:
            with self.assertRaisesRegex(RuntimeError,'uncertain'):
                mg.stop(Path('/unused'))
            run.assert_called_once_with('onestatus')

    def test_payload_and_acl(self):
        self.assertEqual(mg.decode(base64.b64encode(b'{"x":1}').decode()),{'x':1})
        with self.assertRaises(ValueError): mg.decode('x;id')
        root=Path(__file__).resolve().parents[1]/'contrib/opnsense'
        acl=ET.parse(root/'mvc/app/models/OPNsense/AdaptiveSQM/ACL/ACL.xml')
        monitor={p.text for p in acl.findall('./page-firewall-adaptivesqm-overview/patterns/pattern')}
        manage={p.text for p in acl.findall('./page-services-adaptivesqm-management/patterns/pattern')}
        self.assertFalse(monitor&manage)
        self.assertEqual(manage,{'ui/adaptivesqm/index/settings'}|{'api/adaptivesqm/management/'+x for x in ('get','save','start','stop','restart')})
        self.assertFalse(any('*' in p for p in manage))
        c=configparser.ConfigParser(interpolation=None)
        c.read(root/'service/conf/actions.d/actions_adaptivesqm.conf')
        self.assertEqual(c['settings_save']['parameters'],'%s')
        for action in ('settings_get','service_start','service_stop','service_restart'):
            self.assertEqual(c[action]['parameters'],'')

    def test_reject_unsafe_rc_and_json(self):
        for data in (BASE+b'PATH=/tmp\n',BASE+b'# comment\x00\n',
                     BASE+b'adaptive_sqm_profile=performance\r\n',
                     BASE+b'adaptive_sqm_profile=performance\v\n'):
            with self.subTest(data=data),self.assertRaises(ValueError):
                mg.parse_rc(data)
        for raw in (b'{"settings":{"profile":"a","profile":"b"}}',b'{"x":NaN}',b'{"x":Infinity}'):
            with self.assertRaises(ValueError):
                mg.decode(base64.b64encode(raw).decode())

    def test_no_follow_rc_and_lock(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            target=root/'protected'
            target.write_bytes(BASE)
            p=root/'rc'
            p.symlink_to(target)
            with self.assertRaises(OSError): mg.read_rc(p)
            with self.assertRaises(OSError): mg.sqm.open_lock(p)
            p.unlink()
            os.link(target,p)
            with self.assertRaises(ValueError): mg.read_rc(p)
            with self.assertRaises(ValueError): mg.sqm.open_lock(p)
            p.unlink()
            p.touch(mode=0o600)
            p.chmod(0o666)
            with self.assertRaises(ValueError): mg.read_rc(p)
            with self.assertRaises(ValueError): mg.sqm.open_lock(p)
            p.unlink()
            with mg.sqm.open_lock(p) as f:
                self.assertEqual(p.stat().st_mode&0o777,0o600)
            self.assertEqual(target.read_bytes(),BASE)


    def test_diagnostic_rc_inspection_does_not_relax_model_equivalence(self):
        for runtime in ('legacy','isolated'):
            data=BASE+b'adaptive_sqm_runtime="'+runtime.encode()+b'"\n'
            self.assertFalse(mg.diagnostic_rc_options(data))
            self.assertTrue(mg.custom_rc_options(data))
        for extra in (b'adaptive_sqm_runtime=unknown\n',
                      b'adaptive_sqm_python=/tmp/python\n',
                      b'adaptive_sqm_unknown=YES\n'):
            self.assertTrue(mg.diagnostic_rc_options(BASE+extra))
        with self.assertRaises(ValueError):
            mg.diagnostic_rc_options(BASE+b'adaptive_sqm_enable=NO\n')


    def test_apply_restart_validates_before_stopping_and_preserves_runtime(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            rc=state/'rc'
            data=BASE.replace(b'interval="3"',b'interval="1"')+b'adaptive_sqm_runtime="isolated"\n'
            rc.write_bytes(data)
            request=dict(operation='apply_restart',revision=mg.revision(data),
                         settings=dict(mg.settings(data),profile='balanced'))
            order=[]
            def stop(_):
                order.append('stop')
            def save(payload,_,path):
                order.append('save')
                self.assertEqual(path,rc)
                rc.write_bytes(mg.render(data,payload['settings']))
            def start(_):
                order.append('start')
            with patch.object(mg,'running',return_value=True), \
                    patch.object(mg.sqm,'require_setup_finalized'), \
                    patch.object(mg,'stop',side_effect=stop), \
                    patch.object(mg,'save',side_effect=save), \
                    patch.object(mg,'start',side_effect=start):
                for invalid in (dict(request,revision='stale'),dict(request,operation='other'),
                                dict(request,settings=dict(request['settings'],snapshot_interval='2')),
                                dict(request,settings=dict(request['settings'],active='NO'))):
                    with self.assertRaises(ValueError):
                        mg.apply_restart(invalid,state,rc)
                self.assertEqual(order,[])
                self.assertEqual(mg.apply_restart(request,state,rc)['status'],'ok')
                self.assertEqual(order,['stop','save','start'])
                self.assertIn(b'adaptive_sqm_runtime="isolated"',rc.read_bytes())

    def test_apply_restart_retained_recovery_blocks_save_and_start(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            rc=state/'rc'
            rc.write_bytes(BASE)
            request=dict(operation='apply_restart',revision=mg.revision(BASE),
                         settings=dict(mg.settings(BASE),profile='balanced'))
            def stop(_):
                (state/'recovery.json').touch()
            with patch.object(mg,'running',side_effect=[True,False]), \
                    patch.object(mg.sqm,'require_setup_finalized'), \
                    patch.object(mg,'stop',side_effect=stop),patch.object(mg,'start') as start:
                result=mg.apply_restart(request,state,rc)
                self.assertEqual(result['status'],'failed')
                self.assertIn('not confirmed saved',result['message'])
                self.assertEqual(rc.read_bytes(),BASE)
                self.assertTrue((state/'recovery.json').exists())
                start.assert_not_called()

    def test_apply_restart_start_failure_reports_saved_without_retry(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            rc=state/'rc'
            rc.write_bytes(BASE)
            request=dict(operation='apply_restart',revision=mg.revision(BASE),
                         settings=dict(mg.settings(BASE),profile='balanced'))
            with patch.object(mg,'running',side_effect=[True,False,False]), \
                    patch.object(mg.sqm,'require_setup_finalized'), \
                    patch.object(mg.sqm,'WRITER_LOCK',str(state/'writer.lock')), \
                    patch.object(mg,'stop'),patch.object(mg,'start',side_effect=ValueError('doctor')) as start:
                result=mg.apply_restart(request,state,rc)
                self.assertEqual(result['status'],'failed')
                self.assertIn('Settings saved; start not confirmed',result['message'])
                self.assertEqual(mg.settings(rc.read_bytes())['profile'],'balanced')
                start.assert_called_once_with(state)

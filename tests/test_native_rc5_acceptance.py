"""Acceptance runner orchestration; no subprocess or native calls in tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_rc5_acceptance as gate


class AcceptanceTests(unittest.TestCase):
    def test_default_plan_never_installs_or_provisions(self):
        rows=list(gate.commands('nobody',False))
        by_name={row[0]:row[1] for row in rows}
        self.assertEqual(by_name['installation_plan'],('/bin/sh','install.sh','--check'))
        self.assertIn('--projection-only',by_name['measurement_profile'])
        self.assertNotIn('--projection-only',dict((r[0],r[1]) for r in
                         gate.commands('nobody',True))['measurement_profile'])
        self.assertEqual(len(rows),len(by_name))
        for _,argv,_,timeout in rows:
            self.assertLessEqual(timeout,90)
            self.assertNotIn('--provision-identity',argv)

    def test_boot_capability_gate_is_explicit_and_read_only(self):
        import native_boot_capability as capability
        from unittest.mock import Mock
        self.assertNotIn('boot_recovery_capability',{r[0] for r in gate.commands('nobody',False)})
        rows={r[0]:r for r in gate.commands('nobody',True,True)}
        self.assertEqual(rows['boot_recovery_capability'][1][-1],'scripts/native_boot_capability.py')
        for values,ok,supported in ((['a'*64,'a'*64],True,True),
                                    (['a'*64,'b'*64],False,True),
                                    ([None,None],False,False)):
            result=capability.collect(Mock(side_effect=values))
            self.assertEqual(result['ok'],ok)
            self.assertEqual(result['boot_id_supported'],supported)
            self.assertFalse(result['production_authorization'])
            self.assertNotIn('a'*64,str(result))

    def test_success_never_authorizes_production(self):
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'run_one',return_value={'ok':True}):
            result=gate.collect('nobody')
        self.assertTrue(result['ok'])
        self.assertFalse(result['production_authorization'])
        self.assertTrue(result['integrity']['unchanged'])

    def test_first_failure_stops_fixtures_but_checks_health_and_integrity(self):
        with patch.object(gate.native_integrity,'collect',return_value={}) as capture, \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'run_one',side_effect=[{'ok':True},{'ok':False},
                                                       {'ok':True}]) as run:
            result=gate.collect('nobody')
        self.assertFalse(result['ok'])
        self.assertEqual(run.call_count,3)
        self.assertEqual(capture.call_count,2)
        self.assertTrue(result['checks']['health_after']['ok'])

    def test_integrity_drift_invalidates_success(self):
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':['config/full']}), \
                patch.object(gate,'run_one',return_value={'ok':True}):
            result=gate.collect('nobody')
        self.assertFalse(result['ok'])
        self.assertFalse(result['integrity']['unchanged'])


    def test_stopped_mode_checks_state_without_health_or_start(self):
        state=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'stopped_state',return_value=state) as check, \
                patch.object(gate,'health') as health, \
                patch.object(gate,'run_one',return_value={'ok':True}) as run:
            result=gate.collect('nobody',stopped=True)
        self.assertTrue(result['ok'])
        self.assertFalse(result['production_authorization'])
        self.assertEqual(result['service_mode'],'stopped')
        self.assertEqual(check.call_count,run.call_count+2)
        self.assertNotIn('fingerprint',result['checks']['stopped_before'])
        health.assert_not_called()

    def test_stopped_mode_refuses_uncertain_initial_state(self):
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate,'stopped_state',return_value={'ok':False}), \
                patch.object(gate,'run_one') as run:
            result=gate.collect('nobody',stopped=True)
        self.assertFalse(result['ok'])
        run.assert_not_called()

    def test_stopped_mode_aborts_on_native_drift(self):
        state=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        changed=dict(state,fingerprint='b'*64)
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'stopped_state',side_effect=[state,state,changed,changed]), \
                patch.object(gate,'run_one',return_value={'ok':True}) as run:
            result=gate.collect('nobody',stopped=True)
        self.assertFalse(result['ok'])
        self.assertFalse(result['checks']['stopped_after']['ok'])
        self.assertFalse(result['checks']['stopped_drift']['ok'])
        plan=list(gate.commands('nobody',False))
        window=result['checks']['stopped_drift']
        self.assertEqual(window['last_completed_check'],plan[0][0])
        self.assertEqual(window['next_check'],plan[1][0])
        self.assertEqual(gate.compact_report(result)['failed_checks']['stopped_drift'],window)
        self.assertNotIn('fingerprint',window)
        run.assert_called_once()


    def test_compact_live_profile_is_explicit_and_not_used_by_projection_only(self):
        default={r[0]:r[1] for r in gate.commands('nobody',False)}
        live={r[0]:r[1] for r in gate.commands('nobody',True)}
        self.assertNotIn('measurement_profile_compact',default)
        self.assertIn('test_controller.py',default)
        self.assertEqual(live['measurement_profile_compact'][-1],'--compact-poll')
        self.assertNotIn('--compact-poll',live['measurement_profile'])
        self.assertIn('--projection-only',default['measurement_profile'])

    def test_development_plan_is_explicit_and_includes_new_regressions(self):
        self.assertNotIn('test_virtual_restart_learning.py',
            {r[0] for r in gate.commands('nobody',False)})
        plan={r[0] for r in gate.commands('nobody',True,True,True)}
        self.assertTrue(set(gate.DEVELOPMENT_TESTS)<=plan)
        self.assertIn('measurement_profile_compact',plan)
        self.assertIn('boot_recovery_capability',plan)
        self.assertIn('measurement_profile_lean',plan)
        with self.assertRaises(ValueError):
            gate.collect('nobody',development=True)

    def test_development_suite_never_authorizes_and_propagates_shadow_failure(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        for passed in (True,False):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':True}) as run, \
                    patch.object(gate.shadows,'run',return_value={'ok':passed,'stages':[]}) as shadow:
                result=gate.collect('nobody',True,True,True,development=True)
                self.assertTrue(shadow.call_args.kwargs['guard']())
                self.assertIn('scripts/native_owned_rotation.py',run.call_args.args[0])
                self.assertTrue(any('scripts/native_counter_epochs.py' in call.args[0] and
                    '--with-echo' in call.args[0] for call in run.call_args_list))
            # A nominal success without actual stage results must fail.
            self.assertFalse(result['ok'])
            self.assertTrue(result['core_ok'])
            self.assertFalse(result['experimental_ok'])
            self.assertEqual(result['summary']['core']['not_run'],0)
            self.assertEqual(result['summary']['experimental']['not_run'],len(gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES))
            self.assertFalse(result['production_authorization'])
            self.assertTrue(shadow.call_args.kwargs['include_latency'])
            self.assertTrue(shadow.call_args.kwargs['include_profiles'])
            self.assertTrue(shadow.call_args.kwargs['continue_on_failure'])
            self.assertEqual(shadow.call_args.kwargs['sandbox_user'],'nobody')

    def test_core_failure_skips_experimental_suite(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                patch.object(gate,'stopped_state',return_value=initial), \
                patch.object(gate,'run_one',return_value={'ok':False}), \
                patch.object(gate.shadows,'run') as shadow:
            result=gate.collect('nobody',True,True,True,development=True)
        self.assertFalse(result['ok'])
        self.assertTrue(result['native_shadows']['not_run'])
        shadow.assert_not_called()

    def test_child_json_duplicate_nonfinite_and_wrong_schema_never_pass(self):
        import subprocess
        for output in (b'{"schema":1,"ok":true,"ok":true}',
                       b'{"schema":1,"ok":true,"x":1e999}',
                       b'{"schema":true,"ok":true}',b'{"schema":2,"ok":true}'):
            with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                    [],0,output,b'')):
                self.assertFalse(gate.run_one(('fixture',),True,1)['ok'])
        output=b'{"schema":1,"ok":true,"cases":{"lean_worker_hint_revocation":{"match":true,"private":"discard"}}}'
        with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess([],0,output,b'')):
            row=gate.run_one(('fixture',),True,1)
        self.assertTrue(row['ok'])
        self.assertEqual(row['cases'],{'lean_worker_hint_revocation':True})
        self.assertNotIn('discard',str(row))

    def test_shadow_guard_refuses_integrity_drift_even_if_shaper_same(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        def shadows(**kw):
            self.assertFalse(kw['guard']())
            return {'ok':False,'stages':[]}
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={'changed':['pf_rules']}), \
                patch.object(gate,'stopped_state',return_value=initial), \
                patch.object(gate,'run_one',return_value={'ok':True}), \
                patch.object(gate.shadows,'run',side_effect=shadows):
            row=gate.collect('nobody',True,True,True,development=True)
        self.assertFalse(row['ok'])
        self.assertFalse(row['integrity']['unchanged'])

    def test_native_ownership_report_requires_exact_counts_and_no_activation(self):
        import json
        import subprocess
        argv=('python','-B','scripts/native_owned_rotation.py','--fixture-user','nobody')
        fields=dict(samples=45,workers=3,rotations=2,virtual_writes=0,
                    owned_worker_observations=3,native_observations=5,counter_parity_checks=5)
        row=dict(schema=1,ok=True,production_authorization=False,native_backend_active=False,**fields)
        for changes in ({},dict(workers=2),dict(virtual_writes=False),dict(native_observations=4),
                        dict(counter_parity_checks=True),dict(native_backend_active=True)):
            with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                    [],0,json.dumps(dict(row,**changes)).encode(),b'')):
                result=gate.run_one(argv,True,90)
            self.assertEqual(result['ok'],not changes)
            self.assertEqual(result.get('native_ownership'),fields if not changes else None)
        with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                [],0,b'{"schema":1,"ok":true}',b'')):
            self.assertFalse(gate.run_one(argv,True,90)['ok'])
        compact=gate.compact_report(dict(checks={'native_owned_rotation':{
            'ok':True,'native_ownership':fields,'private':'discard'}}))
        self.assertEqual(compact['native_ownership'],dict(ok=True,native_ownership=fields))
        self.assertNotIn('discard',str(compact))

    def test_native_epoch_report_requires_complete_paired_evidence(self):
        import json
        import subprocess
        argv=('python','-B','scripts/native_counter_epochs.py','--epochs','3','--with-echo')
        fields=dict(epochs=3,retired_epochs=3,native_reads=6,cli_parity_checks=6,
                    owner_build_contexts=1,probe_rounds=3,echo_enabled=True)
        row=dict(schema=1,ok=True,production_authorization=False,native_backend_active=False,**fields)
        for changes in ({},dict(epochs=2),dict(retired_epochs=2),dict(native_reads=5),
                        dict(cli_parity_checks=5),dict(owner_build_contexts=True),
                        dict(probe_rounds=2),dict(echo_enabled=False),dict(echo_enabled=1),
                        dict(production_authorization=True),dict(ok=False)):
            with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                    [],0,json.dumps(dict(row,**changes)).encode(),b'')):
                result=gate.run_one(argv,True,90)
            self.assertEqual(result['ok'],not changes)
            self.assertEqual(result.get('native_epochs'),fields if not changes else None)
        compact=gate.compact_report(dict(checks={'native_counter_epochs':{
            'ok':True,'native_epochs':fields,'private':'discard'}}))
        self.assertEqual(compact['native_epochs'],dict(ok=True,native_epochs=fields))
        self.assertNotIn('discard',str(compact))

    def test_acceptance_children_use_fixed_environment_and_no_stdin(self):
        import subprocess
        plan=list(gate.commands('nobody',True,True,True))
        for _,argv,_,_ in plan:
            if argv[0]==gate.sys.executable:
                self.assertEqual(argv[1:4],('-E','-s','-B'))
        with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                [],0,b'{"schema":1,"ok":true}',b'')) as run:
            self.assertTrue(gate.run_one(('fixture',),True,90)['ok'])
        self.assertEqual(run.call_args.kwargs['stdin'],subprocess.DEVNULL)
        self.assertIs(run.call_args.kwargs['close_fds'],True)
        self.assertNotIn('PYTHONPATH',run.call_args.kwargs['env'])

    def test_explicit_fixture_activation_claim_is_never_accepted(self):
        import json
        import subprocess
        for key in ('production_authorization','native_backend_active'):
            for value in (True,0,None,'false'):
                data=dict(schema=1,ok=True)
                data[key]=value
                with patch.object(gate.subprocess,'run',return_value=subprocess.CompletedProcess(
                        [],0,json.dumps(data).encode(),b'')):
                    self.assertFalse(gate.run_one(('fixture',),True,1)['ok'])

    def test_candidate_suite_runs_all_core_but_no_live_research(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                patch.object(gate,'stopped_state',return_value=initial), \
                patch.object(gate,'run_one',return_value={'ok':True}) as run, \
                patch.object(gate.shadows,'run') as shadow:
            result=gate.collect('nobody',True,True,True,development=True,candidate_only=True)
        self.assertTrue(result['ok'])
        self.assertTrue(result['core_ok'])
        self.assertIsNone(result['experimental_ok'])
        self.assertTrue(result['native_shadows']['intentionally_omitted'])
        self.assertEqual(result['summary']['experimental']['not_run'],len(gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES))
        self.assertEqual(run.call_count,result['summary']['core']['passed'])
        self.assertEqual(run.call_count,len(list(gate.commands('nobody',True,True,True))))
        self.assertTrue(all('scripts/native_owned_rotation.py' not in call.args[0] and
            'scripts/native_counter_epochs.py' not in call.args[0] for call in run.call_args_list))
        shadow.assert_not_called()

    def test_full_suite_requires_every_experimental_stage(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        stages=[dict(stage=name,ok=True) for name,_,_ in gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES]
        for rows,expected in ((stages,True),(stages[:-1],False),
                              (stages[:-1]+[dict(stage=stages[-1]['stage'],ok=False)],False),
                              (stages+[stages[0]],False),
                              (stages+[dict(stage='final_state',ok=False)],False),
                              (stages+[dict(stage='unexpected',ok=True)],False),
                              (list(reversed(stages)),False),
                              (stages[:-1]+[dict(stage=stages[-1]['stage'],ok=1)],False),
                              (stages+[None],False),(None,False),({},False)):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':True}), \
                    patch.object(gate.shadows,'run',return_value=dict(ok=True,stages=rows)):
                result=gate.collect('nobody',True,True,True,development=True)
            self.assertEqual(result['ok'],expected)
            self.assertEqual(result['experimental_ok'],expected)
            self.assertTrue(result['core_ok'])
            compact=gate.compact_report(result)
            self.assertEqual(compact['ok'],expected)
            if rows is None or type(rows) is not list:
                self.assertEqual(compact['experimental_error'],'invalid_stage_sequence')
                self.assertEqual(compact['experimental_stages'],[])

    def test_candidate_suite_never_bypasses_integrity_or_failed_core(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        for passed,delta in ((False,[]),(True,['pf_rules'])):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':delta}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':passed}):
                result=gate.collect('nobody',True,True,True,development=True,candidate_only=True)
            self.assertFalse(result['ok'])
            self.assertFalse(result['core_ok'])

    def test_source_pin_checks_head_clean_status_and_version(self):
        import subprocess
        from unittest.mock import Mock
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'RELEASE_VERSION').write_text(gate.sqm.VERSION+'\n')
            expected='a'*40
            good=[str(root.resolve()).encode()+b'\n',expected.encode()+b'\n',b'']
            for values,ok in ((good,True),([good[0],b'b'*40+b'\n',b''],False),
                              ([good[0],good[1],b'?? unexpected.py\n'],False)):
                run=Mock(side_effect=[subprocess.CompletedProcess([],0,v,b'') for v in values])
                if ok:
                    self.assertEqual(gate.source_check(expected,root=root,run=run)['source_commit'],expected)
                    self.assertEqual(run.call_count,3)
                    for call in run.call_args_list:
                        self.assertEqual(call.args[0][0],'/usr/local/bin/git')
                        self.assertTrue(call.kwargs['check'])
                        self.assertEqual(call.kwargs['env']['GIT_OPTIONAL_LOCKS'],'0')
                else:
                    with self.assertRaises(ValueError):
                        gate.source_check(expected,root=root,run=run)

    def test_source_pin_mismatch_prevents_any_native_checks(self):
        with patch.object(gate,'source_check',side_effect=ValueError('fixture')), \
                patch.object(gate.native_integrity,'collect') as capture, \
                patch.object(gate,'run_one') as run:
            row=gate.collect('nobody',expected_source='a'*40)
        self.assertFalse(row['ok'])
        self.assertFalse(row['checks']['source_before']['ok'])
        capture.assert_not_called()
        run.assert_not_called()

    def test_source_changed_after_fixtures_invalidates_core_acceptance(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        with patch.object(gate,'source_check',side_effect=[dict(ok=True),ValueError('fixture')]), \
                patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                patch.object(gate,'stopped_state',return_value=initial), \
                patch.object(gate,'run_one',return_value={'ok':True}):
            row=gate.collect('nobody',True,True,True,development=True,candidate_only=True,
                             expected_source='a'*40)
        self.assertTrue(row['integrity']['unchanged'])
        self.assertFalse(row['core_ok'])
        self.assertFalse(row['ok'])
        self.assertFalse(row['checks']['source_after']['ok'])


    def test_compact_report_preserves_failure_and_measurements(self):
        row=dict(schema=1,ok=False,core_ok=True,experimental_ok=False,
                 production_authorization=False,integrity=dict(unchanged=True),
                 summary=dict(core=dict(passed=71),experimental=dict(failed=1)),
                 checks=dict(good=dict(ok=True),bad=dict(ok=False,error='fixture_refused'),
                             measurement_profile_lean=dict(ok=True,samples=20,
                                 measurement_combined_cpu_ms=4828,observations=dict(idle=5))),
                 native_shadows=dict(stages=[dict(stage='topology',ok=False,
                                               failed_stage='compile',irrelevant='omit')]))
        report=gate.compact_report(row)
        self.assertFalse(report['ok'])
        self.assertTrue(report['core_ok'])
        self.assertFalse(report['experimental_ok'])
        self.assertFalse(report['production_authorization'])
        self.assertEqual(report['summary'],row['summary'])
        self.assertEqual(report['failed_checks'],{'bad':row['checks']['bad']})
        self.assertEqual(report['measurements']['measurement_profile_lean']['samples'],20)
        self.assertEqual(report['experimental_stages'],
                         [dict(stage='topology',ok=False,failed_stage='compile')])
        self.assertNotIn('checks',report)

    def test_compact_report_keeps_early_source_failure(self):
        row=dict(schema=1,ok=False,production_authorization=False,
                 checks=dict(source_before=dict(ok=False,error='candidate_source_not_verified')))
        report=gate.compact_report(row)
        self.assertFalse(report['ok'])
        self.assertEqual(report['failed_checks'],row['checks'])
        self.assertNotIn('core_ok',report)
        self.assertNotIn('integrity',report)


    def test_compact_preserves_echo_and_passive_quality_metrics(self):
        echo=dict(stage='echo',ok=True,samples=10,matching_quorum_samples=9,
            paired_replies=28,target_comparison=[dict(slot=1,paired=9)],
            idle_cadence=dict(active_cycles=10,skipped_cycles=10))
        passive=dict(stage='passive',ok=True,samples=40,accepted_headers=10,
            windows_with_fresh_coverage=4,reference_quorum_rounds=39,
            paired_fresh_windows=4,reference_quorum_without_fresh_pair=35)
        out=gate.compact_report(dict(native_shadows=dict(stages=[echo,passive])))
        self.assertEqual(out['experimental_stages'],[echo,passive])


    def test_compact_isolation_retains_pre_capsicum_observations_without_overclaim(self):
        permissions=dict(config_xml_read_access=False,configd_socket_write_access=True,
                         installed_code_write_access=False)
        row=dict(checks=dict(native_isolation=dict(ok=True,observations=permissions)))
        out=gate.compact_report(row)['isolation']
        self.assertTrue(out['ok'])
        self.assertEqual(out['pre_capsicum_permissions'],permissions)
        self.assertIn('before Capsicum',out['note'])
        for invalid in (dict(permissions,private='hidden'),dict(permissions,configd_socket_write_access=1)):
            self.assertIsNone(gate.isolation_projection(dict(ok=True,observations=invalid))['pre_capsicum_permissions'])
        self.assertFalse(gate.isolation_projection(dict(ok=False))['ok'])
        self.assertIn('test_history.py',gate.TESTS)

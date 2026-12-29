"""Acceptance runner orchestration; no subprocess or native calls in tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_rc5_acceptance as gate


class AcceptanceTests(unittest.TestCase):
    def test_failed_module_exports_only_numeric_footer(self):
        argv=('python','-B','-m','unittest','discover')
        for footer,want in [(b'failures=1, errors=2, skipped=1',dict(failures=1,errors=2)),
                            (b'errors=9999999',{}),(b'unexpected successes=1',dict(unexpected_successes=1))]:
            raw=b'FAIL: sensitive/path\nRan 4 tests in 0.1s\nFAILED ('+footer+b')\n'
            with patch.object(gate.subprocess,'run',return_value=gate.subprocess.CompletedProcess(argv,1,b'',raw)):
                row=gate.run_one(argv,False,1)
            row.pop('elapsed_seconds')
            self.assertEqual(row,dict(ok=False,exit_code=1,tests_run=4,**want))

    def test_busy_lease_explains_stopped_refusal_without_private_paths(self):
        with patch.object(gate,'stopped_lease',side_effect=BlockingIOError('/secret')):
            row=gate.stopped_state()
        self.assertFalse(row['ok'])
        self.assertEqual(row['failure_code'],'lifecycle_lock_busy')
        self.assertNotIn('/secret',str(row))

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
                    patch.object(gate,'run_one',return_value={'ok':True}), \
                    patch.object(gate.shadows,'run',return_value={'ok':passed,'stages':[]}) as shadow:
                result=gate.collect('nobody',True,True,True,development=True)
                self.assertTrue(shadow.call_args.kwargs['guard']())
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
        shadow.assert_not_called()

    def test_full_suite_requires_every_experimental_stage(self):
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        stages=[dict(stage=name,ok=True) for name,_,_ in gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES]
        for rows,expected in ((stages,True),(stages[:-1],False),
                              (stages[:-1]+[dict(stage=stages[-1]['stage'],ok=False)],False)):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':True}), \
                    patch.object(gate.shadows,'run',return_value=dict(ok=True,stages=rows)):
                result=gate.collect('nobody',True,True,True,development=True)
            self.assertEqual(result['ok'],expected)
            self.assertEqual(result['experimental_ok'],expected)
            self.assertTrue(result['core_ok'])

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
            good=[str(root.resolve()).encode()+b'\n',expected.encode()+b'\n',b'',b'H RELEASE_VERSION\0H script.py\0']
            for values,ok in ((good,True),([good[0],b'b'*40+b'\n',b''],False),
                              ([good[0],good[1],b'?? unexpected.py\n'],False)):
                run=Mock(side_effect=[subprocess.CompletedProcess([],0,v,b'') for v in values])
                if ok:
                    self.assertEqual(gate.source_check(expected,root=root,run=run)['source_commit'],expected)
                    self.assertEqual(run.call_count,4)
                    self.assertEqual(run.call_args.args[0][-3:],('ls-files','-v','-z'))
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

    def test_isolated_stop_regressions_required_in_both_acceptance_plans(self):
        for development in (False,True):
            rows=[r for r in gate.commands('nobody',True,True,development)
                  if r[0]=='test_isolated_stop.py']
            self.assertEqual(len(rows),1)
            _,argv,report_json,timeout=rows[0]
            self.assertEqual(argv[-3:],('tests','-p','test_isolated_stop.py'))
            self.assertFalse(report_json)
            self.assertEqual(timeout,90)

    def test_unittest_discovery_requires_nonempty_execution_and_success_summary(self):
        import subprocess
        argv=(sys.executable,'-B','-m','unittest','discover','-s','tests','-p','test_fixture.py')
        for code,stderr,ok,count,skipped in (
                (0,b'Ran 0 tests in 0.000s\n\nOK\n',False,0,None),
                (0,b'',False,0,None),
                (0,b'Ran 2 tests in 0.001s\n\nOK (skipped=2)\n',False,2,2),
                (0,b'Ran 2 tests in 0.001s\n\nOK (skipped=1)\n',True,2,1),
                (0,b'Ran 1 test in 0.001s\n\nOK\n',True,1,0),
                (0,b'Ran 1 test in 0.001s\n',False,1,None),
                (0,b'Ran 1 test in 0.001s\nRan 1 test in 0.002s\nOK\n',False,0,None),
                (1,b'Ran 1 test in 0.001s\nFAILED (errors=1)\n',False,1,None)):
            with self.subTest(stderr=stderr),patch.object(gate.subprocess,'run',
                    return_value=subprocess.CompletedProcess(argv,code,b'/private/path',stderr)):
                row=gate.run_one(argv,False,90)
                self.assertIs(row['ok'],ok)
                self.assertEqual(row['tests_run'],count)
                self.assertEqual(row.get('tests_skipped'),skipped)
                self.assertNotIn('/private/path',str(row))

    def test_compact_acceptance_retains_actual_unittest_counts(self):
        checks={'test_isolated_stop.py':dict(ok=True,tests_run=8,tests_skipped=0),
                'test_history.py':dict(ok=True,tests_run=10,tests_skipped=1),
                'test_controller.py':dict(ok=False,tests_run=0),
                'installation_plan':dict(ok=True)}
        report=gate.compact_report(dict(checks=checks))
        self.assertEqual(report['unittest_counts'],dict(modules_reported=3,tests_run=18,tests_skipped=1))
        self.assertIn('test_controller.py',report['failed_checks'])

    def test_passive_comparison_requires_full_development_and_exact_stage_sequence(self):
        for options in (dict(passive_comparison=True),
                        dict(development=True,candidate_only=True,passive_comparison=True)):
            with self.assertRaises(ValueError):
                gate.collect('nobody',True,True,True,**options)
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        stages=[dict(stage=name,ok=True) for name,_,_ in
                gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES+
                gate.shadows.PASSIVE_COMPARISON_STAGES]
        for rows,expected in ((stages,True),(stages[:-1],False),
                              (stages+[stages[-1]],False),
                              (stages+[dict(stage='unknown',ok=True)],False),
                              (list(reversed(stages)),False)):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':True}), \
                    patch.object(gate.shadows,'run',return_value=dict(ok=True,stages=rows)) as run:
                result=gate.collect('nobody',True,True,True,development=True,passive_comparison=True)
            self.assertEqual(result['ok'],expected)
            self.assertEqual(result['experimental_ok'],expected)
            self.assertTrue(result['core_ok'])
            self.assertTrue(run.call_args.kwargs['include_passive_comparison'])
        out=gate.compact_report(dict(native_shadows=dict(stages=[
            dict(stage='passive_event_250',ok=False,scope_failure='scope_deadline',
                 passive_comparison={'period_ms':250})])))
        self.assertEqual(out['experimental_stages'][0]['scope_failure'],'scope_deadline')
        self.assertEqual(out['experimental_stages'][0]['passive_comparison'],{'period_ms':250})

    def test_counter_owner_explicit_development_stage_and_compact_projection(self):
        for options in (dict(counter_owner=True),
                        dict(development=True,candidate_only=True,counter_owner=True)):
            with self.assertRaises(ValueError):
                gate.collect('nobody',True,True,True,**options)
        initial=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        stages=[dict(stage=name,ok=True) for name,_,_ in
                gate.shadows.STAGES+gate.shadows.LATENCY_STAGES+gate.shadows.PROFILE_STAGES+
                gate.shadows.COUNTER_OWNER_STAGES]
        stages[-1]['counter_owner']=dict(epochs=4,native_reads=20)
        for rows,expected in ((stages,True),(stages[:-1],False),(stages+[stages[-1]],False)):
            with patch.object(gate.native_integrity,'collect',return_value={}), \
                    patch.object(gate.native_integrity,'compare',return_value={'changed':[]}), \
                    patch.object(gate,'stopped_state',return_value=initial), \
                    patch.object(gate,'run_one',return_value={'ok':True}), \
                    patch.object(gate.shadows,'run',return_value=dict(ok=True,stages=rows)) as run:
                result=gate.collect('nobody',True,True,True,development=True,counter_owner=True)
            self.assertEqual(result['ok'],expected)
            self.assertEqual(result['experimental_ok'],expected)
            self.assertTrue(result['core_ok'])
            self.assertTrue(run.call_args.kwargs['include_counter_owner'])
            if expected:
                self.assertEqual(gate.compact_report(result)['experimental_stages'][-1]['counter_owner'],
                                 stages[-1]['counter_owner'])

    def test_source_pin_refuses_hidden_index_flags_and_invalid_listing(self):
        import subprocess
        import tempfile
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'RELEASE_VERSION').write_text(gate.sqm.VERSION+'\n')
            expected='a'*40
            prefix=[str(root.resolve()).encode()+b'\n',expected.encode()+b'\n',b'']
            for listing in (b'h script.py\0',b'S script.py\0',b's script.py\0',
                            b'H script.py',b'H \0',b'',b'H script.py\0H script.py\0',
                            b'M script.py\0'):
                run=Mock(side_effect=[subprocess.CompletedProcess([],0,v,b'') for v in prefix+[listing]])
                with self.assertRaises(ValueError):
                    gate.source_check(expected,root=root,run=run)
                self.assertEqual(run.call_count,4)
                self.assertEqual(run.call_args.kwargs['env']['GIT_NO_REPLACE_OBJECTS'],'1')

    def test_real_git_clean_status_cannot_hide_modified_tracked_file(self):
        import shutil
        import subprocess
        import tempfile
        git=shutil.which('git')
        if git is None:
            self.skipTest('Git unavailable')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def command(*args):
                return subprocess.run([git,*args],cwd=root,check=True,
                    capture_output=True,timeout=10).stdout
            command('init','-q')
            (root/'RELEASE_VERSION').write_text(gate.sqm.VERSION+'\n')
            (root/'fixture.py').write_text('original\n')
            command('add','RELEASE_VERSION','fixture.py')
            command('-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                    'commit','-qm','fixture')
            expected=command('rev-parse','HEAD').decode().strip()
            def run(argv,**kwargs):
                return subprocess.run([git,*argv[1:]],**kwargs)
            self.assertTrue(gate.source_check(expected,root=root,run=run)['ok'])
            for flag in ('assume-unchanged','skip-worktree'):
                command('update-index','--'+flag,'fixture.py')
                (root/'fixture.py').write_text('changed\n')
                self.assertEqual(command('status','--porcelain=v1'),b'')
                with self.assertRaises(ValueError):
                    gate.source_check(expected,root=root,run=run)
                (root/'fixture.py').write_text('original\n')
                command('update-index','--no-'+flag,'fixture.py')
                self.assertTrue(gate.source_check(expected,root=root,run=run)['ok'])

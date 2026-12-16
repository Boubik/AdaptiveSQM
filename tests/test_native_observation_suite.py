"""Fixed native shadow suite, without executing target commands."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_observation_suite as suite


class ObservationSuiteTests(unittest.TestCase):
    def child(self,count,**extra):
        row=dict(schema=1,ok=True,samples=count,production_authorization=False,
                 native_backend_active=False,native=dict(median_ms=.5,max_ms=1.),datalink='null')
        if count==5:
            row.update(shaper_native_reads=7,shaper_cli_anchor_checks=2,
                shaper_inner_ipfw_commands=0,dummynet_inventory_dumps_per_batch=4,
                subprocesses_per_native_read=0,full_cli_snapshot=dict(median_ms=20.,max_ms=30.))
        if count==10:
            row.update(target_comparison=[dict(slot=i,paired=10,native_only=0,cli_only=0,
                neither=0,median_difference_ms=.5,max_difference_ms=1.) for i in (1,2,3)],
                paired_replies=30,native_replies=30,cli_replies=30,
                native_quorum_samples=10,cli_quorum_samples=10,matching_quorum_samples=10,
                quorum_comparison=dict(both=10,native_only=0,cli_only=0,neither=0),
                pair_timing=dict(pairs=10,median_gap_ms=20.,max_gap_ms=30.,median_span_ms=80.,max_span_ms=100.))
        if count==40:
            row.update(reference_rounds=10,reference_quorum_rounds=10,paired_fresh_windows=0,
                cadence=dict(period_ms=250,reference_stride=4,empty_header_windows=40,
                    cycles_over_period=0,median_start_gap_ms=270.,max_start_gap_ms=280.,
                    cpu_percent_of_one_core=2.),collection_commands=dict(route=100,ifconfig=100,ping=30),
                collection_guard_calls=100,reference_echo_requests=30,
                windows_with_rtt=0,windows_with_recent_rtt=0,stale_only_windows=0,
                windows_with_fresh_coverage=0,fresh_coverage_percent=0.,
                coverage_breakdown=dict(empty=40,stale_only=0,sparse=0,aged=0,fresh=0),
                fresh_rtt_summary=dict(median_of_medians_ms=None,median_of_p90_ms=None,median_p90_spread_ms=None),
                reference_quorum_without_fresh_pair=10,reference_exclusions=dict(no_quorum=0,
                    insufficient_freshness=10,reference_too_slow=0,capture_too_late=0))
        row.update(extra)
        return subprocess.CompletedProcess([],0,json.dumps(row).encode(),b'')

    def test_fixed_stages_and_no_authorization(self):
        results=[self.child(n,private='not exported') for _,_,n in suite.STAGES]
        with patch.object(suite.subprocess,'run',side_effect=results) as run:
            row=suite.run()
        self.assertTrue(row['ok'])
        self.assertFalse(row['production_authorization'])
        self.assertFalse(row['native_backend_active'])
        self.assertNotIn('not exported',str(row))
        self.assertEqual(len(row['stages']),len(suite.STAGES))
        self.assertEqual(row['stages'][-1]['shaper_native_reads'],7)
        self.assertNotIn('shaper_native_reads',row['stages'][0])
        for call,(_,script,n) in zip(run.call_args_list,suite.STAGES):
            self.assertEqual(call.args[0][-3:],[str(ROOT/'scripts'/script),'--samples',str(n)])
            self.assertEqual(call.kwargs['timeout'],180)
            self.assertTrue(call.kwargs['close_fds'])

    def test_selected_shaper_requires_complete_bounded_native_accounting(self):
        for change in (dict(shaper_native_reads=6),dict(shaper_cli_anchor_checks=1),
                       dict(shaper_inner_ipfw_commands=1),dict(shaper_inner_ipfw_commands=False),
                       dict(dummynet_inventory_dumps_per_batch=2),
                       dict(full_cli_snapshot=dict(median_ms=30.,max_ms=20.))):
            replies=[self.child(n) for _,_,n in suite.STAGES]
            replies[-1]=self.child(5,**change)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run()
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][-1]['stage'],'selected_shaper')
            self.assertNotIn('shaper_native_reads',row['stages'][-1])

    def test_refuses_failure_and_does_not_continue(self):
        for second in (self.child(5,ok=False),self.child(5,production_authorization=True),
                       self.child(4),subprocess.CompletedProcess([],2,b'{}',b''),
                       subprocess.CompletedProcess([],0,b'{"schema":1,"schema":1}',b''),
                       subprocess.TimeoutExpired('fixture',180)):
            with self.subTest(second=second),patch.object(suite.subprocess,'run',
                    side_effect=[self.child(20),second]) as run:
                row=suite.run()
                self.assertFalse(row['ok'])
                self.assertEqual(run.call_count,2)
                self.assertEqual(row['stages'][-1]['stage'],'route')

    def test_all_shadow_scripts_import_without_checkout_cwd_or_pythonpath(self):
        with tempfile.TemporaryDirectory() as tmp:
            for _,script,_ in suite.STAGES:
                with self.subTest(script=script):
                    result=subprocess.run([sys.executable,'-E','-s','-B',
                        str(ROOT/'scripts'/script),'--help'],cwd=tmp,env=suite.ENV,
                        stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
                    self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
                    self.assertIn(b'--samples',result.stdout)

    def test_extended_suite_keeps_independent_failures_and_checks_stopped_state(self):
        stages=suite.STAGES+suite.LATENCY_STAGES
        replies=[self.child(n,ok=name!='echo',accepted_headers=4,
            timing={'native':dict(median_wall_ms=1.,max_wall_ms=2.,cpu_seconds=.1),
                    'cli':dict(median_wall_ms=2.,max_wall_ms=3.,cpu_seconds=.2)})
            for name,_,n in stages]
        with patch.object(suite.subprocess,'run',side_effect=replies) as run:
            row=suite.run(include_latency=True,guard=lambda:True,continue_on_failure=True)
        self.assertFalse(row['ok'])
        self.assertEqual(run.call_count,len(stages))
        self.assertEqual(run.call_args.args[0][-1],'--compare-active')
        self.assertEqual(row['stages'][-2]['stage'],'echo')
        self.assertEqual(row['stages'][-2]['timing']['native']['cpu_seconds'],.1)
        self.assertTrue(row['stages'][-1]['ok'])
        self.assertEqual(row['stages'][-1]['accepted_headers'],4)
        with patch.object(suite.subprocess,'run',return_value=self.child(20)) as run:
            guards=iter((True,False))
            row=suite.run(include_latency=True,guard=lambda:next(guards),continue_on_failure=True)
        self.assertFalse(row['ok'])
        self.assertEqual(run.call_count,1)
        self.assertEqual(row['stages'][-1]['error'],'stopped_state_changed')

    def test_continue_requires_guard(self):
        with self.assertRaises(ValueError):
            suite.run(continue_on_failure=True)

    def test_extended_suite_requires_sandbox_proof_when_selected(self):
        stages=suite.STAGES+suite.LATENCY_STAGES
        for sandboxed in (True,False):
            lab=dict(samples=20,idle_samples=20,active_cycles=5,skipped_cycles=15,
                quorum_cycles=5,nominal_echo_requests=15,avoided_echo_requests=45,
                elapsed_seconds=20.,cpu_seconds=.1,traffic_peak_mbps=[0.,0.])
            results=[self.child(n,sandboxed=sandboxed,idle_cadence=lab) for _,_,n in stages]
            with patch.object(suite.subprocess,'run',side_effect=results) as run:
                row=suite.run(include_latency=True,guard=lambda:True,sandbox_user='nobody')
            self.assertEqual(row['ok'],sandboxed)
            self.assertEqual(run.call_args.args[0][-1],'--sandbox-user=nobody')
            self.assertEqual(row['stages'][-1]['sandboxed'],sandboxed)
            self.assertEqual(run.call_args_list[-2].args[0][-1],'--idle-cadence')
            self.assertEqual(row['stages'][-2]['idle_cadence']['skipped_cycles'],15)

    def test_development_echo_requires_consistent_actual_cadence_report(self):
        stages=suite.STAGES+suite.LATENCY_STAGES
        replies=[self.child(n,sandboxed=True,idle_cadence={'samples':20}) for _,_,n in stages]
        with patch.object(suite.subprocess,'run',side_effect=replies):
            row=suite.run(include_latency=True,guard=lambda:True,sandbox_user='nobody')
        self.assertFalse(row['ok'])
        self.assertFalse(row['stages'][-1]['ok'])
        self.assertEqual(row['stages'][-1]['stage'],'echo')

    def test_overflowed_number_anywhere_refuses_report(self):
        bad=subprocess.CompletedProcess([],0,b'{"schema":1,"ok":true,"samples":20,'
            b'"production_authorization":false,"native_backend_active":false,"extra":1e999}',b'')
        with patch.object(suite.subprocess,'run',return_value=bad) as run:
            row=suite.run()
        self.assertFalse(row['ok'])
        self.assertFalse(row['stages'][0]['ok'])
        run.assert_called_once()

    def test_projection_failure_cannot_preserve_preliminary_success(self):
        valid=self.child(20)
        with patch.object(suite.subprocess,'run',return_value=valid), \
                patch.object(suite.json,'dumps',side_effect=ValueError('fixture')):
            row=suite.run()
        self.assertFalse(row['ok'])
        self.assertEqual(row['stages'][0]['error'],'shadow_failed_or_invalid_report')
        self.assertFalse(row['stages'][0]['ok'])


    def test_only_fixed_compiler_failure_codes_are_projected(self):
        for code,stage,expected in (
                ('missing_header','compile','missing_header'),
                ('/private/path','compile',None),
                ('missing_header','load',None)):
            with patch.object(suite.subprocess,'run',return_value=self.child(
                    20,ok=False,failed_stage=stage,failure_code=code)):
                row=suite.run()
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][0].get('failure_code'),expected)
            self.assertNotIn('/private/path',str(row))


    def test_bpf_open_codes_are_stage_scoped_and_allowlisted(self):
        for code,expected in (('bpf_datalink','bpf_datalink'),('/private/path',None)):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            replies[-1]=self.child(40,ok=False,failed_stage='capture_open',failure_code=code)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_latency=True)
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][-1].get('failure_code'),expected)
            self.assertNotIn('/private/path',str(row))


    def test_passive_datalink_projection_never_exports_unknown_value(self):
        for layout in ('null','raw','/private/path'):
            replies=[self.child(n,datalink=layout) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_latency=True)
            self.assertEqual(row['ok'],layout in ('null','raw'))
            self.assertEqual(row['stages'][-1].get('datalink'),layout if layout in ('null','raw') else None)
            self.assertNotIn('datalink',row['stages'][0])
            self.assertNotIn('/private/path',str(row))


    def test_change_agreement_projection_rejects_inconsistent_or_private_fields(self):
        good=dict(pairs=5,overlapping_pairs=1,discontinuities=0,disjoint_changes=3,
                  active_rises=2,passive_rises=2,both_rises=1,active_only_rises=1,
                  passive_only_rises=1,median_absolute_change_difference_ms=14.)
        for changes,valid in ((good,True),(dict(good,private='hidden'),False),
                              (dict(good,active_rises=3),False),
                              (dict(good,both_rises=3),False),
                              (dict(good,disjoint_changes=0),False)):
            replies=[self.child(n,paired_changes=changes) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_latency=True)
            self.assertEqual(row['stages'][-1].get('paired_changes'),good if valid else None)
            self.assertNotIn('paired_changes',row['stages'][0])
            self.assertNotIn('hidden',str(row))


    def test_guarded_profiles_are_explicit_and_preserve_bounded_costs(self):
        with self.assertRaises(ValueError):
            suite.run(include_profiles=True)
        stages=suite.STAGES+suite.PROFILE_STAGES
        replies=[self.child(n) for _,_,n in suite.STAGES]
        for name,_,n in suite.PROFILE_STAGES:
            replies.append(self.child(n,measurement_mode=name,
                native_counter_reads_including_final=22 if name in suite.COUNTER_PROFILES else 0,
                counter_cli_parity_checks=22 if name in ('guarded_counter_full','guarded_native_strict','guarded_native_scope') else 4 if name in suite.COUNTER_PROFILES else 0,
                probe_rounds=20,measurement_combined_cpu_ms=1000.,
                measurement_elapsed_seconds=20.,measurement_commands={'netstat':8} if name in suite.ECHO_PROFILES else {'ping':60},
                traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                observations=dict(full=15,idle=4,low_demand=1),
                **(dict(counter_endpoint_coverage=self.coverage(name)) if name in suite.COUNTER_PROFILES else {}),
                **self.scope_fields(name)))
        with patch.object(suite.subprocess,'run',side_effect=replies) as run:
            result=suite.run(include_profiles=True,guard=lambda:True)
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['stages']),len(stages))
        self.assertEqual([call.args[0][-1] for call in run.call_args_list[-len(suite.PROFILE_FLAGS):]],
                         list(suite.PROFILE_FLAGS.values()))
        self.assertEqual(result['stages'][-1]['collector_profile']['native_counter_reads_including_final'],22)

    @staticmethod
    def scope_fields(mode):
        return dict(native_scope_reads=51,native_scope_cli_parity_checks=2,native_echo_address_checks=42) if mode=='guarded_native_scope' else {}

    @staticmethod
    def coverage(mode=None):
        if mode in ('guarded_counter_full','guarded_native_strict','guarded_native_scope'):
            return {kind:dict(both=n,previous_only=0,current_only=0,neither=0)
                    for kind,n in (('full',15),('idle',4),('low_demand',1))}
        return dict(full=dict(both=0,previous_only=2,current_only=2,neither=11),
                    idle=dict(both=0,previous_only=1,current_only=0,neither=3),
                    low_demand=dict(both=0,previous_only=0,current_only=0,neither=1))

    def test_profile_normalizes_cpu_and_command_cost_and_checks_latency(self):
        row=dict(measurement_mode='guarded_cli',native_counter_reads_including_final=0,
                 counter_cli_parity_checks=0,probe_rounds=20,measurement_combined_cpu_ms=1000.,
                 measurement_elapsed_seconds=20.,measurement_commands={'ping':60,'route':80},
                 traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                 observations=dict(full=15,idle=4,low_demand=1),
                 collection_timing=dict(median_ms=100.,max_ms=200.))
        out=suite.profile_projection(row,'guarded_cli',20)
        self.assertEqual(out['cpu_ms_per_sample'],50.)
        self.assertEqual(out['commands_per_sample'],7.)
        self.assertEqual(out['commands_per_second'],7.)
        self.assertEqual(out['collection_timing'],row['collection_timing'])
        for count in (0,-1,True,100):
            self.assertIsNone(suite.profile_projection(row,'guarded_cli',count))
        for timing in (dict(median_ms=300.,max_ms=200.),dict(median_ms=True,max_ms=200.),
                       dict(median_ms=1.,max_ms=float('inf')),dict(median_ms=1.,max_ms=2.,private=1)):
            self.assertIsNone(suite.profile_projection(dict(row,collection_timing=timing),'guarded_cli',20))

    def test_native_scope_requires_bounded_parity_and_address_checks(self):
        mode='guarded_native_scope'
        row=dict(measurement_mode=mode,native_counter_reads_including_final=22,
                 counter_cli_parity_checks=22,probe_rounds=20,measurement_combined_cpu_ms=1000.,
                 measurement_elapsed_seconds=20.,measurement_commands={'netstat':42},
                 traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                 observations=dict(full=15,idle=4,low_demand=1),
                 counter_endpoint_coverage=self.coverage(mode),**self.scope_fields(mode))
        self.assertIsNotNone(suite.profile_projection(row,mode,20))
        for change in (dict(native_scope_reads=0),dict(native_scope_cli_parity_checks=1),
                       dict(native_echo_address_checks=41),dict(native_scope_reads=True)):
            self.assertIsNone(suite.profile_projection(dict(row,**change),mode,20))

    def test_strict_native_profile_requires_every_endpoint_and_no_ping(self):
        mode='guarded_native_strict'
        row=dict(measurement_mode=mode,native_counter_reads_including_final=22,
                 counter_cli_parity_checks=22,probe_rounds=20,measurement_combined_cpu_ms=1000.,
                 measurement_elapsed_seconds=20.,measurement_commands={'netstat':42},
                 traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                 observations=dict(full=15,idle=4,low_demand=1),
                 counter_endpoint_coverage=self.coverage(mode))
        self.assertIsNotNone(suite.profile_projection(row,mode,20))
        for change in (dict(counter_cli_parity_checks=21),
                       dict(counter_endpoint_coverage=self.coverage()),
                       dict(measurement_commands={'ping':60})):
            self.assertIsNone(suite.profile_projection(dict(row,**change),mode,20))

    def test_profile_projection_refuses_incomplete_or_invalid_accounting(self):
        base=dict(measurement_mode='guarded_native',native_counter_reads_including_final=22,
                  counter_cli_parity_checks=4,probe_rounds=20,measurement_combined_cpu_ms=1000.,
                  measurement_elapsed_seconds=20.,measurement_commands={'netstat':8},
                  traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                  observations=dict(full=15,idle=4,low_demand=1),
                  counter_endpoint_coverage=self.coverage())
        self.assertIsNotNone(suite.profile_projection(base,'guarded_native',20))
        for change in (dict(probe_rounds=19),dict(native_counter_reads_including_final=0),
                       dict(counter_cli_parity_checks=0),dict(measurement_mode='guarded_cli'),
                       dict(measurement_commands={'/private/path':1}),dict(measurement_commands={'ping':60}),
                       dict(traffic_peak_mbps=[0.,4.]),dict(observations=dict(full=19,idle=0,low_demand=0))):
            self.assertIsNone(suite.profile_projection(dict(base,**change),'guarded_native',20))


    def test_echo_target_projection_refuses_inconsistent_and_private_data(self):
        from copy import deepcopy
        base=dict(target_comparison=[dict(slot=i,paired=8,native_only=1,cli_only=0,
            neither=1,median_difference_ms=.5,max_difference_ms=1.) for i in (1,2,3)],
            paired_replies=24,native_replies=27,cli_replies=24)
        self.assertEqual(suite.echo_target_projection(base,10),base['target_comparison'])
        for change in (dict(slot=2),dict(paired=True),dict(neither=0),
                       dict(max_difference_ms=.1),dict(private='not exported')):
            bad=deepcopy(base)
            bad['target_comparison'][0].update(change)
            self.assertIsNone(suite.echo_target_projection(bad,10))
        self.assertIsNone(suite.echo_target_projection(dict(base,native_replies=28),10))
        for valid in (True,False):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            replies[-2]=self.child(10,**dict(base,paired_replies=24 if valid else 25))
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_latency=True,guard=lambda:True,continue_on_failure=True)
            self.assertEqual(row['ok'],valid)
            self.assertEqual(row['stages'][-2].get('target_comparison'),
                             base['target_comparison'] if valid else None)


    def test_passive_reference_exclusions_must_reconcile_with_round_counts(self):
        base=dict(reference_rounds=10,reference_quorum_rounds=9,paired_fresh_windows=5,
            reference_quorum_without_fresh_pair=4,reference_exclusions=dict(no_quorum=1,
                insufficient_freshness=2,reference_too_slow=1,capture_too_late=1))
        for good in (True,False):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            reply=dict(base,reference_quorum_rounds=9 if good else 8)
            replies[-1]=self.child(40,**reply)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                result=suite.run(include_latency=True,guard=lambda:True)
            self.assertEqual(result['ok'],good)
            self.assertEqual(result['stages'][-1].get('reference_exclusions'),
                             base['reference_exclusions'] if good else None)


    def test_development_requires_explicit_echo_and_passive_quality_accounting(self):
        lab=dict(samples=20,idle_samples=20,active_cycles=5,skipped_cycles=15,
            quorum_cycles=5,nominal_echo_requests=15,avoided_echo_requests=45,
            elapsed_seconds=20.,cpu_seconds=.1,traffic_peak_mbps=[0.,0.])
        for position,field in ((-2,'target_comparison'),(-1,'reference_exclusions')):
            replies=[self.child(n,sandboxed=True,idle_cadence=lab)
                     for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            row=json.loads(replies[position].stdout)
            row.pop(field)
            replies[position]=subprocess.CompletedProcess([],0,json.dumps(row).encode(),b'')
            with patch.object(suite.subprocess,'run',side_effect=replies):
                result=suite.run(include_latency=True,guard=lambda:True,sandbox_user='nobody',
                    continue_on_failure=True)
            self.assertFalse(result['ok'])
            self.assertFalse(result['stages'][position]['ok'])


    def test_native_counter_refusal_category_is_scoped_and_fixed(self):
        for reason in ('cli_parity','native_epoch','/private/path'):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.PROFILE_STAGES]
            replies[-1]=self.child(20,ok=False,failed_stage='measurement',
                measurement_failure='measurement_epoch',counter_failure=reason)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_profiles=True,guard=lambda:True,continue_on_failure=True)
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][-1].get('counter_failure'),
                reason if reason in ('cli_parity','native_epoch') else None)
            self.assertEqual(row['stages'][-1]['measurement_failure'],'measurement_epoch')
            self.assertNotIn('/private/path',str(row))


    def test_passive_startup_failure_code_is_bounded(self):
        for code in ('sandbox_child_rights','sandbox_stage','/private/path'):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            replies[-1]=self.child(40,ok=False,failed_stage='capture_open',failure_code=code)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                result=suite.run(include_latency=True,guard=lambda:True)
            self.assertFalse(result['ok'])
            self.assertEqual(result['stages'][-1].get('failure_code'),
                             code if not code.startswith('/') else None)
            self.assertNotIn('/private/path',str(result))


    def test_profile_projection_distinguishes_native_echo_from_cli(self):
        base=dict(native_counter_reads_including_final=0,counter_cli_parity_checks=0,
                  probe_rounds=20,measurement_combined_cpu_ms=1000.,
                  measurement_elapsed_seconds=20.,measurement_commands={'ping':60},
                  traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                  observations=dict(full=15,idle=4,low_demand=1))
        for mode in suite.PROFILE_FLAGS:
            row=dict(base,measurement_mode=mode,
                native_counter_reads_including_final=22 if mode in suite.COUNTER_PROFILES else 0,
                counter_cli_parity_checks=22 if mode in ('guarded_counter_full','guarded_native_strict','guarded_native_scope') else 4 if mode in suite.COUNTER_PROFILES else 0,
                measurement_commands={} if mode in suite.ECHO_PROFILES else {'ping':60},**self.scope_fields(mode))
            if mode in suite.COUNTER_PROFILES:
                row['counter_endpoint_coverage']=self.coverage(mode)
            self.assertIsNotNone(suite.profile_projection(row,mode,20))
            row['measurement_commands']={'ping':60} if mode in suite.ECHO_PROFILES else {}
            self.assertIsNone(suite.profile_projection(row,mode,20))


    def test_counter_endpoint_projection_refuses_missing_or_impossible_counts(self):
        base=dict(measurement_mode='guarded_native',native_counter_reads_including_final=22,
                  counter_cli_parity_checks=4,probe_rounds=20,measurement_combined_cpu_ms=1000.,
                  measurement_elapsed_seconds=20.,measurement_commands={},
                  traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
                  observations=dict(full=15,idle=4,low_demand=1))
        self.assertIsNone(suite.profile_projection(base,'guarded_native',20))
        for change in (dict(full=dict(both=15,previous_only=0,current_only=0,neither=0)),
                       dict(idle=dict(both=0,previous_only=True,current_only=0,neither=3)),
                       dict(low_demand=dict(both=0,previous_only=0,current_only=0,neither=0)),
                       dict(private=dict(both=0,previous_only=0,current_only=0,neither=0))):
            row=dict(base,counter_endpoint_coverage=dict(self.coverage(),**change))
            self.assertIsNone(suite.profile_projection(row,'guarded_native',20))
        row=dict(base,counter_endpoint_coverage=self.coverage())
        self.assertEqual(suite.profile_projection(row,'guarded_native',20)['counter_endpoint_coverage'],
                         self.coverage())


    def test_full_bracket_profile_rejects_previous_only_full_endpoint(self):
        row=dict(measurement_mode='guarded_counter_full',native_counter_reads_including_final=22,
            counter_cli_parity_checks=22,probe_rounds=20,measurement_combined_cpu_ms=1000.,
            measurement_elapsed_seconds=20.,measurement_commands={'ping':60},
            traffic_mean_mbps=[1.,2.],traffic_peak_mbps=[3.,4.],
            observations=dict(full=15,idle=4,low_demand=1),
            counter_endpoint_coverage=self.coverage('guarded_counter_full'))
        self.assertIsNotNone(suite.profile_projection(row,'guarded_counter_full',20))
        row['counter_endpoint_coverage']['full']=dict(both=14,previous_only=1,current_only=0,neither=0)
        self.assertIsNone(suite.profile_projection(row,'guarded_counter_full',20))


    def test_native_scope_refusal_is_scoped_and_redacted(self):
        for reason in ('scope_address','scope_epoch','scope_parity','/private/path'):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.PROFILE_STAGES]
            replies[-1]=self.child(20,ok=False,failed_stage='measurement',scope_failure=reason)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_profiles=True,guard=lambda:True,continue_on_failure=True)
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][-1].get('scope_failure'),
                             reason if reason.startswith('scope_') else None)
            self.assertNotIn('/private/path',str(row))

    def test_native_probe_refusal_category_is_scoped_and_redacted(self):
        for reason in ('echo_setup','echo_scope','echo_transport','echo_result','/private/path'):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.PROFILE_STAGES]
            replies[-1]=self.child(20,ok=False,failed_stage='measurement',
                measurement_failure='measurement_epoch',probe_failure=reason)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                row=suite.run(include_profiles=True,guard=lambda:True,continue_on_failure=True)
            self.assertFalse(row['ok'])
            self.assertEqual(row['stages'][-1].get('probe_failure'),
                reason if reason.startswith('echo_') else None)
            self.assertNotIn('/private/path',str(row))


    def test_echo_pair_projection_reconciles_quorum_and_pair_timing(self):
        from copy import deepcopy
        base=json.loads(self.child(10).stdout)
        self.assertIsNotNone(suite.echo_pair_projection(base,10))
        for change in (dict(native_quorum_samples=9),dict(matching_quorum_samples=True),
                dict(quorum_comparison=dict(both=9,native_only=0,cli_only=0,neither=0)),
                dict(pair_timing=dict(base['pair_timing'],max_gap_ms=101.)),
                dict(pair_timing=dict(base['pair_timing'],private='/private/path'))):
            self.assertIsNone(suite.echo_pair_projection(dict(base,**change),10))
        row=deepcopy(base)
        row.update(native_quorum_samples=9,cli_quorum_samples=8,matching_quorum_samples=7,
                   quorum_comparison=dict(both=7,native_only=2,cli_only=1,neither=0))
        self.assertIsNotNone(suite.echo_pair_projection(row,10))


    def test_passive_read_fault_codes_are_fixed_and_stage_specific(self):
        for stage,code,expected in (
            ('capture_read','bpf_drop','bpf_drop'),
            ('capture_read','capture_merge','capture_merge'),
            ('capture_read','bpf_lock',None),
            ('capture_open','bpf_lock','bpf_lock'),
            ('capture_open','bpf_drop',None),
            ('capture_read','/private/path',None)):
            replies=[self.child(n) for _,_,n in suite.STAGES+suite.LATENCY_STAGES]
            replies[-1]=self.child(40,ok=False,failed_stage=stage,failure_code=code)
            with patch.object(suite.subprocess,'run',side_effect=replies):
                result=suite.run(include_latency=True,guard=lambda:True)
            self.assertFalse(result['ok'])
            self.assertEqual(result['stages'][-1].get('failure_code'),expected)
            self.assertNotIn('/private/path',str(result))


    def test_passive_coverage_projection_rejects_inconsistent_totals_and_fake_rtt(self):
        base=json.loads(self.child(40).stdout)
        self.assertIsNotNone(suite.passive_coverage_projection(base,40))
        for extra in (dict(windows_with_rtt=1),dict(fresh_coverage_percent=10.),
            dict(coverage_breakdown=dict(base['coverage_breakdown'],fresh=1)),
            dict(fresh_rtt_summary=dict(base['fresh_rtt_summary'],median_of_medians_ms=1.))):
            self.assertIsNone(suite.passive_coverage_projection(dict(base,**extra),40))
        valid=dict(base,coverage_breakdown=dict(empty=10,stale_only=5,sparse=8,aged=7,fresh=10),
            windows_with_rtt=30,windows_with_recent_rtt=25,stale_only_windows=5,
            windows_with_fresh_coverage=10,fresh_coverage_percent=25.,
            fresh_rtt_summary=dict(median_of_medians_ms=15.,median_of_p90_ms=25.,median_p90_spread_ms=8.))
        self.assertIsNotNone(suite.passive_coverage_projection(valid,40))
        valid['fresh_rtt_summary']['median_of_p90_ms']=1.
        self.assertIsNone(suite.passive_coverage_projection(valid,40))


    def test_passive_cost_projection_checks_bounded_counts_and_command_scope(self):
        base=json.loads(self.child(40).stdout)
        self.assertIsNotNone(suite.passive_cost_projection(base,40))
        for change in (dict(collection_guard_calls=79),
                       dict(collection_commands=dict(ping=29)),
                       dict(collection_commands=dict(ping=30,private=1)),
                       dict(cadence=dict(base['cadence'],reference_stride=2)),
                       dict(cadence=dict(base['cadence'],empty_header_windows=True)),
                       dict(cadence=dict(base['cadence'],max_start_gap_ms=100.))):
            self.assertIsNone(suite.passive_cost_projection(dict(base,**change),40))

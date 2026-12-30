"""Read-only trial report projection; no live service or native commands."""
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_trial_report as trial
import adaptive_sqm as sqm


class TrialReportTests(unittest.TestCase):
    def test_restart_review_redacts_policy_and_keeps_unknown_receipts(self):
        import management
        row=dict(installed_commit='a'*40,installed_version=sqm.VERSION,report_version=sqm.VERSION,
                 report_version_matches=True,expected_commit_matches=True,health=dict(state='unknown'),
                 recovery=dict(readable=True,journal_boot_relation='previous_boot'))
        with tempfile.TemporaryDirectory() as tmp, patch.object(management,'read_rc',return_value=b'adaptive_sqm_enable="NO"'),patch.object(
                management,'policy_view',return_value=dict(active=True,auto_apply=True,revision='secret')) as policy:
            state=Path(tmp)
            (state/'recovery.json').touch()
            (state/sqm.RELOAD_RECEIPT).symlink_to('absent')
            result=trial.restart_review(row,state)
            self.assertNotIn('secret',str(result))
            self.assertFalse(result['rc_autostart'])
            self.assertEqual(result['flags'],['reload_pending','recovery_previous_boot',
                'explicit_stop_may_save','explicit_stop_may_reload_ipfw'])
            (state/'install-resume.json').touch()
            (state/'broker-pending.json').touch()
            policy.side_effect=ValueError('secret')
            row.update(expected_commit_matches=False,report_version_matches=False,recovery={})
            result=trial.restart_review(row,state)
            self.assertIsNone(result['stop_auto_apply_bound'])
            self.assertEqual(result['flags'],['report_version_unverified','installed_commit_unverified',
                'install_resume','broker_pending','reload_pending','recovery_unknown','settings_or_policy_unknown'])

    def test_device_window_ignores_boot_and_rejects_mixed_inputs(self):
        from io import BytesIO
        header=b'device r/s w/s kr/s kw/s ms/r ms/w ms/o ms/t qlen %b\n'
        boot=b'vtbd0 10 99 100 90000 0 0 0 0 0 0\n'
        line=b'vtbd0 2 3 4 1024 0 0 0 0 0 0\n'
        raw=header+boot+header+line+line.replace(b'1024',b'0')
        with patch.object(trial.subprocess,'run',side_effect=AssertionError):
            result=trial.device_window(BytesIO(raw),'vtbd0',10,3)
        self.assertEqual((result['estimated_write_mib'],result['write_kib_s'],
                          result['peak_interval_write_kib_s']),(10,512,1024))
        for bad in (raw[:-1],raw+line,raw+header,raw.replace(b'kw/s',b'kw/i'),
                    raw.replace(b'1024',b'nan'),raw.replace(b'1024',b'-1'),
                    raw.replace(line,line.replace(b'vtbd0',b'ada0')),b' '*262144+raw):
            with self.assertRaises(ValueError):
                trial.device_window(BytesIO(bad),'vtbd0',10,3)

    def test_read_only_descriptors_preserve_write_errors(self):
        import subprocess
        with patch.object(sqm,"IFACE","igc0"),patch.object(sqm.subprocess,"check_output",return_value="ok") as run:
            for cmd in (('/sbin/route','-n','get','-inet','1.1.1.1'),('/sbin/ifconfig','igc0'),
                        ('/sbin/ipfw','list'),('/sbin/ipfw','sched','show'),('/sbin/ipfw','queue','show')):
                self.assertEqual(sqm.run(*cmd),'ok')
                self.assertEqual(run.call_args.kwargs['stderr'],subprocess.DEVNULL)
            sqm.run('/sbin/ipfw','pipe','10000','config','bw','155000Kbit/s')
            self.assertEqual(run.call_args.kwargs['stderr'],subprocess.PIPE)
            run.side_effect=subprocess.CalledProcessError(1,'route')
            with self.assertRaises(subprocess.CalledProcessError):
                sqm.run('/sbin/route','-n','get','-inet','1.1.1.1')

    def test_recovery_projection(self):
        fast=dict(state='active',rounds=10,reads=25,checks=3,fallbacks=1,retry_attempts=1,
                  recoveries=1,retry_seconds=0,shaper_cli=0,echo_cli=0,cli_echo_rounds=0,retry_cause=10)
        sample=trial.sample_projection(dict(native_light=fast),0)
        self.assertEqual(sample['native_recovery']['last_cause'],'shaper')
        for change in (dict(retry_cause=19),dict(recoveries=2),dict(shaper_cli=1,echo_cli=1)):
            rejected=trial.sample_projection(dict(native_light=dict(fast,**change)),0)
            self.assertNotIn('native_recovery',rejected)
            self.assertEqual(rejected['native_issue'],'native_recovery')
            row=dict(last_sample=rejected)
            self.assertEqual(trial.brief_report(row)['last_sample']['native_issue'],'native_recovery')
            self.assertIn('native_recovery',trial.soak_summary(row)['alerts'])

    def test_warmup_keeps_health_alerts(self):
        perf=dict(elapsed_seconds=3,average_samples_per_minute=20,average_cpu_percent_of_one_core=68)
        row=dict(last_sample=dict(age_seconds=1,performance=perf),health=dict(ready=True),
                 report_version_matches=True)
        self.assertEqual(trial.soak_summary(row)['alerts'],[])
        self.assertTrue(trial.soak_summary(row)['startup_window'])
        self.assertEqual(trial.soak_summary(dict(row,health=None))['alerts'],['not_ready'])
        perf['elapsed_seconds']=60
        self.assertEqual(trial.soak_summary(row)['alerts'],['low_cadence','cpu_budget'])

    def test_short_cpu_does_not_clear_session_alert(self):
        perf=dict(elapsed_seconds=298,average_samples_per_minute=52,average_cpu_percent_of_one_core=5.79)
        recent=dict(windows=4,cpu_percent_one_core=4.85,elapsed_seconds=181)
        row=dict(last_sample=dict(age_seconds=1,performance=perf),health=dict(ready=True),
                 report_version_matches=True,recent_performance=recent)
        self.assertEqual(trial.soak_summary(row)['cpu_comparison'],'session_high_only')
        self.assertEqual(trial.soak_summary(row)['alerts'],['cpu_budget'])
        recent['cpu_percent_one_core']=6
        self.assertEqual(trial.soak_summary(row)['cpu_comparison'],'both_high')
        perf['average_cpu_percent_of_one_core']=5
        self.assertEqual(trial.soak_summary(row)['cpu_comparison'],'recent_high_only')
        recent['elapsed_seconds']=59
        self.assertEqual(trial.soak_summary(row)['cpu_comparison'],'insufficient_history')

    def test_soak_session_budget(self):
        perf=dict(elapsed_seconds=86400,average_samples_per_minute=56,average_cpu_percent_of_one_core=3)
        sample=dict(age_seconds=2,performance=perf)
        row=dict(last_sample=sample,health=dict(ready=True),report_version_matches=True,
                 recent_performance=dict(windows=16,cpu_percent_one_core=2))
        self.assertEqual(trial.soak_summary(row)['state'],'within_budget')
        self.assertEqual(trial.soak_summary(dict(row,recent_performance=None))['state'],'collecting')
        for change in (dict(expected_commit_matches=False),dict(health=None),dict(last_sample=None),
                       dict(last_sample=dict(sample,native_light=dict(fallbacks=1))),
                       dict(last_sample=dict(sample,age_seconds=16))):
            self.assertEqual(trial.soak_summary(dict(row,**change))['state'],'review')
        perf['elapsed_seconds']=72*3600
        native=dict(state='active',fallbacks=4,recoveries=4,retry_seconds=0,shaper_cli=0,echo_cli=0)
        run=dict(row,last_sample=dict(sample,native_light=native),expected_commit_matches=True)
        self.assertTrue(trial.soak_summary(run)['ready_for_72h_review'])
        self.assertEqual(trial.soak_summary(run)['recovered_fallbacks'],4)
        prior=dict(matches_reported_session=False,version='1.20.0-rc26')
        observed=dict(run,installed_version=sqm.VERSION,last_fault=prior)
        self.assertTrue(trial.soak_summary(observed)['ready_for_72h_review'])
        for change in (dict(version=sqm.VERSION),dict(version='?'),
                       dict(matches_reported_session=True),dict(matches_reported_session=None)):
            self.assertFalse(trial.soak_summary(dict(observed,last_fault=dict(prior,**change)))['ready_for_72h_review'])
        for override in (dict(recoveries=3),dict(retry_seconds=1),dict(shaper_cli=1),
                         dict(echo_cli=None),dict(state='wan'),dict(recoveries=4.0)):
            result=trial.soak_summary(dict(run,last_sample=dict(sample,native_light=dict(native,**override))))
            self.assertFalse(result['ready_for_72h_review'])
            self.assertIn('native_fallback',result['alerts'])
        perf['elapsed_seconds']=3600
        self.assertEqual(trial.soak_summary(row)['state'],'collecting')
        perf['average_cpu_percent_of_one_core']=6
        self.assertIn('cpu_budget',trial.soak_summary(row)['alerts'])

    def test_soak_age_budget_only_for_ready_native_publications(self):
        native=dict(state='active',fallbacks=0,retry_seconds=0,shaper_cli=0,echo_cli=0)
        sample=dict(age_seconds=20,baseline_ready=True,probe_quorum=True,probe_replies=3,
                    native_light=native,publication=dict(minimum_interval_seconds=2))
        row=dict(last_sample=sample,health=dict(ready=True),report_version_matches=True)
        self.assertNotIn('stale_sample',trial.soak_summary(row)['alerts'])
        for change in (dict(age_seconds=20.1),dict(publication={}),dict(probe_replies=2),
                       dict(native_light=dict(native,echo_cli=1)),dict(probe_quorum=False)):
            self.assertIn('stale_sample',trial.soak_summary(dict(row,last_sample=dict(sample,**change)))['alerts'])
        self.assertIn('stale_sample',trial.soak_summary(dict(row,health=dict(ready=False)))['alerts'])

    def test_recent_cpu_resets_and_gap(self):
        status=dict(version=sqm.VERSION,worker_pid=123,supervisor_pid=456,phase='running')
        rows=[dict(status,mode='apply_service',updated_at=100+i*60,worker_elapsed_seconds=50+i*60,
                   worker_cpu_seconds=2+i*3,samples_total=45+i*58,writes_total=i,
                   subprocess_calls_total={name:10+i*60 for name in sqm.NATIVE_COMMANDS}) for i in range(4)]
        with patch.object(sqm,'read_history',return_value=rows):
            recent=trial.recent_performance(None,status,285)
            self.assertEqual(recent['cpu_percent_one_core'],5)
            self.assertEqual(recent['samples'],174)
            self.assertEqual(recent['samples_per_minute'],58)
            self.assertEqual(recent['cpu_ms_per_sample'],51.724)
            self.assertEqual(recent['command_share_percent']['route'],20)
            self.assertEqual(recent['commands_per_second'],5)
            rows[1]['worker_pid']=222
            self.assertEqual(trial.recent_performance(None,status,285)['windows'],2)
            rows[2]['updated_at']-=30
            self.assertIsNone(trial.recent_performance(None,status,285))
            rows[2]['updated_at']+=30
            rows[2]['subprocess_calls_total']['ping']=999
            self.assertIsNone(trial.recent_performance(None,status,285))
            self.assertIsNone(trial.recent_performance(None,status,400))

    def test_compact_retains_cause_across_terminal_and_lifecycle_noise(self):
        cause=dict(event='isolated_runtime_fault',reason='evidence_freshness_expired')
        stop=dict(event='supervisor_finished',fault=True,reason='unresolved_recovery')
        rows=[cause,stop]+[dict(event='isolated_worker_rotation') for _ in range(20)]
        self.assertEqual(trial.compact_events(rows)[:2],[cause,stop])

    def test_last_stop_survives_new_session_and_redacts_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            self.assertEqual(trial.last_stop_projection(state,1000),dict(present=False,readable=False))
            path=state/'last-isolated-stop.json'
            row=dict(schema=1,version=sqm.VERSION,event='supervisor_finished',
                     reason='sigterm',outcome='stopped',runtime_session='a'*64,
                     supervisor_pid=1234,worker_status=0,stop_signal='sigterm',
                     requested_stop=True,fault=False,ts='1970-01-01T00:15:00+00:00')
            sqm.atomic_json(path,row)
            sqm.atomic_json(state/'status.json',dict(phase='running',runtime_session='b'*64))
            result=trial.last_stop_projection(state,1000)
            self.assertTrue(result['readable'])
            self.assertEqual(result['age_seconds'],100)
            self.assertEqual(result['outcome']['reason'],'sigterm')
            self.assertNotIn('a'*64,str(result))
            self.assertNotIn('supervisor_pid',str(result))
            self.assertEqual(trial.brief_report(dict(last_stop=result))['last_stop'],result)
            sqm.atomic_json(path,dict(row,worker_status=1))
            self.assertFalse(trial.last_stop_projection(state,1000)['readable'])
            path.unlink()
            path.symlink_to(state/'status.json')
            self.assertFalse(trial.last_stop_projection(state,1000)['readable'])

    def test_fault_preserves_stale_sample_without_exporting_private_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            status=dict(runtime='isolated',runtime_session='a'*64,supervisor_pid=12,
                        phase='fault',version=sqm.VERSION,updated_at=900.)
            sqm.atomic_json(state/'status.json',status)
            sqm.atomic_json(state/'isolated-metrics.json',dict(session='a'*64,supervisor_pid=12,
                metrics=dict(version=sqm.VERSION,updated_at=899.,samples_total=688,
                    writes_total=0,limit_mbps=[155.,30.],baseline_ready=True,secret='private')))
            sqm.atomic_json(state/'recovery.json',dict(initial=[155.,30.],allowed=[[155.,30.]],
                route='private',binding_token='b'*64))
            meta=state/'installed.json'
            sqm.atomic_json(meta,dict(version=sqm.VERSION,source_commit='c'*40))
            with patch.object(sqm,'runtime_health',return_value=dict(state='recovery_present',ready=False)), \
                    patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                row=trial.report(state,meta,1000.)
                self.assertFalse(row['health']['ready'])
                self.assertEqual(row['last_sample']['samples_total'],688)
                self.assertEqual(row['last_sample']['age_seconds'],101.)
                self.assertEqual(row['recovery']['authorized_mbps'],[155.,30.])
                self.assertEqual(row['installed_commit'],'c'*40)
                self.assertNotIn('private',str(row).replace('Read-only',''))
                self.assertNotIn('a'*64,str(row))
                self.assertNotIn('b'*64,str(row))
                self.assertTrue((state/'recovery.json').exists())
                sqm.atomic_json(state/'status.json',dict(status,runtime_session='d'*64))
                self.assertIsNone(trial.report(state,meta,1000.)['last_sample'])

    def test_report_discloses_checkout_version_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            for installed,match in ((sqm.VERSION,True),('99.0.0',False),(None,None)):
                with self.subTest(installed=installed):
                    sqm.atomic_json(state/'installed.json',dict(version=installed,source_commit='a'*40))
                    with patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                        row=trial.report(state,state/'installed.json',1000.)
                    self.assertEqual(row['report_version'],sqm.VERSION)
                    self.assertIs(row['report_version_matches'],match)
                    if match is False:
                        self.assertEqual(row['health']['state'],'report_version_mismatch')
                        self.assertIn('unknown',trial.brief_report(row)['warning'])
                    self.assertIs(trial.brief_report(row)['report_version_matches'],match)

    def test_report_exposes_only_boot_provenance_presence(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            sqm.atomic_json(state/'recovery.json',dict(initial=[155.,30.],
                allowed=[[155.,30.]],boot_epoch=dict(boot='a'*64,source='b'*64)))
            sqm.atomic_json(state/'last-boot-recovery.json',dict(secret='private'))
            with patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                row=trial.report(state,state/'installed.json',1000.)
            self.assertTrue(row['recovery']['boot_provenance'])
            self.assertTrue(row['recovery']['boot_archive_present'])
            self.assertNotIn('a'*64,str(row))
            self.assertNotIn('b'*64,str(row))
            self.assertNotIn('private',str(row))

    def test_report_distinguishes_previous_and_current_boot_without_exporting_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            sqm.atomic_json(state/'recovery.json',dict(initial=[155.,30.],
                allowed=[[194.1,31.7]],boot_epoch=dict(boot='a'*64,source='b'*64)))
            for boot,relation in (('a'*64,'current_boot'),('c'*64,'previous_boot'),(None,'unknown')):
                with self.subTest(relation=relation),patch.object(sqm,'kernel_boot_token',return_value=boot),                         patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                    row=trial.report(state,state/'installed.json',1000.)
                    self.assertEqual(row['recovery']['journal_boot_relation'],relation)
                    self.assertEqual(trial.brief_report(row)['recovery']['journal_boot_relation'],relation)
                    self.assertNotIn('a'*64,str(row))
                    self.assertNotIn('b'*64,str(row))
                    self.assertNotIn('c'*64,str(row))
                    self.assertTrue((state/'recovery.json').exists())

    def test_expected_commit_mismatch_is_nonzero_and_still_reports_json(self):
        import contextlib
        import io
        import json
        for actual,expected_code in (('a'*40,0),('b'*40,2),(None,2)):
            with self.subTest(actual=actual),patch.object(trial.platform,'system',return_value='FreeBSD'), \
                    patch.object(trial.os,'geteuid',return_value=0), \
                    patch.object(trial.sys,'argv',['report','--compact','--expect-commit','a'*40]), \
                    patch.object(trial,'report',return_value=dict(installed_commit=actual,note='fixture')), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(trial.main(),expected_code)
                self.assertEqual(json.loads(out.getvalue())['expected_commit_matches'],expected_code==0)

    def test_oversized_numeric_values_do_not_break_projection(self):
        self.assertIsNone(trial.age(10**400,1000.))
        self.assertIsNone(trial.pair([10**400,1]))
        self.assertIsNone(trial.sample_projection({'excess_rtt_ms':10**400},1000.)['excess_rtt_ms'])

    def test_missing_or_invalid_private_files_do_not_claim_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            (state/'recovery.json').symlink_to('/nonexistent')
            with patch.object(trial.diagnostics,'read_events',side_effect=OSError):
                row=trial.report(state,state/'installed.json',1000.)
            self.assertFalse(row['health']['ready'])
            self.assertTrue(row['recovery']['present'])
            self.assertFalse(row['recovery']['readable'])
            self.assertIsNone(row['last_sample'])
            self.assertIsNone(row['events'])


    def test_performance_projection_uses_actual_cpu_and_redacts_unknown_commands(self):
        row=dict(worker_elapsed_seconds=100.,worker_cpu_seconds=22.5,
                 probe_replies=3,subprocess_calls_total=dict(route=100,ifconfig=50,
                     netstat=100,ping=300,ipfw=100))
        projected=trial.sample_projection(row,1000.)
        self.assertEqual(projected['performance']['average_cpu_percent_of_one_core'],22.5)
        self.assertEqual(projected['performance']['native_commands_per_second'],6.5)
        traffic=projected['performance']['nominal_icmp_traffic']
        self.assertEqual(traffic['request_ipv4_bytes'],25200)
        self.assertEqual(traffic['reply_ipv4_bytes_if_all_reply'],25200)
        self.assertEqual(traffic['average_request_kbit_per_second'],2.016)
        self.assertEqual(traffic['average_reply_kbit_per_second_if_all_reply'],2.016)
        self.assertEqual(projected['probe_replies'],3)
        row['subprocess_calls_total']['private-command']=1
        projected=trial.sample_projection(row,1000.)
        self.assertIsNone(projected['performance']['native_command_counts'])
        self.assertIsNone(projected['performance']['nominal_icmp_traffic'])
        self.assertNotIn('private-command',str(projected))
        self.assertIsNone(trial.performance_projection({'worker_elapsed_seconds':0})['average_cpu_percent_of_one_core'])
        self.assertIsNone(trial.performance_projection({'worker_elapsed_seconds':10,'worker_cpu_seconds':True})['average_cpu_percent_of_one_core'])


    def test_performance_wall_time_and_calls_per_sample_are_bounded(self):
        row=dict(samples_total=100,worker_elapsed_seconds=100.,
                 subprocess_calls_total=dict(route=800,ifconfig=200,
                     netstat=100,ping=300,ipfw=600),
                 subprocess_wall_seconds_total=dict(route=4.,ifconfig=1.,
                     netstat=1.,ping=30.,ipfw=12.))
        result=trial.performance_projection(row)
        self.assertEqual(result['native_calls_per_sample']['route'],8.)
        self.assertEqual(result['native_total_calls_per_sample'],20.)
        self.assertEqual(result['average_samples_per_minute'],60.)
        self.assertEqual(result['native_mean_command_ms']['ping'],100.)
        self.assertEqual(result['native_mean_command_ms']['ipfw'],20.)
        self.assertEqual(result['native_command_wall_seconds']['route'],4.)
        clean=row['subprocess_wall_seconds_total'].copy()
        for invalid in (dict(clean,route=True),dict(clean,route=10**400),
                        dict(clean,route=-1.),dict(clean,private=1.)):
            row['subprocess_wall_seconds_total']=invalid
            result=trial.performance_projection(row)
            self.assertIsNone(result['native_mean_command_ms'])
            self.assertIsNone(result['native_command_wall_seconds'])
            self.assertNotIn('private',str(result))
        row['samples_total']=True
        self.assertIsNone(trial.performance_projection(row)['native_calls_per_sample'])
        self.assertIsNone(trial.performance_projection(row)['native_total_calls_per_sample'])
        self.assertIsNone(trial.performance_projection(row)['average_samples_per_minute'])

    def test_observation_share_uses_only_consistent_valid_counts(self):
        row=dict(samples_total=120,observation=dict(full_samples=4,idle_samples=116,last_full=False))
        result=trial.sample_projection(row,1000.)
        self.assertEqual(result['observation']['idle_share_percent'],96.67)
        for obs in (dict(full_samples=4,idle_samples=115,last_full=False),
                    dict(full_samples=0,idle_samples=120,last_full=True),
                    dict(full_samples=True,idle_samples=119,last_full=False)):
            row['observation']=obs
            self.assertNotIn('observation',trial.sample_projection(row,1000.))

    def test_extended_observation_projection_is_backward_compatible_and_strict(self):
        row=dict(samples_total=120,observation=dict(full_samples=4,idle_samples=16,
            low_demand_samples=100,last_full=False,last_low_demand=True))
        result=trial.sample_projection(row,1000.)
        self.assertEqual(result['observation']['idle_share_percent'],13.33)
        self.assertEqual(result['observation']['low_demand_share_percent'],83.33)
        original=row['observation']
        for change in (dict(last_full=True),dict(low_demand_samples=99),
                       dict(last_low_demand=1),dict(low_demand_samples=True)):
            row['observation']=dict(original,**change)
            self.assertNotIn('observation',trial.sample_projection(row,1000.))

    def test_compact_keeps_fault_and_rotation_amid_routine_events(self):
        rows=[dict(event='isolated_runtime_fault',ts='old',reason='fixture'),
              dict(event='isolated_worker_ready',ts='start'),
              dict(event='isolated_baseline',ts='ready')]
        rows.extend(dict(event='applied',ts=str(i)) for i in range(50))
        rows.append(dict(event='isolated_worker_rotation',ts='rotation',outcome='completed'))
        rows.extend(dict(event='probe_result',ts=str(i)) for i in range(50,70))
        compact=trial.compact_events(rows)
        self.assertEqual([r['ts'] for r in compact],['old','ready','rotation','68','69'])
        self.assertEqual(trial.compact_events([]),[])
        self.assertEqual(len(rows),74)

    def test_compact_keeps_latest_rate_bounds_amid_later_events(self):
        rows=[dict(event='isolated_rate_bounds',ts='first'),
              dict(event='isolated_rate_bounds',ts='latest')]
        rows.extend(dict(event='isolated_worker_rotation',ts=str(i)) for i in range(20))
        compact=trial.compact_events(rows)
        self.assertIn(rows[1],compact)
        self.assertNotIn(rows[0],compact)

    def test_report_reuses_pause_projection_from_bounded_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            history=trial.diagnostics.pause_history([])
            with patch.object(trial.diagnostics,'read_events',
                              return_value={'events':[],'pause_history':history}), \
                    patch.object(trial.diagnostics,'pause_history') as recompute:
                result=trial.report(state,state/'installed.json',1000.)
            self.assertEqual(result['pause_history'],history)
            recompute.assert_not_called()

    def test_compact_report_preserves_health_sample_and_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            rows=[dict(event='isolated_runtime_fault',ts='old')]
            rows.extend(dict(event='applied',ts=str(i)) for i in range(12))
            with patch.object(trial.diagnostics,'read_events',return_value={'events':rows}):
                full=trial.report(state,state/'installed.json',1000.)
                compact=trial.report(state,state/'installed.json',1000.,compact=True)
            self.assertEqual(len(full.pop('events')),10)
            self.assertEqual([r['ts'] for r in compact.pop('events')],['old','10','11'])
            self.assertEqual(full,compact)


    def test_operating_checkpoint_projection_is_private_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            self.assertFalse(trial.operating_projection(state,700000.)['present'])
            path=state/'operating-rates.json'
            sqm.atomic_json(path,dict(schema=1,scope='a'*64,entries=[
                dict(rate_kbit=190568,confirmed_at=699900.),
                dict(rate_kbit=33000,confirmed_at=1.)]))
            result=trial.operating_projection(state,700000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'],[
                dict(rate_mbps=190.568,age_seconds=100.,within_age_limit=True),
                dict(rate_mbps=33.,age_seconds=699999.,within_age_limit=False)])
            self.assertNotIn('a'*64,str(result))
            path.chmod(0o666)
            self.assertFalse(trial.operating_projection(state,700000.)['readable'])

    def test_modern_learned_projection_redacts_per_direction_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            sqm.atomic_json(state/'learned-rates.json',dict(schema=2,scope='a'*64,
                entries=[dict(rate_kbit=189300,confirmed_at=20000.,identity='b'*64,route='c'*64),None]))
            result=trial.learned_projection(state,320000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'][0],dict(rate_mbps=189.3,age_seconds=300000.,
                within_age_limit=True,within_changed_epoch_age_limit=False))
            for value in ('a'*64,'b'*64,'c'*64):
                self.assertNotIn(value,str(result))

    def test_learned_projection_redacts_scope_and_distinguishes_expired_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            self.assertFalse(trial.learned_projection(state,30000.)['present'])
            path=state/'learned-rates.json'
            stored=dict(schema=1,identity='a'*64,route='b'*64,
                        entries=[dict(rate_kbit=174300,confirmed_at=699000.),
                                 dict(rate_kbit=30500,confirmed_at=1000.)])
            sqm.atomic_json(path,stored)
            result=trial.learned_projection(state,700000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'],[
                dict(rate_mbps=174.3,age_seconds=1000.,within_age_limit=True),
                dict(rate_mbps=30.5,age_seconds=699000.,within_age_limit=False)])
            self.assertNotIn('a'*64,str(result))
            self.assertNotIn('b'*64,str(result))
            stored['entries']=[dict(rate_kbit=True,confirmed_at=29000.),
                               dict(rate_kbit=30500,confirmed_at=10**400)]
            sqm.atomic_json(path,stored)
            self.assertEqual(trial.learned_projection(state,30000.)['directions'],[None,None])
            path.chmod(0o666)
            self.assertFalse(trial.learned_projection(state,30000.)['readable'])

    def test_interval_reports_counter_deltas_not_lifetime_averages(self):
        key=('a'*64,10,11,'c'*40,'1.16.0-rc5')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=20.,
            samples_total=90,writes_total=5,independently_confirmed_gains=3,
            limit_mbps=[180.,30.],subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100),
            observation=dict(full_samples=20,idle_samples=70,last_full=False))
        b=dict(a,updated_at=1060.,worker_elapsed_seconds=160.,worker_cpu_seconds=23.,
            samples_total=145,writes_total=7,independently_confirmed_gains=4,
            limit_mbps=[189.3,31.],subprocess_calls_total=dict.fromkeys(trial.COMMANDS,160),
            observation=dict(full_samples=25,idle_samples=110,low_demand_samples=10,
                             last_full=False,last_low_demand=True))
        result=trial.interval_delta((key,a),(key,b))
        self.assertEqual(result['cpu_percent_of_one_core'],5.)
        self.assertEqual(result['native_commands_per_second'],5.)
        self.assertEqual(result['samples'],55)
        self.assertEqual(result['writes'],2)
        self.assertEqual(result['observation']['telemetry_only_percent'],90.91)
        self.assertNotIn('a'*64,str(result))
        for changed in (dict(b,worker_cpu_seconds=1.),dict(b,samples_total=89),
                        dict(b,subprocess_calls_total=dict.fromkeys(trial.COMMANDS,99)),
                        dict(b,observation=dict(full_samples=15,idle_samples=130,last_full=True))):
            with self.assertRaises(ValueError):
                trial.interval_delta((key,a),(key,changed))
        with self.assertRaises(ValueError):
            trial.interval_delta((key,a),(('b'*64,*key[1:]),b))

    def test_interval_separates_resume_and_recovery_from_sample_writes(self):
        key=('a'*64,10,11,'c'*40,'version')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=20.,
            samples_total=100,writes_total=1,independently_confirmed_gains=1,
            rate_writes=dict(sample=1,operating_resume=0,recovery_rollback=0),
            publication=dict(metrics_replacements=50,minimum_interval_seconds=2),
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100))
        b=dict(a,updated_at=1002.,worker_elapsed_seconds=102.,worker_cpu_seconds=20.1,
            samples_total=101,writes_total=4,
            rate_writes=dict(sample=1,operating_resume=2,recovery_rollback=1),
            publication=dict(metrics_replacements=51,minimum_interval_seconds=2))
        result=trial.interval_delta((key,a),(key,b))
        first=dict(state='waiting',rounds=0,reads=0,checks=0,fallbacks=0)
        last=dict(state='active',rounds=1,reads=2,checks=1,fallbacks=0)
        def interval(start,end):
            return trial.interval_delta((key,dict(a,native_light=start)),(key,dict(b,native_light=end)))
        self.assertEqual(interval(first,last)['native_light'],dict(start_state='waiting',end_state='active',
            rounds=1,reads=2,checks=1,fallbacks=0,load_rounds=0,route_sets=0))
        load=dict(last,load_rounds=1,route_sets=2)
        self.assertEqual(interval(first,load)['native_light']['route_sets'],2)
        start=dict(first,echo_sent=0,echo_matched=0)
        end=dict(load,echo_sent=4,echo_matched=2)
        route_start=dict(first,load_rounds=0,route_sets=0,light_route_sets=0,light_cli_sets=0)
        route_end=dict(load,light_route_sets=3,light_cli_sets=1,checks=4,reads=8)
        self.assertEqual(interval(route_start,route_end)['native_light']['light_route_commands_avoided'],6)
        for bad in (load,dict(route_end,light_cli_sets=0),dict(route_end,light_cli_sets=4),
                    dict(route_end,light_route_sets=True)):
            with self.assertRaises(ValueError):
                interval(route_start,bad)
        addr_start=dict(route_start,address_reads=0,address_references=0)
        addr_end=dict(route_end,address_reads=5,address_references=2)
        self.assertEqual(interval(addr_start,addr_end)['native_light']['ifconfig_calls_avoided'],3)
        fused=dict(addr_start,fused_reads=0)
        self.assertEqual(interval(fused,dict(addr_end,fused_reads=1))['native_light']['fused_reads'],1)
        fast=dict(fused,rule_reads=0,rule_checks=0,load_references=0,rule_wall_us=0,counter_wall_us=0)
        final=dict(addr_end,fused_reads=1,rule_reads=1,rule_checks=1,load_references=1,
                   rule_wall_us=30,counter_wall_us=45)
        self.assertEqual(interval(fast,final)['native_light']['counter_wall_us'],45)
        original=dict(fast,transition_exits=0,transition_rounds=0,shaper_fast_reads=0,echo_sent=0,echo_matched=0)
        observed=dict(final,transition_exits=1,transition_rounds=1,shaper_fast_reads=1,echo_sent=9,echo_matched=9,
                      rule_reads=2,route_sets=5,address_reads=8,rounds=2,load_rounds=2)
        totals=interval(original,observed)['native_light']
        self.assertEqual(totals['ipfw_commands_avoided'],3)
        self.assertEqual(totals['transition_route_commands_avoided'],3)
        old=dict(original,route_entries=0,route_exits=0,route_entry_checks=0,route_cpu_us=0,shaper_cpu_us=0,echo_cpu_us=0)
        new=dict(observed,route_sets=6,address_reads=9,route_entries=1,route_exits=1,route_entry_checks=0,
                 route_cpu_us=1200,shaper_cpu_us=800,echo_cpu_us=300)
        self.assertEqual(interval(old,new)['native_light']['boundary_route_commands_avoided'],6)
        op_start=dict(old,**dict.fromkeys(sqm.OPERATION_FIELDS,0))
        op_start.update(proof_calls=10,poll_cpu_us=200)
        op_end=dict(new,**dict.fromkeys(sqm.OPERATION_FIELDS,0))
        op_end.update(proof_calls=13,proof_cli=1,proof_verified=2,paired_primes=1,poll_cpu_us=1200)
        detailed=dict(op_start,**dict.fromkeys(sqm.DETAIL_FIELDS,0))
        final_ops=dict(op_end,**dict.fromkeys(sqm.DETAIL_FIELDS,0))
        final_ops.update(cli_expired=1,proof_renewed=1,child_ping_us=450)
        self.assertEqual(interval(detailed,final_ops)['native_light']['child_ping_us'],450)
        first9=dict(detailed,**dict.fromkeys(sqm.COMMIT_FIELDS,0))
        last9=dict(final_ops,**dict.fromkeys(sqm.COMMIT_FIELDS,0))
        last9.update(entry_native=2,extra_native=1,commit_commands=57)
        self.assertEqual(interval(first9,last9)['native_light']['commit_commands'],57)
        with self.assertRaises(ValueError):
            interval(first9,final_ops)
        with self.assertRaises(ValueError):
            interval(op_start,final_ops)
        ops=interval(op_start,op_end)['native_light']
        self.assertEqual((ops['proof_calls'],ops['proof_verified'],ops['poll_cpu_us']),(3,2,1000))
        for bad in (dict(op_end,proof_cli=2),dict(op_end,paired_primes=4),dict(op_end,poll_cpu_us=199),new):
            with self.assertRaises(ValueError):
                interval(op_start,bad)
        burst=dict(new,rule_reads=30,rule_checks=2,shaper_fast_reads=28)
        self.assertIsNotNone(sqm.project_native_light(dict(native_light=burst)))
        self.assertEqual(interval(dict(old,echo_c_rounds=0,echo_io_rounds=0),
                                  dict(new,echo_c_rounds=3,echo_io_rounds=2))['native_light']['echo_io_rounds'],2)
        self.assertIsNone(sqm.project_native_light(dict(native_light=dict(new,echo_c_rounds=3,echo_io_rounds=4))))
        self.assertEqual(interval(dict(old,echo_c_rounds=0),dict(new,echo_c_rounds=3))['native_light']['echo_c_rounds'],3)
        self.assertIsNone(sqm.project_native_light(dict(native_light=dict(new,echo_c_rounds=4))))
        hot=dict(burst,long_rule_checks=1,rule_reads=40,shaper_fast_reads=38)
        self.assertIsNotNone(sqm.project_native_light(dict(native_light=hot)))
        for bad in (dict(hot,long_rule_checks=True),dict(hot,long_rule_checks=2),
                    dict(hot,rule_reads=41,shaper_fast_reads=39),dict(hot,long_rule_checks=0)):
            self.assertIsNone(sqm.project_native_light(dict(native_light=bad)))
        for bad in (dict(burst,rule_reads=31),dict(burst,rule_checks=1),dict(burst,shaper_fast_reads=0)):
            self.assertIsNone(sqm.project_native_light(dict(native_light=bad)))
        costs=trial.sample_projection(dict(native_light=new),0)['load_costs']
        self.assertEqual(costs['reference_share_percent'],50)
        self.assertNotIn('adapter_cpu_us_per_sample',costs)
        for missing in (0,True,None,-1):
            empty=trial.sample_projection(dict(native_light=old,samples_total=missing),0)['load_costs']
            self.assertIsNone(empty['reference_share_percent'])
            self.assertNotIn('rule_wall_us_per_sample',empty)
        measured=trial.sample_projection(dict(native_light=new,samples_total=10),0)['load_costs']
        self.assertEqual(measured['adapter_cpu_us_per_sample'],dict(route=120.,shaper=80.,echo=30.))
        self.assertEqual(measured['rule_wall_us_per_sample'],3.)
        self.assertEqual(measured['counter_route_wall_us_per_sample'],4.5)
        self.assertEqual(costs['broker_thread_cpu_ms'],dict(route=1.2,shaper=.8,echo=.3))
        for bad in (dict(new,route_entries=3),dict(new,route_cpu_us=True),dict(new,route_entry_checks=2)):
            self.assertIsNone(sqm.project_native_light(dict(native_light=bad)))
        for k in ('transition_exits','shaper_fast_reads'):
            with self.assertRaises(ValueError):
                interval(original,dict(observed,**{k:2}))
        for invalid in (dict(final,rule_checks=2),dict(final,rule_wall_us=-1),dict(final,rule_checks=0)):
            with self.assertRaises(ValueError):
                interval(fast,invalid)
        for bad in (addr_end,dict(addr_end,fused_reads=6),dict(addr_end,fused_reads=True)):
            with self.assertRaises(ValueError):
                interval(fused,bad)
        for bad in (route_end,dict(addr_end,address_reads=4),dict(addr_end,address_references=6)):
            with self.assertRaises(ValueError):
                interval(addr_start,bad)
        extra=dict(end,transition_rounds=1,echo_sent=6)
        zero=dict(start,load_rounds=0,route_sets=0,transition_rounds=0)
        self.assertEqual(interval(zero,extra)['native_light']['transition_rounds'],1)
        for bad in (dict(extra,echo_sent=5),dict(extra,transition_rounds=-1),end):
            with self.assertRaises(ValueError):
                interval(zero,bad)
        measured=interval(start,end)
        self.assertEqual(measured['native_light']['echo_matched'],2)
        self.assertGreater(measured['nominal_icmp_request_kbit_per_second'],result['nominal_icmp_request_kbit_per_second'])
        for bad in (load,dict(end,echo_sent=2),dict(end,echo_matched=5),dict(end,echo_sent=True)):
            with self.assertRaises(ValueError):
                interval(start,bad)
        for bad in (dict(load,route_sets=1),dict(load,load_rounds=2),dict(last,reads=1),dict(last,rounds=True),dict(last,state='private'),
                    dict(last,addr='secret'),None):
            with self.assertRaises(ValueError):
                interval(first,bad)
        with self.assertRaises(ValueError):
            interval(last,first)
        self.assertEqual(result['writes'],3)
        self.assertEqual(result['rate_writes'],dict(sample=0,operating_resume=2,recovery_rollback=1))
        self.assertEqual(result['publication'],dict(metrics_replacements=1,minimum_interval_seconds=2))
        tracked=trial.interval_delta((key,dict(a,publication=dict(a["publication"],emit_bytes=10))),
                                     (key,dict(b,publication=dict(b["publication"],emit_bytes=70))))
        self.assertEqual(tracked["installed_commit"],key[3])
        self.assertEqual(tracked["installed_version"],key[4])
        self.assertEqual(tracked["publication"]["emit_bytes"],60)
        for changed in (dict(b,rate_writes=dict(sample=0,operating_resume=3,recovery_rollback=1)),
                        dict(b,publication=dict(metrics_replacements=52,minimum_interval_seconds=2)),
                        dict(b,rate_writes=None)):
            with self.assertRaises(ValueError):
                trial.interval_delta((key,a),(key,changed))

    def test_interval_commit_mismatch_does_not_sleep(self):
        from unittest.mock import Mock
        sleep=Mock()
        capture=Mock(return_value=(('a'*64,10,11,'c'*40,'version'),{}))
        with self.assertRaises(ValueError):
            trial.interval_report(60,'d'*40,capture=capture,sleep=sleep)
        sleep.assert_not_called()
        with self.assertRaises(ValueError):
            trial.interval_report(301,capture=capture,sleep=sleep)
        self.assertEqual(capture.call_count,1)

    def test_interval_mean_uses_sample_sums_and_exact_wall_deltas(self):
        key=('a'*64,10,11,'c'*40,'version')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=20.,
            samples_total=100,writes_total=0,independently_confirmed_gains=0,
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100),
            subprocess_wall_seconds_total=dict.fromkeys(trial.COMMANDS,1.0004),
            traffic_sample_sum_milli_mbps=[100000,200000])
        b=dict(a,updated_at=1060.,worker_elapsed_seconds=160.,worker_cpu_seconds=23.,
            samples_total=150,subprocess_calls_total=dict.fromkeys(trial.COMMANDS,150),
            subprocess_wall_seconds_total=dict.fromkeys(trial.COMMANDS,2.0006),
            traffic_sample_sum_milli_mbps=[5100000,700000])
        result=trial.interval_delta((key,a),(key,b))
        self.assertEqual(result['traffic_sample_mean_mbps'],[100.,10.])
        self.assertEqual(result['native_command_wall_seconds'],dict.fromkeys(trial.COMMANDS,1.0002))
        self.assertEqual(result['native_calls_per_sample_by_command'],dict.fromkeys(trial.COMMANDS,1.))
        for totals in ([0,700000],[True,700000],[15000000001,700000]):
            with self.assertRaises(ValueError):
                trial.interval_delta((key,a),(key,dict(b,traffic_sample_sum_milli_mbps=totals)))
        b.pop('traffic_sample_sum_milli_mbps')
        self.assertIsNone(trial.interval_delta((key,a),(key,b))['traffic_sample_mean_mbps'])

    def test_compact_retains_latest_fault_even_after_many_lifecycle_events(self):
        rows=[dict(event='fatal',ts='first'),dict(event='isolated_runtime_fault',ts='last')]
        rows.extend(dict(event='isolated_worker_rotation',ts=str(i)) for i in range(20))
        compact=trial.compact_events(rows)
        self.assertNotIn(rows[0],compact)
        self.assertEqual(compact[0],rows[1])
        self.assertEqual(len(compact),7)


    def test_compact_keeps_latest_learned_decision_per_direction(self):
        rows=[dict(event='isolated_learned_decision',ts='old',direction='up'),
              dict(event='isolated_learned_decision',ts='new',direction='up'),
              dict(event='isolated_learned_decision',ts='down',direction='down')]
        rows.extend(dict(event='isolated_worker_rotation',ts=str(i)) for i in range(20))
        result=trial.compact_events(rows)
        self.assertNotIn(rows[0],result)
        self.assertIn(rows[1],result)
        self.assertIn(rows[2],result)
        self.assertEqual(len(result),8)


    def test_brief_report_preserves_verdicts_and_latest_sample_without_verbose_timing(self):
        row=dict(schema=1,installed_commit='a'*40,expected_commit_matches=False,
                 health=dict(ready=False,state='reported_fault'),recovery=dict(present=True),
                 last_sample=dict(samples_total=120,limit_mbps=[155.,30.],age_seconds=10.,
                     performance=dict(average_cpu_percent_of_one_core=8.,
                                      native_command_counts={'ping':360},
                                      native_mean_command_ms={'ping':25.},
                                      secret='private')),
                 events=[dict(event='fatal',ts='old')],secret='private')
        out=trial.brief_report(row)
        self.assertFalse(out['expected_commit_matches'])
        self.assertEqual(out['health'],row['health'])
        self.assertEqual(out['recovery'],row['recovery'])
        self.assertEqual(out['events'],row['events'])
        self.assertEqual(out['last_sample']['performance'],dict(
            average_cpu_percent_of_one_core=8.,native_command_counts={'ping':360}))
        self.assertNotIn('private',str(out))
        self.assertIsNone(trial.brief_report(dict(row,last_sample=None,events=None))['events'])

    def test_combined_telemetry_only_share_includes_both_light_modes(self):
        row=dict(samples_total=100,observation=dict(full_samples=25,idle_samples=50,
            low_demand_samples=25,last_full=False,last_low_demand=True))
        self.assertEqual(trial.sample_projection(row,1000.)['observation']['telemetry_only_percent'],75.)


    def test_secondary_step_report_is_separate_from_primary_and_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            common=dict(identity='a'*64,route='b'*64)
            primary=dict(common,rate_kbit=186900,confirmed_at=29000.)
            lower=dict(common,rate_kbit=179300,confirmed_at=29900.)
            sqm.atomic_json(state/'learned-rates.json',dict(schema=3,scope='c'*64,
                entries=[primary,None],last_confirmed=[lower,None]))
            result=trial.learned_projection(state,30000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'][0]['rate_mbps'],186.9)
            self.assertEqual(result['last_confirmed_steps'][0]['rate_mbps'],179.3)
            self.assertEqual(result['last_confirmed_steps'][0]['age_seconds'],100.)
            for key in ('a','b','c'):
                self.assertNotIn(key*64,str(result))

    def test_stop_matches_reported_session_without_exposing_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            receipt=dict(schema=1,version=sqm.VERSION,event='supervisor_finished',
                reason='sigterm',outcome='stopped',runtime_session='a'*64,
                supervisor_pid=1234,worker_status=0,stop_signal='sigterm',
                requested_stop=True,fault=False,ts='1970-01-01T00:15:00+00:00')
            sqm.atomic_json(state/'last-isolated-stop.json',receipt)
            status=dict(runtime='isolated',runtime_session='a'*64,
                        supervisor_pid=1234,version=sqm.VERSION,phase='stopped')
            cases=[(status,True),(dict(status,runtime_session='b'*64),False),
                   (dict(status,supervisor_pid=4321),False),
                   (dict(status,version='99.0.0'),False),
                   (dict(status,supervisor_pid=1234.0),None),
                   (dict(status,version=None),None),({},None)]
            for snapshot,expected in cases:
                with self.subTest(expected=expected,snapshot=snapshot):
                    sqm.atomic_json(state/'status.json',snapshot)
                    with patch.object(sqm,'runtime_health',return_value={'ready':False}), \
                            patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                        row=trial.report(state,state/'installed.json',1000.)
                    result=row['last_stop']
                    self.assertTrue(result['readable'])
                    self.assertIs(result['matches_last_reported_session'],expected)
                    self.assertFalse(row['health']['ready'])
                    self.assertNotIn('a'*64,str(result))
                    self.assertNotIn('b'*64,str(result))
                    self.assertNotIn('supervisor_pid',str(result))
                    self.assertEqual(trial.brief_report(row)['last_stop'],result)

    def test_historical_sample_requires_typed_matching_session_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            status=dict(runtime='isolated',runtime_session='a'*64,supervisor_pid=12,
                        phase='fault',version=sqm.VERSION,updated_at=900.)
            envelope=dict(session='a'*64,supervisor_pid=12,
                          metrics=dict(version=sqm.VERSION,samples_total=4,updated_at=899.))
            with patch.object(sqm,'runtime_health',return_value={'ready':False}), \
                    patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                for st,env,expected in (
                    (status,envelope,True),
                    (status,dict(envelope,supervisor_pid=12.0),False),
                    (dict(status,version=None),dict(envelope,metrics={'version':None}),False),
                    (dict(status,version='invalid'),dict(envelope,metrics={'version':'invalid'}),False),
                ):
                    sqm.atomic_json(state/'status.json',st)
                    sqm.atomic_json(state/'isolated-metrics.json',env)
                    row=trial.report(state,state/'installed.json',1000.)
                    self.assertEqual(row['last_sample'] is not None,expected)

    def test_quiet_metrics_wait_and_session_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            meta=state/'installed.json'
            status=dict(runtime='isolated',runtime_session='a'*64,supervisor_pid=12,
                        worker_pid=13,phase='running',version=sqm.VERSION)
            sqm.atomic_json(state/'status.json',status)
            sqm.atomic_json(meta,dict(version=sqm.VERSION,source_commit='c'*40))
            old=dict(worker_pid=13,supervisor_pid=12,version=sqm.VERSION,
                     probe_quorum=True,updated_at=996.,observation=dict(last_full=False))
            fresh=dict(old,updated_at=1000.)
            with patch.object(trial.time,'time',return_value=1000.),patch.object(trial.time,'sleep') as sleep:
                with patch.object(sqm,'load_metrics',side_effect=[old,fresh]):
                    self.assertEqual(trial.interval_snapshot(state,meta)[1],fresh)
                    sleep.assert_called_once_with(.5)
                sleep.reset_mock()
                full=dict(old,observation=dict(last_full=True))
                with patch.object(sqm,'load_metrics',side_effect=[full,fresh]):
                    self.assertEqual(trial.interval_snapshot(state,meta)[1],fresh)
                    sleep.assert_called_once_with(.5)
                sleep.reset_mock()
                with patch.object(sqm,'load_metrics',side_effect=[old]*17+[fresh]):
                    self.assertEqual(trial.interval_snapshot(state,meta)[1],fresh)
                    self.assertEqual(sleep.call_count,17)
                sleep.reset_mock()
                for previous in (old,full):
                    stale=dict(previous,updated_at=982.)
                    with patch.object(sqm,'load_metrics',side_effect=[stale,fresh]):
                        self.assertEqual(trial.interval_snapshot(state,meta,watch=True)[1],fresh)
                        sleep.assert_called_once_with(1.)
                    sleep.reset_mock()
                with patch.object(sqm,'load_metrics',return_value=full):
                    with self.assertRaises(ValueError):
                        trial.interval_snapshot(state,meta,watch=True)
                    self.assertEqual(sleep.call_count,21)
                sleep.reset_mock()
                with patch.object(sqm,'load_metrics',return_value=old):
                    with self.assertRaises(ValueError):
                        trial.interval_snapshot(state,meta)
                    self.assertEqual(sleep.call_count,18)
                    sleep.side_effect=lambda _:sqm.atomic_json(state/'status.json',dict(status,runtime_session='b'*64))
                    with self.assertRaisesRegex(ValueError,'Session changed'):
                        trial.interval_snapshot(state,meta)

    def test_offline_comparison_gates_incompatible_load_and_bad_inputs(self):
        import io,json
        before=dict(schema=1,ok=True,installed_version='1.19.0-rc6',installed_commit='a'*40,
            samples=120,interval_seconds=120,cpu_seconds=6.,writes=0,
            native_command_counts=dict.fromkeys(trial.COMMANDS,120),
            observation=dict(telemetry_only_percent=75.),traffic_sample_mean_mbps=[20.,2.],
            native_light=dict(start_state='active',end_state='active',fallbacks=0),
            publication=dict(metrics_replacements=30))
        after=dict(before,cpu_seconds=4.5,installed_version='1.19.0-rc8',installed_commit='b'*40)
        raw=(json.dumps(before)+chr(10)+json.dumps(after)+chr(10)).encode()
        result=trial.compare_stream(io.BytesIO(raw))
        self.assertEqual(result['cpu_change_percent'],-25.)
        self.assertNotIn('heartbeat_per_minute',result['delta'])
        a=dict(before,publication=dict(metrics_replacements=30,heartbeat_replacements=40))
        b=dict(after,publication=dict(metrics_replacements=30,heartbeat_replacements=20),cpu_seconds=7)
        pair=trial.compare_intervals(a,b)
        self.assertEqual(pair['delta']['heartbeat_per_minute'],-10)
        sinks=dict.fromkeys(sqm.WRITE_BYTES,0)
        x=dict(before,publication=dict(metrics_replacements=30,write_bytes=dict(sinks,archive=1200)))
        y=dict(after,publication=dict(metrics_replacements=30,write_bytes=dict(sinks,metrics=120)))
        self.assertNotIn('broker_bytes_per_sample',trial.compare_intervals(x,b)['delta'])
        payload=trial.compare_intervals(x,y)['delta']
        self.assertEqual((payload['archive_bytes_per_sample'],payload['broker_bytes_per_sample']),(-10.,-9.))
        for bad in (None,{},dict(sinks,extra=0),dict(sinks,archive=True),dict(sinks,metrics=-1)):
            with self.assertRaises(ValueError):
                trial.compare_intervals(x,dict(y,publication=dict(metrics_replacements=30,write_bytes=bad)))
        self.assertEqual(pair['increases_over_10_percent'],['cpu_ms_per_sample'])
        self.assertIsNone(trial.compare_intervals(a,dict(b,writes=1))['increases_over_10_percent'])
        for change in (dict(writes=2),dict(interval_seconds=30),dict(traffic_sample_mean_mbps=[180.,5.])):
            self.assertIsNone(trial.compare_intervals(before,dict(after,**change))['cpu_change_percent'])
        for bad in (raw+raw,raw[:10],b'x'*70000):
            with self.assertRaises(ValueError):
                trial.compare_stream(io.BytesIO(bad))
        for change in (dict(cpu_seconds=float('nan')),dict(samples=True),
                       dict(native_light=dict(before['native_light'],partial_cli=True)),
                       dict(native_light=dict(before['native_light'],fallbacks=1))):
            with self.assertRaises(ValueError):
                trial.compare_intervals(before,dict(after,**change))

    def test_coalesced_publication_projection(self):
        row=dict(samples_total=60,publication=dict(metrics_replacements=12,minimum_interval_seconds=2))
        pub=trial.sample_projection(row,0)['publication']
        self.assertEqual((pub['coalesced_samples'],pub['coalesced_percent']),(48,80.))
        self.assertNotIn('coalesced_samples',row['publication'])
        row['publication']['write_bytes']=dict.fromkeys(sqm.WRITE_BYTES,1048576)
        row['worker_elapsed_seconds']=1800
        self.assertEqual(trial.sample_projection(row,0)['publication']['broker_mib_per_hour_by_sink'],
                         dict.fromkeys(sqm.WRITE_BYTES,2.0))

    def test_interval_snapshot_rejects_missing_version_and_float_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            meta=state/'installed.json'
            status=dict(runtime='isolated',runtime_session='a'*64,supervisor_pid=12,
                        worker_pid=13,phase='running',version=sqm.VERSION)
            installed=dict(version=sqm.VERSION,source_commit='c'*40)
            metrics=dict(worker_pid=13,supervisor_pid=12,version=sqm.VERSION,
                         probe_quorum=True,updated_at=999.)
            for st,md,sample,expected in (
                (status,installed,metrics,True),
                (dict(status,version=None),dict(installed,version=None),dict(metrics,version=None),False),
                (status,installed,dict(metrics,supervisor_pid=12.0),False),
                (status,installed,dict(metrics,worker_pid=13.0),False),
            ):
                sqm.atomic_json(state/'status.json',st)
                sqm.atomic_json(meta,md)
                with patch.object(sqm,'load_metrics',return_value=sample):
                    if expected:
                        key,result=trial.interval_snapshot(state,meta,1000.)
                        self.assertEqual(key[3:],('c'*40,sqm.VERSION))
                        self.assertEqual(result,metrics)
                    else:
                        with self.assertRaises(ValueError):
                            trial.interval_snapshot(state,meta,1000.)

    def test_resource_projection_rejects_foreign_duplicate_or_malformed_processes(self):
        good=b'10 11 0 20480 65536 Wed Dec 16  7:00:00 2026\n11 1 0 10240 32768 Wed Dec 16 07:00:00 2026\n'
        good=good.replace(b' 7:00:',b' 07:00:')
        observed=trial.process_rows(good,(10,11))
        self.assertEqual(observed[10]['rss_kib'],20480)
        aligned=good.replace(b'Dec 16  07:',b'Dec   16 07:')
        self.assertEqual(trial.process_rows(aligned,(10,11)),observed)
        single_day=good.replace(b'Dec 16',b'Dec  6')
        self.assertEqual(trial.process_rows(single_day,(10,11))[10]['start'],
                         'Wed Dec 6 07:00:00 2026')
        for bad in (good.replace(b'10 11 0',b'12 11 0'),
                    good.replace(b'10 11 0',b'10 11 1998'),
                    good.replace(b'20480',b'999999'),
                    good.splitlines()[0],good+good.splitlines()[0]+b'\n',
                    good.replace(b'2026',b'/private/path')):
            with self.assertRaises(ValueError):
                trial.process_rows(bad,(10,11))

    def test_numeric_descriptor_projection_excludes_metadata_and_private_paths(self):
        header=b'PID COMM FD T V FLAGS REF OFFSET PRO NAME\n'
        body=b'10 python3 cwd v d r 1 0 - /private/path\n10 python3 0 v c r 1 0 - /dev/null\n10 python3 9 s - rw 1 0 UDS /private/socket\n'
        self.assertEqual(trial.descriptor_count(header+body,10),2)
        for bad in (header,header+body+body,header+body.replace(b'10 python3 9',b'11 python3 9'),
                    header+body.replace(b'python3 9',b'python3 unknown'),b''):
            with self.assertRaises(ValueError):
                trial.descriptor_count(bad,10)

    def test_resource_observation_brackets_exact_pid_and_parent(self):
        from unittest.mock import Mock
        import subprocess
        key=('a'*64,10,11,'c'*40,'1.17.0-rc3')
        ps=b'10 11 0 20480 65536 Wed Dec 16 07:00:00 2026\n11 1 0 10240 32768 Wed Dec 16 07:00:00 2026\n'
        def fds(pid):
            return b'PID COMM FD T V FLAGS REF OFFSET PRO NAME\n'+str(pid).encode()+b' python3 0 v c r 1 0 - /private/path\n'
        for change in (None,ps.replace(b'07:00:00',b'07:00:01',1),ps.replace(b'10 11',b'10 12')):
            run=Mock(side_effect=[subprocess.CompletedProcess([],0,v,b'') for v in
                                  (ps,fds(10),fds(11),ps if change is None else change)])
            if change is not None:
                with self.assertRaises(ValueError):
                    trial.process_resources(key,run=run)
            else:
                identity,out=trial.process_resources(key,run=run)
                self.assertEqual(out['broker'],dict(rss_kib=20480,vsz_kib=65536,open_descriptors=1))
                self.assertEqual(out['supervisor']['rss_kib'],10240)
                self.assertNotIn('/private/path',str(out))
            self.assertEqual(run.call_count,4)
            self.assertEqual(run.call_args_list[1].args[0],('/usr/bin/procstat','-f','10'))
            self.assertTrue(all(call.kwargs['check'] and call.kwargs['close_fds'] for call in run.call_args_list))

    def test_latest_visible_fallback_segment_excludes_older_events_and_overlap(self):
        def sample(second,reason='transport',outcome='fallback'):
            return dict(ts=f'2026-12-27T18:00:{second:02d}Z',event='isolated_native_light',
                        outcome=outcome,reason=reason,rounds=10,detail='private')
        def close(second,reason='transport'):
            return sample(second,reason,'recovered')
        def latest(events):
            return trial.fallback_summary(events)['latest_segment']
        pairs=[sample(10),sample(12,'quorum'),close(20),close(25,'quorum'),sample(30),close(35)]
        for label in ('isolated_rate_bounds','supervisor_finished','isolated_runtime_fault'):
            segment=latest([sample(0),close(9),sample(9,'wan'),dict(event=label)]+pairs)
            self.assertEqual(segment,dict(after=label,counts=dict(transport=2,quorum=1),
                paired=3,unmatched_recoveries=0,union_seconds=20))
        self.assertIsNone(latest(pairs)['after'])
        self.assertEqual(latest([sample(5),close(5)])['union_seconds'],0)
        for events in ([],pairs+[sample(40)],pairs+[close(38)],pairs+[sample(36),sample(37),close(38)],
                       pairs+[sample(1),close(2)],pairs+[sample(42),close(40)],pairs+[sample(99),close(45)]):
            self.assertIsNone(latest(events)['union_seconds'])
        self.assertEqual(latest([sample(5),dict(event='supervisor_finished'),close(8)])['unmatched_recoveries'],1)

    def test_bounded_transport_summary(self):
        row=dict(ts='2026-12-27T18:00:00+00:00',event='isolated_native_light',
                 outcome='fallback',reason='transport',rounds=10)
        out=trial.fallback_summary([row,dict(row,transport_kind='network',transport_phase='probe'),
            dict(row,outcome='recovered'),dict(row,reason='private')])
        self.assertEqual(out['repeated'],['transport'])
        self.assertEqual(out['pending_in_tail'],{})
        self.assertEqual(trial.fallback_summary([row])['pending_in_tail'],{'transport':row['ts']})
        self.assertEqual(trial.fallback_summary([row,row])['pending_in_tail'],{'transport':None})
        self.assertEqual(trial.fallback_summary([row,dict(event='supervisor_finished')])['pending_in_tail'],{})
        self.assertIsNone(out['timing']['transport']['total_seconds'])
        end=dict(row,outcome='recovered',ts='2026-12-27T18:00:49+00:00')
        stats=trial.fallback_summary([row,end,row,dict(event='isolated_rate_bounds'),end,row])
        self.assertEqual(stats['unmatched_recoveries'],1)
        self.assertEqual(stats['transport_timing']['unspecified']['unpaired'],2)
        self.assertIsNone(out['last_paired_transport'])
        self.assertEqual(out['transport_timing']['network']['paired'],0)
        pair=trial.fallback_summary([dict(row,transport_kind='descriptor',transport_phase='probe',detail='private'),end])
        self.assertEqual(pair['last_paired_transport'],dict(kind='descriptor',phase='probe',
            started_at=row['ts'],recovered_at=end['ts'],seconds=49))
        self.assertEqual(pair['transport_by_phase_kind']['probe']['descriptor'],
                         dict(paired=1,unpaired=0,total_seconds=49,longest_seconds=49))
        self.assertEqual(stats['transport_by_phase_kind']['unspecified']['unspecified']['unpaired'],2)
        repeated=trial.fallback_summary([row,end]*100+[row,dict(end,ts=row['ts'])])
        self.assertEqual(repeated['longest_paired_transport']['seconds'],49)
        self.assertEqual(repeated['last_paired_transport']['seconds'],0)
        self.assertEqual(repeated['timing']['transport']['total_seconds'],4900)
        self.assertIsNone(out['longest_paired_transport'])
        self.assertEqual(pair['transport_timing']['descriptor']['total_seconds'],49)
        self.assertEqual(pair['transport_phase_timing']['probe']['total_seconds'],49)
        self.assertEqual(stats['transport_phase_timing']['unspecified']['unpaired'],2)
        self.assertIsNone(out['transport_phase_timing']['probe']['total_seconds'])
        self.assertNotIn('private',str(pair))
        self.assertEqual(stats['last_paired_recovery'],dict(transport=dict(seconds=49,recovered_at=end['ts'])))
        self.assertEqual(out['last_paired_recovery'],{})
        self.assertEqual(stats['timing']['transport'],dict(paired=1,unpaired=2,total_seconds=49,longest_seconds=49))
        reverse=trial.fallback_summary([dict(end,outcome='fallback'),dict(row,outcome='recovered')])
        self.assertIsNone(reverse['timing']['transport']['longest_seconds'])
        self.assertEqual(out['counts'],dict(transport=2))
        self.assertEqual(out['transport_phases'],dict(probe=1,unspecified=1))
        self.assertEqual(out['transport_kinds'],dict(network=1,unspecified=1))
        self.assertNotIn('private',str(out))

    def test_watch_command_impact_requires_paired_evidence(self):
        def report(version,ipfw,route,netstat,traffic=10):
            counts=dict.fromkeys(trial.COMMANDS,0)
            counts.update(ipfw=ipfw,route=route,netstat=netstat,ifconfig=500)
            return dict(schema=1,ok=True,hours=72,observations=289,missed=0,state='within_budget',
                installed_version=version,installed_commit='a'*40,alerts=[],
                cpu_percent_one_core=3.,samples_per_minute=56.,
                watch_costs=dict(mean_mbps=[traffic,2],command_calls_per_1000_samples=counts))
        old=report('1.20.0-rc26',600,300,100)
        new=report('1.21.0-rc25',300,350,50)
        def impact(a,b):
            return trial.compare_watches(a,b)['command_impact']
        result=impact(old,new)
        self.assertEqual(result['avoided_by_command_per_1000'],dict(ipfw=300,route=-50,netstat=50))
        self.assertEqual(trial.compare_watches(old,new)['cost_outcome'],'insufficient_data')
        self.assertEqual(trial.compare_watches(old,dict(new,alerts=['not_ready']))['cost_outcome'],'review')
        self.assertEqual((result['avoided_per_1000'],result['savings_percent'],result['increased']),
                         (300,30,['route']))
        for item in (old,new):
            item['watch_costs'].update(cpu_ms_per_sample=10,broker_bytes_per_sample=512,
                                       output_blocks_per_1000_samples=100)
        self.assertEqual(trial.compare_watches(old,new)['cost_outcome'],'lower_cost')
        self.assertEqual(trial.compare_watches(old,old)['cost_outcome'],'unchanged')
        # Combined small increases can reverse a win even below per-command thresholds.
        counts=dict(old['watch_costs']['command_calls_per_1000_samples'],ipfw=590,ping=20)
        shift=trial.compare_watches(old,dict(old,watch_costs=dict(old['watch_costs'],
                                    command_calls_per_1000_samples=counts)))
        self.assertEqual(shift['cost_outcome'],'tradeoff')
        self.assertEqual(shift['all_command_impact']['avoided_per_1000'],-10)
        self.assertEqual(shift['all_command_impact']['increased'],['ping'])
        new['watch_costs']['broker_bytes_per_sample']=513
        self.assertEqual(trial.compare_watches(old,new)['cost_outcome'],'tradeoff')
        self.assertIsNone(impact(report('1.20.0-rc26',0,0,0),new)['savings_percent'])
        for a in (dict(old,watch_costs={}),report('1.20.0-rc26',600,300,100,35),
                  dict(old,watch_costs=dict(old['watch_costs'],mean_mbps=None))):
            self.assertFalse(impact(a,new)['comparable'])
            self.assertNotIn('avoided_per_1000',impact(a,new))

    def test_watch_observation_groups_compare_only_complete_matching_windows(self):
        def report(groups):
            return dict(schema=1,ok=True,hours=24,observations=97,missed=0,state='within_budget',
                installed_version='1.21.0-rc40',installed_commit='a'*40,alerts=[],
                cpu_percent_one_core=2.,samples_per_minute=56.,watch_costs=groups)
        def compare(a,b):
            return trial.compare_watches(report(a),report(b))['observation_comparison']
        row=dict(intervals=92,full_sample_percent=40,cpu_ms_per_sample=18,
                 calls_per_second=dict(route=2,ipfw=3))
        def group(**changes):
            return dict(observation_windows=dict(mixed=dict(row,**changes),affected=dict(row,intervals=4)))
        old=group()
        pair=compare(old,group(cpu_ms_per_sample=12,calls_per_second=dict(route=1)))
        self.assertEqual(pair['mixed']['delta'],dict(cpu_ms_per_sample=-6,route_per_second=-1,
                                                    full_sample_percent=0))
        self.assertIsNone(pair['affected']['delta'])
        self.assertEqual(compare(old,{})['mixed']['reason'],'missing_group')
        self.assertIsNone(compare(old,group(full_sample_percent=51))['mixed']['delta'])
        for bad in (dict(intervals=91),dict(intervals=True),dict(cpu_ms_per_sample=float('nan')),
                    dict(calls_per_second={'unknown':1}),dict(calls_per_second={'route':False})):
            with self.assertRaises(ValueError):
                compare(old,group(**bad))

    def test_watch_comparison_refuses_gaps_and_keeps_missing_bytes_unknown(self):
        import io,json
        a=dict(schema=1,ok=True,hours=72,observations=289,missed=0,state='within_budget',
               installed_version='1.19.0-rc12',installed_commit='a'*40,alerts=[],
               cpu_percent_one_core=4.,samples_per_minute=58.)
        b=dict(a,installed_commit='b'*40,installed_version='1.20.0-rc2',cpu_percent_one_core=3.,
               watch_costs=dict(broker_payload_mib_per_hour=4.5))
        stream=io.BytesIO((json.dumps(a,indent=2)+'\n'+json.dumps(b)).encode())
        for bad in ('{"x":0,"x":1}','NaN','1e9999','Infinity'):
            for watches in (True,False):
                raw=(json.dumps(a)+'\n'+json.dumps(b)[:-1]+',"extra":'+bad+'}').encode()
                with self.assertRaisesRegex(ValueError,'comparison'):
                    trial.compare_stream(io.BytesIO(raw),watches=watches)
        result=trial.compare_stream(stream,watches=True)
        self.assertEqual(result['delta']['cpu_percent_one_core'],-1.)
        self.assertNotIn('broker_payload_mib_per_hour',result['delta'])
        self.assertEqual(result['relative_percent']['cpu_percent_one_core'],-25)
        self.assertEqual(result['commits'],['a'*40,'b'*40])
        self.assertEqual(result['regressions'],[])
        self.assertEqual(result['workload'],'unknown')
        def memory(n):
            return dict(a,watch_costs=dict(mean_mbps=[50,2]),resources=dict(
                supervisor=dict(rss_after_warmup=dict(last_six_median_kib=n))))
        before,after=memory(15000),memory(14000)
        for row,initial in ((before,14000),(after,14500)):
            row['resources']['supervisor']['rss_after_warmup'].update(hours=71,first_six_median_kib=initial)
        growth=trial.compare_watches(before,after)['rss_growth_comparison']
        self.assertIsNone(growth['broker'])
        self.assertEqual(growth['supervisor'],dict(hours=71,before_growth_kib=1000,
                        after_growth_kib=-500,delta_growth_kib=-1500))
        after['watch_costs']['mean_mbps']=[100,10]
        self.assertIsNone(trial.compare_watches(before,after)['rss_growth_comparison']['supervisor'])
        for bad in (True,70,72):
            after['resources']['supervisor']['rss_after_warmup']['hours']=bad
            with self.assertRaises(ValueError):
                trial.compare_watches(before,after)
        key='supervisor_rss_last_six_median_kib'
        self.assertEqual(trial.compare_watches(memory(10000),memory(15000))['regressions'],[key])
        self.assertEqual(trial.compare_watches(memory(15000),memory(12000))['savings_percent'][key],20)
        self.assertNotIn(key,trial.compare_watches(a,memory(12000))['delta'])
        for bad in (False,-1,float('nan')):
            with self.assertRaises(ValueError):
                trial.compare_watches(memory(10000),memory(bad))
        def compare(pair):
            return trial.compare_watches(dict(a,watch_costs=dict(mean_mbps=[50,2])),
                                         dict(b,watch_costs=dict(mean_mbps=pair)))
        def measured(cost):
            return dict(a,watch_costs=dict(mean_mbps=[50,2],
                        adapter_cpu_us_per_sample=dict(route=1,echo=2,shaper=cost)))
        def disk(n):
            return dict(a,watch_costs=dict(mean_mbps=[50,2],
                        broker_mib_per_hour_by_sink=dict.fromkeys(trial.sqm.WRITE_BYTES,n),
                        output_ops_per_1000_by_role=dict(broker=n,children=0,supervisor=n)))
        for previous,current,expected in ((0,.25,False),(0,.251,True),(5,6,False),(5,6.1,True)):
            candidate=disk(previous)
            candidate['watch_costs']['broker_mib_per_hour_by_sink']['archive']=current
            self.assertEqual(trial.compare_watches(disk(previous),candidate)['regressions'],
                             ['archive_mib_per_hour'] if expected else [])
        candidate=disk(1)
        candidate['watch_costs']['output_ops_per_1000_by_role']['children']=11
        self.assertEqual(trial.compare_watches(disk(1),candidate)['regressions'],
                         ['children_output_ops_per_1000_samples'])
        candidate['watch_costs']['mean_mbps']=[0,0]
        self.assertEqual(trial.compare_watches(disk(1),candidate)['regressions'],[])
        savings=trial.compare_watches(disk(10),disk(8))['savings_percent']
        self.assertEqual(savings['archive_mib_per_hour'],20)
        self.assertEqual(savings['broker_output_ops_per_1000_samples'],20)
        self.assertNotIn('children_output_ops_per_1000_samples',savings)
        for baseline,candidate,expected in ((10,60,False),(10,61,True),(500,600,False),(500,601,True)):
            result=trial.compare_watches(measured(baseline),measured(candidate))
            self.assertEqual('shaper_cpu_us_per_sample' in result['regressions'],expected)
            self.assertEqual(result['review_required'],expected)
        other=measured(800)
        other['watch_costs']['mean_mbps']=[1,1]
        self.assertNotIn('shaper_cpu_us_per_sample',trial.compare_watches(measured(1),other)['regressions'])
        comparison=trial.compare_watches(measured(10),measured(7))
        self.assertEqual(comparison['savings_percent']['shaper_cpu_us_per_sample'],30)
        for key in ('broker_bytes_per_sample','output_blocks_per_1000_samples'):
            costs=trial.compare_watches(dict(a,watch_costs={key:100}),dict(b,watch_costs={key:116}))
            self.assertEqual(costs['regressions'],[key])
            self.assertTrue(costs['review_required'])
        with self.assertRaises(ValueError):
            trial.compare_watches(measured(True),measured(7))
        self.assertEqual(compare([52,2])['workload'],'similar')
        self.assertTrue(compare([12,2])['review_required'])
        self.assertEqual(compare([12,2])['savings_percent'],{})
        self.assertEqual(compare([52,2])['savings_percent']['cpu_percent_one_core'],25)
        with self.assertRaises(ValueError):
            compare([True,2])
        worse=trial.compare_watches(a,dict(b,cpu_percent_one_core=5,samples_per_minute=49))
        self.assertEqual(worse['regressions'],['cpu_percent_one_core','samples_per_minute'])
        self.assertTrue(worse['review_required'])
        self.assertEqual(trial.compare_watches(b,dict(b,watch_costs=dict(
            broker_payload_mib_per_hour=6)))['regressions'],['broker_payload_mib_per_hour'])
        for change in (dict(missed=1),dict(hours=24,observations=97),dict(alerts=['short_span']),
                       dict(cpu_percent_one_core=True),dict(watch_costs=dict(cpu_ms_per_sample=-1))):
            with self.assertRaises(ValueError):
                trial.compare_watches(a,dict(b,**change))

    def test_rss_ramp_ignores_single_spikes_and_short_windows(self):
        self.assertIsNone(trial.rss_trend([1]*15))
        self.assertFalse(trial.rss_trend([100]*15+[30000])['sustained'])
        self.assertTrue(trial.rss_trend([10000+i*400 for i in range(16)])['sustained'])

    def test_long_memory_pattern_ignores_spikes_and_single_steps(self):
        for values in ([1]*22+[9000],[1]*12+[9000]*11,[5000]*23):
            self.assertFalse(trial.rss_long_growth(values)['sustained_growth'])
        self.assertTrue(trial.rss_long_growth([10000+300*i for i in range(23)])['sustained_growth'])

    def test_partial_watch_progress_is_separate_and_never_resumes(self):
        from unittest.mock import Mock
        import io,json
        def point(i,session='private'):
            key=(session,10,11,'c'*40,'1.21.0-rc25')
            row=dict(worker_elapsed_seconds=i*900,worker_cpu_seconds=i*18,samples_total=i*900,
                     subprocess_calls_total=dict(ipfw=i*45+100),native_light=dict(state='active',fallbacks=1))
            resources=dict(rss_kib=10000,vsz_kib=50000,open_descriptors=5)
            return ((key,row),('hidden',),dict(broker=resources,supervisor=resources))
        def run(rows,progress=None):
            clock=[0.]
            return trial.resource_watch(1,'c'*40,capture=Mock(side_effect=rows),progress=progress,
                sleep=lambda s:clock.__setitem__(0,clock[0]+s),clock=lambda:clock[0])
        rows=[point(i) for i in range(5)]
        with patch.object(sys,'stderr',io.StringIO()) as err,patch.object(sys,'stdout',io.StringIO()) as out:
            result=run(rows,trial.emit_progress)
            self.assertEqual(out.getvalue(),'')
            raw=err.getvalue()
        self.assertEqual(result,run(rows))
        self.assertNotIn('private',raw)
        self.assertNotIn('hidden',raw)
        lines=[json.loads(line) for line in raw.splitlines()]
        self.assertEqual([x['scheduled_minutes'] for x in lines],[0,15,60])
        self.assertIsNone(lines[0]['cpu_percent_one_core'])
        self.assertEqual(lines[-1]['cpu_percent_one_core'],2)
        self.assertEqual(lines[-1]['changes']['ipfw'],180)
        self.assertIsNone(lines[-1]['changes']['route'])
        with self.assertRaises(ValueError):
            trial.compare_watches(lines[-1],result)
        partial=[]
        run([*rows[:2],ValueError(),*rows[3:]],partial.append)
        self.assertEqual(partial[-1]['missed'],1)
        self.assertIsNone(partial[-1]['changes']['ipfw'])
        partial=[]
        with self.assertRaisesRegex(ValueError,'session changed'):
            run([*rows[:4],point(4,'other')],partial.append)
        self.assertEqual(partial[:-1],lines[:2])
        self.assertEqual(partial[-1],dict(schema=1,kind='watch_stopped',partial=True,
            installed_commit='c'*40,scheduled_minutes=60,observations=4,missed=0,reason='identity_changed'))
        partial=[]
        with self.assertRaises(trial.WatchIdentityChanged):
            run([*rows[:2],trial.WatchIdentityChanged('secret')],partial.append)
        self.assertEqual(partial[-1]['scheduled_minutes'],30)
        self.assertNotIn('secret',json.dumps(partial))

        for i,entry in enumerate(rows):
            m=entry[0][1]
            m['observation']=dict(full_samples=i*720)
            m['native_light'].update(recoveries=1)
        events=[]
        run([rows[0],ValueError('private'),*rows[2:]],events.append)
        self.assertEqual(events[1]['kind'],'watch_gap')
        self.assertEqual(events[1]['reason'],'capture')
        self.assertNotIn('private',str(events))
        self.assertIsNone(events[-1]['changes']['ipfw'])
        self.assertEqual(events[-1]['recent_interval']['group'],'mostly_full')
        self.assertEqual(events[-1]['recent_interval']['calls_per_second'],{'ipfw':.05})
        events=[]
        run([*rows[:3],ValueError(),rows[4]],events.append)
        self.assertIsNone(events[-1]['recent_interval'])
        events=[]
        run([*rows[:4],ValueError()],events.append)
        self.assertEqual(events[-1]['kind'],'watch_gap')
        self.assertNotIn('recent_interval',events[-1])

    def test_watch_window_costs_weight_intervals_and_keep_unknowns(self):
        points=[((900*i,cpu,n),{}) for i,(cpu,n) in enumerate(
            [(0,0),(9,100),(36,400),(45,500),(81,600),(90,700)])]
        counters=[dict(full_samples=full,ipfw=calls,route=calls*3,
            fallbacks=int(i==5),recoveries=int(i==5),metrics_replacements=i*45)
            for i,(full,calls) in enumerate([(0,0),(19,90),(19,270),(39,540),(119,900),(119,950)])]
        groups=trial.observation_costs(points,counters,[False]*6,counters[-1])
        self.assertEqual(set(groups),{'mostly_telemetry','mixed','mostly_full','affected'})
        quiet=groups['mostly_telemetry']
        self.assertEqual(quiet['intervals'],2)
        self.assertEqual(quiet['cpu_ms_per_sample'],90)
        self.assertEqual(quiet['cpu_percent_one_core'],2)
        self.assertEqual(quiet['calls_per_second'],dict(ipfw=.15,route=.45))
        self.assertEqual(quiet['metrics_per_hour'],180)
        for key in ('commands_per_second','tracked_bytes_per_sample','output_blocks_per_1000_samples'):
            self.assertNotIn(key,quiet)
        self.assertEqual(groups['mixed']['full_sample_percent'],20)
        self.assertEqual(groups['mostly_full']['full_sample_percent'],80)
        counters[1]['full_samples']=101
        with self.assertRaises(ValueError):
            trial.observation_costs(points,counters,[False]*6,counters[-1])

    def test_watch_growth_gap_and_session(self):
        from unittest.mock import Mock
        def point(i,session='private'):
            key=(session,10,11,'c'*40,'1.19.0-rc10')
            row=dict(worker_elapsed_seconds=i*900,worker_cpu_seconds=i*18,samples_total=i*900,
                     native_light=dict(state='active',fallbacks=0))
            r=dict(rss_kib=10000,vsz_kib=50000,open_descriptors=5)
            return ((key,row),('hidden',),dict(broker=dict(r,open_descriptors=5+i*2),supervisor=r))
        def run(rows):
            now=[0.]
            return trial.resource_watch(1,'c'*40,capture=Mock(side_effect=rows),
                sleep=lambda s:now.__setitem__(0,now[0]+s),clock=lambda:now[0])
        clock=[0.]
        long=trial.resource_watch(72,'c'*40,capture=Mock(side_effect=[point(i) for i in range(289)]),
            sleep=lambda s:clock.__setitem__(0,clock[0]+s),clock=lambda:clock[0])
        self.assertEqual(long['resources']['broker']['rss_after_warmup']['hours'],71)
        self.assertEqual([x['hours'] for x in long['milestones']],[24,48,72])
        week=[point(i) for i in range(673)]
        for i,(_,_,resources) in enumerate(week):
            resources['broker'].update(rss_kib=10000+10*i,open_descriptors=5)
        report=trial.resource_watch(168,'c'*40,capture=Mock(side_effect=week),
            sleep=lambda s:clock.__setitem__(0,clock[0]+s),clock=lambda:clock[0])
        self.assertEqual(report['alerts'],['broker_rss_long_growth'])
        self.assertEqual(report['milestones'][-1]['hours'],168)
        self.assertEqual(report['resources']['broker']['rss_after_warmup']['hours'],167)
        out=run([point(i) for i in range(5)])
        self.assertEqual(out['alerts'],['broker_open_descriptors_growth'])
        self.assertEqual(out['cpu_percent_one_core'],2)
        self.assertNotIn('private',str(out))
        self.assertNotIn('hidden',str(out))
        self.assertNotIn('combined_replacements_per_hour',out['watch_costs'])
        rows=[point(i) for i in range(1,6)]
        for i,entry in enumerate(rows,1):
            m=entry[0][1]
            m['native_light'].update(fallbacks=3,recoveries=3,rounds=i*800,load_rounds=i*200,echo_sent=i*1800,echo_io_rounds=i*570,
                                     rule_reads=i*300,rule_checks=i*15,route_entries=i*10,
                                     route_entry_checks=i*3,light_route_sets=i*50,light_cli_sets=i*10,
                                     route_cpu_us=i*1800,shaper_cpu_us=i*900,echo_cpu_us=i*2700)
            m['traffic_sample_sum_milli_mbps']=[9000000*i,900000*i]
            m['observation']=dict(full_samples=i*180)
            m['publication']=dict(metrics_replacements=i*90,heartbeat_replacements=i*120,heartbeat_refreshes=i*60,
                                  minimum_interval_seconds=2)
            m['publication'].update(dict.fromkeys(sqm.IO_FIELDS,i*5))
            m['publication'].update(emit_bytes=i*1048576,supervisor_atomic_bytes=i*1048576,
                                    supervisor_emit_bytes=i*1048576)
            m['publication']['write_bytes']=dict.fromkeys(sqm.WRITE_BYTES,i*1048576)
            m['subprocess_calls_total']=dict.fromkeys(trial.COMMANDS,i*900)
        out=run(rows)
        self.assertNotIn('native_review',out['alerts'])
        costs=out['watch_costs']
        self.assertEqual(costs['prior_fallbacks'],3)
        mixed_window=costs['observation_windows']['mixed']
        self.assertEqual(mixed_window['commands_per_second'],5)
        self.assertEqual(mixed_window['tracked_bytes_per_sample'],round(8*1048576/900,2))
        self.assertEqual(mixed_window['output_blocks_per_1000_samples'],16.667)
        self.assertEqual(costs['fallback_windows']['quiet']['intervals'],4)
        self.assertNotIn('affected',costs['fallback_windows'])
        import copy
        burst=copy.deepcopy(rows)
        for entry in burst[2:]:
            m=entry[0][1]
            m['native_light'].update(fallbacks=4,recoveries=4)
            m['worker_cpu_seconds']+=9
        windows=run(burst)['watch_costs']['fallback_windows']
        self.assertEqual(windows['affected']['intervals'],1)
        self.assertEqual(windows['affected']['cpu_percent_one_core'],3)
        self.assertEqual(windows['quiet']['cpu_percent_one_core'],2)
        self.assertEqual(windows['affected']['commands_per_sample'],5)
        burst[1]=ValueError('missed')
        incomplete=run(burst)['watch_costs']
        self.assertNotIn('fallback_windows',incomplete)
        self.assertNotIn('observation_windows',incomplete)
        self.assertEqual(costs['heartbeat_refreshes_per_hour'],240)
        self.assertEqual(costs['full_sample_percent'],20)
        mixed=trial.compare_watches(out,dict(out,watch_costs=dict(costs,full_sample_percent=31)))
        self.assertEqual(mixed['full_sample_delta_points'],11)
        self.assertEqual(mixed['workload'],'different')
        self.assertFalse(mixed['savings_percent'])
        self.assertTrue(mixed['review_required'])
        self.assertEqual(costs['native_probe_percent'],66.667)
        self.assertEqual(costs['native_io_percent'],95)
        self.assertEqual(costs['shaper_reference_percent'],5)
        self.assertEqual(costs['boundary_reference_percent'],30)
        self.assertEqual(costs['light_reference_percent'],20)
        dropped=dict(out,watch_costs=dict(costs,native_io_percent=80))
        self.assertIn('native_io_percent',trial.compare_watches(out,dropped)['regressions'])
        with self.assertRaises(ValueError):
            trial.compare_watches(out,dict(out,watch_costs=dict(costs,light_reference_percent=101)))
        self.assertEqual(costs['output_ops_per_1000_by_role']['broker'],5.556)
        lower=dict(out,watch_costs=dict(costs,native_probe_percent=50))
        self.assertIn('native_probe_percent',trial.compare_watches(out,lower)['regressions'])
        with self.assertRaises(ValueError):
            trial.compare_watches(out,dict(out,watch_costs=dict(costs,input_ops_per_1000_by_role={})))
        self.assertEqual(costs['output_blocks_per_hour'],60)
        self.assertEqual(costs['output_blocks_per_1000_samples'],16.667)
        comparison=trial.compare_watches(out,out)
        saved=dict(costs,broker_bytes_per_sample=0,cpu_ms_per_sample=0,output_blocks_per_1000_samples=20)
        impact=trial.compare_watches(out,dict(out,watch_costs=saved))['resource_impact']
        self.assertEqual(impact['broker_payload_kib'],round(costs['broker_bytes_per_sample']*1000/1024,4))
        self.assertEqual(impact['cpu_seconds'],round(costs['cpu_ms_per_sample'],4))
        self.assertEqual(impact['output_blocks'],-3.333)
        saved.pop('broker_bytes_per_sample')
        self.assertIsNone(trial.compare_watches(out,dict(out,watch_costs=saved))['resource_impact']['broker_payload_kib'])
        saved['mean_mbps']=[900.,100.]
        self.assertIsNone(trial.compare_watches(out,dict(out,watch_costs=saved))['resource_impact']['cpu_seconds'])
        self.assertEqual(comparison['before']['broker_rss_p95_kib'],10000)
        self.assertEqual(comparison['delta']['broker_rss_peak_kib'],0)
        self.assertEqual(comparison['delta']['ipfw_calls_per_minute'],0)
        self.assertEqual(comparison['before']['route_calls_per_minute'],60)
        self.assertEqual(comparison['before']['route_calls_per_1000_samples'],1000)
        changed=dict(costs['command_calls_per_1000_samples'],ipfw=1250,route=500)
        def compare_counts(values):
            return trial.compare_watches(out,dict(out,watch_costs=dict(costs,command_calls_per_1000_samples=values)))
        self.assertIn('ipfw_calls_per_1000_samples',compare_counts(changed)['regressions'])
        self.assertEqual(compare_counts(changed)['savings_percent']['route_calls_per_1000_samples'],50)
        for name in ('netstat','ifconfig'):
            base=costs['command_calls_per_1000_samples']
            high=dict(base,**{name:base[name]*2+51})
            key=name+'_calls_per_1000_samples'
            self.assertIn(key,compare_counts(high)['regressions'])
            other=dict(out,watch_costs=dict(costs,mean_mbps=[90.,10.],command_calls_per_1000_samples=high))
            self.assertNotIn(key,trial.compare_watches(out,other)['regressions'])
        for bad in ({},dict(changed,route=True),dict(changed,ipfw=-1)):
            with self.assertRaises(ValueError):
                compare_counts(bad)
        self.assertEqual(comparison['delta']['broker_bytes_per_sample'],0)
        with self.assertRaises(ValueError):
            trial.compare_watches(out,dict(out,watch_costs=dict(costs,command_calls_per_minute={'route':1})))
        self.assertEqual(out['resources']['broker']['rss_kib']['p95_kib'],10000)
        self.assertEqual(costs['mean_mbps'],[10.,1.])
        self.assertEqual(costs['adapter_cpu_ms_per_hour'],dict(route=7.2,shaper=3.6,echo=10.8))
        self.assertEqual(costs['adapter_cpu_share_percent']['route'],.01)
        self.assertEqual(costs['adapter_cpu_us_per_sample'],dict(route=2,shaper=1,echo=3))
        self.assertEqual(costs['native_load_share_percent'],25)
        self.assertEqual(costs['tracked_mib_per_hour'],32)
        for field in sqm.IO_FIELDS:
            self.assertEqual(costs[field+'_per_hour'],20)
        self.assertEqual(sum(costs['broker_bytes_by_sink'].values()),costs['broker_payload_bytes'])
        self.assertEqual(costs['broker_payload_mib_per_hour'],20)
        self.assertEqual(costs['broker_mib_per_hour_by_sink'],dict.fromkeys(sqm.WRITE_BYTES,4))
        self.assertEqual(costs['combined_replacements_per_hour'],840)
        self.assertEqual(costs['commands_per_sample'],len(trial.COMMANDS))
        rows[-1][0][1]['native_light'].update(fallbacks=4,recoveries=4)
        self.assertIn('native_review',run(rows)['alerts'])
        rows[-1][0][1]['publication']['heartbeat_replacements']=1
        with self.assertRaises(ValueError):
            run(rows)
        out=run([point(1),ValueError(),point(3),point(4),point(5)])
        self.assertIn('incomplete',out['alerts'])
        with self.assertRaises(ValueError):
            run([point(1),point(2,'other')])

    def test_resource_snapshot_refuses_session_change_and_interval_reports_signed_deltas(self):
        from unittest.mock import Mock
        key=('a'*64,10,11,'c'*40,'1.17.0-rc3')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=20.,
            samples_total=100,writes_total=0,independently_confirmed_gains=0,
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100))
        b=dict(a,updated_at=1060.,worker_elapsed_seconds=160.,worker_cpu_seconds=23.,
            samples_total=150,subprocess_calls_total=dict.fromkeys(trial.COMMANDS,150))
        identity=((11,'start'),(1,'start'))
        first=dict(broker=dict(rss_kib=20000,vsz_kib=50000,open_descriptors=10),
                   supervisor=dict(rss_kib=10000,vsz_kib=30000,open_descriptors=5))
        second=dict(first,broker=dict(rss_kib=19000,vsz_kib=51000,open_descriptors=12))
        observe=Mock(return_value=(identity,first))
        capture=Mock(side_effect=[(key,a),(('b'*64,*key[1:]),b)])
        with self.assertRaises(trial.WatchIdentityChanged):
            trial.resource_snapshot(capture=capture,observe=observe)
        rows=[((key,a),identity,first),((key,b),identity,second)]
        out=trial.resource_report(60,key[3],capture=Mock(side_effect=rows),sleep=Mock())
        self.assertEqual(out['resource_delta']['broker'],dict(rss_kib=-1000,vsz_kib=1000,open_descriptors=2))
        self.assertEqual(out['samples'],50)
        self.assertNotIn('a'*64,str(out))
        self.assertNotIn("'start'",str(out))
        sleep=Mock()
        with self.assertRaises(ValueError):
            trial.resource_report(60,'d'*40,capture=Mock(return_value=rows[0]),sleep=sleep)
        sleep.assert_not_called()
        with self.assertRaises(ValueError):
            trial.resource_report(60,capture=Mock(side_effect=[rows[0],(rows[1][0],((11,'other'),),second)]),sleep=Mock())

    def test_controller_resources_require_unique_direct_child_and_owned_receipt(self):
        from unittest.mock import Mock
        import subprocess
        key=('a'*64,10,11,'c'*40,'1.17.0-rc3')
        receipt=dict(schema=1,uid=1998,gid=1998,phase='owned',nonce='e'*32)
        ps=(b'10 11 0 20480 65536 Wed Dec 16 07:00:00 2026\n'
            b'11 1 0 10240 32768 Wed Dec 16 07:00:00 2026\n'
            b'12 10 1998 4096 8192 Wed Dec 16 07:00:01 2026\n')
        def fds(pid):
            return b'PID COMM FD T V FLAGS REF OFFSET PRO NAME\n'+str(pid).encode()+b' python3 0 v c r 1 0 - /private/path\n'
        for fault in ('none','multiple','uid','parent','rotation','receipt'):
            initial=b'12\n13\n' if fault=='multiple' else b'12\n'
            observed=ps.replace(b'12 10 1998',b'12 10 0') if fault=='uid' else (
                ps.replace(b'12 10 1998',b'12 11 1998') if fault=='parent' else ps)
            later=b'13\n' if fault=='rotation' else b'12\n'
            rows=(initial,observed,fds(10),fds(11),fds(12),ps,later)
            run=Mock(side_effect=[subprocess.CompletedProcess([],0,v,b'') for v in rows])
            read=Mock(side_effect=[receipt,dict(receipt,nonce='f'*32) if fault=='receipt' else receipt])
            if fault=='none':
                identity,out=trial.process_resources(key,run=run,worker_receipt=read)
                self.assertEqual(out['controller'],dict(rss_kib=4096,vsz_kib=8192,open_descriptors=1))
                self.assertNotIn(receipt['nonce'],str(out))
                self.assertNotIn('/private/path',str(out))
                self.assertEqual(run.call_count,7)
            else:
                with self.assertRaises(ValueError):
                    trial.process_resources(key,run=run,worker_receipt=read)
            self.assertEqual(run.call_args_list[0].args[0],('/usr/bin/pgrep','-P','10','-u','1998'))
        run=Mock()
        with self.assertRaises(ValueError):
            trial.process_resources(key,run=run,worker_receipt=lambda:dict(receipt,phase='planned'))
        run.assert_not_called()

    def test_resource_snapshot_rejects_wrong_commit_before_process_commands(self):
        from unittest.mock import Mock
        key=('a'*64,10,11,'c'*40,'1.17.0-rc3')
        observe=Mock()
        with self.assertRaises(trial.WatchIdentityChanged):
            trial.resource_snapshot(capture=Mock(return_value=(key,{})),observe=observe,expected='d'*40)
        observe.assert_not_called()

    def test_resource_snapshot_rejects_regressed_fresh_timestamp(self):
        from unittest.mock import Mock
        key=('a'*64,10,11,'c'*40,'1.17.0-rc3')
        with self.assertRaises(ValueError):
            trial.resource_snapshot(capture=Mock(side_effect=[(key,dict(updated_at=1000.)),
                (key,dict(updated_at=999.))]),observe=Mock(return_value=((),{})))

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

    def test_stop_receipt_relation_only_uses_exact_reported_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            row=dict(schema=1,version=sqm.VERSION,event='supervisor_finished',
                reason='sigterm',outcome='stopped',runtime_session='a'*64,
                supervisor_pid=1234,worker_status=0,stop_signal='sigterm',
                requested_stop=True,fault=False,ts='1970-01-01T00:15:00+00:00')
            sqm.atomic_json(state/'last-isolated-stop.json',row)
            status=dict(runtime='isolated',runtime_session='a'*64,
                        supervisor_pid=1234,version=sqm.VERSION,phase='stopped')
            for current,expected in ((status,'same_reported_session'),
                    (dict(status,runtime_session='b'*64),'different_reported_session'),
                    (dict(status,supervisor_pid=5678),'unknown'),
                    (dict(status,version='1.0.0'),'unknown'),
                    (dict(status,runtime_session='invalid'),'unknown'),(None,'unknown')):
                with self.subTest(expected=expected):
                    result=trial.last_stop_projection(state,1000,status=current)
                    self.assertEqual(result['session_relation'],expected)
                    self.assertNotIn('a'*64,str(result))
                    self.assertNotIn('b'*64,str(result))
                    self.assertNotIn('supervisor_pid',str(result))
            sqm.atomic_json(state/'status.json',status)
            with patch.object(trial.diagnostics,'read_events',return_value={'events':[]}):
                report=trial.report(state,state/'installed.json',1000.)
            self.assertEqual(report['last_stop']['session_relation'],'same_reported_session')
            self.assertEqual(trial.brief_report(report)['last_stop'],report['last_stop'])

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

    def test_cpu_per_sample_requires_bounded_cpu_and_positive_integral_samples(self):
        row=dict(samples_total=100,worker_cpu_seconds=2.5)
        self.assertEqual(trial.performance_projection(row)['cpu_ms_per_sample'],25.)
        for change in (dict(samples_total=0),dict(samples_total=True),
                       dict(samples_total=1.5),dict(worker_cpu_seconds=-1),
                       dict(worker_cpu_seconds=True),dict(worker_cpu_seconds=10**400)):
            self.assertIsNone(trial.performance_projection(dict(row,**change))['cpu_ms_per_sample'])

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


    def test_modern_learned_projection_redacts_per_direction_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            sqm.atomic_json(state/'learned-rates.json',dict(schema=2,scope='a'*64,
                entries=[dict(rate_kbit=189300,confirmed_at=20000.,identity='b'*64,route='c'*64),None]))
            result=trial.learned_projection(state,30000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'][0],dict(rate_mbps=189.3,age_seconds=10000.,
                within_age_limit=True,within_changed_epoch_age_limit=False))
            for value in ('a'*64,'b'*64,'c'*64):
                self.assertNotIn(value,str(result))

    def test_learned_projection_redacts_scope_and_distinguishes_expired_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            self.assertFalse(trial.learned_projection(state,30000.)['present'])
            path=state/'learned-rates.json'
            stored=dict(schema=1,identity='a'*64,route='b'*64,
                        entries=[dict(rate_kbit=174300,confirmed_at=29000.),
                                 dict(rate_kbit=30500,confirmed_at=1000.)])
            sqm.atomic_json(path,stored)
            result=trial.learned_projection(state,30000.)
            self.assertTrue(result['readable'])
            self.assertEqual(result['directions'],[
                dict(rate_mbps=174.3,age_seconds=1000.,within_age_limit=True),
                dict(rate_mbps=30.5,age_seconds=29000.,within_age_limit=False)])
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
        self.assertEqual(result['cpu_ms_per_sample'],54.545)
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

    def test_interval_rejects_clock_jump_and_invalid_cumulative_accounting(self):
        key=('a'*64,10,11,'c'*40,'version')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=2.,
            samples_total=90,writes_total=5,independently_confirmed_gains=3,
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100))
        b=dict(a,updated_at=1062.,worker_elapsed_seconds=160.,worker_cpu_seconds=4.,
            samples_total=150,writes_total=6,independently_confirmed_gains=4)
        result=trial.interval_delta((key,a),(key,b))
        self.assertEqual(result['interval_seconds'],60.)
        self.assertEqual(result['published_wall_interval_seconds'],62.)
        self.assertEqual(result['clock_difference_seconds'],2.)
        for changed in (dict(b,updated_at=1064.),dict(b,updated_at=1056.),
                        dict(b,samples_total=100,writes_total=101),
                        dict(b,writes_total=6,independently_confirmed_gains=7),
                        dict(b,samples_total=150.)):
            with self.assertRaises(ValueError):
                trial.interval_delta((key,a),(key,changed))
        with self.assertRaises(ValueError):
            trial.interval_delta((key,dict(a,writes_total=2)),(key,b))

    def test_peak_rss_is_optional_and_interval_high_water_cannot_regress(self):
        key=('a'*64,10,11,'c'*40,'version')
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=2.,
            samples_total=90,writes_total=0,independently_confirmed_gains=0,
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100),broker_peak_rss_kib=32000)
        b=dict(a,updated_at=1060.,worker_elapsed_seconds=160.,samples_total=150,
               broker_peak_rss_kib=33024)
        result=trial.interval_delta((key,a),(key,b))
        self.assertEqual(result['broker_peak_rss'],dict(initial_kib=32000,final_kib=33024,
                         high_water_increase_kib=1024))
        for bad in (None,True,0,-1,1.5,10**100):
            row=dict(b,broker_peak_rss_kib=bad)
            self.assertIsNone(trial.performance_projection(row)['broker_peak_rss_kib'])
            self.assertIsNone(trial.interval_delta((key,a),(key,row))['broker_peak_rss'])
        with self.assertRaises(ValueError):
            trial.interval_delta((key,a),(key,dict(b,broker_peak_rss_kib=31999)))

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
        self.assertEqual(result['native_command_wall_ms_per_sample'],dict.fromkeys(trial.COMMANDS,20.004))
        self.assertEqual(result['cpu_ms_per_sample'],60.)
        self.assertEqual(result['native_calls_per_sample_by_command'],dict.fromkeys(trial.COMMANDS,1.))
        for totals in ([0,700000],[True,700000],[15000000001,700000]):
            with self.assertRaises(ValueError):
                trial.interval_delta((key,a),(key,dict(b,traffic_sample_sum_milli_mbps=totals)))
        b.pop('traffic_sample_sum_milli_mbps')
        self.assertIsNone(trial.interval_delta((key,a),(key,b))['traffic_sample_mean_mbps'])
        self.assertEqual(trial.interval_delta((key,a),(key,b))['cpu_ms_per_sample'],60.)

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


    def test_interval_snapshot_classifies_refusals_without_raw_identity(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            metadata=state/'installed.json'
            status=dict(runtime='isolated',phase='running',version=sqm.VERSION,
                        runtime_session='a'*64,worker_pid=12,supervisor_pid=13)
            installed=dict(source_commit='b'*40,version=sqm.VERSION)
            metrics=dict(worker_pid=12,supervisor_pid=13,version=sqm.VERSION,
                         probe_quorum=True,updated_at=100.)
            for fault,reason in (
                ('status','session_unavailable'),('metadata','metadata_unavailable'),
                ('version','version_mismatch'),('report_version','report_version_mismatch'),
                ('session','session_changed'),('missing','metrics_unavailable'),
                ('identity','metrics_identity'),('quorum','quorum_missing'),
                ('age','sample_stale'),('none',None)):
                with self.subTest(fault=fault):
                    st=dict(status)
                    meta=dict(installed)
                    row=dict(metrics)
                    if fault=='status': st['phase']='waiting_wan'
                    if fault=='metadata': meta.pop('source_commit')
                    if fault=='version': meta['version']='different'
                    if fault=='report_version':
                        st['version']=meta['version']='different'
                    if fault=='missing': row=None
                    if fault=='identity': row['worker_pid']=99
                    if fault=='quorum': row['probe_quorum']=False
                    if fault=='age': row['updated_at']=96.
                    entries=[st,meta,dict(st,runtime_session='c'*64) if fault=='session' else st,meta]
                    with patch.object(trial,'read',side_effect=entries), \
                         patch.object(sqm,'load_metrics',return_value=row):
                        if reason is None:
                            key,value=trial.interval_snapshot(state,metadata,100.)
                            self.assertEqual(value,metrics)
                        else:
                            with self.assertRaises(trial.IntervalRefused) as exc:
                                trial.interval_snapshot(state,metadata,100.)
                            self.assertEqual(exc.exception.reason,reason)
                            self.assertNotIn('a'*64,str(exc.exception))

    def test_interval_refusal_endpoint_and_public_output(self):
        from unittest.mock import Mock
        import io,json
        key=('a'*64,10,11,'c'*40,sqm.VERSION)
        for stage,reason,sequence,expected in (
            ('start','metrics_unavailable',[trial.IntervalRefused('metrics_unavailable')],None),
            ('start','commit_mismatch',[(key,{})],'d'*40),
            ('end','quorum_missing',[(key,{}),trial.IntervalRefused('quorum_missing')],None),
            ('delta','session_changed',[(key,{}),(('b'*64,*key[1:]),{})],None)):
            sleeper=Mock()
            with self.assertRaises(trial.IntervalRefused) as caught:
                trial.interval_report(60,expected,capture=Mock(side_effect=sequence),sleep=sleeper)
            self.assertEqual((caught.exception.stage,caught.exception.reason),(stage,reason))
            self.assertEqual(sleeper.call_count,0 if stage=='start' else 1)
            with patch.object(trial.sys,'argv',['report','--interval-seconds','60']), \
                 patch.object(trial.platform,'system',return_value='FreeBSD'), \
                 patch.object(trial.os,'geteuid',return_value=0), \
                 patch.object(trial,'interval_report',side_effect=caught.exception), \
                 patch('sys.stdout',new_callable=io.StringIO) as stdout:
                self.assertEqual(trial.main(),2)
                self.assertEqual(json.loads(stdout.getvalue()),dict(schema=1,error='report_refused',
                    stage=stage,reason=reason))
        with self.assertRaises(ValueError):
            trial.IntervalRefused('/private/path')


    def test_optional_command_failures_lifetime_and_interval(self):
        from copy import deepcopy
        key=('a'*64,10,11,'c'*40,sqm.VERSION)
        a=dict(updated_at=1000.,worker_elapsed_seconds=100.,worker_cpu_seconds=2.,
            samples_total=90,writes_total=0,independently_confirmed_gains=0,
            subprocess_calls_total=dict.fromkeys(trial.COMMANDS,100),
            subprocess_failures_total={k:dict(timeout=0,nonzero_exit=0,os_error=0)
                                       for k in trial.COMMANDS})
        a['subprocess_failures_total']['ping']['timeout']=2
        b=deepcopy(a)
        b.update(updated_at=1060.,worker_elapsed_seconds=160.,samples_total=150)
        b['subprocess_calls_total']['ping']=280
        b['subprocess_failures_total']['ping']['timeout']=5
        b['subprocess_failures_total']['ping']['nonzero_exit']=1
        self.assertEqual(trial.performance_projection(b)['native_command_failures']['ping'],
                         dict(timeout=5,nonzero_exit=1,os_error=0))
        self.assertEqual(trial.interval_delta((key,a),(key,b))['native_command_failures']['ping'],
                         dict(timeout=3,nonzero_exit=1,os_error=0))
        bad=deepcopy(b)
        bad['subprocess_failures_total']['ping']['timeout']=1
        with self.assertRaises(trial.IntervalRefused):
            trial.interval_delta((key,a),(key,bad))
        del b['subprocess_failures_total']
        self.assertIsNone(trial.interval_delta((key,a),(key,b))['native_command_failures'])

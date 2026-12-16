import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import overview
import adaptive_sqm as sqm

class OverviewTests(unittest.TestCase):
    def test_projection_only_public_fields(self):
        row=dict(updated_at=42,limit_mbps=[200,41],traffic_mbps=[1,2],
            excess_rtt_ms=None,baseline_ready=True,probe_quorum=True,probe_replies=3,
            profile='performance',mode='apply_service',snapshot_interval_seconds=3,
            worker_pid=123,probe_targets=['secret'],journal='secret')
        result=overview.project(row)
        self.assertEqual(result['limit_mbps'],[200,41])
        self.assertIsNone(result['excess_rtt_ms'])
        self.assertNotIn('worker_pid',result)
        self.assertNotIn('probe_targets',result)
        self.assertNotIn('journal',result)
        self.assertNotIn('secret',json.dumps(result))

    def test_observation_projection_distinguishes_verified_and_light_scope(self):
        row=dict(samples_total=10,observation=dict(full_samples=2,idle_samples=5,
            low_demand_samples=3,last_full=False,last_low_demand=True))
        self.assertEqual(overview.project(row)['observation'],dict(last_kind='low_demand',
            full_samples=2,idle_samples=5,low_demand_samples=3,telemetry_only_percent=80.))
        for changes in (dict(last_full=True),dict(low_demand_samples=4),
                        dict(full_samples=True),dict(secret='hidden'),dict(last_low_demand=1)):
            self.assertIsNone(overview.project(dict(row,observation=dict(row['observation'],
                **changes)))['observation'])
        self.assertIsNone(overview.project({})['observation'])
        self.assertEqual(overview.project(dict(samples_total=1,observation=dict(
            full_samples=1,idle_samples=0,last_full=True)))['observation']['last_kind'],'full')

    def test_invalid_values(self):
        r=overview.project(dict(limit_mbps=[float('nan'),True],traffic_mbps='bad',profile='<script>',mode='invalid',updated_at=float('inf')))
        self.assertEqual(r['limit_mbps'],[None,None])
        self.assertEqual(r['traffic_mbps'],[None,None])
        self.assertIsNone(r['profile'])
        self.assertIsNone(r['mode'])
        json.dumps(r,allow_nan=False)

    def test_unavailable_is_not_fake_health(self):
        with tempfile.TemporaryDirectory() as d:
            r=overview.overview(Path(d))
            self.assertFalse(r['available'])
            self.assertIsNone(r['sample'])
            self.assertTrue(r['history_available'])
            self.assertEqual(r['history'],[])

    def test_history_independent_of_live(self):
        with patch.object(sqm,'load_metrics',return_value=None),patch.object(sqm,'read_history',return_value=[dict(updated_at=1)]) as read:
            r=overview.overview()
            self.assertFalse(r['available'])
            self.assertEqual(r['history'][0]['updated_at'],1)
            read.assert_called_once_with(overview.STATE,120)

    def test_history_failure_is_explicit(self):
        with patch.object(sqm,'load_metrics',return_value=dict(updated_at=1)),patch.object(sqm,'read_history',side_effect=OSError('bad')):
            r=overview.overview()
            self.assertTrue(r['available'])
            self.assertFalse(r['history_available'])
            self.assertEqual(r['history'],[])

    def test_no_arbitrary_arguments(self):
        with patch.object(overview.sys,'argv',['overview.py','--anything']),patch.object(overview,'overview') as read:
            self.assertEqual(overview.main(),2)
            read.assert_not_called()

    def test_fixed_action_and_acl(self):
        import configparser
        import xml.etree.ElementTree as ET
        root=Path(__file__).resolve().parents[1]/'contrib/opnsense'
        config=configparser.ConfigParser()
        config.read(root/'service/conf/actions.d/actions_adaptivesqm.conf')
        self.assertEqual(config.sections(),['overview','settings_get','settings_save','service_start','service_stop','service_restart','diagnostics_doctor','diagnostics_setup','diagnostics_events','overview_day','overview_week','overview_month'])
        self.assertEqual(config['overview']['parameters'],'')
        self.assertEqual(config['overview']['command'],'/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/overview.py')
        acl=ET.parse(root/'mvc/app/models/OPNsense/AdaptiveSQM/ACL/ACL.xml')
        patterns=[x.text for x in acl.findall('./page-firewall-adaptivesqm-overview/patterns/pattern')]
        self.assertEqual([p for p in patterns if p.startswith('api/')],['api/adaptivesqm/overview/get'])
        self.assertTrue(all('*' not in p for p in patterns))
        ET.parse(root/'mvc/app/models/OPNsense/AdaptiveSQM/Menu/Menu.xml')

    def test_diagnostics_and_history_projection(self):
        row=dict(worker_elapsed_seconds=100,worker_cpu_seconds=3,
            subprocess_calls_total={'ipfw':75,'secret':1},samples_total=99,
            missed_quorum_total=2,writes_total=1,raw_excess_rtt_ms=.4,
            latency_windows={'rtt_p90_10s':.1,'rtt_p90_120s':.5,
                'observed_capacity_p90_15m':[180,None]})
        r=overview.project(row)
        self.assertEqual(r['diagnostics']['cpu_core_fraction'],.03)
        self.assertEqual(r['diagnostics']['ipfw_calls_per_second'],.75)
        self.assertEqual(r['latency_p90_ms'],[.1,None,.5])
        self.assertEqual(r['observed_capacity_mbps'],[180,None])
        self.assertEqual(r['raw_excess_rtt_ms'],.4)
        self.assertNotIn('secret',json.dumps(r))
        self.assertIsNone(overview.diagnostics({'worker_elapsed_seconds':0,'worker_cpu_seconds':1})['cpu_core_fraction'])
        self.assertIsNone(overview.diagnostics({'worker_elapsed_seconds':1e-320,'worker_cpu_seconds':1e308})['cpu_core_fraction'])

    def test_long_range_is_independent_of_live(self):
        with patch.object(sqm,'load_metrics',return_value=None),patch.object(sqm,'read_archive',return_value=[dict(updated_at=3601,bucket_start=3600)]) as read:
            r=overview.overview(range_name='week')
            self.assertFalse(r['available'])
            self.assertEqual(r['history_step_seconds'],3600)
            self.assertEqual(r['history_range'],'week')
            self.assertEqual(r['history'][0]['bucket_start'],3600)
            read.assert_called_once_with(overview.STATE,'week')
        with self.assertRaises(ValueError): overview.overview(range_name='invalid')


    def test_native_command_rate_requires_all_measured_counters(self):
        row=dict(worker_elapsed_seconds=10,subprocess_calls_total=dict(
            route=120,ifconfig=40,netstat=10,ping=30,ipfw=60))
        self.assertEqual(overview.diagnostics(row)['native_calls_per_second'],26)
        del row['subprocess_calls_total']['route']
        self.assertIsNone(overview.diagnostics(row)['native_calls_per_second'])
        row['subprocess_calls_total']['route']=True
        self.assertIsNone(overview.diagnostics(row)['native_calls_per_second'])


    def test_normalized_session_costs_require_measured_counters(self):
        row=dict(worker_elapsed_seconds=100,worker_cpu_seconds=3,samples_total=100,
                 subprocess_calls_total=dict(route=100,ifconfig=20,netstat=100,ping=300,ipfw=200))
        result=overview.diagnostics(row)
        self.assertEqual(result['cpu_ms_per_sample'],30.)
        self.assertEqual(result['native_calls_per_sample'],7.2)
        self.assertEqual(result['samples_per_minute'],60.)
        for samples in (None,0,True,1.5,-1,10**400):
            result=overview.diagnostics(dict(row,samples_total=samples))
            for key in ('cpu_ms_per_sample','native_calls_per_sample','samples_per_minute'):
                self.assertIsNone(result[key])
        row['subprocess_calls_total'].pop('route')
        self.assertIsNone(overview.diagnostics(row)['native_calls_per_sample'])
        self.assertEqual(overview.diagnostics(row)['cpu_ms_per_sample'],30.)

    def test_invalid_timestamp_or_overflow_does_not_break_overview(self):
        for invalid in (None,True,-1,float('nan'),float('inf'),10**400,'123'):
            with patch.object(sqm,'load_metrics',return_value=dict(updated_at=invalid)), \
                 patch.object(sqm,'read_history',return_value=[dict(updated_at=1),dict(updated_at=invalid)]):
                result=overview.overview()
                self.assertFalse(result['available'])
                self.assertFalse(result['history_available'])
                self.assertEqual(result['history'],[])
                json.dumps(result,allow_nan=False)
        self.assertIsNone(overview.number(10**400))
        row=overview.diagnostics(dict(worker_cpu_seconds=1e308,samples_total=1))
        self.assertIsNone(row['cpu_ms_per_sample'])


    def test_peak_rss_diagnostic_is_optional_and_integer_only(self):
        for value in (None,True,0,-1,1.5,10**100,32768):
            self.assertEqual(overview.diagnostics(dict(broker_peak_rss_kib=value))['broker_peak_rss_kib'],
                             32768 if value==32768 else None)


    def test_command_outcome_summary_is_optional_bounded_and_validated(self):
        names=sqm.NATIVE_COMMANDS
        calls=dict.fromkeys(names,10)
        failures={k:dict(timeout=0,nonzero_exit=0,os_error=0) for k in names}
        row=dict(subprocess_calls_total=calls,subprocess_failures_total=failures)
        self.assertEqual(overview.diagnostics(row)['command_failures'],
                         dict(timeout=0,nonzero_exit=0,os_error=0))
        failures['ping'].update(timeout=2,nonzero_exit=3)
        failures['netstat']['os_error']=1
        self.assertEqual(overview.diagnostics(row)['command_failures'],
                         dict(timeout=2,nonzero_exit=3,os_error=1))
        failures['ping']['timeout']=True
        self.assertIsNone(overview.diagnostics(row)['command_failures'])
        self.assertIsNone(overview.diagnostics({})['command_failures'])
        for k in names:
            calls[k]=2**53-1
            failures[k]=dict(timeout=2**53-1,nonzero_exit=0,os_error=0)
        self.assertIsNone(overview.diagnostics(row)['command_failures'])

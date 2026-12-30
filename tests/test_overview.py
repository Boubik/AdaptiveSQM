import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import overview
import adaptive_sqm as sqm

class OverviewTests(unittest.TestCase):
    def test_interval_cpu(self):
        import overview as ui
        a=dict(version=ui.sqm.VERSION,mode='apply_service',worker_pid=12,supervisor_pid=15,
               updated_at=100,worker_elapsed_seconds=80,worker_cpu_seconds=8,samples_total=75)
        b=dict(a,updated_at=160,worker_elapsed_seconds=140,worker_cpu_seconds=11,samples_total=130)
        self.assertEqual(ui.interval_cpu([a,b],b,170),dict(percent=5,seconds=60,ended=160,samples_per_minute=55))
        a['subprocess_calls_total']=dict(route=12,ipfw=8,netstat=0,ping=0,ifconfig=1)
        b['subprocess_calls_total']=dict(a['subprocess_calls_total'],route=67,ipfw=63)
        self.assertEqual(ui.interval_cpu([a,b],b,170)['commands_per_sample'],2)
        b['subprocess_calls_total']['route']=0
        self.assertNotIn('commands',ui.interval_cpu([a,b],b,170))
        for change in (dict(worker_pid=13),dict(supervisor_pid=16),dict(updated_at=0),
                       dict(worker_cpu_seconds=14),dict(worker_elapsed_seconds=3)):
            self.assertIsNone(ui.interval_cpu([dict(a,**change),b],b,170))
        self.assertIsNone(ui.interval_cpu([a,b],b,300))

    def test_encoded_batches_are_complete_or_discarded(self):
        import contextlib
        import io
        rows=[dict(updated_at=i,traffic_mbps=[i,0]) for i in range(65)]
        original=overview.project
        def fail(row):
            if row['updated_at']==63:
                raise ValueError('invalid late point')
            return original(row)
        def run():
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(overview.main(),0)
                return json.loads(out.getvalue())
        with (patch.object(sqm,'load_metrics',return_value=None),
              patch.object(overview,'supervisor_status',return_value=None),
              patch.object(sqm,'availability_summary',return_value=None),
              patch.object(sqm,'read_archive',return_value=rows),
              patch.object(sqm,'archive_days',return_value=[rows[:24],rows[24:48],rows[48:]]),
              patch.object(overview.sys,'argv',['overview.py','month'])):
            expected=overview.overview(range_name='month')
            self.assertEqual(len(expected['history']),65)
            self.assertEqual(run(),expected)
            with patch.object(overview,'project',side_effect=fail):
                self.assertEqual(run(),dict(expected,history_available=False,history=[]))

    def test_archive_day_batches_fail_closed_after_late_corruption(self):
        def days(*args):
            for start in (0,24,48):
                yield [dict(updated_at=i,traffic_mbps=[i,0]) for i in range(start,start+24)]
            raise ValueError('bad final archive')
        with (patch.object(sqm,'archive_days',side_effect=days),
              patch.object(sqm,'load_metrics',return_value=None),
              patch.object(overview,'supervisor_status',return_value=None),
              patch.object(sqm,'availability_summary',return_value=None)):
            chunks=[]
            data=overview.overview(range_name='month',_chunks=chunks)
            self.assertFalse(data['history_available'])
            self.assertEqual(chunks,[])

    def test_optional_native_issue_is_live_only_and_allowlisted(self):
        for issue in ('native_shared_routes','secret'):
            row=dict(limit_mbps=[185.9,38.1],native_issue=issue)
            with patch.object(sqm,'load_metrics',return_value=row), patch.object(overview,'supervisor_status',return_value={}):
                result=overview.overview(range_name='live')
            self.assertTrue(result['available'])
            self.assertEqual(result['sample']['limit_mbps'],row['limit_mbps'])
            self.assertEqual(result['sample'].get('native_issue'),issue if issue!='secret' else None)
            self.assertNotIn('native_issue',overview.project(row))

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

    def test_release_labels_only_on_measured_recent_windows(self):
        rows=[dict(updated_at=i,version=v,resource_window=[60000,123,456,789,0,0,0])
              for i,v in enumerate(('1.21.0-rc25','1.21.0','1.21.0-rcX','<script>',42,'1.2.3\n'))]
        rows.append(dict(updated_at=6,version='1.21.0'))
        with patch.object(sqm,'load_metrics',return_value=None),patch.object(sqm,'read_history',return_value=rows),patch.object(sqm,'read_archive',return_value=rows):
            self.assertEqual([r.get('release') for r in overview.overview()['history']],
                             ['1.21.0-rc25','1.21.0',None,None,None,None,None])
            self.assertFalse(any('release' in r for r in overview.overview(range_name='day')['history']))

    def test_recent_preserves_latest_duplicate_and_sorts(self):
        rows=[dict(updated_at=i,traffic_mbps=[i,0]) for i in reversed(range(65))]
        rows.append(dict(updated_at=32,traffic_mbps=[0.25,1]))
        with (patch.object(sqm,'load_metrics',return_value=None),
              patch.object(sqm,'read_history',return_value=rows)):
            data=overview.overview()['history']
            self.assertEqual([r['updated_at'] for r in data],list(range(65)))
            self.assertEqual(data[32]['traffic_mbps'],[0.25,1])

    def test_history_failure_is_explicit(self):
        with patch.object(sqm,'load_metrics',return_value=dict(updated_at=1)),patch.object(sqm,'read_history',side_effect=OSError('bad')):
            r=overview.overview()
            self.assertTrue(r['available'])
            self.assertFalse(r['history_available'])
            self.assertEqual(r['history'],[])

    def test_live_skips_history_and_projects_only_fixed_command_rates(self):
        sample=dict(updated_at=1,worker_elapsed_seconds=10,subprocess_calls_total=dict(
            route=120,ifconfig=40,netstat=10,ping=30,ipfw=60,secret=888))
        with patch.object(sqm,'load_metrics',return_value=sample), \
                patch.object(sqm,'read_history',side_effect=AssertionError), \
                patch.object(sqm,'read_archive',side_effect=AssertionError), \
                patch.object(sqm,'availability_summary',side_effect=AssertionError):
            r=overview.overview(range_name='live')
            self.assertEqual(r['history'],[])
            self.assertFalse(r['history_available'])
            self.assertEqual(r['sample']['diagnostics']['command_rates'],
                dict(route=12,ifconfig=4,netstat=1,ping=3,ipfw=6))
            sample['subprocess_wall_seconds_total']=dict(route=.12,ifconfig=.4,netstat=.05,ping=.9,ipfw=.6)
            details=overview.overview(range_name='live')['sample']['diagnostics']
            self.assertEqual(details['command_mean_ms']['ping'],30)
            sample['subprocess_wall_seconds_total']['route']=True
            self.assertNotIn('command_mean_ms',overview.overview(range_name='live')['sample']['diagnostics'])
            del sample['subprocess_calls_total']['ping']
            self.assertNotIn('command_rates',overview.overview(range_name='live')['sample']['diagnostics'])

    def test_no_arbitrary_arguments(self):
        with patch.object(overview.sys,'argv',['overview.py','--anything']),patch.object(overview,'overview') as read:
            self.assertEqual(overview.main(),2)
            read.assert_not_called()

    def test_live_command_without_site_or_current_working_directory(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as folder:
            result=subprocess.run([sys.executable,'-E','-S','-B',str(Path(overview.__file__).resolve()),'live'],
                text=True,capture_output=True,timeout=10,cwd=folder,check=True)
            data=json.loads(result.stdout)
            self.assertEqual(data['history_range'],'live')
            self.assertEqual(data['history'],[])
            self.assertNotIn('availability_history',data)

    def test_fixed_action_and_acl(self):
        import configparser
        import xml.etree.ElementTree as ET
        root=Path(__file__).resolve().parents[1]/'contrib/opnsense'
        config=configparser.ConfigParser()
        config.read(root/'service/conf/actions.d/actions_adaptivesqm.conf')
        self.assertEqual(config.sections(),['overview','settings_get','settings_save','service_start','service_stop','service_restart','diagnostics_doctor','diagnostics_setup','diagnostics_events','overview_day','overview_week','overview_month','overview_live'])
        self.assertEqual(config['overview_live']['parameters'],'')
        self.assertEqual(config['overview_live']['command'],config['overview']['command']+' live')
        self.assertEqual(config['overview']['parameters'],'')
        self.assertEqual(config['overview']['command'],'/usr/local/bin/python3 -E -S -B /usr/local/opnsense/scripts/adaptive_sqm/overview.py')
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

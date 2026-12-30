"""Read-only checks on synthetic FreeBSD process records."""
import unittest
from unittest.mock import patch
from rust.beta import monitor as mon


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.creds='42 asqm-worker 1700 1700 1700 1701 1701 1701 077 C 1701'
        self.files='''42 asqm-worker cwd v r------- - - /
42 asqm-worker 0 s rw------ rd,re UDS 0 0 -
42 asqm-worker 1 s rw------ wr,sd UDS 0 0 -
42 asqm-worker 2 v rw------ wr,sd - /dev/null'''
        self.row=dict(interval_seconds=60,samples=60,samples_per_minute=60,cpu_percent_of_one_core=2,
                      native_light=dict(start_state='active',end_state='active',rounds=60,shaper_fast_reads=9,fallbacks=0),
                      writes=2,confirmed_gains=1,initial_limit_mbps=[120,20],final_limit_mbps=[120,21],
                      resources=dict(controller=dict(open_descriptors=3,rss_kib=2560)))

    def verify(self,creds,files):
        def run(argv,**kwargs):
            self.assertEqual(argv[0],'/usr/bin/procstat')
            self.assertEqual(argv[-1],'42')
            return creds if argv[1]=='-s' else files
        mon.authority(42,1700,1701,run)

    def test_rights(self):
        self.verify(self.creds,self.files)
        for creds in (self.creds.replace(' C ',' - '),self.creds+' 0',self.creds.replace('1700','0')):
            with self.assertRaises(ValueError):
                self.verify(creds,self.files)
        for files in (self.files.replace('rd,re','all'),self.files.replace('cwd','ctty'),
                      self.files+'\n42 asqm-worker 3 v rw------ wr,sd - /dev/null'):
            with self.assertRaises(ValueError):
                self.verify(self.creds,files)

    def test_process_cpu(self):
        self.assertEqual(mon.cpu_seconds(' 0:01.25\n'),1.25)
        self.assertEqual(mon.cpu_seconds('01:05:02.30'),3902.3)
        self.assertIsNone(mon.cpu_seconds('nan'))
        self.assertIsNone(mon.cpu_seconds('0:78.11'))

    def test_summary(self):
        report=mon.summary(self.row)
        self.assertEqual(report['check'],'passed')
        self.assertEqual(report['fast_shaper_reads'],9)
        self.assertEqual(mon.summary(dict(self.row,native_light=None))['check'],'review')
        slow=dict(self.row,samples_per_minute=41,cpu_percent_of_one_core=7)
        self.assertEqual(mon.summary(slow)['alerts'],['low_cadence','broker_cpu_budget'])

    def test_costs_use_interval_samples(self):
        row=self.row
        costs=lambda:mon.summary(row)['interval_costs']
        self.assertIsNone(costs()['adapter_cpu_us_per_sample'])
        row.update(native_command_counts={'route':80,'ipfw':40},native_calls_per_sample=2)
        row['native_light'].update(rounds=41,route_cpu_us=12000,echo_cpu_us=0,shaper_cpu_us=45000)
        self.assertEqual(costs()['adapter_cpu_us_per_sample'],dict(route=200,echo=0,shaper=750))
        self.assertEqual(costs()['cli_counts'],row['native_command_counts'])
        self.assertEqual(costs()['cli_per_sample'],2)
        self.assertEqual(costs()['adapter_thread_cpu_pct'],.095)
        row['native_light']['echo_cpu_us']=True
        self.assertIsNone(costs()['adapter_cpu_us_per_sample'])

    def test_process_cpu(self):
        resources=dict(controller={},broker={})
        mon.store_times(' 77 0:00.01\n 12 1:05.90\n',resources,12,77,5)
        self.assertEqual(resources['broker']['cpu_seconds'],65.9)
        self.assertEqual(resources['controller']['cpu_seconds'],.01)
        for raw in ('12 0:00.12','12 0:00.12\n12 0:01.00','12 0:01.00\n17 0:00.05'):
            with self.assertRaises(ValueError):
                mon.store_times(raw,resources,12,77,5)

    def test_rotation(self):
        with patch.object(mon,'load'),patch.object(mon.time,'sleep'),patch.object(
                mon,'endpoint',side_effect=[(None,1,{}),(None,2,{})]):
            with self.assertRaisesRegex(ValueError,'worker_rotated'):
                mon.main()

    def test_partial_or_missing_native_evidence(self):
        for change in (dict(start_state='waiting'),dict(end_state='failed'),dict(rounds=0),
                       dict(fallbacks=1),dict(fallbacks=None),dict(partial_cli=True)):
            with self.subTest(change=change):
                native=dict(self.row['native_light'],**change)
                self.assertEqual(mon.summary(dict(self.row,native_light=native))['check'],'review')

    def test_editor_minute(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock
        from scripts import native_trial_report as trial
        rev='d'*40
        info=dict(installed=rev,settings_pending=False,rc40_backup_verified=True,
                  autostart='NO',settings_generation=3,profile='performance')
        status=dict(phase='running',mode='active',runtime='isolated',version='1.22.0-rc13',
                    runtime_session='f'*64,worker_pid=12,supervisor_pid=15,
                    profile='performance',snapshot_interval_seconds=1,binding_policy='uuid')
        key=(status['runtime_session'],12,15,rev,status['version'])
        for scenario in ('pass','unready','wrong_revision','pending','profile','restart','changed_editor',
                         'health','rotation','different_sample','short','missing_limits','observe','expired'):
            with self.subTest(scenario=scenario):
                manager=Mock()
                first=dict(info)
                last=dict(info)
                if scenario=='pending':
                    first['settings_pending']=True
                if scenario=='changed_editor':
                    last['settings_generation']=4
                manager.status.side_effect=[first,last]
                sqm=Mock()
                sqm.wait_runtime_health.return_value=dict(ready=scenario!='unready',state='waiting_wan')
                sqm.runtime_health.return_value=dict(ready=scenario!='health')
                initial=dict(status)
                final=dict(status)
                if scenario=='profile':
                    initial['profile']='balanced'
                if scenario=='observe':
                    initial['mode']='observe'
                if scenario=='restart':
                    final['runtime_session']='e'*64
                row=dict(self.row)
                if scenario=='short':
                    row['interval_seconds']=5
                if scenario=='missing_limits':
                    row['final_limit_mbps']=None
                report=SimpleNamespace(STATE=Path('/fixture'),sqm=sqm,pair=trial.pair,
                    isolated_status_identity=trial.isolated_status_identity,
                    read=Mock(side_effect=[initial,final]),interval_delta=Mock(return_value=row))
                resources=dict(controller=dict(open_descriptors=3,rss_kib=2560,cpu_seconds=None))
                observed=('c'*64,*key[1:]) if scenario=='different_sample' else key
                points=[((observed,{}),1,resources),((key,{}),2 if scenario=='rotation' else 1,resources)]
                with patch.object(mon,'endpoint',side_effect=points) as endpoint, patch.object(mon.time,'sleep') as sleep:
                    def check():
                        return mon.editor_check(report,manager,'b'*40 if scenario=='wrong_revision' else rev)
                    if scenario in ('wrong_revision','pending','profile','restart','changed_editor',
                                    'health','different_sample','observe','expired'):
                        if scenario=='expired':
                            endpoint.side_effect=ValueError('stale')
                        with self.assertRaises(ValueError):
                            check()
                        if scenario in ('wrong_revision','pending','profile','different_sample','observe'):
                            sleep.assert_not_called()
                        continue
                    result=check()
                    sqm.wait_runtime_health.assert_called_once_with(report.STATE,120)
                    if scenario=='unready':
                        endpoint.assert_not_called()
                    else:
                        sleep.assert_called_once_with(60)
                    expected='passed' if scenario=='pass' else ('review' if scenario in
                             ('short','missing_limits') else 'inconclusive')
                    self.assertEqual(result['check'],expected)
                    self.assertTrue(result['read_only'])
                    self.assertNotIn(status['runtime_session'],str(result))

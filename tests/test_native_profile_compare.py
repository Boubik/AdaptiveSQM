"""Offline comparison of validated reports; no live traffic or state."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_profile_compare as compare
import native_observation_suite as suite


class ProfileCompareTests(unittest.TestCase):
    def stage(self,name,**changes):
        native=name in suite.COUNTER_PROFILES
        row=dict(measurement_mode=name,native_counter_reads_including_final=22 if native else 0,
            counter_cli_parity_checks=22 if native else 0,probe_rounds=20,
            measurement_combined_cpu_ms=1000. if name=='guarded_cli' else 500.,
            measurement_elapsed_seconds=20.,
            measurement_commands={'route':40,'ping':0 if name in suite.ECHO_PROFILES else 60},
            traffic_mean_mbps=[20.,5.],traffic_peak_mbps=[30.,10.],
            observations=dict(full=15,idle=4,low_demand=1))
        if native:
            row['counter_endpoint_coverage']={kind:dict(both=n,previous_only=0,current_only=0,neither=0)
                for kind,n in row['observations'].items()}
        if name=='guarded_native_scope':
            row.update(native_scope_reads=51,native_scope_cli_parity_checks=2,native_echo_address_checks=42)
        row.update(changes)
        projection=suite.profile_projection(row,name,20)
        self.assertIsNotNone(projection)
        return dict(stage=name,ok=True,samples=20,collector_profile=projection)

    def test_similar_summary_does_not_claim_matched_load(self):
        rows=[self.stage('guarded_cli'),self.stage('guarded_echo'),self.stage('guarded_native_scope')]
        report=compare.compare_profiles(rows)
        self.assertFalse(report['matched_load_proven'])
        self.assertFalse(report['production_authorization'])
        result=report['comparisons'][0]
        self.assertTrue(result['comparable'])
        self.assertEqual(result['reason'],'similar_summary_only')
        self.assertEqual(result['cpu_reduction_percent'],50.)
        self.assertEqual(result['command_reduction_percent'],60.)
        self.assertEqual(report['comparisons'][-1]['cpu_reduction_percent'],50.)

    def test_different_load_duration_or_mix_suppresses_relative_savings(self):
        base=self.stage('guarded_cli')
        for change,key in (
                (dict(traffic_mean_mbps=[1.,5.]),'traffic_mean_mbps'),
                (dict(traffic_peak_mbps=[90.,10.]),'traffic_peak_mbps'),
                (dict(observations=dict(full=10,idle=9,low_demand=1)),'observation_mix'),
                (dict(measurement_elapsed_seconds=30.),'duration')):
            result=compare.compare_profiles([base,self.stage('guarded_echo',**change)])['comparisons'][0]
            self.assertFalse(result['comparable'])
            self.assertIn(key,result['differences'])
            self.assertNotIn('cpu_reduction_percent',result)
            self.assertNotIn('command_reduction_percent',result)

    def test_missing_failed_or_invalid_profile_never_compares(self):
        base=self.stage('guarded_cli')
        echo=self.stage('guarded_echo')
        for candidate in (dict(echo,ok=False),dict(echo,samples=True),
                          dict(echo,collector_profile=dict(echo['collector_profile'],probe_rounds=0))):
            result=compare.compare_profiles([base,candidate])['comparisons'][0]
            self.assertEqual(result['reason'],'missing_or_failed_profile')
        with self.assertRaises(ValueError):
            compare.compare_profiles([base,base])

    def test_full_and_compact_reports_and_no_authorization(self):
        stages=[self.stage('guarded_cli'),self.stage('guarded_echo')]
        common=dict(schema=1,production_authorization=False,core_ok=True,experimental_ok=True,
                    ok=True,service_mode='stopped',integrity=dict(unchanged=True))
        for row in (dict(common,experimental_stages=stages),
                    dict(common,native_shadows=dict(stages=stages))):
            self.assertEqual(compare.from_report(row),compare.compare_profiles(stages))
            for change in (dict(production_authorization=True),dict(core_ok=False),
                           dict(experimental_ok=False),dict(ok=False),dict(service_mode='running'),
                           dict(integrity=dict(unchanged=False))):
                with self.assertRaises(ValueError):
                    compare.from_report(dict(row,**change))

    def test_derived_costs_recomputed_from_raw_counters(self):
        base=self.stage('guarded_cli')
        echo=self.stage('guarded_echo')
        echo['collector_profile']['cpu_ms_per_sample']=99999
        out=compare.compare_profiles([base,echo])['comparisons'][0]
        self.assertEqual(out['candidate_cpu_ms_per_sample'],25.)

"""Test new broker projection using actual existing GUI projection."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
sys.path.insert(0,str(ROOT))
import isolated_telemetry as telemetry
import overview


def sample(**changes):
    row=dict(sequence=1,observed_rates_kbit=[200000,40000],
        verified_rates_kbit=[200000,40000],traffic_mbps=[195.,1.],
        raw_excess_ms=5.,excess_ms=4.,baseline_ready=True,probe_quality=True,
        committed=False,gain_confirmed=False)
    row.update(changes)
    return row


class TelemetryTests(unittest.TestCase):
    def test_gui_compatibility_and_unknowns(self):
        p=telemetry.Projection()
        row=p.project(sample(),now=100.)
        public=overview.project(row)
        self.assertEqual(public['limit_mbps'],[200.,40.])
        self.assertEqual(public['traffic_mbps'],[195.,1.])
        self.assertEqual(public['excess_rtt_ms'],4.)
        self.assertTrue(public['probe_quorum'])
        self.assertIsNone(public['probe_replies'])
        self.assertIsNone(public['diagnostics']['cpu_core_fraction'])
        self.assertIsNone(public['queue_stats'])
        self.assertNotIn('worker_pid',public)

    def test_advice_is_bounded_public_data_not_current_limit(self):
        advice=dict(target_kbit=[189300,31000],reason='source_matched_advice',writable=True)
        p=telemetry.Projection()
        row=p.project(sample(learned_advice=advice),now=100.)
        public=overview.project(row)
        self.assertEqual(public['limit_mbps'],[200.,40.])
        self.assertEqual(public['learned_advice'],dict(target_mbps=[189.3,31.],
            reason='source_matched_advice',writable=True))
        for bad in (dict(advice,route='secret'),dict(advice,target_kbit=[True,31000]),
                    dict(advice,reason='missing'),dict(advice,target_kbit=[None,None]),
                    dict(advice,writable=1)):
            p=telemetry.Projection()
            with self.assertRaises(ValueError):
                p.project(sample(learned_advice=bad))
            self.assertEqual(p.sequence,0)

    def test_commit_and_confirmation_counts(self):
        p=telemetry.Projection()
        row=p.project(sample(verified_rates_kbit=[205000,40000],committed=True))
        self.assertEqual(row['limit_mbps'],[205.,40.])
        self.assertEqual(row['writes_total'],1)
        row=p.project(sample(sequence=2,observed_rates_kbit=[205000,40000],
                    verified_rates_kbit=[205000,40000],gain_confirmed=True))
        self.assertEqual(row['independently_confirmed_gains'],1)
        self.assertEqual(row['writes_total'],1)

    def test_reject_untrusted_extra_fields_and_bad_values(self):
        for row in (sample(reason='worker claim'),sample(sequence=True),
                    sample(traffic_mbps=[float('nan'),1.]),
                    sample(verified_rates_kbit=[205000,40000]),
                    sample(committed=True),sample(probe_quality=1),
                    sample(committed=True,verified_rates_kbit=[205000,39000])):
            with self.subTest(row=row),self.assertRaises(ValueError):
                telemetry.Projection().project(row)

    def test_replay_and_discontinuous_rates_refused(self):
        p=telemetry.Projection()
        p.project(sample())
        with self.assertRaises(ValueError):
            p.project(sample())
        with self.assertRaises(ValueError):
            p.project(sample(sequence=2,observed_rates_kbit=[201000,40000],
                verified_rates_kbit=[201000,40000]))
        self.assertEqual(p.sequence,1)


    def test_invalid_local_probe_telemetry_refused_before_sequence_advances(self):
        for replies in ([1.,None,None],[1.,2.,float('nan')],[1.,2.,True],[1.,2.,3.,4.]):
            p=telemetry.Projection()
            with self.assertRaises(ValueError):
                p.project(sample(probe_replies_ms=replies))
            self.assertEqual(p.sequence,0)


    def test_broker_peak_rss_units_and_unavailable_values(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        for platform in ('freebsd15','linux','darwin'):
            for value in (32768,True,0,-1,1.5,10**100):
                with patch.object(telemetry.sys,'platform',platform), \
                     patch.object(telemetry.resource,'getrusage',return_value=SimpleNamespace(ru_maxrss=value)) as usage:
                    result=telemetry.Publisher.peak_rss_kib()
                    self.assertEqual(result,32768 if platform!='darwin' and value==32768 else None)
                    if platform=='darwin':
                        usage.assert_not_called()
                    else:
                        usage.assert_called_once_with(telemetry.resource.RUSAGE_SELF)
        with patch.object(telemetry.sys,'platform','freebsd15'), \
             patch.object(telemetry.resource,'getrusage',side_effect=OSError):
            self.assertIsNone(telemetry.Publisher.peak_rss_kib())

    def test_worker_cannot_supply_broker_memory_telemetry(self):
        with self.assertRaises(ValueError):
            telemetry.Projection().project(sample(broker_peak_rss_kib=32768))


    def test_publisher_memory_is_local_only_and_reader_validates_it(self):
        import tempfile
        from unittest.mock import patch
        sqm=telemetry.sqm
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            session='a'*64
            publisher=telemetry.Publisher(state,session,12,13,'performance',clock=lambda:100.)
            status=dict(runtime='isolated',phase='running',version=sqm.VERSION,
                        updated_at=100.,runtime_session=session,worker_pid=12,
                        supervisor_pid=13,profile='performance')
            (state/'heartbeat').touch()
            import os
            os.utime(state/'heartbeat',(100.,100.))
            with patch.object(publisher,'selected'), \
                 patch.object(publisher,'peak_rss_kib',return_value=32768), \
                 patch.object(sqm,'publish_ephemeral_json') as publish, \
                 patch.object(publisher,'write_history') as history:
                publisher.publish(sample(),now=100.)
            envelope=publish.call_args.args[2]
            self.assertEqual(envelope['metrics']['broker_peak_rss_kib'],32768)
            self.assertNotIn('broker_peak_rss_kib',history.call_args.args[2])
            def read(path,limit):
                return envelope if path.name=='isolated-metrics.json' else dict(
                    schema=1,session=session,broker_pid=12)
            with patch.object(sqm,'bounded_private_json',side_effect=read),patch.object(sqm.os,'kill'):
                row=sqm.isolated_metrics(state,status,100.)
                self.assertEqual(row['broker_peak_rss_kib'],32768)
                for bad in (True,0,-1,1.5,10**100,None):
                    envelope['metrics']['broker_peak_rss_kib']=bad
                    self.assertIsNone(sqm.isolated_metrics(state,status,100.))
                del envelope['metrics']['broker_peak_rss_kib']
                self.assertIsNotNone(sqm.isolated_metrics(state,status,100.))

    def test_publication_window_retains_only_bounded_rows_and_differences(self):
        w=telemetry.PublicationProbeWindow()
        for i in range(10000):
            w.add((10.+i%13, None if i%7==0 else 12.+i%19,14.+i%11))
            self.assertLessEqual(len(w._rows),120)
            self.assertLessEqual(len(w._ordered),357)
        self.assertEqual(w.summary()['probe_attempts'],360)
        self.assertEqual(w._missing,sum(v is None for row in w._rows for v in row))


    def test_impossible_gain_count_and_oversized_numeric_fields_do_not_advance(self):
        p=telemetry.Projection()
        for row in (sample(gain_confirmed=True),sample(traffic_mbps=[10**400,1.])):
            with self.assertRaises(ValueError):
                p.project(row)
            self.assertEqual((p.sequence,p.writes,p.gains),(0,0,0))
        p.project(sample(committed=True,verified_rates_kbit=[205000,40000]))
        p.project(sample(sequence=2,observed_rates_kbit=[205000,40000],
            verified_rates_kbit=[205000,40000],gain_confirmed=True))
        with self.assertRaises(ValueError):
            p.project(sample(sequence=3,observed_rates_kbit=[205000,40000],
                verified_rates_kbit=[205000,40000],gain_confirmed=True))
        self.assertEqual((p.sequence,p.writes,p.gains),(2,1,1))


    def test_native_command_failures_preserve_exception_and_fixed_accounting(self):
        from unittest.mock import patch
        import subprocess
        sqm=telemetry.sqm
        failures=(subprocess.TimeoutExpired(['private'],.85),
                  subprocess.CalledProcessError(2,['private'],stderr='private'),
                  OSError('private'))
        with patch.object(sqm,'COMMAND_COUNTS',{}), \
             patch.object(sqm,'COMMAND_WALL_SECONDS',{}), \
             patch.object(sqm,'COMMAND_FAILURE_COUNTS',{}):
            for failure in failures:
                with patch.object(sqm.subprocess,'check_output',side_effect=failure):
                    with self.assertRaises(type(failure)) as caught:
                        sqm.run('/sbin/ping','private',timeout=.85)
                    self.assertIs(caught.exception,failure)
            with patch.object(sqm.subprocess,'check_output',return_value='ok'):
                self.assertEqual(sqm.run('/sbin/ping','private'),'ok')
            with patch.object(sqm.subprocess,'check_output',side_effect=failures[0]):
                with self.assertRaises(subprocess.TimeoutExpired):
                    sqm.run('/usr/bin/other','private')
            counts,wall,outcomes=telemetry.Publisher.command_accounting()
            self.assertEqual(counts['ping'],4)
            self.assertEqual(outcomes['ping'],dict(timeout=1,nonzero_exit=1,os_error=1))
            self.assertTrue(sqm.valid_command_failures(outcomes,counts))
            self.assertNotIn('private',str(outcomes))
            self.assertNotIn('other',outcomes)
            for change in (dict(outcomes,ping=dict(timeout=True,nonzero_exit=1,os_error=1)),
                           dict(outcomes,ping=dict(timeout=3,nonzero_exit=1,os_error=1)),
                           dict(outcomes,ping=dict(timeout=1,nonzero_exit=1,private=1))):
                self.assertFalse(sqm.valid_command_failures(change,counts))

    def test_publisher_reports_local_session_failures_only(self):
        import tempfile
        from unittest.mock import patch
        sqm=telemetry.sqm
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(sqm,'COMMAND_COUNTS',{'ping':10}), \
             patch.object(sqm,'COMMAND_WALL_SECONDS',{'ping':2.}), \
             patch.object(sqm,'COMMAND_FAILURE_COUNTS',{('ping','timeout'):3}):
            state=Path(tmp)
            publisher=telemetry.Publisher(state,'a'*64,12,13,'performance',clock=lambda:100.)
            sqm.COMMAND_COUNTS['ping']=13
            sqm.COMMAND_FAILURE_COUNTS[('ping','timeout')]=4
            sqm.COMMAND_FAILURE_COUNTS[('ping','nonzero_exit')]=1
            with patch.object(publisher,'selected'), \
                 patch.object(sqm,'publish_ephemeral_json') as publish, \
                 patch.object(publisher,'write_history') as history,patch.object(sqm,'emit'):
                publisher.publish(sample(probe_replies_ms=[1.,2.,3.]),now=100.)
            metrics=publish.call_args.args[2]['metrics']
            self.assertEqual(metrics['subprocess_calls_total']['ping'],3)
            self.assertEqual(metrics['subprocess_failures_total']['ping'],
                             dict(timeout=1,nonzero_exit=1,os_error=0))
            self.assertNotIn('subprocess_failures_total',history.call_args.args[2])
            with self.assertRaises(ValueError):
                telemetry.Projection().project(sample(subprocess_failures_total={}))

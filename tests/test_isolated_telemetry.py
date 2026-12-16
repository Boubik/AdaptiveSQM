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

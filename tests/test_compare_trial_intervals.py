"""Offline comparison of already collected interval reports."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import compare_trial_intervals as compare


def report(commit='a', **changes):
    return dict(dict(schema=1, ok=True, installed_commit=commit*40,
                     installed_version='1.17.0-rc3', interval_seconds=60,
                     cpu_seconds=6, samples=60, writes=2, confirmed_gains=1,
                     native_command_counts=dict.fromkeys(compare.COMMANDS, 60),
                     traffic_sample_mean_mbps=[100, 10], initial_limit_mbps=[155, 30],
                     final_limit_mbps=[160, 30]), **changes)


class ComparisonTests(unittest.TestCase):
    def test_matched_pair_recomputes_metrics_and_redacts_unknown_fields(self):
        a = report(secret='private', cpu_percent_of_one_core=999)
        b = report('b', cpu_seconds=3, native_command_counts=dict.fromkeys(compare.COMMANDS, 30))
        result = compare.compare([(a, b)])
        self.assertTrue(result['screen_passed'])
        delta = result['median_paired_delta_b_minus_a']
        self.assertEqual(delta['cpu_percent_one_core'], -5)
        self.assertEqual(delta['native_calls_per_sample'], -2.5)
        self.assertEqual(delta['ping_calls_per_sample'], -.5)
        self.assertNotIn('private', str(result))

    def test_mismatch_refuses_aggregate_without_dropping_pairs(self):
        a, b = report(), report('b')
        for changes, reason in [
            (dict(traffic_sample_mean_mbps=[5, 10]), 'download_traffic_mismatch'),
            (dict(traffic_sample_mean_mbps=[100, 30]), 'upload_traffic_mismatch'),
            (dict(interval_seconds=30), 'duration_mismatch'),
            (dict(initial_limit_mbps=[100, 30]), 'download_initial_limit_mismatch'),
        ]:
            with self.subTest(reason=reason):
                result = compare.compare([(a, b), (a, dict(b, **changes))])
                self.assertEqual(result['pairs_passed'], 1)
                self.assertFalse(result['screen_passed'])
                self.assertIn(reason, result['pairs'][1]['reasons'])
                self.assertIsNone(result['median_paired_delta_b_minus_a'])
                self.assertIsNone(result['pairs'][1]['delta_b_minus_a'])

    def test_identity_change_and_invalid_inputs(self):
        a, b = report(), report('b')
        with self.assertRaises(ValueError):
            compare.compare([(a, b), (a, report('c'))])
        for bad in [dict(a, ok=False), dict(a, schema=True), dict(a, samples=True),
                    dict(a, samples=0), dict(a, cpu_seconds=float('nan')),
                    dict(a, cpu_seconds=10**400), dict(a, writes=61),
                    dict(a, traffic_sample_mean_mbps=None), dict(a, initial_limit_mbps=[0, 30]),
                    dict(a, installed_commit='private'), dict(a, native_command_counts={})]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compare.compare([(bad, b)])
        with self.assertRaises(ValueError):
            compare.compare([(a, b)], load_relative=float('nan'))

    def test_out_of_band_writes_are_not_sample_writes(self):
        a=report(samples=2,writes=3,rate_writes=dict(sample=1,operating_resume=2,recovery_rollback=0))
        b=report('b',samples=2,writes=3,rate_writes=dict(sample=1,operating_resume=1,recovery_rollback=1))
        self.assertTrue(compare.compare([(a,b)])['screen_passed'])
        with self.assertRaises(ValueError):
            compare.compare([(a,dict(b,rate_writes=dict(sample=3,operating_resume=0,recovery_rollback=0)))])

    def test_median_of_explicit_pairs(self):
        a = report()
        pairs = [(a, report('b', cpu_seconds=x)) for x in (3, 5, 9)]
        result = compare.compare(pairs)
        self.assertEqual(result['pairs_passed'], 3)
        self.assertAlmostEqual(result['median_paired_delta_b_minus_a']['cpu_percent_one_core'],
                               -1.666667)

    def test_file_validation_and_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/'a.json', Path(tmp)/'b.json'
            a.write_text(json.dumps(report()))
            b.write_text(json.dumps(report('b')))
            args = ['--pair', str(a), str(b)]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(compare.main(args), 0)
                self.assertTrue(json.loads(out.getvalue())['screen_passed'])
            b.write_text(json.dumps(report('b', traffic_sample_mean_mbps=[0, 0])))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(compare.main(args), 2)
                self.assertFalse(json.loads(out.getvalue())['screen_passed'])
            for invalid in ('{"schema":1,"schema":1}', '{"x":NaN}', ' '*65537):
                b.write_text(invalid)
                with self.assertRaises(ValueError):
                    compare.read_report(b)
            b.unlink()
            b.symlink_to(a)
            with self.assertRaises(OSError):
                compare.read_report(b)


if __name__ == '__main__':
    unittest.main()

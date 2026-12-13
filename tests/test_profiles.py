import argparse
import subprocess
import sys
import unittest
from pathlib import Path
import adaptive_sqm as sqm


class ProfileTests(unittest.TestCase):
    def test_default_unchanged(self):
        self.assertEqual(sqm.DEFAULT_PROFILE, 'performance')
        self.assertEqual(sqm.profile_thresholds(sqm.DEFAULT_PROFILE), (20, 30, 50))
        ctl = sqm.Controller((40, 8.2), (None, None), *sqm.profile_thresholds(sqm.DEFAULT_PROFILE))
        self.assertEqual((ctl.low, ctl.high, ctl.severe), (20, 30, (60, 50)))

    def test_presets(self):
        self.assertEqual([sqm.profile_thresholds(p)[1] for p in sqm.PROFILES], [5, 15, 30, 60])

    def test_partial_override(self):
        self.assertEqual(sqm.profile_thresholds('balanced', high=18), (10, 18, 35))

    def test_invalid_thresholds(self):
        for overrides in [(15, 15, 30), (0, 15, 30), (3, 15, 10), (float('nan'), None, None)]:
            with self.assertRaises(ValueError):
                sqm.profile_thresholds('balanced', *overrides)

    def test_cli_shared_parser(self):
        p = argparse.ArgumentParser()
        sqm.add_profile_arguments(p)
        args = p.parse_args(['--profile', 'throughput'])
        self.assertEqual(sqm.profile_thresholds(args.profile, args.increase_rtt, args.decrease_rtt, args.severe_rtt), (40, 60, 90))

    def test_both_programs_reject_invalid_profile_before_system_access(self):
        for name in ('adaptive_sqm.py', 'supervise.py'):
            path = Path(__file__).resolve().parents[1] / name
            result = subprocess.run([sys.executable, str(path), '--profile', 'missing'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn('invalid choice', result.stderr)

    def test_profile_changes_decision_not_rate_bounds(self):
        for profile, should_reduce in [('balanced', True), ('performance', False), ('throughput', False)]:
            ctl = sqm.Controller((40, 8.2), (None, None), *sqm.profile_thresholds(profile))
            decisions = [ctl.step(t, (200, 41), (1, 40), 22, True, 22) for t in range(1, 4)]
            self.assertEqual(any(d and d[2].startswith('decrease') for d in decisions), should_reduce)
            self.assertEqual(ctl.floors, (40, 8.2))

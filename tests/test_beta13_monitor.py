"""A transport outage can start before the monitored interval."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust/beta'))
import monitor


class Interval(unittest.TestCase):
    def test_partial_cli_no_new_failure(self):
        native=dict(start_state='active',end_state='active',rounds=42,fallbacks=0,
                    recoveries=1,cli_echo_rounds=3,retry_attempts=1,partial_cli=True)
        row=monitor.summary(dict(native_light=native,resources=dict(controller=dict(
            open_descriptors=3,rss_kib=2880)),samples_per_minute=56,samples=56,
            cpu_percent_of_one_core=2,interval_seconds=60,writes=0,confirmed_gains=0,
            initial_limit_mbps=[200,40],final_limit_mbps=[200,40]))
        self.assertIn('review_native_path',row['alerts'])
        self.assertEqual(row['fallbacks'],0)
        self.assertEqual(row['native_recovery'],dict(partial_cli=True,recoveries=1,
            cli_echo_rounds=3,retry_attempts=1))

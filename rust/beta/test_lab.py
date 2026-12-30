"""Regression checks for the Beta packaging and live projection boundary."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

import accept
import lab
import management
import upgrade


class LabTests(unittest.TestCase):
    def setUp(self):
        self.settings = management.settings(b'')
        self.rows = [dict(updated_at=100.+i, limit_mbps=[200.,41.],
                          traffic_mbps=[195.,1.], excess_rtt_ms=.5, raw_excess_rtt_ms=.5,
                          baseline_ready=True, probe_quorum=True,
                          probe_stats={'increase_allowed':True}, worker_pid=42,
                          supervisor_pid=41, interface='fixture', profile='performance',
                          mode='observe', probe_targets=['synthetic']) for i in range(12)]

    @contextmanager
    def session(self, *args):
        with accept.linux_session(1,1,61,*args) as (client, alive):
            with patch.object(client,'acknowledge_verified',side_effect=AssertionError):
                yield client, alive

    def test_shadow(self):
        result = lab.compare_stream(self.rows, self.settings, self.session)
        self.assertEqual(result, dict(compared=12, discarded=2, sessions=3, acknowledgements=0))

    def test_source_change(self):
        for change in (dict(worker_pid=12), dict(interface='other'),
                       dict(mode='apply_service'), dict(probe_quorum=False), dict(updated_at=100.)):
            with self.assertRaises(ValueError):
                lab.compare_stream([self.rows[0],dict(self.rows[1],**change)],self.settings,self.session)

    def test_active_refused(self):
        with self.assertRaises(ValueError):
            lab.compare_stream(self.rows,dict(self.settings,active='YES'),self.session)

    def test_active_telemetry_at_start(self):
        with self.assertRaises(ValueError):
            lab.compare_stream([dict(self.rows[0], mode='apply_service')], self.settings, self.session)

    def test_existing_install_refused(self):
        with patch.object(lab.os.path, 'lexists', return_value=False) as exists:
            lab.fresh()
            paths = [call.args[0] for call in exists.call_args_list]
        for path in paths:
            with self.subTest(path=path), patch.object(lab.os.path, 'lexists', side_effect=path.__eq__):
                with self.assertRaises(ValueError):
                    lab.fresh()

    def test_no_default_selection(self):
        self.assertIsNone(accept.runtime.PINNED_RUST)
        self.assertIsNone(accept.supervised_entry.BETA_SHA256)
        self.assertNotIn('contrib/experimental/asqm-worker', upgrade.install_guard.BUNDLE_PATHS)


if __name__ == '__main__':
    unittest.main(verbosity=2)

"""Recovery presence must not imply authority to restore or a dead process."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import adaptive_sqm as sqm


class RecoveryHealthTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.recovery=self.state/'recovery.json'
        self.now=1000.

    def status(self,**extra):
        row=dict(version=sqm.VERSION,phase='running',updated_at=self.now,
                 supervisor_pid=100,worker_pid=101)
        row.update(extra)
        sqm.atomic_json(self.state/'status.json',row)

    def test_missing_or_stale_status_reports_recovery_presence(self):
        self.assertEqual(sqm.runtime_health(self.state,self.now)['state'],'unknown')
        self.recovery.write_bytes(b'preserve receipt')
        for phase in (None,'running','fault'):
            if phase is not None:
                self.status(phase=phase,updated_at=self.now-31)
            row=sqm.runtime_health(self.state,self.now)
            self.assertEqual(row['state'],'recovery_present')
            self.assertFalse(row['ready'])
            self.assertEqual(self.recovery.read_bytes(),b'preserve receipt')

    def test_fresh_running_status_with_normal_journal_can_be_ready(self):
        self.recovery.touch()
        self.status()
        with patch.object(sqm.os,'kill'),patch.object(sqm,'load_metrics',return_value=dict(
            supervisor_pid=100,worker_pid=101,probe_quorum=True,baseline_ready=True)):
            self.assertTrue(sqm.runtime_health(self.state,self.now)['ready'])

    def test_recent_terminal_and_pending_upgrade_take_precedence(self):
        self.recovery.touch()
        self.status(phase='fault')
        self.assertEqual(sqm.runtime_health(self.state,self.now)['state'],'reported_fault')
        (self.state/'upgrade-pending.json').touch()
        self.assertEqual(sqm.runtime_health(self.state,self.now)['state'],'upgrade_pending')

"""Synthetic lifecycle tests; no native commands, signals or shaper writes."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import supervise


class IsolatedStopTests(unittest.TestCase):
    def run_monitor(self, *, code=0, requested=True, signal_name='sigterm',
                    timeout=False, forced=False, journal=False, broken_log=False,
                    count=None,broken_receipt=False):
        with tempfile.TemporaryDirectory() as directory:
            child=Mock(pid=1234, returncode=code)
            child.poll.side_effect=[None,None,code] if requested or timeout else [code,code]
            if forced:
                child.wait.side_effect=[subprocess.TimeoutExpired('broker',30),code]
            status=Mock()
            stopping=Mock(side_effect=[False,requested])
            def spawn(*args):
                if journal:
                    Path(directory,'recovery.json').touch()
                return child
            clock=iter((0,31 if timeout else 1)).__next__
            atomic=supervise.sqm.atomic_json
            with patch.object(supervise.sqm,'atomic_json',side_effect=OSError('fixture') if broken_receipt else atomic), \
                 patch.object(supervise,'spawn_isolated_child',side_effect=spawn), \
                 patch.object(supervise,'isolated_heartbeat',return_value=None), \
                 patch.object(supervise,'emit',side_effect=OSError('log unavailable') if broken_log else None) as log:
                result=supervise.run_isolated_child(
                    argparse.Namespace(state_dir=directory),'a'*64,count,Mock(),status,stopping,
                    clock=clock,sleep=Mock(),stop_signal=lambda:signal_name)
            terminal=status.call_args
            if broken_receipt:
                self.assertFalse(Path(directory,'last-isolated-stop.json').exists())
            else:
                receipt=json.loads(Path(directory,'last-isolated-stop.json').read_text())
                self.assertEqual(receipt['schema'],1)
                self.assertEqual(receipt['runtime_session'],terminal.kwargs['runtime_session'])
                self.assertEqual(receipt['reason'],terminal.kwargs['reason'])
                self.assertEqual(receipt['fault'],bool(result))
            return result,terminal,log,child

    def test_requested_signals(self):
        for name in ('sigterm','sigint'):
            with self.subTest(signal=name):
                result,terminal,log,child=self.run_monitor(signal_name=name)
                self.assertEqual(result,0)
                self.assertEqual(terminal.args,('stopped',))
                self.assertEqual(terminal.kwargs['reason'],name)
                self.assertEqual(log.call_args_list[0].kwargs['event'],'supervisor_stop_requested')
                row=log.call_args.kwargs
                self.assertEqual(row['event'],'supervisor_finished')
                self.assertEqual(row['stop_signal'],name)
                self.assertTrue(row['requested_stop'])
                self.assertEqual(row['runtime_session'],terminal.kwargs['runtime_session'])
                child.terminate.assert_called_once()

    def test_unsolicited_success_is_fault(self):
        result,terminal,log,child=self.run_monitor(requested=False)
        self.assertEqual(result,1)
        self.assertEqual(terminal.args,('fault',))
        self.assertEqual(terminal.kwargs['reason'],'unexpected_broker_exit')
        self.assertFalse(log.call_args.kwargs['requested_stop'])
        child.terminate.assert_not_called()

    def test_watchdog_is_not_requested_stop(self):
        result,terminal,log,_=self.run_monitor(requested=False,timeout=True)
        self.assertEqual(result,1)
        self.assertEqual(terminal.kwargs['reason'],'watchdog_timeout')
        self.assertIsNone(log.call_args.kwargs['stop_signal'])

    def test_unresolved_recovery_overrides_clean_exit(self):
        result,terminal,log,_=self.run_monitor(journal=True)
        self.assertEqual(result,1)
        self.assertEqual(terminal.kwargs['reason'],'unresolved_recovery')
        self.assertEqual(log.call_args.kwargs['stop_signal'],'sigterm')

    def test_nonzero_broker_exit(self):
        result,terminal,_,_=self.run_monitor(code=2)
        self.assertEqual(result,1)
        self.assertEqual(terminal.kwargs['reason'],'broker_exit_nonzero')

    def test_forced_kill_remains_fault(self):
        result,terminal,_,child=self.run_monitor(code=-9,forced=True)
        self.assertEqual(result,1)
        self.assertEqual(terminal.kwargs['reason'],'forced_kill')
        child.kill.assert_called_once()

    def test_finite_success_is_not_unsolicited_continuous_exit(self):
        result,terminal,_,_=self.run_monitor(requested=False,count=10)
        self.assertEqual(result,0)
        self.assertEqual(terminal.kwargs['reason'],'finite_completed')

    def test_receipt_write_failure_does_not_change_terminal_verdict(self):
        for journal in (False,True):
            result,terminal,log,child=self.run_monitor(broken_receipt=True,journal=journal)
            self.assertEqual(result,int(journal))
            self.assertEqual(terminal.args,('fault' if journal else 'stopped',))
            self.assertIn(dict(event='supervisor_stop_record_error',reason='write_failed'),
                          [call.kwargs for call in log.call_args_list])
            child.terminate.assert_called_once()

    def test_logging_failure_does_not_prevent_cleanup(self):
        result,terminal,_,child=self.run_monitor(broken_log=True)
        self.assertEqual(result,0)
        self.assertEqual(terminal.args,('stopped',))
        child.terminate.assert_called_once()


if __name__=='__main__':
    unittest.main()

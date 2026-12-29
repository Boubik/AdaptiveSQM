"""Reserved monitor lifecycle using a fake child and disposable state."""
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import Mock,patch

import adaptive_sqm as sqm
import supervise


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.args=SimpleNamespace(state_dir=str(self.state))
        self.now=0.
        self.stop=False
        self.child=Mock(pid=101,returncode=None)
        self.child.poll.side_effect=lambda:self.child.returncode
        self.child.wait.side_effect=lambda **kw:self.child.returncode
        self.child.terminate.side_effect=lambda:setattr(self.child,'returncode',0)
        self.child.kill.side_effect=lambda:setattr(self.child,'returncode',-9)
        self.status=Mock()

    def advance(self,seconds):
        self.now+=seconds

    def run_monitor(self,sleep=None,count=32):
        with patch.object(supervise,'spawn_isolated_child',return_value=self.child) as launch:
            result=supervise.run_isolated_child(self.args,'a'*64,count,Mock(),self.status,
                lambda:self.stop,clock=lambda:self.now,sleep=sleep or self.advance)
            launch.assert_called_once()
        return result

    def test_clean_budget_exit_selects_session_and_never_restarts(self):
        def sleep(seconds):
            self.advance(seconds)
            self.child.returncode=0
        self.assertEqual(self.run_monitor(sleep),0)
        first=self.status.call_args_list[0]
        self.assertEqual(first.args,('running',))
        self.assertEqual(first.kwargs['runtime'],'isolated')
        self.assertEqual(first.kwargs['worker_pid'],101)
        self.assertEqual(len(first.kwargs['runtime_session']),64)
        self.assertEqual(self.status.call_args.args,('stopped',))
        self.child.terminate.assert_not_called()

    def test_healthy_status_refresh_and_stalled_watchdog(self):
        times=[]
        self.status.side_effect=lambda phase,**kw: times.append(self.now) if phase=='running' else None
        with patch.object(supervise,'isolated_heartbeat',side_effect=lambda *a:min(self.now,46)):
            self.assertEqual(self.run_monitor(),1)
        self.assertEqual(times,[0,20,40,60,70])
        self.assertLess(self.now,77)

    def test_stable_heartbeat_does_not_accelerate_status(self):
        times=[]
        self.status.side_effect=lambda phase,**kw: times.append(self.now) if phase=='running' else None
        def tick(seconds):
            self.advance(seconds)
            if self.now>=91:
                self.child.returncode=0
        with patch.object(supervise,'isolated_heartbeat',side_effect=lambda *a:int(self.now//15)*15):
            self.assertEqual(self.run_monitor(tick),0)
        self.assertEqual(times,list(range(0,91,20)))

    def test_quarter_hour_status_requires_continuous_progress(self):
        times=[]
        self.status.side_effect=lambda phase,**kw:times.append(self.now) if phase=='running' else None
        def stamp(*args):
            return 3800 if 3800<=self.now<3820 else self.now
        def tick(seconds):
            self.advance(seconds)
            self.stop=self.now>=3900
        with patch.object(supervise,'isolated_heartbeat',side_effect=stamp):
            self.assertEqual(self.run_monitor(tick,count=None),0)
        gaps=[b-a for a,b in zip(times,times[1:])]
        self.assertEqual(max(gaps),26)
        self.assertIn(26,[b-a for a,b in zip(times,times[1:]) if 1800<=a<2100])
        self.assertTrue(all(b-a<=25 for a,b in zip(times,times[1:]) if b<1800))
        self.assertTrue(all(b-a<=20 for a,b in zip(times,times[1:]) if a>=3816))
        self.assertTrue(all(b-a<=24 for a,b in zip(times,times[1:]) if b<900))
        self.assertEqual(gaps[-3:],[20,20,20])

    def test_long_healthy_status_resets_after_stalled_progress(self):
        times=[]
        self.status.side_effect=lambda phase,**kw:times.append(self.now) if phase=='running' else None
        def stamp(*args):
            return 585 if 585<=self.now<605 else self.now
        def tick(seconds):
            self.advance(seconds)
            self.stop=self.now>=700
        with patch.object(supervise,'isolated_heartbeat',side_effect=stamp):
            self.assertEqual(self.run_monitor(tick,count=None),0)
        gaps=[b-a for a,b in zip(times,times[1:])]
        self.assertEqual(max(gaps),24)
        self.assertEqual(gaps[-3:],[20,20,20])

    def test_continuous_status_requires_progress_and_resets_on_stall(self):
        times=[]
        self.status.side_effect=lambda phase,**kw:times.append(self.now) if phase=='running' else None
        def stamp(*args):
            return 150 if 150<=self.now<170 else self.now
        with patch.object(supervise,'isolated_heartbeat',side_effect=stamp):
            def tick(seconds):
                self.advance(seconds)
                self.stop=self.now>=210
            self.assertEqual(self.run_monitor(tick,count=None),0)
        self.assertEqual(times,[0,20,40,60,80,100,122,144,166,186,206])

    def test_user_stop_waits_for_child(self):
        def sleep(seconds):
            self.advance(seconds)
            self.stop=True
        self.assertEqual(self.run_monitor(sleep),0)
        self.child.terminate.assert_called_once()
        self.child.wait.assert_called_once_with(timeout=30)

    def test_watchdog_fault_with_no_matching_heartbeat(self):
        self.assertEqual(self.run_monitor(),1)
        self.assertGreater(self.now,30)
        self.child.terminate.assert_called_once()
        self.child.wait.assert_called_once_with(timeout=20)
        self.assertEqual(self.status.call_args.args,('fault',))

    def test_success_exit_with_journal_is_fault_and_preserves_journal(self):
        path=self.state/'recovery.json'
        def sleep(seconds):
            self.advance(seconds)
            path.write_bytes(b'pending')
            self.child.returncode=0
        self.assertEqual(self.run_monitor(sleep),1)
        self.assertEqual(path.read_bytes(),b'pending')

    def test_existing_recovery_blocks_spawn(self):
        (self.state/'recovery.json').touch()
        with patch.object(supervise,'spawn_isolated_child') as spawn:
            with self.assertRaises(ValueError):
                supervise.run_isolated_child(self.args,'a'*64,32,Mock(),self.status,lambda:False)
            spawn.assert_not_called()

    def test_explicit_continuous_boot_review_launch_never_removes_journal_itself(self):
        journal=self.state/'recovery.json'
        journal.write_bytes(b'old receipt')
        def sleep(seconds):
            self.advance(seconds)
            self.child.returncode=2
        with patch.object(supervise,'spawn_isolated_child',return_value=self.child) as launch:
            result=supervise.run_isolated_child(self.args,'a'*64,None,Mock(),self.status,
                lambda:self.stop,clock=lambda:self.now,sleep=sleep,allow_boot_review=True)
            launch.assert_called_once()
        self.assertEqual(result,1)
        self.assertEqual(journal.read_bytes(),b'old receipt')
        self.assertEqual(self.status.call_args.args,('fault',))

    def test_finite_run_cannot_opt_into_boot_review(self):
        (self.state/'recovery.json').touch()
        with patch.object(supervise,'spawn_isolated_child') as spawn:
            with self.assertRaises(ValueError):
                supervise.run_isolated_child(self.args,'a'*64,32,Mock(),self.status,
                    lambda:False,allow_boot_review=True)
            spawn.assert_not_called()

    def test_heartbeat_unchanged_or_replaced_during_validation(self):
        path=self.state/'heartbeat'
        session='a'*64
        row=dict(schema=1,session=session,broker_pid=101)
        sqm.atomic_json(path,row)
        stamp=supervise.isolated_heartbeat(self.state,session,101)
        with patch.object(sqm,'bounded_private_json') as read:
            self.assertIsNone(supervise.isolated_heartbeat(self.state,session,101,stamp))
            read.assert_not_called()
            def replace(*args):
                sqm.atomic_json(path,dict(row,broker_pid=102))
                return row
            read.side_effect=replace
            self.assertIsNone(supervise.isolated_heartbeat(self.state,session,101,stamp-1))
            read.assert_called_once()
        self.assertIsNone(supervise.isolated_heartbeat(self.state,session,101))

    def test_heartbeat_requires_exact_private_session_and_pid(self):
        path=self.state/'heartbeat'
        session='a'*64
        sqm.atomic_json(path,dict(schema=1,session=session,broker_pid=101))
        self.assertIsNotNone(supervise.isolated_heartbeat(self.state,session,101))
        self.assertIsNone(supervise.isolated_heartbeat(self.state,'b'*64,101))
        self.assertIsNone(supervise.isolated_heartbeat(self.state,session,102))
        path.chmod(0o644)
        self.assertIsNone(supervise.isolated_heartbeat(self.state,session,101))

    def test_unresponsive_stop_forces_kill_and_reports_fault(self):
        self.child.terminate.side_effect=None
        def wait(timeout):
            if timeout==30:
                raise subprocess.TimeoutExpired('fixture',timeout)
            return self.child.returncode
        self.child.wait.side_effect=wait
        def sleep(seconds):
            self.advance(seconds)
            self.stop=True
        self.assertEqual(self.run_monitor(sleep),1)
        self.child.kill.assert_called_once()
        self.assertEqual(self.status.call_args.args,('fault',))


    def test_continuous_monitor_has_no_daily_deadline_with_progress(self):
        # Accelerated monotonic clock; every observation has a fresh heartbeat.
        def sleep(seconds):
            self.now+=10.
            if self.now>3*86400+60:
                self.stop=True
        with patch.object(supervise,'isolated_heartbeat',side_effect=lambda *a:int(self.now*1e9)):
            self.assertEqual(self.run_monitor(sleep,count=None),0)
        self.assertGreater(self.now,3*86400+60)
        self.child.terminate.assert_called_once()
        self.assertEqual(self.status.call_args.args,('stopped',))

    def test_stable_progress_keeps_quarter_second_stop_polling(self):
        def step(seconds):
            self.assertEqual(seconds,.25)
            self.advance(seconds)
            self.stop=self.now>=10.25
        with patch.object(supervise,'isolated_heartbeat',side_effect=lambda *a:int(self.now*1e9)) as read:
            self.assertEqual(self.run_monitor(step,count=None),0)
            self.assertEqual(read.call_count,11)
        self.assertEqual(self.now,10.25)

    def test_continuous_watchdog_still_faults_on_no_progress(self):
        self.assertEqual(self.run_monitor(count=None),1)
        self.assertGreater(self.now,30.)
        self.child.terminate.assert_called_once()

    def test_continuous_unsolicited_success_exit_is_fault(self):
        def sleep(seconds):
            self.advance(seconds)
            self.child.returncode=0
        self.assertEqual(self.run_monitor(sleep,count=None),1)
        self.assertEqual(self.status.call_args.args,('fault',))

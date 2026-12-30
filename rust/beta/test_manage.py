"""Run only from beta.sh selftest using the verified kit and temporary roots."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


def idle():
    pass


if __name__ == '__main__':
    kit, second = map(Path, sys.argv[1:])
    sys.path[:0] = [str(kit), str(Path(__file__).resolve().parent)]
    import manage
    import test_switch
    import switch as s
    import lab

    class Updates(unittest.TestCase):
        def setUp(self):
            self.fixture = test_switch.Tests('test_roundtrip')
            self.addCleanup(self.fixture.doCleanups)
            self.fixture.setUp()
            self.root = self.fixture.root
            self.manager = manage.Manager(s, second, self.root)
            if self._testMethodName != 'test_active_fast_policy':
                self.fixture.apply()

        def apply(self, proof=idle):
            self.manager.change('apply',idle,proof)

        def rollback(self):
            self.manager.change('rollback',idle,None)
            s.match(self.root,self.fixture.initial)
            self.assertEqual(self.manager.status()['installed'],s.RC40)

        def test_update_and_return(self):
            self.assertEqual(lab.verify_hashes(second)['revision'],manage.REV)
            self.assertEqual(self.manager.status()['installed'],s.REV)
            self.apply()
            self.assertEqual(self.manager.status()['installed'],manage.REV)
            self.assertFalse(s.u.plan(self.root,second))
            self.apply(self.fail)
            self.rollback()
            self.rollback()

        def test_live_and_pending_refused(self):
            for name in ('var/run/adaptive_sqm.pid',s.MARKER,s.STATE+'/recovery.json'):
                path = self.root/name
                path.write_bytes(b'42')
                for action in ('apply','rollback'):
                    with self.assertRaises((ValueError,RuntimeError)):
                        self.manager.change(action,idle,self.fail)
                path.unlink()
                self.assertEqual(self.manager.status()['installed'],s.REV)

        def test_drift(self):
            (self.root/s.WORKER).write_bytes(b'drift')
            for action in ('apply','rollback'):
                with self.assertRaises(ValueError):
                    self.manager.change(action,idle,self.fail)

        def test_failed_proof(self):
            with self.assertRaises(TimeoutError):
                self.apply(lambda: (_ for _ in ()).throw(TimeoutError()))
            self.assertEqual(self.manager.status()['installed'],s.REV)

        def test_io_failure_reverts(self):
            self.fixture.interrupt(OSError,self.apply)
            self.assertEqual(self.manager.status()['installed'],s.REV)
            self.rollback()

        def test_crash_recovery(self):
            self.fixture.interrupt(test_switch.PowerLoss,self.apply)
            with self.assertRaises(ValueError):
                self.manager.status()
            self.rollback()

        def test_crash_during_return(self):
            self.apply()
            self.fixture.interrupt(test_switch.PowerLoss,self.rollback)
            self.rollback()

        def test_active_fast_policy(self):
            def exercise():
                if s.u.existing(self.root/s.LIGHT) and b'fake' in (self.root/s.LIGHT).read_bytes():
                    self.apply(self.fail)
                    return
                policy = s.u.existing(self.root/s.LIGHT)
                self.apply()
                self.assertEqual(s.u.existing(self.root/s.LIGHT),policy)
                self.rollback()
            with patch.object(self.fixture,'rollback',exercise):
                self.fixture.test_new_native_policy()

    suite = unittest.defaultTestLoader.loadTestsFromModule(test_switch)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(Updates))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())

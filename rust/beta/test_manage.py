"""Run only from beta.sh selftest using the verified kit and temporary roots."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


def idle():
    pass


if __name__ == '__main__':
    kit, second, previous = map(Path, sys.argv[1:])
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
            self.manager = manage.Manager(s, second, previous, self.root)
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

        def web(self):
            for key, value in self.manager.original_ui.items():
                s.u.save(self.root/key,value)

        def test_web_roundtrip_and_previous_upgrade(self):
            self.web()
            self.assertEqual(self.manager.status()['web'],'RC40')
            _,_,now,_,_,prior,_ = self.manager.inspect()
            for k,v in prior.items():
                if now[k]!=v:
                    s.u.save(self.root/k,v)
            self.assertEqual(self.manager.status()['installed'],manage.PREVIOUS_REV)
            self.apply()
            self.assertEqual(self.manager.status()['web'],'Beta 2')
            s.match(self.root,self.manager.web)
            self.assertFalse(s.u.plan(self.root,second,True))
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_web_interrupted_after_view(self):
            self.web()
            save=s.u.save
            def cut(path,value):
                save(path,value)
                if path.name=='index.volt':
                    raise test_switch.PowerLoss()
            with patch.object(s.u,'save',cut), self.assertRaises(test_switch.PowerLoss):
                self.apply()
            with self.assertRaises(ValueError):
                self.manager.status()
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_web_refuse_foreign_files(self):
            self.web()
            key=next(k for k in self.manager.web if k.endswith('/index.volt'))
            for name in (s.u.UI_MANIFEST,key,s.u.UI_ACTIVATION):
                path=self.root/name
                s.u.save(path,(b'foreign',0o600))
                with self.assertRaises(ValueError):
                    self.apply(self.fail)
                self.assertEqual(path.read_bytes(),b'foreign')
                path.unlink()
                if name in self.manager.original_ui:
                    s.u.save(path,self.manager.original_ui[name])
            (self.root/key).unlink()
            (self.root/key).symlink_to(self.root/s.u.RC)
            with self.assertRaises((ValueError,OSError)):
                self.apply(self.fail)

        def test_web_error_reverts_both(self):
            self.web()
            save=s.u.save
            def interrupt(path,value):
                save(path,value)
                if path==self.root/s.u.UI_MANIFEST and value==self.manager.web[s.u.UI_MANIFEST]:
                    raise OSError()
            with patch.object(s.u,'save',interrupt), self.assertRaises(OSError):
                self.apply()
            self.assertEqual(self.manager.status()['installed'],s.REV)
            s.match(self.root,self.manager.original_ui)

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

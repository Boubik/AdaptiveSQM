"""Exercise the actual exported cores under a temporary root, without a service."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import switch as s
import upgrade as u

RC = b'# unchanged\nadaptive_sqm_enable="YES"\nadaptive_sqm_active="YES"\nadaptive_sqm_runtime="isolated"\nadaptive_sqm_max_up="41"\nadaptive_sqm_profile="balanced"\n'


class PowerLoss(BaseException):
    pass


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.initial=s.cores()[0]
        self.initial.update({u.RC:(RC,0o644),u.INSTALL_METADATA:(s.encode(dict(
            version=s.OLD_VERSION,source_commit=s.RC40)),0o600),
            s.LIGHT:(b'{"version":"1.21.0-rc40","mode":"fast"}',0o600)})
        for name in (*s.PINS,s.STATE+'/learned-rates.json',s.STATE+'/history.jsonl'):
            self.initial[name]=(b'fixture',0o600)
        for directory in u.install_guard.DIRECTORIES:
            (self.root/directory.lstrip('/')).mkdir(parents=True,exist_ok=True)
        (self.root/s.STATE).chmod(0o700)
        (self.root/'var/run').mkdir()
        for name,value in self.initial.items():
            if value:
                u.save(self.root/name,value)

    def apply(self):
        s.migrate(self.root,lambda:None,lambda:None)

    def rollback(self):
        s.restore(self.root,s.read_backup(self.root),lambda:None)
        s.match(self.root,self.initial)
        self.assertFalse((self.root/s.MARKER).exists())

    def test_roundtrip(self):
        self.apply()
        self.assertFalse(u.plan(self.root,s.BETA))
        s.entry.pinned_sources(self.root/u.BASE,os.geteuid())
        self.assertEqual((self.root/u.RC).read_bytes(),RC.replace(b'enable="YES"',b'enable="NO"'))
        self.assertEqual(u.metadata_version(self.root),u.sqm.VERSION)
        self.rollback()
        self.apply()
        self.rollback()

    def test_preserve_disabled_and_absent_policy(self):
        (self.root/s.LIGHT).unlink()
        self.initial[s.LIGHT]=None
        self.initial[u.RC]=(RC.replace(b'enable="YES"',b'enable="NO"'),0o644)
        u.save(self.root/u.RC,self.initial[u.RC])
        self.apply()
        self.rollback()

    def test_drift(self):
        self.apply()
        (self.root/s.WORKER).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.rollback()
        self.assertEqual(u.metadata_version(self.root),u.sqm.VERSION)

    def test_refuse_pending(self):
        for name in ['recovery.json','broker-pending.json','upgrade-pending.json','install-resume.json']:
            path=self.root/s.STATE/name
            path.write_bytes(b'{}')
            with self.assertRaises((ValueError,RuntimeError)):
                self.apply()
            path.unlink()
        s.match(self.root,self.initial)

    def test_corrupt_backup(self):
        self.apply()
        (self.root/s.BACKUP).write_bytes(b'{}')
        with self.assertRaises(KeyError):
            self.rollback()
        self.assertTrue((self.root/s.WORKER).exists())

    def test_wrong_version(self):
        (self.root/u.INSTALL_METADATA).write_bytes(b'{"version":"1.21.0-rc39"}')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse((self.root/s.BACKUP).exists())

    def test_old_core_modified(self):
        (self.root/u.BASE/'management.py').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse((self.root/s.BACKUP).exists())

    def test_pid(self):
        (self.root/'var/run/adaptive_sqm.pid').write_bytes(b'42')
        with self.assertRaises(ValueError):
            self.apply()

    def interrupt(self,error,operation):
        save=u.save
        calls=[]
        def interrupted(path,value):
            save(path,value)
            calls.append(path)
            if len(calls)==6:
                raise error()
        with patch.object(u,'save',interrupted),self.assertRaises(error):
            operation()

    def test_failure_after_replace(self):
        self.interrupt(OSError,self.apply)
        s.match(self.root,self.initial)
        self.assertFalse((self.root/s.MARKER).exists())

    def test_power_loss(self):
        self.interrupt(PowerLoss,self.apply)
        self.assertTrue((self.root/s.MARKER).exists())
        self.rollback()

    def test_power_loss_during_return(self):
        self.apply()
        self.interrupt(PowerLoss,self.rollback)
        self.assertTrue((self.root/s.MARKER).exists())
        self.rollback()

    def test_pins(self):
        self.apply()
        (self.root/s.PINS[0]).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.rollback()

    def test_new_native_policy(self):
        import uuid
        import native_light
        pairs=[dict(direction=d,logical_interface='wan',rule_uuid=str(uuid.uuid4()),
                    queue_uuid=str(uuid.uuid4()),pipe_uuid=str(uuid.uuid4())) for d in u.sqm.NAMES]
        binding=dict(schema=1,pairs=pairs)
        self.initial[s.PINS[0]]=(s.encode(binding),0o600)
        u.save(self.root/s.PINS[0],self.initial[s.PINS[0]])
        self.apply()
        def asset(name):
            return (s.BETA/'contrib/experimental'/('native_'+name+'_api.c')).read_bytes()
        new=dict(schema=1,version=u.sqm.VERSION,mode='fast',binding=u.sqm.binding_token(binding),
                 source=native_light.digest(asset('counter')),
                 route=native_light.digest(b'\n'.join(map(asset,('route','address','echo')))),
                 rules=native_light.shaper_digest(tuple(map(asset,('rule','topology','fq')))))
        u.save(self.root/s.LIGHT,(s.encode(dict(new,source='fake')),0o600))
        with self.assertRaises(ValueError):
            self.rollback()
        u.save(self.root/s.LIGHT,(s.encode(new),0o600))
        self.rollback()

    def test_settings_drift(self):
        self.apply()
        (self.root/u.RC).write_bytes(RC.replace(b'balanced',b'throughput'))
        with self.assertRaises(ValueError):
            self.rollback()

    def test_symlink(self):
        (self.root/s.BACKUP).symlink_to(self.root/u.RC)
        with self.assertRaises((ValueError,OSError)):
            self.apply()
        s.match(self.root,self.initial)

    def test_legacy_rejected(self):
        (self.root/u.RC).write_bytes(RC.replace(b'isolated',b'legacy'))
        with self.assertRaises(ValueError):
            self.apply()

    def test_failed_proof(self):
        def changed():
            raise ValueError('native mismatch')
        with self.assertRaises(ValueError):
            s.migrate(self.root,lambda:None,changed)
        s.match(self.root,self.initial)
        self.assertFalse((self.root/s.BACKUP).exists())

    def test_locked(self):
        locks=[self.root/s.STATE/x for x in ('installer.lock','management.lock','supervisor.lock')]
        locks.append(self.root/'var/run/adaptive_sqm_trial.lock')
        with s.native_backend.lease(locks) as lease:
            with self.assertRaises(BlockingIOError),s.native_backend.lease(locks):
                self.fail('second writer')
            s.migrate(self.root,lease,lambda:None)
        self.rollback()


if __name__=='__main__':
    unittest.main(verbosity=2)

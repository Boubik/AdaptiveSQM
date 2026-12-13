import os
from pathlib import Path
import pwd
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_isolation as isolation


class IsolationTests(unittest.TestCase):
    def test_supervisor_children_do_not_inherit_python_or_loader_environment(self):
        import supervise
        with patch.dict(os.environ,{'PYTHONPATH':'/tmp/untrusted','PYTHONHOME':'/tmp/untrusted',
                                   'LD_PRELOAD':'/tmp/untrusted','HOME':'/tmp/untrusted',
                                   'ADAPTIVE_SQM_HEARTBEAT':'/tmp/untrusted'},clear=True):
            env=supervise.child_environment(123,Path('/var/db/adaptive_sqm/heartbeat'))
            self.assertEqual(set(env),{'PATH','LC_ALL','ADAPTIVE_SQM_SUPERVISED','ADAPTIVE_SQM_HEARTBEAT'})
            self.assertEqual(env['ADAPTIVE_SQM_SUPERVISED'],'123')
            self.assertEqual(env['ADAPTIVE_SQM_HEARTBEAT'],'/var/db/adaptive_sqm/heartbeat')
            self.assertEqual(set(supervise.child_environment()),{'PATH','LC_ALL'})

    def test_child_code_compiles(self):
        compile(isolation.CHILD,'<isolation-fixture>','exec')

    def test_reject_root_and_invalid_identity(self):
        with patch.object(isolation.os,'geteuid',return_value=0):
            for uid,gid in ((0,1),(1,0),(-1,1),(1,-1),(True,1)):
                with self.assertRaises(ValueError):
                    isolation.probe(uid,gid)
        with patch.object(isolation.os,'geteuid',return_value=1000):
            with self.assertRaises(ValueError):
                isolation.probe(65534,65534)

    @unittest.skipUnless(os.geteuid()==0 and hasattr(os,'getresuid') and hasattr(os,'getresgid'),
                         'requires disposable root Unix test environment')
    def test_actual_privilege_drop_in_disposable_fixture(self):
        user=pwd.getpwnam('nobody')
        result=isolation.probe(user.pw_uid,user.pw_gid)
        self.assertTrue(result['ok'],result)
        self.assertTrue(all(result['checks'].values()))

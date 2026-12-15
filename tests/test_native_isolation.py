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


    def test_fixture_report_is_bounded_by_absolute_deadline(self):
        from unittest.mock import Mock
        sock=Mock()
        sock.recv.side_effect=(b'{',b'"x"',b':true}')
        with self.assertRaises(TimeoutError):
            isolation.read_fixture_report(sock,clock=Mock(side_effect=(0.,.1,2.,3.)))
        self.assertEqual(sock.recv.call_count,2)
        self.assertEqual([c.args[0] for c in sock.settimeout.call_args_list],[2.9,1.])

    def test_fixture_report_rejects_ambiguous_json_and_oversize(self):
        from unittest.mock import Mock
        for payload in (b'{"x":true,"x":false}',b'{"x":NaN}',b'{"x":1e999}',b'x'*2049):
            sock=Mock()
            sock.recv.side_effect=(payload,b'')
            with self.assertRaises(ValueError):
                isolation.read_fixture_report(sock,clock=lambda:0.)
        sock=Mock()
        sock.recv.side_effect=(b'{"x":',b'true}',b'')
        self.assertEqual(isolation.read_fixture_report(sock,clock=lambda:0.),{'x':True})


    def test_direct_script_launch_without_repository_import_path(self):
        import subprocess
        import tempfile
        root=Path(__file__).resolve().parents[1]
        # unittest discovery makes the project root importable. The real
        # acceptance runner invokes a separate script with a clean env.
        with tempfile.TemporaryDirectory() as cwd:
            for working in (cwd,str(root)):
                p=subprocess.run([sys.executable,'-E','-s','-B',
                    str(root/'scripts/native_isolation.py'),'--help'],
                    cwd=working,env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},
                    capture_output=True,timeout=10,close_fds=True)
                self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'))
                self.assertIn(b'--fixture-user',p.stdout)
                self.assertEqual(p.stderr,b'')

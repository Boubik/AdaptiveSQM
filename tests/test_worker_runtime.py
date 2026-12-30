from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import worker_runtime as runtime

RATES=[120000,25000]
FLOORS=[35000,6000]
CAPS=[180000,35000]


class WorkerRuntimeTests(unittest.TestCase):
    def test_silent_launch_times_out_and_is_reaped(self):
        import subprocess
        import signal
        children=[]
        def silent(sock,*args,**kwargs):
            proc=subprocess.Popen([sys.executable,'-I','-S','-c','import time; time.sleep(20)'],
                                  stdin=sock,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            children.append(proc)
            return proc
        with patch.object(runtime.platform,'system',return_value='FreeBSD'), patch.object(runtime,'start',silent):
            with self.assertRaises(runtime.WorkerLaunchUnavailable) as failure:
                with runtime.session(1,1,10,RATES,FLOORS,CAPS):
                    self.fail('Silent worker admitted')
        self.assertEqual(failure.exception.reason,'worker_launch_timeout')
        self.assertEqual([p.returncode for p in children],[-signal.SIGKILL])

    def test_custom_settings_copied_and_validated(self):
        result=runtime.settings(RATES,FLOORS,CAPS,(10,15,30))
        self.assertEqual(result,[RATES,FLOORS,CAPS,[10,15,30]])
        result[0][0]=1
        self.assertEqual(RATES[0],120000)

    def test_invalid_trusted_settings(self):
        for rates,floors,caps,thresholds in (
            ([True,25000],FLOORS,CAPS,(10,15,30)),
            ([200000,25000],FLOORS,CAPS,(10,15,30)),
            (RATES,FLOORS,CAPS,(30,15,10)),
            (RATES,FLOORS,CAPS,(10,15,float('inf')))):
            with self.subTest(thresholds=thresholds),self.assertRaises(ValueError):
                runtime.settings(rates,floors,caps,thresholds)

    def test_launch_rejects_root_identity_and_unbounded_session(self):
        with patch.object(runtime.os,'geteuid',return_value=0), \
                patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime.subprocess,'Popen') as popen:
            for uid,gid,count,capsicum in ((0,1,1,True),(1,0,1,True),
                    (1,1,0,True),(1,1,3601,True),(1,1,1,False)):
                with self.assertRaises(ValueError):
                    runtime.start(None,uid,gid,count,capsicum,RATES,FLOORS,CAPS)
            popen.assert_not_called()

    def test_native_session_refuses_non_freebsd(self):
        with patch.object(runtime.platform,'system',return_value='Linux'), \
                patch.object(runtime.socket,'socketpair') as pair:
            with self.assertRaises(ValueError):
                with runtime.session(1,1,10,RATES,FLOORS,CAPS):
                    pass
            pair.assert_not_called()

    def test_launch_diagnostics_mode_is_strict_and_explicit(self):
        from unittest.mock import Mock
        with patch.object(runtime.os,'geteuid',return_value=0), \
                patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime,'child_source',return_value='fixture'), \
                patch.object(runtime.subprocess,'Popen') as popen:
            child=Mock()
            child.fileno.return_value=8
            with self.assertRaises(ValueError):
                runtime.start(child,1,1,30,True,RATES,FLOORS,CAPS,diagnostic_history=1)
            popen.assert_not_called()
            runtime.start(child,1,1,30,True,RATES,FLOORS,CAPS,diagnostic_history=False)
            self.assertEqual(popen.call_args.args[0][-1],'0')
            runtime.start(child,1,1,30,True,RATES,FLOORS,CAPS)
            self.assertEqual(popen.call_args.args[0][-1],'1')

    def test_fixed_child_source_compiles(self):
        compile(runtime.child_source(),'<worker>','exec')


    def test_cpu_ceiling_scales_with_bounded_worker_sample_budget(self):
        import ast
        import resource
        tree=ast.parse(runtime.BOOT)
        limits=next(node.iter for node in tree.body if isinstance(node,ast.For)
                    and isinstance(node.target,ast.Tuple))
        # Evaluate only the literal trusted bootstrap's arithmetic, no process
        # or actual resource changes in the test runner.
        entry=next(item.elts[1] for item in limits.elts
                   if isinstance(item.elts[0],ast.Attribute)
                   and item.elts[0].attr=='RLIMIT_CPU')
        code=compile(ast.Expression(entry),'<cpu-budget>','eval')
        for count,expected in ((1,6),(60,6),(61,7),(688,17),(3500,64),(3600,65)):
            self.assertEqual(eval(code,{'__builtins__':{}},{'count':count}),expected)


    def test_learned_hints_must_be_bounded_or_null(self):
        self.assertEqual(runtime.validate_learned([170000,None],FLOORS,CAPS),[170000,None])
        for value in ([True,None],[180001,None],[34999,None],[None,36000],[None],None):
            with self.assertRaises(ValueError):
                runtime.validate_learned(value,FLOORS,CAPS)

    def test_ready_frame_budget_and_final_receive_deadline(self):
        import socket
        import struct
        from unittest.mock import Mock
        a,b = socket.socketpair()
        with a,b:
            a.sendall(struct.pack('!H',97))
            with self.assertRaisesRegex(ValueError,'frame length'):
                runtime.ready(b,True)
        sock = Mock()
        data = b'{"schema":1,"ready":true,"capsicum":true}'
        sock.recv.side_effect = [struct.pack('!H',len(data)),data]
        with patch.object(runtime.broker_ipc.time,'monotonic',side_effect=[0,.1,.2,2.1]):
            with self.assertRaises(TimeoutError):
                runtime.ready(sock,True)

    def test_ready_frame_requires_exact_types_and_fields(self):
        import json
        from unittest.mock import Mock
        for row in (dict(schema=True,ready=True,capsicum=True),
                    dict(schema=1,ready=1,capsicum=True),
                    dict(schema=1,ready=True,capsicum=1),
                    dict(schema=1,ready=True,capsicum=True,unexpected=0),
                    dict(schema=1,ready=True,capsicum=False)):
            with patch.object(runtime.broker_ipc,'read_frame',return_value=json.dumps(row).encode()), \
                    self.assertRaises(ValueError):
                runtime.ready(Mock(),True)
        with patch.object(runtime.broker_ipc,'read_frame',
                return_value=b'{"schema":1,"ready":true,"capsicum":true}'):
            runtime.ready(Mock(),True)

    def test_child_frame_uses_one_absolute_deadline(self):
        import ast
        from unittest.mock import Mock
        source=ast.parse(runtime.BOOT)
        exact=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='exact')
        # Execute just the fixed trusted framing function, no child startup.
        sock=Mock()
        sock.recv.side_effect=[b'a',b'b']
        clock=Mock()
        clock.monotonic.side_effect=[1.,4.,5.]
        env={'s':sock,'time':clock}
        exec(compile(ast.Module(body=[exact],type_ignores=[]),'<fixture>','exec'),env)
        with self.assertRaises(TimeoutError):
            env['exact'](3,5.)
        self.assertEqual([c.args[0] for c in sock.settimeout.call_args_list],[4.,1.])
        self.assertEqual(sock.recv.call_count,2)


    def test_worker_enters_capability_mode_before_controller_source(self):
        source=runtime.child_source()
        self.assertLess(source.index('libc.cap_enter()'),source.index('class Controller:'))
        self.assertLess(source.index('s.getpeername()'),source.index('libc.cap_enter()'))
        self.assertEqual(source.count('libc.cap_enter()'),1)

    def test_invalid_ipc_descriptor_refused_before_launch(self):
        from unittest.mock import Mock
        with patch.object(runtime.os,'geteuid',return_value=0), \
                patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime.subprocess,'Popen') as popen:
            for fd in (0,1,2,-1,True,2**31):
                child=Mock()
                child.fileno.return_value=fd
                with self.assertRaises(ValueError):
                    runtime.start(child,1,1,10,True,RATES,FLOORS,CAPS)
            popen.assert_not_called()

    def test_session_reaps_child_even_when_client_close_fails(self):
        from unittest.mock import MagicMock,Mock
        parent,child=MagicMock(),MagicMock()
        proc=Mock()
        proc.poll.return_value=None
        client=Mock(closed=False)
        client.close.side_effect=OSError('fixture')
        with patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime.socket,'socketpair',return_value=(parent,child)), \
                patch.object(runtime,'start',return_value=proc), \
                patch.object(runtime,'ready'), \
                patch.object(runtime.controller_client,'Client',return_value=client):
            with self.assertRaises(OSError):
                with runtime.session(1,1,10,RATES,FLOORS,CAPS):
                    pass
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=3)

    def test_session_reaps_child_before_best_effort_exit_log(self):
        from unittest.mock import MagicMock,Mock
        parent,child=MagicMock(),MagicMock()
        proc=Mock()
        proc.poll.side_effect=(None,-9,-9)
        client=Mock(closed=False)
        def log(*args,**kwargs):
            proc.wait.assert_called_once_with(timeout=3)
            raise OSError('fixture')
        with patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime.socket,'socketpair',return_value=(parent,child)), \
                patch.object(runtime,'start',return_value=proc), \
                patch.object(runtime,'ready'), \
                patch.object(runtime.controller_client,'Client',return_value=client), \
                patch('builtins.print',side_effect=log) as emit:
            with runtime.session(1,1,10,RATES,FLOORS,CAPS):
                pass
        proc.kill.assert_not_called()
        client.close.assert_called_once()
        emit.assert_called_once()

    def test_escaped_worker_alive_callback_never_polls_after_teardown(self):
        from unittest.mock import MagicMock,Mock
        for fail in (False,True):
            parent,child=MagicMock(),MagicMock()
            proc=Mock()
            proc.poll.return_value=None
            client=Mock(closed=False)
            with patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                    patch.object(runtime.socket,'socketpair',return_value=(parent,child)), \
                    patch.object(runtime,'start',return_value=proc), \
                    patch.object(runtime,'ready'), \
                    patch.object(runtime.controller_client,'Client',return_value=client):
                try:
                    with runtime.session(1,1,10,RATES,FLOORS,CAPS) as (_,alive):
                        alive()
                        if fail:
                            raise RuntimeError('fixture body')
                except RuntimeError:
                    self.assertTrue(fail)
                polls=proc.poll.call_count
                with self.assertRaisesRegex(ValueError,'Worker session retired'):
                    alive()
                self.assertEqual(proc.poll.call_count,polls)
                proc.kill.assert_called_once()
                proc.wait.assert_called_once_with(timeout=3)
                client.close.assert_called_once()

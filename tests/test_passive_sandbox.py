"""Offline capture IPC and sandbox launch checks; no live BPF or root actions."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,MagicMock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import passive_sandbox as sandbox


def row():
    return dict(schema=1,ok=True,reason='observed',accepted_headers=6,closed=False,
        sequence=1,watermark_age_seconds=.01,rtt=dict(schema=1,source='passive_tcp_handshake',
            samples=3,median_ms=10.,p90_ms=12.,saturated=False),
        recent_rtt=dict(samples=3,median_ms=10.,p90_ms=12.),
        freshness=dict(recent_samples=3,latest_age_seconds=.1,saturated=False))


class SandboxTests(unittest.TestCase):
    def test_bootstrap_compiles_and_requires_capability_mode(self):
        compile(sandbox.BOOT,'<capture-worker>','exec')
        self.assertLess(sandbox.BOOT.index('libc.cap_enter()'),sandbox.BOOT.index('verify(fd0)'))
        self.assertLess(sandbox.BOOT.index('verify(fd0)'),sandbox.BOOT.index('s.recv(1)'))

    def test_exact_aggregate_schema(self):
        self.assertNotIn('sequence',sandbox.aggregate(row(),1))
        for invalid in (dict(row(),schema=True),dict(row(),sequence=True),dict(row(),ok=1),
                        dict(row(),packet='private'),dict(row(),closed=True),
                        dict(row(),watermark_age_seconds=2),
                        dict(row(),rtt=dict(row()['rtt'],median_ms=float('nan'))),
                        dict(row(),freshness=dict(row()['freshness'],recent_samples=4)),
                        dict(row(),recent_rtt=dict(samples=2,median_ms=10.,p90_ms=12.)),
                        dict(row(),recent_rtt=dict(samples=3,median_ms=15.,p90_ms=12.))):
            with self.assertRaises(ValueError):
                sandbox.aggregate(invalid,1)

    def test_client_reaps_final_child_and_never_reuses_failed_epoch(self):
        for code in (0,2):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            proc.wait.return_value=code
            client=sandbox.Client(sock,proc,guard,1)
            with patch.object(sandbox.broker_ipc,'read_frame',return_value=json.dumps(row()).encode()):
                if code:
                    with self.assertRaises(ValueError):
                        client.collect()
                else:
                    self.assertEqual(client.collect()['accepted_headers'],6)
            self.assertTrue(client.closed)
            self.assertEqual(guard.call_count,2)
            sock.sendall.assert_called_once_with(b'R')
            with self.assertRaises(ValueError):
                client.collect()

    def test_retired_client_revokes_frame_reads_and_releases_access_references(self):
        for mode in ('explicit','complete','failure'):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            proc.wait.return_value=0
            client=sandbox.Client(sock,proc,guard,1)
            with patch.object(sandbox.broker_ipc,'read_frame',
                    return_value=json.dumps(row() if mode!='failure' else dict(row(),ok=False)).encode()) as read:
                if mode=='explicit':
                    client.retire()
                elif mode=='complete':
                    self.assertEqual(client.collect()['accepted_headers'],6)
                else:
                    with self.assertRaises(ValueError):
                        client.collect()
                self.assertTrue(client.closed)
                self.assertIsNone(client.sock)
                self.assertIsNone(client.proc)
                self.assertIsNone(client.guard)
                counts=(read.call_count,sock.sendall.call_count,proc.poll.call_count,guard.call_count)
                client.retire()
                with self.assertRaises(ValueError):
                    client.collect()
                with self.assertRaises(ValueError):
                    client._receive()
                self.assertEqual(counts,(read.call_count,sock.sendall.call_count,
                                         proc.poll.call_count,guard.call_count))
                self.assertEqual(client.sequence,int(mode=='complete'))

    def test_nonroot_or_wrong_platform_never_opens_descriptors(self):
        with patch.object(sandbox.platform,'system',return_value='Linux'), \
                patch.object(sandbox,'stage_sources') as stage:
            with self.assertRaises(ValueError):
                with sandbox.open_sandbox(None,None,'pppoe0',b'1234',lambda:None,1,1,1):
                    self.fail('unexpected')
            stage.assert_not_called()

    def test_fixture_user_requires_existing_nonlogin_uid_gid(self):
        for uid,gid,shell in ((0,1,'/usr/sbin/nologin'),(1,0,'/usr/sbin/nologin'),
                              (1,1,'/bin/sh')):
            with patch.object(sandbox.pwd,'getpwnam',return_value=SimpleNamespace(
                    pw_uid=uid,pw_gid=gid,pw_shell=shell)):
                with self.assertRaises(ValueError):
                    sandbox.fixture_identity('fixture')

    def test_launch_passes_only_three_descriptors_and_reaps_on_context_exit(self):
        reader=Mock()
        reader.acquire.side_effect=[(20,16384,4),(21,16384,4)]
        parent,child=MagicMock(),MagicMock()
        child.fileno.return_value=9
        proc=Mock()
        proc.poll.return_value=None
        with patch.object(sandbox.platform,'system',return_value='FreeBSD'), \
                patch.object(sandbox.os,'geteuid',return_value=0), \
                patch.object(sandbox,'stage_sources'), \
                patch.object(sandbox,'NativeReader',return_value=reader), \
                patch.object(sandbox.socket,'socketpair',return_value=(parent,child)), \
                patch.object(sandbox.subprocess,'Popen',return_value=proc) as popen, \
                patch.object(sandbox.os,'close') as close, \
                patch.object(sandbox.broker_ipc,'read_frame',
                    return_value=b'{"schema":1,"ready":true,"capsicum":true}'):
            with sandbox.open_sandbox(None,Path('/tmp/stage'),'pppoe0',b'1234',lambda:None,1,2,1) as client:
                self.assertEqual(client.datalink,'null')
                self.assertEqual([c.args[0] for c in close.call_args_list],[21,20])
        self.assertTrue(client.closed)
        with self.assertRaises(ValueError):
            client.collect()
        options=popen.call_args.kwargs
        self.assertEqual(options['pass_fds'],(9,20,21))
        self.assertEqual((options['user'],options['group'],options['extra_groups']),(1,2,[]))
        self.assertTrue(options['close_fds'])
        self.assertEqual(options['cwd'],'/')
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=3)

    def test_partial_open_closes_acquired_descriptor_without_spawning(self):
        reader=Mock()
        reader.acquire.side_effect=[(20,16384,4),ValueError('fixture')]
        with patch.object(sandbox.platform,'system',return_value='FreeBSD'), \
                patch.object(sandbox.os,'geteuid',return_value=0), \
                patch.object(sandbox,'stage_sources'), \
                patch.object(sandbox,'NativeReader',return_value=reader), \
                patch.object(sandbox.subprocess,'Popen') as popen, \
                patch.object(sandbox.os,'close') as close:
            with self.assertRaises(ValueError):
                with sandbox.open_sandbox(None,Path('/tmp/stage'),'pppoe0',b'1234',lambda:None,1,2,1):
                    self.fail('unexpected')
        popen.assert_not_called()
        close.assert_called_once_with(20)


    def test_recent_aggregate_fits_fixed_ipc_budget(self):
        data=row()
        data['sequence']=60
        data['accepted_headers']=128
        data['watermark_age_seconds']=.12345678901234567
        data['rtt'].update(samples=256,median_ms=1999.999,p90_ms=2000.)
        data['recent_rtt'].update(samples=256,median_ms=1999.999,p90_ms=2000.)
        data['freshness'].update(recent_samples=256,latest_age_seconds=.12345678901234567)
        sandbox.aggregate(data,60)
        self.assertLessEqual(len(json.dumps(data,separators=(',',':'),allow_nan=False).encode('ascii')),512)


    def test_sandbox_startup_reports_fixed_stage_without_leaking_exception(self):
        with patch.object(sandbox.platform,'system',return_value='FreeBSD'), \
                patch.object(sandbox.os,'geteuid',return_value=0), \
                patch.object(sandbox,'stage_sources',side_effect=OSError('/private/path')), \
                patch.object(sandbox,'NativeReader') as reader:
            with self.assertRaises(sandbox.SandboxOpenError) as caught:
                with sandbox.open_sandbox(None,Path('/tmp/stage'),'pppoe0',b'1234',lambda:None,1,2,1):
                    self.fail('unexpected')
            self.assertEqual(caught.exception.code,'sandbox_stage')
            self.assertNotIn('/private/path',str(caught.exception))
            reader.assert_not_called()

    def test_child_startup_exit_category_and_descriptor_cleanup(self):
        reader=Mock()
        reader.acquire.side_effect=[(20,16384,4),(21,16384,4)]
        parent,child=MagicMock(),MagicMock()
        child.fileno.return_value=9
        proc=Mock()
        proc.wait.return_value=46
        proc.poll.return_value=46
        with patch.object(sandbox.platform,'system',return_value='FreeBSD'), \
                patch.object(sandbox.os,'geteuid',return_value=0), \
                patch.object(sandbox,'stage_sources'), \
                patch.object(sandbox,'NativeReader',return_value=reader), \
                patch.object(sandbox.socket,'socketpair',return_value=(parent,child)), \
                patch.object(sandbox.subprocess,'Popen',return_value=proc), \
                patch.object(sandbox.os,'close') as close, \
                patch.object(sandbox.broker_ipc,'read_frame',side_effect=EOFError):
            with self.assertRaises(sandbox.SandboxOpenError) as caught:
                with sandbox.open_sandbox(None,Path('/tmp/stage'),'pppoe0',b'1234',lambda:None,1,2,1):
                    self.fail('unexpected')
            self.assertEqual(caught.exception.code,'sandbox_child_rights')
            self.assertEqual([c.args[0] for c in close.call_args_list],[21,20])
            proc.kill.assert_not_called()


    def test_fixed_fault_frame_never_becomes_success_or_exposes_raw_text(self):
        for code in ('bpf_drop','capture_merge','/private/path',['bad']):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            client=sandbox.Client(sock,proc,guard,2)
            frame=dict(schema=1,ok=False,sequence=1,failure_code=code)
            with patch.object(sandbox.broker_ipc,'read_frame',return_value=json.dumps(frame).encode()) as read:
                with self.assertRaises(sandbox.CaptureReadError) as caught:
                    client.collect()
                read.assert_called_once_with(sock,max_size=512)
            self.assertEqual(caught.exception.code,code if code in ('bpf_drop','capture_merge') else 'capture_internal')
            self.assertEqual(client.sequence,0)
            self.assertTrue(client.closed)
            self.assertEqual(guard.call_count,2)
            with self.assertRaises(ValueError):
                client.collect()
            sock.sendall.assert_called_once_with(b'R')

    def test_fault_frame_requires_exact_schema_sequence_and_boolean(self):
        for change in (dict(sequence=2),dict(ok=0),dict(schema=True),dict(private='hidden')):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            client=sandbox.Client(sock,proc,guard,2)
            frame=dict(schema=1,ok=False,sequence=1,failure_code='bpf_drop')
            frame.update(change)
            with patch.object(sandbox.broker_ipc,'read_frame',return_value=json.dumps(frame).encode()):
                with self.assertRaises(ValueError) as caught:
                    client.collect()
            self.assertNotIsInstance(caught.exception,sandbox.CaptureReadError)
            self.assertTrue(client.closed)


    def test_real_staged_imports_without_directory_listing_or_checkout_path(self):
        import os
        import pwd
        import subprocess
        import tempfile

        # Execute the exact child import phase in a fresh isolated interpreter.
        # Root test runners drop only the fixture child to nobody; ordinary
        # runners use an execute-only directory owned by the test user.
        with tempfile.TemporaryDirectory(prefix='asqm-import-fixture-',dir='/tmp') as tmp:
            stage=Path(tmp)
            options={}
            if os.geteuid()==0:
                account=pwd.getpwnam('nobody')
                options=dict(user=account.pw_uid,group=account.pw_gid,extra_groups=[])
                mode=0o711
            else:
                mode=0o111
            for name in sandbox.MODULES:
                source=sandbox.shadow.ROOT/'contrib/experimental'/(name+'.py')
                target=stage/(name+'.py')
                target.write_bytes(source.read_bytes())
                target.chmod(0o444)
            stage.chmod(mode)
            try:
                prefix="import os,sys\nstage=sys.argv[1]\n"
                check="""try:
    os.listdir(stage)
except PermissionError:
    pass
else:
    raise AssertionError('fixture directory is listable')
"""
                phase=sandbox.BOOT.split('phase=42\n',1)[1].split('local=bytes.fromhex(local)',1)[0]
                code=prefix+check+"original=list(sys.path)\n"+phase+"""
assert sys.path==original
assert NativeReader.__module__=='native_passive_reader'
assert Pair.__module__=='native_passive_reader'
assert CaptureReadError.__module__=='native_passive_reader'
"""
                result=subprocess.run([sys.executable,'-I','-S','-B','-c',code,str(stage)],
                    cwd='/',env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},
                    capture_output=True,timeout=15,**options)
                self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
            finally:
                stage.chmod(0o700)


    def test_event_client_counts_only_valid_ready_and_timeout_frames(self):
        sock,proc,guard=Mock(),Mock(),Mock()
        proc.poll.return_value=None
        proc.wait.return_value=0
        client=sandbox.Client(sock,proc,guard,2,event_wait_ms=500)
        with patch.object(sandbox.broker_ipc,'read_frame',side_effect=[
                b'{"schema":1,"sequence":1,"readable":true}',json.dumps(row()).encode(),
                b'{"schema":1,"sequence":2,"readable":false}',json.dumps(dict(row(),sequence=2)).encode()]):
            self.assertEqual(client.collect()['accepted_headers'],6)
            self.assertEqual(client.collect()['accepted_headers'],6)
        self.assertEqual((client.ready_wakes,client.timeout_wakes),(1,1))
        self.assertTrue(client.closed)
        self.assertEqual([c.args for c in sock.sendall.call_args_list],[(b'W',),(b'R',),(b'W',),(b'R',)])
        self.assertEqual(guard.call_count,4)

    def test_event_frame_rejects_missing_or_nonboolean_hint_and_default_rejects_extra(self):
        for wait,frame in ((500,row()),(500,dict(row(),readable=1)),
                           (0,dict(row(),readable=True))):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            client=sandbox.Client(sock,proc,guard,1,event_wait_ms=wait)
            with patch.object(sandbox.broker_ipc,'read_frame',return_value=json.dumps(frame).encode()):
                with self.assertRaises(ValueError):
                    client.collect()
            self.assertTrue(client.closed)
            self.assertEqual((client.ready_wakes,client.timeout_wakes),(0,0))

    def test_event_frame_fits_existing_budget_and_wait_follows_capability_checks(self):
        data=row()
        data.update(sequence=60,accepted_headers=128,watermark_age_seconds=.12345678901234567,
                    readable=False)
        data['rtt'].update(samples=256,median_ms=1999.999,p90_ms=2000.)
        data['recent_rtt'].update(samples=256,median_ms=1999.999,p90_ms=2000.)
        data['freshness'].update(recent_samples=256,latest_age_seconds=.12345678901234567)
        self.assertLessEqual(len(json.dumps(data,separators=(',',':')).encode('ascii')),512)
        self.assertLess(sandbox.BOOT.index('verify(fd0)'),sandbox.BOOT.index('pair.wait_readable'))
        self.assertLess(sandbox.BOOT.index('pair.wait_readable'),sandbox.BOOT.index('row=pair.collect()'))


    def test_wait_outside_vendor_boundary_and_drain_inside(self):
        from contextlib import contextmanager
        for fault in ('none','enter','exit'):
            held=[]
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            proc.wait.return_value=0
            client=sandbox.Client(sock,proc,guard,1,event_wait_ms=500)
            @contextmanager
            def boundary():
                if fault=='enter':
                    raise ValueError('changed vendor generation')
                held.append(True)
                try:
                    yield
                    if fault=='exit':
                        raise ValueError('changed vendor generation')
                finally:
                    held.pop()
            def send(command):
                self.assertEqual(bool(held),command==b'R')
            sock.sendall.side_effect=send
            def receive(*args,**kwargs):
                if held:
                    return json.dumps(row()).encode()
                return b'{"schema":1,"sequence":1,"readable":true}'
            guard.side_effect=lambda:self.assertTrue(held)
            with patch.object(sandbox.broker_ipc,'read_frame',side_effect=receive):
                if fault=='none':
                    self.assertEqual(client.collect(boundary=boundary)['accepted_headers'],6)
                else:
                    with self.assertRaises(ValueError):
                        client.collect(boundary=boundary)
            self.assertTrue(client.closed)
            self.assertFalse(held)
            self.assertEqual(client.sequence,int(fault=='none'))
            self.assertEqual(client.ready_wakes,int(fault=='none'))
            self.assertEqual([c.args[0] for c in sock.sendall.call_args_list],
                             [b'W'] if fault=='enter' else [b'W',b'R'])
            self.assertEqual(guard.call_count,0 if fault=='enter' else 2)

    def test_readiness_wrong_sequence_or_fault_never_authorizes_drain(self):
        from contextlib import nullcontext
        for hint in (dict(schema=1,sequence=2,readable=True),
                     dict(schema=True,sequence=1,readable=True),
                     dict(schema=1,sequence=True,readable=True),
                     dict(schema=1,sequence=1,ok=False,failure_code='capture_wait')):
            sock,proc,guard=Mock(),Mock(),Mock()
            proc.poll.return_value=None
            boundary=Mock(return_value=nullcontext())
            client=sandbox.Client(sock,proc,guard,1,event_wait_ms=250)
            with patch.object(sandbox.broker_ipc,'read_frame',return_value=json.dumps(hint).encode()):
                with self.assertRaises(ValueError):
                    client.collect(boundary=boundary)
            boundary.assert_not_called()
            guard.assert_not_called()
            sock.sendall.assert_called_once_with(b'W')
            self.assertTrue(client.closed)
            self.assertEqual(client.sequence,0)


    def test_event_timing_counts_only_completed_valid_cycles(self):
        sock,proc,guard=Mock(),Mock(),Mock()
        proc.poll.return_value=None
        proc.wait.return_value=0
        client=sandbox.Client(sock,proc,guard,1,event_wait_ms=500)
        with self.assertRaises(ValueError):
            client.event_timing()
        with patch.object(sandbox.broker_ipc,'read_frame',side_effect=[
                b'{"schema":1,"sequence":1,"readable":false}',json.dumps(row()).encode()]), \
                patch.object(sandbox.time,'monotonic',side_effect=[0.,.5,.51,.55]):
            client.collect()
        self.assertEqual(client.event_timing(),dict(
            readiness=dict(median_ms=500.,max_ms=500.),
            lease_acquire=dict(median_ms=10.,max_ms=10.),
            guarded_drain=dict(median_ms=40.,max_ms=40.)))

    def test_real_socketpair_wait_protocol_never_drains_before_parent_authorizes(self):
        import socket
        import struct
        import threading
        from contextlib import contextmanager
        events=[]
        errors=[]
        parent,child=socket.socketpair()
        pair=Mock()
        pair.closed=False
        pair.wait_readable.side_effect=lambda timeout:events.append('wait') or True
        def drain():
            events.append('drain')
            return row()
        pair.collect.side_effect=drain
        def send(data):
            payload=json.dumps(data).encode()
            child.sendall(struct.pack('!H',len(payload))+payload)
        def run():
            try:
                phase=sandbox.BOOT.split('try:\n    send(dict(schema=1,ready=True,capsicum=True))',1)[1]
                exec('try:\n    send(dict(schema=1,ready=True,capsicum=True))'+phase,
                     dict(send=send,s=child,count=1,event_wait_ms=500,pair=pair,
                          CaptureReadError=sandbox.CaptureReadError))
            except BaseException as exc:
                errors.append(exc)
        worker=threading.Thread(target=run,daemon=True)
        worker.start()
        try:
            self.assertTrue(json.loads(sandbox.broker_ipc.read_frame(parent))['ready'])
            proc=Mock()
            proc.poll.return_value=None
            proc.wait.return_value=0
            client=sandbox.Client(parent,proc,lambda:None,1,event_wait_ms=500)
            @contextmanager
            def boundary():
                self.assertEqual(events,['wait'])
                pair.collect.assert_not_called()
                yield
            self.assertEqual(client.collect(boundary=boundary)['accepted_headers'],6)
        finally:
            parent.close()
            worker.join(timeout=3)
            child.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(events,['wait','drain'])
        pair.close.assert_called_once()

import json
from pathlib import Path
import socket
import struct
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import broker_ipc as ipc
import broker_policy as policy

SESSION='a'*64
IDENTITY='b'*64
ROUTE='c'*64


def request(**changes):
    row=dict(schema=1,session=SESSION,sequence=1,operation='set_rate',
             direction='down',rate_kbit=195000)
    row.update(changes)
    return json.dumps(row).encode()


class Backend:
    """In-memory fixture only, never a native write or durable journal."""
    def __init__(self, fail=None):
        self.rates=(200000,40000)
        self.events=[]
        self.journal=None
        self.fail=fail

    def evidence(self):
        self.events.append('evidence')
        route='d'*64 if self.fail=='verify' and self.journal else ROUTE
        return policy.Evidence(IDENTITY,route,self.rates,10.,True)

    def prepare(self,intent):
        self.events.append('prepare')
        self.journal=intent
        if self.fail=='prepare':
            raise OSError('fixture failure')

    def write(self,intent):
        self.events.append('write')
        if self.journal != intent:
            raise AssertionError('write before journal')
        self.rates=intent.desired
        if self.fail=='write':
            raise OSError('fixture uncertain write')

    def complete(self,intent):
        self.events.append('complete')
        if self.fail=='complete':
            raise OSError('fixture completion failure')
        self.journal=None


class BrokerIPCTests(unittest.TestCase):
    def setUp(self):
        self.a,self.b=socket.socketpair()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def session(self,backend):
        p=policy.Policy(SESSION,IDENTITY,ROUTE,(200000,40000),
                        (40000,8000),(300000,60000),active=True,clock=lambda:10.)
        return ipc.Session(self.a,p,backend)

    def test_frame_roundtrip_and_partial_header(self):
        data=request()
        self.b.sendall(struct.pack('!H',len(data))[:1])
        self.b.sendall(struct.pack('!H',len(data))[1:]+data)
        self.assertEqual(ipc.read_frame(self.a),data)

    def test_oversize_rejected_without_payload(self):
        self.b.sendall(struct.pack('!H',policy.MAX_FRAME+1))
        with self.assertRaises(ValueError): ipc.read_frame(self.a)

    def test_truncated_frame_and_timeout(self):
        self.b.sendall(b'\x00\x05x')
        with self.assertRaises(TimeoutError): ipc.read_frame(self.a,timeout=.03)
        self.b.shutdown(socket.SHUT_WR)
        with self.assertRaises(EOFError): ipc.read_frame(self.a)

    def test_transaction_order_and_commit_reply(self):
        backend=Backend()
        s=self.session(backend)
        ipc.send_frame(self.b,request())
        intent=s.step()
        self.assertEqual(backend.events,['evidence','prepare','write','evidence','complete'])
        self.assertEqual(intent.desired,backend.rates)
        self.assertIsNone(backend.journal)
        self.assertEqual(json.loads(ipc.read_frame(self.b)),{'schema':1,'status':'committed'})

    def test_untrusted_request_has_no_backend_side_effects(self):
        backend=Backend()
        s=self.session(backend)
        ipc.send_frame(self.b,request(command='invalid'))
        with self.assertRaises(ValueError): s.step()
        self.assertEqual(backend.events,[])
        self.assertTrue(s.policy.closed)
        self.assertEqual(self.a.fileno(),-1)

    def test_backend_failures_preserve_uncertainty_and_close(self):
        for failure in ('prepare','write','verify','complete'):
            with self.subTest(failure=failure):
                a,b=socket.socketpair()
                with a,b:
                    backend=Backend(failure)
                    p=policy.Policy(SESSION,IDENTITY,ROUTE,(200000,40000),
                        (40000,8000),(300000,60000),active=True,clock=lambda:10.)
                    s=ipc.Session(a,p,backend)
                    ipc.send_frame(b,request())
                    with self.assertRaises((ValueError,OSError)): s.step()
                    self.assertTrue(p.closed)
                    self.assertIsNotNone(backend.journal)
                    if failure=='prepare':
                        self.assertNotIn('write',backend.events)
                    if failure in ('prepare','write','verify'):
                        self.assertNotIn('complete',backend.events)

    def test_slow_durable_prepare_blocks_stale_write_and_retains_receipt(self):
        backend=Backend()
        now=[10.]
        p=policy.Policy(SESSION,IDENTITY,ROUTE,(200000,40000),
                        (40000,8000),(300000,60000),active=True,clock=lambda:now[0])
        original_prepare=backend.prepare
        def delayed_prepare(intent):
            original_prepare(intent)
            now[0]=12.001
        backend.prepare=delayed_prepare
        with self.assertRaises(ValueError):
            ipc.execute(p,backend,request())
        self.assertTrue(p.closed)
        self.assertEqual(backend.events,['evidence','prepare'])
        self.assertEqual(backend.rates,(200000,40000))
        self.assertIsNotNone(backend.journal)
        with self.assertRaises(ValueError):
            ipc.execute(p,backend,request())
        self.assertEqual(backend.events,['evidence','prepare'])

    def test_disconnect_before_request_never_writes(self):
        backend=Backend()
        s=self.session(backend)
        self.b.close()
        with self.assertRaises(EOFError): s.step()
        self.assertTrue(s.policy.closed)
        self.assertEqual(backend.events,[])


    def test_final_liveness_callback_cannot_expire_or_revoke_authorization(self):
        for fault in ('clock','closed','pending'):
            with self.subTest(fault=fault):
                backend=Backend()
                now=[10.]
                p=policy.Policy(SESSION,IDENTITY,ROUTE,(200000,40000),
                    (40000,8000),(300000,60000),active=True,clock=lambda:now[0])
                def alive():
                    if backend.journal is None:
                        return
                    if fault=='clock':
                        now[0]+=2.001
                    elif fault=='closed':
                        p.close()
                    else:
                        p.pending=None
                with self.assertRaises(ValueError):
                    ipc.execute(p,backend,request(),live_check=alive)
                self.assertEqual(backend.events,['evidence','prepare'])
                self.assertEqual(backend.rates,(200000,40000))
                self.assertIsNotNone(backend.journal)
                self.assertTrue(p.closed)

    def test_worker_death_after_prepare_blocks_dispatch(self):
        backend=Backend()
        session=self.session(backend)
        def alive():
            if backend.journal is not None:
                raise ValueError('Worker died')
        with self.assertRaises(ValueError):
            ipc.execute(session.policy,backend,request(),live_check=alive)
        self.assertEqual(backend.events,['evidence','prepare'])
        self.assertIsNotNone(backend.journal)
        self.assertTrue(session.policy.closed)
        self.assertEqual(backend.rates,(200000,40000))

    def test_worker_death_before_evidence_does_no_io(self):
        backend=Backend()
        session=self.session(backend)
        def dead():
            raise ValueError('Worker died')
        with self.assertRaises(ValueError):
            ipc.execute(session.policy,backend,request(),live_check=dead)
        self.assertEqual(backend.events,[])
        self.assertTrue(session.policy.closed)


    def test_custom_frame_budget_rejects_oversize_before_payload(self):
        from unittest.mock import Mock
        for invalid in (0,True,policy.MAX_FRAME+1,512.0):
            sock=Mock()
            with self.assertRaises(ValueError):
                ipc.read_frame(sock,max_size=invalid)
            sock.recv.assert_not_called()
        self.b.sendall(struct.pack('!H',513))
        with self.assertRaises(ValueError):
            ipc.read_frame(self.a,max_size=512)
        self.b.sendall(struct.pack('!H',512)+b'x'*512)
        self.assertEqual(ipc.read_frame(self.a,max_size=512),b'x'*512)

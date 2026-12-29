"""Offline echo codec, round and descriptor ownership tests."""
from contextlib import ExitStack
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import MagicMock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import native_echo as echo

LOCAL=bytes((192,0,2,10))
TARGETS=tuple(bytes((198,51,100,i)) for i in (1,2,3))


def response(request,target,*,local=LOCAL,fragment=0,options=b''):
    ihl=20+len(options)
    body=b'\0\0\0\0'+request[4:]
    body=body[:2]+struct.pack('!H',echo.checksum(body))+body[4:]
    return struct.pack('!BBHHHBBH4s4s',0x40|ihl//4,0,ihl+len(body),
                       0,fragment,64,1,0,target,local)+options+body


class Fake:
    def __init__(self):
        self.now=0.
        self.sent=[]
        self.queue=[]
    def send(self,index,data):
        self.sent.append((index,data))
        self.queue.append((index,response(data,TARGETS[index])))
    def receive(self,timeout):
        if not self.queue:
            self.now+=timeout
            return None
        self.now+=.01
        return self.queue.pop(0)


class EchoTests(unittest.TestCase):
    def fixture(self):
        io=Fake()
        random=iter(range(1,100))
        rounds=echo.EchoRounds(LOCAL,TARGETS,clock=lambda:io.now,
            random_bytes=lambda n:bytes([next(random)])*n)
        return io,rounds

    def test_compiled_transport_deadlines_and_faults(self):
        import shutil
        import tempfile
        from native_counter_source import EchoCodec
        if not shutil.which('cc'):
            self.skipTest('No C compiler')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        self.addCleanup(sys.path.pop,0)
        from virtual_probe_cost import build_echo_fixture
        with tempfile.TemporaryDirectory() as tmp:
            api=build_echo_fixture(tmp,synthetic_io=True)
            codec=EchoCodec(api)
            seed=bytes(range(170))
            scope=LOCAL+b''.join(TARGETS)
            for args in [((1,2),scope,seed),((1,2,3),scope[:-1],seed),((1,2,3),scope,seed[:-1])]:
                with self.assertRaises(ValueError):
                    codec.exchange(*args,1,0,0)
            for fds,data in [((10,11,10),seed),((10,11,12),bytes(170))]:
                self.assertEqual(codec.exchange(fds,scope,data,1,0,0)[0],echo.errno.EINVAL)
            for pos in range(64):
                with self.subTest(byte=pos):
                    api.fixture_reset(100+pos)
                    code,out=codec.exchange((10,11,12),scope,seed,65535,0,0)
                    self.assertEqual((code,list(out[:2]),api.fixture_reads()),(0,[3,3],6))
            api.fixture_reset(28)
            code,out=codec.exchange((10,11,12),scope,seed,65535,0,0)
            self.assertEqual((code,list(out[:2]),api.fixture_reads()),(0,[3,3],6))
            for mode,count in enumerate((3,0,0,0,96,12,6)):
                api.fixture_reset(mode)
                sockets=tuple(MagicMock() for i in TARGETS)
                for i,sock in enumerate(sockets):
                    sock.fileno.return_value=10+i
                transport=echo.ConnectedEchoTransport(sockets)
                rounds=echo.EchoRounds(LOCAL,TARGETS)
                rounds.codec=codec
                stats=rounds.accounting=dict(echo_sent=0,echo_matched=0)
                with patch.object(echo.time,'monotonic_ns',return_value=0), patch.object(
                        echo.secrets,'token_bytes',return_value=seed):
                    if mode==1:
                        with self.assertRaises(echo.ProbeBufferFault):
                            rounds.collect(transport)
                        self.assertTrue(rounds.closed)
                        self.assertEqual(stats,dict(echo_sent=1,echo_matched=0))
                        continue
                    result=rounds.collect(transport)
                self.assertEqual(api.fixture_reads(),count)
                self.assertEqual(stats['echo_io_rounds'],1)
                self.assertEqual(stats['echo_matched'],3 if mode in (0,6) else 2 if mode==4 else 0)
                if mode in (0,6):
                    self.assertTrue(all(0<x<5 for x in result))
                else:
                    self.assertEqual(result,(None,)*3)
                for sock in sockets:
                    sock.close.assert_not_called()

    def test_native_descriptor_vector_tracks_order_and_never_reuses_output(self):
        from native_counter_source import EchoCodec
        codec=EchoCodec.__new__(EchoCodec)
        codec._descriptor_vector=None
        codec.run=MagicMock(return_value=0)
        def run(fds):
            return codec.exchange(fds,LOCAL+b''.join(TARGETS),bytes(range(170)),1,0,1)[1]
        first=run((10,11,12))
        first[0]=3
        self.assertEqual(run((10,11,12))[0],0)
        run((12,10,11))
        with self.assertRaises(ValueError):
            run((12,10,False))
        a,b,c=[call.args[0] for call in codec.run.call_args_list]
        self.assertIs(a,b)
        self.assertEqual((list(a),list(c)),([10,11,12],[12,10,11]))

    def test_native_interrupt_budget_covers_send_poll_and_receive(self):
        import shutil
        import tempfile
        from native_counter_source import EchoCodec
        if not shutil.which('cc'):
            self.skipTest('No C compiler')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        self.addCleanup(sys.path.pop,0)
        from virtual_probe_cost import build_echo_fixture
        with tempfile.TemporaryDirectory() as tmp:
            api=build_echo_fixture(tmp,synthetic_io=True)
            codec=EchoCodec(api)
            def run(mode):
                api.fixture_reset(mode)
                return codec.exchange((10,11,12),LOCAL+b''.join(TARGETS),bytes(range(170)),1,0,0)
            for mode in (7,8,9):
                code,out=run(mode)
                self.assertEqual((code,out[:2],api.fixture_sends()),(0,[3,3],3))
                self.assertTrue(all(0<x<850000000 for x in out[3:]))
            for mode,error,reads,matches in ((25,echo.errno.EIO,0,0),
                                              (26,echo.errno.ECONNRESET,0,0),(27,0,3,2)):
                code,out=run(mode)
                self.assertEqual((code,api.fixture_reads(),out[1]),(error,reads,matches))
                self.assertEqual(out[5],-1)
            code,out=run(18)
            self.assertEqual((code,out[:2],api.fixture_reads(),api.fixture_polls()),(0,[3,3],4,2))
            first=out[:]
            code,partial=run(19)
            self.assertEqual((code,partial[:2],partial[3:],api.fixture_reads()),
                             (echo.errno.EIO,[3,2],[-1]*3,3))
            for mode,error,sends in ((10,echo.errno.EINTR,3),(11,echo.errno.EINTR,0),
                                     (12,0,3),(13,echo.errno.EINTR,3),(14,echo.errno.EIO,0),
                                     (15,echo.errno.EBADF,3),(16,echo.errno.ECONNRESET,3),
                                     (17,echo.errno.EIO,3),(20,echo.errno.EHOSTUNREACH,3),
                                     (21,echo.errno.EIO,3),(22,echo.errno.EIO,3),
                                     (23,echo.errno.EMSGSIZE,3),(24,echo.errno.EIO,3)):
                status,result=run(mode)
                self.assertEqual((status,result[:2],result[3:]),(error,[sends,0],[-1]*3),mode)
                self.assertLessEqual(api.fixture_polls(),4)
                self.assertEqual(api.fixture_sends(),sends)
            self.assertEqual(out[:],first)

    def test_native_io_fresh_descriptors_and_partial_accounting(self):
        sockets=tuple(MagicMock() for i in TARGETS)
        transport=echo.ConnectedEchoTransport(sockets)
        rounds=echo.EchoRounds(LOCAL,TARGETS)
        rounds.codec=MagicMock()
        rounds.last_start=0
        for i,sock in enumerate(sockets):
            sock.fileno.side_effect=[i+10,i+20,i+30]
        for offset,times in ((10,(1,-1,2)),(20,(-1,-1,-1))):
            rounds.codec.exchange.return_value=(0,(3,2,1,*times))
            result=rounds._exchange(transport,bytes(170),0)
            self.assertEqual(rounds.codec.exchange.call_args.args[0],tuple(range(offset,offset+3)))
            self.assertEqual(result,tuple(None if t==-1 else t/1000000 for t in times))
        rounds.codec.exchange.return_value=(0,(3,2,1,1,-1,-1))
        with self.assertRaises(ValueError):
            rounds._exchange(transport,bytes(170),0)

    def test_native_io_refuses_coercible_fields_before_accounting(self):
        transport=echo.ConnectedEchoTransport(tuple(MagicMock() for _ in TARGETS))
        rounds=echo.EchoRounds(LOCAL,TARGETS)
        rounds.codec=MagicMock()
        rounds.last_start=0
        rounds.accounting=dict(echo_sent=0,echo_matched=0)
        for index in range(7):
            fields=[0,3,2,1,1,-1,2]
            fields[index]=float(fields[index])
            rounds.codec.exchange.return_value=(fields[0],fields[1:])
            with self.assertRaises(ValueError):
                rounds._exchange(transport,bytes(170),0)
        self.assertEqual(rounds.accounting,dict(echo_sent=0,echo_matched=0))

    def test_compiled_triplet_wire_and_replay(self):
        import ctypes
        import shutil
        import tempfile
        if not shutil.which('cc'):
            self.skipTest('No C compiler')
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        self.addCleanup(sys.path.pop,0)
        from virtual_probe_cost import fixture_codec
        with tempfile.TemporaryDirectory() as tmp:
            codec=fixture_codec(tmp)
            # Real datagrams on private local descriptors, no network.
            with ExitStack() as stack:
                pairs=[echo.socket.socketpair(type=echo.socket.SOCK_DGRAM) for _ in TARGETS]
                for pair in pairs:
                    for sock in pair:
                        stack.enter_context(sock)
                        sock.setblocking(False)
                seed=bytes(range(170))
                expected=[]
                for i,(_,peer) in enumerate(pairs):
                    payload=seed[2+i*56:58+i*56]
                    expected.append(echo.echo_request(1,1,payload))
                    peer.send(response(echo.echo_request(1,0,payload),TARGETS[i]))
                    peer.send(response(expected[i],TARGETS[i],fragment=1))
                    peer.send(response(expected[i],TARGETS[i]))
                transport=echo.ConnectedEchoTransport(tuple(sock for sock,_ in pairs))
                live=echo.EchoRounds(LOCAL,TARGETS)
                live.codec=codec
                live.accounting=dict(echo_sent=0,echo_matched=0)
                with patch.object(echo.secrets,'token_bytes',return_value=seed):
                    self.assertNotIn(None,live.collect(transport))
                self.assertEqual([peer.recv(256) for _,peer in pairs],expected)
                self.assertEqual(live.accounting,dict(echo_sent=3,echo_matched=3,echo_c_rounds=1,echo_io_rounds=1))
            guard=ctypes.create_string_buffer(b'x'*384,384)
            for n,m in ((169,384),(170,383),(171,384),(170,385)):
                self.assertEqual(codec.encode(bytes(170),n,0,guard,m),-1)
                self.assertEqual(guard.raw,b'x'*384)
            for bad in (None,bytes(169),bytearray(170)):
                with self.assertRaises(ValueError):
                    codec.triplet(bad,0)
            # Every payload lane, both byte orders and maximum carries.
            for k in range(56):
                seed=bytearray([255]*170)
                for i in range(3):
                    seed[2+i*56+k]=i
                wire=codec.triplet(bytes(seed),65535).raw
                for i in range(3):
                    request=echo.echo_request(65535,65535,bytes(seed[2+i*56:58+i*56]))
                    self.assertEqual(wire[i*64:i*64+64],request)
                    self.assertEqual(echo.checksum(wire[192+i*64:256+i*64]),0)
            for seq in (0,1,255,256,65535):
                for seed in (bytes(range(170)),bytes(170),bytes([255])*170):
                    items=echo._TRIPLET.unpack(codec.triplet(seed,seq))
                    ident=int.from_bytes(seed[:2],'big')
                    for i,target in enumerate(TARGETS):
                        payload=seed[2+i*56:58+i*56]
                        request=echo.echo_request(ident,seq,payload)
                        self.assertEqual(items[i],request)
                        packet=response(request,target,options=bytes(40))
                        self.assertEqual(items[i+3],packet[60:])
                        args=(LOCAL,target,ident,seq,payload,items[i+3])
                        self.assertTrue(echo.echo_reply(packet,*args))
                        for pos in (0,1,2,3,4,6,8,63):
                            bad=bytearray(packet)
                            bad[60+pos]^=1
                            self.assertFalse(echo.echo_reply(bytes(bad),*args))
                        self.assertFalse(echo.echo_reply(response(request,target,fragment=1),*args))
                        if items[i+3][2:4]==bytes(2):
                            self.assertTrue(echo.echo_reply(packet[:62]+bytes([255])*2+packet[64:],*args))
            io=Fake()
            rounds=echo.EchoRounds(LOCAL,TARGETS,clock=lambda:io.now)
            rounds.codec=codec
            rounds.accounting=dict(echo_sent=0,echo_matched=0)
            rounds.sequence=65535
            with patch.object(echo.secrets,'token_bytes',return_value=bytes(range(170))):
                self.assertNotIn(None,rounds.collect(io))
                io.now=1.
                io.queue=[(i,response(p,TARGETS[i])) for i,p in io.sent]
                self.assertEqual(tuple(round(x) for x in rounds.collect(io)),(40,50,60))
            self.assertEqual(rounds.accounting,dict(echo_sent=6,echo_matched=6,echo_c_rounds=2))
            io.now=2.
            with patch.object(echo.secrets,'token_bytes',return_value=bytes(170)):
                with self.assertRaises(ValueError):
                    rounds.collect(io)
            self.assertTrue(rounds.closed)
            self.assertEqual(len(io.sent),6)

    def test_system_draw_and_challenge_separation(self):
        for raw in (bytes(range(170)),bytes(170),bytes(169)):
            io=Fake()
            rounds=echo.EchoRounds(LOCAL,TARGETS,clock=lambda:io.now)
            with patch.object(echo.secrets,'token_bytes',return_value=raw) as draw:
                if raw==bytes(range(170)):
                    self.assertTrue(all(x is not None for x in rounds.collect(io)))
                    self.assertEqual(b''.join(packet[8:] for _,packet in io.sent),raw[2:])
                else:
                    with self.assertRaises(ValueError):
                        rounds.collect(io)
                    self.assertEqual(io.sent,[])
                draw.assert_called_once_with(170)

    def test_folded_checksum_matches_independent_words(self):
        import random
        rng=random.Random(117)
        for data in [bytes(64),bytes([255])*64]+[rng.randbytes(64) for _ in range(1024)]:
            words=sum(int.from_bytes(data[i:i+2],'big') for i in range(0,64,2))
            while words>65535:
                words=(words&65535)+(words>>16)
            self.assertEqual(echo.checksum(data),65535-words)

    def test_request_wire_equivalence_with_carries_and_options(self):
        for ident,seq in ((0,0),(65535,65535),(0xf7ff,0),(1,65535)):
            for payload in (bytes(56),bytes([255])*56,bytes(range(56))):
                request=echo.echo_request(ident,seq,payload)
                body=struct.pack('!BBHHH',8,0,0,ident,seq)+payload
                total=sum(struct.unpack('!32H',body))
                while total>65535:
                    total=(total>>16)+(total&65535)
                self.assertEqual(request,body[:2]+struct.pack('!H',65535-total)+body[4:])
                packet=response(request,TARGETS[0],options=bytes(40))
                args=(LOCAL,TARGETS[0],ident,seq,payload)
                self.assertTrue(echo.echo_reply(packet,*args))
                self.assertFalse(echo.echo_reply(packet[:62]+bytes([packet[62]^1])+packet[63:],*args))

    def test_checksum_and_exact_reply(self):
        self.assertEqual(echo.checksum(bytes.fromhex('0001f203f4f5f6f7')),0x220d)
        payload=b'x'*56
        request=echo.echo_request(65535,0,payload)
        self.assertEqual(len(request),64)
        self.assertEqual(echo.checksum(request),0)
        reply=response(request,TARGETS[0],options=b'\x01'*4)
        self.assertTrue(echo.echo_reply(reply,LOCAL,TARGETS[0],65535,0,payload))
        for row in (reply[:-1],reply+b'x',response(request,TARGETS[1]),
                    response(request,TARGETS[0],local=TARGETS[1]),
                    response(request,TARGETS[0],fragment=0x2000),
                    reply[:-1]+b'z'):
            self.assertFalse(echo.echo_reply(row,LOCAL,TARGETS[0],65535,0,payload))
        self.assertFalse(echo.echo_reply(reply,LOCAL,TARGETS[0],65535,1,payload))
        self.assertFalse(echo.echo_reply(reply,LOCAL,TARGETS[0],65535,0,b'y'*56))

    def test_three_requests_and_no_stale_replies(self):
        io,rounds=self.fixture()
        first=rounds.collect(io)
        self.assertEqual(len(io.sent),3)
        self.assertEqual(tuple(round(v,3) for v in first),(10.,20.,30.))
        old=tuple(io.sent)
        io.now=1.
        io.queue=[(i,response(p,TARGETS[i])) for i,p in old]
        second=rounds.collect(io)
        self.assertEqual(len(io.sent),6)
        self.assertEqual(tuple(round(v,3) for v in second),(40.,50.,60.))
        self.assertNotEqual(io.sent[0][1],io.sent[3][1])

    def test_large_monotonic_clock_preserves_receive_deadline(self):
        io,rounds=self.fixture()
        io.now=1000000000.
        original=io.receive
        def receive(timeout):
            self.assertGreater(timeout,0)
            self.assertLessEqual(timeout,echo.DEADLINE)
            return original(timeout)
        io.receive=receive
        self.assertTrue(all(v is not None for v in rounds.collect(io)))

    def test_missing_or_flooded_replies_never_invent_quorum(self):
        io,rounds=self.fixture()
        send=io.send
        def only_first(i,data):
            send(i,data)
            if i!=0:
                io.queue.pop()
        io.send=only_first
        result=rounds.collect(io)
        self.assertIsNotNone(result[0])
        self.assertEqual(result[1:],(None,None))
        io,rounds=self.fixture()
        io.receive=lambda timeout:(0,b'invalid')
        self.assertEqual(rounds.collect(io),(None,None,None))
        self.assertEqual(len(io.sent),3)

    def test_clock_or_transport_fault_invalidates_rounds(self):
        io,rounds=self.fixture()
        rounds.collect(io)
        with self.assertRaises(ValueError):
            rounds.collect(io)
        self.assertTrue(rounds.closed)
        io,rounds=self.fixture()
        io.receive=lambda timeout:(True,b'invalid')
        with self.assertRaises(ValueError):
            rounds.collect(io)
        self.assertTrue(rounds.closed)

    def test_refuse_invalid_scope_before_opening_socket(self):
        for local,targets in ((LOCAL,(TARGETS[0],)*3),(b'',TARGETS),(LOCAL,(*TARGETS[:2],LOCAL))):
            with self.assertRaises(ValueError):
                echo.EchoRounds(local,targets)
        with patch.object(echo.platform,'system',return_value='Linux'),patch.object(echo.socket,'socket') as sock:
            with self.assertRaises(ValueError):
                with echo.freebsd_echo_transport(LOCAL,TARGETS):
                    self.fail('Unexpected raw socket')
            sock.assert_not_called()

    def test_descriptor_setup_cleanup_and_exact_targets(self):
        sockets=[MagicMock() for _ in range(3)]
        for sock in sockets:
            sock.__enter__.return_value=sock
        with patch.object(echo.platform,'system',return_value='FreeBSD'), \
                patch.object(echo.os,'geteuid',return_value=0), \
                patch.object(echo.socket,'socket',side_effect=sockets):
            with echo.freebsd_echo_transport(LOCAL,TARGETS) as transport:
                self.assertEqual(transport.sockets,tuple(sockets))
                for sock,target in zip(sockets,TARGETS):
                    sock.bind.assert_called_once_with(('192.0.2.10',0))
                    sock.connect.assert_called_once_with((echo.socket.inet_ntoa(target),0))
                    sock.setblocking.assert_called_once_with(False)
                    sock.set_inheritable.assert_called_once_with(False)
            for sock in sockets:
                sock.__exit__.assert_called_once()
            self.assertTrue(transport.closed)
            self.assertEqual(transport.sockets,())
            with patch.object(echo.select,'select') as wait:
                with self.assertRaises(ValueError):
                    transport.receive(.1)
                with self.assertRaises(ValueError):
                    transport.send(0,b'x'*echo.ECHO_BYTES)
                wait.assert_not_called()
            for sock in sockets:
                sock.send.assert_not_called()
                sock.recv.assert_not_called()

    def test_partial_setup_failure_closes_descriptors(self):
        first,second=MagicMock(),MagicMock()
        first.__enter__.return_value=first
        second.__enter__.return_value=second
        second.bind.side_effect=OSError('fixture')
        with patch.object(echo.platform,'system',return_value='FreeBSD'), \
                patch.object(echo.os,'geteuid',return_value=0), \
                patch.object(echo.socket,'socket',side_effect=(first,second)):
            with self.assertRaises(OSError):
                with echo.freebsd_echo_transport(LOCAL,TARGETS):
                    self.fail('Unexpected open')
        first.__exit__.assert_called_once()
        second.__exit__.assert_called_once()

    def test_receive_round_robin_and_transient_empty_socket(self):
        sockets=tuple(MagicMock() for _ in range(3))
        for i,sock in enumerate(sockets):
            sock.recv.return_value=bytes([i])
        transport=echo.ConnectedEchoTransport(sockets)
        with patch.object(echo.select,'select',return_value=(list(sockets),[],[])) as wait:
            self.assertEqual([transport.receive(.1)[0] for _ in range(6)],[0,1,2,0,1,2])
            self.assertEqual(wait.call_count,2)
            sockets[0].recv.side_effect=BlockingIOError()
            self.assertEqual(transport.receive(.1),(1,bytes([1])))
            self.assertEqual(transport.receive(.1),(2,bytes([2])))


    def test_transient_empty_readiness_rechecks_with_original_deadline(self):
        sockets=tuple(MagicMock() for _ in range(3))
        sockets[0].recv.side_effect=BlockingIOError()
        sockets[1].recv.return_value=b'fixture'
        transport=echo.ConnectedEchoTransport(sockets)
        with patch.object(echo.time,'monotonic',side_effect=(10.,10.,10.02)), \
                patch.object(echo.select,'select',side_effect=(
                    ([sockets[0]],[],[]),([sockets[1]],[],[]))) as wait:
            self.assertEqual(transport.receive(.1),(1,b'fixture'))
            self.assertAlmostEqual(wait.call_args_list[0].args[3],.1)
            self.assertAlmostEqual(wait.call_args_list[1].args[3],.08)

    def test_false_readiness_cannot_spin_or_extend_timeout(self):
        sockets=tuple(MagicMock() for _ in range(3))
        for sock in sockets:
            sock.recv.side_effect=BlockingIOError()
        transport=echo.ConnectedEchoTransport(sockets)
        with patch.object(echo.time,'monotonic',return_value=10.), \
                patch.object(echo.select,'select',return_value=(list(sockets),[],[])) as wait:
            self.assertIsNone(transport.receive(.1))
            self.assertEqual(wait.call_count,4)
        with patch.object(echo.time,'monotonic',side_effect=(10.,10.,10.2)), \
                patch.object(echo.select,'select',return_value=(list(sockets),[],[])) as wait:
            self.assertIsNone(transport.receive(.1))
            wait.assert_called_once()


    def test_source_retires_at_exact_round_deadline(self):
        from unittest.mock import Mock
        source=echo.EchoSource(Mock(collect=Mock(return_value=(1.,2.,850.))),Mock())
        with self.assertRaises(ValueError):
            source()
        self.assertTrue(source.closed)
        self.assertEqual(source.completed,0)

    def test_owned_echo_source_retires_on_bad_result_not_missing_replies(self):
        from unittest.mock import Mock
        transport=Mock()
        rounds=Mock()
        rounds.collect.side_effect=[(None,None,None),(10.,12.,14.),(True,12.,14.)]
        source=echo.EchoSource(rounds,transport)
        self.assertEqual(source(),(None,None,None))
        self.assertEqual(source(),(10.,12.,14.))
        self.assertEqual(source.completed,2)
        with self.assertRaises(ValueError):
            source()
        self.assertTrue(source.closed)
        with self.assertRaises(ValueError):
            source()
        self.assertEqual(rounds.collect.call_count,3)
        for call in rounds.collect.call_args_list:
            self.assertEqual(call.args,(transport,))

    def test_owned_echo_source_never_reopens_after_retire_or_transport_fault(self):
        from unittest.mock import Mock
        for invalid in (OSError('fixture'),(float('nan'),None,None),(851.,None,None)):
            rounds=Mock()
            rounds.collect.side_effect=[invalid]
            source=echo.EchoSource(rounds,Mock())
            with self.assertRaises((OSError,ValueError)):
                source()
            source.retire()
            with self.assertRaises(ValueError):
                source()
            rounds.collect.assert_called_once()
        rounds=Mock()
        source=echo.EchoSource(rounds,Mock())
        source.retire()
        with self.assertRaises(ValueError):
            source()
        rounds.collect.assert_not_called()


    def test_finite_factory_pins_scope_and_retires_before_transport_exit(self):
        from contextlib import contextmanager
        from unittest.mock import Mock
        from broker_policy import ProbeEpochFault
        names=tuple(echo.socket.inet_ntoa(v) for v in TARGETS)
        for fault in ('none','scope_before','scope_after','transport','observer'):
            with self.subTest(fault=fault):
                guard=Mock()
                rounds=Mock()
                rounds.collect.return_value=(10.,12.,14.)
                observe=Mock(return_value=LOCAL)
                opened=[]
                @contextmanager
                def transport(local,targets):
                    self.assertEqual((local,targets),(LOCAL,TARGETS))
                    opened.append(True)
                    try:
                        yield Mock()
                    finally:
                        opened.pop()
                with patch.object(echo,'freebsd_echo_transport',side_effect=transport), \
                        patch.object(echo,'EchoRounds',return_value=rounds):
                    factory=echo.finite_echo_factory(LOCAL,observe)
                    with factory('pppoe0',names,guard) as probe:
                        self.assertTrue(opened)
                        self.assertEqual(guard.call_count,2)
                        if fault=='scope_before':
                            observe.return_value=TARGETS[0]
                        elif fault=='scope_after':
                            observe.side_effect=[LOCAL,TARGETS[0]]
                        elif fault=='transport':
                            rounds.collect.side_effect=OSError('/private/path')
                        elif fault=='observer':
                            observe.side_effect=OSError('/private/path')
                        if fault=='none':
                            self.assertEqual(probe(),(10.,12.,14.))
                        else:
                            with self.assertRaises(ProbeEpochFault) as caught:
                                probe()
                            self.assertEqual(caught.exception.reason,
                                'echo_transport' if fault=='transport' else 'echo_scope')
                            self.assertNotIn('/private/path',str(caught.exception))
                            with self.assertRaises(ValueError):
                                probe()
                    self.assertFalse(opened)
                    with self.assertRaises(ValueError):
                        probe()
                    self.assertEqual(rounds.collect.call_count,0 if fault in ('scope_before','observer') else 1)
                    self.assertTrue(all(c.args==('pppoe0',) for c in observe.call_args_list))

    def test_echo_source_reports_fixed_fault_not_raw_exception(self):
        from unittest.mock import Mock
        from broker_policy import ProbeEpochFault
        for failure,reason in ((OSError('/private/path'),'echo_transport'),
                               ((float('nan'),None,None),'echo_result')):
            rounds=Mock()
            rounds.collect.side_effect=[failure]
            source=echo.EchoSource(rounds,Mock())
            with self.assertRaises(ProbeEpochFault) as caught:
                source()
            self.assertEqual((caught.exception.reason,source.failure),(reason,reason))
            self.assertTrue(source.closed)
            self.assertEqual(source.completed,0)


    def test_finite_echo_setup_failure_is_typed_and_never_yields_source(self):
        from unittest.mock import Mock
        from broker_policy import ProbeEpochFault
        names=tuple(echo.socket.inet_ntoa(v) for v in TARGETS)
        guard=Mock()
        with patch.object(echo,'freebsd_echo_transport',side_effect=OSError('/private/path')):
            factory=echo.finite_echo_factory(LOCAL,Mock(return_value=LOCAL))
            with self.assertRaises(ProbeEpochFault) as caught:
                with factory('pppoe0',names,guard):
                    self.fail('unverified echo source')
            self.assertEqual(caught.exception.reason,'echo_setup')
            self.assertNotIn('/private/path',str(caught.exception))
            guard.assert_called_once()

    def test_send_completion_must_fit_round_deadline_and_monotonic_clock(self):
        for index in range(3):
            for delay in (-.01,echo.DEADLINE):
                io,rounds=self.fixture()
                send=io.send
                def delayed(i,data):
                    send(i,data)
                    if i==index:
                        io.now+=delay
                io.send=delayed
                with self.assertRaises(ValueError):
                    rounds.collect(io)
                self.assertTrue(rounds.closed)
                self.assertEqual(len(io.sent),index+1)
                with self.assertRaises(ValueError):
                    rounds.collect(io)
                self.assertEqual(len(io.sent),index+1)

    def test_reply_at_exact_deadline_is_not_current_evidence(self):
        io,rounds=self.fixture()
        receive=io.receive
        def delayed(timeout):
            result=receive(timeout)
            io.now=echo.DEADLINE
            return result
        io.receive=delayed
        self.assertEqual(rounds.collect(io),(None,None,None))
        self.assertFalse(rounds.closed)

    def test_transport_refuses_invalid_request_before_socket_access(self):
        sockets=tuple(MagicMock() for _ in range(3))
        transport=echo.ConnectedEchoTransport(sockets)
        for index,data in ((True,b'x'*64),(-1,b'x'*64),(3,b'x'*64),
                           (0,b'x'*63),(0,b'x'*65),(0,bytearray(64))):
            with self.assertRaises(ValueError):
                transport.send(index,data)
        for sock in sockets:
            sock.send.assert_not_called()
        transport.retire()
        transport.retire()
        self.assertTrue(transport.closed)

    def test_echo_retirement_releases_adapter_references_even_on_fault(self):
        from unittest.mock import Mock
        for fail in (False,True):
            rounds=Mock()
            transport=Mock()
            source=echo.EchoSource(rounds,transport)
            if fail:
                rounds.collect.side_effect=OSError('fixture')
                with self.assertRaises(ValueError):
                    source()
            else:
                source.retire()
            self.assertTrue(source.closed)
            self.assertIsNone(source.rounds)
            self.assertIsNone(source.transport)
            with self.assertRaises(ValueError):
                source()
            self.assertEqual(rounds.collect.call_count,int(fail))

    def test_repeated_transport_contexts_close_real_descriptors_on_all_setup_paths(self):
        # Real local sockets, never raw sockets or network traffic.
        import socket
        real_socket=socket.socket
        for failure in (None,0,1,2):
            for _ in range(16):
                opened=[]
                class Local:
                    def __init__(self):
                        self.sock=real_socket(socket.AF_UNIX,socket.SOCK_STREAM)
                        self.index=len(opened)
                        opened.append(self.sock)
                    def __enter__(self):
                        return self
                    def __exit__(self,*args):
                        self.sock.close()
                    def set_inheritable(self,value):
                        self.sock.set_inheritable(value)
                    def bind(self,address):
                        if self.index==failure:
                            raise OSError('fixture setup failure')
                    def connect(self,address):
                        pass
                    def setblocking(self,value):
                        self.sock.setblocking(value)
                with patch.object(echo.platform,'system',return_value='FreeBSD'), \
                        patch.object(echo.os,'geteuid',return_value=0), \
                        patch.object(echo.socket,'socket',side_effect=lambda *a:Local()):
                    if failure is None:
                        with echo.freebsd_echo_transport(LOCAL,TARGETS) as transport:
                            self.assertEqual(len(opened),3)
                            self.assertTrue(all(s.fileno()>=0 and not s.get_inheritable() for s in opened))
                        self.assertTrue(transport.closed)
                    else:
                        with self.assertRaises(OSError):
                            with echo.freebsd_echo_transport(LOCAL,TARGETS):
                                self.fail('unexpected transport')
                        self.assertEqual(len(opened),failure+1)
                self.assertTrue(all(s.fileno()==-1 for s in opened))

    def test_buffer_fault_provenance_is_limited_to_transport_io(self):
        import errno
        from broker_policy import ProbeBufferFault,ProbeEpochFault
        for phase in ('send','receive','random','clock','other_errno'):
            with self.subTest(phase=phase):
                io,rounds=self.fixture()
                def fail(*args):
                    raise OSError(errno.EIO if phase=='other_errno' else errno.ENOBUFS,'fixture')
                if phase in ('send','other_errno'):
                    io.send=fail
                elif phase=='receive':
                    io.receive=fail
                elif phase=='random':
                    rounds.random_bytes=fail
                else:
                    rounds.clock=fail
                source=echo.EchoSource(rounds,io)
                with self.assertRaises(ProbeEpochFault) as caught:
                    source()
                self.assertIs(type(caught.exception),ProbeBufferFault if phase in ('send','receive') else ProbeEpochFault)
                self.assertEqual(caught.exception.reason,'echo_transport')
                self.assertTrue(source.closed and rounds.closed)
                self.assertEqual(source.completed,0)
                self.assertIsNone(source.transport)
                with self.assertRaises(ValueError):
                    source()

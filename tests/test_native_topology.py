"""Compiled binary topology tests. Synthetic records, no kernel calls."""
import ctypes
from pathlib import Path
from random import Random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_topology_shadow as topology


def record(kind,body=b'',subtype=0,ident=0):
    return struct.pack('=HBBI',8+len(body),kind,subtype,ident)+body


def dump(kind,records):
    body=b''.join(records)
    return record(130,subtype=kind,ident=8+len(body))+body


def link(sid,rate=155000000,delay=0,burst=0):
    return record(1,struct.pack('=iIi4xQ',sid,rate,delay,burst))


def sch(sid,flags=0,buckets=0,name=b'FQ_CODEL'):
    return record(3,struct.pack('=III16s',sid,buckets,flags,name))


def children(*ids):
    return record(9,struct.pack('='+str(len(ids))+'I',*ids))


def fs(q,s,flags=0,size=50,loss=0):
    return record(2,struct.pack('=IIII9i',q,s,flags,0,size,100,0,0,0,loss,0,0,0))


def group(s,q,rate=155000000):
    return [link(s,rate),sch(s),children(q)]


class TopologyTests(unittest.TestCase):
    def test_wrapper_checks_selected_pairs_and_exact_width(self):
        lib=Mock()
        lib.asqm_topology_abi.return_value=1
        def read(d,u,dq,uq,out):
            self.assertEqual((d,u,dq,uq),(10,20,100,200))
            out[:]=[155000000,30000000]
            return 0
        lib.asqm_read_topology.side_effect=read
        reader=topology.TopologyReader(lib)
        self.assertEqual(reader.collect((10,20),(100,200))['bps'],[155000000,30000000])
        for ids,queues in (((10,10),(100,200)),((10,20),(100,100)),
                           ((True,20),(100,200)),((10,20),(0,200))):
            with self.assertRaises(ValueError):
                reader.collect(ids,queues)
        lib.asqm_read_topology.assert_called_once()
        self.assertEqual(topology.selected_queues(((10,20),(155.,30.),(('p','100'),('p','200')))),
                         (100,200))

    def test_stopped_topology_brackets_refuse_drift(self):
        for kind in ('ok','rate','cli','route','state','lease'):
            with self.subTest(kind=kind):
                held=[]
                @contextmanager
                def lease():
                    if kind=='lease':
                        raise BlockingIOError('fixture')
                    held.append(True)
                    try:
                        yield lambda:self.assertTrue(held)
                    finally:
                        held.pop()
                state=dict(ok=True,fingerprint='a'*64)
                live=((10,20),(1500.,30.),(('p','100'),('p','200')))
                snapshots=[live]*5
                if kind=='cli':
                    snapshots[-1]=(live[0],live[1],(('p','101'),('p','200')))
                routes=['b'*64]*5
                if kind=='route':
                    routes[-1]='d'*64
                row=dict(schema=1,ids=[10,20],bps=[1500000000,30000000],bandwidth_bits=32)
                reader=Mock()
                reader.collect.side_effect=[row,dict(row,bps=[1500000001,30000000]) if kind=='rate' else row]
                with patch.object(topology.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(topology.acceptance,'stopped_observation',side_effect=[state,dict(state,ok=False) if kind=='state' else state]), \
                        patch.object(topology.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(topology.subprocess,'run') as compile, \
                        patch.object(topology.ctypes,'CDLL'), \
                        patch.object(topology,'TopologyReader',return_value=reader), \
                        patch.object(topology.sqm,'route_identity',side_effect=routes), \
                        patch.object(topology.sqm,'snapshot',side_effect=snapshots):
                    result=topology.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])
                self.assertFalse(held)
                if kind=='lease':
                    compile.assert_not_called()
                    reader.collect.assert_not_called()

    def test_compiled_parser_refuses_unexpected_attachments_and_truncations(self):
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'topology.so'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
                '-DASQM_TOPOLOGY_FIXTURE','-I',str(ROOT/'tests/fixtures'),
                str(topology.SOURCE),'-o',str(lib)],capture_output=True,check=True,timeout=30)
            handle=ctypes.CDLL(str(lib))
            fn=handle.fixture_topology
            fn.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint64)]
            fn.restype=ctypes.c_int
            ids=(ctypes.c_uint32*2)(10,20)
            queues=(ctypes.c_uint32*2)(100,200)
            a=group(10,100)
            b=group(20,200,30000000)
            good_s=dump(3,a+b)
            good_q=dump(2,[fs(100,10),fs(200,20)])
            def check(s,q,expected):
                out=(ctypes.c_uint64*2)(99,98)
                result=fn(ctypes.create_string_buffer(s),len(s),
                          ctypes.create_string_buffer(q),len(q),ids,queues,out)
                self.assertEqual(result,expected)
                self.assertEqual(list(out),[155000000,30000000] if expected==0 else [99,98])
            check(good_s,good_q,0)
            fused=handle.fixture_shaper
            fused.argtypes=fn.argtypes+[ctypes.POINTER(ctypes.c_int64)]
            fused.restype=ctypes.c_int
            def combined(s,q,expected):
                out=(ctypes.c_uint64*2)(99,98)
                params=(ctypes.c_int64*14)(*([97]*14))
                result=fused(ctypes.create_string_buffer(s),len(s),
                    ctypes.create_string_buffer(q),len(q),ids,queues,out,params)
                self.assertEqual(result,expected)
                self.assertEqual(list(out),[155000000,30000000] if expected==0 else [99,98])
                self.assertEqual(list(params),[50,0,0,100,0,0,0]*2 if expected==0 else [97]*14)
            combined(good_s,good_q,0)
            # Equal byte length alone cannot establish identity or shape.
            combined(dump(3,a+group(30,300)),good_q,-1)
            combined(good_s,dump(2,[fs(100,10),fs(300,30)]),-1)
            for cut in (1,4,8):
                combined(dump(3,a+b[:2]+[b[-1][:-cut]]),good_q,-1)
                combined(good_s,dump(2,[fs(100,10),fs(200,20)[:-cut]]),-1)
            # Both selected tails must validate every header in
            # either order, including when a single field is damaged.
            internal=fs(300,10)
            combined(dump(3,[a[0],internal]+a[1:]+b),good_q,0)
            combined(dump(3,a+[b[0],internal,internal]+b[1:]),good_q,-1)
            combined(dump(3,a+[b[0],record(2,b'x')]+b[1:]),good_q,-1)
            combined(dump(3,b+a),dump(2,[fs(200,20),fs(100,10)]),0)
            for records in (a+b,b+a):
                for idx,part in enumerate(records):
                    for byte in (0,1,2):
                        bad=records.copy()
                        changed=bytearray(part)
                        changed[byte]^=128
                        bad[idx]=bytes(changed)
                        combined(dump(3,bad),good_q,-1)
                        combined(dump(3,bad+[record(8,bytes(8))]),good_q,-1)
            for invalid in (sch(20,buckets=1),sch(20,name=b'FQ_CODELX'),sch(10)):
                combined(dump(3,a+[b[0],invalid,b[2]]),good_q,-1)
            combined(dump(3,b+b),good_q,-1)
            combined(dump(3,b+[a[0],a[1],children(200)]),good_q,-1)
            # Exercise exact and partial block tails at high occupancy.
            # Neither a short header nor an invalid second group may
            # publish the first group's rates or FQ parameters.
            for size in (16383,16384,16385):
                flows=[record(8,bytes(8))]*size
                sched=dump(3,a+flows+b+flows)
                queues_dump=dump(2,[fs(100,10)]+flows+[fs(200,20)]+flows)
                combined(sched,queues_dump,0)
                bad=[record(8,b'x')]
                combined(dump(3,a+flows+bad+b),queues_dump,-1)
                combined(sched,dump(2,[fs(100,10)]+flows+[fs(200,20)]+flows+bad),-1)
                combined(dump(3,a+flows+b+[b'x']),queues_dump,-1)
            combined(dump(3,b+a),good_q,0)
            # A nonzero link alone never proves a complete scheduler group.
            for partial in (a+b[:1],a+b[:-1],b+a[:1],b+a[:-1],a+b+a,
                            b+a+b,a[:-1]+b,a+b+b[-1:],a+a[1:]+b):
                combined(dump(3,partial),good_q,-1)
            for index in range(4):
                invalid=bytearray(fs(100,10))
                struct.pack_into('=i',invalid,len(invalid)-16+4*index,1)
                combined(good_s,dump(2,[bytes(invalid),fs(200,20)]),-1)
            # Empty runs surrounded by unselected schedulers still validate
            # every child and the terminator of every scheduler name.
            foreign=[link(30),sch(30),children(300,301,302)]
            other=dump(2,[fs(300,30),fs(100,10),fs(301,30),fs(200,20),fs(302,30)])
            combined(dump(3,a+foreign+b),other,0)
            for size in (7,8,9,15,16,24,31,32,39,40,41,63,64,65):
                foreign_ids=list(range(300,300+size))
                combined(dump(3,a+foreign[:2]+[children(*foreign_ids)]+b),other,0)
                for pos in range(size):
                    bad=foreign_ids.copy()
                    bad[pos]=(0,100,200,65536)[pos%4]
                    combined(dump(3,a+foreign[:2]+[children(*bad)]+b),other,-1)
            for child in (0,100,200,65536):
                combined(dump(3,a+foreign[:2]+[children(300,child,302)]+b),other,-1)
            combined(dump(3,a+[link(30),sch(30,name=b'X'*16),children(300)]+b),other,-1)
            combined(dump(3,a+b+[b'\\x00']),other,-1)
            flow=record(8,bytes(8))
            run=[record(8,bytes(8),subtype=255,ident=0xffffffff)]*2048
            busy=dump(3,a+run+b+run)
            loaded=dump(2,[fs(100,10)]+run+[fs(200,20)]+run)
            combined(busy,loaded,0)
            # Exact final runs must still reject a damaged last header
            # even if the buffer length is a multiple of the flow ABI.
            for n in (1,4,64,128,1024):
                tail=[flow]*n
                combined(dump(3,a+b+tail),dump(2,[fs(100,10),fs(200,20)]+tail),0)
                for size in (0,len(flow)-1,len(flow)+1,65535):
                    tail[-1]=size.to_bytes(2,sys.byteorder)+flow[2:]
                    combined(dump(3,a+b+tail),good_q,-1)
                    combined(good_s,dump(2,[fs(100,10),fs(200,20)]+tail),-1)
            # A matching last lane cannot authorize a damaged earlier lane.
            # Exit via either lane of the final pair, including a real
            # second object and a truncated or wrong-length flow.
            for count in (1,3,5,7,15,31,63,255):
                prefix=[flow]*count
                combined(dump(3,a+prefix+b),dump(2,[fs(100,10)]+prefix+[fs(200,20)]),0)
                bad=prefix+[record(8,bytes(7))]
                combined(dump(3,a+bad+b),good_q,-1)
                combined(good_s,dump(2,[fs(100,10)]+bad+[fs(200,20)]),-1)
            for pos in range(7):
                group8=[flow]*8
                group8[pos]=record(8,bytes(7))
                combined(dump(3,a+group8+b),good_q,-1)
                combined(good_s,dump(2,[fs(100,10)]+group8+[fs(200,20)]),-1)
            for extra in ([record(7)]*2,[fs(300,30)]*2):
                combined(dump(3,a+foreign[:1]+extra+foreign[1:]+b),other,-1)
            for pos in range(4):
                for bad in (record(8,bytes(7)),record(8,bytes(9)),record(129,bytes(8))):
                    tail=[flow]*pos+[bad]+[flow]*(3-pos)
                    combined(dump(3,a+b+tail),loaded,-1)
                    combined(busy,dump(2,[fs(100,10),fs(200,20)]+tail),-1)
            # Force an exact tail before a second inventory object.
            for n in (2,4,6,8,10,16,18,24,40,48,56,64,66,68):
                tail=[flow]*n
                combined(dump(3,a+tail+b),dump(2,[fs(100,10)]+tail+[fs(200,20)]),0)
                combined(dump(3,a+tail+[link(20),sch(20,name=b'X'*16),children(200)]),loaded,-1)
                combined(busy,dump(2,[fs(100,10)]+tail+[fs(200,30)]),-1)
            for pos in (*range(130),255,1023,2047,*range(8192,8256),29999):
                prefix=[flow]*pos
                combined(dump(3,a+prefix+b),loaded,0)
                for bad in (record(8,bytes(7)),record(8,bytes(9)),record(129,bytes(8))):
                    damaged=prefix+[bad]+[flow]*64
                    combined(dump(3,a+damaged+b),loaded,-1)
                    combined(busy,dump(2,[fs(100,10)]+damaged+[fs(200,20)]),-1)
            for bad in (flow[:1],flow[:-1],record(8),record(8,bytes(9)),record(129)):
                combined(dump(3,a+run+b+run+[bad]),loaded,-1)
                combined(busy,dump(2,[fs(100,10)]+run+[fs(200,20),bad]),-1)
            combined(dump(3,[flow]+a+b),loaded,-1)
            combined(busy,dump(2,[flow,fs(100,10),fs(200,20)]),-1)
            combined(busy,dump(2,[fs(100,10)]+run+[fs(200,20),fs(300,10)]),-1)
            for bad in (fs(200,20,flags=1),fs(200,20,size=0),fs(200,20,loss=1)):
                # Invalid second queue must not publish even the valid first
                # scheduler rate or first queue's parameters.
                combined(good_s,dump(2,[fs(100,10),bad]),-1)
            combined(good_s,good_q[:-1],-1)
            combined(good_s[:-1],good_q,-1)

            check(dump(3,b+group(30,300)+a),dump(2,[fs(300,30),fs(200,20),fs(100,10)]),0)
            for bad in (a+a+b,a, [link(10),sch(10),children(100,101)]+b,
                        [link(10),sch(10),children(200)]+b,
                        [link(10),sch(11),children(100)]+b,
                        [link(10),sch(10,flags=1),children(100)]+b,
                        [link(10),sch(10,name=b'FIFO'),children(100)]+b,
                        [link(10,delay=1),sch(10),children(100)]+b,
                        [link(10),record(7),sch(10),children(100)]+b,
                        a+b+group(30,100),a+b+[record(130)]):
                check(dump(3,bad),good_q,-1)
            for bad in ([fs(100,20),fs(200,10)],[fs(100,10)],
                        [fs(100,10),fs(200,20),fs(101,10)],
                        [fs(100,10),fs(200,20),fs(100,30)],
                        [fs(100,10),fs(200,20),fs(200,20)]):
                check(good_s,dump(2,bad),-1)
            for n in range(len(good_s)):
                check(good_s[:n],good_q,-1)
            for n in range(len(good_q)):
                check(good_s,good_q[:n],-1)
            rng=Random(117)
            for _ in range(5000):
                s=bytearray(good_s)
                q=bytearray(good_q)
                target=rng.choice([s,q])
                for _ in range(3):
                    target[rng.randrange(len(target))]=rng.randrange(256)
                out=(ctypes.c_uint64*2)(99,98)
                result=fn(ctypes.create_string_buffer(bytes(s)),len(s),
                          ctypes.create_string_buffer(bytes(q)),len(q),ids,queues,out)
                self.assertIn(result,(-1,0))
                if result:
                    self.assertEqual(list(out),[99,98])
                else:
                    self.assertTrue(all(0<v<2**32 for v in out))

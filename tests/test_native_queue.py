"""Native queue configuration decoder and exact CLI parity."""
import ctypes
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_queue_shadow as queue

ROW=(50,0,0,100,0,0,0)
TEXT='q01000  50 sl. <dynamic> flows (0 buckets) sched 10 weight 100 lmax 0 pri 0 droptail'
LIVE=((10,20),(155.,30.),(('fq','1000','rule',TEXT),
    ('fq','2000','rule',TEXT.replace('01000','02000').replace('sched 10','sched 20'))))


def record(kind,body=b'',subtype=0,ident=0):
    return struct.pack('=HBBI',8+len(body),kind,subtype,ident)+body


def fs(q,s,flags=0,size=50,weight=100,loss=0):
    return record(2,struct.pack('=IIII9i',q,s,flags,0,size,weight,0,0,0,loss,0,0,0))


def dump(rows):
    body=b''.join(rows)
    return record(130,subtype=2,ident=8+len(body))+body


class QueueTests(unittest.TestCase):
    def test_cli_slot_and_byte_parameters(self):
        self.assertEqual(queue.cli_parameters(LIVE),(ROW[:6],ROW[:6]))
        for size,expected in (('8 KB',8192),('1500 B',1500)):
            signature=(*LIVE[2][0][:3],TEXT.replace('50 sl.',size))
            self.assertEqual(queue.cli_parameters((LIVE[0],LIVE[1],(signature,LIVE[2][1])))[0][:2],
                             (expected,1))
        for bad in (TEXT.replace('droptail','RED'),TEXT.replace('sl.','unknown'),
                    TEXT.replace('sched 10','sched 11')):
            with self.assertRaises(ValueError):
                queue.cli_parameters((LIVE[0],LIVE[1],((*LIVE[2][0][:3],bad),LIVE[2][1])))

    def test_native_wrapper_exact_flags_and_signed_values(self):
        lib=Mock()
        lib.asqm_queue_abi.return_value=1
        def read(d,u,dq,uq,out):
            self.assertEqual((d,u,dq,uq),(10,20,1000,2000))
            out[:]=ROW+ROW
            return 0
        lib.asqm_read_queues.side_effect=read
        reader=queue.QueueReader(lib)
        self.assertEqual(reader.collect((10,20),(1000,2000)),(ROW,ROW))
        self.assertEqual(queue.checked((8192,1,0,-1,0,0,8)),(8192,1,0,-1,0,0,8))
        for bad in ((50,0,0,100,0,0,8),(0,0,0,100,0,0,0),
                    (50,0,0,100,0,0,1),(50,0,0,-2,0,0,0)):
            with self.assertRaises(ValueError):
                queue.checked(bad)

    def test_compiled_queue_decoder_rejects_unexpected_parameters(self):
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'queues.so'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
                '-DASQM_QUEUE_FIXTURE','-I',str(ROOT/'tests/fixtures'),str(queue.SOURCE),
                '-o',str(lib)],capture_output=True,check=True,timeout=30)
            fn=ctypes.CDLL(str(lib)).fixture_queues
            fn.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_uint32),
                         ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_int64)]
            fn.restype=ctypes.c_int
            ids=(ctypes.c_uint32*2)(10,20)
            queues=(ctypes.c_uint32*2)(1000,2000)
            a,b=fs(1000,10),fs(2000,20)
            good=dump([a,b])
            def check(data,expected=None):
                out=(ctypes.c_int64*14)(*([99]*14))
                result=fn(ctypes.create_string_buffer(data),len(data),ids,queues,out)
                self.assertEqual(result,0 if expected is not None else -1)
                self.assertEqual(tuple(out),expected if expected is not None else (99,)*14)
            check(good,ROW+ROW)
            check(dump([fs(3000,30),b,a]),ROW+ROW)
            check(dump([fs(1000,10,flags=8,size=8192,weight=-1),b]),
                  (8192,1,0,-1,0,0,8)+ROW)
            for bad in ([a,a,b],[a],[fs(1000,20),b],[a,b,fs(3000,10)],
                        [fs(1000,10,flags=1),b],[fs(1000,10,flags=32),b],
                        [fs(1000,10,loss=1),b],[fs(1000,10,size=0),b],
                        [fs(1000,10,weight=-2),b],[a,b,record(99)]):
                check(dump(bad))
            for n in range(len(good)):
                check(good[:n])

"""FQ-CoDel exact parameter parity and compiled decoder regressions."""
import ctypes
from contextlib import contextmanager
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_fq_shadow as fq

ROW=(5000,100000,1,1492,1024,1024)
TEXT='target 5ms interval 100ms quantum 1492 limit 1024 flows 1024 ECN'
LIVE=((10,20),(155.,30.),((TEXT,'100'),(TEXT,'200')))


class FqTests(unittest.TestCase):
    def test_cli_exact_fields_and_units(self):
        self.assertEqual(fq.cli_parameters(LIVE),(ROW,ROW))
        self.assertEqual(fq.micros('1.25ms'),1250)
        self.assertEqual(fq.micros('2.5fs'),2500000)
        self.assertEqual(fq.micros('9us'),9)
        for value in ('0.1us','nanms','1e5us','1s','1','-1ms','1.0000001ms'):
            with self.assertRaises(ValueError):
                fq.micros(value)
        for text in (TEXT+' extra',TEXT.replace('1492','0'),TEXT.replace('1024 flows','20481 flows'),
                     TEXT.replace('ECN','unknown'),TEXT.replace('5ms','0ms')):
            with self.assertRaises(ValueError):
                fq.cli_parameters((LIVE[0],LIVE[1],((text,'100'),(TEXT,'200'))))

    def test_exact_fractional_units_and_asymmetric_queues(self):
        for value,expected in [('1.000001fs',1000001),('5.001000ms',5001),('9.000000us',9)]:
            self.assertEqual(fq.micros(value),expected)
        for value in ('0.000001ms','1.000001us','1.ms','1.0ms '):
            with self.assertRaises(ValueError):
                fq.micros(value)
        other=TEXT.replace('5ms','5.001ms').replace('ECN','NoECN')
        self.assertEqual(fq.cli_parameters((*LIVE[:2],((TEXT,'100'),(other,'200')))),
                         (ROW,(5001,100000,0,1492,1024,1024)))

    def test_cached_decode_still_observes_every_change_and_io_failure(self):
        lib=Mock()
        lib.asqm_fq_abi.return_value=1
        values=list(ROW+ROW)
        def read(first,second,out):
            out[:]=values
            return 0
        lib.asqm_read_fq.side_effect=read
        reader=fq.FqReader(lib)
        before=reader.collect((10,20))
        self.assertIs(reader.collect((10,20)),before)
        self.assertIs(before[0],before[1])
        for i in range(12):
            values[i]=fq.BOUNDS[i%6][1]+1
            with self.assertRaises(ValueError):
                reader.collect((10,20))
            values[i]=ROW[i%6]
        values[6]+=1
        self.assertEqual(reader.collect((10,20))[1][0],5001)
        lib.asqm_read_fq.side_effect=lambda *args:-1
        with self.assertRaises(ValueError):
            reader.collect((10,20))
        self.assertEqual(lib.asqm_read_fq.call_count,16)
        self.assertIsNone(reader.local.last)
        lib.asqm_read_fq.side_effect=read
        values[:]=ROW+ROW
        for i in range(6):
            pos=i+6
            values[pos]=0 if i==2 else ROW[i]+1
            pair=reader.collect((10,20))
            self.assertEqual(pair,(ROW,tuple(values[6:])))
            values[pos]=ROW[i]

    def test_partial_success_after_valid_pair_cannot_reuse_a_word(self):
        lib=Mock()
        lib.asqm_fq_abi.return_value=1
        missing=None
        def read(a,b,out):
            for i,v in enumerate(ROW*2):
                if i!=missing:
                    out[i]=v
            return 0
        lib.asqm_read_fq=read
        reader=fq.FqReader(lib)
        for i in range(12):
            missing=None
            self.assertEqual(reader.collect((10,20)),(ROW,ROW))
            missing=i
            with self.assertRaises(ValueError):
                reader.collect((10,20))

    def test_wrapper_and_pair_validation(self):
        lib=Mock()
        lib.asqm_fq_abi.return_value=1
        def read(first,second,out):
            self.assertEqual((first,second),(10,20))
            out[:]=ROW+ROW
            return 0
        lib.asqm_read_fq.side_effect=read
        reader=fq.FqReader(lib)
        self.assertEqual(reader.collect((10,20)),(ROW,ROW))
        for bad in ((10,10),(0,20),(True,20),(10,65536)):
            with self.assertRaises(ValueError):
                reader.collect(bad)
        lib.asqm_read_fq.assert_called_once()
        lib.asqm_fq_abi.return_value=2
        with self.assertRaises(ValueError):
            fq.FqReader(lib)

    def test_compiled_decoder_rejects_bad_metadata_and_parameters(self):
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'fq.so'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
                '-DASQM_FQ_FIXTURE','-I',str(ROOT/'tests/fixtures'),str(fq.SOURCE),'-o',str(lib)],
                capture_output=True,check=True,timeout=30)
            handle=ctypes.CDLL(str(lib))
            fn=handle.fixture_fq
            fn.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint64)]
            fn.restype=ctypes.c_int
            def record(row=ROW,length=112,kind=130,subtype=139,version=12500000,name=b'FQ_CODEL',sid=10):
                return struct.pack('=HBBI16sI4x10q',length,kind,subtype,version,name,sid,*row,0,0,0,0)
            def check(raw,valid=False):
                out=(ctypes.c_uint64*6)(*([99]*6))
                self.assertEqual(fn(ctypes.create_string_buffer(raw),len(raw),10,out),0 if valid else -1)
                self.assertEqual(tuple(out),ROW if valid else (99,)*6)
            good=record()
            check(good,True)
            for n in range(len(good)):
                check(good[:n])
            for kwargs in (dict(length=111),dict(kind=129),dict(subtype=138),dict(version=1),
                           dict(name=b'FIFO'),dict(name=b'FQ_CODELx'),dict(sid=20)):
                check(record(**kwargs))
            for i,(lo,hi) in enumerate(fq.BOUNDS):
                for value in (lo-1,hi+1,-2**63,2**63-1):
                    row=list(ROW)
                    row[i]=value
                    check(record(tuple(row)))

    def test_shadow_requires_exact_parameters_and_unchanged_epoch(self):
        for kind in ('ok','params','snapshot','route','state','lease'):
            with self.subTest(kind=kind):
                @contextmanager
                def lease():
                    if kind=='lease':
                        raise BlockingIOError('fixture')
                    yield lambda:None
                state=dict(ok=True,fingerprint='a'*64)
                snapshots=[LIVE]*5
                if kind=='snapshot':
                    snapshots[-1]=(LIVE[0],LIVE[1],((TEXT.replace('1492','1514'),'100'),(TEXT,'200')))
                routes=['b'*64]*5
                if kind=='route':
                    routes[-1]='c'*64
                reader=Mock()
                reader.collect.side_effect=[(ROW,ROW),((5001,*ROW[1:]),ROW) if kind=='params' else (ROW,ROW)]
                with patch.object(fq.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(fq.acceptance,'stopped_observation',side_effect=[state,dict(state,ok=False) if kind=='state' else state]), \
                        patch.object(fq.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(fq.subprocess,'run') as compile,patch.object(fq.ctypes,'CDLL'), \
                        patch.object(fq,'FqReader',return_value=reader), \
                        patch.object(fq.sqm,'route_identity',side_effect=routes), \
                        patch.object(fq.sqm,'snapshot',side_effect=snapshots):
                    result=fq.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])
                if kind=='lease':
                    compile.assert_not_called()
                    reader.collect.assert_not_called()

"""Compile native C filter/decoder fixture; no device access on any platform."""
import ctypes as c
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
from passive_bpf_filter import handshake_filter
from test_passive_ipv4 import LOCAL,packet
from test_passive_bpf_filter import evaluate


class Insn(c.Structure):
    _fields_=[('code',c.c_uint16),('jt',c.c_uint8),('jf',c.c_uint8),('k',c.c_uint32)]


class Record(c.Structure):
    _fields_=[('sec',c.c_uint64),('nsec',c.c_uint32),('len',c.c_uint32),
              ('data',c.c_ubyte*120)]


class NativeBPFFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler=shutil.which('cc')
        if compiler is None:
            raise unittest.SkipTest('C compiler unavailable')
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        library=Path(tmp.name)/'fixture.so'
        subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
            '-fvisibility=hidden','-DASQM_BPF_FIXTURE',
            str(ROOT/'contrib/experimental/native_passive_bpf.c'),'-o',str(library)],
            check=True,capture_output=True,timeout=30)
        cls.lib=c.CDLL(str(library))
        cls.lib.asqm_bpf_abi.restype=c.c_uint32
        cls.lib.asqm_bpf_filter.argtypes=[c.c_char_p,c.c_uint,c.POINTER(Insn),c.c_size_t]
        cls.lib.asqm_bpf_decode.argtypes=[c.c_char_p,c.c_size_t,c.c_char_p,c.c_uint,
                                        c.POINTER(Record),c.c_size_t]
        cls.lib.asqm_bpf_filter_layout.argtypes=[c.c_char_p,c.c_uint,c.c_uint,c.POINTER(Insn),c.c_size_t]
        cls.lib.asqm_bpf_decode_layout.argtypes=[c.c_char_p,c.c_size_t,c.c_char_p,c.c_uint,c.c_uint,
                                               c.POINTER(Record),c.c_size_t]
        cls.lib.asqm_bpf_fixture_header.restype=c.c_size_t
        cls.lib.asqm_bpf_fixture_align.argtypes=[c.c_size_t]
        cls.lib.asqm_bpf_fixture_align.restype=c.c_size_t

    def encoded(self,data,sec=1,nsec=0,*,cap=None,original=None,hdr=None,pad=True):
        h=self.lib.asqm_bpf_fixture_header()
        length=h if hdr is None else hdr
        head=struct.pack('=qQIIH',sec,nsec,len(data) if cap is None else cap,
                         len(data) if original is None else original,length)
        result=head+b'\0'*max(0,length-len(head))+data
        return result+b'\0'*(self.lib.asqm_bpf_fixture_align(len(result))-len(result)) if pad else result

    def decode(self,data,out=1,capacity=128,layout=0):
        rows=(Record*128)()
        c.memset(c.byref(rows),0xa5,c.sizeof(rows))
        before=bytes(rows)
        count=self.lib.asqm_bpf_decode_layout(data,len(data),LOCAL,out,layout,rows,capacity)
        if count<0:
            self.assertEqual(bytes(rows),before)
        return count,rows

    def test_exact_instruction_parity(self):
        self.assertEqual(self.lib.asqm_bpf_abi(),2)
        for local in (LOCAL,bytes((10,0,0,1)),bytes((223,255,255,255))):
            for out in (0,1):
                rows=(Insn*64)()
                n=self.lib.asqm_bpf_filter(local,out,rows,64)
                self.assertEqual(tuple((v.code,v.jt,v.jf,v.k) for v in rows[:n]),
                                 handshake_filter(local,'out' if out else 'in'))
        rows=(Insn*64)()
        self.assertEqual(self.lib.asqm_bpf_filter(LOCAL,2,rows,64),-1)
        self.assertEqual(self.lib.asqm_bpf_filter(LOCAL,1,rows,63),-1)

    def test_batch_decode_exact_and_final_unpadded(self):
        one=packet()
        two=packet(tcp_options=b'\x01'*4)
        n,rows=self.decode(self.encoded(one,nsec=20)+self.encoded(two,nsec=30,pad=False))
        self.assertEqual(n,2)
        self.assertEqual([(v.sec,v.nsec,bytes(v.data[:v.len])) for v in rows[:n]],
                         [(1,20,one),(1,30,two)])
        self.assertEqual(bytes(rows[0].data[rows[0].len:]),b'\0'*(120-len(one)))
        self.assertEqual(self.decode(self.encoded(packet(incoming=True)),out=0)[0],1)
        self.assertEqual(self.decode(b'')[0],0)

    def test_refuse_partial_malformed_and_payload_without_partial_output(self):
        good=self.encoded(packet(),nsec=20)
        invalid=[self.encoded(packet(),nsec=19),self.encoded(packet(),sec=-1),
                 self.encoded(packet(),nsec=1000000000),
                 self.encoded(packet(),cap=65535),self.encoded(packet(),original=41),
                 self.encoded(packet(),hdr=1),self.encoded(packet(),hdr=65),
                 self.encoded(packet(payload=b'x')),self.encoded(packet(incoming=True)),
                 self.encoded(packet(fragment=1)),good[:-7],b'x']
        for bad in invalid:
            with self.subTest(size=len(bad)):
                self.assertEqual(self.decode(good+bad)[0],-1)
        self.assertEqual(self.decode(good*2,capacity=1)[0],-1)
        self.assertEqual(self.decode(b'x'*16385)[0],-1)


    def test_dlt_null_filter_and_decoder_exact_scope(self):
        prefix=struct.pack('=I',2)
        for out in (0,1):
            insns=(Insn*64)()
            count=self.lib.asqm_bpf_filter_layout(LOCAL,out,4,insns,64)
            self.assertTrue(0<count<=64)
            program=tuple((v.code,v.jt,v.jf,v.k) for v in insns[:count])
            for ip in range(0,41,4):
                for tcp in range(0,41,4):
                    raw=packet(incoming=not out,ip_options=b'\x01'*ip,tcp_options=b'\x01'*tcp)
                    frame=prefix+raw
                    self.assertEqual(evaluate(program,frame),len(frame))
                    n,rows=self.decode(self.encoded(frame),out=out,layout=4)
                    self.assertEqual(n,1)
                    self.assertEqual(bytes(rows[0].data[:rows[0].len]),raw)
                    for bad in (struct.pack('=I',28)+raw,raw,frame+b'x',frame[:-1]):
                        self.assertEqual(evaluate(program,bad),0)
                        self.assertEqual(self.decode(self.encoded(bad),out=out,layout=4)[0],-1)
        self.assertEqual(self.decode(self.encoded(prefix+packet()),layout=5)[0],-1)


    def test_null_filter_mutations_match_raw_filter_and_refuse_payload(self):
        from random import Random
        from passive_ipv4 import IPv4Handshake
        prefix=struct.pack('=I',2)
        parser=IPv4Handshake(LOCAL,b'z'*32)
        rng=Random(2617)
        for out in (0,1):
            insns=(Insn*64)()
            count=self.lib.asqm_bpf_filter_layout(LOCAL,out,4,insns,64)
            program=tuple((v.code,v.jt,v.jf,v.k) for v in insns[:count])
            raw=packet(incoming=not out,ip_options=b'\x01'*4,tcp_options=b'\x01'*8)
            for i in range(len(raw)):
                for v in (0,1,16,64,128,255):
                    changed=raw[:i]+bytes([v])+raw[i+1:]
                    expected=len(changed)+4 if parser.normalize(changed,'out' if out else 'in') is not None else 0
                    self.assertEqual(evaluate(program,prefix+changed),expected)
            for _ in range(300):
                changed=bytes(rng.randrange(256) for _ in range(rng.randrange(128)))
                self.assertEqual(evaluate(program,prefix+changed),0)
            frame=prefix+packet(incoming=not out,payload=b'x')
            self.assertEqual(evaluate(program,frame),0)
            good=self.encoded(prefix+raw)
            self.assertEqual(self.decode(good+self.encoded(frame),out=out,layout=4)[0],-1)
            for i in range(4):
                bad=bytearray(prefix)
                bad[i]^=1
                self.assertEqual(evaluate(program,bytes(bad)+raw),0)
                self.assertEqual(self.decode(self.encoded(bytes(bad)+raw),out=out,layout=4)[0],-1)


    def test_classic_ecn_exact_flags_in_both_native_layouts(self):
        for layout in (0,4):
            prefix=struct.pack('=I',2) if layout else b''
            for out in (0,1):
                rows=(Insn*64)()
                count=self.lib.asqm_bpf_filter_layout(LOCAL,out,layout,rows,64)
                self.assertTrue(0<count<=64)
                program=tuple((v.code,v.jt,v.jf,v.k) for v in rows[:count])
                for flags in range(256):
                    data=packet(incoming=not out,flags=flags,tcp_options=b'\x01'*8)
                    frame=prefix+data
                    allowed=flags in ((2,194) if out else (18,82))
                    self.assertEqual(evaluate(program,frame),len(frame) if allowed else 0)
                    self.assertEqual(self.decode(self.encoded(frame),out=out,layout=layout)[0],
                                     1 if allowed else -1)
                data=packet(incoming=not out,flags=194 if out else 82,payload=b'x')
                self.assertEqual(evaluate(program,prefix+data),0)
                self.assertEqual(self.decode(self.encoded(prefix+data),out=out,layout=layout)[0],-1)


    def test_empty_decode_keeps_output_untouched_and_partial_records_zeroed(self):
        count,rows=self.decode(b'')
        self.assertEqual(count,0)
        self.assertEqual(bytes(rows),b'\xa5'*c.sizeof(rows))
        count,rows=self.decode(self.encoded(packet()))
        self.assertEqual(count,1)
        self.assertFalse(any(bytes(rows[0].data[rows[0].len:])))
        self.assertEqual(bytes(rows[1]),b'\xa5'*c.sizeof(Record))

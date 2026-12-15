"""Offline classic BPF subset evaluator and parser parity fixtures."""
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import passive_bpf_filter as bpf
from passive_ipv4 import IPv4Handshake
from test_passive_ipv4 import LOCAL,REMOTE,packet


def evaluate(program,data):
    # Independent small interpreter for only the emitted instructions.
    # Out-of-bounds classic BPF loads reject the entire packet.
    a=x=pc=0
    mem=[0]*16
    for _ in range(64):
        code,jt,jf,k=program[pc]
        pc+=1
        if code in (0x20,0x28,0x30,0x40,0x48,0x50,0xb1):
            size={0x20:4,0x28:2,0x30:1,0x40:4,0x48:2,0x50:1,0xb1:1}[code]
            start=k+(x if code in (0x40,0x48,0x50) else 0)
            if start+size>len(data):
                return 0
            v=int.from_bytes(data[start:start+size],'big')
            if code==0xb1:
                x=(v&15)*4
            else:
                a=v
        elif code==0x80:
            a=len(data)
        elif code==0x60:
            a=mem[k]
        elif code==0x61:
            x=mem[k]
        elif code==0x02:
            mem[k]=a
        elif code==0x54:
            a&=k
        elif code==0x74:
            a>>=k
        elif code==0x64:
            a=(a<<k)&0xffffffff
        elif code==0x14:
            a=(a-k)&0xffffffff
        elif code==0x04:
            a=(a+k)&0xffffffff
        elif code==0x0c:
            a=(a+x)&0xffffffff
        elif code in (0x15,0x1d,0x35,0x25,0x45):
            condition={0x15:a==k,0x1d:a==x,0x35:a>=k,0x25:a>k,0x45:bool(a&k)}[code]
            pc+=jt if condition else jf
        elif code==0x16:
            return a
        elif code==0x06:
            return k
        else:
            raise AssertionError('Unexpected filter instruction')
    raise AssertionError('Filter did not terminate')


class PassiveBPFFilterTests(unittest.TestCase):
    def setUp(self):
        self.parser=IPv4Handshake(LOCAL,b'z'*32)
        self.programs={d:bpf.handshake_filter(LOCAL,d) for d in ('in','out')}

    def parity(self,data):
        for d,program in self.programs.items():
            expected=len(data) if self.parser.normalize(data,d) is not None else 0
            self.assertEqual(evaluate(program,data),expected)

    def test_supported_header_lengths_and_directions(self):
        for incoming in (True,False):
            for ip in range(0,41,4):
                for tcp in range(0,41,4):
                    data=packet(incoming=incoming,ip_options=b'\x01'*ip,tcp_options=b'\x01'*tcp)
                    self.parity(data)
                    self.assertEqual(evaluate(self.programs['in' if incoming else 'out'],data),len(data))

    def test_malformed_and_payload_cases(self):
        for incoming in (True,False):
            for kwargs in (dict(fragment=0x2000),dict(fragment=0x8000),dict(fragment=1),
                           dict(payload=b'x'),dict(flags=130),dict(flags=16),
                           dict(ports=(0,443)),dict(ports=(12345,0)),
                           dict(remote=LOCAL),dict(remote=bytes((127,0,0,1))),
                           dict(remote=bytes((224,0,0,1))),dict(protocol=17),dict(local=REMOTE)):
                data=packet(incoming=incoming,**kwargs)
                self.parity(data)
                self.assertEqual(evaluate(self.programs['in' if incoming else 'out'],data),0)
            data=packet(incoming=incoming,ip_options=b'\x01'*8,tcp_options=b'\x01'*20)
            for n in range(len(data)):
                self.parity(data[:n])
            self.parity(data+b'x')

    def test_every_single_byte_mutation_and_bounded_random_inputs(self):
        for incoming in (True,False):
            data=packet(incoming=incoming,ip_options=b'\x01'*4,tcp_options=b'\x01'*8)
            for i in range(len(data)):
                for byte in (0,1,5,15,16,64,128,255):
                    self.parity(data[:i]+bytes([byte])+data[i+1:])
        rng=random.Random(12345)
        for _ in range(1000):
            self.parity(bytes(rng.randrange(256) for _ in range(rng.randrange(160))))

    def test_program_is_forward_only_and_accepts_at_most_header_length(self):
        for program in self.programs.values():
            self.assertLessEqual(len(program),64)
            self.assertEqual(program[-1],(0x06,0,0,0))
            for i,(code,jt,jf,k) in enumerate(program):
                if code in (0x15,0x1d,0x35,0x25,0x45):
                    self.assertTrue(all(i< i+1+offset<len(program) for offset in (jt,jf)))
            self.assertEqual(sum(code==0x16 for code,_,_,_ in program),1)

    def test_invalid_scope(self):
        for address,direction in ((LOCAL,'both'),(b'', 'in'),
                                  (bytes((127,0,0,1)),'out'),(LOCAL,True)):
            with self.assertRaises(ValueError):
                bpf.handshake_filter(address,direction)


    def test_all_tcp_flag_combinations_preserve_parser_parity(self):
        for incoming in (False,True):
            for flags in range(256):
                data=packet(incoming=incoming,flags=flags,tcp_options=b'\x01'*8)
                self.parity(data)
                self.assertEqual(evaluate(self.programs['in' if incoming else 'out'],data),
                                 len(data) if flags in ((18,82) if incoming else (2,194)) else 0)

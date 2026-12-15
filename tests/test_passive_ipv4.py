"""Synthetic packet parser tests; no device, sockets or native operations."""
import struct
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
from passive_ipv4 import IPv4Handshake
from passive_rtt import HandshakeRTT

LOCAL=bytes((192,0,2,10))
REMOTE=bytes((198,51,100,20))


def packet(*,incoming=False,flags=None,seq=99,ack=None,ip_options=b'',tcp_options=b'',
           payload=b'',fragment=0,protocol=6,remote=REMOTE,local=LOCAL,ports=(12345,443)):
    src,dst=(remote,local) if incoming else (local,remote)
    sport,dport=ports[::-1] if incoming else ports
    ihl=20+len(ip_options)
    thl=20+len(tcp_options)
    header=struct.pack('!BBHHHBBH4s4s',0x40|ihl//4,0,ihl+thl+len(payload),
                       0,fragment,64,protocol,0,src,dst)
    tcp=struct.pack('!HHIIBBHHH',sport,dport,seq,
                    (100 if incoming else 0) if ack is None else ack,
                    thl//4<<4,(18 if incoming else 2) if flags is None else flags,0,0,0)
    return header+ip_options+tcp+tcp_options+payload


class PassiveIPv4Tests(unittest.TestCase):
    def setUp(self):
        self.parser=IPv4Handshake(LOCAL,b'a'*32)

    def test_direction_pair_and_options(self):
        syn=self.parser.normalize(packet(ip_options=b'\x01'*4,tcp_options=b'\x01'*12),'out')
        reply=self.parser.normalize(packet(incoming=True),'in')
        self.assertEqual(syn[0],reply[0])
        self.assertEqual(syn[1:],('syn',99))
        self.assertEqual(reply[1:],('syn_ack',100))
        tracker=HandshakeRTT()
        tracker.observe(1.,*syn)
        tracker.observe(1.02,*reply)
        self.assertEqual(tracker.summary(1.03)['median_ms'],20.)
        self.assertNotEqual(syn[0],IPv4Handshake(LOCAL,b'b'*32).normalize(packet(),'out')[0])

    def test_fragments_data_and_unsupported_flags_rejected(self):
        for kwargs in (dict(fragment=0x2000),dict(fragment=1),dict(fragment=0x8000),
                       dict(payload=b'secret'),dict(flags=16),dict(flags=3),
                       dict(flags=66),dict(flags=130),dict(ack=10),dict(protocol=17),dict(ports=(0,443))):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(self.parser.normalize(packet(**kwargs),'out'))
        self.assertIsNotNone(self.parser.normalize(packet(fragment=0x4000),'out'))

    def test_wrong_direction_endpoints_and_flow_do_not_match(self):
        self.assertIsNone(self.parser.normalize(packet(),'in'))
        self.assertIsNone(self.parser.normalize(packet(incoming=True),'out'))
        self.assertIsNone(self.parser.normalize(packet(local=REMOTE),'out'))
        self.assertIsNone(self.parser.normalize(packet(remote=LOCAL),'out'))
        self.assertIsNone(self.parser.normalize(packet(remote=bytes((224,0,0,1))),'out'))
        self.assertNotEqual(self.parser.normalize(packet(),'out')[0],
                            self.parser.normalize(packet(incoming=True,ports=(12346,443)),'in')[0])
        with self.assertRaises(ValueError):
            self.parser.normalize(packet(),'unknown')

    def test_every_truncation_and_malformed_header(self):
        valid=packet(ip_options=b'\x01'*8,tcp_options=b'\x01'*20)
        for n in range(len(valid)):
            self.assertIsNone(self.parser.normalize(valid[:n],'out'))
        for offset,value in ((0,0x65),(0,0x44),(0,0x4f),(2,255),(28+12,0x41),(28+12,0x51)):
            bad=bytearray(valid)
            bad[offset]=value
            self.assertIsNone(self.parser.normalize(bytes(bad),'out'))
        self.assertIsNone(self.parser.normalize(valid+b'\x00','out'))

    def test_invalid_epoch_and_nonbytes(self):
        for local,key in ((b'',b'a'*32),(LOCAL,b''),(bytes((127,0,0,1)),b'a'*32)):
            with self.assertRaises(ValueError):
                IPv4Handshake(local,key)
        self.assertIsNone(self.parser.normalize(bytearray(packet()),'out'))


    def test_classic_ecn_flags_exhaustive_and_pairing(self):
        for incoming in (False,True):
            for flags in range(256):
                parsed=self.parser.normalize(packet(incoming=incoming,flags=flags),
                                             'in' if incoming else 'out')
                self.assertEqual(parsed is not None,flags in ((18,82) if incoming else (2,194)))
        tracker=HandshakeRTT()
        tracker.observe(1.,*self.parser.normalize(packet(flags=194),'out'))
        tracker.observe(1.025,*self.parser.normalize(packet(incoming=True,flags=82),'in'))
        self.assertEqual(tracker.summary(1.1)['median_ms'],25.)
        for incoming,flags in ((False,194),(True,82)):
            data=packet(incoming=incoming,flags=flags,payload=b'x')
            self.assertIsNone(self.parser.normalize(data,'in' if incoming else 'out'))

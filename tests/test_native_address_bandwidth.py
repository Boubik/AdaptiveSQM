"""Native address and bandwidth shadow regressions; no real kernel calls."""
import ctypes
from contextlib import contextmanager
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_address_shadow as address
import native_bandwidth_shadow as bandwidth

PPP='pppoe0: flags=8051\n    inet 192.0.2.2 --> 192.0.2.1 netmask 0xffffffff\n'
ETH='    inet 192.0.2.2 netmask 0xffffff00 broadcast 192.0.2.255\n'


class AddressTests(unittest.TestCase):
    def test_cli_parity_and_unsupported_attributes(self):
        expected=bytes([192,0,2,2,255,255,255,255,192,0,2,1,0,0,0,0,1])
        self.assertEqual(address.cli_addresses(PPP),(expected,))
        self.assertEqual(address.cli_addresses(ETH)[0][-1],2)
        self.assertEqual(address.cli_addresses(PPP+ETH),address.cli_addresses(ETH+PPP))
        for bad in ('',PPP+PPP,PPP.replace('0xffffffff','0x100000000'),
                    PPP.replace('192.0.2.2','192.0.2.02'),PPP.strip()+' vhid 1\n',
                    PPP.strip()+' broadcast 192.0.2.255\n'):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                address.cli_addresses(bad)

    def test_warm_address_rechecks_kernel_and_never_resurrects_short_rows(self):
        library=Mock()
        library.asqm_address_abi.return_value=1
        row=address.cli_addresses(PPP)[0]
        changed=address.cli_addresses(PPP.replace('192.0.2.1 ','192.0.2.8 '))[0]
        self.assertNotEqual(row,changed)
        observations=iter([(7,row),(7,row),(8,row),(8,changed),(8,changed[:-1]),(0,row)])
        def read(name,index,count,buf,capacity):
            self.assertEqual(name,b'pppoe0')
            number,data=next(observations)
            if number:
                index._obj.value=number
            count._obj.value=1
            buf[:len(data)]=data
            return 0
        library.asqm_read_addresses.side_effect=read
        reader=address.AddressReader(library)
        first=reader.collect('pppoe0')
        self.assertIs(first,reader.collect('pppoe0'))
        self.assertEqual(reader.collect('pppoe0'),(8,(row,)))
        self.assertEqual(reader.collect('pppoe0'),(8,(changed,)))
        for name in ('pppoe0','pppoe0','pppoe0\x00',True):
            with self.assertRaises(ValueError):
                reader.collect(name)
        self.assertEqual(library.asqm_read_addresses.call_count,6)
        self.assertEqual(first,(7,(row,)))

    def test_compiled_c_address_fixture_no_partial_results(self):
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'address.so'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
                '-DASQM_ADDRESS_FIXTURE','-I',str(ROOT/'tests/fixtures'),
                str(address.SOURCE),'-o',str(lib)],capture_output=True,check=True,timeout=30)
            handle=ctypes.CDLL(str(lib))
            handle.fixture_mode.argtypes=[ctypes.c_uint]
            handle.fixture_mode.restype=None
            handle.fixture_frees.restype=ctypes.c_uint
            reader=address.AddressReader(handle)
            handle.fixture_mode(0)
            self.assertEqual(reader.collect('pppoe0'),(7,address.cli_addresses(PPP)))
            for mode in range(1,10):
                with self.subTest(mode=mode):
                    handle.fixture_mode(mode)
                    index=ctypes.c_uint32(99)
                    count=ctypes.c_uint32(99)
                    buf=(ctypes.c_uint8*17)(*([99]*17))
                    self.assertNotEqual(reader.read(b'pppoe0',ctypes.byref(index),
                        ctypes.byref(count),buf,1),0)
                    self.assertEqual((index.value,count.value,bytes(buf)),(99,99,bytes([99]*17)))
                    self.assertEqual(handle.fixture_frees(),0 if mode in (1,2) else 1)
            for mode,flag in ((10,2),(11,0)):
                handle.fixture_mode(mode)
                self.assertEqual(reader.collect('pppoe0')[1][0][-1],flag)

    def test_address_shadow_refuses_parity_or_epoch_change(self):
        for kind in ('ok','peer','index','cli','route','state'):
            with self.subTest(kind=kind):
                @contextmanager
                def lease():
                    yield lambda:None
                state=dict(ok=True,fingerprint='a'*64)
                rows=address.cli_addresses(PPP)
                other=address.cli_addresses(PPP.replace('192.0.2.1 ','192.0.2.3 '))
                reader=Mock()
                reader.collect.side_effect=[(7,rows),(8 if kind=='index' else 7,other if kind=='peer' else rows)]
                cli=[PPP]*4
                if kind=='cli': cli[-1]=PPP.replace('192.0.2.1 ','192.0.2.3 ')
                routes=['c'*64]*5
                if kind=='route': routes[-1]='d'*64
                with patch.object(address.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(address.acceptance,'stopped_observation',side_effect=[state,dict(state,ok=False) if kind=='state' else state]), \
                        patch.object(address.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(address.subprocess,'run'),patch.object(address.ctypes,'CDLL'), \
                        patch.object(address,'AddressReader',return_value=reader), \
                        patch.object(address.sqm,'route_identity',side_effect=routes), \
                        patch.object(address.sqm,'snapshot',return_value=((10,20),(155.,30.),('d','u'))), \
                        patch.object(address.sqm,'wan_interface_observation',side_effect=cli):
                    result=address.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])


class BandwidthTests(unittest.TestCase):
    def test_fixed_abi_and_exact_unsigned_bandwidth(self):
        lib=Mock()
        lib.asqm_bandwidth_abi.return_value=1
        lib.asqm_bandwidth_bits.return_value=32
        def read(a,b,out):
            self.assertEqual((a,b),(10,20))
            out[:]=[2**32-1,30000000]
            return 0
        lib.asqm_read_bandwidth.side_effect=read
        reader=bandwidth.BandwidthReader(lib)
        self.assertEqual(reader.collect((10,20))['bps'],[2**32-1,30000000])
        for ids in ((10,10),(0,20),(10,65536),(True,20),[10,20]):
            with self.assertRaises(ValueError):
                reader.collect(ids)
        lib.asqm_read_bandwidth.assert_called_once()
        lib.asqm_read_bandwidth.side_effect=None
        lib.asqm_read_bandwidth.return_value=-1
        with self.assertRaises(ValueError):
            reader.collect((10,20))
        lib.asqm_bandwidth_bits.return_value=16
        with self.assertRaises(ValueError):
            bandwidth.BandwidthReader(lib)

    def test_exact_bandwidth_drift_even_with_same_cli_rounding_refused(self):
        for kind in ('ok','drift','snapshot','state','route'):
            with self.subTest(kind=kind):
                @contextmanager
                def lease():
                    yield lambda:None
                state=dict(ok=True,fingerprint='a'*64)
                live=((10,20),(1500.,30.),('d','u'))
                snapshots=[live]*5
                if kind=='snapshot': snapshots[-1]=(live[0],(1501.,30.),live[2])
                routes=['b'*64]*5
                if kind=='route': routes[-1]='d'*64
                reader=Mock(bits=32)
                row=dict(schema=1,ids=[10,20],bps=[1500000000,30000000],bandwidth_bits=32)
                reader.collect.side_effect=[row,dict(row,bps=[1500000001,30000000]) if kind=='drift' else row]
                with patch.object(bandwidth.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(bandwidth.acceptance,'stopped_observation',side_effect=[state,dict(state,ok=False) if kind=='state' else state]), \
                        patch.object(bandwidth.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(bandwidth.subprocess,'run'),patch.object(bandwidth.ctypes,'CDLL'), \
                        patch.object(bandwidth,'BandwidthReader',return_value=reader), \
                        patch.object(bandwidth.sqm,'route_identity',side_effect=routes), \
                        patch.object(bandwidth.sqm,'snapshot',side_effect=snapshots):
                    result=bandwidth.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])

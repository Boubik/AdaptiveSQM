"""Native route shadow and actual compiled synthetic reply decoder."""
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
import native_route_shadow as shadow


class RouteShadowTests(unittest.TestCase):
    def test_wrapper_marshals_only_fixed_ipv4_lookup(self):
        lib=Mock()
        lib.asqm_route_abi.return_value=1
        def read(target,index,has,gw):
            self.assertEqual(bytes(target),bytes([1,1,1,1]))
            ctypes.cast(index,ctypes.POINTER(ctypes.c_uint32))[0]=7
            ctypes.cast(has,ctypes.POINTER(ctypes.c_uint8))[0]=1
            gw[:]=[192,0,2,1]
            return 0
        lib.asqm_route_lookup.side_effect=read
        reader=shadow.RouteReader(lib,lambda index:'pppoe0' if index==7 else '')
        self.assertEqual(reader.collect('1.1.1.1'),('pppoe0','192.0.2.1',7))
        for bad in ('::1','1.1.1.01','1.1.1.1;','',True,None):
            with self.assertRaises(ValueError):
                reader.collect(bad)
        lib.asqm_route_lookup.assert_called_once()
        targets=('1.1.1.1','8.8.8.8','9.9.9.9')
        def batch(buf,index,flags,gateways):
            self.assertEqual(bytes(buf),bytes([1]*4+[8]*4+[9]*4))
            ctypes.cast(index,ctypes.POINTER(ctypes.c_uint32))[0]=7
            flags[:]=[1,0,flag]
            gateways[:]=[192,0,2,1]+[0]*4+[192,0,2,3]
            return 0
        lib.asqm_route_batch.side_effect=batch
        flag=1
        self.assertEqual(reader.collect_set(targets),tuple(('pppoe0',g,7) for g in ('192.0.2.1','','192.0.2.3')))
        for bad in (targets[:2],targets[:2]+('::1',),(targets[0],)*3):
            with self.assertRaises(ValueError):
                reader.collect_set(bad)
        lib.asqm_route_batch.assert_called_once()
        first=reader.collect_set(targets)
        self.assertIs(reader.collect_set(targets),first)
        self.assertEqual(lib.asqm_route_batch.call_count,3)
        for flag in (0,2):
            with self.assertRaises(ValueError):
                reader.collect_set(targets)
        lib.asqm_route_abi.return_value=2
        with self.assertRaises(ValueError):
            shadow.RouteReader(lib)

    def test_batch_scratch_isolated_and_failed_reads_cannot_replay(self):
        lib=Mock()
        lib.asqm_route_abi.return_value=1
        pointers=[]
        def batch(buf,index,flags,gateways):
            pointers.append(ctypes.addressof(gateways))
            self.assertEqual(bytes(gateways),bytes(12))
            if mode=='missing':
                return 0
            ctypes.cast(index,ctypes.POINTER(ctypes.c_uint32))[0]=7
            if mode=='partial':
                return 0
            flags[:]=[1,1,1]
            gateways[:]=bytes([192,0,2,1])*3
            return -1 if mode=='failed' else 0
        lib.asqm_route_batch.side_effect=batch
        name=Mock(return_value='pppoe0')
        reader=shadow.RouteReader(lib,name)
        targets=('1.1.1.1','8.8.8.8','9.9.9.9')
        mode='normal'
        first=reader.collect_set(targets)
        for mode in ('failed','missing','partial'):
            with self.assertRaises(ValueError):
                reader.collect_set(targets)
        mode='normal'
        name.return_value='pppoe1'
        self.assertNotEqual(first,reader.collect_set(targets))
        self.assertEqual(len(set(pointers)),1)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as pool:
            self.assertEqual(pool.submit(reader.collect_set,targets).result()[0][0],'pppoe1')
        self.assertNotEqual(pointers[-1],pointers[0])

    def test_batch_cache_checks_last_gateway_and_fresh_interface_index(self):
        targets=('1.1.1.1','8.8.8.8','9.9.9.9')
        lib=Mock()
        lib.asqm_route_abi.return_value=1
        def batch(buf,index,flags,gateways):
            ctypes.cast(index,ctypes.POINTER(ctypes.c_uint32))[0]=ifindex
            flags[:]=[1,1,1]
            gateways[:]=bytes([192,0,2,1])*2+bytes([192,0,2,last])
            return 0
        lib.asqm_route_batch.side_effect=batch
        reader=shadow.RouteReader(lib,lambda n:'pppoe0')
        ifindex,last=7,1
        original=reader.collect_set(targets)
        self.assertIs(reader.collect_set(targets),original)
        last=2
        self.assertEqual(reader.collect_set(targets)[2],('pppoe0','192.0.2.2',7))
        ifindex=8
        self.assertEqual(reader.collect_set(targets)[2],('pppoe0','192.0.2.2',8))
        self.assertEqual(lib.asqm_route_batch.call_count,4)

    def test_cli_fields_are_unique(self):
        with patch.object(shadow.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.1\n'):
            self.assertEqual(shadow.cli_route('1.1.1.1'),('pppoe0','192.0.2.1'))
        for bad in ('gateway: 192.0.2.1','interface: pppoe0\ninterface: pppoe0',
                    'interface: pppoe0\ngateway: a b'):
            with patch.object(shadow.sqm,'run',return_value=bad),self.assertRaises(ValueError):
                shadow.cli_route('1.1.1.1')

    def test_stopped_shadow_requires_exact_all_target_parity(self):
        for kind in ('ok','gateway','index','cli_drift','source','route'):
            with self.subTest(kind=kind):
                held=[]
                @contextmanager
                def lease():
                    held.append(True)
                    try:
                        yield lambda:self.assertTrue(held)
                    finally:
                        held.pop()
                state=dict(ok=True,fingerprint='a'*64)
                after=dict(state,fingerprint='b'*64) if kind=='source' else state
                expected=('pppoe0','192.0.2.1')
                native=[(*expected,7)]*3
                if kind=='gateway':
                    native[1]=('pppoe0','192.0.2.2',7)
                if kind=='index':
                    native[1]=(*expected,8)
                cli=[expected]*6
                if kind=='cli_drift':
                    cli[-1]=('pppoe0','192.0.2.2')
                routes=['c'*64]*3
                if kind=='route':
                    routes[-1]='d'*64
                reader=Mock()
                reader.collect_set.return_value=tuple(native)
                with patch.object(shadow.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(shadow.acceptance,'stopped_observation',side_effect=[state,after]), \
                        patch.object(shadow.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(shadow.subprocess,'run'), \
                        patch.object(shadow.ctypes,'CDLL'), \
                        patch.object(shadow,'RouteReader',return_value=reader), \
                        patch.object(shadow,'cli_route',side_effect=cli), \
                        patch.object(shadow.sqm,'TARGETS',('1.1.1.1','8.8.8.8','9.9.9.9')), \
                        patch.object(shadow.sqm,'IFACE','pppoe0'), \
                        patch.object(shadow.sqm,'snapshot',return_value=((10,20),(155.,30.),('d','u'))), \
                        patch.object(shadow.sqm,'route_identity',side_effect=routes):
                    result=shadow.collect(1)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])
                self.assertFalse(held)
                if kind=='ok':
                    self.assertEqual(result['lookups_per_sample'],3)
                    self.assertEqual(result['subprocesses_per_native_lookup'],0)

    def test_compiled_decoder_rejects_truncation_and_unrelated_replies(self):
        compiler=shutil.which('cc')
        if not compiler:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'route.so'
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',
                '-fPIC','-shared','-DASQM_ROUTE_FIXTURE','-I',str(ROOT/'tests/fixtures'),
                str(shadow.SOURCE),'-o',str(lib)],capture_output=True,check=True,timeout=30)
            handle=ctypes.CDLL(str(lib))
            # Immediate, delayed, POLLERR, truncated, expired and timed out.
            self.assertEqual([handle.fixture_receive(i) for i in range(6)],
                             [101,112,11,1,1,11])
            batch=handle.asqm_route_batch
            batch.argtypes=[ctypes.c_void_p]*4
            targets=bytes(range(12))
            handle.fixture_wrap()
            for mode,counts in enumerate((113,100,112,113,111,111,112,113,112,112,113,113,113)):
                handle.fixture_batch(mode)
                index=ctypes.c_uint32(99)
                flags=(ctypes.c_uint8*3)(99,99,99)
                gateways=(ctypes.c_uint8*12)(*([99]*12))
                self.assertEqual(batch(targets,ctypes.byref(index),flags,gateways),-1 if mode else 0)
                self.assertEqual(handle.fixture_counts(),counts)
                self.assertEqual(index.value,99 if mode else 7)
                self.assertEqual(list(flags),[99 if mode else 1]*3)
                self.assertEqual(bytes(gateways),bytes([99]*12) if mode else targets)
            for i,j in ((0,4),(0,8),(4,8)):
                duplicate=bytearray(targets)
                duplicate[j:j+4]=targets[i:i+4]
                handle.fixture_batch(0)
                self.assertEqual(batch(bytes(duplicate),ctypes.byref(index),flags,gateways),-1)
                self.assertEqual(handle.fixture_counts(),0)
                self.assertEqual((index.value,bytes(flags),bytes(gateways)),(99,b'c'*3,b'c'*12))
            one=handle.asqm_route_lookup
            one.argtypes=batch.argtypes
            args=[targets,ctypes.byref(index),flags,gateways]
            handle.fixture_batch(12)
            for i in range(4):
                self.assertEqual(one(*(args[:i]+[None]+args[i+1:])),-1)
            self.assertEqual(handle.fixture_counts(),0)
            self.assertEqual(one(*args),-1)
            self.assertEqual(handle.fixture_counts(),111)
            self.assertEqual((index.value,bytes(flags),bytes(gateways)),(99,b'c'*3,b'c'*12))
            handle.fixture_batch(0)
            self.assertEqual(one(*args),0)
            self.assertEqual((index.value,flags[0],bytes(gateways[:4])),(7,1,targets[:4]))
            decode=handle.fixture_decode
            decode.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int32,ctypes.c_int32,
                ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint8),
                ctypes.POINTER(ctypes.c_uint8)]
            decode.restype=ctypes.c_int
            def sa(addr):
                return bytes([16,2,0,0,*addr])+bytes(8)
            def message(flags=3,addrs=19,index=7,pid=123,seq=9,error=0,
                        dl_index=7,gateway_family=2,extra=b''):
                link=struct.pack('=BBHBBBB',14,18,dl_index,0,6,0,0)+b'pppoe0'+bytes(2)
                gw=bytearray(sa([192,0,2,1]))
                gw[1]=gateway_family
                body=sa([1,1,1,1])+(bytes(gw) if addrs&2 else b'')+link+extra
                return struct.pack('=HBBHHiiiiiI',32+len(body),5,4,index,0,
                    flags,addrs,pid,seq,error,0)+body
            def check(data,expected,has_gateway=1):
                index=ctypes.c_uint32(99)
                has=ctypes.c_uint8(99)
                gw=(ctypes.c_uint8*4)(9,9,9,9)
                buf=ctypes.create_string_buffer(data)
                result=decode(buf,len(data),123,9,ctypes.byref(index),ctypes.byref(has),gw)
                self.assertEqual(result,expected)
                if expected==0:
                    self.assertEqual((index.value,has.value,bytes(gw)),
                        (7,has_gateway,bytes([192,0,2,1]) if has_gateway else bytes(4)))
                else:
                    self.assertEqual((index.value,has.value,bytes(gw)),(99,99,bytes([9]*4)))
            good=message()
            check(good,0)
            check(message(flags=1,addrs=17),0,0)
            check(message(pid=124),1)
            check(message(seq=10),1)
            for bad in (message(flags=0),message(flags=11),message(flags=4099),
                        message(index=8),message(dl_index=0),message(error=3),
                        message(gateway_family=18),message(addrs=19|256),
                        message(addrs=17),message(extra=b'xx')):
                check(bad,-1)
            for length in range(len(good)):
                check(good[:length],-1)
            # Mutated length fields and sockaddr sizes must not escape bounds.
            for offset in (0,1,32,48,64,65,69,70,71):
                for value in ((0,255) if offset==69 else (0,1,255)):
                    bad=bytearray(good)
                    bad[offset]=value
                    if bad!=good:
                        check(bytes(bad),-1)
            # Additional bounded mutation corpus: accepted replies have
            # complete outputs; refusals leave every output unchanged.
            from random import Random
            rng=Random(117)
            for _ in range(5000):
                bad=bytearray(good)
                for _ in range(3):
                    bad[rng.randrange(len(bad))]=rng.randrange(256)
                data=bytes(bad[:rng.randrange(len(bad)+1)] if rng.randrange(2) else bad)
                index=ctypes.c_uint32(99)
                has=ctypes.c_uint8(99)
                gw=(ctypes.c_uint8*4)(9,9,9,9)
                result=decode(ctypes.create_string_buffer(data),len(data),123,9,
                              ctypes.byref(index),ctypes.byref(has),gw)
                self.assertIn(result,(-1,0,1))
                if result==0:
                    self.assertGreater(index.value,0)
                    self.assertIn(has.value,(0,1))
                    if not has.value:
                        self.assertEqual(bytes(gw),bytes(4))
                else:
                    self.assertEqual((index.value,has.value,bytes(gw)),(99,99,bytes([9]*4)))

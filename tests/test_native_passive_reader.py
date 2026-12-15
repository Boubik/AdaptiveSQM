"""Mocked native BPF owner; no device, privileges or live packet access."""
import ctypes
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import native_passive_reader as native
from test_passive_ipv4 import LOCAL,packet

S=1000000000


class ReaderTests(unittest.TestCase):
    def library(self):
        lib=Mock()
        lib.asqm_bpf_abi.return_value=2
        def open_fd(interface,local,out,size,layout):
            ctypes.cast(layout,ctypes.POINTER(ctypes.c_uint32))[0]=4
            ctypes.cast(size,ctypes.POINTER(ctypes.c_uint32))[0]=16384
            return 20+out
        lib.asqm_bpf_open.side_effect=open_fd
        def read(fd,size,local,out,layout,rows,capacity,drops):
            ctypes.cast(drops,ctypes.POINTER(ctypes.c_uint32))[0]=0
            return 0
        lib.asqm_bpf_read.side_effect=read
        return lib

    def test_fixed_native_scope_and_unsigned_record(self):
        lib=self.library()
        reader=native.NativeReader(lib,'pppoe0',LOCAL)
        handle=reader.acquire(1)
        self.assertEqual(handle,(21,16384,4))
        self.assertEqual(lib.asqm_bpf_open.call_args.args[:3],(b'pppoe0',LOCAL,1))
        data=packet()
        def read(fd,size,local,out,layout,rows,capacity,drops):
            rows[0].sec=1
            rows[0].nsec=20
            rows[0].len=len(data)
            rows[0].data[:len(data)]=data
            return 1
        lib.asqm_bpf_read.side_effect=read
        self.assertEqual(reader.collect(handle,1),(((S+20,data),),0))
        lib.asqm_bpf_read.side_effect=None
        lib.asqm_bpf_read.return_value=129
        with self.assertRaises(ValueError):
            reader.collect(handle,1)

    def test_descriptor_cleanup_on_partial_open_or_guard_failure(self):
        for failure in ('open','guard'):
            lib=self.library()
            if failure=='open':
                original=lib.asqm_bpf_open.side_effect
                lib.asqm_bpf_open.side_effect=lambda i,a,d,s,l:original(i,a,d,s,l) if d==0 else -1
            guard=Mock(side_effect=[None,ValueError('changed source')]) if failure=='guard' else Mock()
            with patch.object(native.platform,'system',return_value='FreeBSD'), \
                    patch.object(native.os,'geteuid',return_value=0), \
                    patch.object(native.os,'close') as close:
                with self.assertRaises(ValueError):
                    with native.open_pair(lib,'pppoe0',LOCAL,guard):
                        self.fail('unexpected capture')
            self.assertEqual([call.args[0] for call in close.call_args_list],
                             [20] if failure=='open' else [20,21])

    def fixture(self):
        reader=Mock()
        close=Mock()
        clock=Mock(side_effect=[S,2*S,2*S+1000000])
        random=iter((b'e'*16,b'z'*32))
        pair=native.Pair(reader,((20,16384,4),(21,16384,4)),LOCAL,Mock(),
                         clock=clock,close=close,random_bytes=lambda n:next(random))
        self.assertEqual(pair.datalink,'null')
        return reader,close,pair

    def test_drain_both_directions_and_discard_pre_epoch(self):
        reader,close,pair=self.fixture()
        reader.collect.side_effect=[
            (((S-1,packet(incoming=True)),(2*S-10000000,packet(incoming=True))),0),
            ((),0),(((2*S-30000000,packet()),),0),((),0)]
        row=pair.collect()
        self.assertTrue(row['ok'])
        self.assertEqual(row['rtt']['median_ms'],20.)
        self.assertEqual(row['accepted_headers'],2)
        self.assertEqual([call.args[1] for call in reader.collect.call_args_list],[0,0,1,1])
        close.assert_not_called()
        pair.close()
        pair.close()
        self.assertEqual([call.args[0] for call in close.call_args_list],[20,21])

    def test_drain_budget_and_drops_close_pair(self):
        for kind in ('busy','drops','error'):
            reader,close,pair=self.fixture()
            if kind=='busy':
                reader.collect.return_value=(((S+1,packet(incoming=True)),),0)
            elif kind=='drops':
                reader.collect.return_value=((),1)
            else:
                reader.collect.side_effect=OSError('fixture')
            with self.assertRaises((ValueError,OSError)):
                pair.collect()
            self.assertTrue(pair.closed)
            self.assertLessEqual(reader.collect.call_count,native.MAX_READS_PER_DIRECTION)
            self.assertEqual([call.args[0] for call in close.call_args_list],[20,21])

    def test_invalid_platform_no_library_or_descriptor(self):
        lib=self.library()
        with patch.object(native.platform,'system',return_value='Linux'):
            with self.assertRaises(ValueError):
                with native.open_pair(lib,'pppoe0',LOCAL,lambda:None):
                    self.fail('unexpected capture')
        lib.asqm_bpf_abi.assert_not_called()


    def test_open_failure_codes_and_unknown_values(self):
        for code,label in list(native.OPEN_FAILURES.items())+[(-999,'bpf_unknown')]:
            lib=self.library()
            lib.asqm_bpf_open.side_effect=None
            lib.asqm_bpf_open.return_value=code
            reader=native.NativeReader(lib,'pppoe0',LOCAL)
            with patch.object(native.os,'close') as close:
                with self.assertRaises(native.CaptureOpenError) as caught:
                    reader.acquire(0)
                self.assertEqual(caught.exception.code,label)
                close.assert_not_called()


    def test_datalink_change_closes_both_descriptors(self):
        lib=self.library()
        original=lib.asqm_bpf_open.side_effect
        def opened(i,a,d,s,l):
            fd=original(i,a,d,s,l)
            ctypes.cast(l,ctypes.POINTER(ctypes.c_uint32))[0]=4*d
            return fd
        lib.asqm_bpf_open.side_effect=opened
        with patch.object(native.platform,'system',return_value='FreeBSD'), \
                patch.object(native.os,'geteuid',return_value=0), \
                patch.object(native.os,'close') as close:
            with self.assertRaises(ValueError):
                with native.open_pair(lib,'pppoe0',LOCAL,lambda:None):
                    self.fail('unexpected capture')
        self.assertEqual([c.args[0] for c in close.call_args_list],[20,21])


    def test_invalid_descriptor_metadata_is_closed_before_use(self):
        lib=self.library()
        original=lib.asqm_bpf_open.side_effect
        def opened(i,a,d,s,l):
            fd=original(i,a,d,s,l)
            ctypes.cast(l,ctypes.POINTER(ctypes.c_uint32))[0]=99
            return fd
        lib.asqm_bpf_open.side_effect=opened
        reader=native.NativeReader(lib,'pppoe0',LOCAL)
        with patch.object(native.os,'close') as close:
            with self.assertRaises(ValueError):
                reader.acquire(0)
            close.assert_called_once_with(20)
        for handle,out in (((20,16384,99),0),((20,0,4),0),((1,16384,4),0),
                           ((20,16384,4),True),((20,16384),0)):
            with self.assertRaises(ValueError):
                reader.collect(handle,out)
        lib.asqm_bpf_read.assert_not_called()


    def test_native_read_failure_categories_refuse_partial_results(self):
        for code,label in list(native.READ_FAILURES.items())+[(-999,'bpf_read_unknown')]:
            lib=self.library()
            reader=native.NativeReader(lib,'pppoe0',LOCAL)
            lib.asqm_bpf_read.side_effect=None
            lib.asqm_bpf_read.return_value=code
            with self.assertRaises(native.CaptureReadError) as caught:
                reader.collect((20,16384,4),0)
            self.assertEqual(caught.exception.code,label)

    def test_merge_fault_is_terminal_and_does_not_publish_stale_aggregate(self):
        reader,close,pair=self.fixture()
        reader.collect.side_effect=[(((2*S-10000000,packet(incoming=True)),),0),
                                    ((),0),(((2*S-10000000,packet()),),0),((),0)]
        with self.assertRaises(native.CaptureReadError) as caught:
            pair.collect()
        self.assertEqual(caught.exception.code,'capture_merge')
        self.assertTrue(pair.closed)
        self.assertEqual([c.args[0] for c in close.call_args_list],[20,21])
        with self.assertRaises(ValueError):
            pair.collect()
        self.assertEqual(reader.collect.call_count,4)


    def test_reusable_storage_never_exposes_previous_headers_or_aliases(self):
        lib=self.library()
        reader=native.NativeReader(lib,'pppoe0',LOCAL)
        addresses=[]
        original=packet()
        changed=packet(seq=200)
        def read(fd,size,local,out,layout,rows,capacity,drops):
            addresses.append(ctypes.addressof(rows))
            if len(addresses)==2:
                return 0
            data=original if len(addresses)==1 else changed
            rows[0].sec=1
            rows[0].nsec=20
            rows[0].len=len(data)
            rows[0].data[:len(data)]=data
            return 1
        lib.asqm_bpf_read.side_effect=read
        first=reader.collect((20,16384,4),1)
        self.assertFalse(any(bytes(reader._rows)))
        self.assertEqual(reader.collect((20,16384,4),1),((),0))
        self.assertEqual(reader.collect((20,16384,4),1)[0][0][1],changed)
        self.assertEqual(first[0][0][1],original)
        self.assertEqual(len(set(addresses)),1)
        self.assertFalse(any(bytes(reader._rows)))
        reader._reading=True
        with self.assertRaises(native.CaptureReadError):
            reader.collect((20,16384,4),1)
        self.assertEqual(len(addresses),3)


    def test_readiness_is_only_hint_and_timeout_still_drains_both(self):
        import select
        for events in ([],[(20,select.POLLIN)],[(20,select.POLLIN),(21,select.POLLIN)]):
            reader,close,pair=self.fixture()
            poll=Mock()
            poll.poll.return_value=events
            reader.collect.return_value=((),0)
            self.assertEqual(pair.wait_readable(500,poll_factory=lambda:poll),bool(events))
            poll.poll.assert_called_once_with(500)
            self.assertEqual([c.args for c in poll.register.call_args_list],
                             [(20,select.POLLIN),(21,select.POLLIN)])
            reader.collect.assert_not_called()
            row=pair.collect()
            self.assertTrue(row['ok'])
            self.assertEqual([c.args[1] for c in reader.collect.call_args_list],[0,1])
            close.assert_not_called()

    def test_readiness_fault_closes_pair_before_any_packet_read(self):
        import select
        for events in ([(20,select.POLLHUP)],[(20,select.POLLIN|select.POLLERR)],
                       [(99,select.POLLIN)],[(20,select.POLLIN)]*2,OSError('fixture')):
            reader,close,pair=self.fixture()
            poll=Mock()
            if isinstance(events,Exception):
                poll.poll.side_effect=events
            else:
                poll.poll.return_value=events
            with self.assertRaises(native.CaptureReadError) as caught:
                pair.wait_readable(250,poll_factory=lambda:poll)
            self.assertEqual(caught.exception.code,'capture_wait')
            self.assertTrue(pair.closed)
            reader.collect.assert_not_called()
            self.assertEqual([c.args[0] for c in close.call_args_list],[20,21])

    def test_readiness_real_pipe_without_network(self):
        import os
        reader,_,pair=self.fixture()
        a,b=os.pipe()
        c,d=os.pipe()
        try:
            pair.handles=((a,16384,4),(c,16384,4))
            self.assertFalse(pair.wait_readable(250))
            os.write(d,b'x')
            self.assertTrue(pair.wait_readable(250))
            reader.collect.assert_not_called()
        finally:
            for fd in (a,b,c,d):
                os.close(fd)

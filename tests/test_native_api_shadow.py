"""Offline shadow report and native CLI parser checks. No native execution."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
from contextlib import contextmanager, nullcontext
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_api_shadow as shadow
import adaptive_sqm as sqm


class NativeShadowTests(unittest.TestCase):
    def test_counter_bracket_requires_unique_valid_epoch(self):
        row=dict(schema=1,ifindex=7,counters=[120,240])
        self.assertEqual(shadow.counters(row,(100,200),(140,280)),7)
        for invalid in (dict(row,ifindex=True),dict(row,counters=[99,240]),
                        dict(row,counters=[120,281]),dict(row,counters=[120,True]),
                        dict(row,counters=[2**64,240]),dict(row,private='bad')):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                shadow.counters(invalid,(100,200),(140,280))

    def test_exact_bandwidth_and_display_rounding_are_distinct(self):
        row=dict(schema=1,ids=[10,20],bps=[1500000000,30000000],bandwidth_bits=32)
        exact=shadow.bandwidth(row,(10,20),(1500.,30.))
        self.assertTrue(exact['cli_exact'])
        rounded=shadow.bandwidth(dict(row,bps=[1500200000,30000400]),(10,20),(1500.,30.))
        self.assertFalse(rounded['cli_exact'])
        self.assertEqual(rounded['maximum_rounding_bps'],200000)
        for invalid in (dict(row,bps=[1500600000,30000000]),
                        dict(row,bps=[1500000000,30000600]),
                        dict(row,bps=[2**32,30000000]),dict(row,ids=[20,10]),
                        dict(row,bandwidth_bits=16),dict(row,bps=[True,30000000])):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                shadow.bandwidth(invalid,(10,20),(1500.,30.))

    def test_decoder_rejects_invalid_size_schema_and_duplicates(self):
        for data in (b'',b'x'*1025,b'{"schema":true}',b'{"schema":1,"schema":1}',
                     b'{"schema":2}',b'[]',b'\xff'):
            with self.subTest(data=data[:30]),self.assertRaises(ValueError):
                shadow.decode(data)
        self.assertEqual(shadow.decode(b'{"schema":1}'),{'schema':1})

    def test_unverified_stopped_state_never_compiles_or_reads_native(self):
        with patch.object(shadow.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                patch.object(shadow.acceptance,'stopped_observation',return_value={'ok':False}), \
                patch.object(shadow.subprocess,'run') as run:
            self.assertFalse(shadow.collect(5)['ok'])
            run.assert_not_called()


    def test_shadow_lease_failure_never_compiles(self):
        with patch.object(shadow.acceptance,'stopped_lease',side_effect=BlockingIOError), \
                patch.object(shadow.subprocess,'run') as run:
            self.assertFalse(shadow.collect(5)['ok'])
            run.assert_not_called()

    def test_shadow_keeps_lease_and_rejects_sub_display_drift(self):
        for drift in (False,True):
            held=[]
            @contextmanager
            def lease():
                held.append(True)
                try:
                    yield lambda:self.assertTrue(held)
                finally:
                    held.pop()
            state={'ok':True,'fingerprint':'a'*64}
            live=((10,20),(1500.,30.),('down','up'))
            counter=dict(schema=1,ifindex=7,counters=[120,240])
            rate=dict(schema=1,ids=[10,20],bps=[1500000000,30000000],bandwidth_bits=32)
            changed=dict(rate,bps=[1500200000,30000000]) if drift else rate
            responses=[({'schema':1,'ok':True},1.),(counter,1.),(rate,1.),
                       (counter,1.),(changed,1.)]
            def run(argv,**kwargs):
                self.assertTrue(held)
                self.assertEqual(Path(argv[-3]).read_bytes(),b'fixture')
            def invoke(*args):
                self.assertTrue(held)
                return responses.pop(0)
            def observe(_verify):
                self.assertTrue(held)
                return state
            with patch.object(shadow.acceptance,'stopped_lease',side_effect=lease), \
                    patch.object(shadow.acceptance,'stopped_observation',side_effect=observe), \
                    patch.object(shadow,'read_source',return_value=b'fixture'), \
                    patch.object(shadow.subprocess,'run',side_effect=run), \
                    patch.object(shadow,'invoke',side_effect=invoke), \
                    patch.object(sqm,'snapshot',return_value=live), \
                    patch.object(sqm,'run'), \
                    patch.object(sqm,'parse_counters',side_effect=[(100,200),(140,280)]*2):
                result=shadow.collect(2)
            self.assertEqual(result['ok'],not drift)
            self.assertFalse(result['production_authorization'])
            self.assertFalse(held)

    def test_source_under_untrusted_parent_is_not_compiled(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Keep the outer temporary directory private. TMPDIR may be trusted.
            parent=Path(tmp)/'untrusted'
            parent.mkdir()
            path=parent/'probe.c'
            path.write_text('fixture')
            path.chmod(0o600)
            for mode in (0o720,0o702):
                parent.chmod(mode)
                self.assertEqual(parent.stat().st_mode & 0o777,mode)
                with patch.object(shadow.os,'open') as opened:
                    with self.assertRaisesRegex(ValueError,'Unsafe native shadow source directory'):
                        shadow.read_source(path)
                    opened.assert_not_called()


class NativeTextValidationTests(unittest.TestCase):
    def test_counters_accept_one_link_row_and_reject_ambiguous_or_invalid(self):
        header='Name Mtu Network Address Ibytes Obytes\n'
        valid='pppoe0 1492 <Link#7> - 100 200\n'
        self.assertEqual(sqm.parse_counters(header+valid,'pppoe0'),(100,200))
        self.assertEqual(sqm.parse_counter_link(header+valid,'pppoe0'),(7,(100,200)))
        for bad in ('0','4294967296','７','+7','7_0'):
            with self.assertRaises(ValueError):
                sqm.parse_counter_link(header+valid.replace('#7','#'+bad),'pppoe0')
        with self.assertRaises(ValueError):
            sqm.parse_counters(header+valid.replace('100','１００'),'pppoe0')
        for data in ('',header,header+valid+valid,header.replace('Obytes','Ibytes')+valid,
                     header+valid.replace('100','-1'),header+valid.replace('100',str(2**64)),
                     header+valid.replace('100','1e3'),header+valid.replace('200','-'),
                     header+valid.replace('<Link#7>','<Link#x>')):
            with self.subTest(data=data),self.assertRaises(ValueError):
                sqm.parse_counters(data,'pppoe0')

    def test_only_ping_and_netstat_discard_unused_stderr(self):
        import subprocess
        with patch.object(sqm.subprocess,'check_output',return_value='ok') as call:
            for path,stream in (('/sbin/ping',subprocess.DEVNULL),('/usr/bin/netstat',subprocess.DEVNULL),
                                ('/sbin/route',subprocess.PIPE),('/sbin/ipfw',subprocess.PIPE)):
                self.assertEqual(sqm.run(path),'ok')
                self.assertEqual(call.call_args.kwargs['stderr'],stream)
            call.side_effect=subprocess.CalledProcessError(1,['netstat'])
            with self.assertRaises(subprocess.CalledProcessError):
                sqm.run('/usr/bin/netstat')

    def test_duplicate_or_missing_route_fields_are_terminal_not_wan_pause(self):
        for route in ('gateway: 192.0.2.1\n',
                      'interface: pppoe0\ninterface: pppoe0\n',
                      'interface: other\ninterface: pppoe0\n',
                      'interface: pppoe0\ninterface: other trailing\n',
                      'interface: pppoe0\ngateway: \n',
                      'interface: pppoe0\ngateway: 192.0.2.1\ngateway: 192.0.2.2\n'):
            with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                    side_effect=['inet 192.0.2.4 netmask 0xffffffff\n',route]):
                with self.assertRaises(ValueError) as exc:
                    sqm.route_identity()
                self.assertNotIsInstance(exc.exception,sqm.RouteUnavailable)

    def test_valid_route_identity_is_stable_and_wrong_interface_is_typed(self):
        args=['inet 192.0.2.4 netmask 0xffffffff\n']+[
            'gateway: 192.0.2.1\ninterface: pppoe0\n']*3
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',side_effect=args*2):
            self.assertEqual(sqm.route_identity(),sqm.route_identity())
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                side_effect=[args[0],'interface: igb0\n']):
            with self.assertRaises(sqm.RouteUnavailable) as exc:
                sqm.route_identity()
            self.assertEqual(exc.exception.reason,'probe_route_mismatch')


class BaselineWindowTests(unittest.TestCase):
    def test_sorted_window_matches_original_quantile_with_eviction_and_duplicates(self):
        from collections import deque
        from random import Random
        from trusted_measurements import BaselineWindow, Collector
        rng=Random(61215)
        for size in (1,5,600):
            window=BaselineWindow(size)
            original=deque(maxlen=size)
            for i in range(1800):
                if i==901:
                    window.clear()
                    original.clear()
                value=rng.randrange(0,500)/10
                window.append(value)
                original.append(value)
                self.assertEqual(len(window),len(original))
                self.assertEqual(Collector.base(window),Collector.base(original))
            self.assertEqual(list(window),list(original))

    def test_invalid_values_never_change_window(self):
        from trusted_measurements import BaselineWindow
        window=BaselineWindow(3)
        window.extend([1.,2.,3.])
        for bad in (True,-1.,float('nan'),float('inf'),60001,10**400):
            with self.assertRaises(ValueError):
                window.append(bad)
            self.assertEqual(list(window),[1.,2.,3.])
            self.assertEqual(window.percentile(),1.)


class CompilerDiagnosticTests(unittest.TestCase):
    def test_fixed_categories_never_export_compiler_text(self):
        import subprocess
        for diagnostic,expected in (
                (b'/private/path: fatal error: header file not found','missing_header'),
                (b'error: no member named private_field','missing_member'),
                (b'error: use of undeclared identifier private_name','undeclared_identifier'),
                (b'error: comparison of integers of different signedness','signedness'),
                (b'error: unused function [-Wunused-function]','unused_declaration'),
                (b'error: incompatible pointer types','type_mismatch'),
                (b'undefined symbol: private_name','link_failure'),
                (b'private unrecognized message','compiler_rejected')):
            exc=subprocess.CalledProcessError(1,['private'],stderr=diagnostic)
            self.assertEqual(shadow.compile_failure(exc),expected)
        self.assertEqual(shadow.compile_failure(subprocess.TimeoutExpired('private',30)),
                         'compiler_timeout')
        self.assertEqual(shadow.compile_failure(FileNotFoundError('private')),
                         'compiler_unavailable')
        self.assertEqual(shadow.compile_failure(subprocess.CalledProcessError(
            1,[],stderr=b'x'*16384+b'no member named')),'compiler_rejected')

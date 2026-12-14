"""Offline shadow report and native CLI parser checks. No native execution."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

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
        with patch.object(shadow.acceptance,'stopped_state',return_value={'ok':False}), \
                patch.object(shadow.subprocess,'run') as run:
            self.assertFalse(shadow.collect(5)['ok'])
            run.assert_not_called()


class NativeTextValidationTests(unittest.TestCase):
    def test_counters_accept_one_link_row_and_reject_ambiguous_or_invalid(self):
        header='Name Mtu Network Address Ibytes Obytes\n'
        valid='pppoe0 1492 <Link#7> - 100 200\n'
        self.assertEqual(sqm.parse_counters(header+valid,'pppoe0'),(100,200))
        for data in ('',header,header+valid+valid,header.replace('Obytes','Ibytes')+valid,
                     header+valid.replace('100','-1'),header+valid.replace('100',str(2**64)),
                     header+valid.replace('100','1e3'),header+valid.replace('200','-'),
                     header+valid.replace('<Link#7>','<Link#x>')):
            with self.subTest(data=data),self.assertRaises(ValueError):
                sqm.parse_counters(data,'pppoe0')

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

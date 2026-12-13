"""Read-only WAN discovery and diagnostics; all system calls mocked."""
import argparse
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch
import adaptive_sqm as sqm
import supervise


def rules(iface='igc0'):
    return (f'60001 queue 10000 ip from any to any in via {iface} // synthetic SQM_DOWN_QUEUE\n'
            f'60002 queue 10001 ip from any to any out via {iface} // synthetic SQM_UP_QUEUE\n')


def route(iface='igc0'):
    return f' gateway: 192.0.2.1\n interface: {iface}\n'


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.old_iface = sqm.IFACE
        self.addCleanup(setattr, sqm, 'IFACE', self.old_iface)

    def test_auto_ethernet_or_pppoe(self):
        for iface in ('igc0', 'pppoe0', 'vtnet0'):
            with patch.object(sqm, 'run', side_effect=[rules(iface)] + [route(iface)]*3) as run:
                self.assertEqual(sqm.select_interface('auto'), iface)
                self.assertEqual(run.call_count, 4)
                self.assertEqual(run.call_args_list[0].args, ('/sbin/ipfw', 'list'))

    def test_reject_mixed_routes(self):
        with patch.object(sqm, 'run', side_effect=[rules(), route(), route('igc1')]):
            with self.assertRaisesRegex(ValueError, 'probe routes'):
                sqm.discover_interface()

    def test_reject_mismatched_rules(self):
        bad = rules().replace('out via igc0', 'out via igc1')
        with patch.object(sqm, 'run', return_value=bad) as run:
            with self.assertRaisesRegex(ValueError, 'different interfaces'):
                sqm.discover_interface()
            self.assertEqual(run.call_count, 1)

    def test_reject_ambiguous_or_missing_rules(self):
        for bad in ('', rules()+rules('igc1')):
            with patch.object(sqm, 'run', return_value=bad):
                with self.assertRaisesRegex(ValueError, 'exactly one'):
                    sqm.discover_interface()

    def test_explicit_interface(self):
        with patch.object(sqm, 'run') as run:
            self.assertEqual(sqm.select_interface('igc1'), 'igc1')
            with self.assertRaises(ValueError):
                sqm.select_interface('igc0;sh')
            run.assert_not_called()

    def test_doctor_never_writes(self):
        with tempfile.TemporaryDirectory() as d, patch.object(sqm,'select_interface',return_value='igc0'), patch.object(sqm,'route_identity',return_value='route'), patch.object(sqm,'snapshot',return_value=((10000,10001),(200.,41.),())), patch.object(sqm,'run'), patch.object(sqm,'parse_counters',return_value=(1,2)), patch.object(sqm,'write_rate') as write, patch.object(sqm,'atomic_json') as save, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sqm.doctor('auto',d,(None,None),(None,None),'performance',(20,30,50)),0)
            self.assertEqual(json.loads(out.getvalue())['bounds_mbps'],[[40.,None],[8.2,None]])
            write.assert_not_called()
            save.assert_not_called()

    def test_doctor_reports_failure(self):
        with tempfile.TemporaryDirectory() as d, patch.object(sqm,'select_interface',side_effect=ValueError('ambiguous')), patch.object(sqm,'write_rate') as write, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sqm.doctor('auto',d,(None,None),(None,None),'performance',(20,30,50)),1)
            self.assertFalse(json.loads(out.getvalue())['ok'])
            write.assert_not_called()

    def test_preflight_keeps_pinned_wan(self):
        args=argparse.Namespace(interface='auto',startup_timeout=0,resolved_interface='igc0')
        with patch.object(sqm,'select_interface') as select, patch.object(sqm,'snapshot',return_value=((10000,10001),(200,41),())), patch.object(sqm,'route_identity',side_effect=ValueError('different route')), patch.object(sqm,'run'):
            with self.assertRaisesRegex(RuntimeError,'readiness timeout'):
                supervise.wait_for_shaper(args,lambda:False)
            select.assert_not_called()
            self.assertEqual(sqm.IFACE,'igc0')

    def test_preflight_pins_first_verified_wan(self):
        args=argparse.Namespace(interface='auto',startup_timeout=0)
        with patch.object(sqm,'select_interface',return_value='igc0'), patch.object(sqm,'snapshot',return_value=((10000,10001),(200,41),())), patch.object(sqm,'route_identity'), patch.object(sqm,'run'), patch.object(sqm,'parse_counters'), patch.object(supervise,'emit'):
            self.assertTrue(supervise.wait_for_shaper(args,lambda:False))
            self.assertEqual(args.resolved_interface,'igc0')

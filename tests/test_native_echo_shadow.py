"""Offline native echo shadow timing and refusal tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_echo_shadow as shadow


class EchoShadowTests(unittest.TestCase):
    def test_summary_keeps_missing_distinct_from_rtt_difference(self):
        row=shadow.summary([(10.,None,30.),(None,None,None)],
                           [(11.,20.,35.),(None,None,None)])
        self.assertEqual(row['native_replies'],2)
        self.assertEqual(row['cli_replies'],3)
        self.assertEqual(row['paired_replies'],2)
        self.assertEqual(row['matching_quorum_samples'],2)
        self.assertEqual(row['median_absolute_rtt_difference_ms'],3.)
        self.assertIsNone(shadow.summary([(None,)*3],[(None,)*3])['max_absolute_rtt_difference_ms'])

    def test_alternating_order_and_guard(self):
        actions=[]
        now=[0.]
        def collect(name):
            actions.append(name)
            now[0]+=.1
            return (10.,20.,30.)
        row=shadow.measure(2,lambda:collect('native'),lambda:collect('cli'),
            lambda:actions.append('guard'),clock=lambda:now[0],cpu_clock=lambda:now[0]/10,
            sleep=lambda t:now.__setitem__(0,now[0]+t))
        self.assertEqual(actions,['guard','native','guard','guard','cli','guard',
                                 'guard','cli','guard','guard','native','guard'])
        self.assertEqual(row['nominal_echo_requests'],dict(native=6,cli=6))
        self.assertEqual(row['timing']['native']['median_wall_ms'],100.)
        self.assertEqual(row['timing']['native']['cpu_seconds'],.02)

    def test_boundary_and_guard_costs_excluded_from_timed_methods(self):
        from contextlib import contextmanager
        now=[0.]
        held=[False]
        @contextmanager
        def boundary():
            self.assertFalse(held[0])
            held[0]=True
            now[0]+=.2
            try:
                yield
            finally:
                now[0]+=.2
                held[0]=False
        def guard():
            self.assertTrue(held[0])
            now[0]+=.3
        def probe():
            self.assertTrue(held[0])
            now[0]+=.1
            return (1.,2.,3.)
        row=shadow.measure(1,probe,probe,guard,boundary=boundary,
            clock=lambda:now[0],cpu_clock=lambda:now[0]/10)
        self.assertEqual(row['timing']['native']['median_wall_ms'],100.)
        self.assertEqual(row['timing']['cli']['cpu_seconds'],.01)
        self.assertAlmostEqual(now[0],2.2)

    def test_refusal_before_raw_socket(self):
        with patch.object(shadow.platform,'system',return_value='Linux'), \
                patch.object(shadow.acceptance,'stopped_lease') as lease, \
                patch.object(shadow,'freebsd_echo_transport') as transport:
            row=shadow.collect(1)
            self.assertFalse(row['ok'])
            self.assertEqual(row['failed_stage'],'platform')
            lease.assert_not_called()
            transport.assert_not_called()

    def test_guard_failure_does_not_publish_partial_report(self):
        guard=Mock(side_effect=[None,ValueError('fixture route changed')])
        cli=Mock()
        with self.assertRaises(ValueError):
            shadow.measure(2,lambda:(10.,20.,30.),cli,guard)
        cli.assert_not_called()

    def test_ambiguous_source_and_invalid_results(self):
        self.assertEqual(shadow.local_address('inet 192.0.2.1 netmask 0xffffffff'),bytes((192,0,2,1)))
        for value in ('','inet 192.0.2.1\ninet 192.0.2.2','inet 127.1'):
            with self.assertRaises(ValueError):
                shadow.local_address(value)
        for row in ((True,2.,3.),(float('nan'),None,3.),(1.,2.)):
            with self.assertRaises(ValueError):
                shadow.summary([row],[(None,)*3])

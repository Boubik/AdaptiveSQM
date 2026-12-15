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
        self.assertEqual(row['quorum_comparison'],dict(both=1,native_only=0,cli_only=0,neither=1))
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
        self.assertEqual(row['pair_timing'],dict(pairs=1,median_gap_ms=1000.,max_gap_ms=1000.,
            median_span_ms=1200.,max_span_ms=1200.))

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

    def test_idle_cadence_actually_skips_and_forces_active_on_load_and_loss(self):
        now=[0.]
        # First active has quorum; two idle skips; loaded sample forces
        # active and loses quorum; next idle must probe; last is forced.
        counters=Mock(side_effect=[(0,0),(0,0),(0,0),(0,0),(1000000,0),
                                   (1000000,0),(1000000,0)])
        probes=Mock(side_effect=[(1.,2.,3.),(None,None,3.),(1.,2.,3.),(1.,2.,3.)])
        guard=Mock()
        row=shadow.measure_idle_cadence(6,counters,probes,guard,[155.,30.],
            clock=lambda:now[0],cpu_clock=lambda:now[0]/10,
            sleep=lambda s:now.__setitem__(0,now[0]+s))
        self.assertEqual(row['active_cycles'],4)
        self.assertEqual(row['skipped_cycles'],2)
        self.assertEqual(row['quorum_cycles'],3)
        self.assertEqual(row['avoided_echo_requests'],6)
        self.assertEqual(row['traffic_peak_mbps'],[8.,0.])
        self.assertEqual(probes.call_count,4)
        self.assertEqual(guard.call_count,14)

    def test_idle_cadence_refuses_counter_regression_before_probe(self):
        now=[0.]
        probe=Mock()
        with self.assertRaises(ValueError):
            shadow.measure_idle_cadence(2,Mock(side_effect=[(100,0),(99,0)]),
                probe,lambda:None,[155.,30.],clock=lambda:now[0],
                sleep=lambda s:now.__setitem__(0,now[0]+s))
        probe.assert_not_called()

    def test_idle_cadence_reprobes_periodically_and_at_end(self):
        now=[0.]
        probe=Mock(return_value=(1.,2.,3.))
        row=shadow.measure_idle_cadence(12,lambda:(0,0),probe,lambda:None,[155.,30.],
            clock=lambda:now[0],cpu_clock=lambda:0.,
            sleep=lambda s:now.__setitem__(0,now[0]+s))
        self.assertEqual(row['active_cycles'],4)
        self.assertEqual(row['skipped_cycles'],8)
        self.assertEqual(row['quorum_cycles'],4)


    def test_per_target_accounting_exposes_asymmetric_missing_replies(self):
        row=shadow.summary([(10.,None,30.),(20.,21.,None)],
                           [(11.,20.,None),(None,23.,None)])
        self.assertEqual(row['target_comparison'],[
            dict(slot=1,paired=1,native_only=1,cli_only=0,neither=0,
                 median_difference_ms=1.,max_difference_ms=1.),
            dict(slot=2,paired=1,native_only=0,cli_only=1,neither=0,
                 median_difference_ms=2.,max_difference_ms=2.),
            dict(slot=3,paired=0,native_only=1,cli_only=0,neither=1,
                 median_difference_ms=None,max_difference_ms=None)])
        self.assertEqual(row['paired_replies'],2)
        self.assertEqual(row['native_replies'],4)
        self.assertEqual(row['cli_replies'],3)


    def test_asymmetric_quorum_and_paired_interval_refusal(self):
        row=shadow.summary([(1.,2.,None),(None,None,3.)],
                           [(None,None,3.),(1.,2.,None)])
        self.assertEqual(row['quorum_comparison'],dict(both=0,native_only=1,cli_only=1,neither=0))
        self.assertEqual(row['matching_quorum_samples'],0)
        now=[0.]
        calls=[0]
        def guard():
            calls[0]+=1
            if calls[0]==3:
                now[0]+=31.
        def probe():
            now[0]+=.01
            return (1.,2.,3.)
        with self.assertRaisesRegex(ValueError,'Invalid paired echo interval'):
            shadow.measure(1,probe,probe,guard,clock=lambda:now[0],cpu_clock=lambda:0.)

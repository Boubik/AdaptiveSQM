"""Synthetic regression checks; no native commands, writes or service actions."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib'/'experimental'))
from trusted_measurements import Collector,CounterTimingFault
from supervised_entry import fault_report

RATES=(155000,30000)
OLD=(1000,2000)

class CounterFaultDiagnosticsTests(unittest.TestCase):
    def collector(self,gap,counters=OLD,rates_before=RATES):
        reader=SimpleNamespace(clock=lambda:gap)
        probes=Mock(return_value=(10.,11.,12.))
        collector=Collector(reader,lambda:counters,probes,'a'*64,'b'*64,(31000,6000))
        collector.state=Mock()
        collector.previous=(0.,OLD,rates_before)
        return collector,probes

    def test_fault_classes_fail_closed_before_probe_or_sample(self):
        cases=(
            (.49,OLD,RATES,'counter_interval_short'),
            (2.51,OLD,RATES,'counter_interval_long'),
            (math.nan,OLD,RATES,'counter_interval_invalid'),
            (math.inf,OLD,RATES,'counter_interval_invalid'),
            (1.,(999,2000),RATES,'counter_regressed'),
            (1.,(1000,1999),RATES,'counter_regressed'),
            (1.,OLD,(154000,30000),'counter_rate_epoch'),
        )
        for gap,counters,rates,reason in cases:
            with self.subTest(reason=reason,gap=gap):
                collector,probes=self.collector(gap,counters,rates)
                with self.assertRaisesRegex(ValueError,'Counter epoch changed or measurement gap') as exc:
                    collector.poll(RATES)
                self.assertEqual(fault_report(exc.exception)['reason'],reason)
                self.assertIsNone(collector.previous)
                probes.assert_not_called()

    def test_only_bounded_timing_faults_are_resync_candidates(self):
        for gap,counters,rates,eligible in (
                (.49,OLD,RATES,True),(3.,OLD,RATES,True),
                (8.,OLD,RATES,True),(8.01,OLD,RATES,False),
                (-.1,OLD,RATES,False),(3.,(999,2000),RATES,False),
                (3.,OLD,(154000,30000),False)):
            with self.subTest(gap=gap,counters=counters,rates=rates):
                collector,probes=self.collector(gap,counters,rates)
                with self.assertRaises(ValueError) as exc:
                    collector.poll(RATES)
                self.assertEqual(isinstance(exc.exception,CounterTimingFault),eligible)
                probes.assert_not_called()

    def test_original_inclusive_bounds_remain_valid(self):
        for gap in (.5,1.,2.5):
            with self.subTest(gap=gap):
                collector,probes=self.collector(gap,(2000,3000))
                row=collector.poll(RATES)
                self.assertEqual(row.evidence.rates,RATES)
                self.assertAlmostEqual(row.traffic[0],8000/1e6/gap)
                probes.assert_called_once()
                self.assertEqual(collector.previous[0],gap)

    def test_old_fault_projection_remains_supported(self):
        self.assertEqual(fault_report(ValueError('Counter epoch changed or measurement gap'))['reason'],
                         'counter_epoch_or_gap')
        self.assertEqual(fault_report(ValueError('Counter epoch changed or measurement gap: private'))['reason'],
                         'unclassified_fault')

class WanRouteDiagnosticsTests(unittest.TestCase):
    def test_missing_interface_requires_successful_independent_listing(self):
        import adaptive_sqm as sqm
        import subprocess
        from unittest.mock import patch,call
        failure=subprocess.CalledProcessError(1,['/sbin/ifconfig','pppoe0'])
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                side_effect=[failure,'lo0 igb0 igb1\n']) as run:
            with self.assertRaises(sqm.RouteUnavailable) as exc:
                sqm.route_identity()
            self.assertEqual(exc.exception.reason,'wan_interface_missing')
            self.assertEqual(fault_report(exc.exception)['reason'],'wan_interface_missing')
            self.assertEqual(run.call_args_list,[call('/sbin/ifconfig','pppoe0'),
                                                  call('/sbin/ifconfig','-l')])

    def test_unknown_failures_never_become_recoverable_route_loss(self):
        import adaptive_sqm as sqm
        import subprocess
        from unittest.mock import patch
        failure=subprocess.CalledProcessError(1,['/sbin/ifconfig','pppoe0'])
        for listing in ('lo0 pppoe0 igb0','', 'igb0','lo0 lo0','lo0 unexpected!',
                        subprocess.CalledProcessError(1,['/sbin/ifconfig','-l']),
                        subprocess.TimeoutExpired('ifconfig',2),PermissionError('denied')):
            with self.subTest(listing=listing):
                with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                        side_effect=[failure,listing]):
                    with self.assertRaises(subprocess.CalledProcessError) as exc:
                        sqm.route_identity()
                    self.assertIs(exc.exception,failure)

    def test_successful_interface_observation_adds_no_listing_call(self):
        import adaptive_sqm as sqm
        from unittest.mock import patch
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                return_value='fixture') as run:
            self.assertEqual(sqm.wan_interface_observation(),'fixture')
            run.assert_called_once_with('/sbin/ifconfig','pppoe0')

    def test_timeout_does_not_trigger_interface_listing(self):
        import adaptive_sqm as sqm
        import subprocess
        from unittest.mock import patch
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'run',
                side_effect=subprocess.TimeoutExpired('ifconfig',2)) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                sqm.route_identity()
            run.assert_called_once_with('/sbin/ifconfig','pppoe0')


if __name__=='__main__':
    unittest.main()

"""Fresh dispatch and gain checks with synthetic WAN and IPFW."""
import unittest
from unittest.mock import Mock,patch
import test_beta15 as previous
from test_beta13_monitor import monitor

sqm=previous.sim.sqm


def run(age=5,inject=None):
    return previous.cost.commit(True,age,inject,dispatch=True)


class Dispatch(unittest.TestCase):
    def test_cost(self):
        self.assertEqual(run()['calls'],dict(ipfw=13,route=9,ping=9,ifconfig=3))
        for age in (20,22,32):
            self.assertEqual(run(age)['calls'],previous.cost.commit(True,age)['calls'])

    def test_budget(self):
        for n in range(7):
            row=run(inject=lambda f:setattr(f.adapter.window,'left',n))
            self.assertLessEqual(row['stats']['extra_native'],n)
            self.assertEqual(row['calls']['ipfw'],31-3*n)

    def test_changed_kernel_before_writer(self):
        def drift(f):
            rules=f.adapter.window.reader
            read=rules.collect
            rules.collect=Mock()
            rules.collect.side_effect=[read()]*3+[()]
        with patch.object(sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'rule inventory'):
                run(inject=drift)

    def test_dispatch_path_drift(self):
        original=previous.sim.light.CommitEdges.check_paths
        def drift(edge,expected):
            if edge.dispatching:
                edge.adapter.routes.collect_set.return_value=(('pppoe0','192.0.2.99',7),)*3
            return original(edge,expected)
        with patch.object(previous.sim.light.CommitEdges,'check_paths',drift),patch.object(
                sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaises(sqm.WANInterrupted):
                run(inject=None)

    def test_bad_readback(self):
        with patch.object(sqm,'write_rate',wraps=sqm.write_rate) as writer:
            with self.assertRaisesRegex(ValueError,'Native bandwidth'):
                run(inject=lambda f:setattr(f,'on_pipe',lambda:None))
            self.assertEqual(writer.call_count,1)

    def test_confirm_or_keep_marker(self):
        fixture=previous.Confirmation()
        self.assertEqual(fixture.confirm(True,dispatch=True,traffic=196.),"wait")
        self.assertEqual(fixture.confirm(True,dispatch=True),dict(ipfw=3,route=6,ping=3,ifconfig=2))
        def drift(f):
            f.adapter.window.reader.collect=lambda *_:()
        with self.assertRaisesRegex(ValueError,'rule inventory'):
            fixture.confirm(True,drift,dispatch=True)

    def test_monitor_units(self):
        counts=dict(ipfw=12,route=15,ping=9,ifconfig=3,netstat=1)
        row=dict(samples=50,interval_seconds=60,native_command_counts=counts,
                 cpu_percent_of_one_core=8,broker_process_cpu_pct=5)
        metrics=monitor.interval_costs(row,{})
        self.assertEqual(metrics['cli_total_per_minute'],40)
        self.assertEqual(metrics['broker_process_ms_per_sample'],60)
        del counts['ping']
        self.assertIsNone(monitor.interval_costs(row,{})['cli_total_per_minute'])

"""Offline-only checks for the compact continuous broker."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests'),str(ROOT/'rust/beta')]
import virtual_beta9_cost as sim
import virtual_beta7_cost as prime
import monitor


class BetaTen(unittest.TestCase):
    def test_costs_and_expiry(self):
        for age,cli,routes,total in [(5,22,15,54),(22,22,18,58),(32,31,42,96)]:
            row=sim.transaction(age,compact=True)
            self.assertEqual((row['calls']['ipfw'],row['calls']['route'],row['total']),(cli,routes,total))
            self.assertEqual(row['calls']['ping'],9)
            self.assertEqual(row['stats']['extra_native'],3 if age<30 else 0)

    def test_reserve_last_read(self):
        for budget,expected in [(0,31),(1,28),(2,25),(3,22)]:
            row=sim.transaction(compact=True,fault=lambda f:setattr(f.adapter.window,'left',budget))
            self.assertEqual(row['calls']['ipfw'],expected)

    def test_full_snapshot_on_unrecognized_reader(self):
        with patch.object(sim.light.CommitEdges,'opening_snapshot',autospec=True,
                          side_effect=lambda edges:edges.reader.snapshot()):
            self.assertEqual(sim.transaction(compact=True)['calls']['ipfw'],25)
        reader=Mock()
        edges=sim.light.CommitEdges(reader,Mock())
        edges.prepared_anchor=edges.observation=object()
        self.assertIs(edges.opening_snapshot(),reader.snapshot.return_value)
        self.assertIsNone(edges.prepared_anchor)

    def test_second_kernel_read_cannot_hide_drift(self):
        def drift(f):
            w=f.adapter.window
            w.reader.collect=Mock(side_effect=[w.anchor[2],()])
        with patch.object(sim.sqm,'write_rate',side_effect=AssertionError),self.assertRaises(ValueError):
            sim.transaction(compact=True,fault=drift)

    def test_renewal_mismatch(self):
        def drift(f):
            f.adapter.routes.collect_set.return_value=()
        with patch.object(sim.sqm,'write_rate',side_effect=AssertionError),self.assertRaises(sim.sqm.WANInterrupted):
            sim.transaction(22,compact=True,fault=drift)

    def test_prime_traffic_and_guards(self):
        for forced,total in ((False,8),(True,26)):
            old,_,traffic=prime.bracket(True,forced)
            new,count,observed=prime.bracket(True,forced,compact=True)
            self.assertEqual((sum(new.values()),count,observed),(total,1,traffic))
            self.assertEqual(new['route'],old['route']-3)
            self.assertEqual(new['ipfw'],old['ipfw'])
        for fault in (lambda a,l:setattr(l.routes.collect_set,'return_value',()),
                      lambda a,l:setattr(l.addresses.collect,'return_value',(9,())),
                      lambda a,l:setattr(l,'values',(0,0))):
            with self.assertRaises(ValueError):
                prime.bracket(True,fault=fault,compact=True)

    def test_bounded_cadence(self):
        wait=prime.runtime.wait_next
        def simulate(enabled):
            def delayed(c,stop,clock,sleep):
                c.paired_commit=True
                c.compact_commit=enabled
                wait(c,stop,clock,sleep)
                sleep(.11)
            with patch.object(prime.runtime,'wait_next',delayed):
                return prime.cadence(True)
        self.assertTrue(simulate(False)<simulate(True)<=60)

    def test_normalized_counts(self):
        stats=sim.transaction(compact=True)['stats']
        stats['commit_commands']=120
        row=dict(samples=50,interval_seconds=75,writes=3,rate_writes=dict(sample=2,resume=1),
                 native_command_counts=dict(ipfw=100,route=80,ifconfig=20,netstat=0,ping=10))
        costs=monitor.interval_costs(row,stats)
        self.assertEqual(costs['cli_per_minute']['route'],64)
        self.assertEqual(costs['commit_commands_per_sample_write'],60)
        row['rate_writes']['sample']=0
        del row['native_command_counts']['netstat']
        costs=monitor.interval_costs(row,stats)
        self.assertIsNone(costs['cli_per_minute'])
        self.assertIsNone(costs['commit_commands_per_sample_write'])

"""Synthetic broker transactions only. No live commands, devices or addresses."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests')]
import virtual_beta9_cost as sim
import virtual_beta7_cost as prime


def commit(age=32,fault=None):
    return sim.transaction(age,compact=True,refresh=True,fault=fault)


class BetaEleven(unittest.TestCase):
    def test_command_budgets(self):
        for age in (5,19.99,20,22,29.99,30,32,90):
            held=[]
            row=commit(age,held.append)
            a=held[0].adapter
            self.assertEqual(row['calls'],dict(ipfw=19,route=15 if age<20 else 18,ping=9,ifconfig=8))
            self.assertEqual(row['stats']['proof_renewed'],int(age>=20))
            self.assertEqual(row['stats']['proof_verified'],3)
            self.assertEqual(row['stats']['extra_native'],4)
            self.assertEqual((a.route_reference,a.route_matches,a.proof_stamp),(10-age,4,None))
            if age>=30:
                self.assertEqual(sim.light._proof_gate(a,True),'expired')

    def test_read_budget(self):
        for budget,expected in enumerate((31,28,25,22,19)):
            row=commit(fault=lambda f:setattr(f.adapter.window,'left',budget))
            self.assertEqual(row['calls']['ipfw'],expected)

    def test_no_rebuild(self):
        for field,value,reason in [('route_matches',2,'warming'),('force_parity',True,'recovery'),
                                   ('route_reference',11,'clock'),('path_key',None,'anchor')]:
            row=commit(fault=lambda f:setattr(f.adapter,field,value))
            self.assertEqual(row['stats']['cli_'+reason],3)
            self.assertEqual(row['total'],96)

    def test_drift_blocks_dispatch(self):
        def changed(f):
            f.adapter.routes.collect_set.return_value=(('pppoe0','192.0.2.9',7),)*3
        def scope(f):
            def collect(hosts):
                f.adapter.route_matches+=1
                return f.paths
            f.adapter.routes.collect_set.side_effect=collect
        for fault in (changed,scope,lambda f:setattr(f.adapter.address_reader.collect,'return_value',(9,())),
                      lambda f:setattr(f.adapter.window.reader,'collect',lambda *_:()),
                      lambda f:f.lost.update(sim.sqm.TARGETS)):
            with self.subTest(fault=fault),patch.object(sim.sqm,'write_rate',side_effect=AssertionError):
                with self.assertRaises((ValueError,sim.sqm.WANInterrupted)):
                    commit(fault=fault)

    def test_independent_cli_drift(self):
        original=sim.sqm.route_from_observation
        def compare(edges):
            with patch.object(sim.sqm,'route_from_observation',return_value='b'*64):
                return begin(edges)
        begin=sim.light.CommitEdges.begin
        with patch.object(sim.light.CommitEdges,'begin',compare),patch.object(sim.sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaises(sim.sqm.WANInterrupted):
                commit()
        self.assertIs(sim.sqm.route_from_observation,original)

    def test_local_deadline_and_cancellation(self):
        begin=sim.light.CommitEdges.begin
        def verify(edges):
            route=begin(edges)
            if edges.local:
                with patch.object(edges.adapter.counter,'clock',return_value=12.01):
                    with self.assertRaises(sim.light.EvidenceFreshnessExpired):
                        edges.gate()
                edges.cancelled=True
                with self.assertRaises(sim.sqm.WANInterrupted):
                    edges.gate()
                edges.cancelled=False
            return route
        with patch.object(sim.light.CommitEdges,'begin',verify):
            commit()

    def test_scheduler(self):
        wait=prime.runtime.wait_next
        def simulate(enabled,delay):
            def delayed(c,stop,clock,sleep):
                c.paired_commit=c.compact_commit=True
                c.refresh_commit=enabled
                def oversleep(seconds):
                    sleep(seconds+(delay if seconds<.099 else 0))
                wait(c,stop,clock,oversleep)
            with patch.object(prime.runtime,'wait_next',delayed):
                return prime.cadence(True)
        self.assertTrue(simulate(False,.11)<simulate(True,.11)<=60)
        self.assertEqual(simulate(True,.14),simulate(False,.14))

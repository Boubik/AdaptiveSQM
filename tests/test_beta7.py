"""Offline regression checks for the post-commit measurement epoch."""
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests'),str(ROOT/'rust/beta')]
import virtual_beta7_cost as sim
import test_beta6_evidence
import monitor


class BetaSeven(unittest.TestCase):
    def test_budget(self):
        for forced,total in ((False,12),(True,30)):
            old,_,traffic=sim.bracket(False,forced)
            new,count,observed=sim.bracket(True,forced)
            self.assertEqual((sum(old.values()),sum(new.values()),count),(41,total,1))
            self.assertEqual(traffic,observed)
            self.assertEqual(new['ping'],3 if forced else 0)
            self.assertEqual(new['ipfw'],9 if forced else 3)
        cold,count,_=sim.bracket(True,fault=lambda a,l:setattr(a,'route_matches',2))
        self.assertEqual((count,cold), (0,old))

    def test_fail_closed(self):
        for fault in (
            lambda a,l:setattr(l.routes.collect_set,'return_value',(('pppoe0','192.0.2.2',7),)*3),
            lambda a,l:setattr(l.addresses.collect,'return_value',(9,())),
            lambda a,l:setattr(l,'values',(0,0)),
            lambda a,l:setattr(a.window.shaper.check,'side_effect',[None,ValueError('drift')])):
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                sim.bracket(True,fault=fault)

    def test_cadence(self):
        self.assertLess(sim.cadence(False),55)
        self.assertTrue(59<sim.cadence(True)<=60)

    def test_proof(self):
        f=test_beta6_evidence.Proof()
        self.addCleanup(f.doCleanups)
        f.setUp()
        stats=f.collector.operation_stats=dict.fromkeys(sim.sqm.OPERATION_FIELDS,0)
        f.proof()
        f.adapter.routes.collect_set.return_value=()
        with self.assertRaises(sim.sqm.WANInterrupted):
            f.proof()
        f.adapter.force_parity=True
        f.proof()
        stats.update(poll_cpu_us=600000,commit_cpu_us=60000,prime_cpu_us=6000)
        costs=monitor.interval_costs(dict(native_light=stats,interval_seconds=60,samples=60),stats)
        self.assertEqual(costs['inner_checks'],dict(proof_calls=3,proof_verified=1,
            proof_cli=1,paired_primes=0,native_started=2))
        self.assertEqual(costs['broker_thread_cpu_pct'],dict(poll=1.,commit=.1,prime=.01))

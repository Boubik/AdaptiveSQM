"""Fresh proof renewal, deadline, and accounting tests with no real WAN."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests'),str(ROOT/'rust/beta')]
import virtual_beta8_cost as sim
from test_beta6_evidence import light,sqm
import monitor


class BetaEight(unittest.TestCase):
    def fixture(self):
        f=sim.Proof()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.collector.renew_proofs=True
        f.collector.operation_stats=dict.fromkeys((*sqm.OPERATION_FIELDS,*sqm.DETAIL_FIELDS),0)
        f.adapter.route_reference=-12
        return f

    def test_budget(self):
        for age,matches,wanted,verified,renewed in ((5,4,75,3,0),(22,4,78,3,1),
                (5,2,78,3,1),(20,3,78,3,1),(30,4,96,0,0),(5,1,96,0,0)):
            with self.subTest(age=age,matches=matches):
                (calls,_),stats=sim.transaction(age,matches=matches)
                self.assertEqual((sum(calls.values()),stats['proof_verified'],stats['proof_renewed']),
                                 (wanted,verified,renewed))
                self.assertEqual((calls['ipfw'],calls['ping']),(31,9))
                self.assertTrue(sqm.valid_proof_detail(stats))
        self.assertEqual(sum(sim.transaction(22,False)[0][0].values()),96)
        self.assertIsNone(sim.transaction(22,drift=True)[0])

    def test_no_retry_on_mismatch(self):
        f=self.fixture()
        with patch.object(sqm,'route_from_observation',return_value='a'*64),patch.object(
                sqm,'verify_online',side_effect=AssertionError):
            with self.assertRaises(sqm.WANInterrupted):
                light.verify_inner_quorum(f.collector,f.adapter.route)
        self.assertFalse(light._renewed(f.adapter))
        f.adapter.disable.assert_called_once()

    def test_expiry_and_quorum(self):
        f=self.fixture()
        f.lost.update(sqm.TARGETS[:2])
        with self.assertRaises(sqm.WANInterrupted):
            f.proof()
        self.assertFalse(light._renewed(f.adapter))
        f.lost.clear()
        f.proof()
        self.assertTrue(light._renewed(f.adapter))
        self.assertEqual(f.adapter.route_reference,-12)
        f.adapter.counter.clock=lambda:12.1
        self.assertFalse(light._renewed(f.adapter))
        f.adapter.counter.clock=lambda:10
        f.adapter.route_matches=0
        self.assertFalse(light._renewed(f.adapter))

    def test_reasons(self):
        f=self.fixture()
        for attr,value,reason in [('closed',True,'inactive'),('force_parity',True,'recovery'),
                ('window',None,'adapter'),('path_key',None,'anchor'),('route_matches',1,'warming'),
                ('route_reference',-20,'expired'),('route_reference',11,'clock')]:
            with patch.object(f.adapter,attr,value):
                f.proof()
                self.assertEqual(f.collector.operation_stats['cli_'+reason],1)
        stats=f.collector.operation_stats
        stats['child_ipfw_us']=300000
        costs=monitor.interval_costs(dict(samples=50,interval_seconds=60),stats)
        self.assertEqual(costs['child_group_cpu_pct']['ipfw'],.5)
        self.assertEqual(set(costs['inner_checks']['cli_reasons']),set(sqm.PROOF_REASONS))

    def test_parallel_accounting(self):
        with patch.object(sqm,'COMMAND_CHILD_US',dict.fromkeys(sqm.CHILD_KEYS,0)),patch.object(
                sqm,'_children_us',side_effect=[100,175,180,210]):
            for second in ('ping','route'):
                sqm._command_begin('ping')
                sqm._command_begin(second)
                sqm._command_done()
                sqm._command_done()
            self.assertEqual(sqm.COMMAND_CHILD_US['ping'],75)
            self.assertEqual(sqm.COMMAND_CHILD_US['mixed'],30)

    def test_scheduler(self):
        self.assertLess(sim.cadence(False),sim.cadence(True))
        self.assertTrue(59<=sim.cadence(True)<=60)

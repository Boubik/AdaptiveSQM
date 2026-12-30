"""Paired commit safety, telemetry and wakeup limits. All system calls are fixtures."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests'),str(ROOT/'rust/beta')]
import virtual_beta9_cost as sim
from virtual_beta9_cost import sqm,light
import virtual_beta7_cost as cadence
import monitor


class BetaNine(unittest.TestCase):
    def test_command_budget(self):
        for age,total,entries,extra in ((5,57,3,2),(22,64,2,2),(32,96,0,0)):
            r=sim.transaction(age)
            self.assertEqual((r['total'],r['calls']['ping']),(total,9))
            self.assertEqual(r['calls']['ipfw'],31-3*extra)
            s=r['stats']
            self.assertEqual((s['entry_native'],s['extra_native']),(entries,extra))
            self.assertEqual(sim.transaction(age,False)['total'],{5:75,22:78,32:96}[age])
            costs=monitor.interval_costs(dict(samples=50,interval_seconds=60),s)
            self.assertEqual(costs['inner_checks']['entry_native'],entries)
            self.assertEqual(costs['commands_by_phase'],dict(poll=0,commit=0,prime=0))

    def test_fallback_before_attempt(self):
        for fault in (lambda f:setattr(f.adapter.window,'left',0),
                      lambda f:setattr(f.adapter.window,'checked_at',0),
                      lambda f:setattr(f.adapter.window,'reference',None)):
            result=sim.transaction(fault=fault)
            self.assertEqual(result['calls']['ipfw'],31)
        self.assertEqual(sim.transaction(fault=lambda f:setattr(f.adapter.window,'left',1))['calls']['ipfw'],28)
        self.assertEqual(sim.transaction(fault=lambda f:setattr(f.adapter,'force_parity',True))['total'],96)

    def test_no_dispatch_on_native_drift(self):
        def changed(f,kind,which):
            w=f.adapter.window
            if kind=='address':
                f.adapter.address_reader.collect.side_effect=[(7,f.adapter.address_anchor[1])]*which+[(8,())]
            elif kind=='gateway':
                f.adapter.routes.collect_set.side_effect=[f.paths]*which+[(('pppoe0','192.0.2.9',7),)*3]
            elif kind=='rule':
                w.reader.collect=Mock(side_effect=[w.anchor[2]]*which+[()])
            else:
                batch=w.shaper.shaper
                good=batch.collect()
                bad=list(good)
                bad[{'rate':0,'queue':1,'fq':2}[kind]]=()
                batch.collect=Mock(side_effect=[good]*which+[tuple(bad)])
        for k in ('address','gateway','rule','rate','queue','fq'):
            for i in range(2):
                with self.subTest(k=k,i=i),patch.object(sqm,'write_rate',side_effect=AssertionError):
                    with self.assertRaises((ValueError,sqm.WANInterrupted)):
                        sim.transaction(fault=lambda f:changed(f,k,i))

    def test_deadline_cancels_without_dispatch(self):
        def expire(f):
            f.adapter.window.clock=Mock(side_effect=(10,20))
        with patch.object(sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaises(sim.c.broker_ipc.TransactionDeferred):
                sim.transaction(fault=expire)

    def test_counter_scope(self):
        import regulation_cycle as cycle
        stats=dict.fromkeys((*sqm.OPERATION_FIELDS,*sqm.COMMIT_FIELDS),0)
        with patch.object(sqm,'COMMAND_COUNTS',{'ipfw':5,'route':1}):
            for phase in ('poll','commit','prime'):
                start=cycle._command_total(stats)
                sqm.COMMAND_COUNTS['ipfw']+=2
                sqm.COMMAND_COUNTS['route']+=3
                cycle._account(stats,phase,cycle.time.thread_time_ns(),start)
                self.assertEqual(stats[phase+'_commands'],5)

    def test_exit_cli_remains_independent(self):
        def fault(f):
            def change():
                f.route='interface: pppoe0\ngateway: 192.0.2.99\n'
            def paths(hosts):
                change()
                return f.paths
            f.adapter.routes.collect_set.side_effect=paths
        with patch.object(sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaises(sim.c.broker_evidence.RouteObservationChanged):
                sim.transaction(fault=fault)

    def test_scope_and_quorum(self):
        f=sim.Proof()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.collector.operation_stats=dict.fromkeys((*sqm.OPERATION_FIELDS,*sqm.DETAIL_FIELDS,*sqm.COMMIT_FIELDS),0)
        f.collector.paired_commit=True
        reader=sim.c.broker_evidence.Reader(lambda:'a'*64,sqm.snapshot,sqm.route_identity,sqm.verify_online)
        f.lost.update(sqm.TARGETS[:2])
        with self.assertRaises(sqm.WANInterrupted),light.commit_checks(reader,f.collector):
            reader.collect()
        self.assertFalse(hasattr(reader,'commit_edges'))
        self.assertIs(reader.verify_online,sqm.verify_online)
        self.assertEqual(f.calls.count('ping'),3)

    def test_busy_cadence(self):
        legacy=measure(False)
        paired=measure(True)
        self.assertLess(legacy,paired)
        self.assertTrue(55<=paired<=60)


def measure(paired):
    wait=cadence.runtime.wait_next
    def busy(c,stop,clock,sleep):
        c.paired_commit=paired
        wait(c,stop,clock,sleep)
        sleep(.075)
    with patch.object(cadence.runtime,'wait_next',busy):
        return cadence.cadence(True)

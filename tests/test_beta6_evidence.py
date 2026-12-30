"""No sockets or system commands. Exercise both broker proof paths."""
import sys
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'contrib/experimental')]
from test_inventory import RULES, QUEUES, SCHED
import adaptive_sqm as sqm
import broker_evidence
import native_light as light
import supervised_runtime as runtime


class Proof(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.listing='inet 192.0.2.2 --> 192.0.2.1 netmask 0xffffffff'
        self.route='gateway: 192.0.2.1\ninterface: pppoe0\n'
        self.lost=set()
        def run(path,*args,**kwargs):
            name=Path(path).name
            self.calls.append(name)
            if name=='ifconfig':
                return self.listing
            if name=='route':
                return self.route
            if name=='ping':
                return '' if args[-1] in self.lost else 'time=1.2 ms'
            self.assertEqual(name,'ipfw')
            return {'list':RULES.replace('igc0','pppoe0'),'queue':QUEUES,'sched':SCHED}[args[0]]
        ctx=patch.multiple(sqm,IFACE='pppoe0',run=run,BINDING=None,BINDING_PATH=None,
                           TARGETS=('192.0.2.10','192.0.2.11','192.0.2.12'))
        ctx.start()
        self.addCleanup(ctx.stop)
        a=self.adapter=object.__new__(light.Light)
        self.collector=SimpleNamespace(native_light=a)
        rows=light.cli_addresses(self.listing)
        self.paths=(('pppoe0','192.0.2.1',7),)*3
        vars(a).update(closed=False,sparse=True,native_address=True,load_enabled=True,
            force_parity=False,window=SimpleNamespace(shaper=True),path_key=True,
            address_anchor=(7,rows,self.listing),route_index=7,route_matches=4,
            route_reference=9,counter=SimpleNamespace(clock=lambda:10),recovery=None,
            address_reader=object.__new__(light.AddressReader),routes=object.__new__(light.RouteReader),
            interface=sqm.IFACE,hosts=tuple(sqm.TARGETS),route=sqm.route_identity(),stats=None,
            disable=Mock())
        a.address_reader.collect=Mock(return_value=(7,rows))
        a.routes.collect_set=Mock(return_value=self.paths)

    def proof(self,fast=True):
        self.calls.clear()
        reader=broker_evidence.Reader(lambda:'a'*64,sqm.snapshot,sqm.route_identity,
                                      sqm.verify_online,clock=lambda:1.)
        if not fast:
            return reader.collect()
        try:
            with light.commit_checks(reader,self.collector):
                return reader.collect()
        finally:
            self.assertIs(reader.verify_online,sqm.verify_online)

    def test_equivalent(self):
        old=self.proof(False)
        self.assertEqual(Counter(self.calls),dict(ifconfig=4,route=12,ping=3,ipfw=6))
        self.assertEqual(old,self.proof())
        self.assertEqual(Counter(self.calls),dict(ifconfig=3,route=6,ping=3,ipfw=6))
        self.assertEqual(self.adapter.routes.collect_set.call_count,2)

    def test_cold(self):
        for key,value in [('force_parity',True),('route_reference',-10),('route_matches',2),
                          ('recovery',SimpleNamespace(stage='waiting')),('closed',True)]:
            with patch.object(self.adapter,key,value):
                self.proof()
                self.assertEqual(len(self.calls),25)
        self.adapter.routes.collect_set.assert_not_called()

    def test_route_drift(self):
        for bad in ((),(('pppoe0','192.0.2.3',7),)*3,(('pppoe0','192.0.2.1',8),)*3):
            for sequence in ([bad],[self.paths,bad]):
                self.adapter.routes.collect_set.side_effect=sequence
                with self.assertRaises(sqm.WANInterrupted):
                    self.proof()
                self.assertEqual(self.calls.count('ping'),3*(len(sequence)-1))
                self.adapter.disable.assert_called()
                self.adapter.disable.reset_mock()

    def test_peer(self):
        self.adapter.address_reader.collect.side_effect=[
            self.adapter.address_anchor[:2],(7,light.cli_addresses(self.listing.replace('.1 ','.8 ')))]
        with self.assertRaises(sqm.WANInterrupted):
            self.proof()
        self.adapter.disable.assert_called_once()

    def test_quorum(self):
        self.lost.update(sqm.TARGETS[:1])
        self.proof()
        self.lost.update(sqm.TARGETS[:2])
        with self.assertRaises(sqm.WANInterrupted):
            self.proof()

    def test_outer_cli(self):
        def changed(hosts):
            self.route=self.route.replace('.1\n','.8\n')
            return self.paths
        self.adapter.routes.collect_set.side_effect=changed
        with self.assertRaises(broker_evidence.RouteObservationChanged):
            self.proof()

    def test_schedule(self):
        c=SimpleNamespace(previous=(0,None,None))
        def elapsed():
            now=[0.]
            runtime.wait_next(c,lambda:False,lambda:now[0],lambda s:now.__setitem__(0,now[0]+s))
            return now[0]
        self.assertEqual(elapsed(),1.)
        c.acquisition_lead=(c.previous,.12)
        self.assertAlmostEqual(elapsed()+.12,1.)
        c.previous=tuple([0,None,None])
        self.assertEqual(elapsed(),1.)
        c.acquisition_lead=(c.previous,.16)
        self.assertEqual(elapsed(),1.)


if __name__=='__main__':
    unittest.main()

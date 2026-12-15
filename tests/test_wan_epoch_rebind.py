"""Offline route epoch transition; real disposable journal, no kernel mutation."""
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,sqm
import supervised_runtime as runtime
import regulation_cycle
import session_lifecycle

INITIAL=(200000,40000)
BINDING='a'*64
NEW_ROUTE='d'*64


class WanEpochTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Virtual(tmp.name)
        self.v.backend.ops.BINDING_TOKEN=BINDING
        j=self.v.journal()
        j['binding_token']=BINDING
        sqm.atomic_json(self.v.path,j)
        self.config=runtime.Config('pppoe0',BINDING,sqm.DEFAULT_TARGETS,
                                  (None,None),(300.,60.),(20.,30.,50.),None)
        self.configured=dict(binding_token=BINDING,interface='pppoe0',
                             probe_targets=list(sqm.DEFAULT_TARGETS),
                             rates_mbps=[200.,40.],route=NEW_ROUTE)
        self.v.policy.close()
        self.v.route=NEW_ROUTE
        for key,value in (('config_bytes',b'fixture'),('binding_rules',('a','b')),
                          ('collect_inventory',{}),('reload_evidence',self.configured)):
            p=patch.object(sqm,key,return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.held=False
        self.gate=Mock()
        @contextmanager
        def hold(epoch,**kw):
            self.assertFalse(self.held)
            self.assertEqual(epoch,'epoch')
            self.held=True
            try:
                yield epoch
            finally:
                self.held=False
        self.gate.hold.side_effect=hold

    def sleep(self,seconds):
        self.assertFalse(self.held)
        self.v.now+=seconds

    def settle(self,stopping=lambda:False):
        return runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,
            self.config,INITIAL,stopping=stopping,progress=lambda:None,
            clock=lambda:self.v.now,sleep=self.sleep)

    def test_original_pair_is_archived_after_quiet_new_route_without_writes(self):
        old=self.v.journal()
        self.assertEqual(self.settle(),NEW_ROUTE)
        self.assertGreaterEqual(self.v.now,15.)
        self.assertFalse(self.v.path.exists())
        archive=sqm.bounded_private_json(self.v.path.parent/'last-wan-recovery.json',131072)
        self.assertEqual(archive['journal'],old)
        self.assertEqual(archive['evidence']['route'],NEW_ROUTE)
        self.assertTrue(archive['automatic'])
        self.assertEqual(self.v.writes,[])

    def test_refuses_open_policy_adapted_rate_pending_or_changed_source(self):
        p=self.v.policy
        for field,value in (('closed',False),('rates',(205000,40000)),
                            ('pending',object())):
            old=getattr(p,field)
            setattr(p,field,value)
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.settle()
            setattr(p,field,old)
        self.v.source='e'*64
        with self.assertRaises(ValueError):
            self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_refuses_changed_native_configuration_or_pending_gain(self):
        self.configured['rates_mbps']=[199.,40.]
        with self.assertRaises(ValueError):
            self.settle()
        self.configured['rates_mbps']=[200.,40.]
        self.v.backend.gain.probe=object()
        with self.assertRaises(ValueError):
            self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_refuses_route_drift_or_stop_during_quiet_interval(self):
        def change(seconds):
            self.sleep(seconds)
            self.v.route='e'*64
        with self.assertRaises(ValueError):
            runtime.settle_route_rebind(self.gate,'epoch',self.v.backend,self.config,INITIAL,
                stopping=lambda:False,progress=lambda:None,clock=lambda:self.v.now,sleep=change)
        self.v.route=NEW_ROUTE
        start=self.v.now
        with self.assertRaises(ValueError):
            self.settle(stopping=lambda:self.v.now>start)
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_archive_failure_retains_active_receipt(self):
        with patch.object(sqm,'atomic_json',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.settle()
        self.assertTrue(self.v.path.exists())
        self.assertEqual(self.v.writes,[])

    def test_unrecognized_existing_archive_is_never_overwritten(self):
        archive=self.v.path.parent/'last-wan-recovery.json'
        sqm.atomic_json(archive,{'unknown':True})
        before=archive.read_bytes()
        with self.assertRaises(ValueError):
            self.settle()
        self.assertEqual(archive.read_bytes(),before)
        self.assertTrue(self.v.path.exists())


class RouteBoundaryTests(unittest.TestCase):
    def test_pre_dispatch_change_reaps_worker_and_preserves_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            clients=[]
            @contextmanager
            def worker(rates,holds,budget):
                client=LocalClient(rates,holds)
                clients.append(client)
                try:
                    yield client,lambda:None
                finally:
                    client.close()
            def wait():
                v.advance((.5,.5))
                v.route=NEW_ROUTE
            with self.assertRaises(regulation_cycle.RouteRebindBoundary):
                session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
                    count=4,stopping=lambda:False,wait=wait,publish=lambda _:None,
                    progress=lambda:None)
            self.assertTrue(v.policy.closed)
            self.assertTrue(all(c.closed for c in clients))
            self.assertEqual(clients[0].sequence,0)
            self.assertEqual(v.writes,[])
            self.assertTrue(v.path.exists())

    def test_route_change_after_dispatch_is_not_rebind_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            client=LocalClient()
            cycle=v.cycle(client,lambda:None)
            cycle.start()
            original=client.exchange
            def exchange(row):
                v.route=NEW_ROUTE
                # Simulate a route failure outside the trusted acquisition.
                v.collector.state(v.policy.rates)
                return original(row)
            client.exchange=exchange
            v.advance((.5,.5))
            with self.assertRaises(ValueError) as exc:
                cycle.step()
            self.assertNotIsInstance(exc.exception,regulation_cycle.RouteRebindBoundary)
            self.assertTrue(v.path.exists())
            self.assertEqual(v.writes,[])

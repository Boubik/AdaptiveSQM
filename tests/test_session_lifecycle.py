"""Trusted lifecycle integration with disposable journal and virtual I/O."""
from pathlib import Path
import fcntl
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient
import adaptive_sqm as sqm
import native_backend
import session_lifecycle


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.v=Virtual(tmp.name)
        self.client=LocalClient()
        self.cycle=self.v.cycle(self.client,lambda:None)
        self.rows=[]
        self.progress=0
        self.stop=False

    def wait(self):
        traffic=(.5,.5) if self.v.now<16 else (
            (202.,1.) if self.v.live[1][0]>200 else (195.,1.))
        self.v.advance(traffic)

    def publish(self,row):
        self.rows.append(row)

    def tick(self):
        self.progress+=1

    def run_cycle(self,count=32,wait=None,publish=None):
        return session_lifecycle.run(self.cycle,count=count,stopping=lambda:self.stop,
                wait=wait or self.wait,publish=publish or self.publish,progress=self.tick)

    def test_budget_restores_initial_and_removes_journal(self):
        result=self.run_cycle()
        self.assertEqual(result,dict(schema=1,ok=True,reason='budget',samples=32,
                    commits=1,gain_confirmations=1,restored=True))
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.path.exists())
        self.assertTrue(self.v.policy.closed and self.client.closed)
        self.assertEqual(self.progress,32)

    def test_stop_after_pending_increase_restores_initial(self):
        def publish(row):
            self.publish(row)
            if row['committed']:
                self.stop=True
        result=self.run_cycle(publish=publish)
        self.assertEqual(result['reason'],'stopped')
        self.assertEqual(result['commits'],1)
        self.assertEqual(result['gain_confirmations'],0)
        self.assertEqual(self.v.writes,[(0,205.),(0,200.)])
        self.assertFalse(self.v.path.exists())

    def test_stop_during_wait_never_sends_sample(self):
        def wait():
            self.wait()
            self.stop=True
        result=self.run_cycle(wait=wait)
        self.assertEqual(result['samples'],0)
        self.assertEqual(self.v.writes,[])
        self.assertFalse(self.v.path.exists())

    def test_fault_retains_pending_marker_no_restart(self):
        def wait():
            self.wait()
            if self.v.writes:
                self.v.rtts=(None,None,14.)
        with self.assertRaises(ValueError):
            self.run_cycle(wait=wait)
        self.assertTrue(self.v.policy.closed and self.client.closed)
        self.assertIn('unconfirmed_increase',self.v.journal())
        self.assertEqual(self.v.writes,[(0,205.)])

    def test_stop_after_prepare_prevents_dispatch_and_keeps_journal(self):
        original=self.v.backend.prepare
        def prepare(intent):
            original(intent)
            self.stop=True
        self.v.backend.prepare=prepare
        with self.assertRaises(ValueError):
            self.run_cycle()
        self.assertEqual(self.v.writes,[])
        self.assertEqual(len(self.v.journal()['allowed']),2)
        self.assertTrue(self.v.policy.closed)

    def test_failed_publication_retains_journal(self):
        def publish(row):
            if row['committed']:
                raise OSError('Fixture publication failed')
        with self.assertRaises(OSError):
            self.run_cycle(publish=publish)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())

    def test_external_rate_change_before_restore_refused(self):
        def publish(row):
            if row['committed']:
                self.stop=True
                self.v.live=(self.v.live[0],(207.,40.),self.v.live[2])
        with self.assertRaises(ValueError):
            self.run_cycle(publish=publish)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertTrue(self.v.path.exists())

    def test_changed_initial_before_restore_refused(self):
        def publish(row):
            if row['committed']:
                self.stop=True
                j=self.v.journal()
                j['initial']=[199.,40.]
                sqm.atomic_json(self.v.path,j)
        with self.assertRaises(ValueError):
            self.run_cycle(publish=publish)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertTrue(self.v.path.exists())

    def test_lease_loss_during_restore_prepare_retains_receipt(self):
        original=self.v.online
        original_restore=self.v.backend.ops.restore_journal
        def restore(path,**kwargs):
            def online(route):
                original(route)
                self.v.source='d'*64
            self.v.online=online
            return original_restore(path,**kwargs)
        self.v.backend.ops.restore_journal=restore
        def publish(row):
            if row['committed']:
                self.stop=True
        with self.assertRaises(ValueError):
            self.run_cycle(publish=publish)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertEqual(self.v.journal()['allowed'],[[205.,40.],[200.,40.]])


    def test_native_counter_fault_never_falls_back_or_replays_pending_write(self):
        from unittest.mock import Mock
        from native_counter_source import PinnedCounter,CounterEpochFault
        import trusted_measurements
        for pending in (False,True):
            with self.subTest(pending=pending), tempfile.TemporaryDirectory() as directory:
                v=Virtual(directory)
                client=LocalClient()
                index=[7]
                native=Mock()
                native.collect.side_effect=lambda _:dict(schema=1,ifindex=index[0],counters=list(v.counts))
                cli=Mock(side_effect=lambda:v.counts)
                source=PinnedCounter(native,'pppoe0',cli,parity_interval=1)
                with trusted_measurements.owned_sources(source,lambda:v.rtts) as pair:
                    collector=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                    cycle=v.cycle(client,lambda:None)
                    cycle.collector=collector
                    def wait():
                        v.advance((.5,.5) if v.now<16 else (195.,1.))
                        if (pending and v.writes) or (not pending and v.now>=3):
                            index[0]=8
                    with self.assertRaises(CounterEpochFault):
                        session_lifecycle.run(cycle,count=32,stopping=lambda:False,
                            wait=wait,publish=lambda row:None,progress=lambda:None)
                    self.assertTrue(source.closed and client.closed and v.policy.closed)
                    self.assertEqual(v.writes,[(0,205.)] if pending else [])
                    self.assertEqual('unconfirmed_increase' in v.journal(),pending)
                    previous=cli.call_count
                    with self.assertRaises(ValueError):
                        source()
                    self.assertEqual(cli.call_count,previous)
                self.assertTrue(collector.retired)


    def test_closed_counter_recovery_requires_settled_gain_and_exact_epoch(self):
        from unittest.mock import Mock
        from native_counter_source import PinnedCounter,CounterEpochFault
        from regulation_cycle import CounterSourceBoundary
        import trusted_measurements
        for fault in ('none','pending_gain','route','source','journal','live','prepared'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                v=Virtual(directory)
                client=LocalClient()
                index=[7]
                native=Mock()
                native.collect.side_effect=lambda _:dict(schema=1,ifindex=index[0],counters=list(v.counts))
                source=PinnedCounter(native,'pppoe0',lambda:v.counts,parity_interval=1)
                with trusted_measurements.owned_sources(source,lambda:v.rtts) as pair:
                    cycle=v.cycle(client,lambda:None)
                    cycle.collector=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                    def wait():
                        v.advance((.5,.5) if v.now<16 else ((202.,1.) if v.writes else (195.,1.)))
                        if (fault=='pending_gain' and v.writes) or v.now>=30:
                            index[0]=8
                    with self.assertRaises(CounterSourceBoundary):
                        session_lifecycle.run(cycle,count=32,stopping=lambda:False,
                            wait=wait,publish=lambda row:None,progress=lambda:None)
                self.assertTrue(source.closed and client.closed and v.policy.closed)
                if fault=='route':
                    v.route='d'*64
                elif fault=='source':
                    v.source='d'*64
                elif fault=='journal':
                    journal=v.journal()
                    journal['initial']=[199.,40.]
                    sqm.atomic_json(v.path,journal)
                elif fault=='live':
                    v.live=(v.live[0],(207.,40.),v.live[2])
                elif fault=='prepared':
                    v.backend.prepared=object()
                if fault=='none':
                    session_lifecycle.restore_clean(v.backend,(200000,40000),closed_epoch=True)
                    self.assertEqual(v.writes,[(0,205.),(0,200.)])
                    self.assertFalse(v.path.exists())
                else:
                    old=v.journal()
                    writes=list(v.writes)
                    with self.assertRaises(ValueError):
                        session_lifecycle.restore_clean(v.backend,(200000,40000),closed_epoch=True)
                    self.assertEqual(v.writes,writes)
                    self.assertEqual(v.journal(),old)

    def test_counter_failure_during_initial_prime_is_not_fallback_boundary(self):
        from broker_policy import CounterEpochFault
        from regulation_cycle import CounterSourceBoundary
        fault=CounterEpochFault('native_read')
        def prime(*args,**kwargs):
            raise fault
        self.v.collector.prime=prime
        journal=self.v.journal()
        with self.assertRaises(CounterEpochFault) as caught:
            self.run_cycle()
        self.assertIs(caught.exception,fault)
        self.assertNotIsInstance(caught.exception,CounterSourceBoundary)
        self.assertTrue(self.v.policy.closed and self.client.closed)
        self.assertEqual(self.v.writes,[])
        self.assertEqual(self.v.journal(),journal)
        self.assertEqual(self.rows,[])
        self.assertEqual(self.progress,0)

    def test_counter_failure_after_commit_is_not_pre_dispatch_fallback_boundary(self):
        from broker_policy import CounterEpochFault
        from regulation_cycle import CounterSourceBoundary
        original=self.v.collector.prime
        def prime(rates,**kwargs):
            if self.v.writes:
                raise CounterEpochFault('native_epoch')
            return original(rates,**kwargs)
        self.v.collector.prime=prime
        with self.assertRaises(CounterEpochFault) as caught:
            self.run_cycle()
        self.assertNotIsInstance(caught.exception,CounterSourceBoundary)
        self.assertEqual(self.v.writes,[(0,205.)])
        self.assertIn('unconfirmed_increase',self.v.journal())


    def test_closed_online_recovery_syncs_receipt_removal_before_replacement(self):
        from unittest.mock import Mock
        for fault in ('none','sync','reappears'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as directory:
                v=Virtual(directory)
                v.policy.close()
                original=v.journal()
                def sync(fd):
                    self.assertTrue(os.path.isdir(directory))
                    self.assertFalse(v.path.exists())
                    if fault=='sync':
                        raise OSError('fixture directory sync')
                    if fault=='reappears':
                        sqm.atomic_json(v.path,original)
                with patch.object(session_lifecycle.os,'fsync',side_effect=sync) as durable:
                    if fault=='none':
                        session_lifecycle.restore_clean(v.backend,(200000,40000),closed_epoch=True)
                    else:
                        # Reappearance fixture writes without recursively
                        # invoking the patched fsync.
                        if fault=='reappears':
                            def reappear(fd):
                                v.path.write_text(__import__('json').dumps(original))
                            durable.side_effect=reappear
                        with self.assertRaises((ValueError,OSError)):
                            session_lifecycle.restore_clean(v.backend,(200000,40000),closed_epoch=True)
                    durable.assert_called_once()
                self.assertEqual(v.writes,[])
                self.assertEqual(v.path.exists(),fault=='reappears')


    def test_native_probe_fault_or_quorum_loss_preserves_unconfirmed_journal(self):
        from unittest.mock import Mock
        from broker_policy import ProbeEpochFault
        import trusted_measurements
        for fault in ('transport','quorum','invalid'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as directory:
                v=Virtual(directory)
                client=LocalClient()
                def replies():
                    if not v.writes:
                        return v.rtts
                    if fault=='transport':
                        raise ProbeEpochFault('echo_transport')
                    return (None,None,14.) if fault=='quorum' else (True,12.,14.)
                probe=Mock(side_effect=replies)
                with trusted_measurements.owned_sources(lambda:v.counts,probe) as pair:
                    cycle=v.cycle(client,lambda:None)
                    cycle.collector=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors)
                    def wait():
                        v.advance((.5,.5) if v.now<16 else (195.,1.))
                    with self.assertRaises(ValueError):
                        session_lifecycle.run(cycle,count=32,stopping=lambda:False,
                            wait=wait,publish=lambda row:None,progress=lambda:None)
                    self.assertTrue(v.policy.closed and client.closed)
                    self.assertEqual(v.writes,[(0,205.)])
                    self.assertIn('unconfirmed_increase',v.journal())
                self.assertTrue(cycle.collector.retired)
                previous=probe.call_count
                with self.assertRaises(ValueError):
                    pair.probes()
                self.assertEqual(probe.call_count,previous)


class InheritedLeaseTests(unittest.TestCase):
    def test_held_descriptor_and_parent_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'supervisor.lock'
            with sqm.open_lock(path) as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                verify=native_backend.inherited_supervisor(lock.fileno(),os.getppid(),path)
                verify()
                self.assertFalse(os.get_inheritable(lock.fileno()))
                with patch.object(native_backend.os,'getppid',return_value=1):
                    with self.assertRaises(ValueError):
                        verify()

    def test_unlocked_or_unrelated_descriptor_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'supervisor.lock'
            with sqm.open_lock(path) as lock:
                with self.assertRaises(ValueError):
                    native_backend.inherited_supervisor(lock.fileno(),os.getppid(),path)
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with sqm.open_lock(path) as other:
                    with self.assertRaises(BlockingIOError):
                        native_backend.inherited_supervisor(other.fileno(),os.getppid(),path)

    def test_replaced_supervisor_inode_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'supervisor.lock'
            with sqm.open_lock(path) as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                verify=native_backend.inherited_supervisor(lock.fileno(),os.getppid(),path)
                path.rename(Path(tmp)/'old.lock')
                with sqm.open_lock(path):
                    pass
                with self.assertRaises(ValueError):
                    verify()

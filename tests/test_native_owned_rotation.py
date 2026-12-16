"""Offline contract of the stopped native ownership fixture."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_owned_rotation as trial
from virtual_regulation_fixture import LocalClient


class OwnedRotationTests(unittest.TestCase):
    def exercise(self,fail=False):
        clients=[]
        active=[]
        observations=[]
        @contextmanager
        def worker(rates,holds,budget):
            self.assertFalse(active)
            client=LocalClient(rates,holds)
            clients.append(client)
            active.append(client)
            def alive():
                self.assertFalse(client.closed)
            try:
                yield client,alive
            finally:
                active.pop()
                client.close()
        def observe():
            self.assertEqual(len(active),1)
            self.assertFalse(active[0].closed)
            observations.append(len(clients))
            if fail and len(clients)==2:
                raise ValueError('Injected observer fault')
            # Deliberately adversarial return: not a regulator input.
            return (None,None,None)
        with tempfile.TemporaryDirectory() as tmp:
            if fail:
                with self.assertRaisesRegex(ValueError,'Injected observer fault'):
                    trial.exercise(tmp,worker,observe,boundary=nullcontext)
                self.assertTrue(Path(tmp,'recovery.json').exists())
            else:
                result=trial.exercise(tmp,worker,observe,boundary=nullcontext)
                self.assertEqual(result,dict(samples=45,workers=3,rotations=2,
                    virtual_writes=0,owned_worker_observations=3))
                self.assertFalse(Path(tmp,'recovery.json').exists())
        self.assertEqual(observations,[1,2] if fail else [1,2,3])
        self.assertFalse(active)
        self.assertTrue(all(c.closed for c in clients))

    def test_virtual_rotation_uses_side_observations_but_not_their_values(self):
        self.exercise()

    def test_observer_failure_reaps_worker_and_retains_disposable_journal(self):
        self.exercise(fail=True)

    def test_wrong_platform_or_account_never_acquires_stopped_lease(self):
        for system,uid,user in (('Linux',0,None),('FreeBSD',1,None),
                ('FreeBSD',0,SimpleNamespace(pw_uid=0,pw_gid=1,pw_shell='/usr/sbin/nologin')),
                ('FreeBSD',0,SimpleNamespace(pw_uid=1,pw_gid=1,pw_shell='/bin/sh'))):
            with patch.object(trial.platform,'system',return_value=system), \
                 patch.object(trial.os,'geteuid',return_value=uid), \
                 patch.object(trial.pwd,'getpwnam',return_value=user), \
                 patch.object(trial.acceptance,'stopped_lease') as lease:
                row=trial.collect('nobody')
            self.assertFalse(row['ok'])
            self.assertFalse(row['production_authorization'])
            lease.assert_not_called()

    def test_real_source_ownership_boundary_and_failure_retirement(self):
        for fault in ('none','quorum','generation','final_state','cleanup'):
            with self.subTest(fault=fault):
                active=[]
                stamps=[]
                state=dict(ok=True,fingerprint='private')
                counter=Mock()
                counter.last_bracketed=True
                counter.native_reads=counter.parity_checks=0
                def count():
                    self.assertEqual(active,['counter','probe'])
                    counter.native_reads+=1
                    counter.parity_checks+=1
                    return (100,200)
                counter.side_effect=count
                probe=Mock(return_value=(10.,12.,14.) if fault!='quorum' else (None,None,1.))
                owner=Mock(epochs=1,active=counter,closed=False)
                pair=Mock(closed=False,counters=counter,probes=probe,counter_bracketed=Mock(return_value=True))
                counter.closed=False
                @contextmanager
                def factory(label,obj):
                    active.append(label)
                    try:
                        yield obj
                    finally:
                        self.assertEqual(active.pop(),label)
                        obj.closed=True
                        if label=='probe':
                            counter.closed=True
                            owner.active=None
                            if fault=='cleanup':
                                raise OSError('private cleanup')
                gate=Mock()
                @contextmanager
                def hold(stamp=None):
                    stamps.append(stamp)
                    if fault=='generation' and stamp is not None:
                        raise ValueError('private generation')
                    yield 'stamp'
                gate.hold.side_effect=hold
                def exercise(_tmp,_worker,observe,**kw):
                    for _ in range(3):
                        observe()
                    return dict(samples=45,workers=3,rotations=2,virtual_writes=0,
                                owned_worker_observations=3)
                with patch.object(trial.platform,'system',return_value='FreeBSD'), \
                     patch.object(trial.os,'geteuid',return_value=0), \
                     patch.object(trial.pwd,'getpwnam',return_value=SimpleNamespace(
                         pw_uid=1,pw_gid=1,pw_shell='/usr/sbin/nologin')), \
                     patch.object(trial.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                     patch.object(trial.acceptance,'stopped_observation',side_effect=[
                         state,dict(state,ok=False) if fault=='final_state' else state]), \
                     patch.object(trial.sqm,'route_identity',return_value='private'), \
                     patch.object(trial.sqm,'wan_interface_observation',return_value='inet 192.0.2.4'), \
                     patch.object(trial.shadow,'read_source',return_value=b'fixture'), \
                     patch.object(trial.native_library,'counter_epoch_owner',side_effect=lambda *a,**kw:factory('counter',owner)), \
                     patch.object(trial.native_measurement_epoch,'measurement_epoch',side_effect=lambda *a:factory('probe',pair)), \
                     patch.object(trial,'FirewallEpoch',return_value=gate), \
                     patch.object(trial,'exercise',side_effect=exercise):
                    row=trial.collect('nobody')
                self.assertEqual(row['ok'],fault=='none',row)
                self.assertFalse(active)
                self.assertTrue(owner.closed)
                self.assertTrue(pair.closed)
                self.assertTrue(counter.closed)
                self.assertIsNone(owner.active)
                self.assertFalse(row['native_backend_active'])
                self.assertFalse(row['production_authorization'])
                self.assertNotIn('private',str(row))
                self.assertEqual(stamps[0],None)
                self.assertTrue(all(v=='stamp' for v in stamps[1:]))
                if fault=='none':
                    self.assertEqual(row['native_observations'],5)
                    self.assertEqual(row['counter_parity_checks'],5)
                else:
                    self.assertNotIn('native_observations',row)

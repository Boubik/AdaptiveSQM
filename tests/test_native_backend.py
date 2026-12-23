"""Exercise real recovery-file primitives and virtual native I/O only."""
import fcntl
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence as ev
import broker_ipc
from broker_policy import Policy
import native_backend

SOURCE='a'*64
ROUTE='b'*64
SESSION='c'*64


class Fixture:
    def __init__(self,path):
        self.path=path
        self.now=10.
        self.live=((10,20),(200.,40.),(('down',),('up',)))
        self.writes=[]
        self.fault=None
        self.lease=True
        self.source=SOURCE
        self.route=ROUTE
        self.reader=ev.Reader(lambda:self.source,self.snapshot,lambda:self.route,
                              self.online,clock=lambda:self.now)
        first=self.reader.collect()
        self.policy=Policy(SESSION,first.identity,first.route,first.rates,
            (40000,8000),(300000,60000),active=True,clock=lambda:self.now)
        sqm.begin_journal(path,ROUTE,self.live)
        self.backend=native_backend.Backend(self.policy,self.reader,path,self.guard)

    def guard(self):
        if not self.lease:
            raise ValueError('Fixture lease lost')

    def snapshot(self):
        return self.live

    def online(self,route):
        if self.fault=='quorum':
            raise ValueError('Fixture quorum lost')
        return self.checked_route(route)

    def checked_route(self,route):
        if route!=self.route:
            raise ValueError('Fixture route changed')
        return route

    def write(self,live,i,rate):
        self.writes.append((i,rate))
        if live!=self.live:
            raise AssertionError('Fixture stale write')
        rates=list(live[1]); rates[i]=rate
        self.live=(live[0],tuple(rates),live[2])
        if self.fault=='write':
            raise OSError('Fixture uncertain write')
        return self.live

    def sample(self,traffic=(195.,1.),raw=.5,delay=.5,ready=True,quality=True):
        self.backend.observe_gain(self.reader.collect(),traffic,raw,delay,ready,quality)

    def baseline(self):
        for t in range(6,11):
            self.now=float(t)
            self.sample()

    def confirm(self):
        with patch.object(sqm,'snapshot',self.snapshot),patch.object(sqm,'checked_route',self.checked_route):
            return self.backend.confirm_gain()

    def request(self,rate=195000,sequence=1,direction='down'):
        return json.dumps(dict(schema=1,session=SESSION,sequence=sequence,
            operation='set_rate',direction=direction,rate_kbit=rate)).encode()

    def execute(self,*args,recover_freshness=False,**kw):
        with patch.object(sqm,'snapshot',self.snapshot),patch.object(sqm,'write_rate',self.write), \
                patch.object(sqm,'checked_route',self.checked_route):
            return broker_ipc.execute(self.policy,self.backend,self.request(*args,**kw),
                recover_freshness=recover_freshness)


class NativeBackendTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f=Fixture(Path(tmp.name)/'recovery.json')

    def journal(self):
        return sqm.read_recovery(self.f.path)

    def resume(self,target,stopping=lambda:False):
        f=self.f
        with patch.object(sqm,'snapshot',f.snapshot),patch.object(sqm,'write_rate',f.write), \
                patch.object(sqm,'checked_route',f.checked_route):
            return f.backend.resume_operating((200000,40000),target,stopping=stopping)

    def test_operating_resume_settles_each_direction_keeps_anchor(self):
        self.assertEqual(self.resume((220000,45000)),(220000,45000))
        self.assertEqual(self.f.writes,[(0,220.),(1,45.)])
        self.assertEqual(self.journal()['initial'],[200.,40.])
        self.assertEqual(self.journal()['allowed'],[[220.,45.]])
        self.assertNotIn('unconfirmed_increase',self.journal())
        self.assertIsNone(self.f.backend.gain.probe)
        self.assertEqual(self.f.policy.sequence,0)

    def test_operating_resume_expired_before_prepare_is_deferred_without_mutation(self):
        f=self.f
        before=f.path.read_bytes()
        original=f.reader.collect
        def slow():
            f.now+=3.
            raise ev.EvidenceFreshnessExpired('coherent slow fixture')
        with patch.object(f.reader,'collect',side_effect=slow):
            with self.assertRaises(native_backend.OperatingResumeDeferred):
                self.resume((220000,45000))
        self.assertEqual(f.path.read_bytes(),before)
        self.assertFalse(f.policy.closed)
        self.assertEqual(f.writes,[])
        self.assertEqual(f.policy.sequence,0)
        self.assertEqual(f.reader.collect,original)
        self.assertEqual(self.resume((220000,45000)),(220000,45000))

    def test_expired_resume_evidence_after_prepare_is_not_replayed(self):
        for expire_at,expected_writes,allowed in (
                (2,[],[[200.,40.],[220.,40.]]),
                (3,[(0,220.)],[[200.,40.],[220.,40.]]),
                (4,[(0,220.)],[[220.,40.]])):
            with self.subTest(expire_at=expire_at):
                self.setUp()
                f=self.f
                original=f.reader.collect
                calls=0
                def collect():
                    nonlocal calls
                    calls+=1
                    if calls==expire_at:
                        raise ev.EvidenceFreshnessExpired('coherent slow fixture')
                    return original()
                with patch.object(f.reader,'collect',side_effect=collect):
                    with self.assertRaises(ev.EvidenceFreshnessExpired):
                        self.resume((220000,45000))
                self.assertTrue(f.policy.closed)
                self.assertEqual(f.writes,expected_writes)
                self.assertEqual(self.journal()['allowed'],allowed)
                with self.assertRaises(ValueError):
                    self.resume((220000,45000))
                self.assertEqual(f.writes,expected_writes)

    def test_operating_resume_uncertain_mutation_has_exact_receipt_no_replay(self):
        self.f.fault='write'
        with self.assertRaises(OSError):
            self.resume((220000,45000))
        self.assertTrue(self.f.policy.closed)
        self.assertEqual(self.f.writes,[(0,220.)])
        self.assertEqual(self.journal()['initial'],[200.,40.])
        self.assertEqual(self.journal()['allowed'],[[200.,40.],[220.,40.]])
        with self.assertRaises(ValueError):
            self.resume((220000,45000))
        self.assertEqual(len(self.f.writes),1)

    def test_operating_resume_requires_exact_source_route_and_bounds(self):
        for fault in ('bounds','route','quorum','sequence'):
            with self.subTest(fault=fault):
                self.setUp()
                if fault=='route': self.f.route='f'*64
                if fault=='quorum': self.f.fault='quorum'
                if fault=='sequence': self.f.policy.sequence=1
                with self.assertRaises(ValueError):
                    self.resume((310000,45000) if fault=='bounds' else (220000,45000))
                self.assertEqual(self.f.writes,[])
                self.assertEqual(self.journal()['allowed'],[[200.,40.]])

    def test_operating_resume_stop_between_directions_remains_settled(self):
        self.assertEqual(self.resume((220000,45000),lambda:bool(self.f.writes)),(220000,40000))
        self.assertEqual(self.journal()['allowed'],[[220.,40.]])
        self.assertEqual(self.f.writes,[(0,220.)])

    def test_decrease_commits_existing_session_journal(self):
        f=self.f
        intent=f.execute()
        self.assertEqual(intent.desired,(195000,40000))
        self.assertEqual(f.writes,[(0,195.)])
        self.assertEqual(self.journal()['initial'],[200.,40.])
        self.assertEqual(self.journal()['allowed'],[[195.,40.]])
        self.assertNotIn('unconfirmed_increase',self.journal())
        self.assertFalse(f.policy.closed)

    def test_increase_marker_and_exact_rollback(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        self.assertEqual(self.journal()['unconfirmed_increase'],
                         dict(direction=0,before=[200.,40.],after=[203.,40.]))
        f.now+=2
        f.execute(200000,2)
        self.assertEqual(self.journal()['allowed'],[[200.,40.]])
        self.assertNotIn('unconfirmed_increase',self.journal())
        self.assertEqual(f.writes,[(0,203.),(0,200.)])

    def test_unconfirmed_increase_blocks_unrelated_write(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        f.now+=2
        with self.assertRaises(ValueError):
            f.execute(39000,2,'up')
        self.assertEqual(f.writes,[(0,203.)])
        self.assertIn('unconfirmed_increase',self.journal())
        self.assertTrue(f.policy.closed)

    def test_uncertain_native_write_retains_before_and_after(self):
        f=self.f
        f.fault='write'
        with self.assertRaises(OSError):
            f.execute()
        self.assertEqual(self.journal()['allowed'],[[200.,40.],[195.,40.]])
        self.assertEqual(f.live[1],(195.,40.))
        self.assertTrue(f.policy.closed)
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(len(f.writes),1)

    def test_route_change_after_prepare_blocks_write(self):
        f=self.f
        original=f.backend.prepare
        def prepare(intent):
            original(intent)
            f.route='d'*64
        f.backend.prepare=prepare
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(f.writes,[])
        self.assertEqual(self.journal()['allowed'],[[200.,40.],[195.,40.]])
        self.assertTrue(f.policy.closed)

    def test_changed_journal_after_prepare_blocks_write(self):
        f=self.f
        original=f.backend.prepare
        def prepare(intent):
            original(intent)
            j=self.journal()
            j['initial']=[199.,40.]
            sqm.atomic_json(f.path,j)
        f.backend.prepare=prepare
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(f.writes,[])
        self.assertTrue(f.policy.closed)

    def test_lost_lock_after_prepare_blocks_write(self):
        f=self.f
        original=f.backend.prepare
        def prepare(intent):
            original(intent)
            f.lease=False
        f.backend.prepare=prepare
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(f.writes,[])
        self.assertTrue(f.policy.closed)

    def test_old_authorization_expiry_during_fresh_recheck(self):
        f=self.f
        original=f.reader.collect
        calls=[]
        def collect():
            calls.append(1)
            if len(calls)==2:
                f.now+=2.001
            return original()
        f.reader.collect=collect
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(f.writes,[])
        self.assertTrue(f.policy.closed)

    def test_expired_prepared_rollback_cancels_without_dispatch(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        receipt=self.journal()
        f.now=14.
        original=f.backend.prepare
        def prepare(intent):
            original(intent)
            f.now+=2.001
        f.backend.prepare=prepare
        with self.assertRaises(broker_ipc.TransactionDeferred):
            f.execute(200000,2,recover_freshness=True)
        self.assertEqual(self.journal(),receipt)
        self.assertEqual(f.writes,[(0,203.)])
        self.assertFalse(f.policy.closed)
        self.assertIsNone(f.policy.pending)
        self.assertEqual(f.policy.sequence,2)
        self.assertIsNotNone(f.backend.gain.probe)
        f.backend.prepare=original
        f.now+=1.
        f.execute(200000,3,recover_freshness=True)
        self.assertEqual(f.writes,[(0,203.),(0,200.)])
        self.assertNotIn('unconfirmed_increase',self.journal())

    def test_expired_new_increase_removes_only_its_unattempted_marker(self):
        f=self.f
        f.baseline()
        receipt=self.journal()
        original=f.backend.prepare
        def prepare(intent):
            original(intent)
            f.now+=3.
        f.backend.prepare=prepare
        with self.assertRaises(broker_ipc.TransactionDeferred):
            f.execute(203000,recover_freshness=True)
        self.assertEqual(self.journal(),receipt)
        self.assertEqual(f.writes,[])
        self.assertFalse(f.policy.closed)
        self.assertIsNone(f.backend.authorized)
        self.assertIsNone(f.backend.gain.probe)

    def test_expired_post_dispatch_evidence_is_read_only_retried(self):
        f=self.f
        original=f.reader.collect
        calls=[]
        def collect():
            calls.append(1)
            if len(calls)==3:
                raise ev.EvidenceFreshnessExpired('fixture readback expiry')
            return original()
        f.reader.collect=collect
        f.execute(recover_freshness=True)
        self.assertEqual(len(calls),4)
        self.assertEqual(f.writes,[(0,195.)])
        self.assertEqual(self.journal()['allowed'],[[195.,40.]])
        self.assertFalse(f.policy.closed)

    def test_expired_completion_refreshes_proof_not_native_write(self):
        f=self.f
        original=f.backend.complete
        def complete(intent,**kw):
            f.now+=3.
            return original(intent,**kw)
        f.backend.complete=complete
        f.execute(recover_freshness=True)
        self.assertEqual(f.writes,[(0,195.)])
        self.assertEqual(self.journal()['allowed'],[[195.,40.]])
        self.assertFalse(f.policy.closed)

    def test_expired_cancel_refuses_changed_receipt_or_route(self):
        for fault in ('journal','route','snapshot','lease'):
            with self.subTest(fault=fault):
                self.setUp()
                f=self.f
                original=f.backend.prepare
                def prepare(intent):
                    original(intent)
                    f.now+=3.
                    if fault=='journal':
                        row=self.journal()
                        row['initial']=[198.,40.]
                        sqm.atomic_json(f.path,row)
                    elif fault=='route':
                        f.route='f'*64
                    elif fault=='snapshot':
                        f.live=(f.live[0],(201.,40.),f.live[2])
                    else:
                        f.lease=False
                f.backend.prepare=prepare
                with self.assertRaises(ValueError) as caught:
                    f.execute(recover_freshness=True)
                self.assertNotIsInstance(caught.exception,broker_ipc.TransactionDeferred)
                self.assertTrue(f.policy.closed)
                self.assertEqual(f.writes,[])
                self.assertEqual(len(self.journal()['allowed']),2)

    def test_dispatch_exception_never_cancels_or_replays(self):
        f=self.f
        def write(live,i,rate):
            f.writes.append((i,rate))
            raise ev.EvidenceFreshnessExpired('fixture uncertain dispatch')
        f.write=write
        with self.assertRaises(ev.EvidenceFreshnessExpired):
            f.execute(recover_freshness=True)
        self.assertEqual(f.writes,[(0,195.)])
        self.assertEqual(len(self.journal()['allowed']),2)
        self.assertTrue(f.policy.closed)

    def test_all_readback_attempts_expire_retain_authority(self):
        f=self.f
        original=f.reader.collect
        calls=[]
        def collect():
            calls.append(1)
            if len(calls)>=3:
                raise ev.EvidenceFreshnessExpired('fixture readback expiry')
            return original()
        f.reader.collect=collect
        with self.assertRaises(ev.EvidenceFreshnessExpired):
            f.execute(recover_freshness=True)
        self.assertEqual(len(calls),5)
        self.assertEqual(f.writes,[(0,195.)])
        self.assertEqual(len(self.journal()['allowed']),2)
        self.assertTrue(f.policy.closed)

    def test_external_change_never_prepares(self):
        f=self.f
        f.live=(f.live[0],(201.,40.),f.live[2])
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(f.writes,[])
        self.assertEqual(self.journal()['allowed'],[[200.,40.]])

    def test_unresolved_session_journal_never_overwritten(self):
        f=self.f
        j=self.journal()
        j['allowed']=[[200.,40.],[199.,40.]]
        sqm.atomic_json(f.path,j)
        with self.assertRaises(ValueError):
            f.execute()
        self.assertEqual(self.journal(),j)
        self.assertEqual(f.writes,[])


    def test_increase_without_independent_demand_never_prepares(self):
        f=self.f
        with self.assertRaises(ValueError):
            f.execute(203000)
        self.assertEqual(f.writes,[])
        self.assertEqual(self.journal()['allowed'],[[200.,40.]])
        self.assertNotIn('unconfirmed_increase',self.journal())
        self.assertTrue(f.policy.closed)

    def test_independent_gain_clears_marker_and_allows_other_write(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        self.assertFalse(f.confirm())
        for t in (11.,12.,13.):
            f.now=t
            f.sample((199.,1.))
        self.assertTrue(f.confirm())
        self.assertNotIn('unconfirmed_increase',self.journal())
        self.assertEqual(self.journal()['initial'],[200.,40.])
        f.now=14.
        f.execute(39000,2,'up')
        self.assertEqual(f.writes,[(0,203.),(1,39.)])

    def test_low_gain_or_bad_quality_cannot_clear_marker(self):
        for traffic,quality in (((195.,1.),True),((199.,1.),False),((199.,30.),True)):
            with self.subTest(traffic=traffic,quality=quality),tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                f.baseline()
                f.execute(203000)
                for t in (11.,12.,13.):
                    f.now=t
                    f.sample(traffic,quality=quality)
                self.assertFalse(f.confirm())
                self.assertIn('unconfirmed_increase',sqm.read_recovery(f.path))
                f.now=14.
                f.execute(200000,2)
                self.assertNotIn('unconfirmed_increase',sqm.read_recovery(f.path))

    def test_expired_confirmation_retains_marker(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        for t in (11.,12.,13.):
            f.now=t
            f.sample((199.,1.))
        f.now=19.
        self.assertFalse(f.confirm())
        self.assertIn('unconfirmed_increase',self.journal())

    def test_changed_marker_cannot_be_confirmed(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        for t in (11.,12.,13.):
            f.now=t
            f.sample((199.,1.))
        j=self.journal()
        j['unconfirmed_increase']['before']=[199.,40.]
        sqm.atomic_json(f.path,j)
        with self.assertRaises(ValueError):
            f.confirm()
        self.assertEqual(self.journal(),j)
        self.assertTrue(f.policy.closed)


    def test_replayed_sample_closes_without_mutation(self):
        f=self.f
        f.sample()
        with self.assertRaises(ValueError):
            f.sample()
        self.assertTrue(f.policy.closed)
        self.assertEqual(f.writes,[])

    def test_clustered_samples_do_not_authorize_increase(self):
        f=self.f
        for t in (9.6,9.7,9.8,9.9,10.):
            f.now=t
            f.sample()
        with self.assertRaises(ValueError):
            f.execute(203000)
        self.assertEqual(f.writes,[])

    def test_gap_after_increase_cannot_be_confirmed(self):
        f=self.f
        f.baseline()
        f.execute(203000)
        for t in (11.,14.,15.,16.):
            f.now=t
            f.sample((199.,1.))
        self.assertFalse(f.confirm())
        self.assertIn('unconfirmed_increase',self.journal())


class NativeLeaseTests(unittest.TestCase):
    def test_existing_lock_contention_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths=tuple(Path(tmp)/n for n in ('installer.lock','management.lock',
                                               'supervisor.lock','writer.lock'))
            with sqm.open_lock(paths[-1]) as held:
                fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    with native_backend.lease(paths):
                        pass
                # The partially acquired earlier locks must be released.
                with native_backend.lease(paths[:-1]) as verify:
                    verify()
            with native_backend.lease(paths) as verify:
                verify()
                with self.assertRaises(BlockingIOError):
                    with native_backend.lease(paths):
                        pass
            with native_backend.lease(paths) as verify:
                verify()

    def test_replaced_lock_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'writer.lock'
            with native_backend.lease((path,)) as verify:
                verify()
                path.rename(Path(tmp)/'old.lock')
                with sqm.open_lock(path):
                    pass
                with self.assertRaises(ValueError):
                    verify()

    def test_prepared_trial_final_journal_gate_runs_after_fresh_evidence(self):
        for fault in ('none','stop','receipt'):
            with tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                f.path.unlink()
                events=[]
                def checked_route(route):
                    events.append('route')
                    return f.checked_route(route)
                def before_journal():
                    self.assertEqual(events[-1],'route')
                    events.append('final_gate')
                    if fault=='stop':
                        raise ValueError('fixture stop')
                    if fault=='receipt':
                        sqm.begin_journal(f.path,ROUTE,f.live)
                # The deliberately appearing receipt is created by the
                # fixture callback, not by the backend under test.
                original=sqm.begin_journal
                def create(*args,**kwargs):
                    events.append('begin')
                    return original(*args,**kwargs)
                with patch.object(native_backend,'STATE',Path(tmp)), \
                        patch.object(native_backend.install_guard,'check'), \
                        patch.object(native_backend,'lifecycle_guard'), \
                        patch.object(sqm,'checked_route',side_effect=checked_route), \
                        patch.object(sqm,'snapshot',side_effect=f.snapshot), \
                        patch.object(sqm,'begin_journal',side_effect=create) as write:
                    if fault=='none':
                        with native_backend.begin_backend(f.policy,f.reader,30.,f.guard,
                                before_journal=before_journal):
                            self.assertTrue(f.path.exists())
                        self.assertEqual(events[-3:],['route','final_gate','begin'])
                        write.assert_called_once()
                    else:
                        with self.assertRaises(ValueError):
                            with native_backend.begin_backend(f.policy,f.reader,30.,f.guard,
                                    before_journal=before_journal):
                                self.fail('unexpected backend')
                        self.assertEqual(write.call_count,int(fault=='receipt'))
                        self.assertEqual(f.path.exists(),fault=='receipt')
                self.assertTrue(f.policy.closed)
                self.assertEqual(f.writes,[])

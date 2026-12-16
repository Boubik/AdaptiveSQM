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

    def execute(self,*args,**kw):
        with patch.object(sqm,'snapshot',self.snapshot),patch.object(sqm,'write_rate',self.write), \
                patch.object(sqm,'checked_route',self.checked_route):
            return broker_ipc.execute(self.policy,self.backend,self.request(*args,**kw))


class NativeBackendTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f=Fixture(Path(tmp.name)/'recovery.json')

    def journal(self):
        return sqm.read_recovery(self.f.path)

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

    def test_native_final_dispatch_callback_cannot_expire_or_revoke_authorization(self):
        for fault in ('clock','closed','pending'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                def dispatch():
                    if fault=='clock':
                        f.now+=2.001
                    elif fault=='closed':
                        f.policy.close()
                    else:
                        f.policy.pending=None
                f.backend.dispatch_check=dispatch
                with self.assertRaises(ValueError):
                    f.execute()
                self.assertTrue(f.policy.closed)
                self.assertEqual(f.writes,[])
                self.assertEqual(f.live[1],(200.,40.))
                self.assertEqual(sqm.read_recovery(f.path)['allowed'],[[200.,40.],[195.,40.]])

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


    def test_fast_gain_window_requires_elapsed_time_and_clean_intervening_samples(self):
        for fault in ('none','quality','demand','filtered'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                for tick in range(1,14):
                    f.now=10+tick*.25
                    bad=tick in (2,5,8,11)
                    f.sample(traffic=(1.,1.) if bad and fault=='demand' else (195.,1.),
                             quality=not(bad and fault=='quality'),
                             delay=35. if bad and fault=='filtered' else .5)
                    self.assertEqual(f.backend.gain.eligible()[0],tick==13 and fault=='none')
                self.assertEqual(f.writes,[])
                if fault=='none':
                    f.execute(203000)
                    self.assertIn('unconfirmed_increase',sqm.read_recovery(f.path))
                    self.assertFalse(f.confirm())
                else:
                    with self.assertRaises(ValueError):
                        f.execute(203000)
                    self.assertEqual(f.writes,[])
                    self.assertNotIn('unconfirmed_increase',sqm.read_recovery(f.path))

    def test_faster_post_increase_confirmation_still_requires_time_and_quality(self):
        for fault in (False,True):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp)/'recovery.json')
                f.baseline()
                f.execute(203000)
                for tick in range(1,13):
                    f.now=10+tick*.25
                    f.sample((199.,1.),quality=not(fault and tick==6))
                    if tick<12:
                        self.assertFalse(f.confirm())
                        self.assertIn('unconfirmed_increase',sqm.read_recovery(f.path))
                self.assertEqual(f.confirm(),not fault)
                self.assertEqual('unconfirmed_increase' in sqm.read_recovery(f.path),fault)
                self.assertEqual(f.writes,[(0,203.)])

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

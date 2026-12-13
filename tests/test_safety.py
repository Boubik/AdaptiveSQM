import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from test_controller import sqm, Sim

class SafetyTests(unittest.TestCase):
    def test_route_identity_checks_all_targets(self):
        outputs=['pppoe0: flags\n\tinet 192.0.2.2 --> 192.0.2.1 netmask 0xffffffff\n'] + [' gateway: 192.0.2.1\n interface: pppoe0\n']*3
        with patch.object(sqm,'run',side_effect=outputs): first=sqm.route_identity()
        with patch.object(sqm,'run',side_effect=outputs): self.assertEqual(first,sqm.route_identity())
        with patch.object(sqm,'run',side_effect=outputs[:-1]+[' interface: vtnet0\n']):
            with self.assertRaises(ValueError): sqm.route_identity()

    def test_telemetry_survives_own_write(self):
        s=Sim()
        for _ in range(5): s.sample((188.,6.),12)
        self.assertTrue(s.actions)
        s.sample((188.,6.),12)
        self.assertEqual(s.ctl.metrics['samples_30s'],6)
        self.assertEqual(len(s.ctl.hist),1)
        self.assertEqual(s.ctl.metrics['observed_capacity_p90_15m'][0],188.)

    def test_window_expires(self):
        c=sqm.Controller((100,15),(None,None))
        c.step(1,(200,41),(0,0),100,raw=100)
        c.step(122,(200,41),(0,0),0,raw=0)
        self.assertEqual(c.metrics['samples_120s'],1)
        self.assertEqual(c.metrics['rtt_p90_120s'],0)

    def test_backoff(self):
        s=Sim()
        for _ in range(13): s.sample((188.8,6),12)
        self.assertEqual(s.results[-1]['retry_seconds'],300)
        s.t+=301
        for _ in range(13): s.sample((188.8,6),12)
        self.assertEqual(s.results[-1]['retry_seconds'],600)

    def test_journal_recovers_pending_write(self):
        expected=((10000,10001),(200.,41.),('a','b'))
        live=(expected[0],(202.,41.),expected[2])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json'
            sqm.atomic_json(p,{'schema':1,'route':'same','identity':sqm.normalized((live[0],live[2])), 'initial':[200.,41.], 'allowed':[[200.,41.],[202.,41.]]})
            with patch.object(sqm,'route_identity',return_value='same'),patch.object(sqm,'snapshot',return_value=live),patch.object(sqm,'verify_online'),patch.object(sqm,'write_rate',return_value=expected) as write:
                self.assertEqual(sqm.restore_journal(p),expected[1]); write.assert_called_once_with(live,0,200.)
            self.assertFalse(p.exists())

    def test_journal_refuses_external_rate(self):
        live=((10000,10001),(199.,41.),('a','b'))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json'
            sqm.atomic_json(p,{'schema':1,'route':'same','identity':sqm.normalized((live[0],live[2])), 'initial':[200.,41.], 'allowed':[[200.,41.],[202.,41.]]})
            with patch.object(sqm,'route_identity',return_value='same'),patch.object(sqm,'snapshot',return_value=live),patch.object(sqm,'write_rate') as write:
                with self.assertRaises(RuntimeError): sqm.restore_journal(p)
                write.assert_not_called()
            self.assertTrue(p.exists())

    def test_journal_refuses_changed_route(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json'; sqm.begin_journal(p,'same',((10000,10001),(200.,41.),('a','b')))
            with patch.object(sqm,'route_identity',return_value='other'),patch.object(sqm,'snapshot') as snap:
                with self.assertRaises(RuntimeError): sqm.restore_journal(p)
                snap.assert_not_called()
            self.assertTrue(p.exists())

    def test_cache_fresh_route_only(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json'
            obj={'schema':1,'saved_at':time.time(),'route':'a','identity':[], 'baseline':{h:[8.]*15 for h in sqm.TARGETS}}
            sqm.atomic_json(p,obj)
            self.assertEqual(sqm.read_cache(p,'a',[])['baseline'],obj['baseline'])
            self.assertIsNone(sqm.read_cache(p,'b',[]))
            obj['saved_at']-=86401; sqm.atomic_json(p,obj)
            self.assertIsNone(sqm.read_cache(p,'a',[]))

    def test_same_route_floor_does_not_ratchet_down(self):
        saved={'route':'a','initial':[200.,41.]}
        self.assertEqual(sqm.resolve_floors((None,None),sqm.recovery_floor_anchor(saved,'a',(100.,20.))),(40.,8.2))
        self.assertEqual(sqm.resolve_floors((None,None),sqm.recovery_floor_anchor(saved,'b',(100.,20.))),(20.,4.))
        self.assertEqual(sqm.resolve_floors((15.,None),sqm.recovery_floor_anchor(saved,'a',(100.,20.))),(15.,8.2))

    def test_calibration_independent_target_matching(self):
        a,b,c=sqm.TARGETS
        cached={a:[8.]*15,b:[12.]*15,c:[20.]*15}
        self.assertEqual(sqm.calibration_matches(cached,{a:[9.]*5,b:[13.]*5,c:[]}),(a,b))
        self.assertEqual(sqm.calibration_matches(cached,{a:[9.]*5,b:[25.]*5,c:[22.]*5}),(a,c))
        self.assertEqual(sqm.calibration_matches(cached,{a:[9.]*4,b:[25.]*5,c:[]} ),())

    def test_cache_refuses_malformed_unsafe_and_oversized_state(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json'
            data={'schema':1,'saved_at':time.time(),'route':'a','identity':[], 'baseline':{h:[8.]*15 for h in sqm.TARGETS}}
            for invalid in ([True]*15,['8']*15,'8'*15,[1000.]*15):
                obj=dict(data,baseline=dict(data['baseline']))
                obj['baseline'][sqm.TARGETS[0]]=invalid
                sqm.atomic_json(p,obj)
                self.assertIsNone(sqm.read_cache(p,'a',[]))
            sqm.atomic_json(p,data)
            p.chmod(0o644)
            self.assertIsNone(sqm.read_cache(p,'a',[]))
            p.unlink()
            target=Path(d)/'target'
            sqm.atomic_json(target,data)
            p.symlink_to(target)
            self.assertIsNone(sqm.read_cache(p,'a',[]))
            p.unlink()
            p.write_bytes(b' '*65537)
            p.chmod(0o600)
            self.assertIsNone(sqm.read_cache(p,'a',[]))

    def test_private_dir_rejects_world_access(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'public';p.mkdir(mode=0o755);p.chmod(0o755)
            with self.assertRaises(ValueError): sqm.private_dir(p)

    def test_snapshot_fixture(self):
        rules='60001 queue 10000 ip from any to any in via pppoe0 // synthetic SQM_DOWN_QUEUE\n60002 queue 10001 ip from any to any out via pppoe0 // synthetic SQM_UP_QUEUE\n'
        queues='q10000 50 sl. 0 flows (1 buckets) sched 10000 weight 100 lmax 0 pri 0 droptail\nq10001 50 sl. 0 flows (1 buckets) sched 10001 weight 100 lmax 0 pri 0 droptail\n'
        sched=''.join(f'{i}: {r:.3f} Mbit/s    0 ms burst 0\n sched {i} type FQ_CODEL flags 0x0 0 buckets 1 active\n FQ_CODEL target 5ms interval 100ms quantum 1492 limit 1024 flows 1024 ECN\n   Children flowsets: {i}\n' for i,r in [(10000,200),(10001,41)])
        with patch.object(sqm,'run',side_effect=[rules,queues,sched]): self.assertEqual(sqm.snapshot()[:2],((10000,10001),(200.,41.)))
        with patch.object(sqm,'run',side_effect=[rules+'60003 queue 10000 ip from any to any\n',queues,sched]):
            with self.assertRaises(ValueError): sqm.snapshot()

    def test_chronic_long_distinct_from_short_windows(self):
        c=sqm.Controller((100,15),(None,None))
        # Sparse moderate events: no recent sustained or severe burst.
        # Seed 65 samples over a little more than a minute, one spike per five.
        for t in range(1,66):
            raw=35 if t%5==0 else 5
            c.hist.append((t,(1,40),raw,5))
        found=c.classify(65,(200,41),True)
        self.assertEqual(found[0][:2],(1,'chronic_long'))

    def test_suspended_journal_same_route_keeps_initial(self):
        live=((10000,10001),(200.,41.),('a','b'))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json'
            sqm.begin_journal(p,'route',live)
            j=sqm.read_json(p);j['suspended']=True;j['allowed']=[[202.,41.]];sqm.atomic_json(p,j)
            changed=(live[0],(202.,41.),live[2])
            with patch.object(sqm,'write_rate') as write:
                self.assertEqual(sqm.begin_journal(p,'route',changed,resume=True),[200.,41.])
                write.assert_not_called()
            self.assertFalse(sqm.journal_suspended(p))

    def test_suspended_journal_new_route_never_replays_old_rates(self):
        live=((10000,10001),(200.,41.),('a','b'))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json';sqm.begin_journal(p,'old',live)
            j=sqm.read_json(p);j['suspended']=True;sqm.atomic_json(p,j)
            changed=(live[0],(190.,40.),live[2])
            j['allowed']=[list(changed[1])];sqm.atomic_json(p,j)
            with patch.object(sqm,'write_rate') as write:
                self.assertEqual(sqm.begin_journal(p,'new',changed,resume=True),[190.,40.])
                write.assert_not_called()
            self.assertEqual(sqm.read_json(p.with_name('last-wan-recovery.json'))['route'],'old')

    def test_suspended_journal_same_route_external_rate_refused(self):
        live=((10000,10001),(200.,41.),('a','b'))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json';sqm.begin_journal(p,'route',live)
            j=sqm.read_json(p);j['suspended']=True;sqm.atomic_json(p,j)
            with self.assertRaisesRegex(RuntimeError,'external bandwidth'):
                sqm.begin_journal(p,'route',(live[0],(190.,40.),live[2]),resume=True)
            self.assertTrue(sqm.journal_suspended(p))

    def test_checked_route_classifies_loss_and_change(self):
        with patch.object(sqm,'route_identity',side_effect=ValueError('no IPv4')):
            with self.assertRaises(sqm.WANInterrupted): sqm.checked_route()
        with patch.object(sqm,'route_identity',return_value='new'):
            with self.assertRaises(sqm.WANInterrupted): sqm.checked_route('old')

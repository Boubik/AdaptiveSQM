"""Opt-in retry experiment: pure logic and virtual trusted broker only."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,sqm
from session_lifecycle import restore_clean

RATES=(200.,40.)


class AdaptiveRetryTests(unittest.TestCase):
    def arm(self,enabled=True,direction=0):
        ctl=sqm.Controller((40.,8.),(300.,60.),adaptive_retry=enabled,
                           diagnostic_history=False)
        trial=list(RATES)
        trial[direction]+=2.
        ctl.retry_delay[direction]=600
        ctl.probe=dict(i=direction,old=RATES[direction],new=trial[direction],
                       before=.98*RATES[direction],samples=[.98*RATES[direction]])
        d=ctl.finish_probe(10.,'no_confirmed_gain',300)
        ctl.applied(10.,tuple(trial),d)
        return ctl

    def trace(self,ctl,direction=0,*,fault=None,floor=0.,end=310):
        demand=(195.,1.) if direction==0 else (1.,39.)
        for t in range(11,end+1):
            if fault=='gap' and 100<=t<=103:
                continue
            traffic=(.1,.1) if t<=80 else demand
            if fault=='continuous':
                traffic=demand
            elif fault=='mixed' and t==300:
                traffic=(195.,39.)
            d=ctl.step(t,RATES,traffic,35. if fault=='latency' and t==200 else 1.,
                       probe_quality_ok=not(fault=='quality' and t==200),retry_floor=floor)
            if d is not None:
                return t,d
        return None

    def test_one_shot_rearm_both_directions_preserves_backoff_and_scale(self):
        for i in (0,1):
            with self.subTest(direction=i):
                ctl=self.arm(direction=i)
                self.assertEqual(ctl.blocked_until[i],610.)
                self.assertEqual(ctl.retry_delay[i],1200)
                self.assertEqual(ctl.increase_scale[i],.5)
                at,d=self.trace(ctl,i)
                self.assertEqual(at,310)
                self.assertEqual(d[0],i)
                self.assertEqual(ctl.retry_rearms[i],1)
                self.assertEqual(ctl.retry_rearms[1-i],0)
                self.assertIsNone(ctl.retry_episode)
                self.assertEqual(ctl.retry_delay[i],1200)
                self.assertEqual(ctl.increase_scale[i],.5)
                ctl.applied(at,RATES,d)
                trial=list(RATES)
                trial[i]=d[1]
                rollback=ctl.finish_probe(at+8,'no_confirmed_gain',300)
                ctl.applied(at+8,tuple(trial),rollback)
                self.assertEqual(ctl.blocked_until[i],at+8+1200)
                self.assertEqual(ctl.retry_delay[i],1800)

    def test_default_and_uncertain_or_continuous_demand_do_not_rearm(self):
        for fault in ('default','continuous','gap','quality','latency','mixed'):
            with self.subTest(fault=fault):
                ctl=self.arm(enabled=fault!='default')
                self.assertIsNone(self.trace(ctl,fault=fault))
                self.assertEqual(ctl.blocked_until[0],610.)
                self.assertEqual(ctl.retry_rearms,[0,0])

    def test_trusted_floor_and_new_rate_epoch(self):
        ctl=self.arm()
        self.assertIsNone(self.trace(ctl,floor=400.))
        for t in range(311,400):
            self.assertIsNone(ctl.step(t,RATES,(195.,1.),1.,retry_floor=400.))
        self.assertEqual(ctl.step(400,RATES,(195.,1.),1.,retry_floor=400.)[0],0)
        ctl=self.arm()
        ctl.step(11.,(200.,39.),(.1,.1),1.)
        self.assertIsNone(ctl.retry_episode)
        ctl=self.arm()
        ctl.reset()
        self.assertIsNone(ctl.retry_episode)
        self.assertEqual(ctl.retry_rearms,[0,0])

    def test_channel_inherited_hold_and_independent_gate_remain_authoritative(self):
        for fault in (None,'quorum','long_hold'):
            with self.subTest(fault=fault):
                floor=700. if fault=='long_hold' else 400.
                engine=LocalClient(holds=(floor,0.),adaptive_retry=True).engine
                engine.ctl=self.arm()
                for seq,t in enumerate(range(11,402),1):
                    row=dict(schema=1,kind='sample',sequence=seq,at=float(t),
                        rates=[200000,40000],traffic=[.1,.1] if t<=80 else [195.,1.],
                        raw=1.,delay=1.,ready=True,quality=True,
                        quorum=not(fault=='quorum' and t==200),gain_state='idle',
                        increase_allowed=[t>=401,False])
                    if not row['quorum']:
                        row.update(raw=None,delay=None,ready=False,quality=False)
                    proposal=engine.step(row)['decision']
                    if fault is None and t==401:
                        self.assertIsNotNone(proposal)
                        self.assertEqual(proposal[0],0)
                    else:
                        self.assertIsNone(proposal)
                self.assertEqual(engine.ctl.retry_rearms,[1,0] if fault is None else [0,0])

    def test_ordinary_first_retry_never_shortened(self):
        ctl=sqm.Controller((40.,8.),(300.,60.),adaptive_retry=True)
        ctl.probe=dict(i=0,old=200.,new=205.,before=195.,samples=[195.])
        d=ctl.finish_probe(10.,'no_confirmed_gain',300)
        ctl.applied(10.,(205.,40.),d)
        self.assertIsNone(ctl.retry_episode)
        self.assertEqual(ctl.blocked_until[0],310.)


def virtual_recovery(enabled):
    with tempfile.TemporaryDirectory() as tmp,patch.object(sqm,'run',
            side_effect=ValueError('Native I/O prohibited')):
        v=Virtual(tmp)
        client=LocalClient(adaptive_retry=enabled,diagnostic_history=False)
        cycle=v.cycle(client,lambda:None)
        rollbacks=0
        second=None
        first_retry=None
        confirmed=None
        try:
            cycle.start()
            for tick in range(1,1101):
                idle=tick<=16 or (second is not None and tick<=second+75)
                capacity=260. if second is not None and tick>second+75 else 200.
                traffic=(.1,.1) if idle else (min(capacity,v.live[1][0])*.98,1.)
                v.advance(traffic)
                row=cycle.step()
                if idle and row['committed']:
                    raise ValueError('Idle fixture write')
                if row['verified_rollback']:
                    rollbacks+=1
                    if rollbacks==2:
                        second=tick
                if second is not None and tick>second and row['committed'] and first_retry is None:
                    first_retry=tick
                if v.journal()['allowed']!=[list(v.live[1])] or v.live[1][1]!=40.:
                    raise ValueError('Unexpected fixture rate or recovery state')
                if row['gain_confirmed']:
                    confirmed=tick
                    break
            if second is None or first_retry is None or confirmed is None or rollbacks!=2:
                raise ValueError('Fixture did not recover after two no-gain probes')
            result=dict(retry_after=first_retry-second,confirmed_after=confirmed-second,
                        rearms=list(client.engine.ctl.retry_rearms),rollbacks=rollbacks,
                        writes=len(v.writes))
            client.close()
            restore_clean(v.backend,(200000,40000))
            if v.path.exists() or v.live[1]!=RATES:
                raise ValueError('Fixture restore failed')
            return result
        finally:
            cycle.close()


class VirtualAdaptiveRetryTests(unittest.TestCase):
    def test_new_demand_episode_can_retry_earlier_without_bypassing_broker(self):
        baseline=virtual_recovery(False)
        experimental=virtual_recovery(True)
        self.assertGreaterEqual(baseline['retry_after'],600)
        self.assertGreaterEqual(experimental['retry_after'],300)
        self.assertLess(experimental['confirmed_after'],baseline['confirmed_after'])
        self.assertEqual(baseline['rearms'],[0,0])
        self.assertEqual(experimental['rearms'],[1,0])
        self.assertEqual(experimental['writes'],baseline['writes'])

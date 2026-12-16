#!/usr/bin/env python3
"""Offline tests; never invoke ipfw or networking."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('sqm',Path(__file__).resolve().parents[1] / 'adaptive_sqm.py')
sqm=importlib.util.module_from_spec(spec); spec.loader.exec_module(sqm)

class Sim:
    def __init__(self,rates=(200.,41.), floors=(100.,15.)):
        self.ctl=sqm.Controller(floors,(None,None)); self.rates=rates; self.t=0
        self.actions=[]; self.results=[]; self.feedback=[]
    def sample(self,traffic,raw,filtered=None,ready=True):
        self.t+=1
        d=self.ctl.step(self.t,self.rates,traffic,raw if filtered is None else filtered,ready,raw)
        if self.ctl.last_result: self.results.append(self.ctl.last_result)
        if self.ctl.feedback_result: self.feedback.append(self.ctl.feedback_result)
        if d:
            self.actions.append(d); self.ctl.applied(self.t,self.rates,d)
            r=list(self.rates);r[d[0]]=d[1];self.rates=tuple(r)
        return d

class Tests(unittest.TestCase):
    def test_retry_backoff_is_bounded_after_years_and_resets_on_gain(self):
        ctl=sqm.Controller((40.,8.),(None,None))
        delays=[]
        for i in range(100):
            now=5.*365*86400+i*1800.
            ctl.probe=dict(i=0,old=200.,new=205.,before=195.,samples=[195.])
            ctl.finish_probe(now,'no_confirmed_gain',300)
            delays.append(ctl.blocked_until[0]-now)
        self.assertEqual(delays[:5],[300.,600.,1200.,1800.,1800.])
        self.assertTrue(all(v==1800. for v in delays[3:]))
        ctl.probe=dict(i=0,old=200.,new=205.,before=195.,samples=[205.])
        ctl.finish_probe(now,'gain_observed',20,False)
        self.assertEqual(ctl.retry_delay[0],300)
        self.assertEqual(ctl.retry_delay[1],300)

    def test_observable_steps_round_inward_at_gigabit_boundary(self):
        from sqm_controller import observable_step
        for old,new,increasing,expected in (
                (999900,1004500,True,1004000),
                (1500000,1500500,True,1500000),
                (1500000,1455500,False,1456000),
                (1000000,999900,False,999900),
                (999900,999950,True,999950)):
            self.assertEqual(observable_step(old,new,increasing),expected)

    def test_high_rate_writer_refuses_unobservable_fraction_before_native_io(self):
        expected=((10000,10001),(1500.,41.),('a','b'))
        with patch.object(sqm,'snapshot') as snapshot,patch.object(sqm,'run') as run:
            for rate in (1000.001,1500.5,2000.001):
                with self.assertRaises(ValueError):
                    sqm.write_rate(expected,0,rate)
            snapshot.assert_not_called()
            run.assert_not_called()

    def test_high_rate_writer_preserves_integer_mbps(self):
        expected=((10000,10001),(1500.,41.),('a','b'))
        after=(expected[0],(1505.,41.),expected[2])
        with patch.object(sqm,'snapshot',side_effect=[expected,after]),patch.object(sqm,'run') as run:
            self.assertEqual(sqm.write_rate(expected,0,1505.),after)
            run.assert_called_once_with('/sbin/ipfw','pipe','10000','config','bw','1505000Kbit/s')

    def test_rtt_window_metrics_matches_original_on_irregular_timestamps(self):
        import math
        from collections import deque
        from random import Random
        from sqm_controller import rtt_window_metrics
        rng=Random(61215)
        rows=deque(maxlen=1800)
        now=0.
        for i in range(2000):
            now+=rng.choice((.5,1.,1.5,2.5,12.))
            raw=rng.choice((0.,10.,29.9,30.,30.1,80.))
            rows.append((now,(1.,2.),raw,raw))
            while rows and now-rows[0][0]>120:
                rows.popleft()
            expected={}
            for seconds in (10,30,120):
                values=sorted(x[2] for x in rows if now-x[0]<=seconds)
                expected.update({f'rtt_p90_{seconds}s':round(values[math.ceil(.9*len(values))-1],2),
                                 f'spikes_{seconds}s':sum(v>=30 for v in values),
                                 f'samples_{seconds}s':len(values)})
            self.assertEqual(rtt_window_metrics(rows,now,30),expected)

    def test_single_spike_no_cut(self):
        s=Sim()
        for raw in [10,10,200,10,10,10]: s.sample((0,40),raw)
        self.assertFalse(any('decrease' in d[2] for d in s.actions))
    def test_fast_upload(self):
        s=Sim()
        for raw in [10,65,75]: s.sample((1,40),raw,ready=False)
        self.assertEqual(s.actions[-1],(1,34.9,'decrease_up_severe'))
    def test_fast_download(self):
        s=Sim()
        for raw in [10,65,75]: s.sample((188,6),raw)
        self.assertEqual(s.actions[-1],(0,180.,'decrease_down_severe'))
    def test_sustained(self):
        s=Sim()
        for raw in [31,32,34]: s.sample((0,40),raw)
        self.assertEqual(s.actions[-1],(1,38.9,'decrease_up_sustained'))
    def test_repeated_spikes(self):
        s=Sim()
        for raw in [55,10,10,10,56,10,10,10,57]: s.sample((0,40),raw,filtered=10)
        self.assertEqual(s.actions[-1][2],'decrease_up_repeated_spikes')
    def test_chronic(self):
        s=Sim()
        for raw in [35,10,10]*5+[35]: s.sample((0,40),raw,filtered=10)
        self.assertTrue(any(d[2]=='decrease_up_chronic' for d in s.actions))
    def test_idle_spikes(self):
        s=Sim()
        for _ in range(15): s.sample((.1,.1),100)
        self.assertEqual(s.actions,[])
    def test_both_directions_ambiguous(self):
        s=Sim()
        for _ in range(4): s.sample((190,40),65)
        self.assertEqual(s.actions,[]); self.assertEqual(s.ctl.reason,'congestion_direction_ambiguous')
    def test_dominant_upload(self):
        s=Sim()
        for _ in range(3): s.sample((65,40),65)
        self.assertEqual(s.actions[0][0],1)
    def test_capacity_drop_below_limit(self):
        s=Sim((300.,100.))
        for _ in range(3): s.sample((1,32),65)
        self.assertEqual(s.actions[0],(1,85.,'decrease_up_severe'))
    def test_4_of_5_and_gain_hold(self):
        s=Sim()
        for t in [39.8,39.8,32,39.8,39.8]: s.sample((1,t),10)
        self.assertEqual(s.actions[-1],(1,41.5,'increase_up'))
        for _ in range(4): s.sample((1,40.4),10)
        self.assertEqual(s.results[-1]['outcome'],'gain_observed')
        for _ in range(30): s.sample((0,0),0)
        self.assertEqual(s.rates,(200.,41.5))
    def test_no_gain_and_other_direction_free(self):
        s=Sim()
        for _ in range(5): s.sample((188.8,6),12)
        for _ in range(8): s.sample((188.8,6),12)
        self.assertEqual(s.rates,(200.,41.)); self.assertEqual(s.results[-1]['outcome'],'no_confirmed_gain')
        for _ in range(5): s.sample((1,39.8),12)
        self.assertEqual(s.actions[-1][2],'increase_up')
    def test_congestion_preempts_probe(self):
        s=Sim()
        for _ in range(5): s.sample((188.8,6),12)
        for _ in range(4): s.sample((1,40),80)
        self.assertTrue(any(d[2]=='rollback_probe_congestion' for d in s.actions))
        self.assertTrue(any(d[2]=='decrease_up_severe' for d in s.actions))
    def test_floor(self):
        s=Sim((100.,15.))
        for _ in range(5): s.sample((1,15),100)
        self.assertEqual(s.actions,[])
    def test_feedback_limits_futile_cuts(self):
        s=Sim()
        for _ in range(25): s.sample((1,min(39.,s.rates[1])),70)
        self.assertEqual(len([d for d in s.actions if d[2].startswith('decrease')]),2)
        self.assertEqual(s.feedback[-1]['outcome'],'no_clear_delay_gain')
    def test_feedback_improvement(self):
        s=Sim()
        for _ in range(3): s.sample((1,40),70)
        for _ in range(7): s.sample((1,34),8)
        self.assertEqual(s.feedback[-1]['outcome'],'delay_improved')
    def test_no_increase_before_baseline(self):
        s=Sim()
        for _ in range(12): s.sample((188,6),10,ready=False)
        self.assertEqual(s.actions,[])
    def test_increase_requires_five_fresh_qualified_samples(self):
        for fault in ('baseline','quality','filtered_missing','filtered_high','raw_missing','gap','clock'):
            with self.subTest(fault=fault):
                ctl=sqm.Controller((40.,8.),(300.,60.))
                rates=(200.,41.)
                ctl.learned_hint[0]=220.
                def step(at,ready=True,quality=True,delay=1.,raw=1.):
                    return ctl.step(at,rates,(195.,1.),delay,ready,raw,quality)
                for t in range(1,5):
                    self.assertIsNone(step(t))
                if fault=='gap':
                    t=8
                    self.assertIsNone(step(t))
                    qualified=1
                elif fault=='clock':
                    t=4
                    self.assertIsNone(step(t))
                    qualified=1
                else:
                    t=5
                    options={'baseline':dict(ready=False),'quality':dict(quality=False),
                        'filtered_missing':dict(delay=None),'filtered_high':dict(delay=35.),
                        'raw_missing':dict(delay=None,raw=None)}
                    self.assertIsNone(step(t,**options[fault]))
                    qualified=0
                self.assertEqual(ctl.increase_ready_samples,qualified)
                for _ in range(4-qualified):
                    t+=1
                    self.assertIsNone(step(t))
                self.assertEqual(step(t+1),(0,205.,'increase_down'))
                ctl.applied(t+1,rates,(0,205.,'increase_down'))
                self.assertEqual(ctl.increase_ready_samples,0)
                ctl.reset()
                self.assertEqual(ctl.increase_ready_samples,0)

    def test_fast_sampling_does_not_replace_minimum_evidence_duration(self):
        ctl=sqm.Controller((40.,8.),(300.,60.))
        for t in range(1,13):
            self.assertIsNone(ctl.step(t*.25,(200.,41.),(195.,1.),1.))
        decision=ctl.step(3.25,(200.,41.),(195.,1.),1.)
        self.assertEqual(decision,(0,205.,'increase_down'))
        ctl.applied(3.25,(200.,41.),decision)
        self.assertEqual(ctl.probe['before'],195.)
        ctl.reset()
        # At 2 Hz the greedy 0.75-second spacing picks 1-second anchors.
        for tick in range(1,9):
            self.assertIsNone(ctl.step(tick*.5,(200.,41.),(195.,1.),1.))
        self.assertEqual(ctl.step(4.5,(200.,41.),(195.,1.),1.),(0,205.,'increase_down'))
        ctl.reset()
        for t in (1.,1.75,2.5,3.25):
            self.assertIsNone(ctl.step(t,(200.,41.),(195.,1.),1.))
        self.assertEqual(ctl.step(4.,(200.,41.),(195.,1.),1.),(0,205.,'increase_down'))

    def test_fast_window_cannot_hide_intervening_bad_quality_or_demand(self):
        for fault in ('quality','filtered','demand'):
            ctl=sqm.Controller((40.,8.),(300.,60.))
            for tick in range(1,14):
                # Anchors for the final tick are 1,4,7,10,13.
                bad=tick in (2,5,8,11)
                traffic=(1.,1.) if fault=='demand' and bad else (195.,1.)
                delay=35. if fault=='filtered' and bad else 1.
                self.assertIsNone(ctl.step(tick*.25,(200.,41.),traffic,delay,
                    raw=1.,probe_quality_ok=not(fault=='quality' and bad)))
            for tick in range(14,26):
                decision=ctl.step(tick*.25,(200.,41.),(195.,1.),1.)
                if decision is not None:
                    break
            self.assertEqual(decision,(0,205.,'increase_down'))

    def test_increase_baseline_excludes_opposite_direction_load(self):
        ctl=sqm.Controller((40.,8.),(300.,60.))
        rates=(200.,41.)
        rows=((190.,1.),(191.,1.),(200.,40.),(195.,1.),(196.,1.))
        for t,traffic in enumerate(rows,1):
            decision=ctl.step(t,rates,traffic,1.)
        self.assertEqual(decision,(0,205.,'increase_down'))
        ctl.applied(5,rates,decision)
        self.assertEqual(ctl.probe['before'],193.)

    def test_bad_quality_feedback_cannot_claim_improved_delay(self):
        for fault in ('quality','baseline','gap','missing'):
            with self.subTest(fault=fault):
                ctl=sqm.Controller((40.,8.),(300.,60.))
                rates=(200.,41.)
                ctl.step(1.,rates,(1.,40.),80.)
                d=ctl.step(2.,rates,(1.,40.),80.)
                self.assertEqual(d,(1,34.9,'decrease_up_severe'))
                ctl.applied(2.,rates,d)
                rates=(200.,34.9)
                for t in (3.,4.,5.):
                    ctl.step(t,rates,(1.,34.),5.)
                self.assertEqual(len(ctl.feedback['delays']),3)
                if fault=='missing':
                    ctl.step(6.,rates,(1.,34.),None)
                elif fault=='gap':
                    ctl.step(8.,rates,(1.,34.),5.)
                else:
                    ctl.step(6.,rates,(1.,34.),5.,fault!='baseline',
                             probe_quality_ok=fault!='quality')
                ctl.step(8. if fault!='gap' else 9.,rates,(1.,34.),5.)
                if fault=='gap':
                    # The deadline was already reached at the gap sample.
                    self.assertIsNone(ctl.feedback)
                else:
                    self.assertEqual(ctl.feedback_result['outcome'],'inconclusive')
                self.assertEqual(ctl.no_response[1],0)

    def test_filtered_latency_history_slows_next_step_even_after_latest_recovery(self):
        for caution,expected in ((False,205.),(True,202.)):
            ctl=sqm.Controller((40.,8.),(300.,60.))
            ctl.learned_hint[0]=220.
            for t in range(1,6):
                decision=ctl.step(t,(200.,41.),(195.,1.),
                                  25. if caution and t==2 else 1.,raw=1.)
            self.assertEqual(decision,(0,expected,'increase_down'))

    def test_local_proposals_never_exceed_broker_integer_envelope(self):
        from sqm_controller import observable_rate_kbit
        # Both directions, slow DSL through high rates, and awkward rounding.
        for old in (1,2,7,33,99,101,999,1001,9999,10001,155000,
                    155001,999900,1000000,1500000,1999000,2000000):
            for i in (0,1):
                for increasing in (False,True):
                    with self.subTest(old=old,direction=i,increasing=increasing):
                        pair=[41000,41000]
                        pair[i]=old
                        rates=tuple(v/1000 for v in pair)
                        traffic=[0.,0.]
                        traffic[i]=rates[i]*.98
                        ctl=sqm.Controller((.001,.001),(2000.,2000.))
                        decision=None
                        for t in range(1,6):
                            decision=ctl.step(t,rates,tuple(traffic),1. if increasing else 90.)
                            if decision is not None:
                                break
                        if decision is None:
                            continue
                        j,new,reason=decision
                        self.assertEqual(j,i)
                        rate=round(new*1000)
                        self.assertTrue(observable_rate_kbit(rate))
                        self.assertTrue(1<=rate<=2000000)
                        if increasing:
                            self.assertGreater(rate,old)
                            self.assertLessEqual(rate-old,min(5000,max(1,old*3//100)))
                        else:
                            self.assertLess(rate,old)
                            self.assertLessEqual(old-rate,max(1,old*15//100))
        ctl=sqm.Controller((40.,8.),(300.,60.))
        for t in range(1,6):
            proposal=ctl.step(t,(155.,41.),(154.,1.),1.)
        self.assertEqual(proposal,(0,159.65,'increase_down'))

    def test_external_write_refused(self):
        expected=((10000,10001),(200.,41.),('a','b'))
        with patch.object(sqm,'snapshot',return_value=((10000,10001),(200.,42.),('a','b'))),patch.object(sqm,'run') as run:
            with self.assertRaises(ValueError): sqm.write_rate(expected,1,41.5)
            run.assert_not_called()
    def test_verified_write(self):
        expected=((10000,10001),(200.,41.),('a','b')); after=(expected[0],(200.,41.4),expected[2])
        with patch.object(sqm,'snapshot',side_effect=[expected,after]),patch.object(sqm,'run') as run:
            self.assertEqual(sqm.write_rate(expected,1,41.4),after)
            run.assert_called_once_with('/sbin/ipfw','pipe','10001','config','bw','41400Kbit/s')

class AutoMinimumTests(unittest.TestCase):
    def test_auto_and_fixed_floors(self):
        self.assertEqual(sqm.resolve_floors((None,None),(200.,41.)),(40.,8.2))
        self.assertEqual(sqm.resolve_floors((None,2.),(5.,10.)),(1.,2.))
        self.assertEqual(sqm.resolve_floors((None,None),(.1,.01)),(.02,.002))

    def test_minimum_parser(self):
        self.assertIsNone(sqm.parse_floor('auto'))
        self.assertEqual(sqm.parse_floor('0.125'),.125)
        for value in ['0','nan','-1','0.0001','bogus']:
            with self.assertRaises(sqm.argparse.ArgumentTypeError): sqm.parse_floor(value)

    def test_slow_link_can_increase_and_confirm(self):
        s=Sim((5.,.5),(1.,.1))
        for _ in range(5): s.sample((.01,.49),10)
        self.assertEqual(s.actions[-1],(1,.515,'increase_up'))
        for _ in range(4): s.sample((.01,.51),10)
        self.assertEqual(s.results[-1]['outcome'],'gain_observed')

    def test_slow_link_can_reduce(self):
        s=Sim((5.,.5),(1.,.1))
        for _ in range(3): s.sample((.01,.49),70)
        self.assertEqual(s.actions[-1],(1,.425,'decrease_up_severe'))

    def test_auto_floor_not_triggered_by_idle(self):
        s=Sim((200.,41.),sqm.resolve_floors((None,None),(200.,41.)))
        for _ in range(20): s.sample((.1,.1),100)
        self.assertFalse(s.actions)

    def test_kbit_resolution(self):
        self.assertFalse(sqm.same_rates((.1,),(.101,)))
        self.assertTrue(sqm.same_rates((.1,),(.10000001,)))




class LearnedCooldownTests(unittest.TestCase):
    def test_hint_only_shortens_successful_gain_below_target(self):
        for hint,expected in ((None,20),(205.,20),(210.,5)):
            s=Sim()
            s.ctl.learned_hint[0]=hint
            for _ in range(5): s.sample((195.,1.),10)
            self.assertEqual(s.actions[-1],(0,205.,'increase_down'))
            for _ in range(4): s.sample((205.,1.),10)
            self.assertEqual(s.results[-1]['outcome'],'gain_observed')
            self.assertEqual(s.results[-1]['retry_seconds'],expected)

    def test_hint_cannot_override_calibration_demand_or_failed_probe(self):
        s=Sim()
        s.ctl.learned_hint[0]=220.
        for _ in range(10): s.sample((195.,1.),10,ready=False)
        self.assertEqual(s.actions,[])
        for _ in range(10): s.sample((.1,.1),10)
        self.assertEqual(s.actions,[])
        for _ in range(5): s.sample((195.,1.),10)
        for _ in range(8): s.sample((195.,1.),10)
        self.assertEqual(s.rates,(200.,41.))
        self.assertEqual(s.results[-1]['outcome'],'no_confirmed_gain')
        self.assertEqual(s.results[-1]['retry_seconds'],300)
        self.assertIsNone(s.ctl.learned_hint[0])


    def test_warm_upload_uses_existing_three_percent_envelope_and_exact_target(self):
        for hint,expected in ((None,41.5),(45.,42.2),(41.75,41.75),(41.001,41.001)):
            s=Sim()
            s.ctl.learned_hint[1]=hint
            for _ in range(5): s.sample((1.,40.),10)
            self.assertEqual(s.actions[-1],(1,expected,'increase_up'))
            self.assertLessEqual(round(expected*1000)-41000,1230)
            if hint is not None:
                self.assertLessEqual(expected,hint)

    def test_warm_download_does_not_overshoot_confirmed_target(self):
        s=Sim()
        s.ctl.learned_hint[0]=202.347
        for _ in range(5): s.sample((195.,1.),10)
        self.assertEqual(s.actions[-1],(0,202.347,'increase_down'))

    def test_warm_upload_requires_clean_measurement_and_honors_cap_and_scale(self):
        for raw,filtered,hint,cap,scale,expected in (
                (25.,25.,45.,None,1.,41.4),
                (10.,25.,45.,None,1.,41.4),
                (10.,10.,45.,41.6,1.,41.5),
                (10.,10.,45.,None,.5,41.6)):
            s=Sim()
            s.ctl.caps=(None,cap)
            s.ctl.learned_hint[1]=hint
            s.ctl.increase_scale[1]=scale
            for _ in range(5): s.sample((1.,40.),raw,filtered=filtered)
            self.assertEqual(s.actions[-1],(1,expected,'increase_up'))

    def test_warm_hint_never_bypasses_current_demand_or_failed_gain(self):
        s=Sim()
        s.ctl.learned_hint[1]=45.
        for _ in range(10): s.sample((1.,40.),10,ready=False)
        for _ in range(10): s.sample((195.,40.),10)
        self.assertEqual(s.actions,[])
        for _ in range(5): s.sample((1.,40.),10)
        self.assertEqual(s.actions[-1],(1,42.2,'increase_up'))
        for _ in range(8): s.sample((1.,40.),10)
        self.assertEqual(s.rates,(200.,41.))
        self.assertEqual(s.results[-1]['outcome'],'no_confirmed_gain')
        self.assertIsNone(s.ctl.learned_hint[1])

    def test_clean_trusted_rollback_defers_hint_revocation_only_with_ceiling(self):
        for ceiling,raw,traffic,expected in (
                (True,2.,(.1,.1),220.),
                (False,2.,(.1,.1),None),
                (True,31.,(.1,.1),None),
                (True,2.,(150.,.1),None),
                (True,2.,(.1,30.),None)):
            with self.subTest(ceiling=ceiling,raw=raw,traffic=traffic):
                ctl=sqm.Controller((40.,8.),(None,None))
                ctl.learned_hint[0]=220.
                ctl.probe=dict(i=0,old=200.,new=205.,before=195.,samples=[200.])
                decision=ctl.step(10.,(205.,41.),traffic,2.,raw=raw,
                                  trusted_gain='rollback',trusted_hint_ceiling=ceiling)
                self.assertEqual(decision,(0,200.,'rollback_probe_trusted_evidence_lost'))
                self.assertEqual(ctl.learned_hint[0],expected)
                self.assertEqual(ctl.blocked_until[0],40.)
                self.assertEqual(ctl.increase_scale[0],.5)
                self.assertIsNone(ctl.probe)

if __name__=='__main__': unittest.main(verbosity=2)

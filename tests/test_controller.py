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

if __name__=='__main__': unittest.main(verbosity=2)

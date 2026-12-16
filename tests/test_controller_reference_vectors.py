"""Portable reference format, invariants and deterministic replay."""
from pathlib import Path
import hashlib
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import controller_reference_vectors as vectors


class ReferenceVectorTests(unittest.TestCase):
    def test_reference_is_deterministic_and_source_pinned(self):
        a=vectors.encode()
        self.assertEqual(a,vectors.encode())
        self.assertLess(len(a),128*1024)
        row=json.loads(a)
        self.assertEqual(row['schema'],1)
        self.assertFalse(row['production_authorization'])
        self.assertEqual(row['controller_sha256'],
            hashlib.sha256((vectors.ROOT/'sqm_controller.py').read_bytes()).hexdigest())
        self.assertEqual(len(row['cases']),20)
        self.assertEqual(len({case['name'] for case in row['cases']}),20)

    def test_virtual_rate_chain_and_expected_behavior(self):
        cases={c['name']:c for c in vectors.corpus()['cases']}
        counts={}
        for name,c in cases.items():
            previous=c['initial_rates_kbit']
            previous_at=0
            decisions=[]
            for row in c['steps']:
                inputs,expected=row['input'],row['expected']
                self.assertEqual(inputs['rates_kbit'],previous)
                self.assertGreater(inputs['at_ms'],previous_at)
                previous_at=inputs['at_ms']
                next_rates=previous[:]
                p=expected['proposal']
                if p is not None:
                    i,rate=p['direction'],p['rate_kbit']
                    self.assertIs(type(rate),int)
                    self.assertTrue(c['floors_kbit'][i]<=rate<=c['caps_kbit'][i])
                    self.assertNotEqual(rate,previous[i])
                    if p['reason'].startswith('increase_'):
                        self.assertTrue(0<rate-previous[i]<=min(5000,max(1,previous[i]*3//100)))
                    elif p['reason'].startswith('decrease_'):
                        self.assertTrue(0<previous[i]-rate<=max(1,previous[i]*15//100))
                    if rate>=1000000:
                        self.assertEqual(rate%1000,0)
                    next_rates[i]=rate
                    decisions.append(p)
                self.assertEqual(expected['next_rates_kbit'],next_rates)
                previous=next_rates
            counts[name]=decisions
        for name in ('idle','missing_rtt','mixed_congestion','short_spike'):
            self.assertEqual(counts[name],[])
        for name in ('upload_congestion','download_congestion','upward_probe','slow_link','gigabit_link'):
            self.assertTrue(counts[name],name)
        self.assertTrue(counts['upload_congestion'][0]['reason'].startswith('decrease_up_'))
        self.assertTrue(counts['download_congestion'][0]['reason'].startswith('decrease_down_'))
        self.assertTrue(counts['upward_probe'][0]['reason'].startswith('increase_down'))
        for name,at in (('quality_recovery',10000),('baseline_recovery',13000),('filtered_spike_recovery',10000)):
            first=next(row for row in cases[name]['steps'] if row['expected']['proposal'] is not None)
            self.assertEqual(first['input']['at_ms'],at)
        self.assertTrue(any(p['reason'].startswith('rollback_probe_') for p in counts['load_disappears']))
        self.assertTrue(counts['capacity_cliff'][0]['reason'].startswith('decrease_down'))
        first_fast=next(row for row in cases['fast_samples']['steps'] if row['expected']['proposal'] is not None)
        self.assertEqual(first_fast['input']['at_ms'],3250)
        self.assertEqual(counts['exact_integer_step'][0]['rate_kbit'],159650)
        self.assertEqual(counts['filtered_caution'][0]['rate_kbit'],202000)

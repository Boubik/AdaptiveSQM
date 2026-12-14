"""Acceptance runner orchestration; no subprocess or native calls in tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_rc5_acceptance as gate


class AcceptanceTests(unittest.TestCase):
    def test_default_plan_never_installs_or_provisions(self):
        rows=list(gate.commands('nobody',False))
        by_name={row[0]:row[1] for row in rows}
        self.assertEqual(by_name['installation_plan'],('/bin/sh','install.sh','--check'))
        self.assertIn('--projection-only',by_name['measurement_profile'])
        self.assertNotIn('--projection-only',dict((r[0],r[1]) for r in
                         gate.commands('nobody',True))['measurement_profile'])
        self.assertEqual(len(rows),len(by_name))
        for _,argv,_,timeout in rows:
            self.assertLessEqual(timeout,90)
            self.assertNotIn('--provision-identity',argv)

    def test_success_never_authorizes_production(self):
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'run_one',return_value={'ok':True}):
            result=gate.collect('nobody')
        self.assertTrue(result['ok'])
        self.assertFalse(result['production_authorization'])
        self.assertTrue(result['integrity']['unchanged'])

    def test_first_failure_stops_fixtures_but_checks_health_and_integrity(self):
        with patch.object(gate.native_integrity,'collect',return_value={}) as capture, \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':[]}), \
                patch.object(gate,'run_one',side_effect=[{'ok':True},{'ok':False},
                                                       {'ok':True}]) as run:
            result=gate.collect('nobody')
        self.assertFalse(result['ok'])
        self.assertEqual(run.call_count,3)
        self.assertEqual(capture.call_count,2)
        self.assertTrue(result['checks']['health_after']['ok'])

    def test_integrity_drift_invalidates_success(self):
        with patch.object(gate.native_integrity,'collect',return_value={}), \
                patch.object(gate.native_integrity,'compare',return_value={
                    'added':[],'removed':[],'changed':['config/full']}), \
                patch.object(gate,'run_one',return_value={'ok':True}):
            result=gate.collect('nobody')
        self.assertFalse(result['ok'])
        self.assertFalse(result['integrity']['unchanged'])

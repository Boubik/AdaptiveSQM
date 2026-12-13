import unittest
import adaptive_sqm as sqm
import overview


class RegulationEvidenceTests(unittest.TestCase):
    def test_empty_session_and_independent_directions(self):
        e=sqm.RegulationEvidence()
        self.assertIsNone(e.summary(10)['last_write_age_seconds'])
        self.assertEqual(e.summary(10)['writes']['increase'],[0,0])
        e.written(10,(0,100.,'increase_down'))
        e.written(11,(1,15.,'decrease_up_severe'))
        e.written(12,(0,95.,'rollback_probe_load_ended'))
        s=e.summary(15)
        self.assertEqual(s['writes'],dict(increase=[1,0],decrease=[0,1],rollback=[1,0]))
        self.assertEqual(s['last_write_age_seconds'],3.)
        s['writes']['increase'][0]=99
        self.assertEqual(e.summary(15)['writes']['increase'],[1,0])

    def test_outcome_not_counted_as_write(self):
        e=sqm.RegulationEvidence()
        e.outcome(dict(direction='up',outcome='gain_observed'))
        e.outcome(dict(direction='down',outcome='delay_improved'),feedback=True)
        e.outcome(dict(direction='up',outcome='load_ended'))
        e.outcome(dict(direction='down',outcome='inconclusive'),feedback=True)
        s=e.summary(10)
        self.assertEqual(s['probes']['gain_observed'],[0,1])
        self.assertEqual(s['probes']['load_ended'],[0,1])
        self.assertEqual(s['feedback']['delay_improved'],[1,0])
        self.assertEqual(s['feedback']['inconclusive'],[1,0])
        self.assertEqual(sum(sum(v) for v in s['writes'].values()),0)
        self.assertIsNone(s['last_write_age_seconds'])

    def test_unknown_kind_and_direction_ignored(self):
        e=sqm.RegulationEvidence()
        e.outcome(dict(direction='private',outcome='gain_observed'))
        e.outcome(dict(direction='down',outcome='private'))
        e.written(10,(0,100.,'unknown'))
        s=e.summary(11)
        self.assertEqual(sum(sum(v) for v in s['probes'].values()),0)
        self.assertEqual(sum(sum(v) for v in s['writes'].values()),0)

    def test_projection_whitelist(self):
        import json
        e=sqm.RegulationEvidence()
        e.written(10,(0,100.,'increase_down'))
        s=e.summary(12)
        s['writes']['private']=[10,20]
        s['secret']='private'
        projected=overview.project(dict(regulation_stats=s))['regulation_stats']
        self.assertEqual(projected['writes']['increase'],[1,0])
        self.assertNotIn('private',json.dumps(projected))
        self.assertIsNone(overview.project({})['regulation_stats'])

if __name__=='__main__': unittest.main()

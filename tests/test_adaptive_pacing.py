import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import adaptive_sqm as sqm
import supervise
import overview
import diagnostics

class AdaptivePacingTests(unittest.TestCase):
    def setUp(self):
        self.ctl=sqm.Controller((40.,8.),(None,None))

    def finish(self,outcome,i=0):
        self.ctl.probe=dict(i=i,old=200.,new=205.,before=190.,samples=[194.])
        self.ctl.finish_probe(10,outcome,30,rollback=outcome!='gain_observed')

    def test_direction_independent_scale_and_floor(self):
        for _ in range(5): self.finish('congestion')
        self.assertEqual(self.ctl.increase_scale,[.25,1.])
        self.finish('no_confirmed_gain',1)
        self.assertEqual(self.ctl.increase_scale,[.25,.5])

    def test_success_recovers_gradually_and_neutral_outcome_does_not_penalize(self):
        self.finish('unstable_probe_replies')
        self.finish('load_ended')
        self.assertEqual(self.ctl.increase_scale,[.5,1.])
        self.finish('gain_observed')
        self.assertEqual(self.ctl.increase_scale,[.75,1.])
        for _ in range(3): self.finish('gain_observed')
        self.assertEqual(self.ctl.increase_scale,[1.,1.])

    def test_scale_changes_next_step_without_bypassing_gate(self):
        self.ctl.increase_scale[0]=.25
        for now in range(1,6):
            d=self.ctl.step(now,(200.,40.),(190.,1.),5.,probe_quality_ok=False)
            self.assertIsNone(d)
        for now in range(6,10):
            self.assertIsNone(self.ctl.step(now,(200.,40.),(190.,1.),5.))
        d=self.ctl.step(10,(200.,40.),(190.,1.),5.)
        self.assertEqual(d,(0,201.2,'increase_down'))
        self.ctl.reset()
        self.assertEqual(self.ctl.increase_scale,[1.,1.])

    def test_minimum_and_maximum_caps_still_apply(self):
        c=sqm.Controller((.02,.002),(.101,.011))
        c.increase_scale=[.25,.25]
        for now in range(1,6):
            d=c.step(now,(.1,.01),(.095,0.),1.)
        self.assertEqual(d,(0,.101,'increase_down'))


class EpisodeTests(unittest.TestCase):
    def test_duration_and_repeated_missing_observations(self):
        e=sqm.QuorumEpisodes()
        e.missing(10)
        e.missing(12)
        self.assertEqual(e.summary(15)['ongoing_seconds'],5.)
        e.recovered(16)
        e.recovered(20)
        e.missing(30)
        e.recovered(32)
        self.assertEqual(e.summary(40),dict(completed=2,completed_seconds=8.,
            last_seconds=2.,longest_seconds=6.,ongoing_seconds=None))

    def test_unknown_is_not_zero_duration(self):
        e=sqm.QuorumEpisodes()
        self.assertIsNone(e.summary(0)['last_seconds'])
        self.assertIsNone(e.summary(0)['ongoing_seconds'])

    def test_wait_progress_called_during_readiness(self):
        args=argparse.Namespace(startup_timeout=120)
        calls=[]
        with patch.object(sqm,'route_identity',return_value='same'),patch.object(sqm,'ping',return_value=8),patch.object(supervise.time,'sleep'):
            self.assertTrue(supervise.wait_online(args,lambda:False,lambda:calls.append(1)))
        self.assertEqual(len(calls),2)

    def test_fresh_waiting_status_without_worker_and_no_private_fields(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'status.json'
            e=sqm.QuorumEpisodes()
            e.missing(5)
            sqm.atomic_json(p,dict(version=sqm.VERSION,phase='waiting_wan',updated_at=100,
                supervisor_pid=123,probe_targets=['private'],reconnect_wait=e.summary(10)))
            with patch.object(overview.os,'kill') as kill:
                s=overview.supervisor_status(d,now=110)
                kill.assert_called_once_with(123,0)
                self.assertEqual(s['phase'],'waiting_wan')
                self.assertEqual(s['reconnect_wait']['ongoing_seconds'],5.)
                self.assertNotIn('private',json.dumps(s))
                self.assertNotIn('supervisor_pid',s)
                self.assertIsNone(overview.supervisor_status(d,now=131))
            with patch.object(overview.os,'kill',side_effect=ProcessLookupError):
                self.assertIsNone(overview.supervisor_status(d,now=110))

    def test_missing_shaped_interface_wait_reason_is_public_but_arbitrary_reason_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'status.json'
            for reason,expected in (('wan_interface_missing','wan_interface_missing'),
                                    ('private interface detail',None)):
                sqm.atomic_json(p,dict(version=sqm.VERSION,phase='waiting_wan',
                    updated_at=100,supervisor_pid=123,wait_reason=reason))
                with patch.object(overview.os,'kill'):
                    self.assertEqual(overview.supervisor_status(d,now=110)['wait_reason'],expected)

    def test_unsafe_status_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'status.json'
            other=Path(d)/'other'
            other.write_text('{}')
            p.symlink_to(other)
            self.assertIsNone(overview.supervisor_status(d,now=110))

    def test_episode_projection_and_duration_event(self):
        s=overview.project({'quorum_episodes':{'completed':2,'last_seconds':3,'secret':'private'}})
        self.assertEqual(s['quorum_episodes']['completed'],2)
        self.assertNotIn('secret',s['quorum_episodes'])
        row=diagnostics.project_event(dict(ts='2026-12-13T10:00:00+00:00',
            event='wan_readiness_restored',duration_seconds=15.))
        self.assertEqual(row['duration_seconds'],15.)

if __name__=='__main__': unittest.main()

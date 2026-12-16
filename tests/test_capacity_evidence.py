import unittest
from unittest.mock import patch
import adaptive_sqm as sqm
import overview
import diagnostics

RATES=(200.,40.)

class CapacityEvidenceTests(unittest.TestCase):
    def test_idle_never_becomes_capacity(self):
        c=sqm.CapacityEvidence()
        for t in range(1,21): c.observe(t,RATES,(1.,.1),True)
        self.assertEqual(c.summary(20)['sustained_latest_mbps'],[None,None])
        self.assertEqual(c.summary(20)['sustained_windows_15m'],[0,0])

    def test_median_rejects_single_peak_and_tracks_age(self):
        c=sqm.CapacityEvidence()
        for t,v in enumerate((185.,190.,500.,188.,189.),1):
            c.observe(t,RATES,(v,1.),True)
        self.assertEqual(c.summary(5)['sustained_latest_mbps'],[189.,None])
        self.assertEqual(c.summary(65)['sustained_age_seconds'],[60.,None])
        self.assertEqual(c.summary(906)['sustained_peak_15m_mbps'],[None,None])

    def test_fast_capacity_samples_need_time_spaced_anchors(self):
        c=sqm.CapacityEvidence()
        for tick in range(1,13):
            c.observe(tick*.25,RATES,(190.,1.),True)
        self.assertEqual(c.summary(3.)['sustained_windows_15m'],[0,0])
        c.observe(3.25,RATES,(190.,1.),True)
        self.assertEqual(c.summary(3.25)['sustained_latest_mbps'],[190.,None])
        self.assertEqual(c.summary(3.25)['sustained_windows_15m'],[1,0])
        for tick in range(14,26):
            c.observe(tick*.25,RATES,(190.,1.),True)
        self.assertEqual(c.summary(6.25)['sustained_windows_15m'],[1,0])
        c.observe(6.5,RATES,(190.,1.),True)
        self.assertEqual(c.summary(6.5)['sustained_windows_15m'],[2,0])

    def test_fast_capacity_burst_is_bounded_and_bad_quality_interrupts_window(self):
        c=sqm.CapacityEvidence()
        for tick in range(1,1001):
            c.observe(tick*.001,RATES,(190.,1.),True)
        self.assertLessEqual(len(c.pending[0]),32)
        self.assertEqual(c.summary(1.)['sustained_windows_15m'],[0,0])
        c.interrupt()
        for tick in range(1,14):
            c.observe(2+tick*.25,RATES,(190.,1.),tick!=11)
        self.assertEqual(c.summary(5.25)['sustained_windows_15m'],[0,0])

    def test_latest_and_peak_separate_after_capacity_change(self):
        c=sqm.CapacityEvidence()
        for t in range(1,6): c.observe(t,RATES,(190.,1.),True)
        for t in range(6,11): c.observe(t,(100.,40.),(94.,1.),True)
        s=c.summary(10)
        self.assertEqual(s['sustained_latest_mbps'],[94.,None])
        self.assertEqual(s['sustained_peak_15m_mbps'],[190.,None])
        self.assertEqual(s['sustained_windows_15m'],[2,0])

    def test_no_window_across_rate_change_gap_or_bad_quality(self):
        for break_kind in ('rate','gap','quality','interrupt'):
            with self.subTest(kind=break_kind):
                c=sqm.CapacityEvidence()
                for t in range(1,5): c.observe(t,RATES,(190.,1.),True)
                if break_kind=='rate': c.observe(5,(205.,40.),(190.,1.),True)
                elif break_kind=='gap': c.observe(10,RATES,(190.,1.),True)
                elif break_kind=='quality': c.observe(5,RATES,(190.,1.),False)
                else:
                    c.interrupt()
                    c.observe(5,RATES,(190.,1.),True)
                self.assertEqual(c.summary(10)['sustained_windows_15m'],[0,0])

    def test_mixed_load_not_isolated_capacity_evidence(self):
        c=sqm.CapacityEvidence()
        for t in range(1,11): c.observe(t,RATES,(190.,39.),True)
        self.assertEqual(c.summary(10)['sustained_windows_15m'],[0,0])

    def test_ineligible_rtt_or_baseline_does_not_record(self):
        for ready,quality,raw in ((False,True,5.),(True,False,5.),(True,True,25.)):
            c=sqm.Controller((40.,8.),RATES)
            for t in range(1,6):
                c.step(t,RATES,(190.,1.),raw,ready,raw,quality)
            self.assertEqual(c.metrics['sustained_windows_15m'],[0,0])

    def test_controller_reset_clears_evidence(self):
        c=sqm.Controller((40.,8.),RATES)
        for t in range(1,6): c.step(t,RATES,(190.,1.),5.)
        self.assertEqual(c.metrics['sustained_latest_mbps'],[190.,None])
        c.reset()
        self.assertEqual(c.capacity_evidence.summary(6)['sustained_latest_mbps'],[None,None])

    def test_overview_projection_is_numeric_only(self):
        s=overview.project({'latency_windows':{'sustained_latest_mbps':[100.,'bad'],
            'sustained_age_seconds':[5.,None]}})
        self.assertEqual(s['sustained_latest_mbps'],[100.,None])
        self.assertEqual(s['sustained_age_seconds'],[5.,None])
        self.assertEqual(overview.project({})['sustained_peak_15m_mbps'],[None,None])


class MixedFeedbackTests(unittest.TestCase):
    def start(self):
        c=sqm.Controller((40.,8.),(None,None))
        # Upload dominates, while download is also carrying substantial traffic.
        for t in (1,2):
            decision=c.step(t,RATES,(90.,39.),70.)
        self.assertEqual(decision[0],1)
        c.applied(2,RATES,decision)
        return c,(200.,decision[1])

    def test_comparable_mixed_load_can_confirm_feedback(self):
        c,rates=self.start()
        for t in range(3,9): c.step(t,rates,(90.,33.),10.)
        self.assertEqual(c.feedback_result['outcome'],'delay_improved')
        self.assertTrue(c.feedback_result['mixed_load'])

    def test_other_direction_drop_is_not_evidence_of_improvement(self):
        c,rates=self.start()
        for t in range(3,9): c.step(t,rates,(1.,33.),10.)
        self.assertEqual(c.feedback_result['outcome'],'inconclusive')
        self.assertEqual(c.feedback_result['valid_samples'],0)
        self.assertGreaterEqual(c.down_until[1],23)

    def test_mixed_event_projection_boolean_only(self):
        row={'event':'decrease_result','ts':'2026-12-13T10:00:00+00:00','mixed_load':True}
        self.assertIs(diagnostics.project_event(row)['mixed_load'],True)
        row['mixed_load']='secret'
        self.assertNotIn('mixed_load',diagnostics.project_event(row))

if __name__=='__main__': unittest.main()

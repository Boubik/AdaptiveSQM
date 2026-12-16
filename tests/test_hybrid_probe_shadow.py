"""No actual probe, packet capture or regulator changes in these tests."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from native_probe_cadence_shadow import workload,fault_matrix,balanced_matrix
from hybrid_probe_shadow import plan,compare,CadenceTracker,PairedChanges


def context(**changes):
    return dict(dict(mode='low_demand',ready=True,pending=False,transition=False,
        strict=False,passive_comparable=True,passive_warning=False,
        passive=dict(recent_samples=3,latest_age_seconds=.1,saturated=False),
        active_age=1.,active_quorum=True),**changes)


class HybridProbeTests(unittest.TestCase):
    def test_strict_paths_never_skip(self):
        for change in (dict(ready=False),dict(pending=True),dict(transition=True),
                       dict(strict=True),dict(active_quorum=False),dict(active_age=None),
                       dict(mode='loaded'),dict(passive_warning=True)):
            with self.subTest(change=change):
                self.assertFalse(plan(**context(**change)).startswith('skip_'))

    def test_idle_and_low_demand_age_bounds(self):
        self.assertEqual(plan(**context()),'skip_low')
        self.assertEqual(plan(**context(active_age=3.)),'low_periodic')
        self.assertEqual(plan(**context(mode='idle',active_age=4.99)),'skip_idle')
        self.assertEqual(plan(**context(mode='idle',active_age=5.)),'idle_periodic')
        self.assertEqual(plan(**context(passive_comparable=False)),'passive_insufficient')
        for passive in (dict(recent_samples=2,latest_age_seconds=.2,saturated=False),
                        dict(recent_samples=3,latest_age_seconds=1.1,saturated=False),
                        dict(recent_samples=0,latest_age_seconds=3.,saturated=False),
                        dict(recent_samples=0,latest_age_seconds=None,saturated=True)):
            self.assertFalse(plan(**context(passive=passive)).startswith('skip_'))

    def test_invalid_inputs_fail_closed(self):
        for change in (dict(active_age=True),dict(active_age=float('nan')),dict(mode=[]),
                       dict(strict=1),dict(passive=dict(recent_samples=3,latest_age_seconds=None,saturated=False)),
                       dict(passive=dict(recent_samples=0,latest_age_seconds=0.,saturated=False)),
                       dict(passive=dict(recent_samples=257,latest_age_seconds=.1,saturated=False))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                plan(**context(**change))

    def test_skipped_reference_failure_is_not_counted_as_fresh_quorum(self):
        def row(at,replies=3,excess=1.):
            fields=context(mode='idle')
            fields.pop('active_age')
            fields.pop('active_quorum')
            return dict(fields,at=at,reference_replies=replies,reference_excess_ms=excess)
        rows=[row(0.),row(1.,0,None),row(2.,3,60.),row(3.),row(4.),
              row(5.,0,None),row(6.,0,None),row(7.),row(8.)]
        result=compare(rows)
        self.assertEqual(result['skipped_reference_quorum_loss'],1)
        self.assertEqual(result['skipped_reference_high_rtt'],1)
        self.assertEqual(result['skipped_reference_unknown_rtt'],1)
        self.assertEqual(result['active_cycles'],4)
        self.assertEqual(result['saved_ping_invocations'],15)
        self.assertEqual(result['reasons']['no_active_quorum'],3)

    def test_episode_detection_and_censored_end(self):
        def row(at,replies):
            fields=context(mode='idle')
            fields.pop('active_age')
            fields.pop('active_quorum')
            return dict(fields,at=at,reference_replies=replies,
                        reference_excess_ms=1. if replies>=2 else None)
        result=compare([row(i,0 if i in (1,3,4,5,9) else 3) for i in range(10)])
        self.assertEqual(result['reference_episodes']['quorum_loss'],dict(
            episodes=3,detected=1,missed_completed=1,incomplete_undetected=1,
            gap_interrupted_undetected=0,max_detection_delay_seconds=2.))
        self.assertEqual(result['max_observed_active_gap_seconds'],5.)

    def test_gap_does_not_invent_episode_recovery(self):
        rows=list(workload(3))
        for i,r in enumerate(rows):
            r.update(ready=True,strict=False,transition=False,at=float(i if i<2 else 10))
        rows[1].update(reference_replies=0,reference_excess_ms=None)
        rows[2].update(reference_replies=0,reference_excess_ms=None)
        result=compare(rows)
        self.assertEqual(result['reference_episodes']['quorum_loss'],dict(
            episodes=2,detected=1,missed_completed=0,incomplete_undetected=0,
            gap_interrupted_undetected=1,max_detection_delay_seconds=0.))

    def test_cadence_comparison_never_extends_research_bounds(self):
        baseline=compare(workload(360),idle_seconds=1,low_seconds=1)
        self.assertEqual(baseline['skipped'],0)
        self.assertEqual(baseline['reference_episodes']['quorum_loss']['missed_completed'],0)
        self.assertEqual(baseline['reference_episodes']['quorum_loss']['max_detection_delay_seconds'],0.)
        relaxed=compare(workload(360),idle_seconds=5,low_seconds=3)
        self.assertGreater(relaxed['saved_ping_invocations'],baseline['saved_ping_invocations'])
        for idle,low in ((6,3),(5,4),(2,3),(True,1),(0,1)):
            with self.subTest(idle=idle,low=low),self.assertRaises(ValueError):
                compare(workload(3),idle_seconds=idle,low_seconds=low)

    def test_gap_forces_new_probe(self):
        rows=list(workload(3))
        for i,r in enumerate(rows):
            r.update(ready=True,strict=False,transition=False,at=float(i if i<2 else 10))
        result=compare(rows)
        self.assertEqual(result['active_cycles'],2)
        self.assertEqual(result['reasons']['strict'],1)

    def test_synthetic_workload_has_visible_tradeoffs(self):
        result=compare(workload(3600))
        self.assertEqual(result['samples'],3600)
        self.assertGreater(result['saved_ping_invocations'],0)
        self.assertGreater(result['skipped_reference_quorum_loss'],0)
        self.assertEqual(result['skipped_reference_high_rtt'],0)
        self.assertEqual(result['active_cycles']+result['skipped'],3600)
        self.assertEqual(result['reference_ping_invocations'],
                         result['shadow_ping_invocations']+result['saved_ping_invocations'])

    def test_tracker_never_accepts_completion_for_skipped_or_old_cycles(self):
        tracker=CadenceTracker()
        fields=context(mode='idle')
        fields.pop('active_age')
        fields.pop('active_quorum')
        self.assertEqual(tracker.begin(0.,**fields),'no_active_quorum')
        with self.assertRaises(ValueError):
            tracker.begin(1.,**fields)
        with self.assertRaises(ValueError):
            tracker.complete(0.,True)
        tracker.complete(0.,3)
        self.assertEqual(tracker.begin(1.,**fields),'skip_idle')
        with self.assertRaises(ValueError):
            tracker.complete(1.,3)
        self.assertEqual(tracker.begin(2.,**fields),'skip_idle')
        self.assertEqual(tracker.begin(5.,**fields),'strict')
        with self.assertRaises(ValueError):
            tracker.complete(0.,3)
        tracker.complete(5.,0)
        self.assertEqual(tracker.begin(6.,**fields),'no_active_quorum')
        tracker.reset()
        with self.assertRaises(ValueError):
            tracker.complete(6.,3)
        with self.assertRaises(ValueError):
            tracker.begin(6.,**fields)
        self.assertEqual(tracker.begin(7.,**fields),'no_active_quorum')

    def test_tracker_fallback_after_stale_passive_and_pending_work(self):
        tracker=CadenceTracker()
        fields=context()
        fields.pop('active_age')
        fields.pop('active_quorum')
        tracker.begin(0.,**fields)
        tracker.complete(0.,3)
        self.assertEqual(tracker.begin(1.,**fields),'skip_low')
        self.assertEqual(tracker.begin(2.,**dict(fields,passive_comparable=False)),
                         'passive_insufficient')
        tracker.complete(2.,2)
        self.assertEqual(tracker.begin(3.,**dict(fields,pending=True)),'strict')
        tracker.complete(3.,3)
        self.assertEqual(tracker.begin(4.,**dict(fields,mode='loaded')),'loaded')


    def test_paired_changes_compare_disjoint_windows_and_expose_missed_rise(self):
        tracker=PairedChanges()
        tracker.observe(0.,.1,10.,50.)
        tracker.observe(1.,1.1,20.,90.)  # overlapping; no new comparison anchor
        tracker.observe(2.2,2.3,30.,55.)  # ICMP rose, passive did not
        tracker.observe(4.4,4.5,50.,85.)  # both rose
        tracker.observe(6.6,6.7,51.,100.) # passive-only rise
        self.assertEqual(tracker.report(),dict(pairs=5,overlapping_pairs=1,
            discontinuities=0,disjoint_changes=3,active_rises=2,passive_rises=2,
            both_rises=1,active_only_rises=1,passive_only_rises=1,
            median_absolute_change_difference_ms=14.))

    def test_missing_pair_breaks_chain_and_long_gap_reanchors(self):
        tracker=PairedChanges()
        tracker.observe(0.,.1,10.,50.)
        tracker.observe(3.,3.)
        tracker.observe(6.,6.1,100.,50.)
        tracker.observe(15.,15.1,150.,50.)
        self.assertEqual(tracker.report()['disjoint_changes'],0)
        self.assertEqual(tracker.report()['discontinuities'],2)
        self.assertIsNone(tracker.report()['median_absolute_change_difference_ms'])

    def test_paired_changes_rejects_invalid_clock_and_partial_data(self):
        tracker=PairedChanges()
        tracker.observe(1.,1.1,10.,50.)
        for args in ((1.,1.2,10.,50.),(2.,3.,10.,50.),(2.,2.1,None,50.),
                     (2.,2.1,float('nan'),50.),(2.,2.1,10.,True)):
            with self.assertRaises(ValueError):
                tracker.observe(*args)
        self.assertEqual(tracker.report()['pairs'],1)


    def test_cautious_cadence_requalifies_after_partial_or_high_rtt(self):
        tracker=CadenceTracker(cautious=True,idle_seconds=5)
        fields=context(mode='idle')
        fields.pop('active_age')
        fields.pop('active_quorum')
        self.assertEqual(tracker.begin(0.,**fields),'no_active_quorum')
        tracker.complete(0.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(1.,**fields),'active_requalification')
        tracker.complete(1.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(2.,**fields),'skip_idle')
        self.assertEqual(tracker.begin(3.,**dict(fields,strict=True)),'strict')
        tracker.complete(3.,2,excess_ms=1.)
        self.assertEqual(tracker.begin(4.,**fields),'active_requalification')
        tracker.complete(4.,3,excess_ms=40.)
        self.assertEqual(tracker.begin(5.,**fields),'active_requalification')
        tracker.complete(5.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(6.,**fields),'active_requalification')
        tracker.complete(6.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(7.,**fields),'skip_idle')
        tracker.reset()
        self.assertEqual(tracker.begin(8.,**fields),'no_active_quorum')

    def test_fault_matrix_exposes_short_blind_spots_and_bounds(self):
        for cautious in (False,True):
            full=fault_matrix(idle_seconds=1,low_seconds=1,cautious=cautious)
            self.assertEqual(full['cases'],100)
            self.assertTrue(all(r['detected']==5 and r['missed']==0 and
                r['max_detection_delay_seconds']==0 for r in full['groups']))
            relaxed=fault_matrix(idle_seconds=5,low_seconds=3,cautious=cautious)
            self.assertTrue(any(r['missed'] for r in relaxed['groups'] if r['duration_seconds']==1))
            for row in relaxed['groups']:
                self.assertEqual(row['detected']+row['missed'],row['cases'])
                if row['max_detection_delay_seconds'] is not None:
                    self.assertLess(row['max_detection_delay_seconds'],5)
            self.assertTrue(all(r['missed']==0 for r in relaxed['groups'] if r['duration_seconds']==5))


    def test_cautious_mode_changes_requalify_without_external_transition_flag(self):
        tracker=CadenceTracker(cautious=True)
        fields=context(mode='idle')
        fields.pop('active_age')
        fields.pop('active_quorum')
        tracker.begin(0.,**fields)
        tracker.complete(0.,3,excess_ms=1.)
        tracker.begin(1.,**fields)
        tracker.complete(1.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(2.,**fields),'skip_idle')
        low=dict(fields,mode='low_demand')
        self.assertEqual(tracker.begin(3.,**low),'demand_transition')
        tracker.complete(3.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(4.,**low),'active_requalification')
        tracker.complete(4.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(5.,**low),'skip_low')
        self.assertEqual(tracker.begin(6.,**fields),'demand_transition')
        tracker.complete(6.,3,excess_ms=1.)
        self.assertEqual(tracker.begin(7.,**fields),'active_requalification')

    def test_cautious_ineligible_rounds_cannot_requalify_skipping(self):
        for fault in (dict(pending=True),dict(ready=False),dict(passive_warning=True),
                      dict(passive_comparable=False),
                      dict(passive=dict(recent_samples=0,latest_age_seconds=None,saturated=False))):
            tracker=CadenceTracker(cautious=True)
            fields=context()
            fields.pop('active_age')
            fields.pop('active_quorum')
            for i in range(2):
                tracker.begin(float(i),**fields)
                tracker.complete(float(i),3,excess_ms=1.)
            self.assertEqual(tracker.begin(2.,**fields),'skip_low')
            for i in range(3,6):
                self.assertFalse(tracker.begin(float(i),**dict(fields,**fault)).startswith('skip_'))
                tracker.complete(float(i),3,excess_ms=1.)
                self.assertEqual(tracker.clean_rounds,0)
            for i in (6,7):
                self.assertEqual(tracker.begin(float(i),**fields),'active_requalification')
                tracker.complete(float(i),3,excess_ms=1.)
            self.assertEqual(tracker.begin(8.,**fields),'skip_low')

    def test_balanced_fault_matrix_compares_equal_phase_budgets(self):
        result=balanced_matrix()
        self.assertFalse(result['production_authorization'])
        self.assertEqual(result['phase_offsets'],30)
        self.assertEqual(result['cases_per_variant'],600)
        self.assertEqual(len(result['variants']),8)
        for variant in result['variants']:
            summary=variant['summary']
            self.assertEqual(variant['cases'],600)
            self.assertEqual(summary['detected']+summary['missed'],600)
            self.assertEqual(summary['reference_ping_invocations'],600*57*3)
            self.assertTrue(all(r['cases']==30 for r in variant['groups']))
            self.assertEqual(summary['missed'],sum(r['missed'] for r in variant['groups']))
            self.assertEqual(summary['missed_one_second'],sum(r['missed']
                for r in variant['groups'] if r['duration_seconds']==1))
            self.assertGreaterEqual(summary['saved_ping_percent'],0.)
            self.assertLessEqual(summary['saved_ping_percent'],100.)
            if variant['cadence_seconds']==dict(idle=1,low_demand=1):
                self.assertEqual(summary['missed'],0)
                self.assertEqual(summary['saved_ping_invocations'],0)
                self.assertEqual(summary['max_detection_delay_seconds'],0.)
            else:
                self.assertGreater(summary['missed_one_second'],0)
                self.assertLess(summary['max_detection_delay_seconds'],variant['cadence_seconds']['idle'])
        from unittest.mock import patch
        # Exercise the actual summary builder without repeating 4800
        # simulations in every unit-test invocation.
        matrices=iter([{k:v for k,v in variant.items() if k!='summary'}
                       for variant in result['variants']])
        with patch('native_probe_cadence_shadow.fault_matrix',side_effect=lambda **_:next(matrices)):
            summary=balanced_matrix(summary_only=True)
        self.assertEqual(summary,dict(result,variants=[
            {k:v for k,v in variant.items() if k!='groups'} for variant in result['variants']]))
        with self.assertRaises(ValueError):
            balanced_matrix(summary_only=1)
        for bad in (True,0,31,5.0):
            with self.assertRaises(ValueError):
                fault_matrix(idle_seconds=5,low_seconds=3,cautious=True,phase_offsets=bad)

    def test_paired_change_budget_refusal_does_not_mutate_accounting(self):
        tracker=PairedChanges()
        for i in range(60):
            tracker.observe(float(3*i),3*i+.1,10.,50.)
        before=tracker.report()
        previous=tracker.previous
        last_end=tracker.last_end
        for i in range(3):
            with self.assertRaises(ValueError):
                tracker.observe(180.+i*3,180.1+i*3,20.,60.)
            self.assertEqual(tracker.report(),before)
            self.assertEqual(tracker.previous,previous)
            self.assertEqual(tracker.last_end,last_end)
        self.assertEqual(before['pairs'],60)

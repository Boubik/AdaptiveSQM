"""No actual probe, packet capture or regulator changes in these tests."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from native_probe_cadence_shadow import workload
from hybrid_probe_shadow import plan,compare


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

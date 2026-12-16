"""Read-only idle cadence: virtual clock, real scheduler and guarded sources."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_idle_probe_trial as trial


class IdleProbeTrialTests(unittest.TestCase):
    def exercise(self,*,count=60,seconds=3,traffic=None,replies=None,fault=None):
        now=[0.]
        counters=[0,0]
        ticks=[]
        probes=[]
        held=[]
        def sleep(delay):
            now[0]+=delay
            if fault=='gap' and now[0]==20.:
                now[0]+=2.
        @contextmanager
        def boundary():
            self.assertFalse(held)
            held.append(True)
            try:
                yield
            finally:
                held.pop()
        def counter():
            self.assertTrue(held)
            i=len(ticks)
            ticks.append(i)
            if i:
                values=traffic(i) if traffic else (.1,.1)
                for j,v in enumerate(values):
                    counters[j]+=round(v*1e6/8)
            if fault=='regression' and i==20:
                return (0,0)
            return tuple(counters)
        def probe():
            self.assertTrue(held)
            i=ticks[-1]
            probes.append(i)
            return replies(i) if replies else (10.,11.,12.)
        pair=Mock()
        pair.counters.side_effect=counter
        pair.counter_bracketed.side_effect=lambda:not(fault=='parity' and ticks[-1]==20)
        pair.probes.side_effect=probe
        options=dict(count=count,idle_seconds=seconds,clock=lambda:now[0],sleep=sleep,
                     boundary=boundary)
        if fault:
            with self.assertRaises(ValueError):
                trial.exercise(pair,(200.,40.),(40.,8.),**options)
            self.assertFalse(held)
            return ticks,probes
        row=trial.exercise(pair,(200.,40.),(40.,8.),**options)
        self.assertFalse(held)
        self.assertEqual(row['counter_reads'],count+1)
        self.assertEqual(row['active_rounds'],len(probes))
        self.assertEqual(row['current_quorum_rounds'],len(probes))
        self.assertEqual(row['active_rounds']+row['skipped_idle_cycles'],count)
        self.assertEqual(row['saved_planned_requests'],3*(count-len(probes)))
        self.assertEqual(probes[-1],count)
        self.assertNotIn('evidence',row)
        self.assertNotIn('probe_quorum',row)
        return row,probes

    def test_idle_uses_real_skips_after_calibration_and_clean_requalification(self):
        for seconds in (2,3,5):
            row,probes=self.exercise(seconds=seconds)
            self.assertTrue(row['baseline_ready'])
            self.assertEqual(probes[:17],list(range(1,18)))
            self.assertGreater(row['skipped_idle_cycles'],0)
            self.assertLessEqual(row['max_active_start_gap_seconds'],seconds)
            self.assertEqual(row['idle_cycles'],60)
            self.assertEqual(row['nonidle_cycles'],0)

    def test_nonidle_demand_never_skips_even_after_idle_calibration(self):
        row,probes=self.exercise(traffic=lambda i:(190.,1.) if 25<=i<=35 else
                                 (.1,.1))
        self.assertTrue(all(i in probes for i in range(25,36)))
        self.assertEqual(row['nonidle_cycles'],11)
        row,probes=self.exercise(traffic=lambda i:(190.,1.))
        self.assertEqual(row['active_rounds'],60)
        self.assertEqual(row['skipped_idle_cycles'],0)
        self.assertFalse(row['baseline_ready'])

    def test_uncertain_reply_and_high_rtt_force_active_requalification(self):
        # The strict final cycle still cannot produce a skip.
        row,probes=self.exercise(replies=lambda i:(None,11.,12.) if i==17 else
                                (100.,101.,102.) if i==18 else (10.,11.,12.))
        self.assertTrue(all(i in probes for i in range(16,21)))
        self.assertGreater(row['skipped_idle_cycles'],0)

    def test_unverified_or_regressed_counter_and_time_gap_refuse(self):
        for fault in ('gap','regression','parity'):
            ticks,probes=self.exercise(fault=fault)
            self.assertLess(len(ticks),61)
            self.assertNotIn(20,probes)

    def test_missing_active_quorum_refuses_instead_of_faking_health(self):
        with self.assertRaisesRegex(ValueError,'quorum'):
            self.exercise(replies=lambda i:(None,None,10.) if i==16 else (10.,11.,12.))

    def test_platform_refusal_precedes_lease(self):
        for system,uid in (('Linux',0),('FreeBSD',1)):
            with patch.object(trial.platform,'system',return_value=system), \
                 patch.object(trial.os,'geteuid',return_value=uid), \
                 patch.object(trial.acceptance,'stopped_lease') as lease:
                row=trial.collect()
                self.assertFalse(row['ok'])
                self.assertFalse(row['production_authorization'])
                lease.assert_not_called()

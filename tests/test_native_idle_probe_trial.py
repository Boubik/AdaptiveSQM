"""Read-only idle cadence: virtual clock, real scheduler and guarded sources."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_idle_probe_trial as trial


class IdleProbeTrialTests(unittest.TestCase):
    def exercise(self,*,count=60,seconds=3,traffic=None,replies=None,fault=None,
                 always_probe=False,probe_delay=None,counter_delay=None):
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
            if counter_delay:
                now[0]+=counter_delay(i)
            return tuple(counters)
        def probe():
            self.assertTrue(held)
            i=ticks[-1]
            probes.append(i)
            if probe_delay:
                now[0]+=probe_delay(i)
            return replies(i) if replies else (10.,11.,12.)
        pair=Mock()
        pair.counters.side_effect=counter
        pair.counter_bracketed.side_effect=lambda:not(fault=='parity' and ticks[-1]==20)
        pair.probes.side_effect=probe
        options=dict(count=count,idle_seconds=seconds,clock=lambda:now[0],sleep=sleep,
                     boundary=boundary,always_probe=always_probe)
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

    def test_reference_mode_really_probes_every_cycle(self):
        for traffic in (None,lambda i:(190.,1.) if 25<=i<=35 else (.1,.1)):
            reference,probes=self.exercise(traffic=traffic,always_probe=True)
            adaptive,_=self.exercise(traffic=traffic)
            self.assertEqual(reference['mode'],'always_probe')
            self.assertEqual(adaptive['mode'],'idle_adaptive')
            self.assertEqual(probes,list(range(1,61)))
            self.assertEqual(reference['saved_planned_requests'],0)
            self.assertEqual(reference['active_start_deadline_misses'],0)
            self.assertEqual(reference['max_active_completion_gap_seconds'],1.)
            self.assertGreater(adaptive['saved_planned_requests'],0)
            self.assertEqual(reference['traffic_mean_mbps'],adaptive['traffic_mean_mbps'])

    def test_actual_probe_timing_is_not_counter_timestamp(self):
        row,_=self.exercise(always_probe=True,probe_delay=lambda i:.5 if i==22 else .1,
                            counter_delay=lambda i:.25 if i==22 else 0.)
        self.assertAlmostEqual(row['max_active_start_gap_seconds'],1.25)
        self.assertAlmostEqual(row['max_active_completion_gap_seconds'],1.65)
        self.assertEqual(row['active_start_deadline_misses'],0)

    def test_delayed_counter_guard_records_actual_deadline_miss(self):
        row,probes=self.exercise(seconds=2,counter_delay=lambda i:.2 if i==19 else 0.)
        self.assertIn(19,probes)
        self.assertNotIn(18,probes)
        self.assertGreater(row['max_active_start_gap_seconds'],2.)
        self.assertGreaterEqual(row['active_start_deadline_misses'],1)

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


    def test_target_driver_checks_retirement_and_final_state(self):
        from contextlib import nullcontext
        for fault in ('none','parity','cleanup','final_state','shaper'):
            with self.subTest(fault=fault):
                state=dict(ok=True,fingerprint='private')
                source=Mock(native_reads=61,parity_checks=60 if fault=='parity' else 61,
                            closed=False)
                owner=Mock(active=source,closed=False)
                pair=Mock(closed=False)
                opened=[]
                @contextmanager
                def owned():
                    opened.append('owner')
                    try:
                        yield owner
                    finally:
                        self.assertEqual(opened.pop(),'owner')
                        owner.closed=True
                @contextmanager
                def paired():
                    opened.append('pair')
                    try:
                        yield pair
                    finally:
                        self.assertEqual(opened.pop(),'pair')
                        pair.closed=source.closed=True
                        if fault=='cleanup':
                            raise OSError('private cleanup')
                gate=Mock()
                @contextmanager
                def hold(generation=None):
                    self.assertIn(generation,(None,'fixture'))
                    yield 'fixture'
                gate.hold.side_effect=hold
                snapshot=((10000,10001),(200.,40.),((),()))
                def measure(*args,**kwargs):
                    self.assertEqual(opened,['owner','pair'])
                    with kwargs['boundary']():
                        pass
                    return dict(cycles=60,active_rounds=30,skipped_idle_cycles=30)
                live=Mock(return_value=snapshot)
                if fault=='shaper':
                    live.side_effect=[snapshot,((10000,10001),(190.,40.),((),()))]
                with patch.object(trial.platform,'system',return_value='FreeBSD'), \
                     patch.object(trial.os,'geteuid',return_value=0), \
                     patch.object(trial.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                     patch.object(trial.acceptance,'stopped_observation',side_effect=[
                         state,dict(state,ok=False) if fault=='final_state' else state]), \
                     patch.object(trial.sqm,'snapshot',live), \
                     patch.object(trial.sqm,'route_identity',return_value='private'), \
                     patch.object(trial.sqm,'wan_interface_observation',return_value='private'), \
                     patch.object(trial.echo,'local_address',return_value=b'\xc0\x00\x02\x04'), \
                     patch.object(trial.shadow,'read_source',return_value=b'fixture'), \
                     patch.object(trial,'FirewallEpoch',return_value=gate), \
                     patch.object(trial.native_library,'counter_epoch_owner',side_effect=lambda *a,**k:owned()), \
                     patch.object(trial.native_measurement_epoch,'measurement_epoch',side_effect=lambda *a:paired()), \
                     patch.object(trial,'exercise',side_effect=measure), \
                     patch.object(trial.sqm,'run') as command:
                    row=trial.collect()
                self.assertEqual(row['ok'],fault=='none',row)
                self.assertFalse(opened)
                self.assertTrue(owner.closed)
                self.assertTrue(pair.closed)
                self.assertTrue(source.closed)
                self.assertFalse(row['production_authorization'])
                self.assertFalse(row['native_backend_active'])
                self.assertNotIn('private',str(row))
                command.assert_not_called()
                if fault!='none':
                    self.assertNotIn('active_rounds',row)

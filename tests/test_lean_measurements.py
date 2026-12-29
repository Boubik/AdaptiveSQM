"""Exercise idle-only observations with actual controller and disposable journal."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual,LocalClient,trace
from trusted_measurements import IdleObservation,LowDemandObservation,RouteEpochChanged,ProbeQuorumFault
from broker_policy import Evidence
from isolated_telemetry import Projection


class LeanMeasurementTests(unittest.TestCase):
    def fixture(self,root,lean=True):
        v=Virtual(root)
        v.collector.lean_idle=lean
        v.collector.compact_poll=True
        v.reader.snapshot=Mock(wraps=v.reader.snapshot)
        v.reader.route=Mock(wraps=v.reader.route)
        return v

    def calibrated(self,root):
        v=self.fixture(root)
        client=LocalClient()
        cycle=v.cycle(client,lambda:None)
        cycle.start()
        for _ in range(15):
            v.advance((.5,.5))
            row=cycle.step()
            self.assertTrue(row['full_observation'])
        self.assertTrue(row['baseline_ready'])
        return v,client,cycle

    def test_identity_reuse_keeps_live_sources_rates_and_signatures(self):
        import trusted_measurements as tm
        from virtual_regulation_fixture import RATES
        with tempfile.TemporaryDirectory() as tmp:
            v=self.fixture(tmp)
            c=v.collector
            ids,rates,sig=v.live
            with patch.object(tm,'fingerprint',wraps=tm.fingerprint) as digest:
                c.state(RATES)
                c.state(RATES)
                self.assertEqual(digest.call_count,1)
                self.assertEqual(v.reader.snapshot.call_count,2)
                v.live=(ids,(rates[0]+1,rates[1]),sig)
                with self.assertRaises(ValueError): c.state(RATES)
                v.live=(ids,rates,(sig[0],('other',)))
                with self.assertRaises(ValueError): c.state(RATES)
                v.live=(ids,rates,sig)
                c.identity='e'*64
                with self.assertRaises(ValueError): c.state(RATES)
                self.assertEqual(digest.call_count,3)

    def test_rotating_missing_targets_and_light_to_busy(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,_,_=self.calibrated(tmp)
            c=v.collector
            recent=[]
            for n in range(120):
                missing=n%11
                replies=tuple(None if i==missing else value for i,value in enumerate((10.,12.,14.)))
                busy=n%13==12
                traffic=(180.,3.) if busy else (.5,.5)
                v.advance(traffic,replies)
                row=c.poll(v.policy.rates)
                recent.append(missing)
                self.assertEqual(row.quality,len(set(recent[-5:]) & {0,1,2})<=1)
                self.assertEqual(row.traffic,traffic)
                if busy:
                    self.assertIsInstance(row.evidence,Evidence)

    def test_idle_cycle_skips_snapshots_and_route_checks_but_rechecks_periodically(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.reader.snapshot.reset_mock()
            v.reader.route.reset_mock()
            initial=v.journal()
            projection=Projection()
            for i in range(1,121):
                v.advance((.5,.5))
                row=cycle.step()
                self.assertEqual(row['full_observation'],i%30==0)
                self.assertFalse(row['committed'])
                self.assertFalse(row['gain_confirmed'])
                metrics=projection.project(dict(row,sequence=i),now=float(i))
            self.assertEqual(v.reader.snapshot.call_count,8)
            self.assertEqual(v.reader.route.call_count,8)
            self.assertEqual(metrics['observation'],
                             dict(full_samples=4,idle_samples=116,last_full=True))
            self.assertEqual(v.journal(),initial)
            self.assertEqual(v.writes,[])

    def test_settled_active_samples_use_one_snapshot_with_periodic_double_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            # Transition out of idle is strict, then sustained moderate load
            # cannot authorize any write without the original transaction path.
            v.advance((20.,2.))
            self.assertTrue(cycle.step()['full_observation'])
            v.reader.snapshot.reset_mock()
            v.reader.route.reset_mock()
            receipt=v.journal()
            for i in range(1,121):
                v.advance((20.,2.))
                before=v.reader.snapshot.call_count
                row=cycle.step()
                self.assertTrue(row['full_observation'])
                self.assertEqual(v.reader.snapshot.call_count-before,2 if i%30==0 else 1)
                self.assertFalse(row['committed'])
            self.assertEqual(v.reader.snapshot.call_count,124)
            self.assertEqual(v.reader.route.call_count,240)
            self.assertEqual(v.journal(),receipt)
            self.assertEqual(v.writes,[])

    def test_subthreshold_demand_skips_scans_and_restores_strict_path_on_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            v.reader.snapshot.reset_mock()
            v.reader.route.reset_mock()
            receipt=v.journal()
            for i in range(1,121):
                v.advance((12.,2.))
                row=cycle.step()
                self.assertEqual(row['full_observation'],i%30==0)
                self.assertEqual(row.get('low_demand_observation',False),i%30!=0)
                self.assertFalse(row['committed'])
            self.assertEqual(v.reader.snapshot.call_count,8)
            self.assertEqual(v.reader.route.call_count,8)
            before=v.reader.snapshot.call_count
            v.advance((195.,1.))
            self.assertTrue(cycle.step()['full_observation'])
            self.assertEqual(v.reader.snapshot.call_count-before,2)
            self.assertEqual(v.journal(),receipt)
            self.assertEqual(v.writes,[])

    def test_low_demand_cannot_authorize_even_malicious_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            v.advance((12.,2.))
            sample=v.collector.poll(v.policy.rates)
            self.assertIs(type(sample.evidence),LowDemandObservation)
            with self.assertRaisesRegex(ValueError,'Unverified broker evidence'):
                v.policy.verify(sample.evidence,v.policy.rates,v.now)
            v.advance((12.,2.))
            receipt=v.journal()
            def propose(row):
                client.pending=(0,195000,'decrease_down_severe')
            with patch.object(client,'step',side_effect=propose), \
                    patch.object(v.backend,'prepare') as prepare:
                with self.assertRaisesRegex(ValueError,'low-demand-only'):
                    cycle.step()
                prepare.assert_not_called()
            self.assertEqual(v.writes,[])
            self.assertEqual(v.journal(),receipt)

    def test_low_demand_never_masks_loaded_upload_or_pending_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            v.advance((12.,2.))
            self.assertFalse(cycle.step()['full_observation'])
            v.advance((12.,4.))
            self.assertTrue(cycle.step()['full_observation'])
            for _ in range(20):
                v.advance((195.,1.))
                cycle.step()
                if v.backend.gain.probe is not None:
                    break
            self.assertIsNotNone(v.backend.gain.probe)
            v.advance((12.,2.))
            self.assertTrue(cycle.step()['full_observation'])

    def test_low_demand_telemetry_distinguishes_idle_and_full(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            projection=Projection()
            for i,traffic in enumerate(((12.,2.),(.5,.5),(195.,1.)),1):
                v.advance(traffic)
                row=cycle.step()
                metrics=projection.project(dict(row,sequence=i),now=float(i))
            self.assertEqual(metrics['observation'],dict(full_samples=1,idle_samples=1,
                low_demand_samples=1,last_full=True,last_low_demand=False))
            for change in (dict(full_observation=True),dict(committed=True),dict(gain_confirmed=True)):
                row=dict(row,sequence=1,full_observation=False,low_demand_observation=True)
                with self.assertRaises(ValueError):
                    Projection().project(dict(row,**change),now=1.)

    def test_light_baseline_hints_only_trigger_strict_verified_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            original=[list(b) for b in v.collector.baseline]
            v.reader.snapshot.reset_mock()
            for i in range(1,10):
                v.advance((.5,.5),(6.,8.,10.))
                self.assertFalse(cycle.step()['full_observation'])
                self.assertEqual([list(b) for b in v.collector.baseline],original)
            self.assertEqual(v.reader.snapshot.call_count,0)
            v.advance((.5,.5),(6.,8.,10.))
            self.assertTrue(cycle.step()['full_observation'])
            self.assertEqual(v.reader.snapshot.call_count,2)
            self.assertEqual([len(b) for b in v.collector.baseline],[16]*3)
            self.assertEqual([list(b)[-1] for b in v.collector.baseline],[6.,8.,10.])
            self.assertEqual(v.writes,[])

    def test_baseline_hints_cannot_refresh_under_load_or_upward_rtt(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            original=[list(b) for b in v.collector.baseline]
            for _ in range(12):
                v.advance((.5,.5),(30.,32.,34.))
                self.assertFalse(cycle.step()['full_observation'])
            for _ in range(12):
                v.advance((12.,2.),(6.,8.,10.))
                self.assertFalse(cycle.step()['full_observation'])
            self.assertEqual([list(b) for b in v.collector.baseline],original)
            self.assertEqual(v.collector.baseline_hints,[0,0,0])
            self.assertEqual(v.writes,[])

    def test_recovered_third_probe_gets_earlier_strict_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=self.fixture(tmp)
            v.collector.lean_demand=True
            cycle=v.cycle(LocalClient(),lambda:None)
            cycle.start()
            for _ in range(15):
                v.advance((.5,.5),(10.,12.,None))
                row=cycle.step()
            self.assertTrue(row['baseline_ready'])
            self.assertEqual(len(v.collector.baseline[2]),0)
            for i in range(1,21):
                v.advance((.5,.5))
                row=cycle.step()
                self.assertEqual(row['full_observation'],i%10==0)
                self.assertEqual(len(v.collector.baseline[2]),i//10)
            self.assertEqual(v.writes,[])

    def test_subthreshold_to_severe_upload_keeps_fast_reduction(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.collector.lean_demand=True
            for _ in range(10):
                v.advance((12.,2.),(100.,102.,104.))
                self.assertFalse(cycle.step()['full_observation'])
            self.assertEqual(v.writes,[])
            for _ in range(3):
                v.advance((12.,38.),(100.,102.,104.))
                self.assertTrue(cycle.step()['full_observation'])
                if v.writes:
                    break
            self.assertTrue(v.writes)
            self.assertEqual(v.writes[0][0],1)
            self.assertLess(v.writes[0][1],40.)

    def test_calibration_and_pending_probe_keep_double_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            v=self.fixture(tmp)
            cycle=v.cycle(LocalClient(),lambda:None)
            cycle.start()
            for _ in range(15):
                v.advance((.5,.5))
                before=v.reader.snapshot.call_count
                cycle.step()
                self.assertEqual(v.reader.snapshot.call_count-before,2)
            v.advance((20.,2.))
            cycle.step()
            v.advance((20.,2.))
            before=v.reader.snapshot.call_count
            v.collector.poll(v.policy.rates,force_full=True)
            self.assertEqual(v.reader.snapshot.call_count-before,2)

    def test_single_active_read_refuses_source_route_or_shaper_change(self):
        for kind in ('source','route','rates','signature'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as tmp:
                v,client,cycle=self.calibrated(tmp)
                v.advance((20.,2.))
                cycle.step()
                receipt=v.journal()
                def counters():
                    if kind=='source':
                        v.source='e'*64
                    elif kind=='route':
                        v.route='e'*64
                    elif kind=='rates':
                        v.live=(v.live[0],(180.,40.),v.live[2])
                    else:
                        v.live=(v.live[0],v.live[1],(('changed',),v.live[2][1]))
                    return v.counts
                v.collector.counters=counters
                v.advance((20.,2.))
                with patch.object(client,'step') as dispatch:
                    with self.assertRaises(ValueError):
                        cycle.step()
                    dispatch.assert_not_called()
                self.assertEqual(v.journal(),receipt)
                self.assertEqual(v.writes,[])

    def test_load_transition_rechecks_before_controller_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.advance((.5,.5))
            self.assertFalse(cycle.step()['full_observation'])
            v.reader.snapshot.reset_mock()
            v.advance((195.,1.))
            self.assertTrue(cycle.step()['full_observation'])
            self.assertEqual(v.reader.snapshot.call_count,2)
            self.assertEqual(v.writes,[])

    def test_idle_measurement_cannot_authorize_a_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.advance((.5,.5))
            sample=v.collector.poll(v.policy.rates)
            self.assertIs(type(sample.evidence),IdleObservation)
            with self.assertRaisesRegex(ValueError,'Unverified broker evidence'):
                v.policy.verify(sample.evidence,v.policy.rates,v.now)
            self.assertTrue(v.collector.verify_idle(sample,v.policy.rates,v.now) is None)
            # A hypothetical dishonest worker proposal must not reach the
            # transaction path, even though its frame looks structurally valid.
            v.advance((.5,.5))
            initial=v.journal()
            def propose(row):
                client.pending=(0,195000,'decrease_down_severe')
            with patch.object(client,'step',side_effect=propose), \
                    patch.object(v.backend,'prepare') as prepare:
                with self.assertRaisesRegex(ValueError,'idle-only'):
                    cycle.step()
                prepare.assert_not_called()
            self.assertEqual(v.writes,[])
            self.assertEqual(v.journal(),initial)
            self.assertTrue(v.policy.closed)

    def test_idle_faults_and_periodic_validation_fail_closed(self):
        for kind in ('source','route','shaper','regression','quorum'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as tmp:
                v,client,cycle=self.calibrated(tmp)
                receipt=v.journal()
                if kind=='source':
                    v.source='d'*64
                elif kind=='route':
                    v.route='d'*64
                elif kind=='shaper':
                    v.live=(v.live[0],(180.,40.),v.live[2])
                elif kind=='regression':
                    v.counts=(0,0)
                if kind in ('route','shaper'):
                    for _ in range(29):
                        v.advance((.5,.5))
                        self.assertFalse(cycle.step()['full_observation'])
                v.advance((.5,.5),(None,None,None) if kind=='quorum' else (10.,12.,14.))
                expected=ProbeQuorumFault if kind=='quorum' else ValueError
                with self.assertRaises(expected):
                    cycle.step()
                self.assertEqual(v.writes,[])
                self.assertEqual(v.journal(),receipt)

    def test_counter_failure_classifies_wan_change_without_masking_other_errors(self):
        import subprocess
        from adaptive_sqm import RouteUnavailable
        for kind in ('missing','route','io','regression_route'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as tmp:
                v,client,cycle=self.calibrated(tmp)
                receipt=v.journal()
                v.advance((.5,.5))
                if kind=='regression_route':
                    v.counts=(0,0)
                    v.route='e'*64
                else:
                    v.collector.counters=Mock(side_effect=subprocess.CalledProcessError(1,'netstat'))
                    if kind=='missing':
                        v.reader.route.side_effect=RouteUnavailable('missing','wan_interface_missing')
                    elif kind=='route':
                        v.route='e'*64
                expected=(RouteUnavailable if kind=='missing' else
                    RouteEpochChanged if kind in ('route','regression_route') else subprocess.CalledProcessError)
                # The collector classifies route changes before the cycle
                # translates them into the normal rebind boundary.
                with self.assertRaises(expected):
                    v.collector.poll(v.policy.rates)
                self.assertEqual(v.writes,[])
                self.assertEqual(v.journal(),receipt)

    def test_hour_of_calibrated_idle_has_bounded_full_recheck_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            v.reader.snapshot.reset_mock()
            v.reader.route.reset_mock()
            full=idle=0
            for _ in range(3600):
                v.advance((.5,.5))
                sample=v.collector.poll(v.policy.rates)
                if type(sample.evidence) is Evidence:
                    full+=1
                else:
                    idle+=1
                    v.collector.verify_idle(sample,v.policy.rates,v.now)
            self.assertEqual((full,idle),(120,3480))
            self.assertEqual(v.reader.snapshot.call_count,240)
            self.assertEqual(v.reader.route.call_count,240)

    def test_active_probe_uses_full_observations_even_when_load_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=self.calibrated(tmp)
            for _ in range(20):
                v.advance((195.,1.))
                row=cycle.step()
                self.assertTrue(row['full_observation'])
                if v.backend.gain.probe is not None:
                    break
            self.assertIsNotNone(v.backend.gain.probe)
            v.advance((.5,.5))
            self.assertTrue(cycle.step()['full_observation'])

    def test_virtual_gain_rollback_and_decrease_outcomes_preserved(self):
        for outcome in ('gain','rollback','decrease'):
            with self.subTest(outcome=outcome),tempfile.TemporaryDirectory() as tmp:
                v=self.fixture(tmp)
                row=trace(v,LocalClient(),lambda:None,outcome)
                self.assertTrue(row['match'],row)

    def test_projection_refuses_idle_write_or_gain_claim(self):
        base=dict(sequence=1,observed_rates_kbit=[200000,40000],
            verified_rates_kbit=[200000,40000],traffic_mbps=[.5,.5],
            raw_excess_ms=0.,excess_ms=0.,baseline_ready=True,probe_quality=True,
            committed=False,gain_confirmed=False,full_observation=False)
        for change in (dict(committed=True,verified_rates_kbit=[195000,40000]),
                       dict(gain_confirmed=True),dict(full_observation=1)):
            with self.assertRaises(ValueError):
                Projection().project(dict(base,**change),now=1.)
        self.assertFalse(Projection().project(base,now=1.)['observation']['last_full'])

class LightIntegrationTests(unittest.TestCase):
    def test_short_bursts_before_sustained_load(self):
        from virtual_native_load import replay
        for period in (7,13,16):
            with self.subTest(period=period):
                row=replay(count=300,sparse=True,burst_period=period)
                self.assertEqual(row['fallbacks'],0)
                self.assertEqual(row['state'],'active')
                self.assertGreater(row['load_rounds'],100)
                self.assertEqual(row['echo_sent'],row['echo_matched'])

    def test_mixed_light_route_cost_and_coverage(self):
        from virtual_native_load import compare_light_routes
        self.assertGreater(compare_light_routes(300)['saved_commands'],0)

    def test_transition_equivalence(self):
        from virtual_native_load import compare_transitions
        row=compare_transitions(300)
        self.assertGreater(row['transitions'],2)

    def test_sustained_load_and_rejected_brackets(self):
        from virtual_native_load import replay
        normal=replay(count=120)
        self.assertGreater(normal['load_rounds'],60)
        self.assertEqual(normal['fused_reads'],normal['load_rounds'])
        self.assertEqual(normal['fused_attempts'],normal['fused_reads'])
        self.assertEqual(normal['route_sets'],normal['load_rounds']*2)
        self.assertEqual(normal['fallbacks'],0)
        for fault,reason in [('gateway','wan'),('index','counter'),('quorum','quorum')]:
            with self.subTest(fault=fault):
                row=replay(fault,120)
                self.assertEqual(row['state'],reason)
                self.assertEqual(row['fallbacks'],1)
                self.assertEqual(row['discarded'],normal['discarded']+1)

    def test_load_skips_pending_and_does_not_update_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=LeanMeasurementTests().calibrated(tmp)
            c=v.collector
            v.advance((150.,3.))
            c.poll(v.policy.rates)
            adapter=Mock(closed=False,load_enabled=True)
            c.native_light=adapter
            v.advance((150.,3.))
            c.poll(v.policy.rates,force_full=True)
            adapter.begin_load.assert_not_called()
            reference=c.reference_updates
            v.advance((.5,.5))
            adapter.begin_load.return_value=v.counts
            adapter.probe.return_value=(1.,2.,3.)
            adapter.finish_load.return_value=True
            adapter.measurement_snapshot.side_effect=lambda reader,rates:reader.snapshot()
            c.poll(v.policy.rates)
            adapter.finish_load.assert_called_once()
            self.assertEqual(c.reference_updates,reference)
            cycle.close()

    def test_load_consent_pins_both_sources(self):
        from types import SimpleNamespace
        import native_light as light
        cfg=SimpleNamespace(binding='b'*64,count=None)
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            marker=dict(schema=1,version=light.sqm.VERSION,binding=cfg.binding,mode='load',
                        source=light.digest(b'c'),route=light.digest(b'r'))
            light.sqm.atomic_json(state/'native-light.json',marker)
            self.assertEqual(light.requested(state,cfg,b'c',b'r'),'load')
            self.assertFalse(light.requested(state,cfg,b'c',b'changed'))
            self.assertFalse(light.requested(state,cfg,b'changed',b'r'))
            self.assertFalse(light.requested(state,cfg,b'c'))
            marker.update(mode='fast',rules=light.shaper_digest((b'ipfw',b'topo',b'fq')))
            light.sqm.atomic_json(state/'native-light.json',marker)
            self.assertEqual(light.requested(state,cfg,b'c',b'r',(b'ipfw',b'topo',b'fq')),'fast')
            self.assertFalse(light.requested(state,cfg,b'c',b'r',b'other'))

    def test_release_echo_closes_descriptors_even_on_retire_error(self):
        from native_light import Light
        from contextlib import ExitStack
        adapter=Light.__new__(Light)
        adapter.stack=ExitStack()
        close=Mock()
        adapter.stack.callback(close)
        adapter.echo=Mock()
        adapter.echo.retire.side_effect=ValueError('fixture')
        with self.assertRaises(ValueError):
            adapter.release_echo()
        self.assertIsNone(adapter.echo)
        adapter.release_echo()
        close.assert_called_once_with()

    def test_wrapped_transport_error_labels(self):
        import errno,native_light
        for error,kind in ((OSError(errno.ENOBUFS,'private'),'buffer'),
                (OSError(errno.EMSGSIZE,'private'),'size'),(OSError(errno.ENOTCONN,'private'),'endpoint'),
                (OSError(errno.EMFILE,'private'),'resources'),(OSError(errno.ENOMEM,'private'),'resources'),
                (OSError(errno.EINTR,'private'),'interrupted'),(OSError(errno.EBADF,'private'),'descriptor'),
                (OSError(errno.EIO,'private'),'io'),(OSError(errno.ECONNRESET,'private'),'peer'),
                (OSError(errno.EPERM,'private'),'permission'),(OSError(errno.ENETDOWN,'private'),'network'),(BlockingIOError(errno.EAGAIN,'private'),'busy'),
                (TimeoutError(),'timeout'),(ValueError('Echo round timing violation'),'timing'),
                (ValueError('private'),'validation')):
            wrapped=ValueError('wrapper')
            wrapped.__cause__=error
            self.assertEqual(native_light.transport_kind(wrapped),kind)

    def test_only_one_transient_open_failure_keeps_echo_only_fallback(self):
        import errno
        from virtual_native_load import replay
        for faults in ((errno.EINTR,),(errno.EAGAIN,),(errno.EPERM,),(errno.EAGAIN,errno.EAGAIN)):
            row=replay('transport',600,recover=True,sparse=True,reopen_errors=faults)
            self.assertEqual(row['controller_frames']+row['discarded'],600)
            self.assertEqual(row['state'],'active')
            self.assertEqual(row['recoveries'],1)
            self.assertEqual(row['fallbacks'],1 if faults in ((errno.EINTR,),(errno.EAGAIN,)) else 2)
            self.assertEqual(row['retry_attempts'],len(faults)+1)
            self.assertGreater(row['cli_echo_rounds'],0)

    def test_native_recovery_rechecks_without_dispatching_failed_frames(self):
        from virtual_native_load import replay
        for fault in ('gateway','index','quorum','transport'):
            row=replay(fault,400,recover=True)
            self.assertEqual(row['controller_frames']+row['discarded'],400)
            if fault in ('gateway','transport'):
                self.assertEqual((row['state'],row['retry_attempts'],row['recoveries']),('active',1,1))
                self.assertEqual(row['fallbacks'],1)
                self.assertEqual(row['cli_echo_rounds']>0,fault=='transport')
            else:
                self.assertEqual((row['retry_attempts'],row['recoveries'],row['fallbacks']),(2,0,3))
                self.assertEqual(row['retry_seconds'],10)

    def test_mixed_sparse_recovery_on_idle_and_busy_boundaries(self):
        from virtual_native_load import replay
        for fault in ('gateway','transport'):
            for cycles in (320,370):
                row=replay(fault,cycles,mixed=True,sparse=True,recover=True)
                self.assertEqual(row['controller_frames']+row['discarded'],cycles)
                self.assertGreater(row['route_entries'],0)
                self.assertEqual((row['state'],row['retry_attempts'],row['recoveries'],
                                  row['fallbacks']),('active',1,1,1))
                self.assertEqual(row['cli_echo_rounds']>0,fault=='transport')

    def test_sparse_load_retains_frames_and_fault_rejection(self):
        from virtual_native_load import compare_cadence,replay,compare_exits,compare_shaper_exits
        self.assertGreater(compare_shaper_exits(300)['eligible_exits'],0)
        self.assertGreater(compare_exits(300)['saved_route_commands'],0)
        result=compare_cadence(120)
        self.assertLess(result['fast_calls'],result['reference_calls']*.6)
        sustained=compare_cadence(400)
        self.assertLess(sustained['fast_calls'],90)
        self.assertEqual(sustained['frames'],399)
        for fault in ('gateway','index','quorum'):
            self.assertEqual(replay(fault,120,sparse=True)['fallbacks'],1)

    def test_native_telemetry_discard_and_cli_recovery(self):
        from trusted_measurements import LIGHT_REPRIMED
        for failure in ('load','counter','echo'):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as tmp:
                v,client,cycle=LeanMeasurementTests().calibrated(tmp)
                c=v.collector
                adapter=Mock(closed=False)
                c.native_light=adapter
                adapter.read.side_effect=lambda old:v.counts
                adapter.probe.return_value=(11.,13.,15.)
                c.probes=Mock(wraps=c.probes)
                c.counters=Mock(wraps=c.counters)
                initial=v.journal()
                v.advance((.5,.5))
                self.assertFalse(cycle.step()['full_observation'])
                c.probes.assert_not_called()
                c.counters.assert_not_called()
                sequence=client.sequence
                if failure=='counter':
                    adapter.read.side_effect=lambda old:None
                if failure=='echo':
                    adapter.probe.return_value=None
                v.advance((180.,2.) if failure=='load' else (.5,.5))
                self.assertIs(cycle.step(),LIGHT_REPRIMED)
                self.assertEqual(client.sequence,sequence)
                self.assertEqual(v.journal(),initial)
                self.assertFalse(c.recent)
                self.assertFalse(c.quality)
                self.assertTrue(c.calibrated_reference())
                v.advance((.5,.5))
                self.assertTrue(cycle.step()['full_observation'])
                self.assertEqual(client.sequence,sequence+1)
                self.assertFalse(v.writes)

    def test_native_probe_fault_cannot_hide_route_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            v,client,cycle=LeanMeasurementTests().calibrated(tmp)
            adapter=Mock(closed=False)
            v.collector.native_light=adapter
            v.advance((.5,.5))
            adapter.read.return_value=v.counts
            def change():
                v.route='d'*64
            adapter.probe.side_effect=change
            with self.assertRaises(ValueError):
                cycle.step()
            self.assertFalse(v.writes)

    def test_opt_in_and_setup_fallback(self):
        from types import SimpleNamespace
        import native_light as light
        cfg=SimpleNamespace(binding='b'*64,count=None)
        with tempfile.TemporaryDirectory() as tmp,patch.object(light,'counter_library',side_effect=OSError) as build,patch.object(light,'notice') as notice:
            state=Path(tmp)
            path=state/'native-light.json'
            marker=dict(schema=1,version=light.sqm.VERSION,binding=cfg.binding,mode='light',source=light.digest(b'asset'))
            for row in (None,dict(marker,version='old'),dict(marker,source='a'*64),dict(marker,schema=True)):
                if row:
                    light.sqm.atomic_json(path,row)
                with light.prepare(b'asset',cfg,state,lambda:None) as reader:
                    self.assertIsNone(reader)
            build.assert_not_called()
            light.sqm.atomic_json(path,marker)
            with light.prepare(b'asset',cfg,state,lambda:None) as reader:
                self.assertIsNone(reader)
            build.assert_called_once()
            notice.assert_called_once_with('fallback','setup')
            with self.assertRaises(RuntimeError):
                with light.prepare(b'asset',cfg,state,Mock(side_effect=RuntimeError)):
                    self.fail()

    def test_real_adapter_reuses_and_retires_pair(self):
        import native_light as light
        from types import SimpleNamespace
        from contextlib import nullcontext
        cfg=SimpleNamespace(interface='pppoe0',targets=('1.1.1.1','8.8.8.8','9.9.9.9'))
        reader=Mock()
        reader.local=bytes([192,0,2,1])
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'run'), \
                patch.object(light.sqm,'parse_counter_link',return_value=(7,(100,200))), \
                patch.object(light.sqm,'wan_interface_observation',return_value='inet 192.0.2.1') as addr, \
                patch.object(light.sqm,'route_from_observation',return_value='a'*64),patch.object(light,'notice'), \
                patch.object(light,'freebsd_echo_transport',return_value=nullcontext(Mock())) as open_echo, \
                patch.object(light,'EchoSource') as source:
            source.return_value.return_value=(1.,2.,3.)
            pair=light.Light(reader,cfg,'a'*64)
            for _ in range(3):
                self.assertEqual(pair.read((99,199)),(100,200))
                self.assertEqual(pair.probe(),(1.,2.,3.))
            open_echo.assert_called_once()
            addr.assert_called_once()
            pair.validate=True
            addr.return_value='inet 192.0.2.2'
            self.assertIsNone(pair.probe())
            self.assertTrue(pair.closed)
            self.assertTrue(pair.counter.closed)
            self.assertIsNone(pair.read((99,199)))
            source.return_value.retire.assert_called_once()

    def test_stopped_selector_requires_exact_installed_source(self):
        import native_light_policy as selector
        from contextlib import nullcontext
        a=selector.acceptance
        with tempfile.TemporaryDirectory() as tmp,patch.object(selector.entry,'STATE',Path(tmp)), \
                patch.object(selector.platform,'system',return_value='FreeBSD'),patch.object(selector,'os',Mock(geteuid=lambda:0)), \
                patch.object(a,'stopped_lease',return_value=nullcontext(Mock())),patch.object(a.mg,'stopped_clean'), \
                patch.object(a,'stopped_observation',return_value=dict(ok=True)),patch.object(a.sqm,'BINDING',dict(test=True)), \
                patch.object(selector.entry,'pinned_sources') as bundle:
            path=Path('contrib/experimental/native_counter_api.c')
            bundle.return_value={'native_counter_api':(selector.entry.BASE/path,b'wrong')}
            with self.assertRaises(ValueError):
                selector.change(True)
            self.assertFalse((Path(tmp)/'native-light.json').exists())
            bundle.return_value={'native_counter_api':(selector.entry.BASE/path,(ROOT/path).read_bytes())}
            self.assertEqual(selector.change(True)['requested'],'light')
            import native_combined_shadow
            for key in ('native_echo_api','native_address_api','native_route_api','native_rule_api','native_topology_api','native_fq_api'):
                file=path.with_name(key+'.c')
                bundle.return_value[key]=(selector.entry.BASE/file,(ROOT/file).read_bytes())
            with patch.object(native_combined_shadow,'collect') as check:
                valid=dict(ok=True,maximum_rounding_bps=0,native_samples=25,selected_queue_semantics=True,fast_pair_only=True)
                for bad in (dict(ok=False),dict(valid,maximum_rounding_bps=1),dict(valid,native_samples=24),dict(valid,fast_pair_only=False)):
                    check.return_value=bad
                    with self.assertRaises(ValueError):
                        selector.change(True,True,True)
                    self.assertEqual(a.sqm.bounded_private_json(Path(tmp)/'native-light.json',512)['mode'],'light')
                check.return_value=valid
                self.assertEqual(selector.change(True,True,True)['requested'],'fast')
                self.assertTrue(callable(check.call_args.kwargs['held_lease']))
            self.assertEqual(selector.change(False)['requested'],'cli')

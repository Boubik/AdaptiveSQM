"""Native benchmark contracts; no real account reads, probes or kernel commands."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_trusted_measurements as measurement


class FixtureSystem:
    def __init__(self,**kwargs):
        self.config=b'fixture'
        self.observing=False
        self.strict=0
        self.scoped=0

    def records(self):
        if self.observing:
            self.scoped+=1
        else:
            self.strict+=1
        return ('fixture',)

    @contextmanager
    def observation(self):
        self.observing=True
        try:
            yield
        finally:
            self.observing=False


class MeasurementProfileTests(unittest.TestCase):
    def test_paired_identity_benchmark_uses_two_records_per_sample(self):
        strict,lean=FixtureSystem(),FixtureSystem()
        with patch.object(measurement.identity_system,'System',side_effect=(strict,lean)):
            row=measurement.identity_observation_benchmark()
        self.assertEqual(row['samples_per_mode'],4)
        self.assertEqual(row['records_per_sample'],2)
        self.assertEqual((strict.strict,strict.scoped),(9,0))
        self.assertEqual((lean.strict,lean.scoped),(1,8))
        self.assertFalse(lean.observing)
        self.assertEqual(set(row['scoped']),{'wall','cpu'})
        self.assertNotIn('fixture',str(row))

    def test_changed_config_refuses_benchmark(self):
        strict,lean=FixtureSystem(),FixtureSystem()
        lean.config=b'changed'
        with patch.object(measurement.identity_system,'System',side_effect=(strict,lean)), \
                self.assertRaises(ValueError):
            measurement.identity_observation_benchmark()

    def test_invalid_profile_refuses_before_native_io(self):
        with self.assertRaises(ValueError):
            measurement.collect(lean_poll=True)
        with self.assertRaises(ValueError):
            measurement.collect(compact_poll=1)

    def test_native_reference_cadence_keeps_full_and_low_demand_active(self):
        from types import SimpleNamespace
        from trusted_measurements import IdleObservation,LowDemandObservation
        rows=[]
        previous=None
        for i in range(20):
            kind=IdleObservation if 1<=i<18 else LowDemandObservation if i==18 else None
            evidence=(kind('a'*64,'b'*64,(155000,30000),float(i),True) if kind else
                      SimpleNamespace(measured_at=float(i)))
            sample=SimpleNamespace(evidence=evidence,replies=(10.,12.,14.),
                                   raw=1.,ready=True)
            row=measurement.cadence_reference_row(sample,previous)
            rows.append(row)
            previous=dict(mode=row['mode'],observed_ready=sample.ready)
        self.assertFalse(rows[0]['ready'])
        self.assertTrue(rows[1]['transition'])
        self.assertFalse(rows[2]['strict'])
        self.assertTrue(rows[-1]['strict'])
        result=measurement.cadence_summary(rows)
        self.assertEqual(result['reference_complete_cycles'],20)
        self.assertFalse(result['passive_comparability'])
        baseline,_,_,slow=result['variants']
        self.assertEqual(baseline['saved_ping_invocations'],0)
        self.assertGreater(slow['saved_ping_invocations'],0)
        self.assertNotIn('skip_low',slow['reasons'])
        self.assertEqual(slow['reference_ping_invocations'],60)
        self.assertEqual(len(result['cautious_variants']),4)
        self.assertTrue(all(r['cautious_requalification'] for r in result['cautious_variants']))
        self.assertEqual(result['cautious_variants'][0]['saved_ping_invocations'],0)
        self.assertNotIn('skip_low',result['cautious_variants'][-1]['reasons'])


    def test_experimental_source_injection_requires_both_and_lean_profile(self):
        for options in (dict(counter_source=lambda:None),
                        dict(probe_source=lambda:None),
                        dict(counter_source=lambda:None,probe_source=lambda:None),
                        dict(cycle_boundary=False)):
            with self.assertRaises(ValueError):
                measurement.collect(**options)

    def test_guarded_native_profile_refuses_non_freebsd_before_native_actions(self):
        with patch.object(measurement.platform,'system',return_value='Linux'), \
                patch.object(measurement,'collect') as collect:
            for use_native in (True,False):
                row=measurement.native_profile(use_native=use_native)
                self.assertFalse(row['ok'])
                self.assertEqual(row['failed_stage'],'platform')
                self.assertFalse(row['production_authorization'])
                self.assertFalse(row['native_backend_active'])
            collect.assert_not_called()

    def test_guarded_native_profile_requires_clean_stopped_state(self):
        import native_rc5_acceptance as acceptance
        from contextlib import nullcontext
        from unittest.mock import Mock
        with patch.object(measurement.platform,'system',return_value='FreeBSD'), \
                patch.object(measurement.os,'geteuid',return_value=0), \
                patch.object(acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                patch.object(acceptance,'stopped_observation',return_value={'ok':False}), \
                patch.object(measurement.subprocess,'run') as run, \
                patch.object(measurement,'collect') as collect:
            result=measurement.native_profile(use_native=True)
            self.assertEqual(result['failed_stage'],'initial_state')
            self.assertFalse(result['ok'])
            run.assert_not_called()
            collect.assert_not_called()


    def test_guarded_profiles_share_collector_boundaries_and_never_activate(self):
        from contextlib import ExitStack,nullcontext
        from unittest.mock import Mock
        import native_library
        import native_rc5_acceptance as acceptance
        import native_counter_shadow as counters
        import native_echo_shadow as echo
        import native_route_shadow as routes
        from passive_scope_shadow import cli_scope_fingerprint
        import native_echo
        import native_api_shadow as shadow
        sqm=measurement.sqm
        state=dict(ok=True,fingerprint='a'*64,limit_mbps=[155.,30.])
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        output='inet 192.0.2.4'
        route=cli_scope_fingerprint('pppoe0',names,output,(('pppoe0',''),)*3)
        for counter_native,echo_native,verify_full,paired,inverted in (
                (False,False,False,False,False),(True,False,False,False,False),
                (False,True,False,False,False),(True,True,False,False,False),
                (True,False,True,False,False),(True,False,True,True,False),
                (True,False,True,True,True),(True,True,True,True,True)):
            held=[]
            @contextmanager
            def hold(generation=None):
                if generation is not None:
                    self.assertEqual(generation,'generation')
                held.append(True)
                try:
                    yield 'generation'
                finally:
                    held.pop()
            gate=Mock()
            gate.hold.side_effect=hold
            native_reader=Mock()
            native_reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            def fixture_collect(**options):
                self.assertTrue(options['lean_poll'])
                self.assertTrue(options['compact_poll'])
                self.assertIs(options['paired'],paired)
                counter=options['verified_counter_source'] if verify_full else options['counter_source']
                with options['cycle_boundary']():
                    self.assertTrue(held)
                    self.assertEqual(counter(),(100,200))
                for _ in range(20):
                    with options['cycle_boundary']():
                        self.assertTrue(held)
                        self.assertEqual(counter(),(100,200))
                        self.assertEqual(options['probe_source'](),(10.,12.,14.))
                return dict(schema=1,ok=True,samples=20)
            rounds=Mock()
            rounds.collect.return_value=(10.,12.,14.)
            @contextmanager
            def library_fixture(data,digest,guard):
                self.assertTrue(held)
                guard()
                self.assertEqual(data,b'fixture')
                self.assertEqual(digest,native_library.digest(data))
                guard()
                yield Mock()
            def final_state(lease):
                # Initial state is outside the profile vendor boundary;
                # the final state must be observed under the original one.
                if acceptance.stopped_observation.call_count==2:
                    self.assertTrue(held)
                return state
            with ExitStack() as stack:
                for obj,name,kw in (
                    (measurement.platform,'system',dict(return_value='FreeBSD')),
                    (measurement.os,'geteuid',dict(return_value=0)),
                    (acceptance,'stopped_lease',dict(return_value=nullcontext(Mock()))),
                    (acceptance,'stopped_observation',dict(side_effect=final_state)),
                    (sqm,'IFACE',dict(new='pppoe0')),
                    (sqm,'TARGETS',dict(new=('1.1.1.1','8.8.8.8','9.9.9.9'))),
                    (sqm,'route_identity',dict(return_value=route)),
                    (routes,'cli_route',dict(return_value=('pppoe0',''))),
                    (sqm,'wan_interface_observation',dict(return_value='inet 192.0.2.4')),
                    (sqm,'run',dict(return_value='fixture')),
                    (sqm,'parse_counters',dict(return_value=(100,200))),
                    (sqm,'parse_counter_link',dict(return_value=(7,(100,200)))),
                    (sqm,'ping',dict(side_effect=lambda host:{'1.1.1.1':10.,'8.8.8.8':12.,'9.9.9.9':14.}[host])),
                    (echo,'FirewallEpoch',dict(return_value=gate)),
                    (native_echo,'freebsd_echo_transport',dict(return_value=nullcontext(Mock()))),
                    (native_echo,'EchoRounds',dict(return_value=rounds)),
                    (shadow,'read_source',dict(return_value=b'fixture')),
                    (native_library,'counter_library',dict(side_effect=library_fixture)),
                    (counters,'CounterReader',dict(return_value=native_reader)),
                    (measurement.subprocess,'run',dict(return_value=Mock())),
                    (measurement,'collect',dict(side_effect=fixture_collect))):
                    stack.enter_context(patch.object(obj,name,**kw))
                result=measurement.native_profile(use_native=False,native_counters=counter_native,native_echo=echo_native,verify_full=verify_full,paired=paired,reference_endpoint=inverted)
                if counter_native:
                    self.assertEqual(result['counter_cli_reads_including_final'],(1 if inverted else 2)*result['counter_cli_parity_checks'])
                self.assertEqual(result['source_cost']['replies_by_target'],[20]*3)
                self.assertEqual(result['source_cost']['counter_calls'],21)
                self.assertEqual(result['measurement_mode'],'guarded_native_pair' if inverted and echo_native else 'guarded_counter_reference' if inverted else 'guarded_counter_paired' if paired else 'guarded_counter_full' if verify_full else {(False,False):'guarded_cli',
                    (True,False):'guarded_counter',(False,True):'guarded_echo',
                    (True,True):'guarded_native'}[counter_native,echo_native])
                self.assertTrue(result['ok'],result)
                self.assertFalse(result['production_authorization'])
                self.assertFalse(result['native_backend_active'])
                self.assertEqual(result['probe_rounds'],20)
                self.assertEqual(result['native_counter_reads_including_final'],44 if inverted else 22 if counter_native else 0)
                self.assertEqual(result['counter_cli_parity_checks'],22 if verify_full else 4 if counter_native else 0)
                self.assertEqual(rounds.collect.call_count,20 if echo_native else 0)
                self.assertEqual(native_echo.freebsd_echo_transport.call_count,int(echo_native))
                self.assertEqual(native_library.counter_library.call_count,int(counter_native))
                measurement.subprocess.run.assert_not_called()
                # 21 measured boundaries, final boundary and setup guards.
                # Echo owns two additional guard calls and its separate
                # 2 setup + 40 per-round local address checks.
                guards=46+2*int(echo_native)+2*int(counter_native)
                self.assertEqual(gate.hold.call_args_list[0].args,())
                self.assertTrue(all(call.args==('generation',) for call in gate.hold.call_args_list[1:]))
                self.assertEqual(routes.cli_route.call_count,guards*3)
                self.assertEqual(sqm.wan_interface_observation.call_count,1+guards+42*int(echo_native))
            self.assertFalse(held)


    def test_explicit_lab_replacement_discards_all_calibration_and_old_source(self):
        from contextlib import nullcontext
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            old=v.collector
            old.prime(v.policy.rates)
            for _ in range(18):
                v.advance((.1,.1))
                last=old.poll(v.policy.rates)
            self.assertTrue(last.ready)
            old_counts=v.counts
            guard=Mock()
            fresh=measurement.lab_cli_replacement(old,v.policy.rates,
                counters=lambda:v.counts,probes=lambda:v.rtts,boundary=nullcontext,
                guard=guard,minimum_counters=old_counts)
            self.assertEqual(guard.call_count,2)
            self.assertTrue(old.retired)
            self.assertIsNone(old.previous)
            for action in (old.read_counters,old.probe_replies,
                           lambda:old.prime(v.policy.rates),lambda:old.poll(v.policy.rates),
                           lambda:old.quorum_check(v.policy.rates,None)):
                with self.assertRaises(ValueError):
                    action()
            self.assertEqual([len(b) for b in fresh.baseline],[0,0,0])
            self.assertEqual(len(fresh.quality),0)
            v.advance((1.,.5),(30.,32.,34.))
            sample=fresh.poll(v.policy.rates)
            self.assertEqual(sample.traffic,(1.,.5))
            self.assertFalse(sample.ready)
            self.assertFalse(sample.quality)
            self.assertIsNone(sample.raw)
            self.assertEqual(v.writes,[])

    def test_failed_lab_replacement_never_reopens_old_collector(self):
        from contextlib import nullcontext
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from virtual_regulation_fixture import Virtual
        for fault in ('counter','guard','route'):
            with TemporaryDirectory() as tmp:
                v=Virtual(tmp)
                old=v.collector
                old.prime(v.policy.rates)
                v.advance((.1,.1))
                old.poll(v.policy.rates)
                guard=Mock(side_effect=[None,ValueError('fixture')] if fault=='guard' else None)
                if fault=='route':
                    v.route='d'*64
                with self.assertRaises(ValueError):
                    measurement.lab_cli_replacement(old,v.policy.rates,
                        counters=lambda:(0,0) if fault=='counter' else v.counts,
                        probes=lambda:v.rtts,boundary=nullcontext,guard=guard,
                        minimum_counters=v.counts)
                self.assertTrue(old.retired)
                with self.assertRaises(ValueError):
                    old.poll(v.policy.rates)
                self.assertEqual(v.writes,[])


    def test_native_counter_failure_and_cli_replacement_use_separate_intervals(self):
        from contextlib import nullcontext
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from virtual_regulation_fixture import Virtual
        from native_counter_shadow import PinnedCounter,CounterEpochFault
        from trusted_measurements import Collector
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            reader=Mock()
            index=[7]
            reader.collect.side_effect=lambda _:dict(schema=1,ifindex=index[0],counters=list(v.counts))
            pinned=PinnedCounter(reader,'pppoe0',lambda:v.counts)
            old=Collector(v.reader,pinned,lambda:v.rtts,v.policy.identity,v.policy.route,v.policy.floors)
            old.prime(v.policy.rates)
            for _ in range(18):
                v.advance((.1,.1))
                old.poll(v.policy.rates)
            self.assertEqual([len(b) for b in old.baseline],[18,18,18])
            index[0]=8
            v.advance((.1,.1))
            with self.assertRaises(CounterEpochFault):
                old.poll(v.policy.rates)
            self.assertTrue(pinned.closed)
            high_water=v.counts
            fresh=measurement.lab_cli_replacement(old,v.policy.rates,
                counters=lambda:v.counts,probes=lambda:v.rtts,boundary=nullcontext,
                guard=lambda:None,minimum_counters=high_water)
            self.assertTrue(old.retired)
            v.advance((2.,1.))
            sample=fresh.poll(v.policy.rates)
            self.assertEqual(sample.traffic,(2.,1.))
            self.assertFalse(sample.ready)
            self.assertIsNone(sample.raw)
            self.assertEqual(v.writes,[])

    def test_replacement_cannot_lower_last_observed_counter_floor(self):
        from contextlib import nullcontext
        from tempfile import TemporaryDirectory
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            old=v.collector
            old.prime(v.policy.rates)
            v.advance((.1,.1))
            old.poll(v.policy.rates)
            with self.assertRaises(ValueError):
                measurement.lab_cli_replacement(old,v.policy.rates,
                    counters=lambda:(0,0),probes=lambda:v.rtts,boundary=nullcontext,
                    guard=lambda:None,minimum_counters=(0,0))
            self.assertTrue(old.retired)


    def test_mixed_profile_selection_refuses_invalid_modes_before_any_native_action(self):
        for options in (dict(use_native=True,native_echo=False),
                        dict(use_native=False,native_counters=1),
                        dict(use_native=False,native_echo='yes')):
            with patch.object(measurement.subprocess,'run') as run:
                with self.assertRaises(ValueError):
                    measurement.native_profile(**options)
                run.assert_not_called()


    def test_counter_coverage_tracks_adjacent_endpoints_not_current_read_only(self):
        from unittest.mock import Mock
        flags=Mock(side_effect=[True,False,True,True,False,False])
        coverage=measurement.CounterCoverage(flags)
        with self.assertRaises(ValueError):
            coverage.observe('full')
        coverage.prime()
        for kind in ('idle','full','full','low_demand','idle'):
            coverage.observe(kind)
        self.assertEqual(coverage.report(),dict(
            full=dict(both=1,previous_only=0,current_only=1,neither=0),
            idle=dict(both=0,previous_only=1,current_only=0,neither=1),
            low_demand=dict(both=0,previous_only=1,current_only=0,neither=0)))
        snapshot=coverage.report()
        snapshot['full']['both']=999
        self.assertEqual(coverage.report()['full']['both'],1)
        for invalid in (1,None,'true'):
            with self.assertRaises(ValueError):
                measurement.CounterCoverage(lambda:invalid).prime()

    def test_cli_profile_scope_matches_original_fingerprint_with_one_interface_read(self):
        from ipaddress import IPv4Address
        from unittest.mock import call
        sqm=measurement.sqm
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        output='pppoe0: flags=1\n inet 192.0.2.4 netmask 0xffffffff\n'
        local=IPv4Address('192.0.2.4').packed
        routes=['interface: pppoe0\ngateway: 192.0.2.1\n',
                'interface: pppoe0\n',
                'interface: pppoe0\ngateway: 192.0.2.2\n']
        with patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'TARGETS',names), \
                patch.object(sqm,'wan_interface_observation',return_value=output) as observe, \
                patch.object(sqm,'run',side_effect=routes+routes) as run:
            reference=sqm.route_identity()
            observe.reset_mock()
            run.reset_mock()
            measurement.check_cli_profile_scope('pppoe0',names,reference,local)
            observe.assert_called_once_with()
            self.assertEqual(run.call_args_list,[call('/sbin/route','-n','get','-inet',host)
                                                  for host in names])

    def test_cli_profile_scope_rejects_address_route_and_fingerprint_drift(self):
        from ipaddress import IPv4Address
        from passive_scope_shadow import cli_scope_fingerprint
        sqm=measurement.sqm
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        output='inet 192.0.2.4'
        local=IPv4Address('192.0.2.4').packed
        reference=cli_scope_fingerprint('pppoe0',names,output,(('pppoe0',''),)*3)
        for observed,route_row,expected_calls in (
                ('inet 192.0.2.5','interface: pppoe0',0),
                (output,'interface: igb0',1),
                (output,'interface: pppoe0\ngateway: 192.0.2.1',3),
                (output,'interface: pppoe0\ninterface: pppoe0',1)):
            with self.subTest(observed=observed,route_row=route_row), \
                    patch.object(sqm,'IFACE','pppoe0'),patch.object(sqm,'TARGETS',names), \
                    patch.object(sqm,'wan_interface_observation',return_value=observed), \
                    patch.object(sqm,'run',return_value=route_row) as run:
                with self.assertRaises(ValueError):
                    measurement.check_cli_profile_scope('pppoe0',names,reference,local)
                self.assertEqual(run.call_count,expected_calls)

class NativePairTests(unittest.TestCase):
    def test_virtual_pair_does_not_open_network_or_run_commands(self):
        import virtual_native_pair as pair
        with patch('socket.socket',side_effect=AssertionError), patch('subprocess.Popen',side_effect=AssertionError):
            result=pair.replay(500)
        self.assertEqual(result['simulated_echo_requests'],1500)
        self.assertEqual(result['stale_injected'],13)
        self.assertEqual(result['full']+result['telemetry']+result['transitions_discarded'],500)
        self.assertLess(result['reference_reads'],500)
        self.assertFalse(result['native_backend_active'])

    def test_busy_lease_is_distinct_from_failed_preflight(self):
        import native_rc5_acceptance as acceptance
        import native_echo_shadow as echo
        import native_counter_shadow as counters
        for error,reason in ((BlockingIOError(),'lifecycle_lock_busy'),(ValueError('secret'),'lease_preflight_failed')):
            with patch.object(measurement.platform,'system',return_value='FreeBSD'), \
                    patch.object(measurement.os,'geteuid',return_value=0), \
                    patch.object(acceptance,'stopped_lease',side_effect=error), \
                    patch.object(acceptance,'stopped_observation') as observe:
                for result in (measurement.native_profile(use_native=True,verify_full=True,paired=True,reference_endpoint=True),
                               echo.collect(10),counters.collect(20,compare=True),counters.collect_owner(10,2)):
                    self.assertFalse(result['ok'])
                    self.assertEqual(result['failure_code'],reason)
                    self.assertNotIn('secret',str(result))
                observe.assert_not_called()

    def test_cached_percentile_eviction_and_clear(self):
        window=measurement.trusted_measurements.BaselineWindow(3)
        window.extend([1.,2.,3.])
        self.assertEqual(window.percentile(),1.)
        window.append(4.)
        self.assertEqual(window.percentile(),2.)
        window.clear()
        with self.assertRaises(IndexError):
            window.percentile()
        window.append(12.)
        self.assertEqual(window.percentile(),12.)

    def test_no_partial_native_pair(self):
        for options in (dict(verify_full=True),dict(reference_endpoint=True),
                        dict(verify_full=True,paired=True),dict(verify_full=True,reference_endpoint=True)):
            with self.assertRaises(ValueError):
                measurement.native_profile(use_native=True,**options)

    def test_compare_rejects_changed_pin_before_probe(self):
        from contextlib import nullcontext
        import native_rc5_acceptance as acceptance
        with patch.object(measurement.platform,'system',return_value='FreeBSD'), \
                patch.object(measurement.os,'geteuid',return_value=0), \
                patch.object(acceptance,'stopped_lease',return_value=nullcontext()), \
                patch.object(acceptance,'stopped_observation',return_value=dict(ok=True,fingerprint='new')), \
                patch.object(measurement.sqm,'route_identity') as route:
            result=measurement.native_profile(use_native=False,_pin=[dict(ok=True,fingerprint='old')])
        self.assertEqual(result['failed_stage'],'comparison_scope')
        route.assert_not_called()

    def test_compare_uses_bounded_summary(self):
        def run(**options):
            pin=options['_pin']
            if not pin:
                pin.append('private')
            cost=20 if options['use_native'] else 40
            return dict(ok=True,samples=20,measurement_combined_cpu_ms=cost,
                observations=dict(full=15),counter_endpoint_coverage=dict(full=dict(both=15)),
                source_cost=dict(counter_cpu_ms=cost,probe_cpu_ms=cost),extra='private')
        with patch.object(measurement,'native_profile',side_effect=run):
            report=measurement.compare_profiles()
        self.assertTrue(report['ok'])
        self.assertEqual(report['combined_delta_ms_per_sample'],-1)
        self.assertNotIn('private',str(report))

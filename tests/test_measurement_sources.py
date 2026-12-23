"""Source ownership and retirement contracts, without live network or shaper."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import trusted_measurements as tm


class SourceOwnershipTests(unittest.TestCase):
    def test_owned_sources_retire_collector_and_stale_callbacks_even_on_error(self):
        counters=Mock(return_value=(1,2))
        probes=Mock(return_value=(10.,12.,14.))
        with self.assertRaisesRegex(RuntimeError,'fixture'):
            with tm.owned_sources(counters,probes) as pair:
                collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
                self.assertEqual(collector.read_counters(),(1,2))
                self.assertEqual(collector.probe_replies(),(10.,12.,14.))
                collector.baseline[0].append(10.)
                collector.previous=(1.,(1,2),(155000,30000))
                with self.assertRaises(ValueError):
                    pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
                raise RuntimeError('fixture')
        self.assertTrue(pair.closed)
        self.assertTrue(collector.retired)
        self.assertIsNone(collector.previous)
        self.assertEqual(len(collector.baseline[0]),0)
        for call in (pair.counters,pair.probes,collector.read_counters,collector.probe_replies):
            with self.assertRaises(ValueError):
                call()
        counters.assert_called_once()
        probes.assert_called_once()

    def test_cli_pair_pins_targets_and_preserves_caller_recovery_semantics(self):
        counters=Mock(side_effect=[ValueError('transient'),(3,4)])
        targets=('1.1.1.1','8.8.8.8','9.9.9.9')
        ping=Mock(side_effect=lambda target:float(target[0]))
        with tm.cli_sources(counters,targets,ping) as pair:
            with self.assertRaisesRegex(ValueError,'transient'):
                pair.counters()
            self.assertFalse(pair.closed)
            self.assertEqual(pair.counters(),(3,4))
            self.assertEqual(pair.probes(),(1.,8.,9.))
        self.assertTrue(pair.closed)
        for invalid in (list(targets),('1','1','2'),('1','2'),(1,2,3)):
            with self.assertRaises(ValueError):
                with tm.cli_sources(counters,invalid,ping):
                    self.fail('invalid target scope')


    def test_explicit_full_counter_bracket_is_owned_and_retired(self):
        counter=Mock(return_value=(1,2))
        verified=Mock(return_value=(3,4))
        with tm.owned_sources(counter,Mock(return_value=(1.,2.,3.)),
                              verified_counters=verified) as pair:
            collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
            self.assertEqual(collector.read_counters(),(1,2))
            self.assertEqual(collector.read_counters(verify=True),(3,4))
        for call in (pair.verified_counters,lambda:collector.read_counters(verify=True)):
            with self.assertRaises(ValueError):
                call()
        counter.assert_called_once()
        verified.assert_called_once()

    def test_full_brackets_prime_and_busy_samples_but_not_idle_fast_path(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            fast=Mock(side_effect=lambda:v.counts)
            full=Mock(side_effect=lambda:v.counts)
            with tm.owned_sources(fast,lambda:v.rtts,verified_counters=full) as pair:
                c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                    compact_poll=True,lean_idle=True,lean_demand=True)
                c.prime(v.policy.rates)
                full.assert_called_once()
                for _ in range(15):
                    v.advance((.1,.1))
                    sample=c.poll(v.policy.rates)
                self.assertTrue(sample.ready)
                before=full.call_count
                v.advance((.1,.1))
                sample=c.poll(v.policy.rates)
                self.assertIsInstance(sample.evidence,tm.IdleObservation)
                self.assertEqual(full.call_count,before)
                v.advance((190.,1.))
                sample=c.poll(v.policy.rates)
                self.assertNotIsInstance(sample.evidence,tm.IdleObservation)
                self.assertEqual(full.call_count,before+1)
                self.assertGreaterEqual(fast.call_count,2)

    def test_threshold_cache_tracks_rates_and_floors_at_float_boundaries(self):
        import math
        c=tm.Collector(Mock(),Mock(),Mock(),'a'*64,'b'*64,(31000,6000))
        for floors in ((31000,6000),(100000,12000)):
            c.floors=floors
            for rates in ((155000,30000),(90000,14000),(155000,30000)):
                for check,formula in ((c.idle_traffic,lambda r,f:min(.05*r,.10*f)/1000),
                        (c.low_demand_traffic,lambda r,f:.90*max(.05*r,min(.60*r,.50*f))/1000)):
                    for i in range(2):
                        pair=[0.,0.]
                        pair[i]=formula(rates[i],floors[i])
                        self.assertFalse(check(pair,rates))
                        pair[i]=math.nextafter(pair[i],0.)
                        self.assertTrue(check(pair,rates))
                        pair[i]=-1.
                        self.assertFalse(check(pair,rates))

    def test_unbracketed_idle_to_full_reanchors_without_emitting_or_learning(self):
        from tempfile import TemporaryDirectory
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            rates=v.policy.rates
            with tm.owned_sources(lambda:v.counts,lambda:v.rtts,verified_counters=lambda:v.counts) as pair:
                c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                    compact_poll=True,lean_idle=True,lean_demand=True)
                c.prime(rates)
                for _ in range(16):
                    v.advance((.1,.1))
                    sample=c.poll(rates)
                self.assertIsInstance(sample.evidence,tm.IdleObservation)
                previous=[list(b) for b in c.baseline]
                v.advance((190.,1.))
                self.assertIsNone(c.poll(rates,previous_bracketed=False))
                self.assertEqual(previous,[list(b) for b in c.baseline])
                self.assertFalse(c.recent or c.quality)
                self.assertEqual(c.previous[1],v.counts)
                v.advance((80.,1.))
                sample=c.poll(rates)
                self.assertIsInstance(sample.evidence,tm.Evidence)
                self.assertAlmostEqual(sample.traffic[0],80.)
                self.assertFalse(sample.quality)
                self.assertEqual(v.writes,[])
                with self.assertRaises(ValueError):
                    c.poll(rates,force_full=True,previous_bracketed=False)
                with self.assertRaises(ValueError):
                    c.poll(rates,previous_bracketed=0)

    def test_typed_source_fault_immediately_retires_both_paths_and_calibration(self):
        from broker_policy import CounterEpochFault,ProbeEpochFault
        for kind in ('counter','verified','probe'):
            with self.subTest(kind=kind):
                counters=Mock(return_value=(1,2))
                verified=Mock(return_value=(1,2))
                probes=Mock(return_value=(10.,12.,14.))
                fault=ProbeEpochFault('echo_transport') if kind=='probe' else CounterEpochFault('native_read')
                failing={'counter':counters,'verified':verified,'probe':probes}[kind]
                failing.side_effect=fault
                with tm.owned_sources(counters,probes,verified_counters=verified) as pair:
                    collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
                    collector.baseline[0].append(10.)
                    collector.previous=(1.,(1,2),(155000,30000))
                    call={'counter':collector.read_counters,
                          'verified':lambda:collector.read_counters(verify=True),
                          'probe':collector.probe_replies}[kind]
                    with self.assertRaises(type(fault)) as caught:
                        call()
                    self.assertIs(caught.exception,fault)
                    self.assertTrue(pair.closed and collector.retired)
                    self.assertIsNone(collector.previous)
                    self.assertEqual(len(collector.baseline[0]),0)
                    for callback in (pair.counters,pair.verified_counters,pair.probes,
                                     collector.read_counters,collector.probe_replies):
                        with self.assertRaises(ValueError):
                            callback()
                    self.assertEqual(sum(m.call_count for m in (counters,verified,probes)),1)
                self.assertTrue(pair.closed)

    def test_light_poll_preserves_typed_fault_instead_of_masking_it(self):
        from broker_policy import CounterEpochFault
        from tempfile import TemporaryDirectory
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            fast=Mock(side_effect=lambda:v.counts)
            with tm.owned_sources(fast,lambda:v.rtts,verified_counters=lambda:v.counts) as pair:
                c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                    compact_poll=True,lean_idle=True,lean_demand=True)
                c.prime(v.policy.rates)
                for _ in range(15):
                    v.advance((.1,.1))
                    self.assertIsNotNone(c.poll(v.policy.rates))
                self.assertTrue(c.was_idle)
                v.advance((.1,.1))
                fault=CounterEpochFault('native_epoch')
                fast.side_effect=fault
                with self.assertRaises(CounterEpochFault) as caught:
                    c.poll(v.policy.rates)
                self.assertIs(caught.exception,fault)
                self.assertTrue(pair.closed and c.retired)
                self.assertIsNone(c.previous)

    def test_retired_epochs_do_not_retain_source_pair_or_collector(self):
        import weakref
        for _ in range(128):
            with tm.owned_sources(lambda:(1,2),lambda:(10.,12.,14.)) as pair:
                collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
                escaped=collector.read_counters
                ref=weakref.ref(pair)
                self.assertEqual(escaped(),(1,2))
            self.assertIsNone(pair._collector)
            self.assertIsNone(collector.counters)
            self.assertIsNone(collector.probes)
            self.assertIsNone(collector.verified_counters)
            del pair
            self.assertIsNone(ref())
            with self.assertRaises(ValueError):
                escaped()
            with self.assertRaises(ValueError):
                collector.check_route()
            with self.assertRaises(ValueError):
                collector._state((155000,30000),route_before=False,route_after=False)

    def test_closed_pair_does_not_keep_collector_alive(self):
        import weakref
        with tm.owned_sources(lambda:(1,2),lambda:(10.,12.,14.)) as pair:
            collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
            ref=weakref.ref(collector)
        del collector
        self.assertIsNone(ref())
        self.assertTrue(pair.closed)

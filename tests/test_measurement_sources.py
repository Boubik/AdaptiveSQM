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
        self.assertIsNone(pair._collector)
        for key in ('reader','clock','counters','probes','verified_counters','counter_bracketed'):
            self.assertIsNone(getattr(collector,key))
        pair.retire()
        collector.retire()
        with self.assertRaises(ValueError):
            collector.check_route()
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


    def test_strict_provenance_refuses_unverified_prime_and_retired_callback(self):
        from tempfile import TemporaryDirectory
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            for flag in (False,1,None):
                with tm.owned_sources(lambda:v.counts,lambda:v.rtts,
                                      counter_bracketed=lambda:flag) as pair:
                    c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                                     require_verified_intervals=True)
                    with self.assertRaisesRegex(ValueError,'Unverified counter endpoint'):
                        c.prime(v.policy.rates)
                    self.assertIsNone(c.previous)
                with self.assertRaises(ValueError):
                    pair.counter_bracketed()

    def test_strict_interval_never_promotes_previous_unbracketed_telemetry(self):
        from tempfile import TemporaryDirectory
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from virtual_regulation_fixture import Virtual
        with TemporaryDirectory() as tmp:
            v=Virtual(tmp)
            flag=False
            def fast():
                nonlocal flag
                flag=False
                return v.counts
            def verified():
                nonlocal flag
                flag=True
                return v.counts
            probes=Mock(side_effect=lambda:v.rtts)
            with tm.owned_sources(fast,probes,verified_counters=verified,
                                  counter_bracketed=lambda:flag) as pair:
                c=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                    compact_poll=True,lean_idle=True,lean_demand=True,require_verified_intervals=True)
                c.prime(v.policy.rates)
                for _ in range(15):
                    v.advance((.1,.1))
                    sample=c.poll(v.policy.rates)
                    self.assertIs(c.previous_verified,True)
                self.assertTrue(sample.ready)
                v.advance((.1,.1))
                self.assertIsInstance(c.poll(v.policy.rates).evidence,tm.IdleObservation)
                self.assertIs(c.previous_verified,False)
                before=probes.call_count
                v.advance((190.,1.))
                with self.assertRaisesRegex(ValueError,'Unverified counter interval'):
                    c.poll(v.policy.rates)
                self.assertEqual(probes.call_count,before)
                self.assertIsNone(c.previous)
                self.assertIsNone(c.previous_verified)
                self.assertFalse(any(len(b) for b in c.baseline))
                # Explicit fresh prime is necessary; no stale sample survives.
                c.prime(v.policy.rates)
                v.advance((1.,1.))
                self.assertIsInstance(c.poll(v.policy.rates).evidence,tm.Evidence)
                self.assertIs(c.previous_verified,True)

    def test_provenance_policy_requires_explicit_source(self):
        with tm.owned_sources(Mock(),Mock()) as pair:
            with self.assertRaisesRegex(ValueError,'Invalid counter provenance policy'):
                pair.collector(Mock(),'a'*64,'b'*64,(31000,6000),require_verified_intervals=True)


    def test_generic_source_revocation_inside_callback_rejects_return_value(self):
        for method,value in (('counters',(1,2)),('verified_counters',(1,2)),
                             ('probes',(10.,12.,14.)),('counter_bracketed',True)):
            with self.subTest(method=method):
                callbacks={k:Mock(return_value=v) for k,v in (
                    ('counters',(1,2)),('verified_counters',(1,2)),
                    ('probes',(10.,12.,14.)),('counter_bracketed',True))}
                with tm.owned_sources(**callbacks) as pair:
                    collector=pair.collector(Mock(),'a'*64,'b'*64,(31000,6000))
                    def revoke():
                        pair.retire()
                        return value
                    callbacks[method].side_effect=revoke
                    with self.assertRaises(ValueError):
                        getattr(pair,method)()
                    self.assertTrue(pair.closed)
                    self.assertTrue(collector.retired)
                    for name in callbacks:
                        with self.assertRaises(ValueError):
                            getattr(pair,name)()
                callbacks[method].assert_called_once()
                self.assertEqual(sum(m.call_count for m in callbacks.values()),1)

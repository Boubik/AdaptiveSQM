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

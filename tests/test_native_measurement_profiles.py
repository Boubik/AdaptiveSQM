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

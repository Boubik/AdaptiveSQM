"""Reproduce a second transaction before the next CLI rule reference."""
import unittest
from unittest.mock import patch
from test_beta11 import commit,sim


class RateEpoch(unittest.TestCase):
    def test_previous_rate_uses_cli_before_native_read(self):
        def previous(f):
            w=f.adapter.window
            live,*rest=w.anchor
            w.anchor=((live[0],(200.,40.8),live[2]),*rest)
        for age in (5,22,32):
            result=commit(age,previous)
            self.assertEqual(result['calls']['ipfw'],31)
            self.assertEqual(result['stats']['extra_native'],0)

    def test_unknown_kernel_rate_still_blocks(self):
        def drift(f):
            batch=f.adapter.window.shaper.shaper
            original=batch.collect
            def wrong(*a,**kw):
                _,queues,fq=original(*a,**kw)
                return (200000000,41200000),queues,fq
            batch.collect=wrong
        with patch.object(sim.sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'Native bandwidth differs'):
                commit(5,drift)

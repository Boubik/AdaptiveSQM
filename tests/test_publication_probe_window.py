"""Exact incremental summary parity and bounded lifetime."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import virtual_probe_publication as fixture
from isolated_telemetry import PublicationProbeWindow
import adaptive_sqm as sqm


class PublicationProbeWindowTests(unittest.TestCase):
    def test_exact_reference_every_row_and_eviction(self):
        ref=sqm.ProbeTelemetry()
        win=PublicationProbeWindow()
        self.assertEqual(win.summary(),ref.summary())
        for row in fixture.trace():
            ref.add(dict(zip(sqm.TARGETS,row)))
            win.add(row)
            self.assertEqual(win.summary(),ref.summary())
            self.assertLessEqual(len(win._rows),120)
            self.assertEqual(len(win._edges),len(win._rows)-1)
            self.assertEqual(sum(map(len,win._edges)),len(win._ordered))
            self.assertLessEqual(len(win._ordered),357)

    def test_missing_does_not_bridge_and_zero_is_valid(self):
        win=PublicationProbeWindow()
        for row in ((0.,None,None),(None,None,None),(40.,None,None)):
            win.add(row)
        self.assertIsNone(win.summary()['rtt_variation_ms'])
        win.add((40.,None,None))
        self.assertEqual(win.summary()['rtt_variation_ms'],0.)
        self.assertFalse(win.summary()['increase_allowed'])

    def test_invalid_input_does_not_mutate_window(self):
        win=PublicationProbeWindow()
        win.add((10.,20.,30.))
        before=win.summary()
        for bad in (None,[1.,2.],[1.,2.,True],[1.,float('nan'),3.],
                    [1.,2.,float('inf')],[1.,2.,10**400],['1',2.,3.]):
            with self.assertRaises(ValueError):
                win.add(bad)
            self.assertEqual(win.summary(),before)

    def test_equal_edges_still_advance_loss_history(self):
        ref=sqm.ProbeTelemetry()
        win=PublicationProbeWindow()
        for row in ([(8.,10.,11.)]*250+[(None,None,None)]*130+
                    [(10.,None,11.),(8.,None,11.)]*150+[(9.,10.,11.)]*130):
            ref.add(dict(zip(sqm.TARGETS,row)))
            win.add(row)
            self.assertEqual(win.summary(),ref.summary())
            self.assertEqual(len(win._ordered),sum(map(len,win._edges)))

    def test_benchmark_digest(self):
        self.assertTrue(fixture.run()['match'])

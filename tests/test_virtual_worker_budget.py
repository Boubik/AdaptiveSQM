"""Control decisions and state must survive removal of unused diagnostics."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import virtual_worker_budget as budget
from sqm_controller import Controller


class WorkerBudgetTests(unittest.TestCase):
    def test_full_and_lean_control_trace_exactly_match(self):
        row=budget.run()
        self.assertTrue(row['match'])
        self.assertGreater(row['lean']['decisions'],0)
        self.assertGreater(row['full']['diagnostic_rows'],0)
        self.assertEqual(row['lean']['diagnostic_rows'],0)

    def test_lean_does_not_compute_diagnostic_history(self):
        ctl=Controller((40.,8.),(300.,60.),diagnostic_history=False)
        with patch.object(ctl,'observe_diagnostics',side_effect=AssertionError('unused history')):
            for i in range(1,31):
                ctl.step(float(i),(200.,41.),(.1,.1),.2,True,.2,True)
        self.assertEqual(len(ctl.hist),30)
        self.assertEqual(len(ctl.telemetry),0)
        self.assertEqual(ctl.metrics,{})
        with self.assertRaises(ValueError):
            Controller((40.,8.),(300.,60.),diagnostic_history=1)

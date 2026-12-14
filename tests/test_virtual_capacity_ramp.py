"""Synthetic benchmark controls, not physical throughput claims."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_capacity_ramp import ramp,RATES,CAPS


class RampTests(unittest.TestCase):
    def test_idle_does_not_increase(self):
        row=ramp(0,60,loaded=False)
        self.assertEqual(row['writes'],0)
        self.assertEqual(row['final_mbps'],[155.,30.])

    def test_loaded_directions_have_verified_gains_with_bounded_rates(self):
        for i in (0,1):
            with self.subTest(direction=i):
                row=ramp(i,120)
                self.assertGreater(row['confirmed_gains'],0)
                self.assertGreater(row['final_mbps'][i],RATES[i]/1000)
                self.assertLessEqual(row['final_mbps'][i],CAPS[i]/1000)
                self.assertEqual(row['final_mbps'][1-i],RATES[1-i]/1000)

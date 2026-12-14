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


    def test_faster_success_only_policy_reaches_both_caps_earlier(self):
        for i in (0,1):
            with self.subTest(direction=i):
                old=ramp(i,900,gain_retry=20)
                new=ramp(i,900,gain_retry=8)
                self.assertIsNotNone(old['cap_reached_second'])
                self.assertIsNotNone(new['cap_reached_second'])
                self.assertLess(new['cap_reached_second'],old['cap_reached_second'])
                self.assertEqual(new['final_mbps'],old['final_mbps'])
                self.assertEqual(new['confirmed_gains'],old['confirmed_gains'])
                self.assertTrue(new['settled'])
                self.assertTrue(old['settled'])
                print('Synthetic ramp:',old['direction'],
                      '20s cooldown:',old['cap_reached_second'],
                      '8s cooldown:',new['cap_reached_second'])

    def test_experimental_retry_does_not_change_idle_policy(self):
        self.assertEqual(ramp(0,60,loaded=False,gain_retry=8)['writes'],0)

    def test_failed_gain_retains_original_backoff(self):
        from virtual_regulation_fixture import Virtual,LocalClient
        from virtual_capacity_ramp import FLOORS
        import tempfile
        for retry in (20,8):
            with self.subTest(retry=retry), tempfile.TemporaryDirectory() as tmp:
                v=Virtual(tmp,rates=RATES,floors=FLOORS,caps=CAPS)
                client=LocalClient(rates=RATES,floors=FLOORS,caps=CAPS,gain_retry=retry)
                cycle=v.cycle(client,lambda:None)
                cycle.start()
                for second in range(1,100):
                    v.advance((.5,.2) if second<=16 else (150.,.2))
                    cycle.step()
                self.assertEqual(v.writes,[(0,159.65),(0,155.)])
                self.assertEqual(client.engine.ctl.last_result,None)
                self.assertGreater(client.engine.ctl.blocked_until[0],300)
                self.assertEqual(client.engine.ctl.retry_delay[0],600)

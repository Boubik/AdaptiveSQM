import unittest
from scripts.compare_fq_codel import compare


def trials():
    return [dict(arm=arm,pair=i//2+1,plan_sha256='a'*64,direction='both',capacity='changing',
                 restored=True,seconds=101,idle_ms=10,loaded_ms=list(range(11,111))+[None]
                 if arm=='A' else [12]*101,writes=int(arm=='B'),queue_resets=None,cpu_pct=2,
                 settled_s=5 if arm=='B' else None,down_mbps=90+i,up_mbps=20)
            for i,arm in enumerate('ABBAAB')]


class Comparison(unittest.TestCase):
    def test_matched(self):
        outcome=compare(trials())
        delta=outcome['adaptive_minus_static']
        self.assertEqual(delta['p99_excess_ms']['median'],-97)
        self.assertEqual(delta['p95_excess_ms']['median'],-93)
        self.assertAlmostEqual(delta['loss_pct']['median'],-100/101)
        self.assertEqual(delta['down_mbps'],dict(n=3,median=1,minimum=-1,maximum=1))
        self.assertIsNone(delta['queue_resets']['median'])
        self.assertEqual(delta['settled_s']['n'],0)

    def test_reject(self):
        for change in (dict(arm='B'),dict(restored=False),dict(plan_sha256='b'*64),
                       dict(direction='up'),dict(pair=3),dict(loaded_ms=[None]*101),
                       dict(writes=True),dict(cpu_pct=float('nan')),dict(seconds=99)):
            rows=trials()
            rows[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                compare(rows)
        with self.assertRaises(ValueError):
            compare(trials()[:4])

import json
import math
from collections import deque
from pathlib import Path
import statistics
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
sys.path.insert(0,str(ROOT/'scripts'))
import adaptive_sqm as sqm
import controller_replay as replay
import native_controller_replay as native


class ControllerReplayTests(unittest.TestCase):
    def test_exact_extracted_controller_matches_all_traces(self):
        scope=dict(math=math,statistics=statistics,deque=deque)
        exec(compile(replay.computation_source(ROOT/'sqm_controller.py'),
                     '<trusted-controller>','exec'),scope)
        counts={}
        for name,rows in replay.cases():
            a=sqm.Controller((40.,8.),(300.,60.))
            b=scope['Controller']((40.,8.),(300.,60.))
            rates=(200.,41.)
            count=0
            for seq,row in enumerate(rows,1):
                sample=replay.validate_sample(replay.make_sample(seq,rates,row),seq)
                left=replay.advance(a,sample)
                right=replay.advance(b,sample)
                self.assertEqual(left,right)
                if left['decision']:
                    i,new,_=left['decision']
                    rates=tuple(new if j==i else v for j,v in enumerate(rates))
                    count+=1
            counts[name]=count
        self.assertEqual(counts['idle'],0)
        self.assertGreater(counts['upload_congestion'],0)
        self.assertGreater(counts['download_congestion'],0)
        self.assertGreater(counts['upward_probe'],0)
        self.assertEqual(counts['missing_rtt'],0)
        self.assertEqual(counts['mixed_congestion'],0)

    def test_reject_malformed_samples(self):
        sample=replay.make_sample(1,(200.,41.),(1.,1.,.4,.4,True,True))
        for changes in (dict(sequence=2),dict(sequence=True),dict(schema=True),
                        dict(ready=1),dict(traffic=[1.,float('nan')]),dict(rates=[0.,1.]),
                        dict(raw=None),dict(delay=-1),dict(command='no')):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replay.validate_sample(dict(sample,**changes),1)

    def test_bootstrap_compiles_and_does_not_include_native_writer(self):
        source=native.child_source()
        compile(source,'<sandbox-child>','exec')
        self.assertNotIn('def write_rate(',source)
        self.assertNotIn('def run(',source)
        self.assertNotIn('/sbin/ipfw',source)

    def test_root_identity_refused(self):
        with patch.object(native.os,'geteuid',return_value=0):
            with self.assertRaises(ValueError): native.probe(0,1,False)
        with patch.object(native.os,'geteuid',return_value=1000):
            with self.assertRaises(ValueError): native.probe(65534,65534,False)

"""Compare optimized classifier with immutable pre-optimization logic."""
from random import Random
import statistics
import unittest
from unittest.mock import patch

from sqm_controller import Controller


def reference_classify(self, now, rates, ready):
    """Attribute elevated RTT only to contemporaneous loaded directions."""
    recent=self.window(now, 4.5)
    medium=self.window(now, 12.5)
    long=self.window(now, 30.)
    extended=self.window(now,120.)
    out=[]
    for i in range(2):
        fast=recent[-3:]
        severe=[x for x in fast if x[2]>=self.severe[i] and self.loaded(x,i,rates)]
        high=[x for x in recent if x[3] is not None and x[3]>=self.high and x[2]>=self.high and self.loaded(x,i,rates)]
        bursts=[x for x in medium if x[2]>=self.severe[i] and self.loaded(x,i,rates)]
        chronic=[x for x in long if x[2]>=self.high and self.loaded(x,i,rates)]
        prolonged=[x for x in extended if x[2]>=self.high and self.loaded(x,i,rates)]
        # Require recent evidence, even for a long-window trigger. Counts
        # cannot be accumulated forever, nor across a write/reset/gap.
        active=bool(recent and self.loaded(recent[-1],i,rates) and recent[-1][2]>=self.high)
        kind=None
        if active and len(severe)>=2:
            kind='severe'
        elif ready and active and len(bursts)>=3:
            kind='repeated_spikes'
        elif ready and active and len(high)>=3:
            kind='sustained'
        elif ready and active and len(chronic)>=6 and len(chronic)>=.25*len(long):
            kind='chronic'
        elif ready and active and len(extended)>=30 and len(prolonged)>=12 and len(prolonged)>=.15*len(extended):
            kind='chronic_long'
        if kind:
            relevant=[x for x in medium if x[2]>=self.high and self.loaded(x,i,rates)]
            score=statistics.median(x[1][i]/rates[i] for x in relevant)
            out.append((i,kind,score))
    return out


class CongestionParityTests(unittest.TestCase):
    def test_randomized_irregular_histories_and_threshold_boundaries(self):
        rng=Random(261215)
        for _ in range(4000):
            rates=(rng.choice((.5,5.,155.,999.)),rng.choice((.1,1.,30.,500.)))
            floors=tuple(v*.2 for v in rates)
            ctl=Controller(floors,(None,None))
            at=0.
            for _ in range(rng.randrange(0,121)):
                at+=rng.choice((.2,.5,1.,1.3,2.,2.5))
                traffic=tuple(v*rng.choice((0.,.049,.05,.099,.1,.3,.6,.9,1.)) for v in rates)
                raw=rng.choice((0.,20.,29.999,30.,49.999,50.,59.999,60.,80.))
                filtered=rng.choice((None,0.,29.999,30.,50.,80.))
                ctl.hist.append((at,traffic,raw,filtered))
            now=at+rng.choice((0.,.1,4.5,4.501,12.5,120.))
            ready=rng.choice((True,False))
            self.assertEqual(ctl.classify(now,rates,ready),reference_classify(ctl,now,rates,ready))

    def test_clean_or_idle_current_sample_skips_all_long_windows(self):
        ctl=Controller((40.,8.),(None,None))
        for traffic,delay in (((195.,1.),2.),((.1,.1),80.)):
            ctl.hist.clear()
            for i in range(1,120):
                ctl.hist.append((i,(195.,1.),80.,80.))
            ctl.hist.append((120,traffic,delay,delay))
            with patch.object(ctl,'window',wraps=ctl.window) as windows:
                self.assertEqual(ctl.classify(120,(200.,41.),True),[])
                windows.assert_called_once_with(120,4.5)

    def test_severe_trigger_does_not_scan_30_or_120_second_windows(self):
        ctl=Controller((40.,8.),(None,None))
        for i in range(1,121):
            ctl.hist.append((i,(195.,1.),80.,80.))
        expected=reference_classify(ctl,120,(200.,41.),False)
        with patch.object(ctl,'window',wraps=ctl.window) as windows:
            self.assertEqual(ctl.classify(120,(200.,41.),False),expected)
            self.assertEqual([call.args[1] for call in windows.call_args_list],[4.5,12.5])

"""No host networking. Exercise the real broker and durable receipt with virtual I/O."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_beta11 import prime
from test_native_backend import Fixture, sqm


class Fourteen(unittest.TestCase):
    def scenario(self,reason='probe_quorum_lost',persistent=False,drift=False):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp)/'recovery.json')
            f.baseline()
            f.execute(203000)
            f.now+=2
            def dropped(route):
                if len(f.writes)==2:
                    if drift:
                        f.live=(f.live[0],(198.,40.),f.live[2])
                    raise sqm.WANInterrupted('synthetic',reason)
                f.online(route)
            f.reader.verify_online=dropped
            with patch.object(sqm,'verify_online',side_effect=dropped if persistent else f.online) as retry:
                if persistent or drift or reason!='probe_quorum_lost':
                    with self.assertRaises((ValueError,sqm.WANInterrupted)):
                        f.execute(200000,2,recover_freshness=True)
                    self.assertTrue(f.policy.closed)
                    self.assertEqual(len(sqm.read_recovery(f.path)['allowed']),2)
                else:
                    f.execute(200000,2,recover_freshness=True)
                    journal=sqm.read_recovery(f.path)
                    self.assertEqual(journal['allowed'],[[200.,40.]])
                    self.assertNotIn('unconfirmed_increase',journal)
                self.assertEqual(retry.call_count,int(not drift and reason=='probe_quorum_lost'))
                self.assertEqual(f.writes,[(0,203.),(0,200.)])

    def test_return(self): self.scenario()
    def test_persistent(self): self.scenario(persistent=True)
    def test_route(self): self.scenario('route_changed')
    def test_drift(self): self.scenario(drift=True)

    def test_forced_budget(self):
        old,now=[prime.bracket(True,True,compact=True,adaptive=True,paired_gain=x) for x in (False,True)]
        self.assertEqual(old[1:],now[1:])
        self.assertEqual(now[0],dict(ipfw=6,route=6,ifconfig=2,netstat=2,ping=3))
        self.assertEqual(sum(old[0].values()),26)

    def test_clock(self):
        from types import SimpleNamespace
        for lead,expected in ((.28,.72),(.29,1.)):
            c=SimpleNamespace(previous=(0.,),paired_gain=True,compact_commit=True)
            c.acquisition_lead=(c.previous,lead)
            t=[0.]
            prime.runtime.wait_next(c,lambda:False,lambda:t[0],lambda s:t.__setitem__(0,t[0]+s))
            self.assertAlmostEqual(t[0],expected)

"""Offline metadata-only passive measurement tests."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
from passive_rtt import HandshakeRTT,MAX_PENDING,MAX_SAMPLES


class PassiveRTTTests(unittest.TestCase):
    def key(self,n):
        return n.to_bytes(16,'big')

    def test_matches_direction_sequence_wrap_and_aggregates(self):
        p=HandshakeRTT()
        a,b=self.key(1),self.key(2)
        p.observe(0.,a,'syn',2**32-1)
        p.observe(.01,a,'syn_ack',1)
        p.observe(.02,b,'syn',123)
        p.observe(.03,a,'syn_ack',0)
        p.observe(.06,b,'syn_ack',124)
        result=p.summary(.06)
        self.assertEqual(result,dict(schema=1,source='passive_tcp_handshake',
            samples=2,median_ms=35.,p90_ms=40.,saturated=False))
        self.assertNotIn('flow',result)

    def test_retransmits_and_duplicates_never_create_second_sample(self):
        p=HandshakeRTT()
        a,b=self.key(1),self.key(2)
        p.observe(0.,a,'syn',5)
        p.observe(.01,a,'syn',5)
        p.observe(.02,a,'syn_ack',6)
        p.observe(.03,b,'syn',10)
        p.observe(.04,b,'syn_ack',11)
        p.observe(.05,b,'syn_ack',11)
        p.observe(.06,b,'syn',10)
        p.observe(.07,b,'syn_ack',11)
        self.assertEqual(p.summary(.07)['samples'],1)

    def test_stale_or_unmatched_replies_and_expired_aggregates(self):
        p=HandshakeRTT()
        a,b=self.key(1),self.key(2)
        p.observe(0.,a,'syn',8)
        p.observe(2.1,a,'syn_ack',9)
        p.observe(3.,b,'syn',10)
        p.observe(3.02,b,'syn_ack',11)
        p.observe(6.,a,'syn_ack',9)
        self.assertEqual(p.summary(6.)['samples'],1)
        self.assertIsNone(p.summary(13.03)['median_ms'])

    def test_overflow_discards_window_and_blocks_until_ttl(self):
        p=HandshakeRTT(capacity=1)
        a,b=self.key(1),self.key(2)
        p.observe(0.,a,'syn',1)
        p.observe(.01,a,'syn_ack',2)
        p.observe(.02,b,'syn',3)
        self.assertEqual(p.summary(.02)['samples'],0)
        self.assertTrue(p.summary(.02)['saturated'])
        p.observe(.03,b,'syn_ack',4)
        self.assertFalse(p.summary(5.03)['saturated'])
        p.observe(5.04,b,'syn',5)
        p.observe(5.05,b,'syn_ack',6)
        self.assertEqual(p.summary(5.05)['samples'],1)

    def test_bounded_aggregates_and_explicit_reset(self):
        p=HandshakeRTT(capacity=MAX_PENDING)
        for i in range(MAX_SAMPLES+10):
            t=i*.01
            p.observe(t,self.key(i),'syn',1)
            p.observe(t+.005,self.key(i),'syn_ack',2)
        self.assertEqual(p.summary(3.)['samples'],MAX_SAMPLES)
        p.reset()
        self.assertEqual(p.summary(0.)['samples'],0)

    def test_invalid_metadata_and_clock_regression(self):
        p=HandshakeRTT()
        a=self.key(1)
        for at,key,kind,num in ((True,a,'syn',1),(float('nan'),a,'syn',1),
                (0.,'secret','syn',1),(0.,a,'ack',1),(0.,a,'syn',True),
                (0.,a,'syn',2**32),(0.,b'bad','syn',1)):
            with self.subTest(kind=kind,num=num),self.assertRaises(ValueError):
                p.observe(at,key,kind,num)
        p.observe(1.,a,'syn',1)
        with self.assertRaisesRegex(ValueError,'clock regressed'):
            p.observe(.5,a,'syn_ack',2)
        p.observe(2.,a,'syn_ack',2)
        self.assertEqual(p.summary(2.)['samples'],0)

    def test_discontinuity_discards_old_rtt_and_requires_new_associations(self):
        p=HandshakeRTT()
        a,b=self.key(1),self.key(2)
        p.observe(0.,a,'syn',1)
        p.observe(.01,a,'syn_ack',2)
        p.observe(.02,b,'syn',3)
        self.assertEqual(p.freshness(.03)['recent_samples'],1)
        self.assertAlmostEqual(p.freshness(.03)['latest_age_seconds'],.02)
        self.assertEqual(p.freshness(2.1)['recent_samples'],0)
        p.discontinuity(2.2)
        p.observe(2.3,b,'syn_ack',4)
        self.assertEqual(p.summary(2.3)['samples'],0)
        self.assertTrue(p.freshness(2.3)['saturated'])
        p.observe(7.21,b,'syn_ack',4)
        self.assertIsNone(p.freshness(7.21)['latest_age_seconds'])
        p.observe(7.22,b,'syn',3)
        p.observe(7.23,b,'syn_ack',4)
        self.assertEqual(p.freshness(7.23)['recent_samples'],1)

    def test_invalid_capacity(self):
        for capacity in (0,True,MAX_PENDING+1):
            with self.assertRaises(ValueError):
                HandshakeRTT(capacity=capacity)


    def test_recent_projection_excludes_old_samples_without_advancing_clock(self):
        p=HandshakeRTT()
        p.observe(0.,self.key(1),'syn',1)
        p.observe(.1,self.key(1),'syn_ack',2)
        p.observe(3.,self.key(2),'syn',1)
        p.observe(3.01,self.key(2),'syn_ack',2)
        self.assertEqual(p.project_recent(3.1),dict(samples=1,median_ms=10.,p90_ms=10.))
        self.assertEqual(p.summary(3.01)['samples'],2)
        self.assertEqual(p.project_recent(5.02),dict(samples=0,median_ms=None,p90_ms=None))
        self.assertEqual(p.freshness(3.02)['recent_samples'],1)

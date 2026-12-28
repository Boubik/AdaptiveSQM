from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import broker_evidence as ev

SOURCE='a'*64
ROUTE='b'*64
LIVE=((10000,10001),(200.,41.),(('down',),('up',)))


class BrokerEvidenceTests(unittest.TestCase):
    def reader(self,source=None,live=None,route=None,online=None,clock=None):
        return ev.Reader(source or Mock(return_value=SOURCE),
                         live or Mock(return_value=LIVE),
                         route or Mock(return_value=ROUTE),
                         online or Mock(),clock or Mock(return_value=10.))

    def test_identity_encoding_compatibility(self):
        import hashlib
        import json
        for value in (LIVE,{'z':1,'a':['č',True,None]}):
            data=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
            self.assertEqual(ev.fingerprint(value),hashlib.sha256(data.encode('ascii')).hexdigest())
        with self.assertRaises(ValueError): ev.fingerprint(float('nan'))
        for ids in ((1,True),(1,1),(0,1),(1,65536),([],1)):
            with self.assertRaises(ValueError): ev.snapshot_fields((ids,*LIVE[1:]))

    def test_collect_brackets_quorum_and_returns_integer_rates(self):
        events=[]
        def source(): events.append('source'); return SOURCE
        def route(): events.append('route'); return ROUTE
        def snapshot(): events.append('snapshot'); return LIVE
        def online(r): events.append('quorum'); self.assertEqual(r,ROUTE)
        reader=self.reader(source,snapshot,route,online)
        evidence=reader.collect()
        self.assertEqual(events,['source','source','route','snapshot','quorum','snapshot','route','source'])
        self.assertEqual(evidence.rates,(200000,41000))
        self.assertEqual(evidence.route,ROUTE)
        self.assertTrue(evidence.quorum)
        self.assertEqual(evidence.measured_at,10.)

    def test_reject_changed_sources_route_identity_and_rates(self):
        for kwargs in (
                dict(source=Mock(side_effect=[SOURCE,SOURCE,'c'*64])),
                dict(route=Mock(side_effect=[ROUTE,'c'*64])),
                dict(live=Mock(side_effect=[LIVE,((10002,10001),LIVE[1],LIVE[2])])),
                dict(live=Mock(side_effect=[LIVE,(LIVE[0],(199.,41.),LIVE[2])])),
                dict(live=Mock(side_effect=[LIVE,(LIVE[0],LIVE[1],(('foreign',),('up',)))]))):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                self.reader(**kwargs).collect()

    def test_no_quorum_or_stale_evidence_fails_closed(self):
        with self.assertRaises(RuntimeError):
            self.reader(online=Mock(side_effect=RuntimeError('no quorum'))).collect()
        for clock in (Mock(side_effect=[10.,12.01]),Mock(side_effect=[10.,9.])):
            with self.assertRaises(ValueError): self.reader(clock=clock).collect()

    def test_only_coherent_positive_freshness_overrun_has_retryable_type(self):
        with self.assertRaises(ev.EvidenceFreshnessExpired):
            self.reader(clock=Mock(side_effect=[10.,12.01])).collect()
        for value in (9.,float('nan'),float('inf')):
            with self.subTest(value=value),self.assertRaises(ValueError) as caught:
                self.reader(clock=Mock(side_effect=[10.,value])).collect()
            self.assertNotIsInstance(caught.exception,ev.EvidenceFreshnessExpired)

    def test_invalid_snapshot_rate_and_id(self):
        for live in (
                ((1,1),LIVE[1],LIVE[2]),((0,1),LIVE[1],LIVE[2]),
                (LIVE[0],(float('nan'),1.),LIVE[2]),
                (LIVE[0],(2000.001,1.),LIVE[2]),
                (LIVE[0],(10.0005,1.),LIVE[2]),
                (LIVE[0],(1500.5,1.),LIVE[2]),
                (LIVE[0],(True,1.),LIVE[2])):
            with self.subTest(live=live),self.assertRaises(ValueError):
                ev.snapshot_fields(live)

    def test_configuration_fingerprint_is_part_of_identity(self):
        a=self.reader().collect()
        b=self.reader(source=Mock(return_value='c'*64)).collect()
        self.assertNotEqual(a.identity,b.identity)

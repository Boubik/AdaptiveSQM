import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import broker_policy as broker

SESSION='a'*64
IDENTITY='b'*64
ROUTE='c'*64


class BrokerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now=10.

    def policy(self,active=True):
        return broker.Policy(SESSION,IDENTITY,ROUTE,(200000,40000),(40000,8000),(300000,60000),
                             active=active,clock=lambda:self.now)

    def frame(self,**changes):
        row=dict(schema=1,session=SESSION,sequence=1,operation='set_rate',direction='down',rate_kbit=195000)
        row.update(changes)
        return json.dumps(row).encode('ascii')

    def evidence(self,**changes):
        row=dict(identity=IDENTITY,route=ROUTE,rates=(200000,40000),measured_at=self.now,quorum=True)
        row.update(changes)
        return broker.Evidence(**row)

    def test_high_rate_fractional_proposal_refused_before_authorization(self):
        for rate in (1500001,1504500,2000001):
            p=broker.Policy(SESSION,IDENTITY,ROUTE,(1500000,40000),
                            (300000,8000),(2000000,60000),active=True,clock=lambda:self.now)
            with self.assertRaises(ValueError):
                p.precheck(self.frame(rate_kbit=rate))
            self.assertTrue(p.closed)
            self.assertIsNone(p.pending)
        p=broker.Policy(SESSION,IDENTITY,ROUTE,(1500000,40000),
                        (300000,8000),(2000000,60000),active=True,clock=lambda:self.now)
        self.assertEqual(p.precheck(self.frame(rate_kbit=1505000))['rate_kbit'],1505000)

    def test_valid_intent_and_verified_commit(self):
        p=self.policy()
        i=p.authorize(self.frame(),self.evidence())
        self.assertEqual(i.previous,(200000,40000))
        self.assertEqual(i.desired,(195000,40000))
        self.assertEqual(p.rates,i.previous)
        p.commit(self.evidence(rates=i.desired))
        self.assertEqual(p.rates,i.desired)
        self.assertIsNone(p.pending)

    def test_arbitrary_commands_ids_and_paths_rejected(self):
        for extra in (dict(operation='exec'),dict(command='/sbin/pfctl'),dict(id=1),
                      dict(path='/conf/config.xml'),dict(direction='any'),dict(rate_kbit='200000;id'),
                      dict(rate_kbit=True),dict(rate_kbit=1.5),dict(schema=True),
                      dict(sequence=True),dict(session='wrong'),dict(sequence=2),
                      dict(quorum=True),dict(identity=IDENTITY)):
            p=self.policy()
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                p.authorize(self.frame(**extra),self.evidence())
            self.assertTrue(p.closed)
            self.assertIsNone(p.pending)

    def test_duplicate_oversize_nonascii_and_nested(self):
        for frame in (b'{}',b' '*513,b'\xff',self.frame().replace(b'"schema": 1',b'"schema": 1, "schema": 1'),
                      self.frame(rate_kbit={'nested':1}),self.frame(rate_kbit=float('nan'))):
            with self.assertRaises((ValueError,UnicodeError)): broker.decode(frame)

    def test_observe_bounds_steps_and_noop(self):
        for active,rate in ((False,195000),(True,10000),(True,300001),(True,210000),(True,160000),(True,200000)):
            p=self.policy(active)
            with self.assertRaises(ValueError): p.authorize(self.frame(rate_kbit=rate),self.evidence())
            self.assertTrue(p.closed)

    def test_only_independent_fresh_native_evidence(self):
        for fields in (dict(identity='d'*64),dict(route='d'*64),dict(rates=(200001,40000)),
                       dict(quorum=False),dict(quorum=1),dict(measured_at=7.),dict(measured_at=11.),
                       dict(measured_at=float('nan'))):
            p=self.policy()
            with self.assertRaises(ValueError): p.authorize(self.frame(),self.evidence(**fields))
            self.assertTrue(p.closed)

    def test_expired_evidence_is_typed_only_when_other_authority_is_valid(self):
        p=self.policy()
        with self.assertRaises(broker.EvidenceFreshnessExpired):
            p.verify(self.evidence(measured_at=7.),p.rates,self.now)
        p.verify(self.evidence(measured_at=8.),p.rates,self.now)
        for changes in (dict(identity='d'*64),dict(route='d'*64),
                        dict(rates=(199000,40000)),dict(quorum=False)):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError) as caught:
                    p.verify(self.evidence(measured_at=7.,**changes),p.rates,self.now)
                self.assertIs(type(caught.exception),ValueError)
        for at in (11.,float('nan'),float('inf')):
            with self.assertRaises(ValueError) as caught:
                p.verify(self.evidence(measured_at=at),p.rates,self.now)
            self.assertIs(type(caught.exception),ValueError)

    def test_pending_write_and_failed_verification_close_session(self):
        p=self.policy()
        pending=p.authorize(self.frame(),self.evidence())
        with self.assertRaises(ValueError): p.commit(self.evidence())
        self.assertEqual(p.pending,pending)
        self.assertEqual(p.rates,pending.previous)
        self.assertTrue(p.closed)
        with self.assertRaises(ValueError): p.authorize(self.frame(),self.evidence())

    def test_replay_flood_and_cooldown(self):
        for advance,sequence in ((.1,2),(.5,2),(2.,1)):
            self.now=10.
            p=self.policy()
            pending=p.authorize(self.frame(),self.evidence())
            p.commit(self.evidence(rates=pending.desired))
            self.now+=advance
            with self.assertRaises(ValueError):
                p.authorize(self.frame(sequence=sequence,rate_kbit=190000),self.evidence(rates=pending.desired))
            self.assertTrue(p.closed)

    def test_disconnect_preserves_uncommitted_intent(self):
        p=self.policy()
        pending=p.authorize(self.frame(),self.evidence())
        p.close()
        self.assertEqual(p.pending,pending)
        with self.assertRaises(ValueError): p.commit(self.evidence(rates=pending.desired))

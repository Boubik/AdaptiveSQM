import sys
from pathlib import Path
import unittest
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
sys.path.insert(0,str(ROOT/'scripts'))
import sqm_controller as sqm
import controller_channel as c
import controller_client as client
import native_controller_channel as native


class ChannelTests(unittest.TestCase):
    def engine(self):
        return c.Engine(sqm.Controller((40.,8.),(300.,60.)),
                        native.RATES,native.FLOORS,native.CAPS)

    def sample(self,seq,quorum=True):
        return native.sample(seq,native.RATES,(195.,1.,.5,.5,True,True),quorum)

    def pending(self):
        e=self.engine()
        for seq in range(1,6):
            p=e.step(self.sample(seq))
        self.assertIsNotNone(p['decision'])
        self.assertIsNone(e.ctl.probe)
        return e,p

    def test_trusted_increase_gate_is_directional_and_does_not_fake_ack(self):
        e=self.engine()
        for seq in range(1,6):
            row=dict(self.sample(seq),increase_allowed=[False,True])
            self.assertIsNone(e.step(row)['decision'])
        self.assertIsNone(e.pending)
        self.assertIsNone(e.ctl.probe)
        self.assertEqual(e.rates,native.RATES)
        p=e.step(dict(self.sample(6),increase_allowed=[True,False]))
        self.assertEqual(p['decision'][0],0)
        self.assertIsNotNone(e.pending)
        self.assertIsNone(e.ctl.probe)

    def test_worker_requalifies_after_bad_quality_before_increase(self):
        e=self.engine()
        for seq in range(1,6):
            row=dict(self.sample(seq),quality=seq!=5)
            self.assertIsNone(e.step(row)['decision'])
        for seq in range(6,10):
            self.assertIsNone(e.step(self.sample(seq))['decision'])
        self.assertEqual(e.step(self.sample(10))['decision'][0],0)

    def test_increase_gate_shape_is_strict(self):
        for value in (True,[1,False],[True],[True,False,True],None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                c.sample(dict(self.sample(1),increase_allowed=value),1)

    def test_learned_ceiling_can_only_revoke_launch_hints(self):
        e=self.engine()
        e.ctl.learned_hint=[220.,45.]
        row=lambda seq,ceiling:dict(self.sample(seq),traffic=[.1,.1],learned_ceiling=ceiling)
        e.step(row(1,[230000,45000]))
        self.assertEqual(e.ctl.learned_hint,[220.,45.])
        e.step(row(2,[219999,None]))
        self.assertEqual(e.ctl.learned_hint,[None,None])
        e.step(row(3,[230000,50000]))
        self.assertEqual(e.ctl.learned_hint,[None,None])
        e=self.engine()
        e.ctl.learned_hint=[220.,45.]
        e.step(dict(self.sample(1,False),learned_ceiling=[None,45000]))
        self.assertEqual(e.ctl.learned_hint,[None,45.])

    def test_learned_ceiling_shape_bounds_and_wire_budget(self):
        for value in (None,True,[True,None],[None],[None,2000001],
                      [1000001,None],[None,None,None],['220000',None]):
            with self.assertRaises(ValueError):
                c.sample(dict(self.sample(1),learned_ceiling=value),1)
        e=self.engine()
        with self.assertRaisesRegex(ValueError,'outside session bounds'):
            e.step(dict(self.sample(1),learned_ceiling=[300001,None]))
        self.assertTrue(e.closed)
        cl=client.Client(Mock(),native.RATES,native.FLOORS,native.CAPS)
        cl.exchange=Mock()
        with self.assertRaises(ValueError):
            cl.step(dict(self.sample(1),learned_ceiling=[None,7999]))
        cl.exchange.assert_not_called()
        row=dict(self.sample(1),sequence=c.MAX_SEQUENCE,at=999999999.1234567,
            rates=[2000000,2000000],traffic=[99999.123456789,99999.123456789],
            raw=59999.123456789,delay=59999.123456789,learned_ceiling=[2000000,2000000],
            gain_state='rollback',increase_allowed=[False,False])
        self.assertLessEqual(len(c.encode(row)),512)

    def test_trusted_gain_state_shape_is_strict(self):
        for value in (None,True,1,[],{},'confirmed','arbitrary'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                c.sample(dict(self.sample(1),gain_state=value),1)

    def test_trusted_gain_state_cannot_invent_worker_probe(self):
        e=self.engine()
        with self.assertRaisesRegex(ValueError,'gain epoch mismatch'):
            e.step(dict(self.sample(1),gain_state='confirm'))
        self.assertTrue(e.closed)
        self.assertIsNone(e.pending)
        self.assertIsNone(e.ctl.probe)

    def test_no_probe_until_verified_acknowledgement(self):
        e,p=self.pending()
        d=p['decision']
        rates=list(native.RATES)
        rates[d[0]]=d[1]
        result=e.acknowledge(dict(schema=1,kind='applied',sequence=5,rates=rates))
        self.assertEqual(result['kind'],'acknowledged')
        self.assertEqual(e.rates,rates)
        self.assertIsNone(e.pending)
        self.assertIsNotNone(e.ctl.probe)

    def test_wrong_ack_or_new_sample_closes_pending_session(self):
        for action in ('wrong_rates','wrong_sequence','next_sample'):
            e,p=self.pending()
            with self.assertRaises(ValueError):
                if action=='next_sample': e.step(self.sample(6))
                else:
                    rates=list(native.RATES)
                    if action=='wrong_sequence': rates[p['decision'][0]]=p['decision'][1]
                    e.acknowledge(dict(schema=1,kind='applied',sequence=4 if action=='wrong_sequence' else 5,rates=rates))
            self.assertTrue(e.closed)
            self.assertIsNone(e.ctl.probe)

    def test_missing_quorum_recovery_and_long_gap(self):
        e=self.engine()
        for seq in range(1,5):
            self.assertIsNone(e.step(self.sample(seq,False))['decision'])
        self.assertIsNone(e.step(self.sample(5))['decision'])
        self.assertEqual(len(e.ctl.hist),0)
        self.assertIsNone(e.step(self.sample(6))['decision'])
        self.assertEqual(len(e.ctl.hist),1)
        with self.assertRaises(ValueError): e.step(dict(self.sample(7),at=13.))
        self.assertTrue(e.closed)
        e=self.engine()
        for seq in range(1,5): e.step(self.sample(seq,False))
        with self.assertRaises(ValueError): e.step(self.sample(5,False))

    def test_reject_untrusted_proposal_shapes_and_reason_direction(self):
        for decision in ([True,205000,'increase_down'],[0,300001,'increase_down'],
                         [0,205000,'increase_up'],[0,205000,'rollback_probe_congestion'],
                         [0,200000,'increase_down'],[1,39000,'exec']):
            row=dict(schema=1,kind='proposal',sequence=1,decision=decision,state='a'*64)
            with self.assertRaises(ValueError):
                c.proposal(row,1,native.RATES,native.FLOORS,native.CAPS)

    def test_client_refuses_proposal_without_quorum(self):
        s=Mock()
        cl=client.Client(s,native.RATES,native.FLOORS,native.CAPS)
        cl.exchange=Mock(return_value=dict(schema=1,kind='proposal',sequence=1,
                        decision=[0,205000,'increase_down'],state='a'*64))
        with self.assertRaises(ValueError): cl.step(self.sample(1,False))
        self.assertTrue(cl.closed)
        s.close.assert_called_once()

    def test_client_refuses_worker_proposals_outside_trusted_gate_and_envelope(self):
        for decision,changes in (
            ([0,205000,'increase_down'],dict(increase_allowed=[False,True])),
            ([0,205000,'increase_down'],dict(gain_state='hold')),
            ([0,205001,'increase_down'],{}),
            ([1,42231,'increase_up'],{}),
            ([0,169999,'decrease_down_severe'],{}),
            ([0,195000,'rollback_probe_congestion'],dict(gain_state='idle'))):
            with self.subTest(decision=decision,changes=changes):
                sock=Mock()
                cl=client.Client(sock,native.RATES,native.FLOORS,native.CAPS)
                cl.exchange=Mock(return_value=dict(schema=1,kind='proposal',sequence=1,
                    decision=decision,state='a'*64))
                with self.assertRaises(ValueError):
                    cl.step(dict(self.sample(1),**changes))
                self.assertTrue(cl.closed)
                self.assertIsNone(cl.pending)
                self.assertEqual(cl.sequence,0)
                self.assertEqual(cl.rates,native.RATES)
                sock.close.assert_called_once()

    def test_client_accepts_exact_envelope_and_does_not_block_reduction(self):
        for decision,changes in (
            ([0,205000,'increase_down'],dict(increase_allowed=[True,False],gain_state='idle')),
            ([0,170000,'decrease_down_severe'],dict(increase_allowed=[False,False])),
            ([0,195000,'rollback_probe_congestion'],dict(increase_allowed=[False,False],gain_state='rollback'))):
            cl=client.Client(Mock(),native.RATES,native.FLOORS,native.CAPS)
            cl.exchange=Mock(return_value=dict(schema=1,kind='proposal',sequence=1,
                decision=decision,state='a'*64))
            cl.step(dict(self.sample(1),**changes))
            self.assertEqual(cl.pending,tuple(decision))
            self.assertFalse(cl.closed)

    def test_client_reply_frame_rejected_from_header_before_payload(self):
        import socket
        import struct
        left,right=socket.socketpair()
        with left,right:
            right.sendall(struct.pack('!H',513))
            cl=client.Client(left,native.RATES,native.FLOORS,native.CAPS)
            with self.assertRaisesRegex(ValueError,'frame length'):
                cl.step(self.sample(1))
            self.assertTrue(cl.closed)
            self.assertIsNone(cl.pending)

    def test_client_disconnect_after_verified_write_does_not_retry(self):
        s=Mock()
        cl=client.Client(s,native.RATES,native.FLOORS,native.CAPS)
        cl.exchange=Mock(side_effect=[dict(schema=1,kind='proposal',sequence=1,
                            decision=[0,205000,'increase_down'],state='a'*64),EOFError()])
        cl.step(self.sample(1))
        with self.assertRaises(EOFError): cl.acknowledge_verified([205000,41000])
        self.assertTrue(cl.closed)
        self.assertEqual(cl.pending,(0,205000,'increase_down'))
        with self.assertRaises(ValueError): cl.acknowledge_verified([205000,41000])
        self.assertEqual(cl.exchange.call_count,2)

    def test_broker_commit_precedes_ack_and_ack_failure_never_replays(self):
        import tempfile
        import broker_journal
        import broker_policy
        import controller_bridge
        for fail in (False,True):
            with tempfile.TemporaryDirectory() as tmp, broker_journal.Journal(tmp) as store:
                p=broker_policy.Policy('a'*64,'b'*64,'c'*64,tuple(native.RATES),
                    tuple(native.FLOORS),tuple(native.CAPS),active=True,clock=lambda:10.)
                backend=native.VirtualBackend(store,p)
                backend.now=10.
                cl=client.Client(Mock(),native.RATES,native.FLOORS,native.CAPS)
                cl.pending=(0,205000,'increase_down')
                def ack(rates):
                    self.assertEqual(backend.commits,1)
                    self.assertIsNone(store.load())
                    self.assertEqual(rates,[205000,41000])
                    if fail: raise EOFError('ack lost')
                    return {'ok':True}
                cl.acknowledge_verified=Mock(side_effect=ack)
                if fail:
                    with self.assertRaises(EOFError):
                        controller_bridge.commit_pending(cl,p,backend)
                    self.assertTrue(cl.closed and p.closed)
                    with self.assertRaises(ValueError):
                        controller_bridge.commit_pending(cl,p,backend)
                else:
                    self.assertEqual(controller_bridge.commit_pending(cl,p,backend),{'ok':True})
                self.assertEqual(backend.rates,(205000,41000))
                self.assertEqual(backend.commits,1)
                cl.acknowledge_verified.assert_called_once()

    def test_bridge_refuses_stale_evidence_without_ack_or_journal(self):
        import tempfile
        import broker_journal
        import broker_policy
        import controller_bridge
        with tempfile.TemporaryDirectory() as tmp, broker_journal.Journal(tmp) as store:
            p=broker_policy.Policy('a'*64,'b'*64,'c'*64,tuple(native.RATES),
                tuple(native.FLOORS),tuple(native.CAPS),active=True,clock=lambda:10.)
            backend=native.VirtualBackend(store,p)
            backend.now=1.
            cl=client.Client(Mock(),native.RATES,native.FLOORS,native.CAPS)
            cl.pending=(0,205000,'increase_down')
            cl.acknowledge_verified=Mock()
            with self.assertRaises(ValueError): controller_bridge.commit_pending(cl,p,backend)
            self.assertTrue(cl.closed and p.closed)
            self.assertEqual(backend.rates,tuple(native.RATES))
            self.assertIsNone(store.load())
            cl.acknowledge_verified.assert_not_called()

    def test_nonfinite_wire_numbers_and_oversized_measurement_integers(self):
        for value in (b'NaN',b'Infinity',b'-Infinity',b'1e999',b'-1e999'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                c.decode(b'{"value":'+value+b'}')
        for field in ('at','raw','delay','traffic'):
            e=self.engine()
            value=[10**400,1.] if field=='traffic' else 10**400
            with self.subTest(field=field),self.assertRaises(ValueError):
                e.step(dict(self.sample(1),**{field:value}))
            self.assertTrue(e.closed)
            self.assertIsNone(e.pending)

    def test_malformed_wire_proposals_close_client_without_pending(self):
        import json
        row=dict(schema=1,kind='proposal',sequence=1,
                 decision=[0,205000,'increase_down'],state='a'*64)
        variants=[]
        for field in row:
            missing=dict(row)
            del missing[field]
            variants.append(json.dumps(missing).encode('ascii'))
        for field,values in (
                ('schema',(True,2,None,[],{})),
                ('kind',('applied',None,[],{})),
                ('sequence',(0,2,True,1.5,None,10**400)),
                ('decision',([True,205000,'increase_down'],
                   [0,10**400,'increase_down'],[0,205000,'increase_up'],
                   [0,205000,'rollback_probe_congestion'],[2,205000,'increase_down'],
                   [0,205000,{}],[0,205000],[],True,{})),
                ('state',('',None,[],{},'A'*64,'a'*65))):
            for value in values:
                variants.append(json.dumps(dict(row,**{field:value})).encode('ascii'))
        variants.extend((b'{"schema":1,"schema":1}',b'{"x":NaN}',
                         b'{"x":1e999}',b'not JSON',b'x'*513,b''))
        for raw in variants:
            with self.subTest(raw=raw[:80]):
                sock=Mock()
                cl=client.Client(sock,native.RATES,native.FLOORS,native.CAPS)
                cl.exchange=Mock(side_effect=lambda _row:c.decode(raw))
                with self.assertRaises(ValueError):
                    cl.step(self.sample(1))
                self.assertTrue(cl.closed)
                self.assertIsNone(cl.pending)
                self.assertEqual(cl.rates,native.RATES)
                self.assertEqual(cl.sequence,0)
                sock.close.assert_called_once()

    def test_native_plan_requires_both_full_and_lean_worker_cases(self):
        from unittest.mock import patch
        with patch.object(native.os,'geteuid',return_value=0), \
                patch.object(native,'run_case',return_value={'match':True}), \
                patch.object(native,'custom_settings_case',side_effect=[
                    {'match':True},{'match':True,'revocation_verified':True}]) as custom:
            row=native.probe(1,1,True)
        self.assertTrue(row['ok'])
        self.assertTrue(row['cases']['lean_worker_hint_revocation']['revocation_verified'])
        self.assertEqual(custom.call_count,2)
        self.assertEqual(custom.call_args.kwargs,{'lean':True})
        with patch.object(native.os,'geteuid',return_value=0), \
                patch.object(native,'run_case',return_value={'match':True}), \
                patch.object(native,'custom_settings_case',side_effect=[
                    {'match':True},ValueError('fixture')]):
            self.assertFalse(native.probe(1,1,True)['ok'])

    def test_strict_frame_and_bootstrap(self):
        for value in (b'{"schema":1,"schema":1}',b'x'*513):
            with self.assertRaises(ValueError): c.decode(value)
        compile(native.child_source(),'<channel-child>','exec')


    def test_clean_rollback_keeps_hint_only_until_next_broker_ceiling(self):
        for ceiling in ([220000,45000],[None,45000]):
            e=self.engine()
            e.ctl.learned_hint=[220.,45.]
            for seq in range(1,6):
                p=e.step(dict(self.sample(seq),learned_ceiling=[220000,45000],
                              gain_state='idle',increase_allowed=[True,False]))
            self.assertEqual(p['decision'],[0,205000,'increase_down'])
            e.acknowledge(dict(schema=1,kind='applied',sequence=5,rates=[205000,native.RATES[1]]))
            p=e.step(dict(self.sample(6),rates=list(e.rates),traffic=[.1,.1],
                          gain_state='rollback',learned_ceiling=[220000,45000]))
            self.assertEqual(p['decision'],[0,200000,'rollback_probe_trusted_evidence_lost'])
            e.acknowledge(dict(schema=1,kind='applied',sequence=6,rates=list(native.RATES)))
            self.assertEqual(e.ctl.learned_hint,[220.,45.])
            p=e.step(dict(self.sample(7),traffic=[.1,.1],gain_state='idle',
                          learned_ceiling=ceiling,increase_allowed=[False,False]))
            self.assertIsNone(p['decision'])
            self.assertEqual(e.ctl.learned_hint,[220. if ceiling[0] else None,45.])
            e.step(dict(self.sample(8),traffic=[.1,.1],gain_state='idle',
                        learned_ceiling=[230000,45000],increase_allowed=[False,False]))
            self.assertEqual(e.ctl.learned_hint,[220. if ceiling[0] else None,45.])

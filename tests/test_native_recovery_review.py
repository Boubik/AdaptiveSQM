"""Read-only recovery review; use real persistent and inventory fixtures."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_recovery_review as review
import adaptive_sqm as sqm
from test_setup import config,live


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.evidence=sqm.reload_evidence(config(),live(),None,'route')
        self.snapshot=((10000,10001),(200.,41.),(('a',),('b',)))
        self.journal=dict(schema=1,route='route',
            identity=sqm.normalized((self.snapshot[0],self.snapshot[2])),
            binding_token='legacy',initial=[210.,45.],allowed=[[205.,42.]],
            probe_targets=list(sqm.TARGETS))

    def assess(self):
        return review.assess(self.journal,self.evidence,self.snapshot)

    def test_external_reset_is_reviewable_not_restored(self):
        result=self.assess()
        self.assertEqual(result['current_mbps'],[200.,41.])
        self.assertEqual(result['last_authorized_mbps'],[205.,42.])
        self.assertEqual(result['binding_policy'],'legacy_names')

    def test_pending_or_unrecognized_receipt_refused(self):
        for changes in (dict(allowed=[[205.,42.],[210.,42.]]),
                        dict(unconfirmed_increase={}),dict(suspended=True)):
            with self.subTest(changes=changes):
                original=self.journal
                self.journal=dict(original,**changes)
                with self.assertRaisesRegex(ValueError,'unsettled'):
                    self.assess()
                self.journal=original

    def test_route_binding_targets_or_native_signature_changed(self):
        for key,val in (('route','other'),('binding_token','other'),
                        ('probe_targets',[]),('identity',[])):
            with self.subTest(key=key):
                original=self.journal[key]
                self.journal[key]=val
                with self.assertRaises(ValueError):
                    self.assess()
                self.journal[key]=original

    def test_configured_rate_mismatch_or_normal_recovery_refused(self):
        self.evidence['rates_mbps']=[155.,30.]
        with self.assertRaisesRegex(ValueError,'snapshot_not_configured'):
            self.assess()
        self.evidence['rates_mbps']=[200.,41.]
        self.journal['allowed']=[[200.,41.]]
        with self.assertRaisesRegex(ValueError,'normal_recovery'):
            self.assess()

    def test_two_matching_observations_and_online_quorum_required(self):
        data=(self.journal,self.evidence,self.snapshot,{'rc':'fixture'})
        read=Mock(return_value=data)
        guard,online,wait=Mock(),Mock(),Mock()
        result=review.stable_review(read,guard,online,wait)
        self.assertTrue(result['identity_matches'])
        self.assertEqual(read.call_count,2)
        wait.assert_called_once_with(30)
        online.assert_called_once_with('route')
        self.assertEqual(guard.call_count,3)
        online.side_effect=ValueError('no quorum')
        with self.assertRaises(ValueError):
            review.stable_review(read,guard,online,wait)

    def test_changed_config_or_journal_during_wait_refused(self):
        data=(self.journal,self.evidence,self.snapshot,{'rc':'fixture'})
        for i in (0,1,3):
            changed=list(copy.deepcopy(data))
            changed[i]['changed']=True
            with self.subTest(index=i),self.assertRaisesRegex(ValueError,'review_state_changed'):
                review.stable_review(Mock(side_effect=[data,tuple(changed)]),
                                     Mock(),Mock(),Mock())


    def retirement_fixture(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state=Path(tmp.name)
        sqm.atomic_json(state/'recovery.json',self.journal)
        observation=(self.journal,self.evidence,self.snapshot,{'rc':'fixture'})
        token=review.review_token(observation)
        return state,observation,token

    def test_explicit_retirement_archives_before_removing_active_receipt(self):
        state,observation,token=self.retirement_fixture()
        with patch.object(sqm,'write_rate') as writer:
            name=review.retire_reviewed(state,observation,token,token,
                Mock(return_value=observation),Mock())
            writer.assert_not_called()
        self.assertFalse((state/'recovery.json').exists())
        self.assertEqual(sqm.read_recovery(state/name/'recovery.json'),self.journal)
        self.assertEqual((state/name).stat().st_mode&0o777,0o700)
        self.assertFalse(sqm.bounded_private_json(state/name/'review.json',16384)['automatic'])

    def test_wrong_token_leaves_active_receipt_and_no_archive(self):
        state,observation,token=self.retirement_fixture()
        with self.assertRaisesRegex(ValueError,'confirmation_changed'):
            review.retire_reviewed(state,observation,token,'0'*64,
                Mock(return_value=observation),Mock())
        self.assertEqual(list(state.iterdir()),[state/'recovery.json'])

    def test_late_drift_keeps_active_receipt_and_private_archive(self):
        state,observation,token=self.retirement_fixture()
        changed=list(copy.deepcopy(observation))
        changed[3]['rc']='changed'
        with self.assertRaisesRegex(ValueError,'review_state_changed'):
            review.retire_reviewed(state,observation,token,token,
                Mock(side_effect=[observation,tuple(changed)]),Mock())
        self.assertEqual(sqm.read_recovery(state/'recovery.json'),self.journal)
        archive=next(state.glob('recovery-retired-*'))
        self.assertEqual(sqm.read_recovery(archive/'recovery.json'),self.journal)

    def test_archive_write_failure_never_removes_active_receipt(self):
        state,observation,token=self.retirement_fixture()
        with patch.object(sqm,'atomic_json',side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                review.retire_reviewed(state,observation,token,token,
                    Mock(return_value=observation),Mock())
        self.assertEqual(sqm.read_recovery(state/'recovery.json'),self.journal)

    def test_final_guard_failure_never_removes_active_receipt(self):
        state,observation,token=self.retirement_fixture()
        guard=Mock(side_effect=[None,None,ValueError('lease lost')])
        with self.assertRaisesRegex(ValueError,'lease lost'):
            review.retire_reviewed(state,observation,token,token,
                Mock(return_value=observation),guard)
        self.assertEqual(sqm.read_recovery(state/'recovery.json'),self.journal)

    def test_archive_not_overwritten_on_later_review(self):
        state,observation,token=self.retirement_fixture()
        old=state/'recovery-retired-existing'
        old.mkdir()
        (old/'recovery.json').write_text('old')
        name=review.retire_reviewed(state,observation,token,token,
            Mock(return_value=observation),Mock())
        self.assertNotEqual(name,old.name)
        self.assertEqual((old/'recovery.json').read_text(),'old')


    def test_settled_initial_receipt_archived_without_shaper_write(self):
        self.journal['initial']=[200.,41.]
        self.journal['allowed']=[[200.,41.]]
        self.assertEqual(self.assess()['recovery_kind'],'settled_initial')
        state,observation,token=self.retirement_fixture()
        with patch.object(sqm,'write_rate') as writer:
            name=review.retire_reviewed(state,observation,token,token,
                Mock(return_value=observation),Mock())
            writer.assert_not_called()
        self.assertFalse((state/'recovery.json').exists())
        self.assertEqual(sqm.read_recovery(state/name/'recovery.json'),self.journal)
        self.assertEqual(sqm.bounded_private_json(state/name/'review.json',16384)['reason'],
                         'administrator_accepted_settled_initial')

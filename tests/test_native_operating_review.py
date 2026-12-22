"""Stopped promotion planning, with all native mutation/reads mocked."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import native_operating_review as review
import supervised_runtime as runtime
from test_setup import config,live


class OperatingReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'operating-rates.json'
        self.data=config()
        self.binding=sqm.binding_from_plan(sqm.setup_plan(sqm.persistent_shaper(self.data),live()))
        self.snapshot=((10000,10001),(200.,41.),(('down',),('up',)))
        self.source='a'*64
        signature,rates=broker_evidence.snapshot_fields(self.snapshot)
        self.cfg=runtime.Config('igc0',sqm.binding_token(self.binding),tuple(sqm.DEFAULT_TARGETS),
                                (None,None),(None,None),(20.,30.,50.),None)
        floor,cap=self.cfg.bounds(rates)
        self.policy=broker_policy.Policy('c'*64,
            broker_evidence.fingerprint([self.source,signature]),'b'*64,rates,floor,cap)
        self.now=2000000.
        self.checkpoint=runtime.OperatingCheckpoint(self.path,self.policy,self.source,clock=lambda:self.now)

    def plan(self,checkpoint=None):
        return review.promotion(checkpoint or self.checkpoint,self.cfg,self.data,self.binding,self.snapshot)

    def test_exact_scoped_checkpoint_promotes_only_changed_direction(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        self.assertEqual(spec['before_kbit'],[200000,41000])
        self.assertEqual(spec['after_kbit'],[194100,41000])
        self.assertEqual(len(token),64)
        self.assertNotEqual(review.expected_scope(self.data,spec),sqm.runtime_shaper_scope(self.data,self.binding)[0])
        self.assertEqual(self.plan(),(spec,token))
        self.now+=runtime.OperatingCheckpoint.MAX_AGE+1
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()

    def test_scope_and_invalid_or_missing_checkpoint_refused(self):
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()
        self.checkpoint.record(0,194100,self.now)
        wrong=runtime.OperatingCheckpoint(self.path,self.policy,'d'*64,clock=lambda:self.now)
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan(wrong)
        self.checkpoint.entries[0]['confirmed_at']=self.now+1
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()

    def test_review_token_binds_checkpoint_and_config(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        self.checkpoint.record(0,194100,self.now-1)
        self.assertNotEqual(self.plan()[1],token)
        self.checkpoint.record(0,194100,self.now)
        self.data=config(extra='<dummy>changed</dummy>')
        self.assertNotEqual(self.plan()[1],token)

    def test_commit_refuses_drift_and_never_replays_uncertain_save(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        first=(spec,token,self.data,self.snapshot)
        save=Mock()
        read=Mock(return_value=first)
        guard=Mock()
        with self.assertRaisesRegex(ValueError,'confirmation_changed'):
            review.commit_review(first,'d'*64,read,guard,save=save)
        save.assert_not_called()
        read.return_value=None
        with self.assertRaisesRegex(ValueError,'observation_changed'):
            review.commit_review(first,token,read,guard,save=save)
        save.assert_not_called()
        read.return_value=first
        save.side_effect=OSError('private')
        with self.assertRaisesRegex(ValueError,'native_save_uncertain'):
            review.commit_review(first,token,read,guard,save=save)
        save.assert_called_once_with(spec)

    def test_commit_checks_exact_expected_scope_and_unchanged_native_pair(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        first=(spec,token,self.data,self.snapshot)
        updated=self.data.replace(b'<bandwidth>200</bandwidth><bandwidthMetric>Mbit',
                                  b'<bandwidth>194100</bandwidth><bandwidthMetric>Kbit',1)
        save=Mock()
        review.commit_review(first,token,Mock(return_value=first),Mock(),save=save,
                             fetch_config=lambda:updated,snapshot=lambda:self.snapshot)
        save.assert_called_once_with(spec)
        with self.assertRaisesRegex(ValueError,'native_save_uncertain'):
            review.commit_review(first,token,Mock(return_value=first),Mock(),save=Mock(),
                fetch_config=lambda:updated.replace(b'<mask>none</mask>',b'<mask>src-ip</mask>',1),
                snapshot=lambda:self.snapshot)

    def test_native_helper_fixed_arguments_and_no_reload(self):
        spec={'fixture':True}
        with patch.object(review.subprocess,'run',return_value=Mock(returncode=0,stdout='{"status":"saved"}')) as run:
            review.save_native(spec)
        args,kw=run.call_args
        self.assertEqual(args[0],['/usr/local/bin/php',str(ROOT/'scripts/native_operating_save.php')])
        self.assertNotIn('shell',kw)


if __name__=='__main__':
    unittest.main()

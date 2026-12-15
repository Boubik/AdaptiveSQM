"""Offline two-stream ordering and conservative watermark tests."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
from passive_stream_merge import StreamMerge,MAX_PENDING
from test_passive_ipv4 import LOCAL,packet

EPOCH=b'e'*16
S=1000000000


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.merge=StreamMerge(LOCAL,b'z'*32,EPOCH)

    def consume(self,now,watermark,inbound=(),outbound=(),**changes):
        args=dict(now_ns=now,watermark_ns=watermark,epoch=EPOCH,
                  inbound=inbound,outbound=outbound,drops=(0,0),drained=(True,True))
        return self.merge.consume(**dict(args,**changes))

    def test_merge_uses_kernel_order_not_read_order(self):
        row=self.consume(S,S-1,[(S-10000000,packet(incoming=True))],
                         [(S-30000000,packet())])
        self.assertTrue(row['ok'])
        self.assertEqual(row['rtt']['median_ms'],20.)
        self.assertAlmostEqual(row['watermark_age_seconds'],1e-9)

    def test_future_records_wait_for_next_watermark(self):
        row=self.consume(S,S-20000000,[(S-10000000,packet(incoming=True))],
                         [(S-30000000,packet())])
        self.assertEqual(row['rtt']['samples'],0)
        row=self.consume(S+10000000,S)
        self.assertEqual(row['rtt']['median_ms'],20.)
        self.assertAlmostEqual(row['freshness']['latest_age_seconds'],.02)

    def test_late_record_invalidates_epoch_instead_of_reordering_history(self):
        self.consume(S,S-1)
        row=self.consume(S+10,S+9,outbound=[(S-2,packet())])
        self.assertFalse(row['ok'])
        self.assertTrue(row['closed'])
        self.assertEqual(row['reason'],'late_or_invalid_record')
        with self.assertRaises(ValueError):
            self.consume(S+20,S+19)

    def test_drops_and_incomplete_drain_require_new_epoch(self):
        for changes in (dict(drained=(True,False)),dict(drops=(1,0)),
                        dict(epoch=b'x'*16),dict(drops=(True,0))):
            self.setUp()
            self.consume(S,S-1)
            row=self.consume(S+10,S+9,**changes)
            self.assertTrue(row['closed'])
            self.assertEqual(row['rtt']['samples'],0)

    def test_timestamp_and_total_budget(self):
        for inbound,outbound,reason in (
                ([(S-1,packet(incoming=True))],[(S-1,packet())],'ambiguous_timestamp'),
                ([],[(S-1,packet())]*(MAX_PENDING+1),'stream_budget'),
                ([(S-1,packet(incoming=True))]*64,[(S-2,packet())]*65,'merge_budget_or_age'),
                ([],[(S,packet()),(S-1,packet())],'late_or_invalid_record')):
            self.setUp()
            row=self.consume(S,S-1,inbound,outbound)
            self.assertTrue(row['closed'])
            self.assertEqual(row['reason'],reason)
        self.setUp()
        self.assertEqual(self.consume(S+1,0)['reason'],'watermark_invalid')

    def test_aggregate_age_does_not_claim_freshness_at_old_watermark(self):
        self.consume(S,S-1,[(S-10000000,packet(incoming=True))],
                     [(S-30000000,packet())])
        row=self.consume(3*S+100000000,3*S-200000000)
        self.assertEqual(row['freshness']['recent_samples'],0)
        self.assertGreater(row['freshness']['latest_age_seconds'],2.)
        self.assertEqual(row['rtt']['samples'],1)
        self.assertEqual(row['recent_rtt'],dict(samples=0,median_ms=None,p90_ms=None))

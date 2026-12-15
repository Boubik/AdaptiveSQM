"""Synthetic batches only. No permissions, packet capture or native calls."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
from passive_capture_batch import CaptureBatch,MAX_BATCH
from test_passive_ipv4 import LOCAL,packet

EPOCH=b'e'*16


class CaptureBatchTests(unittest.TestCase):
    def setUp(self):
        self.batch=CaptureBatch(LOCAL,b's'*32,EPOCH)

    def consume(self,now,records=(),drops=0,epoch=EPOCH):
        return self.batch.consume(now=now,epoch=epoch,drop_count=drops,records=records)

    def test_cross_batch_pairing_and_aggregate_only_output(self):
        self.assertTrue(self.consume(1.,[(.99,'out',packet())])['ok'])
        row=self.consume(1.05,[(1.01,'in',packet(incoming=True))])
        self.assertTrue(row['ok'])
        self.assertEqual(row['rtt']['median_ms'],20.)
        self.assertEqual(row['freshness']['recent_samples'],1)
        self.assertEqual(set(row),{'schema','ok','reason','accepted_headers','rtt','freshness'})
        self.assertEqual(self.consume(12.)['rtt']['samples'],0)

    def test_drop_counter_invalidates_pending_and_calibration(self):
        self.consume(1.,[(.99,'out',packet())])
        row=self.consume(1.02,[(1.01,'in',packet(incoming=True))],drops=1)
        self.assertEqual(row['reason'],'capture_drops')
        self.assertEqual(row['rtt']['samples'],0)
        self.assertFalse(self.consume(1.04,drops=1)['ok'])
        self.assertTrue(self.consume(6.03,drops=1)['ok'])
        self.assertEqual(self.consume(6.04,drops=0)['reason'],'drop_counter_reset')

    def test_epoch_mismatch_and_clock_regression(self):
        self.consume(1.,[(.99,'out',packet())])
        self.assertEqual(self.consume(1.1,epoch=b'x'*16)['reason'],'epoch_changed')
        self.assertEqual(self.consume(.5)['reason'],'clock_regressed')
        self.assertFalse(self.consume(.6)['ok'])

    def test_invalid_batch_is_atomic_and_bounded(self):
        valid=(1.,'out',packet())
        bad=(1.01,'out',packet(payload=b'x'))
        with patch.object(self.batch._tracker,'observe') as observe:
            row=self.consume(1.02,[valid,bad])
            self.assertEqual(row['reason'],'filter_mismatch')
            observe.assert_not_called()
        with patch.object(self.batch._parser,'normalize') as normalize:
            self.assertEqual(self.consume(2.,[valid]*(MAX_BATCH+1))['reason'],'batch_budget')
            normalize.assert_not_called()

    def test_late_future_and_reordered_records_are_refused(self):
        for records in ([(.5,'out',packet())],[(2.1,'out',packet())],
                        [(1.9,'out',packet()),(1.8,'in',packet(incoming=True))],
                        [(1.9,'unknown',packet())],[(1.9,'out',bytearray(packet()))]):
            with self.subTest(records=len(records)):
                self.setUp()
                self.assertEqual(self.consume(2.,records)['reason'],'invalid_record')
        self.setUp()
        self.consume(1.)
        self.assertEqual(self.consume(1.1,[(.99,'out',packet())])['reason'],'invalid_record')

    def test_initial_nonzero_drops_and_invalid_counter(self):
        self.assertEqual(self.consume(1.,drops=5)['reason'],'capture_drops')
        self.assertTrue(self.consume(6.1,drops=5)['ok'])
        self.assertEqual(self.consume(6.2,drops=True)['reason'],'invalid_drop_counter')

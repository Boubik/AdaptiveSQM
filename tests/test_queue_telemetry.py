import unittest
from unittest.mock import patch
import adaptive_sqm as sqm
import overview

LIVE=((10000,10001),(200.,40.),('down','up'))

def block(sid, packets=100, drops=2, active=1, row=True):
    return (f'{sid}: 40.000 Mbit/s 0 ms burst 0\n'
            f' sched {sid} type FQ_CODEL flags 0x0 0 buckets {active} active\n'
            ' FQ_CODEL target 5ms interval 100ms quantum 1492 limit 1024 flows 1024 ECN\n'
            f' Children flowsets: {sid}\n'
            + (f' 0 ip 0.0.0.0/0 0.0.0.0/0 {packets} 12345 3 4500 {drops}\n' if row else ''))

class QueueTests(unittest.TestCase):
    def test_directional_rows(self):
        self.assertEqual(sqm.parse_scheduler_stats(block(10001,200,5)+block(10000),LIVE[0]),
                         [(100,12345,3,4500,2),(200,12345,3,4500,5)])

    def test_missing_and_multiple_instances_unknown(self):
        for text in (block(10000,row=False),block(10000,active=2),
                     block(10000)+block(10000),block(10000)+' 0 ip 0.0.0.0/0 0.0.0.0/0 1 2 3 4 5\n'):
            with self.subTest(text=text):
                self.assertEqual(sqm.parse_scheduler_stats(text,LIVE[0]),[None,None])

    def test_masked_or_unrecognized_row_unknown(self):
        for text in (block(10000).replace('flags 0x0','flags 0x1'),
                     block(10000).replace('0.0.0.0/0','192.0.2.1/12'),
                     block(10000).replace('12345','18446744073709551616')):
            self.assertEqual(sqm.parse_scheduler_stats(text,LIVE[0]),[None,None])

    def test_snapshot_reuses_existing_commands(self):
        with patch.object(sqm,'run',side_effect=['rules','queues',block(10000)+block(10001)]) as run, \
             patch.object(sqm,'BINDING',None),patch.object(sqm,'BINDING_PATH',None), \
             patch.object(sqm,'snapshot_from_text',return_value=LIVE):
            rows=[]
            self.assertEqual(sqm.snapshot(rows),LIVE)
            self.assertEqual(run.call_count,3)
            self.assertEqual(rows[0],(100,12345,3,4500,2))

    def test_delta_and_age(self):
        q=sqm.QueueTelemetry()
        q.observe(1,LIVE,[(100,1000,3,100,2),None])
        self.assertIsNone(q.summary(1,3)['directions'][0]['drop_delta'])
        q.observe(3,LIVE,[(150,1500,5,200,5),None])
        row=q.summary(4,3)['directions'][0]
        self.assertEqual((row['drop_delta'],row['packet_delta'],row['interval_seconds']),(3,50,2.))
        self.assertEqual(q.summary(7,3),{})

    def test_discontinuities_do_not_invent_deltas(self):
        for now,live,rows in (
            (2,LIVE,[(10,100,0,0,0),None]),
            (2,(LIVE[0],(190.,40.),LIVE[2]),[(150,1500,0,0,5),None]),
            (10,LIVE,[(150,1500,0,0,5),None])):
            q=sqm.QueueTelemetry()
            q.observe(1,LIVE,[(100,1000,3,100,2),None])
            q.observe(now,live,rows)
            self.assertIsNone(q.summary(now,3)['directions'][0]['drop_delta'])

    def test_missing_sample_and_reset_break_delta(self):
        q=sqm.QueueTelemetry()
        row=[(100,1000,3,100,2),None]
        q.observe(1,LIVE,row)
        q.observe(2,LIVE,[None,None])
        q.observe(3,LIVE,row)
        self.assertIsNone(q.summary(3,3)['directions'][0]['drop_delta'])
        q.reset()
        self.assertEqual(q.summary(3,3),{})

    def test_projection_omits_unknown_fields(self):
        out=overview.project({'queue_stats':{'age_seconds':1,'directions':[
            {'queued_packets':3,'drop_delta':'private','raw':'private'},None]}})
        row=out['queue_stats']['directions'][0]
        self.assertEqual(row['queued_packets'],3)
        self.assertIsNone(row['drop_delta'])
        self.assertNotIn('raw',row)
        self.assertIsNone(overview.project({})['queue_stats'])

    def test_decline_needs_multiple_recent_and_older_blocks(self):
        c=sqm.CapacityEvidence()
        for t in range(1,16):
            c.observe(t,(200.,40.),(190.,1.),True)
        self.assertEqual(c.summary(15)['sustained_decline'],[None,None])
        for t in range(80,95):
            c.observe(t,(140.,40.),(130.,1.),True)
        self.assertEqual(c.summary(94)['sustained_decline'],[True,None])
        self.assertEqual(c.summary(160)['sustained_decline'],[None,None])

    def test_decline_does_not_use_idle_samples(self):
        c=sqm.CapacityEvidence()
        for t in range(1,16): c.observe(t,(200.,40.),(190.,1.),True)
        for t in range(80,95): c.observe(t,(200.,40.),(1.,1.),True)
        self.assertEqual(c.summary(94)['sustained_decline'],[None,None])

if __name__=='__main__': unittest.main()

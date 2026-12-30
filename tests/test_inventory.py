import contextlib
import io
import json
import re
import unittest
from unittest.mock import patch
import adaptive_sqm as sqm

RULES = (
    '60001 queue 10010 ip from any to any in via igc0 // 12345678-1234-1234-1234-123456789abc SQM_DOWN_QUEUE\n'
    '60002 queue 10011 ip from any to any out via igc0 // synthetic SQM_UP_QUEUE\n'
)
QUEUES = (
    'q10010 50 sl. 0 flows (1 buckets) sched 10000 weight 100 lmax 0 pri 0 droptail\n'
    'q10011 50 sl. 0 flows (1 buckets) sched 10001 weight 100 lmax 0 pri 0 droptail\n'
)
SCHED = ''.join(
    f'{sid}: {rate:.3f} Mbit/s    0 ms burst 0\n'
    f' sched {sid} type FQ_CODEL flags 0x0 0 buckets 1 active\n'
    ' FQ_CODEL target 5ms interval 100ms quantum 1492 limit 1024 flows 1024 ECN\n'
    f'   Children flowsets: {qid}\n'
    for sid, qid, rate in [(10000,10010,200),(10001,10011,41)]
)


class InventoryTests(unittest.TestCase):
    def test_sparse_dense_and_mixed_boundaries(self):
        for sep in ('\n','\r','\r\n','\v','\x85','\u2028'):
            for line in ('queue 1 pipe','pipe 2','// queue','allow'):
                text=('x'*2048+'\n'+sep.join(['allow',line,line,'deny'])+'\n')*21+line
                self.assertEqual(sqm._shaping_lines(text),
                    [x for x in text.splitlines() if 'queue' in x or 'pipe' in x])


    def inspect(self, rules=RULES, queues=QUEUES, sched=SCHED, requested='auto', routes=('igc0',)*3):
        return sqm.inventory_from_text(rules,queues,sched,requested,routes)

    def test_scheduler_boundaries(self):
        for prefix in ('','\n','junk\r','junk\r\n','０:\t','0:\n','\u2028'):
            for body in ('','1: 2:\n3:\n4: ','9:a\n0:\u2000',SCHED,' 0 ip flow\n'*4096+SCHED):
                text=prefix+body
                self.assertEqual(sqm._scheduler_blocks(text),re.split(r'(?m)(?=^\d+:\s)',text))

    def test_large_ruleset_preserves_exclusivity_and_fresh_reads(self):
        rules='100 allow ip from any to any\n'*5000+RULES
        self.assertEqual(self.inspect(rules),self.inspect())
        for conflict in ('pipe 10000','queue 10011'):
            self.assertFalse(self.inspect(rules+'60100 '+conflict+' ip from any to any\n')['ready'])
        self.assertTrue(self.inspect(rules)['ready'])

    def test_busy_scheduler_header_is_checked_before_flow_rows(self):
        rows='  0 ip 192.0.2.1/1 192.0.2.2/2 1 32 0 0 0\n'*5000
        busy=SCHED.replace('flowsets: 10010\n','flowsets: 10010\n'+rows)
        self.assertEqual(self.inspect(sched=busy),self.inspect())
        for marker in ('1 ms burst 0','0 ms burst 1','0 ms burst 0 extra'):
            self.assertFalse(self.inspect(sched=busy.replace('0 ms burst 0',marker,1))['ready'])

    def test_distinct_queue_and_scheduler_ids(self):
        r=self.inspect()
        self.assertTrue(r['ready'])
        self.assertEqual(r['state'],'ready')
        self.assertEqual(r['bindings'][0],dict(direction='down',rule_number=60001,
            rule_uuid_hint='12345678-1234-1234-1234-123456789abc',queue_id=10010,scheduler_id=10000,limit_mbps=200.))
        self.assertEqual(r['bindings'][1]['scheduler_id'],10001)

    def test_no_shaper_requires_setup(self):
        r=self.inspect(rules='',queues='',sched='')
        self.assertEqual(r['state'],'setup_required')
        self.assertFalse(r['ready'])

    def test_existing_unmarked_pair_requires_review(self):
        r=self.inspect(rules=RULES.replace('SQM_DOWN_QUEUE','Custom download'))
        self.assertEqual(r['state'],'review_required')
        self.assertEqual(r['rules'][0]['direction'],'down')
        self.assertFalse(r['bindings'])

    def test_shared_rule_requires_review(self):
        r=self.inspect(rules=RULES+'60003 queue 10010 ip from any to any in via igc1 // other\n')
        self.assertFalse(r['ready'])

    def test_wrong_route_requires_review(self):
        for routes in [('igc0','igc1','igc0'),('igc0',None,'igc0'),()]:
            self.assertEqual(self.inspect(routes=routes)['state'],'review_required')

    def test_partial_configuration_not_empty(self):
        self.assertEqual(self.inspect(rules='',queues=QUEUES,sched=SCHED)['state'],'review_required')

    def test_non_fq_codel_rejected(self):
        self.assertFalse(self.inspect(sched=SCHED.replace('type FQ_CODEL','type FIFO'))['ready'])

    def test_explicit_wan_mismatch(self):
        self.assertFalse(self.inspect(requested='igc1')['ready'])

    def test_cli_inventory_only_reads(self):
        outputs=[RULES,QUEUES,SCHED]+[' interface: igc0\n']*3
        with patch.object(sqm,'run',side_effect=outputs) as run, patch.object(sqm,'write_rate') as write, patch.object(sqm,'atomic_json') as save, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sqm.inventory('auto'),0)
            self.assertTrue(json.loads(out.getvalue())['ready'])
            self.assertEqual(run.call_count,6)
            write.assert_not_called()
            save.assert_not_called()

    def test_cli_missing_ipfw(self):
        with patch.object(sqm,'run',side_effect=OSError('missing')), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sqm.inventory('auto'),1)
            self.assertEqual(json.loads(out.getvalue())['state'],'unavailable')

import unittest
import subprocess
import sys
from pathlib import Path
import adaptive_sqm as sqm
from test_inventory import RULES, QUEUES, SCHED
from test_setup import config, R1, R2, P1, Q1

SELECTED=(R1,R2)
CUSTOM=RULES.replace(R1+' SQM_DOWN_QUEUE',R1+' wan: My download').replace('synthetic SQM_UP_QUEUE',R2+' wan: My upload')

class SelectionTests(unittest.TestCase):
    def inventory(self, rules=CUSTOM, queues=QUEUES, sched=SCHED, selected=SELECTED):
        return sqm.inventory_from_text(rules,queues,sched,'auto',('igc0',)*3,selected)

    def test_custom_pair_requires_explicit_selection(self):
        p=sqm.persistent_shaper(config())
        default=sqm.setup_plan(p,self.inventory(selected=None))
        self.assertFalse(default['ready'])
        self.assertEqual({r['rule_uuid'] for r in default['candidates']},set(SELECTED))
        chosen=sqm.setup_plan(p,self.inventory(),SELECTED)
        self.assertTrue(chosen['ready'],chosen)
        self.assertEqual(chosen['bindings'][0]['pipe_uuid'],P1)
        self.assertEqual(chosen['bindings'][0]['queue_uuid'],Q1)

    def test_wrong_direction_and_unknown_uuid(self):
        self.assertFalse(self.inventory(selected=(R2,R1))['ready'])
        self.assertFalse(self.inventory(selected=('00000000-0000-0000-0000-000000000000',R2))['ready'])

    def test_overlap_refused(self):
        extra='60003 queue 10012 ip from any to any in via igc0 // other\n'
        self.assertFalse(self.inventory(rules=CUSTOM+extra)['ready'])
        self.assertFalse(self.inventory(rules=CUSTOM+'60003 pipe 12345 ip from any to any\n')['ready'])

    def test_unrelated_interface(self):
        extra='60003 queue 10012 ip from any to any in via igc1 // other\n'
        self.assertTrue(self.inventory(rules=CUSTOM+extra)['ready'])

    def test_exclusive_child_must_match_selected_queue(self):
        other=CUSTOM.replace('queue 10010','queue 10012')
        queues=QUEUES+'q10012 50 sl. 0 flows (1 buckets) sched 10000 weight 100 lmax 0 pri 0 droptail\n'
        self.assertFalse(self.inventory(rules=other,queues=queues)['ready'])

    def test_selected_pair_persistent_mismatch(self):
        p=sqm.persistent_shaper(config())
        self.assertFalse(sqm.setup_plan(p,self.inventory(),(R2,R1))['ready'])

    def test_cli_flags_cannot_enable_writes(self):
        script=Path(__file__).resolve().parents[1]/'adaptive_sqm.py'
        for args in (['--down-rule-uuid',R1],['--down-rule-uuid',R1,'--up-rule-uuid',R2],
                     ['--setup-plan','--down-rule-uuid',R1,'--up-rule-uuid',R1],
                     ['--setup-plan','--down-rule-uuid','invalid','--up-rule-uuid',R2]):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            self.assertEqual(p.returncode,2)

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm

EMPTY=b'<opnsense><interfaces><wan><enable>1</enable><if>igc0</if></wan></interfaces><OPNsense><TrafficShaper version="1.0.3"><pipes/><queues/><rules/></TrafficShaper></OPNsense></opnsense>'
LIVE=dict(state='setup_required',interface='igc0',empty_verified=True)

class CreationTests(unittest.TestCase):
    def plan(self,data=EMPTY,live=LIVE,logical='wan',down=200,up=41):
        return sqm.creation_plan(data,live,logical,down,up)

    def test_cancel_pending_only_if_original_empty_setup_unchanged(self):
        plan=self.plan()
        receipt=dict(schema=1,state='pending',spec=plan['spec'],confirmation_token=plan['confirmation_token'])
        preview=sqm.pending_creation_cancel_plan(receipt,EMPTY,LIVE,None)
        self.assertEqual(preview['state'],'cancel_preview')
        self.assertNotEqual(preview['confirmation_token'],plan['confirmation_token'])
        for r,data,live,binding in (
            (dict(receipt,state='staged'),EMPTY,LIVE,None),
            (dict(receipt,confirmation_token='wrong'),EMPTY,LIVE,None),
            (receipt,EMPTY+b' ',LIVE,None),
            (receipt,EMPTY,dict(LIVE,empty_verified=False),None),
            (receipt,EMPTY,dict(LIVE,interface='igc1'),None),
            (receipt,EMPTY,LIVE,{}),
            (dict(receipt,spec=dict(receipt['spec'],down_kbit=True)),EMPTY,LIVE,None)):
            with self.subTest(r=r,live=live),self.assertRaises(ValueError):
                sqm.pending_creation_cancel_plan(r,data,live,binding)

    def test_cancel_pending_requires_confirmation_and_never_writes_native(self):
        plan=self.plan()
        receipt=dict(schema=1,state='pending',spec=plan['spec'],confirmation_token=plan['confirmation_token'])
        token=sqm.pending_creation_cancel_plan(receipt,EMPTY,LIVE,None)['confirmation_token']
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            path=state/'setup-receipt.json'
            sqm.atomic_json(path,receipt)
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_setup_receipt',return_value=receipt),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm,'collect_inventory',return_value=LIVE),patch.object(sqm,'config_bytes',return_value=EMPTY),patch.object(sqm.subprocess,'run') as run,patch.object(sqm,'write_rate') as write,contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError,'confirmation'):
                    sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','cancel_pending','wrong')
                self.assertTrue(path.exists())
                with patch.object(sqm,'config_bytes',side_effect=[EMPTY,EMPTY+b' ']):
                    with self.assertRaisesRegex(ValueError,'changed'):
                        sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','cancel_pending',token)
                self.assertTrue(path.exists())
                self.assertEqual(sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','cancel_pending',token),0)
                self.assertFalse(path.exists())
                run.assert_not_called()
                write.assert_not_called()

    def test_preview_exact_disabled_objects(self):
        r=self.plan()
        self.assertEqual(r['state'],'creation_preview')
        self.assertFalse(r['ready'])
        self.assertEqual(len(r['objects']),6)
        self.assertEqual([x['kind'] for x in r['objects']],['pipe','queue','rule']*2)
        self.assertTrue(all(x['fields']['enabled']=='0' for x in r['objects']))
        self.assertEqual(r['objects'][0]['fields']['bandwidth'],'200000')
        self.assertEqual(r['objects'][3]['fields']['bandwidth'],'41000')
        self.assertEqual(r['objects'][2]['fields']['target'],'@down_queue')
        self.assertEqual(r['confirmation_token'],self.plan()['confirmation_token'])

    def test_missing_model_can_only_be_staged_after_native_check(self):
        data=EMPTY.replace(b'<TrafficShaper version="1.0.3"><pipes/><queues/><rules/></TrafficShaper>',b'')
        self.assertEqual(self.plan(data)['state'],'creation_preview')

    def test_token_changes_with_rates_and_config(self):
        self.assertNotEqual(self.plan()['confirmation_token'],self.plan(up=40)['confirmation_token'])
        self.assertNotEqual(self.plan()['confirmation_token'],self.plan(EMPTY.replace(b'</opnsense>',b'<revision>changed</revision></opnsense>'))['confirmation_token'])

    def test_reject_existing_or_unknown_configuration(self):
        for data in [
            EMPTY.replace(b'<pipes/>',b'<pipes><pipe uuid="11111111-1111-4111-8111-111111111111"><number>10000</number><enabled>0</enabled></pipe></pipes>'),
            EMPTY.replace(b'1.0.3',b'9.0.0'),
            EMPTY.replace(b'</opnsense>',b'<filter><rule><shaper1>existing</shaper1></rule></filter></opnsense>'),
            EMPTY.replace(b'</opnsense>',b'<shaper><pipe>existing</pipe></shaper></opnsense>'),
            EMPTY.replace(b'<enable>1</enable>',b'<enable>0</enable>'),
            EMPTY.replace(b'igc0',b'igc1'),
            EMPTY.replace(b'</interfaces>',b'<opt1><if>igc0</if></opt1></interfaces>'),
        ]:
            with self.subTest(data=data),self.assertRaises(ValueError): self.plan(data)

    def test_reject_incomplete_or_nonempty_live(self):
        for live in [dict(LIVE,empty_verified=False),dict(LIVE,state='review_required'),dict(LIVE,interface=None),{}]:
            with self.assertRaises(ValueError): self.plan(live=live)

    def test_rate_validation(self):
        for rate in [None,0,-1,2001,float('nan'),float('inf'),0.0001,True,1000.5]:
            with self.assertRaises(ValueError): self.plan(down=rate)
        self.assertEqual(self.plan(down=.001)['spec']['down_kbit'],1)
        self.assertEqual(self.plan(down=1500.)['spec']['down_kbit'],1500000)

    def test_inventory_empty_evidence(self):
        for rules,queues,sched,expected in [
            ('65535 allow ip from any to any\n','','',True),
            ('65535 allow ip from any to any // pipe comment\n','','',True),
            ('60000 queue tablearg ip from any to any\n','','',False),
            ('','unknown output','',False),
            ('','','unknown output',False),
        ]:
            with patch.object(sqm,'run',side_effect=[rules,queues,sched]+[' interface: igc0\n']*3):
                self.assertIs(sqm.collect_inventory('auto')['empty_verified'],expected)

    def test_cli_invalid_combinations_before_system_access(self):
        script=Path(__file__).resolve().parents[1]/'adaptive_sqm.py'
        for args in [
            ['--initial-down','100'],
            ['--create-plan','--logical-interface','wan','--initial-down','100'],
            ['--stage-shaper','--apply','--logical-interface','wan','--initial-down','100','--initial-up','20'],
            ['--create-plan','--logical-interface','wan','--initial-down','100','--initial-up','20','--confirm-plan','bad']
        ]:
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            self.assertEqual(p.returncode,2)

    def test_stage_stale_token_and_uncertain_result(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            plan=self.plan()
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_creation_plan',return_value=plan),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','')) as call:
                with self.assertRaisesRegex(ValueError,'confirmation'):
                    sqm.stage_creation('auto','/var/db/adaptive_sqm','wan',200,41,'wrong')
                self.assertFalse((state/'setup-receipt.json').exists())
                call.assert_not_called()
                with self.assertRaisesRegex(RuntimeError,'outcome uncertain'):
                    sqm.stage_creation('auto','/var/db/adaptive_sqm','wan',200,41,plan['confirmation_token'])
                self.assertEqual(json.loads((state/'setup-receipt.json').read_text())['state'],'pending')
                with self.assertRaisesRegex(RuntimeError,'Previous setup receipt'):
                    sqm.stage_creation('auto','/var/db/adaptive_sqm','wan',200,41,plan['confirmation_token'])
                self.assertEqual(call.call_count,1)

    def test_stage_success_records_disabled_objects_without_binding_or_reload(self):
        from test_setup import config
        persistent=sqm.persistent_shaper(config(transform=lambda s:s.replace('<enabled>1</enabled>','<enabled>0</enabled>')))
        from test_binding import plan as existing_plan
        binding=sqm.binding_from_plan(existing_plan())
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            preview=self.plan()
            response=subprocess.CompletedProcess([],0,json.dumps(dict(status='staged',binding=binding)),'')
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_creation_plan',return_value=preview),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm.subprocess,'run',return_value=response) as call,patch.object(sqm,'read_persistent',return_value=persistent),patch.object(sqm,'staged_identity',return_value='fingerprint'),patch.object(sqm,'config_bytes',return_value=b'test'),patch.object(sqm,'write_rate') as write,contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(sqm.stage_creation('auto','/var/db/adaptive_sqm','wan',200,41,preview['confirmation_token']),0)
                self.assertEqual(json.loads((state/'setup-receipt.json').read_text())['state'],'staged')
                self.assertFalse((state/'binding.json').exists())
                self.assertFalse(json.loads(out.getvalue())['applied'])
                write.assert_not_called()
                call.assert_called_once()
                self.assertEqual(json.loads(call.call_args.kwargs['input']),preview['spec'])

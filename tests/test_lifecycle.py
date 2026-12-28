import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
from test_setup import config
from test_binding import plan as existing_plan
from test_selection import CUSTOM, SELECTED
from test_inventory import QUEUES, SCHED

BINDING=sqm.binding_from_plan(existing_plan())
ENABLED=config(extra='<interfaces><wan><enable>1</enable><if>igc0</if></wan></interfaces>')
# Disable only TrafficShaper objects, not the interface.
DISABLED=ENABLED.replace(b'<enabled>1</enabled>',b'<enabled>0</enabled>')
EMPTY=dict(state='setup_required',interface='igc0',empty_verified=True)
LIVE=sqm.inventory_from_text(CUSTOM,QUEUES,SCHED,'auto',('igc0',)*3,SELECTED)

def receipt(state='staged'):
    return dict(schema=1,state=state,binding=BINDING,
        model_sha256=sqm.staged_identity(DISABLED,BINDING,False),
        spec=dict(runtime_interface='igc0',logical_interface='wan',down_kbit=200000,up_kbit=41000))

class LifecycleTests(unittest.TestCase):
    def test_fingerprint_only_enabled_may_change(self):
        self.assertEqual(sqm.staged_identity(ENABLED,BINDING,True),receipt()['model_sha256'])
        self.assertNotEqual(sqm.staged_identity(ENABLED.replace(b'<bandwidth>200</bandwidth>',b'<bandwidth>201</bandwidth>'),BINDING,True),receipt()['model_sha256'])
        with self.assertRaises(ValueError):
            sqm.staged_identity(DISABLED,BINDING,True)

    def test_activation_requires_exact_model_and_empty_live(self):
        staged=receipt()
        with patch.object(sqm.ET,'fromstring',wraps=sqm.ET.fromstring) as parse:
            p=sqm.activation_preview(staged,DISABLED,EMPTY)
            self.assertEqual(parse.call_count,1)
        extra=DISABLED.replace(b'</opnsense>',b'<dnpipe>1</dnpipe></opnsense>')
        with self.assertRaises(ValueError):
            sqm.activation_preview(staged,extra,EMPTY)
        self.assertEqual(p['spec']['action'],'enable')
        self.assertEqual(p['confirmation_token'],sqm.activation_preview(receipt(),DISABLED,EMPTY)['confirmation_token'])
        for r,d,l in [(receipt('pending'),DISABLED,EMPTY),
                      (dict(receipt(),model_sha256='bad'),DISABLED,EMPTY),
                      (receipt(),DISABLED,LIVE),
                      (receipt(),DISABLED,dict(EMPTY,interface='igc1'))]:
            with self.assertRaises(ValueError): sqm.activation_preview(r,d,l)

    def test_rollback_only_exact_unfinalized_model(self):
        r=receipt('enabled_pending_apply')
        self.assertEqual(sqm.rollback_preview(r,ENABLED,LIVE)['spec']['action'],'disable')
        self.assertEqual(sqm.rollback_preview(r,ENABLED,EMPTY)['spec']['action'],'disable')
        with self.assertRaises(ValueError): sqm.rollback_preview(receipt('finalized'),ENABLED,LIVE)
        with self.assertRaises(ValueError): sqm.rollback_preview(r,ENABLED,dict(LIVE,ready=False))

    def test_enable_and_finalize_without_starting_or_reloading(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            r=receipt()
            sqm.atomic_json(state/'setup-receipt.json',r)
            token=sqm.activation_preview(r,DISABLED,EMPTY)['confirmation_token']
            # Lifecycle operations require the production state path; map it
            # to an isolated directory after validating that argument.
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_setup_receipt',side_effect=lambda _:json.loads((state/'setup-receipt.json').read_text())),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm,'config_bytes',side_effect=[DISABLED,DISABLED,ENABLED,ENABLED,ENABLED]),patch.object(sqm,'collect_inventory',side_effect=[EMPTY,EMPTY,LIVE]),patch.object(sqm,'native_toggle') as native,patch.object(sqm,'write_rate') as write,contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError,'confirmation'):
                    sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','enable','bad')
                native.assert_not_called()
                self.assertEqual(sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','enable',token),0)
                self.assertEqual(json.loads((state/'setup-receipt.json').read_text())['state'],'enabled_pending_apply')
                self.assertFalse((state/'binding.json').exists())
                self.assertEqual(sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','finalize'),0)
                self.assertEqual(json.loads((state/'binding.json').read_text()),BINDING)
                self.assertEqual(json.loads((state/'setup-receipt.json').read_text())['state'],'finalized')
                native.assert_called_once()
                write.assert_not_called()

    def test_guard_legacy_and_incomplete_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            sqm.require_setup_finalized(d)
            sqm.atomic_json(Path(d)/'setup-receipt.json',receipt('activating'))
            with self.assertRaisesRegex(RuntimeError,'not finalized'):
                sqm.require_setup_finalized(d)
            sqm.atomic_json(Path(d)/'setup-receipt.json',receipt('finalized'))
            with self.assertRaisesRegex(RuntimeError,'not finalized'):
                sqm.require_setup_finalized(d)
            sqm.atomic_json(Path(d)/'binding.json',BINDING)
            sqm.require_setup_finalized(d)

    def test_interrupted_toggle_reconciliation(self):
        for state,data,live,expected in (
            ('activating',DISABLED,EMPTY,'staged'),
            ('activating',ENABLED,EMPTY,'enabled_pending_apply'),
            ('activating',ENABLED,LIVE,'enabled_pending_apply'),
            ('rollback_required',ENABLED,LIVE,'enabled_pending_apply'),
            ('rollback_required',DISABLED,EMPTY,'rolled_back')):
            with self.subTest(state=state,expected=expected):
                r=receipt(state)
                updated=sqm.reconcile_setup(r,data,live,None)
                self.assertEqual(updated['state'],expected)
                self.assertEqual(r['state'],state)
                self.assertEqual(updated['model_sha256'],r['model_sha256'])

    def test_reconcile_refuses_unverified_state(self):
        for r,data,live,binding in (
            (receipt('pending'),DISABLED,EMPTY,None),
            (receipt('activating'),DISABLED,LIVE,None),
            (receipt('activating'),ENABLED,dict(LIVE,ready=False),None),
            (receipt('activating'),ENABLED,dict(EMPTY,interface='igc1'),None),
            (dict(receipt('activating'),model_sha256='bad'),ENABLED,EMPTY,None),
            (receipt('activating'),ENABLED,LIVE,BINDING)):
            with self.subTest(state=r['state'],live=live['state']):
                with self.assertRaises(ValueError):
                    sqm.reconcile_setup(r,data,live,binding)

    def test_reconcile_only_updates_receipt_after_stable_config(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            r=receipt('activating')
            p=state/'setup-receipt.json'
            sqm.atomic_json(p,r)
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_setup_receipt',return_value=r),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm,'collect_inventory',return_value=EMPTY),patch.object(sqm,'native_toggle') as native,patch.object(sqm,'write_rate') as write,contextlib.redirect_stdout(io.StringIO()):
                with patch.object(sqm,'config_bytes',side_effect=[ENABLED,DISABLED]):
                    with self.assertRaisesRegex(ValueError,'Configuration changed'):
                        sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','reconcile')
                self.assertEqual(json.loads(p.read_text()),r)
                with patch.object(sqm,'config_bytes',return_value=ENABLED):
                    self.assertEqual(sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','reconcile'),0)
                self.assertEqual(json.loads(p.read_text())['state'],'enabled_pending_apply')
                native.assert_not_called()
                write.assert_not_called()
                self.assertFalse((state/'binding.json').exists())

    def test_partial_finalization_still_requires_original_live_rates(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            r=receipt('enabled_pending_apply')
            p=state/'setup-receipt.json'
            sqm.atomic_json(p,r)
            sqm.atomic_json(state/'binding.json',BINDING)
            altered=json.loads(json.dumps(LIVE))
            altered['bindings'][0]['limit_mbps']=180
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_setup_receipt',return_value=r),patch.object(sqm,'load_binding',return_value=BINDING),patch.object(sqm,'config_bytes',return_value=ENABLED),patch.object(sqm,'collect_inventory',return_value=altered),patch.object(sqm,'write_rate') as write:
                with self.assertRaisesRegex(ValueError,'Live rates'):
                    sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','finalize')
                write.assert_not_called()
            self.assertEqual(json.loads(p.read_text()),r)

    def test_finalize_rejects_unexpected_live_rates(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            r=receipt('enabled_pending_apply')
            altered=json.loads(json.dumps(LIVE))
            altered['bindings'][0]['limit_mbps']=180
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_setup_receipt',return_value=r),patch.object(sqm,'load_binding',return_value=None),patch.object(sqm,'config_bytes',return_value=ENABLED),patch.object(sqm,'collect_inventory',return_value=altered):
                with self.assertRaisesRegex(ValueError,'Live rates'):
                    sqm.setup_lifecycle('auto','/var/db/adaptive_sqm','finalize')
                self.assertFalse((state/'binding.json').exists())

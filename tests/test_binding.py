import contextlib
import fcntl
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
from test_setup import config, R1, R2, P1, Q1
from test_selection import CUSTOM, SELECTED
from test_inventory import QUEUES, SCHED

def plan():
    return sqm.setup_plan(sqm.persistent_shaper(config()),
        sqm.inventory_from_text(CUSTOM,QUEUES,SCHED,'auto',('igc0',)*3,SELECTED),SELECTED)

class BindingTests(unittest.TestCase):
    def setUp(self):
        for key in ('BINDING','BINDING_PATH','BINDING_TOKEN','IFACE'):
            self.addCleanup(setattr,sqm,key,getattr(sqm,key))
        sqm.BINDING=None
        sqm.BINDING_PATH=None
        sqm.BINDING_TOKEN='legacy'

    def test_roundtrip_and_pin(self):
        b=sqm.binding_from_plan(plan())
        self.assertEqual(sqm.binding_rules(b),SELECTED)
        self.assertNotIn('queue_id',json.dumps(b))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'binding.json'
            sqm.atomic_json(p,b)
            self.assertEqual(sqm.load_binding(p),b)
            token=sqm.configure_binding(d)
            self.assertEqual(token,sqm.binding_token(b))
            p.unlink()
            with self.assertRaisesRegex(RuntimeError,'changed'):
                sqm.configure_binding(d,token)

    def test_binding_projection_rechecks_private_bytes_and_current_pin(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'_binding_projection',None):
            path=Path(d)/'binding.json'
            binding=sqm.binding_from_plan(plan())
            sqm.atomic_json(path,binding)
            token=sqm.configure_binding(d)
            with patch.object(sqm,'validate_binding',wraps=sqm.validate_binding) as check:
                for _ in range(4):
                    sqm._check_binding_file()
                self.assertEqual(check.call_count,1)
                sqm.BINDING_TOKEN='legacy'
                with self.assertRaises(RuntimeError): sqm._check_binding_file()
                sqm.BINDING_TOKEN=token
                path.chmod(0o644)
                with self.assertRaises(ValueError): sqm._check_binding_file()
                before=path.stat().st_size
                binding['pairs'][0]['rule_uuid']='f'*8+'-ffff-4fff-8fff-ffffffffffff'
                sqm.atomic_json(path,binding)
                self.assertEqual(path.stat().st_size,before)
                with self.assertRaises(RuntimeError): sqm._check_binding_file()
                sqm.atomic_json(path,{'schema':1})
                with self.assertRaises(ValueError): sqm._check_binding_file()
                path.unlink()
                with self.assertRaises(RuntimeError): sqm._check_binding_file()
                sqm.BINDING_TOKEN='legacy'
                sqm._check_binding_file()

    def test_private_read_fragmentation_limit_and_close(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'raw'
            data=b'a'*8193
            path.write_bytes(data)
            path.chmod(0o600)
            read=sqm.os.read
            with patch.object(sqm.os,'read',side_effect=lambda fd,n:read(fd,min(n,137))):
                self.assertEqual(sqm._bounded_private_bytes(path,len(data)),data)
                with self.assertRaises(ValueError): sqm._bounded_private_bytes(path,len(data)-1)
            with patch.object(sqm.os,'read',side_effect=OSError()) as call:
                with self.assertRaises(OSError): sqm._bounded_private_bytes(path,8193)
                with self.assertRaises(OSError): sqm.os.fstat(call.call_args.args[0])

    def test_invalid_or_insecure_binding_never_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'binding.json'
            sqm.atomic_json(p,{'schema':1,'pairs':[]})
            with self.assertRaises(ValueError): sqm.load_binding(p)
            sqm.atomic_json(p,sqm.binding_from_plan(plan()))
            p.chmod(0o644)
            with self.assertRaises(ValueError): sqm.load_binding(p)
            p.unlink()
            p.symlink_to(Path(d)/'missing')
            with self.assertRaises(ValueError): sqm.load_binding(p)

    def test_binding_rejects_duplicate_fields_hardlink_fifo_and_oversize(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'binding.json'
            valid=sqm.binding_from_plan(plan())
            sqm.atomic_json(p,valid)
            duplicate=json.dumps(valid).replace('"schema": 1','"schema": 1,"schema": 1')
            p.write_text(duplicate)
            with self.assertRaises(ValueError): sqm.load_binding(p)
            p.write_text(' '*16385)
            with self.assertRaises(ValueError): sqm.load_binding(p)
            sqm.atomic_json(p,valid)
            other=Path(d)/'other'
            os.link(p,other)
            with self.assertRaises(ValueError): sqm.load_binding(p)
            p.unlink()
            os.mkfifo(p,0o600)
            with self.assertRaises(ValueError): sqm.load_binding(p)
            p.unlink()
            self.assertIsNone(sqm.load_binding(p))

    def test_verify_rejects_retargeted_uuid(self):
        p=plan()
        b=sqm.binding_from_plan(p)
        p['bindings'][0]['pipe_uuid']='99999999-9999-4999-8999-999999999999'
        with self.assertRaisesRegex(ValueError,'relationships changed'):
            sqm.verify_binding(b,p)

    def test_bound_snapshot_and_changed_file(self):
        b=sqm.binding_from_plan(plan())
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'binding.json'
            sqm.atomic_json(p,b)
            sqm.configure_binding(d)
            sqm.IFACE='igc0'
            with patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED]),patch.object(sqm,'read_persistent',return_value=sqm.persistent_shaper(config())):
                snap=sqm.snapshot()
            self.assertEqual(snap[0],(10000,10001))
            self.assertEqual(snap[2][0][-1],sqm.binding_token(b))
            p.unlink()
            with patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED]):
                with self.assertRaisesRegex(RuntimeError,'binding changed'):
                    sqm.snapshot()

    def test_bound_snapshot_parses_each_fresh_native_triplet_once(self):
        sqm.BINDING=sqm.binding_from_plan(plan())
        sqm.BINDING_TOKEN=sqm.binding_token(sqm.BINDING)
        sqm.IFACE='igc0'
        persistent=sqm.persistent_shaper(config())
        expected=sqm.snapshot_from_text(CUSTOM,QUEUES,SCHED,'igc0',SELECTED)
        with patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED]*2) as run, \
                patch.object(sqm,'_snapshot_parts',wraps=sqm._snapshot_parts) as parse, \
                patch.object(sqm,'read_persistent',return_value=persistent) as read:
            first=sqm.snapshot()
            second=sqm.snapshot()
        self.assertEqual(run.call_count,6)
        self.assertEqual(read.call_count,2)
        self.assertEqual(parse.call_count,2)
        self.assertEqual(first,second)
        self.assertEqual(first,(expected[0],expected[1],tuple(
            sig+(sqm.BINDING_TOKEN,) for sig in expected[2])))

    def test_snapshot_never_reuses_previous_valid_native_triplet(self):
        sqm.BINDING=sqm.binding_from_plan(plan())
        sqm.BINDING_TOKEN=sqm.binding_token(sqm.BINDING)
        sqm.IFACE='igc0'
        persistent=sqm.persistent_shaper(config())
        overlapping=CUSTOM.rstrip()+'\n99999 queue 999 ip from any to any in via igc0 // unrelated\n'
        with patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED,overlapping,QUEUES,SCHED]), \
                patch.object(sqm,'read_persistent',return_value=persistent):
            sqm.snapshot()
            with self.assertRaises(ValueError):
                sqm.snapshot()

    def test_bound_snapshot_refuses_changed_persistent_mapping(self):
        sqm.BINDING=sqm.binding_from_plan(plan())
        sqm.BINDING_TOKEN=sqm.binding_token(sqm.BINDING)
        sqm.IFACE='igc0'
        p=sqm.persistent_shaper(config(transform=lambda s:s.replace(P1,'99999999-9999-4999-8999-999999999999')))
        with patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED]),patch.object(sqm,'read_persistent',return_value=p):
            with self.assertRaises(ValueError): sqm.snapshot()

    def test_legacy_journal_cannot_be_replayed_for_bound_pair(self):
        sqm.BINDING_TOKEN='bound'
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'recovery.json'
            sqm.atomic_json(p,{'schema':1,'suspended':True,'route':'old','identity':[[1,2],[]],'initial':[200.,41.],'allowed':[[200.,41.]]})
            with patch.object(sqm,'snapshot') as snap,patch.object(sqm,'write_rate') as write:
                with self.assertRaisesRegex(RuntimeError,'binding identity'):
                    sqm.restore_journal(p)
                with self.assertRaisesRegex(RuntimeError,'binding identity'):
                    sqm.begin_journal(p,'new',((1,2),(200,41),()),resume=True)
                snap.assert_not_called()
                write.assert_not_called()

    def test_save_only_when_stopped_and_no_journal(self):
        live=sqm.inventory_from_text(CUSTOM,QUEUES,SCHED,'auto',('igc0',)*3,SELECTED)
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'read_persistent',return_value=sqm.persistent_shaper(config())),patch.object(sqm,'collect_inventory',return_value=live),patch.object(sqm,'write_rate') as write,contextlib.redirect_stdout(io.StringIO()):
                with open(state/'supervisor.lock','a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    with self.assertRaisesRegex(RuntimeError,'Stop AdaptiveSQM'):
                        sqm.change_binding('auto',state,SELECTED)
                (state/'recovery.json').touch()
                with self.assertRaisesRegex(RuntimeError,'journal'):
                    sqm.change_binding('auto',state,SELECTED)
                (state/'recovery.json').unlink()
                self.assertEqual(sqm.change_binding('auto',state,SELECTED),0)
                self.assertEqual(json.loads((state/'binding.json').read_text()),sqm.binding_from_plan(plan()))
                write.assert_not_called()

    def test_clear_requires_explicit_action(self):
        with tempfile.TemporaryDirectory() as d:
            state=Path(d)
            b=sqm.binding_from_plan(plan())
            sqm.atomic_json(state/'binding.json',b)
            with patch.object(sqm.os,'geteuid',return_value=0),patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')),patch.object(sqm,'private_dir',return_value=state),patch.object(sqm,'WRITER_LOCK',str(state/'writer.lock')),patch.object(sqm,'load_binding',return_value=b),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sqm.change_binding('auto',state,clear=True),0)
                self.assertFalse((state/'binding.json').exists())

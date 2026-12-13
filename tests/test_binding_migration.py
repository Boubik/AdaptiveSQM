"""Migration uses existing shaper model and inventory validators."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import binding_migration as migration
from test_setup import config,live,R1,R2


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state=Path(self.tmp.name)
        self.read=Mock(return_value=config())
        self.inventory=Mock(side_effect=lambda requested,selected:live())
        self.source=Mock(return_value={'rc':'fixture'})

    def preview(self,state=None,requested='auto'):
        return migration.native_plan(state or self.state,requested,self.read,
                                     self.inventory,self.source)

    def test_plan_reuses_exact_existing_pair(self):
        row=self.preview()
        self.assertEqual(sqm.binding_rules(row['binding']),(R1,R2))
        self.assertEqual(row['interface'],'igc0')
        self.assertEqual(len(row['confirmation_token']),64)
        self.assertEqual([x.args[1] for x in self.inventory.call_args_list],
                         [None,(R1,R2)])
        self.assertEqual(list(self.state.iterdir()),[])

    def test_changed_native_rate_or_mapping_refused(self):
        for key,value in (('limit_mbps',201.),('scheduler_id',99999)):
            changed=copy.deepcopy(live())
            changed['bindings'][0][key]=value
            self.inventory.side_effect=[live(),changed]
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.preview()

    def test_source_or_config_drift_refused(self):
        self.read.side_effect=[config(),config(extra='<revision/>')]
        with self.assertRaises(ValueError):
            self.preview()
        self.read.side_effect=None
        self.source.side_effect=[{'rc':'a'},{'rc':'b'}]
        with self.assertRaises(ValueError):
            self.preview()

    def test_no_ready_selected_pair_refused(self):
        self.inventory.side_effect=[live(),dict(ready=False,state='review_required')]
        with self.assertRaises(ValueError):
            self.preview()

    def test_pending_or_existing_binding_refused(self):
        p=self.state/'recovery.json'
        p.symlink_to(self.state/'missing')
        with self.assertRaises(ValueError):
            self.preview()
        p.unlink()
        row=self.preview()
        sqm.atomic_json(self.state/'binding.json',row['binding'])
        with self.assertRaises(ValueError):
            self.preview()

    def test_stopped_commit_only_writes_binding(self):
        row=self.preview()
        guard,stopped=Mock(),Mock()
        with patch.object(sqm,'write_rate') as writer:
            token=migration.commit(self.state,'auto',row['confirmation_token'],
                       lease_check=guard,stopped=stopped,preview=self.preview)
            writer.assert_not_called()
        self.assertEqual(token,sqm.binding_token(row['binding']))
        self.assertEqual(sqm.load_binding(self.state/'binding.json'),row['binding'])
        self.assertEqual(stopped.call_count,2)
        self.assertEqual(sorted(x.name for x in self.state.iterdir()),['binding.json'])

    def test_stale_confirmation_and_busy_lease_no_write(self):
        row=self.preview()
        self.source.return_value={'rc':'changed'}
        with self.assertRaises(ValueError):
            migration.commit(self.state,'auto',row['confirmation_token'],
                  lease_check=Mock(),stopped=Mock(),preview=self.preview)
        with self.assertRaises(BlockingIOError):
            migration.commit(self.state,'auto',row['confirmation_token'],
                  lease_check=Mock(side_effect=BlockingIOError),stopped=Mock(),preview=self.preview)
        self.assertFalse((self.state/'binding.json').exists())

    def test_stop_recheck_failure_no_write(self):
        row=self.preview()
        with self.assertRaises(ValueError):
            migration.commit(self.state,'auto',row['confirmation_token'],
                  lease_check=Mock(),stopped=Mock(side_effect=[None,ValueError('running')]),
                  preview=self.preview)
        self.assertFalse((self.state/'binding.json').exists())


    def test_final_preview_change_blocks_commit(self):
        row=self.preview()
        changed=copy.deepcopy(row)
        changed['native'][0][-1]+=1000
        preview=Mock(side_effect=[row,changed])
        with self.assertRaises(ValueError):
            migration.commit(self.state,'auto',row['confirmation_token'],
                lease_check=Mock(),stopped=Mock(),preview=preview)
        self.assertFalse((self.state/'binding.json').exists())

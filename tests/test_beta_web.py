"""Packaged Beta backend restrictions, with no live configd calls."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import management as mg
import overview


class BetaWeb(unittest.TestCase):
    def invoke(self, *args):
        with patch.object(mg,'BETA_SERVICE',True), patch.object(mg.os,'geteuid',return_value=0), \
             patch.object(mg.sys,'argv',['management.py',*args]), patch('sys.stdout',new_callable=io.StringIO) as out:
            mg.main()
            return json.loads(out.getvalue())

    def test_denies_even_stale_clients(self):
        with patch.object(mg.sqm,'private_dir',side_effect=AssertionError):
            for args in [('save','e30='),('restart',)]:
                self.assertEqual(self.invoke(*args)['status'],'failed')

    def test_interrupted_edit_blocks_start(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mg.sqm,'private_dir',return_value=Path(tmp)), \
             patch.object(mg.sqm,'open_lock',side_effect=lambda path:path.open('wb')), \
             patch.object(mg,'editor_context',return_value=(b'',{'editor':{'accepted':['old','new']}},'')), \
             patch.object(mg,'start',side_effect=AssertionError):
            self.assertIn('Interrupted Beta edit',self.invoke('start')['message'])

    def test_stop_never_promotes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(mg.sqm,'private_dir',return_value=Path(tmp)), \
             patch.object(mg.sqm,'open_lock',side_effect=lambda path:path.open('wb')), \
             patch.object(mg,'selected_stop_session',side_effect=AssertionError), \
             patch.object(mg,'stop_promotion',side_effect=AssertionError), \
             patch.object(mg,'stop',return_value=dict(status='ok')) as stop:
            self.assertEqual(self.invoke('stop')['status'],'ok')
            stop.assert_called_once_with(Path(tmp))

    def test_dashboard_identity_even_if_stopped(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(overview,'BETA_BUILD','123456abcdef'):
            row=overview.overview(Path(tmp),'live')
            self.assertEqual(row['beta_build'],'123456abcdef')
            self.assertFalse(row['available'])

    def test_isolated_invariants(self):
        for key,value in [('enable','YES'),('active','NO'),('snapshot_interval','2'),
                          ('interface','bad route'),('profile','other'),('max_down','9000')]:
            values=dict(mg.DEFAULTS,active='YES')
            values[key]=value
            with self.assertRaises((ValueError,mg.argparse.ArgumentTypeError)),patch.object(mg,'stop',side_effect=AssertionError):
                mg.beta_edit(dict(settings=values,revision='stale',operation='beta_apply'),Path('/fixture'))

    def test_proposed_scope_requires_recovery_rates(self):
        with patch.object(mg.sqm,'load_binding',return_value={}),patch.object(mg.sqm,'binding_rules'), \
             patch.object(mg.sqm,'configure_targets'),patch.object(mg.sqm,'read_persistent'), \
             patch.object(mg.sqm,'collect_inventory',return_value=dict(interface='test')), \
             patch.object(mg.sqm,'verify_binding') as verify, patch.object(mg.sqm,'setup_plan'), \
             patch.object(mg.sqm,'configured_binding_rates',return_value=(180000,40000)):
            values=dict(mg.DEFAULTS,active='YES',min_down='180',max_up='40')
            self.assertEqual(mg.editor_scope(Path('/fixture'),values),((180000,40000),'test'))
            for change in (dict(min_down='180.001'),dict(max_up='39.999')):
                with self.assertRaisesRegex(ValueError,'configured'):
                    mg.editor_scope(Path('/fixture'),dict(values,**change))
            verify.side_effect=ValueError()
            with self.assertRaisesRegex(ValueError,'WAN'):
                mg.editor_scope(Path('/fixture'),values)

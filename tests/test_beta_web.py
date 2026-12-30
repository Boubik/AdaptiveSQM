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

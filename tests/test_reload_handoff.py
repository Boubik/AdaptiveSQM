import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
import management
from test_setup import config,live

class ReloadTests(unittest.TestCase):
    def setUp(self):
        for key in ('BINDING','BINDING_PATH','BINDING_TOKEN','IFACE'):
            self.addCleanup(setattr,sqm,key,getattr(sqm,key))
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state=Path(self.temp.name)
        self.path=self.state/sqm.RELOAD_RECEIPT
        self.data=config()
        self.live=live()
        self.snap=((10000,10001),(200.,41.),(('a',),('b',)))

    def test_evidence_pins_config_binding_and_rates(self):
        e=sqm.reload_evidence(self.data,self.live,None,'route')
        self.assertEqual(e['rates_mbps'],[200.,41.])
        self.assertEqual(e['binding_token'],'legacy')
        self.assertEqual(e['interface'],'igc0')
        self.assertEqual(e['probe_targets'],list(sqm.TARGETS))

    def test_refuses_foreign_and_changed_rate(self):
        import copy
        for key in ('rules','queues','schedulers'):
            altered=copy.deepcopy(self.live)
            altered[key].append({})
            with self.assertRaises(ValueError):
                sqm.reload_evidence(self.data,altered,None,'route')
        altered=copy.deepcopy(self.live)
        altered['bindings'][0]['limit_mbps']=190.
        with self.assertRaisesRegex(ValueError,'Live rate'):
            sqm.reload_evidence(self.data,altered,None,'route')

    @contextlib.contextmanager
    def mocked(self):
        with contextlib.ExitStack() as stack:
            for name,value in (
                ('private_dir',self.state),('config_bytes',self.data),
                ('collect_inventory',self.live),('route_identity','route'),
                ('snapshot',self.snap),('verify_online',None)):
                stack.enter_context(patch.object(sqm,name,return_value=value))
            stack.enter_context(patch.object(sqm,'WRITER_LOCK',str(self.state/'writer.lock')))
            stack.enter_context(patch.object(sqm,'open_lock',side_effect=lambda p:open(p,'a')))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield stack.enter_context(patch.object(sqm,'write_rate'))

    def action(self,name):
        uid=sqm.os.geteuid()
        # Only the CLI root gate is mocked; private-file checks must use
        # the real fixture owner on unprivileged Linux CI.
        with patch.object(sqm.os,'geteuid',side_effect=[0]+[uid]*100):
            return sqm.reload_lifecycle('auto','/var/db/adaptive_sqm',name)

    def test_handoff_and_management_guard(self):
        with self.mocked() as write:
            self.assertEqual(self.action('begin'),0)
            self.assertTrue(self.path.exists())
            with self.assertRaisesRegex(RuntimeError,'reload handoff'):
                management.stopped_clean(self.state)
            with self.assertRaisesRegex(RuntimeError,'reload handoff'):
                self.action('begin')
            self.assertEqual(self.action('finish'),0)
            self.assertFalse(self.path.exists())
            write.assert_not_called()

    def test_finish_rejects_changed_route_config_or_signature(self):
        with self.mocked() as write:
            self.action('begin')
            original=self.path.read_bytes()
            for name,val in (
                ('route_identity','new-route'),
                ('config_bytes',config(extra='<system/>')),
                ('snapshot',(self.snap[0],self.snap[1],(('other',),('b',))))):
                with self.subTest(name=name),patch.object(sqm,name,return_value=val):
                    with self.assertRaisesRegex(ValueError,'differs'):
                        self.action('finish')
                    self.assertEqual(self.path.read_bytes(),original)
            write.assert_not_called()

    def test_failed_quorum_and_pending_recovery_block(self):
        with self.mocked() as write:
            with patch.object(sqm,'verify_online',side_effect=ValueError('no quorum')):
                with self.assertRaisesRegex(ValueError,'quorum'):
                    self.action('begin')
            self.assertFalse(self.path.exists())
            (self.state/'recovery.json').touch()
            with self.assertRaisesRegex(RuntimeError,'recovery'):
                self.action('begin')
            self.assertFalse(self.path.exists())
            write.assert_not_called()

    def test_symlink_receipt_holds_start_and_cannot_finish(self):
        self.path.symlink_to(self.state/'missing')
        self.assertTrue(sqm.reload_pending(self.state))
        with self.mocked():
            with self.assertRaises(OSError):
                self.action('finish')
        self.assertTrue(self.path.is_symlink())

if __name__=='__main__': unittest.main()

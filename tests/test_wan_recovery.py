import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
import supervise
import argparse

BEFORE=((10000,10001),(200.,41.),('down','up'))
AFTER=(BEFORE[0],(205.,41.),BEFORE[2])


class WanRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'recovery.json'
        sqm.begin_journal(self.path,'old',BEFORE)
        j=sqm.read_json(self.path)
        j.update(suspended=True,allowed=[list(AFTER[1])],
                 unconfirmed_increase=dict(direction=0,before=list(BEFORE[1]),after=list(AFTER[1])))
        sqm.atomic_json(self.path,j)

    def test_same_route_pending_increase_is_rolled_back(self):
        with patch.object(sqm,'verify_online') as online, patch.object(sqm,'checked_route'), patch.object(sqm,'write_rate',return_value=BEFORE) as write:
            self.assertEqual(sqm.resume_pending_increase(self.path,'old',AFTER),BEFORE)
            online.assert_called_once_with('old')
            write.assert_called_once_with(AFTER,0,200.)
        self.assertTrue(sqm.journal_suspended(self.path))
        self.assertNotIn('unconfirmed_increase',sqm.read_json(self.path))
        self.assertEqual(sqm.begin_journal(self.path,'old',BEFORE,resume=True),[200.,41.])

    def test_no_quorum_retains_pending_without_writing(self):
        original=self.path.read_bytes()
        with patch.object(sqm,'verify_online',side_effect=sqm.WANInterrupted('offline')),patch.object(sqm,'write_rate') as write:
            with self.assertRaises(sqm.WANInterrupted):
                sqm.resume_pending_increase(self.path,'old',AFTER)
            write.assert_not_called()
        self.assertEqual(self.path.read_bytes(),original)

    def test_changed_route_pending_refuses_replay(self):
        with patch.object(sqm,'write_rate') as write:
            with self.assertRaisesRegex(RuntimeError,'changed route'):
                sqm.resume_pending_increase(self.path,'new',AFTER)
            write.assert_not_called()
        self.assertTrue(sqm.journal_suspended(self.path))

    def test_changed_rate_even_on_new_route_refused(self):
        j=sqm.read_json(self.path)
        j.pop('unconfirmed_increase')
        sqm.atomic_json(self.path,j)
        foreign=(AFTER[0],(190.,40.),AFTER[2])
        with patch.object(sqm,'write_rate') as write:
            with self.assertRaisesRegex(RuntimeError,'external bandwidth'):
                sqm.begin_journal(self.path,'new',foreign,resume=True)
            write.assert_not_called()
        self.assertTrue(sqm.journal_suspended(self.path))

    def test_pending_rollback_respects_explicit_floor_and_cap(self):
        original=self.path.read_bytes()
        for floors,caps in (((201.,None),(None,None)),((None,None),(199.,None))):
            with self.subTest(floors=floors,caps=caps), patch.object(sqm,'write_rate') as write:
                with self.assertRaisesRegex(RuntimeError,'outside configured bounds'):
                    sqm.resume_pending_increase(self.path,'old',AFTER,floors,caps)
                write.assert_not_called()
        self.assertEqual(self.path.read_bytes(),original)

    def test_malformed_journal_refused_without_write(self):
        j=sqm.read_json(self.path)
        for initial in ([True,41.],[float('inf'),41.],[200.]):
            with self.subTest(initial=initial):
                import json
                self.path.write_text(json.dumps(dict(j,initial=initial)))
                with patch.object(sqm,'write_rate') as write:
                    with self.assertRaises(ValueError): sqm.read_recovery(self.path)
                    write.assert_not_called()

    def test_duplicate_and_linked_journal_refused(self):
        self.path.write_text('{"schema":1,"schema":1}')
        with self.assertRaises(ValueError): sqm.read_recovery(self.path)
        self.path.unlink()
        target=self.path.with_name('other')
        target.write_text('{}')
        self.path.symlink_to(target)
        with self.assertRaises(OSError): sqm.journal_suspended(self.path)
        self.assertEqual(target.read_text(),'{}')

    def test_restore_route_change_after_write_retains_journal(self):
        with patch.object(sqm,'route_identity',return_value='old'),patch.object(sqm,'snapshot',return_value=AFTER),patch.object(sqm,'verify_online'),patch.object(sqm,'checked_route',side_effect=sqm.WANInterrupted('changed')),patch.object(sqm,'write_rate',return_value=BEFORE):
            with self.assertRaises(sqm.WANInterrupted): sqm.restore_journal(self.path)
        self.assertTrue(self.path.exists())
        self.assertFalse(sqm.journal_suspended(self.path))

    def test_changed_shaper_even_on_new_route_refused(self):
        j=sqm.read_json(self.path)
        j.pop('unconfirmed_increase')
        sqm.atomic_json(self.path,j)
        foreign=((10002,10003),AFTER[1],('other','other'))
        with patch.object(sqm,'write_rate') as write:
            with self.assertRaisesRegex(RuntimeError,'external shaper'):
                sqm.begin_journal(self.path,'new',foreign,resume=True)
            write.assert_not_called()
        self.assertTrue(sqm.journal_suspended(self.path))

    def test_uncertain_rollback_disables_automatic_retry(self):
        with patch.object(sqm,'verify_online'),patch.object(sqm,'write_rate',side_effect=ValueError('uncertain')):
            with self.assertRaises(ValueError):
                sqm.resume_pending_increase(self.path,'old',AFTER)
        self.assertFalse(sqm.journal_suspended(self.path))
        self.assertFalse(supervise.can_retry(sqm.WAN_RETRY,False,False,True,self.path))

    def test_already_restored_no_replay_on_new_route(self):
        j=sqm.read_json(self.path)
        j['allowed']=[list(BEFORE[1]),list(AFTER[1])]
        sqm.atomic_json(self.path,j)
        with patch.object(sqm,'write_rate') as write:
            self.assertEqual(sqm.resume_pending_increase(self.path,'new',BEFORE),BEFORE)
            write.assert_not_called()
        self.assertNotIn('unconfirmed_increase',sqm.read_json(self.path))

    def test_manual_restore_after_uncertain_readback(self):
        journal=sqm.read_json(self.path)
        journal['allowed']=[list(AFTER[1]),list(BEFORE[1])]
        journal['initial']=[180.,35.]
        for live in (BEFORE,AFTER):
            sqm.atomic_json(self.path,journal)
            def write(state,index,value):
                rates=list(state[1])
                rates[index]=value
                return state[0],tuple(rates),state[2]
            with patch.object(sqm,'route_identity',return_value='old'), \
                    patch.object(sqm,'snapshot',return_value=live), \
                    patch.object(sqm,'ping',return_value=8), \
                    patch.object(sqm,'write_rate',side_effect=write) as writes:
                self.assertEqual(sqm.restore_journal(self.path),(180.,35.))
                self.assertEqual(writes.call_count,2)
                self.assertFalse(self.path.exists())
        sqm.atomic_json(self.path,journal)
        with patch.object(sqm,'route_identity',return_value='old'), \
                patch.object(sqm,'snapshot',return_value=(BEFORE[0],(201.,41.),BEFORE[2])), \
                patch.object(sqm,'write_rate') as writes:
            with self.assertRaisesRegex(RuntimeError,'external bandwidth change'):
                sqm.restore_journal(self.path)
            writes.assert_not_called()
            self.assertEqual(sqm.read_json(self.path),journal)

    def test_manual_restore_requires_fresh_quorum(self):
        original=self.path.read_bytes()
        with patch.object(sqm,'route_identity',return_value='old'),patch.object(sqm,'snapshot',return_value=AFTER),patch.object(sqm,'ping',return_value=None),patch.object(sqm,'write_rate') as write:
            with self.assertRaises(sqm.WANInterrupted):
                sqm.restore_journal(self.path)
            write.assert_not_called()
        self.assertEqual(self.path.read_bytes(),original)

    def test_quorum_route_change_refuses_recovery(self):
        with patch.object(sqm,'route_identity',side_effect=['old','new']),patch.object(sqm,'ping',return_value=8):
            with self.assertRaises(sqm.WANInterrupted):
                sqm.verify_online('old')

    def test_supervisor_rejects_route_change_during_ping(self):
        args=argparse.Namespace(startup_timeout=120)
        # First batch spans a route change; only the final two batches count.
        with patch.object(sqm,'route_identity',side_effect=['old','new','new','new','new','new']),patch.object(sqm,'ping',return_value=8),patch.object(supervise.time,'sleep') as sleep:
            self.assertTrue(supervise.wait_online(args,lambda:False))
            self.assertEqual(sleep.call_count,2)


if __name__=='__main__':
    unittest.main()

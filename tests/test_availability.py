import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import adaptive_sqm as sqm
import overview
import supervise

SCOPE='a'*64

class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state=Path(self.tmp.name)

    def test_batch_preserves_observations_and_gaps(self):
        writer=supervise.AvailabilityWriter(self.state,SCOPE)
        with patch.object(sqm,'atomic_json',wraps=sqm.atomic_json) as save:
            for n in range(11):
                writer.record(n*60,'Q')
                self.assertLessEqual(len(writer.pending),4)
            self.assertEqual(save.call_count,3)
            writer.record(660,'Q')
            writer.record(780,'Q')
            writer.record(840,'Q')
            writer.record(900,'M')
            writer.record(960,'W')
            writer.record(900,'Q')
            self.assertEqual(sqm.availability_document(self.state)['slots'],'Q'*12+'?QQMW')
            writer.record(1020,'Q')
            writer.record(1080,'Q')
            writer.flush()
            self.assertTrue(sqm.availability_document(self.state)['slots'].endswith('MWQQ'))

    def test_batch_failure_does_not_fabricate_minutes(self):
        writer=supervise.AvailabilityWriter(self.state,SCOPE)
        for n in range(5): writer.record(n*60,'Q')
        with patch.object(sqm,'atomic_json',side_effect=OSError), self.assertRaises(OSError):
            writer.record(300,'Q')
        writer.record(360,'Q')
        self.assertEqual(sqm.availability_document(self.state)['slots'],'Q?????Q')
        for prior,code in [((8,),'M'),((7,),'Q'),(tuple(range(10)),'Q'),(tuple(range(1,9)),'M'),((8.,),'Q')]:
            with self.assertRaises(ValueError):
                sqm.availability_record(self.state,SCOPE,540,code,prior=prior)

    def test_mature_quorum_resets_on_boundary_and_write_failure(self):
        for failure in (False,True):
            with tempfile.TemporaryDirectory() as root:
                writer=supervise.AvailabilityWriter(root,SCOPE)
                for n in range(49):
                    writer.record(n*60,'Q')
                self.assertEqual(writer.pending,list(range(40,49)))
                self.assertEqual(sqm.availability_document(root)['slots'],'Q'*40)
                if failure:
                    with patch.object(sqm,'atomic_json',side_effect=OSError),self.assertRaises(OSError):
                        writer.record(49*60,'Q')
                else:
                    writer.record(49*60,'Q')
                    self.assertFalse(writer.pending)
                writer.record(50*60,'W')
                self.assertEqual(writer.clean_batches,0)
                self.assertEqual(sqm.availability_document(root)['slots'],
                                 'Q'*40+('?' if failure else 'Q')*10+'W')
                with self.assertRaises(ValueError):
                    sqm.availability_record(root,SCOPE,71*60,'Q',prior=tuple(range(51,71)))

    def test_hour_of_clean_batches_then_loss_or_failed_checkpoint(self):
        for failure in (False,True):
            with tempfile.TemporaryDirectory() as root:
                writer=supervise.AvailabilityWriter(root,SCOPE)
                for n in range(84):
                    writer.record(n*60,'Q')
                self.assertEqual(writer.pending,list(range(70,84)))
                if failure:
                    with patch.object(sqm,'atomic_json',side_effect=OSError),self.assertRaises(OSError):
                        writer.record(84*60,'Q')
                else:
                    writer.record(84*60,'Q')
                writer.record(85*60,'M')
                self.assertEqual(writer.clean_batches,0)
                self.assertEqual(sqm.availability_document(root)['slots'],'Q'*70+('?' if failure else 'Q')*15+'M')

    def test_long_quorum_batch_resets_on_gap_loss_and_io_error(self):
        for failure in (False,True):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as root:
                writer=supervise.AvailabilityWriter(root,SCOPE)
                for n in range(23):
                    writer.record(n*60,'Q')
                self.assertEqual(writer.pending,list(range(16,23)))
                self.assertEqual(sqm.availability_document(root)['slots'],'Q'*16)
                if failure:
                    with patch.object(sqm,'atomic_json',side_effect=OSError),self.assertRaises(OSError):
                        writer.record(23*60,'Q')
                writer.record(24*60,'M')
                self.assertEqual(writer.clean_batches,0)
                self.assertEqual(sqm.availability_document(root)['slots'],
                                 ('Q'*16+'?'*8 if failure else 'Q'*23+'?')+'M')
                for m in range(25,31):
                    writer.record(m*60,'Q')
                self.assertEqual(writer.pending,[])
                self.assertEqual(writer.clean_batches,1)

    def test_phase_boundary_restarts_even_with_no_pending_minutes(self):
        writer=supervise.AvailabilityWriter(self.state,SCOPE)
        for n in range(16):
            writer.record(n*60,'Q')
        self.assertEqual(writer.clean_batches,3)
        writer.boundary()
        writer.record(16*60,'Q')
        self.assertEqual(writer.clean_batches,0)
        self.assertEqual(sqm.availability_document(self.state)['slots'],'Q'*17)

    def test_long_steady_checkpoint_is_bounded_and_loses_no_gap(self):
        for end in ('success','error','gap','waiting','loss','unknown','phase'):
            with self.subTest(end=end),tempfile.TemporaryDirectory() as root:
                writer=supervise.AvailabilityWriter(root,SCOPE)
                for n in range(149):
                    writer.record(n*60,'Q')
                self.assertEqual(writer.clean_batches,13)
                self.assertEqual(writer.pending,list(range(130,149)))
                self.assertEqual(sqm.availability_document(root)['slots'],'Q'*130)
                expected='Q'*149
                if end=='error':
                    with patch.object(sqm,'atomic_json',side_effect=OSError),self.assertRaises(OSError):
                        writer.record(149*60,'Q')
                    writer.record(150*60,'Q')
                    expected='Q'*130+'?'*20+'Q'
                elif end=='phase':
                    writer.boundary()
                elif end=='gap':
                    writer.record(151*60,'Q')
                    expected+='??Q'
                else:
                    code={'success':'Q','waiting':'W','loss':'M','unknown':'?'}[end]
                    writer.record(149*60,code)
                    expected+=code
                self.assertEqual(writer.pending,[])
                self.assertEqual(writer.clean_batches,13 if end=='success' else 0)
                self.assertEqual(sqm.availability_document(root)['slots'],expected)

    def test_week_summary_matches_scalar_counts_across_cutoffs(self):
        slots='QW?M'*2520
        row=dict(schema=1,scope=SCOPE,first_minute=1,slots=slots)
        path=self.state/'availability.json'
        sqm.atomic_json(path,row)
        for gap in (0,1,1439,1440,10079,10080,20000):
            got=sqm.availability_summary(self.state,(len(slots)+gap)*60)
            for name,size in [('day',1440),('week',10080)]:
                window=(slots+'?'*gap)[-size:]
                self.assertEqual(got[name],dict(quorum=window.count('Q'),missing=window.count('M'),
                    waiting=window.count('W'),unknown=window.count('?')))
        for suffix in ('\n','q','\0','é'):
            sqm.atomic_json(path,dict(row,slots=slots[:-1]+suffix))
            with self.assertRaises(ValueError):
                sqm.availability_document(self.state)

    def test_empty_unknown(self):
        self.assertIsNone(sqm.availability_summary(self.state,600))

    def test_persist_and_gap_without_inventing_availability(self):
        sqm.availability_record(self.state,SCOPE,600,'Q')
        sqm.availability_record(self.state,SCOPE,780,'M')
        sqm.availability_record(self.state,SCOPE,840,'W')
        self.assertEqual(sqm.availability_document(self.state)['slots'],'Q??MW')
        result=sqm.availability_summary(self.state,900)
        self.assertEqual(result['day'],dict(quorum=1,missing=1,waiting=1,unknown=1437))
        self.assertEqual(sum(result['week'].values()),10080)

    def test_same_minute_and_clock_rollback_ignored(self):
        sqm.availability_record(self.state,SCOPE,600,'Q')
        original=(self.state/'availability.json').read_bytes()
        self.assertFalse(sqm.availability_record(self.state,SCOPE,659,'M'))
        self.assertFalse(sqm.availability_record(self.state,SCOPE,540,'W'))
        self.assertEqual((self.state/'availability.json').read_bytes(),original)
        self.assertIsNone(sqm.availability_summary(self.state,540))

    def test_bounded_retention_large_gap(self):
        sqm.availability_record(self.state,SCOPE,60,'Q')
        sqm.availability_record(self.state,SCOPE,60*20000,'M')
        row=sqm.availability_document(self.state)
        self.assertEqual(len(row['slots']),10080)
        self.assertEqual(row['slots'].count('Q'),0)
        self.assertEqual(sqm.availability_summary(self.state,60*20000)['week']['unknown'],10079)
        self.assertLess((self.state/'availability.json').stat().st_size,16384)

    def test_scope_change_does_not_mix_measurements(self):
        sqm.availability_record(self.state,SCOPE,600,'Q')
        sqm.availability_record(self.state,'b'*64,660,'M')
        self.assertEqual(sqm.availability_document(self.state)['slots'],'M')

    def test_corrupt_file_preserved(self):
        p=self.state/'availability.json'
        p.write_text('{"schema":1}')
        p.chmod(0o600)
        with self.assertRaises(ValueError): sqm.availability_record(self.state,SCOPE,600,'Q')
        self.assertEqual(p.read_text(),'{"schema":1}')
        self.assertIsNone(overview.overview(self.state)['availability_history'])

    def test_symlink_and_oversized_file_refused(self):
        p=self.state/'availability.json'
        other=self.state/'other'
        other.write_text('secret')
        p.symlink_to(other)
        with self.assertRaises(OSError): sqm.availability_record(self.state,SCOPE,600,'Q')
        self.assertEqual(other.read_text(),'secret')
        p.unlink()
        p.write_text('x'*16385)
        p.chmod(0o600)
        with self.assertRaises(ValueError): sqm.availability_document(self.state)

    def test_overview_exposes_only_counts(self):
        sqm.availability_record(self.state,SCOPE,600,'Q')
        with patch.object(sqm.time,'time',return_value=660):
            row=overview.overview(self.state)
        self.assertEqual(row['availability_history']['day']['quorum'],1)
        self.assertNotIn(SCOPE,json.dumps(row))

class ClassificationTests(unittest.TestCase):
    def test_no_ipv4_and_route_mismatch(self):
        with patch.object(sqm,'run',return_value='pppoe0: flags'):
            with self.assertRaises(sqm.WANInterrupted) as exc: sqm.checked_route()
        self.assertEqual(exc.exception.reason,'wan_no_ipv4')
        with patch.object(sqm,'run',side_effect=[' inet 192.0.2.2\n',' interface: em0\n']):
            with self.assertRaises(sqm.WANInterrupted) as exc: sqm.checked_route()
        self.assertEqual(exc.exception.reason,'probe_route_mismatch')

    def test_route_changed_and_generic_failure(self):
        with patch.object(sqm,'route_identity',return_value='new'):
            with self.assertRaises(sqm.WANInterrupted) as exc: sqm.checked_route('old')
        self.assertEqual(exc.exception.reason,'route_changed')
        with patch.object(sqm,'route_identity',side_effect=OSError('private')):
            with self.assertRaises(sqm.WANInterrupted) as exc: sqm.checked_route()
        self.assertEqual(exc.exception.reason,'route_check_failed')

    def test_readiness_reason_when_quorum_missing(self):
        args=argparse.Namespace(startup_timeout=0)
        with patch.object(sqm,'route_identity',return_value='same'),patch.object(sqm,'ping',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'quorum timeout'):
                supervise.wait_online(args,lambda:False)
        self.assertEqual(args.wait_reason,'probe_quorum_lost')

    def test_shaper_change_classification_no_write(self):
        live=((1,2),(200.,40.),('a','b'))
        with patch.object(sqm,'write_rate') as write:
            self.assertIsNone(sqm.shaper_change_kind(live,live))
            self.assertEqual(sqm.shaper_change_kind(live,((3,4),live[1],live[2])),'scheduler_ids_changed')
            self.assertEqual(sqm.shaper_change_kind(live,(live[0],live[1],('c','b'))),'scheduler_signature_changed')
            self.assertEqual(sqm.shaper_change_kind(live,(live[0],(190.,40.),live[2])),'scheduler_rates_changed')
            write.assert_not_called()

    def test_missing_rc_active_flag_defaults_observe(self):
        script=Path(__file__).resolve().parents[1]/'contrib/freebsd/adaptive_sqm'
        self.assertIn(': ${adaptive_sqm_active:=NO}',script.read_text())

if __name__=='__main__': unittest.main()

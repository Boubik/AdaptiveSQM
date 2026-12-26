"""Stopped promotion planning, with all native mutation/reads mocked."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import native_operating_review as review
import supervised_runtime as runtime
from test_setup import config,live


class OperatingReviewTests(unittest.TestCase):
    def test_stop_progress_read_only_and_daily_limit(self):
        status,_,rows,spec=self.auto_fixture()
        state=self.path.parent
        target=rows[-1]['limit_mbps']
        sqm.atomic_json(state/'status.json',dict(status,phase='running'))
        journal=dict(initial=[155.,30.],allowed=[target])
        sqm.atomic_json(state/'recovery.json',journal)
        sqm.atomic_json(self.path,dict(schema=1,scope='d'*64,entries=[
            dict(rate_kbit=v,confirmed_at=99900) for v in spec['after_kbit']]))
        import json
        for name,part in [('history.previous.jsonl',rows[:7]),('history.jsonl',rows[7:])]:
            path=state/name
            path.write_text(''.join(json.dumps(r)+'\n' for r in part))
            path.chmod(0o600)
        snapshot=lambda:{f.name:f.read_bytes() for f in state.iterdir()}
        before=snapshot()
        result=sqm.stop_progress(state,100000)
        self.assertEqual(result['reason'],'check_on_stop')
        self.assertEqual(result['windows'],16)
        self.assertEqual(before,snapshot())
        self.assertNotIn(status['runtime_session'],str(result))
        self.assertIsNone(sqm.stop_progress(state,100031))
        sqm.atomic_json(state/'last-operating-attempt.json',dict(session='a'*64,attempted_at=99900))
        self.assertEqual(sqm.stop_progress(state,100000)['cooldown_seconds'],86300)
        sqm.atomic_json(state/'recovery.json',dict(journal,unconfirmed_increase=True))
        self.assertEqual(sqm.stop_progress(state,100000)['reason'],'unsettled')

    def test_stop_progress_suffix_breaks_at_changed_window(self):
        _,_,rows,_=self.auto_fixture()
        check=lambda:sqm.stop_history_progress(rows,128,[204.1,31.7],100000)
        rows[6]['aggregate']['limit_max_mbps']=[209.,31.7]
        self.assertEqual(check()['windows'],9)
        rows[-1]['probe_quorum']=False
        self.assertEqual(check()['windows'],0)
        self.assertFalse(check()['stable'])

    def test_promotion_timestamp_and_legacy_receipt(self):
        def stamp(data,value):
            return data.replace(b'<TrafficShaper ',b'<TrafficShaper persisted_at="'+value+b'" ')
        self.data=stamp(self.data,b'1798115940.507')
        _,_,receipt=self.transaction()
        updated=self.updated()
        current=updated.replace(b'1798115940.507',b'1798117346.33')
        self.assertNotEqual(sqm.runtime_shaper_scope(current,self.binding)[0],
                            sqm.runtime_shaper_scope(updated,self.binding)[0])
        self.assertEqual(self.observe(receipt,current)['state'],'saved_apply_required')
        legacy=dict(receipt,after_scope=sqm.runtime_shaper_scope(updated,self.binding)[0])
        lookup=review.legacy_scope_matches
        with patch.object(review,'legacy_scope_matches',side_effect=lambda root,r:lookup(root,r,self.path.parent)):
            backup=self.path.parent/'config-1798117346.3282.xml'
            backup.write_bytes(current)
            with self.assertRaisesRegex(ValueError,'promotion_anchor_changed'):
                self.observe(legacy,current)
            backup.write_bytes(self.data)
            self.assertEqual(self.observe(legacy,current)['state'],'saved_apply_required')
            new_live=(self.snapshot[0],(194.1,41.),self.snapshot[2])
            self.assertEqual(self.observe(legacy,current,new_live)['state'],'promoted_anchor_verified')
            for r in (legacy,receipt):
                for changed in (current.replace(b'1798117346.33',b'bad'),
                        current.replace(b'<TrafficShaper ',b'<TrafficShaper extra="1" '),
                        current.replace(b'<queue ',b'<queue persisted_at="1" ',1),
                        current.replace(b'<mask>none',b'<mask>src-ip',1)):
                    with self.assertRaisesRegex(ValueError,'promotion_anchor_changed'):
                        self.observe(r,changed)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'operating-rates.json'
        self.data=config()
        self.binding=sqm.binding_from_plan(sqm.setup_plan(sqm.persistent_shaper(self.data),live()))
        self.snapshot=((10000,10001),(200.,41.),(('down',),('up',)))
        self.source='a'*64
        signature,rates=broker_evidence.snapshot_fields(self.snapshot)
        self.cfg=runtime.Config('igc0',sqm.binding_token(self.binding),tuple(sqm.DEFAULT_TARGETS),
                                (None,None),(None,None),(20.,30.,50.),None)
        floor,cap=self.cfg.bounds(rates)
        self.policy=broker_policy.Policy('c'*64,
            broker_evidence.fingerprint([self.source,signature]),'b'*64,rates,floor,cap)
        self.now=2000000.
        self.checkpoint=runtime.OperatingCheckpoint(self.path,self.policy,self.source,clock=lambda:self.now)

    def plan(self,checkpoint=None):
        return review.promotion(checkpoint or self.checkpoint,self.cfg,self.data,self.binding,self.snapshot)

    def test_exact_scoped_checkpoint_promotes_only_changed_direction(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        self.assertEqual(spec['before_kbit'],[200000,41000])
        self.assertEqual(spec['after_kbit'],[194100,41000])
        self.assertEqual(len(token),64)
        self.assertNotEqual(review.expected_scope(self.data,spec),sqm.runtime_shaper_scope(self.data,self.binding)[0])
        self.assertEqual(self.plan(),(spec,token))
        self.now+=runtime.OperatingCheckpoint.MAX_AGE+1
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()

    def test_scope_and_invalid_or_missing_checkpoint_refused(self):
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()
        self.checkpoint.record(0,194100,self.now)
        wrong=runtime.OperatingCheckpoint(self.path,self.policy,'d'*64,clock=lambda:self.now)
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan(wrong)
        self.checkpoint.entries[0]['confirmed_at']=self.now+1
        with self.assertRaisesRegex(ValueError,'no_matching'):
            self.plan()

    def test_review_token_binds_checkpoint_and_config(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        self.checkpoint.record(0,194100,self.now-1)
        self.assertNotEqual(self.plan()[1],token)
        self.checkpoint.record(0,194100,self.now)
        self.data=config(extra='<dummy>changed</dummy>')
        self.assertNotEqual(self.plan()[1],token)

    def transaction(self):
        self.checkpoint.record(0,194100,self.now)
        spec,token=self.plan()
        first=(spec,token,self.data,self.snapshot,self.policy.route)
        path=self.path.parent/sqm.RELOAD_RECEIPT
        receipt=review.promotion_receipt(first,'e'*64,'igc0')
        return first,path,receipt

    def observe(self,receipt,data=None,live=None,**changes):
        args=dict(route=self.policy.route,binding=self.binding,rc_revision='e'*64,interface='igc0')
        args.update(changes)
        return review.pending_observation(receipt,data or self.data,live or self.snapshot,**args)

    def updated(self):
        return self.data.replace(b'<bandwidth>200</bandwidth><bandwidthMetric>Mbit',
                                  b'<bandwidth>194100</bandwidth><bandwidthMetric>Kbit',1)

    def test_commit_refuses_drift_and_never_replays_uncertain_save(self):
        first,path,receipt=self.transaction()
        spec,token,*_=first
        save=Mock()
        read=Mock(return_value=first)
        guard=Mock()
        kw=dict(path=path,rc_revision='e'*64,interface='igc0',save=save,observe_after=Mock())
        with self.assertRaisesRegex(ValueError,'confirmation_changed'):
            review.commit_review(first,'d'*64,read,guard,**kw)
        save.assert_not_called()
        self.assertFalse(path.exists())
        read.return_value=None
        with self.assertRaisesRegex(ValueError,'observation_changed'):
            review.commit_review(first,token,read,guard,**kw)
        save.assert_not_called()
        self.assertFalse(path.exists())
        read.return_value=first
        def fail_after_prepare(spec):
            self.assertEqual(sqm.bounded_private_json(path,16384),receipt)
            raise OSError('private')
        save.side_effect=fail_after_prepare
        with self.assertRaisesRegex(ValueError,'native_save_uncertain'):
            review.commit_review(first,token,read,guard,**kw)
        save.assert_called_once_with(spec)
        self.assertTrue(path.exists())
        with self.assertRaisesRegex(ValueError,'promotion_handoff_pending'):
            review.commit_review(first,token,read,guard,**kw)
        save.assert_called_once_with(spec)

    def test_commit_checks_expected_scope_and_retains_handoff(self):
        first,path,receipt=self.transaction()
        save=Mock()
        result=review.commit_review(first,first[1],Mock(return_value=first),Mock(),
            path=path,rc_revision='e'*64,interface='igc0',save=save,
            observe_after=lambda r:self.observe(r,self.updated()))
        save.assert_called_once_with(first[0])
        self.assertTrue(result['apply_required'])
        self.assertTrue(result['handoff_pending'])
        self.assertEqual(sqm.bounded_private_json(path,16384),receipt)
        with self.assertRaisesRegex(RuntimeError,'handoff pending'):
            sqm.require_no_reload(path.parent)
        sqm.require_no_reload(path.parent,expected=receipt)
        with self.assertRaisesRegex(RuntimeError,'handoff changed'):
            sqm.require_no_reload(path.parent,expected=dict(receipt,interface='igc1'))

    def test_pending_exact_original_saved_and_applied_states(self):
        first,path,receipt=self.transaction()
        new_live=(self.snapshot[0],(194.1,41.),self.snapshot[2])
        original=self.observe(receipt)
        saved=self.observe(receipt,self.updated())
        applied=self.observe(receipt,self.updated(),new_live)
        self.assertEqual([x['state'] for x in (original,saved,applied)],
            ['original_anchor_verified','saved_apply_required','promoted_anchor_verified'])
        self.assertEqual(len({x['confirmation_token'] for x in (original,saved,applied)}),3)
        for data,live in ((self.data,new_live),
                (self.updated(),(self.snapshot[0],(190.,41.),self.snapshot[2])),
                (self.updated().replace(b'<mask>none</mask>',b'<mask>src-ip</mask>',1),new_live)):
            with self.assertRaisesRegex(ValueError,'promotion_anchor_changed'):
                self.observe(receipt,data,live)
        for changes in (dict(route='d'*64),dict(rc_revision='d'*64),dict(interface='igc1')):
            with self.assertRaisesRegex(ValueError,'promotion_identity_changed'):
                self.observe(receipt,**changes)
        with self.assertRaisesRegex(ValueError,'promotion_identity_changed'):
            self.observe(receipt,self.updated(),((10,11),new_live[1],new_live[2]))

    def test_handoff_resolves_only_verified_equal_anchors_never_mutates_config(self):
        first,path,receipt=self.transaction()
        original=self.observe(receipt)
        saved=self.observe(receipt,self.updated())
        applied=self.observe(receipt,self.updated(),(self.snapshot[0],(194.1,41.),self.snapshot[2]))
        sqm.atomic_json(path,receipt)
        with self.assertRaisesRegex(ValueError,'promotion_apply_required'):
            review.finish_review(path,receipt,saved['confirmation_token'],lambda:saved,Mock())
        with self.assertRaisesRegex(ValueError,'confirmation_changed'):
            review.finish_review(path,receipt,original['confirmation_token'],lambda:applied,Mock())
        with self.assertRaisesRegex(ValueError,'observation_changed'):
            review.finish_review(path,receipt,applied['confirmation_token'],Mock(side_effect=[applied,original]),Mock())
        self.assertTrue(path.exists())
        for row in (original,applied):
            sqm.atomic_json(path,receipt)
            result=review.finish_review(path,receipt,row['confirmation_token'],lambda:row,
                lambda r:sqm.require_no_reload(path.parent,expected=r))
            self.assertEqual(result['resolved_anchor'],row['state'])
            self.assertFalse(result['handoff_pending'])
            self.assertFalse(path.exists())

    def test_unrelated_xml_change_invalidates_completion_token(self):
        first,path,receipt=self.transaction()
        original=self.observe(receipt)
        changed=self.observe(receipt,self.data.replace(b'</opnsense>',b'<dummy>changed</dummy></opnsense>'))
        self.assertNotEqual(original['confirmation_token'],changed['confirmation_token'])
        self.assertEqual(changed['state'],original['state'])

    def test_malformed_handoff_never_grants_bypass(self):
        first,path,receipt=self.transaction()
        for bad in (dict(receipt,schema=True),dict(receipt,before_kbit=[True,41000]),
                    dict(receipt,after_kbit=receipt['before_kbit']),dict(receipt,kind='reload'),
                    dict(receipt,after_scope='untrusted'),dict(receipt,extra='private')):
            with self.assertRaises(ValueError):
                review.validate_receipt(bad)

    def test_report_redacts_proof_and_never_treats_receipt_as_live(self):
        first,path,receipt=self.transaction()
        self.assertIsNone(sqm.promotion_handoff_projection(path.parent))
        sqm.atomic_json(path,receipt)
        row=sqm.promotion_handoff_projection(path.parent)
        self.assertEqual(row['target_mbps'],[194.1,41.])
        self.assertEqual(row['state'],'verification_required')
        self.assertNotIn(receipt['route'],str(row))
        self.assertNotIn(receipt['review_token'],str(row))
        sqm.atomic_json(path,dict(receipt,signature='invalid'))
        self.assertIsNone(sqm.promotion_handoff_projection(path.parent))
        with self.assertRaises(RuntimeError):
            sqm.require_no_reload(path.parent)

    def auto_fixture(self):
        session='c'*64
        status=dict(runtime_session=session,supervisor_pid=128,updated_at=100000,
            phase='stopped',runtime='isolated',mode='active',version=sqm.VERSION)
        stop=dict(runtime_session=session,supervisor_pid=128,version=sqm.VERSION,
            event='supervisor_finished',outcome='stopped',requested_stop=True,
            fault=False,reason='sigterm',worker_status=0)
        rates=[204.1,31.7]
        history=[dict(version=sqm.VERSION,supervisor_pid=128,mode='apply_service',
            updated_at=99990-60*(15-i),baseline_ready=True,probe_quorum=True,
            limit_mbps=rates,aggregate=dict(limit_min_mbps=rates,limit_max_mbps=rates,
            samples=58)) for i in range(16)]
        return status,stop,history,dict(before_kbit=[155000,30000],after_kbit=[204100,31700])

    def test_automatic_requires_recent_clean_matching_session(self):
        status,stop,rows,spec=self.auto_fixture()
        self.assertEqual(review.stable_stop(status,stop,rows,spec,100010),'c'*64)
        for changes in (dict(fault=True),dict(worker_status=2),dict(outcome='fault'),
                        dict(runtime_session='a'*64),dict(requested_stop=False)):
            with self.assertRaises(ValueError):
                review.stable_stop(status,dict(stop,**changes),rows,spec,100010)
        for now in (99999,100301):
            with self.assertRaises(ValueError):
                review.stable_stop(status,stop,rows,spec,now)

    def test_automatic_rejects_tentative_minute_and_missing_evidence(self):
        status,stop,rows,spec=self.auto_fixture()
        for change in (dict(aggregate=dict(rows[2]['aggregate'],limit_max_mbps=[205.1,31.7])),
                       dict(probe_quorum=False),dict(baseline_ready=False),dict(supervisor_pid=22),
                       dict(updated_at=99991),dict(aggregate={}),dict(limit_mbps=[155,30])):
            with self.assertRaisesRegex(ValueError,'stable_history'):
                review.stable_stop(status,stop,rows[:2]+[dict(rows[2],**change)]+rows[3:],spec,100010)
        with self.assertRaisesRegex(ValueError,'change_below'):
            review.stable_stop(status,stop,rows,dict(spec,before_kbit=[204000,31700]),100010)

    def test_auto_check_read_only_and_reservation_survives_restart(self):
        status,stop,rows,spec=self.auto_fixture()
        state=self.path.parent
        sqm.atomic_json(state/'status.json',status)
        sqm.atomic_json(state/'last-isolated-stop.json',stop)
        with patch.object(review.time,'time',return_value=100010),patch.object(sqm,'read_history',return_value=rows):
            review.automatic_check(state,spec)
            path=state/'last-operating-attempt.json'
            self.assertFalse(path.exists())
            review.automatic_check(state,spec,reserve=True)
            self.assertTrue(path.exists())
            with self.assertRaisesRegex(ValueError,'cooldown'):
                review.automatic_check(state,spec)
            for stamp in (100011,100000):
                sqm.atomic_json(path,dict(session='d'*64,attempted_at=stamp))
                with self.assertRaisesRegex(ValueError,'cooldown'):
                    review.automatic_check(state,spec)
            sqm.atomic_json(path,dict(session='d'*64,attempted_at=13610))
            review.automatic_check(state,spec)

    def test_reservation_failure_stops_before_prepare(self):
        first,path,receipt=self.transaction()
        save=Mock()
        with self.assertRaises(OSError):
            review.commit_review(first,first[1],lambda:first,Mock(),path=path,
                rc_revision='e'*64,interface='igc0',save=save,observe_after=Mock(),
                reserve=Mock(side_effect=OSError()))
        self.assertFalse(path.exists())
        save.assert_not_called()

    def test_apply_requires_exact_readback_and_never_retries(self):
        saved=dict(state='saved_apply_required',confirmation_token='old')
        after=dict(state='promoted_anchor_verified',confirmation_token='new')
        ok=Mock(returncode=0,stdout='OK\n')
        for failed in range(4):
            finish=Mock()
            with patch.object(review.subprocess,'run',side_effect=[ok]*failed+[Mock(returncode=0,stdout='ERR')]) as run:
                with self.assertRaisesRegex(ValueError,'apply_uncertain'):
                    review.apply_saved(saved,lambda:saved,Mock(),finish,wait=Mock())
                self.assertEqual(run.call_count,failed+1)
                finish.assert_not_called()
        with patch.object(review.subprocess,'run',return_value=ok) as run:
            finish=Mock()
            review.apply_saved(saved,Mock(side_effect=[saved,after]),Mock(),finish)
            self.assertEqual([x.args[0][1:] for x in run.call_args_list],[
                ['template','reload','OPNsense/Shaper'],['template','reload','OPNsense/IPFW'],
                ['shaper','reload'],['ipfw','reload']])
            finish.assert_called_once_with('new')
            run.reset_mock()
            review.apply_saved(after,lambda:after,Mock(),finish)
            run.assert_not_called()
            with self.assertRaises(ValueError):
                review.apply_saved(saved,lambda:after,Mock(),finish)
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError,'settings_changed'):
                review.apply_saved(saved,lambda:saved,Mock(side_effect=[None,ValueError('settings_changed')]),finish)
            self.assertEqual(run.call_count,1)
            with self.assertRaisesRegex(ValueError,'apply_uncertain'):
                review.apply_saved(saved,lambda:saved,Mock(),finish,wait=Mock())
            self.assertEqual(finish.call_count,2)

    def test_delayed_apply_rechecks_only_unchanged_pending(self):
        saved=dict(state='saved_apply_required',confirmation_token='old')
        after=dict(state='promoted_anchor_verified',confirmation_token='new')
        for observations,delays,success in (
                ([saved,saved,saved,after],[.25,.5],True),
                ([saved,dict(saved,confirmation_token='drift')],[],False),
                ([saved]*5,[.25,.5,1.],False)):
            finish=Mock()
            waits=[]
            read=Mock(side_effect=observations)
            with patch.object(review.subprocess,'run',return_value=Mock(returncode=0,stdout='OK')) as run:
                if success:
                    review.apply_saved(saved,read,Mock(),finish,wait=waits.append)
                    finish.assert_called_once_with('new')
                else:
                    with self.assertRaisesRegex(ValueError,'apply_uncertain'):
                        review.apply_saved(saved,read,Mock(),finish,wait=waits.append)
                    finish.assert_not_called()
                self.assertEqual(waits,delays)
                self.assertEqual(run.call_count,4)

    def test_php_root_preflight(self):
        with patch.object(review.subprocess,"run") as run:
            run.return_value=Mock(returncode=0,stdout=b"")
            review.check_native_root()
            self.assertEqual(run.call_args.args[0][-1],"--check-root")
            for code,out in ((1,b""),(0,b"unexpected")):
                run.return_value=Mock(returncode=code,stdout=out)
                with self.assertRaisesRegex(ValueError,"php_root_unverified"):
                    review.check_native_root()

    def test_native_helper_fixed_arguments_and_no_reload(self):
        spec={'fixture':True}
        with patch.object(review.subprocess,'run',return_value=Mock(returncode=0,stdout='{"status":"saved"}')) as run:
            review.save_native(spec)
        args,kw=run.call_args
        self.assertEqual(args[0],['/usr/local/bin/php',str(ROOT/'scripts/native_operating_save.php')])
        self.assertNotIn('shell',kw)


if __name__=='__main__':
    unittest.main()

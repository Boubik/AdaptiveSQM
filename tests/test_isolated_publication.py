"""Broker publication, history and reader integration without native mutation."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import isolated_telemetry as telemetry
import overview

SESSION='a'*64


def sample(sequence=1,**changes):
    row=dict(sequence=sequence,observed_rates_kbit=[200000,40000],
        verified_rates_kbit=[200000,40000],traffic_mbps=[195.,1.],
        raw_excess_ms=5.,excess_ms=4.,baseline_ready=True,probe_quality=True,
        committed=False,gain_confirmed=False)
    row.update(changes)
    return row


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.now=time.time()
        self.clock=0.
        self.status=dict(version=sqm.VERSION,phase='running',runtime='isolated',
            runtime_session=SESSION,worker_pid=101,supervisor_pid=100,
            updated_at=self.now,profile='performance')
        sqm.atomic_json(self.state/'status.json',self.status)
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                                            clock=lambda:self.clock)
        self.patcher=patch.object(sqm.os,'kill',return_value=None)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_status_parse_reuse_never_reuses_selection(self):
        path=self.state/'status.json'
        with patch.object(sqm,'_decode_private_json',wraps=sqm._decode_private_json) as decode:
            for n in range(10): self.assertTrue(self.publisher.selected(self.now+n))
            with self.assertRaises(ValueError): self.publisher.selected(self.now+31)
            self.assertEqual(decode.call_count,1)
            sqm.atomic_json(path,dict(self.status,worker_pid=102))
            with self.assertRaises(ValueError): self.publisher.selected(self.now)
            self.assertEqual(decode.call_count,2)
            path.unlink()
            with self.assertRaises(FileNotFoundError): self.publisher.selected(self.now)

    def test_fault_history_is_private_and_session_scoped(self):
        import diagnostics
        row=dict(ts='2026-12-23T03:31:01+00:00',event='isolated_runtime_fault',
                 reason='evidence_freshness_expired',module='broker_policy',line=140,
                 transaction_stage='prepare',message='SECRET')
        self.publisher.record_fault(row)
        stop=dict(self.status,schema=1,event='supervisor_finished',ts=row['ts'],
                  reason='unresolved_recovery',fault=True,outcome='fault',
                  requested_stop=False,worker_status=2)
        sqm.atomic_json(self.state/'last-isolated-stop.json',stop)
        result=diagnostics.fault_summary(self.state)
        self.assertTrue(result['matches_reported_session'])
        self.assertEqual(result['supervisor_reason'],'unresolved_recovery')
        self.assertEqual(result['fault']['transaction_stage'],'prepare')
        self.assertNotIn('SECRET',str(result))
        self.assertNotIn(SESSION,str(result))
        for name in ('status','last-isolated-stop'):
            sqm.atomic_json(self.state/(name+'.json'),dict(stop,supervisor_pid=333))
        with self.assertRaises(ValueError):
            self.publisher.record_fault(row)
        result=diagnostics.fault_summary(self.state)
        self.assertIs(result['matches_reported_session'],False)
        self.assertNotIn('supervisor_reason',result)
        (self.state/'status.json').unlink()
        self.assertIsNone(diagnostics.fault_summary(self.state)['matches_reported_session'])
        sqm.atomic_json(self.state/'last-isolated-fault.json',[])
        self.assertIsNone(diagnostics.fault_summary(self.state))

    def publish(self,row=None):
        self.publisher.publish(row or sample(),now=self.now)
        self.publisher.progress()

    def test_collector_guard_reset_preserves_live_gui_and_health(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        for i in range(120):
            self.publish(sample(sequence=i+1,probe_replies_ms=[10.,11.,12.],
                                probe_quality=True,full_observation=True))
        self.assertTrue(self.publisher.probes.increase_allowed())
        for seq,quality in ((121,False),(122,True)):
            self.publish(sample(sequence=seq,probe_replies_ms=[10.,11.,12.],
                                probe_quality=quality,full_observation=True))
            row=sqm.load_metrics(self.state,self.now+1)
            self.assertEqual(row['samples_total'],seq)
            self.assertEqual(row['probe_stats']['probe_attempts'],360)
            self.assertIs(row['probe_stats']['increase_allowed'],quality)
            self.assertTrue(sqm.runtime_health(self.state,self.now+1)['ready'])
            self.assertTrue(overview.overview(self.state,'live')['available'])
        # Keep rejecting inconsistent envelopes received from disk.
        path=self.state/'isolated-metrics.json'
        data=sqm.bounded_private_json(path,65536)
        data['probe_quality']=False
        sqm.atomic_json(path,data)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_display_can_omit_variation_but_not_guard_conflict(self):
        self.publish(sample(probe_replies_ms=[10.,11.,12.],probe_quality=False))
        path=self.state/'isolated-metrics.json'
        data=sqm.bounded_private_json(path,65536)
        data['metrics']['probe_stats']['rtt_variation_ms']='private'
        sqm.atomic_json(path,data)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        out=overview.overview(self.state,'live')
        self.assertTrue(out['available'])
        self.assertIsNone(out['sample']['rtt_variation_ms'])
        self.assertNotIn('private',str(out))
        data['probe_quality']=True
        sqm.atomic_json(path,data)
        self.assertFalse(overview.overview(self.state,'live')['available'])

    def test_guard_true_with_new_publication_window(self):
        self.publish(sample(probe_replies_ms=[10.,11.,12.],probe_quality=True))
        self.assertFalse(self.publisher.probes.increase_allowed())
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertIs(row['probe_stats']['increase_allowed'],True)

    def test_health_overview_and_exports_use_selected_session(self):
        self.publish()
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['limit_mbps'],[200.,40.])
        self.assertTrue(sqm.runtime_health(self.state,self.now+1)['ready'])
        self.assertTrue(overview.overview(self.state)['available'])
        self.assertNotIn(SESSION,str(overview.project(row)))
        self.assertIn('adaptive_sqm_health up=1i',sqm.influx_metrics(row))
        self.assertIn('adaptive_sqm_up 1',sqm.prometheus_metrics(row))

    def test_coalesced_rows_are_validated_and_counted_without_snapshots(self):
        self.publisher=p=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        advice=dict(target_kbit=[189300,31000],reason='source_matched_advice',writable=True)
        with patch.object(p.projector,'_snapshot',wraps=p.projector._snapshot) as snap:
            self.publish(sample(learned_advice=advice))
            self.clock=.25
            self.publish(sample(sequence=2,learned_advice=advice,traffic_mbps=[197.,2.]))
            self.assertEqual(snap.call_count,1)
            self.assertEqual(p.aggregate.peaks,[197.,2.])
            with self.assertRaises(ValueError):
                self.publish(sample(sequence=3,learned_advice=advice,traffic_mbps=[float('nan'),2.]))
            advice['target_kbit'][1]=32000
            self.publish(sample(sequence=3,learned_advice=advice))
            self.assertEqual(snap.call_count,2)
            self.assertEqual(p.projector.sequence,3)
            self.assertEqual(p.aggregate.count,2)

    def test_selected_live_advice_is_distinct_and_not_archived(self):
        advice=dict(target_kbit=[189300,31000],reason='source_matched_advice',writable=True)
        self.publish(sample(learned_advice=advice))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['learned_advice'],advice)
        self.assertEqual(overview.project(row)['learned_advice']['target_mbps'],[189.3,31.])
        self.assertNotIn('learned_advice',sqm.read_history(self.state,10)[0])
        envelope=sqm.bounded_private_json(self.state/'isolated-metrics.json',65536)
        envelope['metrics']['learned_advice']['identity']='forged'
        sqm.atomic_json(self.state/'isolated-metrics.json',envelope)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_history_uses_actual_interval_and_verified_end_rate(self):
        self.publish(sample(verified_rates_kbit=[205000,40000],committed=True))
        history=sqm.read_history(self.state,10)
        self.assertEqual(len(history),1)
        row=history[0]
        self.assertEqual(row['aggregate']['limit_min_mbps'],[200.,40.])
        self.assertEqual(row['aggregate']['limit_max_mbps'],[205.,40.])
        self.assertIsNone(row['worker_cpu_seconds'])
        self.assertIsNone(row['probe_replies'])
        archive=sqm.read_archive(self.state,'day',now=self.now+1)
        self.assertEqual(archive[0]['aggregate'],row['aggregate'])

    def test_session_mismatch_refuses_legacy_fallback(self):
        self.publish()
        legacy=dict(schema=1,version=sqm.VERSION,updated_at=self.now,
                    worker_pid=101,supervisor_pid=100,baseline_ready=True,probe_quorum=True)
        sqm.atomic_json(self.state/'metrics.json',legacy)
        self.status['runtime_session']='b'*64
        sqm.atomic_json(self.state/'status.json',self.status)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        self.assertFalse(sqm.runtime_health(self.state,self.now+1)['ready'])
        self.status.pop('runtime')
        self.status.pop('runtime_session')
        sqm.atomic_json(self.state/'status.json',self.status)
        self.assertEqual(sqm.load_metrics(self.state,self.now+1),legacy)

    def test_heartbeat_identity_and_stale_sample_refused(self):
        self.publish()
        sqm.atomic_json(self.state/'heartbeat',dict(schema=1,session='b'*64,broker_pid=101))
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        self.publisher.progress()
        self.assertIsNone(sqm.load_metrics(self.state,self.now+26))

    def test_publication_refused_after_supervisor_deselects(self):
        self.status['runtime']='legacy'
        sqm.atomic_json(self.state/'status.json',self.status)
        with self.assertRaises(ValueError):
            self.publish()
        self.assertFalse((self.state/'isolated-metrics.json').exists())
        self.assertFalse((self.state/'history.jsonl').exists())

    def test_unknown_runtime_and_forged_metrics_refused(self):
        self.publish()
        envelope=sqm.bounded_private_json(self.state/'isolated-metrics.json',65536)
        envelope['metrics']['reason']='forged'
        sqm.atomic_json(self.state/'isolated-metrics.json',envelope)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        self.status['runtime']='other'
        sqm.atomic_json(self.state/'status.json',self.status)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))


    def test_multi_epoch_counter_bound(self):
        self.publish()
        path=self.state/'isolated-metrics.json'
        envelope=sqm.bounded_private_json(path,65536)
        envelope['metrics']['samples_total']=86400
        sqm.atomic_json(path,envelope)
        self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],86400)
        envelope['metrics']['samples_total']=86401
        sqm.atomic_json(path,envelope)
        self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],86401)
        envelope['metrics']['samples_total']=sqm.ISOLATED_COUNTER_MAX
        sqm.atomic_json(path,envelope)
        self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],sqm.ISOLATED_COUNTER_MAX)
        envelope['metrics']['samples_total']=sqm.ISOLATED_COUNTER_MAX+1
        sqm.atomic_json(path,envelope)
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))


    def test_projection_sequence_does_not_wrap_at_json_integer_bound(self):
        p=telemetry.Projection()
        p.sequence=sqm.ISOLATED_COUNTER_MAX-1
        row=p.project(sample(sequence=sqm.ISOLATED_COUNTER_MAX),now=self.now)
        self.assertEqual(row['samples_total'],sqm.ISOLATED_COUNTER_MAX)
        with self.assertRaises(ValueError):
            p.project(sample(sequence=sqm.ISOLATED_COUNTER_MAX+1),now=self.now)
        self.assertEqual(p.sequence,sqm.ISOLATED_COUNTER_MAX)

    def test_trusted_reload_boundary_invalidates_old_metrics_and_keeps_totals(self):
        self.publish(sample(verified_rates_kbit=[205000,40000],committed=True))
        self.publisher.rebase()
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        self.publish(sample(sequence=2,observed_rates_kbit=[155000,30000],
                            verified_rates_kbit=[155000,30000],baseline_ready=False))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['samples_total'],2)
        self.assertEqual(row['writes_total'],1)
        self.assertEqual(row['limit_mbps'],[155.,30.])
        self.assertFalse(row['baseline_ready'])


    def test_only_verified_changes_and_confirmed_gains_emit_events(self):
        with patch.object(sqm,'emit') as emit:
            self.publish()
            emit.assert_not_called()
            self.publish(sample(sequence=2,verified_rates_kbit=[205000,40000],committed=True))
            emit.assert_called_once_with(event='applied',reason='verified_increase',
                direction='down',limit_mbps=[205.,40.],before_mbps=200.,after_mbps=205.)
            emit.reset_mock()
            self.publish(sample(sequence=3,observed_rates_kbit=[205000,40000],
                verified_rates_kbit=[205000,40000],gain_confirmed=True))
            emit.assert_called_once_with(event='probe_result',outcome='independently_confirmed_gain',
                                         limit_mbps=[205.,40.])
            emit.reset_mock()
            self.publish(sample(sequence=4,observed_rates_kbit=[205000,40000],
                verified_rates_kbit=[200000,40000],committed=True))
            emit.assert_called_once_with(event='applied',reason='verified_reduction',
                direction='down',limit_mbps=[200.,40.],before_mbps=205.,after_mbps=200.)
            emit.reset_mock()
            self.publish(sample(sequence=5))
            emit.assert_not_called()
            with self.assertRaises(ValueError):
                self.publish(sample(sequence=6,committed=True))
            emit.assert_not_called()


    def test_advanced_metrics_reach_live_overview_and_history_without_extra_probes(self):
        with patch.object(self.publisher,'cpu_time',return_value=self.publisher.cpu_start+1.):
            self.clock=10.
            self.publish(sample(probe_replies_ms=[10.,12.,None],probe_quality=False))
            self.clock=70.
            self.publish(sample(sequence=2,probe_replies_ms=[12.,16.,None],probe_quality=False))
        public=overview.overview(self.state)
        row=public['sample']
        self.assertEqual(row['probe_replies'],2)
        self.assertAlmostEqual(row['probe_no_reply_pct'],100/3)
        self.assertEqual(row['rtt_variation_ms'],3.)
        self.assertAlmostEqual(row['diagnostics']['cpu_core_fraction'],1/70)
        self.assertEqual(row['snapshot_interval_seconds'],1)
        history=sqm.read_history(self.state,10)[-1]
        self.assertEqual(overview.project(history)['rtt_variation_ms'],3.)
        self.assertAlmostEqual(overview.project(history)['diagnostics']['cpu_core_fraction'],1/70)
        archive=sqm.read_archive(self.state,'day',now=self.now+1)[-1]
        self.assertIn('probe_stats',archive)
        envelope=sqm.bounded_private_json(self.state/'isolated-metrics.json',65536)
        self.assertNotIn('probe_replies_ms',str(envelope))
        for bad in (dict(probe_replies=4),dict(probe_stats=dict(envelope['metrics']['probe_stats'],probe_attempts=361)),
                    dict(worker_cpu_seconds=-1),dict(probe_stats=dict(envelope['metrics']['probe_stats'],extra='untrusted'))):
            forged=dict(envelope,metrics=dict(envelope['metrics'],**bad))
            sqm.atomic_json(self.state/'isolated-metrics.json',forged)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_broker_operating_resume_rebases_telemetry_and_counts_real_writes(self):
        self.publish(sample(probe_replies_ms=[10.,12.,14.],probe_quality=False))
        self.publisher.operating_resume((200000,40000),(220000,45000))
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        self.publish(sample(sequence=2,observed_rates_kbit=[220000,45000],
            verified_rates_kbit=[220000,45000],probe_replies_ms=[10.,12.,14.],probe_quality=False))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['limit_mbps'],[220.,45.])
        self.assertEqual(row['writes_total'],2)
        self.assertEqual(row['independently_confirmed_gains'],0)
        self.assertEqual(row['samples_total'],2)
        self.assertEqual(row['probe_stats']['probe_attempts'],3)
        with self.assertRaises(ValueError):
            self.publisher.operating_resume((200000,40000),(220000,45000))

    def test_steady_metrics_coalescing_preserves_all_samples_and_immediate_changes(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        with patch.object(sqm,'publish_ephemeral_json',wraps=sqm.publish_ephemeral_json) as write:
            snapshot=patch.object(self.publisher,"command_snapshot",wraps=self.publisher.command_snapshot)
            calls=snapshot.start()
            self.addCleanup(snapshot.stop)
            for seq in range(1,9):
                self.clock=seq-1.
                self.publish(sample(sequence=seq,traffic_mbps=[float(seq),1.],
                                    probe_replies_ms=[10.,12.,14.]))
            metrics=[c for c in write.call_args_list if c.args[1]=='isolated-metrics.json']
            heartbeat=[c for c in write.call_args_list if c.args[1]=='heartbeat']
            self.assertEqual(len(metrics),4)
            self.assertEqual(calls.call_count,4)
            self.assertEqual(len(heartbeat),2)
            self.assertEqual(self.publisher.projector.sequence,8)
            self.assertEqual(self.publisher.projector.traffic_sample_sums,[36000,8000])
            self.clock=7.1
            self.publish(sample(sequence=9,verified_rates_kbit=[205000,40000],
                                committed=True,probe_replies_ms=[10.,12.,14.]))
            row=sqm.load_metrics(self.state,self.now+1)
            self.assertEqual(row['limit_mbps'],[205.,40.])
            self.assertEqual(row['samples_total'],9)
            self.assertEqual(row['probe_stats']['probe_attempts'],27)
            self.assertEqual(row['publication']['metrics_replacements'],5)

    def test_continuous_progress_checks_selection_even_when_coalesced(self):
        pub=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        self.clock=0.
        pub.progress()
        for self.clock in (1.,2.,4.99):
            pub.progress()
        self.assertEqual(pub.heartbeat_replacements,1)
        self.clock=5.
        with patch.object(sqm,'publish_ephemeral_json',side_effect=OSError):
            with self.assertRaises(OSError):
                pub.progress()
        pub.progress()
        self.assertEqual(pub.heartbeat_replacements+pub.heartbeat_refreshes,2)
        pub.rebase()
        self.assertEqual(pub.heartbeat_replacements+pub.heartbeat_refreshes,3)
        sqm.atomic_json(self.state/'status.json',dict(self.status,worker_pid=999))
        with self.assertRaises(ValueError):
            pub.progress()

    def test_light_publication_budget_and_loss(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        for seq in range(1,61):
            self.clock=seq-1.
            self.publish(sample(sequence=seq,traffic_mbps=[1.,.1],full_observation=False,
                low_demand_observation=True,probe_replies_ms=[10.,11.,12.],
                raw_excess_ms=1.,excess_ms=1.))
        self.assertEqual(self.publisher.metrics_replacements,5)
        self.assertEqual(self.publisher.heartbeat_replacements+self.publisher.heartbeat_refreshes,5)
        self.assertEqual(self.publisher.projector.low_demand_observations,60)
        self.publish(sample(sequence=61,full_observation=False,low_demand_observation=True,
            probe_replies_ms=[10.,None,12.],raw_excess_ms=1.,excess_ms=1.))
        self.assertEqual(self.publisher.metrics_replacements,6)
        self.assertEqual(self.publisher.light_samples,0)

    def test_projection_does_not_retain_mutable_rate_inputs(self):
        projection=telemetry.Projection()
        for seq in (1,2):
            row=sample(sequence=seq,observed_rates_kbit=[200000,40000],
                       verified_rates_kbit=[200000,40000])
            projection.advance(row,now=seq)
            row['observed_rates_kbit'][0]=100000
            row['verified_rates_kbit'][1]=80000
            self.assertEqual(projection.previous,[200000,40000])
        with self.assertRaises(ValueError):
            projection.advance(sample(sequence=3,observed_rates_kbit=[100000,40000],
                verified_rates_kbit=[100000,40000]),now=3)
        self.assertEqual(projection.sequence,2)

    def test_native_fallback_and_recovery_publish_even_without_state_change(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        for seq in range(1,7):
            self.clock=seq-1.
            if seq==5:
                self.publisher.light_stats['fallbacks']=1
            if seq==6:
                self.publisher.light_stats['recoveries']=1
            self.publish(sample(sequence=seq,traffic_mbps=[.1,.1],full_observation=False,
                probe_replies_ms=[10.,11.,12.],raw_excess_ms=1.,excess_ms=1.))
        self.assertEqual(self.publisher.metrics_replacements,3)

    def test_completed_bytes_match_real_files_and_failed_replace_does_not_count(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        self.publish(sample(probe_quality=False,probe_replies_ms=[10.,11.,12.]))
        expected={'metrics':(self.state/'isolated-metrics.json').stat().st_size,
                  'heartbeat':(self.state/'heartbeat').stat().st_size,
                  'archive':sum(p.stat().st_size for p in self.state.glob('history-day-*.json')),
                  'recent':(self.state/'history.jsonl').stat().st_size,'other_atomic':0}
        self.assertGreater(expected['archive'],0)
        with patch.object(sqm.os,'replace',side_effect=OSError):
            with self.assertRaises(OSError):
                sqm.atomic_json(self.state/'failed.json',dict(value=1))
        self.clock=3.
        self.publish(sample(sequence=2,probe_quality=False,probe_replies_ms=[10.,11.,12.]))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['publication']['write_bytes'],expected)
        for bad in (dict(expected,metrics=True),dict(expected,archive=-1),{},dict(expected,extra=0)):
            self.assertIsNone(sqm.project_publication(dict(row,publication=dict(row['publication'],write_bytes=bad))))

    def test_history_only_tick_captures_probe_mix_without_live_replacement(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats.update(shaper_fast_reads=0,state='active')
        self.publish(sample(probe_replies_ms=[10.,11.,12.]))
        self.clock=59.
        self.publish(sample(sequence=2,probe_replies_ms=[10.,11.,12.]))
        before=p.metrics_replacements
        self.clock=60.
        p.light_stats.update(echo_sent=135)
        with patch.dict(sqm.COMMAND_COUNTS,ping=p.command_start['ping']+15,
                route=p.command_start['route']+7,ipfw=p.command_start['ipfw']+33,
                ifconfig=p.command_start['ifconfig']+5,netstat=p.command_start['netstat']+9):
            self.publish(sample(sequence=3,probe_replies_ms=[10.,11.,12.]))
        self.assertEqual(p.metrics_replacements,before)
        self.assertEqual(sqm.read_history(self.state,3)[-1]['activity_window'][9:],[135,15,7,33,5,9])

    def test_packed_publication_exact_layout_and_legacy_reader(self):
        value=dict(metrics_replacements=3,minimum_interval_seconds=2,heartbeat_replacements=1,
                   heartbeat_refreshes=2,emit_bytes=17,broker_inblock=11,broker_oublock=12,
                   children_inblock=13,children_oublock=14,
                   write_bytes=dict(metrics=1,heartbeat=2,recent=3,archive=4,other_atomic=5))
        def decode(pub):
            return sqm.project_publication(dict(samples_total=4,publication=pub))
        for extra in ({},dict(supervisor_emit_bytes=15,supervisor_atomic_bytes=16),
                      dict(supervisor_inblock=18,supervisor_oublock=19)):
            value.update(extra)
            packed=sqm.pack_publication(value)
            fields=packed['io_v1']
            self.assertEqual(decode(packed),value)
            self.assertEqual(decode(value),value)
            self.assertEqual(fields[-5:],[1,2,3,4,5])
            self.assertIsNone(decode(dict(packed,emit_bytes=0)))
            for bad in (None,[],fields[:-2],fields+[1,2],[True]+fields[1:],
                        fields[:-1]+[False],fields[:-1]+[2**53],fields[:1]+[5]+fields[2:]):
                self.assertIsNone(decode(dict(io_v1=bad)))
        unknown=dict(value,unexpected=7)
        self.assertIs(sqm.pack_publication(unknown),unknown)
        self.assertIsNone(decode(unknown))

    def test_activity_delta_and_supervisor_io(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        sqm.atomic_json(self.state/'status.json',dict(self.status,supervisor_io=[500,40,3,7]))
        from types import SimpleNamespace
        def usage(role):
            return SimpleNamespace(ru_utime=self.clock/100,ru_stime=0.,ru_inblock=int(self.clock),ru_oublock=int(self.clock*2),ru_maxrss=100)
        with patch.object(telemetry.resource,'getrusage',side_effect=usage):
            self.publish()
            self.clock=60.
            self.publisher.light_stats.update(fallbacks=1)
            self.publish(sample(sequence=2))
        rows=sqm.read_history(self.state,10)
        self.assertNotIn('activity_window',rows[0])
        self.assertEqual(rows[-1]['activity_window'],[60000,120,240,1,0])
        self.assertEqual(rows[-1]['resource_window'][1],1200000)
        raw=sqm.bounded_private_json(self.state/'isolated-metrics.json',65536)['metrics']
        self.assertIn('io_v1',raw['publication'])
        pub=sqm.project_publication(raw)
        self.assertEqual([pub[k] for k in sqm.IO_FIELDS],[60,120,60,120,3,7])
        self.assertIsNone(sqm.project_publication(dict(samples_total=2,publication=dict(pub,broker_inblock=True))))

    def test_wan_fallback_spacing_and_urgent_publication(self):
        for change in ('loss','latency','recovered','retry','baseline','class'):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats.update(state='wan',fallbacks=1)
            for i in range(14):
                self.clock=float(i)
                row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.],
                           raw_excess_ms=4.,excess_ms=2.)
                self.publish(row)
                self.assertLess(self.clock-p.last_metrics,5)
            self.assertEqual((p.metrics_replacements,p.last_metrics),(3,10.))
            if change=='loss':
                row.update(probe_quality=False,probe_replies_ms=[None,11.,12.])
            elif change=='latency':
                row.update(raw_excess_ms=10.)
            elif change=='recovered':
                p.light_stats.update(state='active',recoveries=1)
            elif change=='retry':
                p.light_stats.update(fallbacks=2)
            elif change=='baseline':
                row.update(baseline_ready=False)
            else:
                row.update(full_observation=False)
            self.clock=13.1
            self.publish(dict(row,sequence=15))
            self.assertEqual((p.last_metrics,p.fallback_samples),(13.1,0),change)

    def test_early_fallback_exit_wakes_on_unhealthy_or_retry(self):
        for retry in (True,False):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats.update(state='wan',fallbacks=1,retry_attempts=0)
            for i in range(3):
                self.clock=float(i)
                row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
                self.publish(row)
            self.assertEqual((p.metrics_replacements,p.fallback_samples),(1,2))
            self.clock=2.1
            if retry:
                p.light_stats['retry_attempts']=1
            else:
                row.update(raw_excess_ms=10.)
            self.publish(dict(row,sequence=4))
            self.assertEqual((p.last_metrics,p.fallback_samples),(2.1,0))

    def test_equal_triplets_keep_multiplicity_and_loss_boundaries(self):
        window=telemetry.PublicationProbeWindow()
        for i in range(250):
            window.add([1.,2.,3.])
        self.assertEqual(len(window._ordered),357)
        self.assertEqual(len({id(t) for t in window._edges}),1)
        window.add([1.,None,3.])
        window.add([1.,2.,3.])
        self.assertEqual(len(window._ordered),355)
        self.assertEqual(window.summary()['rtt_variation_ms'],0.)
        self.assertEqual(window.summary()['probe_no_reply_pct'],100/360)

    def test_extended_fallback_only_coalesces_replaceable_metrics(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats.update(state='wan',fallbacks=1)
        for i in range(120):
            self.clock=float(i)
            row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.],
                       raw_excess_ms=4.,excess_ms=2.)
            self.publish(row)
            self.assertLess(self.clock-p.last_metrics,20 if i>=60 else 15 if i>=30 else 12 if i>=20 else 10 if i>=12 else 5)
            self.assertLess(self.clock-p.last_heartbeat,5)
        self.assertEqual(p.metrics_replacements,9)
        p.light_stats.update(state='active',recoveries=1)
        self.clock=119.1
        self.publish(dict(row,sequence=121))
        self.assertEqual((p.last_metrics,p.fallback_samples),(119.1,0))

    def test_long_backoff_wakes_on_loss_and_latency(self):
        for fault in (dict(probe_replies_ms=[None,11.,12.],probe_quality=False),
                      dict(raw_excess_ms=10.),dict(excess_ms=5.),dict(baseline_ready=False)):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats.update(state='wan',fallbacks=1)
            for i in range(90):
                self.clock=float(i)
                row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
                self.publish(row)
            self.assertEqual(p.fallback_samples,60)
            self.clock+=.1
            self.publish(dict(row,sequence=91,**fault))
            self.assertEqual((p.last_metrics,p.fallback_samples),(self.clock,0))

    def test_mid_backoff_loss_preempts_ten_second_view(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats.update(state='wan',fallbacks=1)
        for i in range(20):
            self.clock=float(i)
            row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
            self.publish(row)
        self.assertEqual((p.last_metrics,p.metrics_replacements),(10.,3))
        self.clock=19.1
        self.publish(dict(row,sequence=21,probe_replies_ms=[10.,None,12.],probe_quality=False))
        self.assertEqual((p.last_metrics,p.fallback_samples),(19.1,0))

    def test_retry_while_still_in_wan_wakes_immediately(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats.update(state='wan',fallbacks=1,retry_attempts=0)
        for i in range(80):
            self.clock=float(i)
            row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
            self.publish(row)
        self.assertEqual(p.fallback_samples,60)
        p.light_stats.update(retry_attempts=1)
        self.clock+=.1
        self.publish(dict(row,sequence=81))
        self.assertEqual((p.last_metrics,p.fallback_samples),(self.clock,0))

    def test_status_rejects_non_integer_identity_and_boolean_clock(self):
        for field,value in [('worker_pid',101.),('supervisor_pid',100.),('updated_at',True)]:
            sqm.atomic_json(self.state/'status.json',dict(self.status,**{field:value}))
            with self.assertRaises(ValueError):
                self.publisher.selected(1 if field=='updated_at' else self.now)

    def test_slow_full_samples_skip_redundant_snapshot_and_wake_on_loss(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(5):
            self.clock=1.5*i
            self.publish(sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.]))
        self.assertEqual(p.metrics_replacements,1)
        self.clock=6.1
        self.publish(sample(sequence=6,full_observation=True,probe_replies_ms=[10.,None,12.],
                            probe_quality=False))
        self.assertEqual(p.last_metrics,6.1)

    def test_short_steady_burst_wakes_on_third_interval(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(3):
            self.clock=float(i)
            self.publish(sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.]))
        self.assertEqual((p.metrics_replacements,p.steady_samples),(1,2))
        self.clock=2.1
        self.publish(sample(sequence=4,full_observation=True,probe_replies_ms=[10.,None,12.],
                            probe_quality=False))
        self.assertEqual((p.metrics_replacements,p.steady_samples,p.last_metrics),(2,0,2.1))

    def test_steady_load_sixth_sample_still_wakes_on_fallback(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(9):
            self.clock=float(i)
            self.publish(sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.]))
            p.progress()
        self.assertEqual(p.last_metrics,0.)
        self.clock=9.
        p.light_stats.update(state='wan',fallbacks=1)
        self.publish(sample(sequence=10,full_observation=True,probe_replies_ms=[10.,11.,12.]))
        self.assertEqual((p.last_metrics,p.steady_samples),(9.,0))

    def test_steady_heartbeat_resets_spacing_on_loss(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(7):
            self.clock=float(i)
            row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
            self.publish(row)
            p.progress()
        self.assertEqual(p.last_heartbeat,0.)
        self.clock=6.1
        self.publish(dict(row,sequence=8,probe_replies_ms=[None,11.,12.],probe_quality=False))
        p.progress()
        self.assertEqual((p.last_metrics,p.last_heartbeat),(6.1,6.1))

    def test_steady_heartbeat_across_slower_samples(self):
        self.clock=0.
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(12):
            self.clock=float(2*i)
            self.publish(sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.]))
        self.assertTrue(5<=p.stable_view<11,p.stable_view)
        last=p.last_heartbeat
        self.clock=last+14.9
        p.progress()
        self.assertEqual(p.last_heartbeat,last)
        self.clock=last+15
        p.progress()
        self.assertEqual(p.last_heartbeat,self.clock)

    def test_stable_full_wakes_on_latency_and_loss(self):
        for change in (dict(raw_excess_ms=15.),dict(probe_replies_ms=[None,11.,12.]),
                       dict(full_observation=False),dict(baseline_ready=False)):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats['state']='active'
            for i in range(60):
                self.clock=float(i)
                row=sample(sequence=i+1,full_observation=True,probe_replies_ms=[10.,11.,12.])
                self.publish(row)
                p.progress()
                self.assertLessEqual(self.clock-p.last_heartbeat,15 if p.stable_view>=5 else 12)
                self.assertLessEqual(self.clock-p.last_metrics,20 if p.stable_view>=10 else 15 if p.stable_view>=5 else 12)
            self.assertEqual(p.steady_samples,30)
            self.assertEqual(p.metrics_replacements,3)
            self.assertEqual(p.projector.sequence,60)
            self.clock=59.1
            self.publish(dict(row,sequence=61,**change))
            self.assertEqual(p.metrics_replacements,4)
            self.assertEqual(p.steady_samples,0)

    def test_same_class_cooling_coalesces_but_reversal_and_loss_wake(self):
        for low in (True,False):
            for change in (dict(raw_excess_ms=4.),dict(probe_replies_ms=[10.,None,12.]),
                           dict(low_demand_observation=not low),dict(full_observation=True,low_demand_observation=False)):
                self.clock=0.
                p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                    clock=lambda:self.clock,metrics_interval=2)
                p.light_stats['state']='active'
                for i in range(5):
                    self.clock=float(i)
                    row=sample(sequence=i+1,full_observation=False,low_demand_observation=low,
                               probe_replies_ms=[10.,11.,12.],raw_excess_ms=4. if i<4 else 1.,excess_ms=2.)
                    self.publish(row)
                self.assertEqual(p.metrics_replacements,1)
                self.clock+=.1
                self.publish(dict(row,sequence=6,**change))
                self.assertEqual(p.metrics_replacements,2)

    def test_slow_mild_burst_counts_every_sample_and_wakes_immediately(self):
        p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.light_stats['state']='active'
        for i in range(12):
            self.clock=i*1.5
            self.publish(sample(sequence=i+1,full_observation=False,probe_replies_ms=[10.,11.,12.],
                                raw_excess_ms=4.,excess_ms=2.))
        self.assertEqual((p.metrics_replacements,p.projector.sequence),(1,12))
        self.clock+=.1
        self.publish(sample(sequence=13,full_observation=False,probe_replies_ms=[10.,11.,12.],
                            raw_excess_ms=6.,excess_ms=2.))
        self.assertEqual((p.metrics_replacements,p.last_metrics),(2,self.clock))

    def test_mild_telemetry_budget_and_wakeup(self):
        for change in (dict(raw_excess_ms=6.),dict(excess_ms=3.),dict(low_demand_observation=True),
                       dict(full_observation=True),dict(probe_replies_ms=[10.,None,12.])):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats['state']='active'
            for i in range(180):
                self.clock=float(i)
                row=sample(sequence=i+1,full_observation=False,probe_replies_ms=[10.,11.,12.],
                           raw_excess_ms=4.,excess_ms=2.)
                self.publish(row)
                p.progress()
                self.assertLessEqual(self.clock-p.last_metrics,20 if p.stable_view>=10 else 15 if p.stable_view>=5 else 12 if i>=7 else 10 if i>=3 else 2)
                self.assertLessEqual(self.clock-p.last_heartbeat,15 if p.stable_view>=5 else 12)
            self.assertLessEqual(p.metrics_replacements,20)
            before=p.metrics_replacements
            self.clock+=.1
            self.publish(dict(row,sequence=181,**change))
            self.assertEqual(p.metrics_replacements,before+1)

    def test_stable_gui_budget_wakes_and_rebases(self):
        for full in (True,False):
            self.clock=0.
            p=self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            p.light_stats['state']='active'
            intervals=[]
            for i in range(245):
                self.clock=float(i)
                previous=p.last_metrics
                row=sample(sequence=i+1,full_observation=full,probe_replies_ms=[10.,11.,12.],
                           raw_excess_ms=1.,excess_ms=1.)
                self.publish(row)
                if p.last_metrics!=previous and i:
                    intervals.append(p.last_metrics-previous)
                self.assertLessEqual(self.clock-p.last_heartbeat,15 if p.stable_view>=5 else 12)
            self.assertTrue(intervals)
            self.assertTrue(all(gap==20 for gap in intervals))
            self.assertEqual(max(intervals),20)
            self.assertEqual(p.stable_view,60)
            self.clock+=.1
            self.publish(dict(row,sequence=246,probe_replies_ms=[10.,None,12.]))
            self.assertEqual((p.last_metrics,p.stable_view),(self.clock,0))
            p.stable_view=42
            p.rebase()
            self.assertEqual(p.stable_view,0)

    def test_idle_gui_budget_and_immediate_wakeup(self):
        def idle(seq,**changes):
            row=sample(sequence=seq,traffic_mbps=[.1,.1],full_observation=False,
                probe_replies_ms=[10.,11.,12.],raw_excess_ms=1.,excess_ms=1.)
            row.update(changes)
            self.clock=seq-1.
            self.publish(row)
        for changes in (dict(full_observation=True),dict(low_demand_observation=True),
                        dict(probe_replies_ms=[10.,None,12.]),dict(raw_excess_ms=3.),
                        dict(excess_ms=4.),dict(baseline_ready=False)):
            self.clock=0.
            self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                clock=lambda:self.clock,metrics_interval=2)
            with patch.object(sqm,'publish_ephemeral_json',wraps=sqm.publish_ephemeral_json) as write:
                for seq in range(1,61):
                    idle(seq)
                self.assertEqual(self.publisher.metrics_replacements,5)
                self.assertEqual(sum(c.args[1]=='heartbeat' for c in write.call_args_list),5)
                self.assertEqual(self.publisher.projector.traffic_sample_sums,[6000,6000])
                idle(61)
                idle(62,**changes)
                self.assertEqual(self.publisher.metrics_replacements,7)
                self.assertIsNotNone(sqm.load_metrics(self.state,time.time()+1),changes)
                self.assertEqual(sqm.load_metrics(self.state,time.time()+1)["samples_total"],62)

    def test_coalescing_does_not_hide_baseline_or_advice_change(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        self.publish(sample(baseline_ready=False))
        self.clock=.1
        self.publish(sample(sequence=2,baseline_ready=True))
        self.assertTrue(sqm.load_metrics(self.state,self.now+1)['baseline_ready'])
        self.clock=.2
        self.publish(sample(sequence=3,learned_advice=dict(target_kbit=[189300,31000],
            reason='source_matched_advice',writable=True)))
        self.assertEqual(sqm.load_metrics(self.state,self.now+1)['publication']['metrics_replacements'],3)

    def test_out_of_band_writes_do_not_invalidate_light_only_metrics(self):
        self.publish(sample(full_observation=True))
        self.publisher.operating_resume((200000,40000),(220000,45000))
        self.publish(sample(sequence=2,observed_rates_kbit=[220000,45000],
            verified_rates_kbit=[220000,45000],full_observation=False))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['rate_writes'],dict(sample=0,operating_resume=2,recovery_rollback=0))
        self.assertEqual(row['observation']['full_samples'],1)
        self.publish(sample(sequence=3,observed_rates_kbit=[220000,45000],
            verified_rates_kbit=[225000,45000],committed=True,full_observation=True))
        self.publisher.rebase()
        self.publisher.pause_notice('started','controller_recovery')
        self.publisher.recovery_rollback((225000,45000),(220000,45000))
        with self.assertRaises(ValueError):
            self.publisher.recovery_rollback((225000,45000),(220000,45000))
        self.publisher.pause_notice('completed')
        self.publish(sample(sequence=4,observed_rates_kbit=[220000,45000],
            verified_rates_kbit=[220000,45000],full_observation=False))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['writes_total'],4)
        self.assertEqual(row['rate_writes'],dict(sample=1,operating_resume=2,recovery_rollback=1))
        self.assertEqual(overview.project(row)['diagnostics']['rate_writes'],row['rate_writes'])

    def test_rate_breakdown_and_publication_are_validated(self):
        self.publish()
        path=self.state/'isolated-metrics.json'
        envelope=sqm.bounded_private_json(path,65536)
        for changes in (dict(rate_writes=dict(sample=0,operating_resume=3,recovery_rollback=0)),
                        dict(rate_writes=dict(sample=False,operating_resume=0,recovery_rollback=0)),
                        dict(publication=dict(metrics_replacements=2,minimum_interval_seconds=2)),
                        dict(publication=dict(metrics_replacements=1,minimum_interval_seconds=5))):
            sqm.atomic_json(path,dict(envelope,metrics=dict(envelope['metrics'],**changes)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_clean_finish_flushes_archive_tail_once_without_heartbeat(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,archive_batch=5)
        self.publish()
        with patch.object(sqm,'append_archive_batch') as archive, patch.object(sqm,'publish_ephemeral_json') as ephemeral:
            self.publisher.finish()
            self.publisher.finish()
            archive.assert_called_once()
            self.assertEqual(len(archive.call_args.args[1]),1)
            ephemeral.assert_not_called()

    def test_probe_window_cleared_after_rebase(self):
        self.publish(sample(probe_replies_ms=[10.,12.,None],probe_quality=False))
        self.publisher.rebase()
        self.publish(sample(sequence=2,probe_replies_ms=[20.,22.,24.],probe_quality=False))
        row=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(row['probe_stats']['probe_attempts'],3)
        self.assertEqual(row['probe_stats']['probe_no_reply_pct'],0.)
        self.assertIsNone(row['probe_stats']['rtt_variation_ms'])


    def test_baseline_events_only_on_transition_and_after_rebase(self):
        with patch.object(sqm,'emit') as emit:
            for seq,ready in enumerate((False,False,True,True),1):
                self.publish(sample(sequence=seq,baseline_ready=ready,
                                    probe_replies_ms=[10.,12.,14.],probe_quality=False))
            self.publisher.rebase()
            self.publish(sample(sequence=5,baseline_ready=False,
                                probe_replies_ms=[10.,12.,14.],probe_quality=False))
            baseline=[c.kwargs for c in emit.call_args_list if c.kwargs.get('event')=='isolated_baseline']
            self.assertEqual([(r['outcome'],r['samples_total']) for r in baseline],
                             [('calibrating',1),('ready',3),('calibrating',5)])

    def test_verified_rollback_has_distinct_event(self):
        with patch.object(sqm,'emit') as emit:
            self.publish(sample(verified_rates_kbit=[205000,40000],committed=True))
            emit.reset_mock()
            self.publish(sample(sequence=2,observed_rates_kbit=[205000,40000],
                                verified_rates_kbit=[200000,40000],committed=True,verified_rollback=True))
            emit.assert_called_once_with(event='applied',reason='verified_rollback',
                direction='down',limit_mbps=[200.,40.],before_mbps=205.,after_mbps=200.)
            emit.reset_mock()
            with self.assertRaises(ValueError):
                self.publish(sample(sequence=3,verified_rates_kbit=[205000,40000],
                                    committed=True,verified_rollback=True))
            emit.assert_not_called()


    def test_verified_change_log_includes_local_measurement_context(self):
        with patch.object(sqm,'emit') as emit:
            self.publish(sample(verified_rates_kbit=[205000,40000],committed=True,
                                probe_replies_ms=[10.,12.,None],probe_quality=False))
            applied=[c.kwargs for c in emit.call_args_list if c.kwargs.get('event')=='applied']
            self.assertEqual(applied,[dict(event='applied',reason='verified_increase',
                direction='down',limit_mbps=[205.,40.],before_mbps=200.,after_mbps=205.,
                samples_total=1,traffic_mbps=[195.,1.],excess_rtt_ms=4.,probe_replies=2)])


    def test_shared_routes_with_independent_wan_address_cadence(self):
        self.publish()
        path=self.state/'isolated-metrics.json'
        data=sqm.bounded_private_json(path,65536)
        # RC25 after 34,101 native rounds with two recovered transports.
        light=dict(state='active',rounds=34101,reads=41794,checks=5038,fallbacks=2,
                   echo_sent=107561,echo_matched=107555,retry_cause=14,cli_echo_rounds=58,
                   retry_attempts=2,recoveries=2,retry_seconds=0,shaper_cli=0,echo_cli=0,
                   shaper_fast_reads=6809,long_rule_checks=1,transition_exits=1810,
                   route_entries=3645,route_entry_checks=106,route_exits=3645,
                   route_cpu_us=12925200,shaper_cpu_us=20372986,echo_cpu_us=7303206,
                   rule_reads=8103,rule_checks=1294,load_references=106,rule_wall_us=31078172,
                   counter_wall_us=1622700,fused_reads=818,address_reads=12107,
                   address_references=1227,load_rounds=818,route_sets=8926,
                   light_route_sets=3181,light_cli_sets=1139,transition_rounds=1810,
                   echo_c_rounds=35853,echo_io_rounds=35853,light_shared_sets=118)
        import json
        for omit in ((),('long_rule_checks',),('light_shared_sets',),('long_rule_checks','light_shared_sets')):
            raw={k:v for k,v in light.items() if k not in omit}
            packed=sqm.pack_native_light(raw)
            self.assertLess(len(json.dumps(packed)),len(json.dumps(raw))//2)
            self.assertEqual(sqm.project_native_light(dict(native_light=packed)),raw)
        extended=dict(light,**dict.fromkeys(sqm.OPERATION_FIELDS,0))
        self.assertEqual(sqm.project_native_light(dict(native_light=sqm.pack_native_light(extended))),extended)
        detail=dict(extended,**dict.fromkeys(sqm.DETAIL_FIELDS,0))
        detail.update(proof_calls=4,proof_verified=2,proof_cli=1,cli_anchor=1,proof_renewed=1)
        data['metrics']['native_light']=sqm.pack_native_light(detail)
        sqm.atomic_json(path,data)
        self.assertEqual(sqm.isolated_metrics(self.state,self.status,self.now+1)['native_light'],detail)
        edges=dict(detail,**dict.fromkeys(sqm.COMMIT_FIELDS,0))
        edges.update(entry_native=2,extra_native=1,commit_commands=57)
        data['metrics']['native_light']=sqm.pack_native_light(edges)
        sqm.atomic_json(path,data)
        self.assertEqual(sqm.isolated_metrics(self.state,self.status,self.now+1)['native_light'],edges)
        for bad in (dict(edges,prime_commands=-1),dict(edges,entry_native=True),dict(detail,proof_renewed=3),dict(detail,cli_clock=1),dict(detail,child_ipfw_us=-1)):
            self.assertIsNone(sqm.project_native_light(dict(native_light=sqm.pack_native_light(bad))))
        for bad in (dict(extended,proof_cli=1),dict(extended,paired_primes=1),dict(light,proof_calls=1)):
            self.assertIsNone(sqm.project_native_light(dict(native_light=bad)))
        data['metrics']['native_light']=sqm.pack_native_light(light)
        sqm.atomic_json(path,data)
        self.assertEqual(sqm.isolated_metrics(self.state,self.status,self.now+1)['native_light'],light)
        fields=data['metrics']['native_light']['native_v1']
        for bad in ([],fields[1:],fields[:-1],fields+[1],[True,*fields[1:]],
                    [9,*fields[1:]],[3,'active',False,*fields[3:]]):
            self.assertIsNone(sqm.project_native_light(dict(native_light=dict(native_v1=bad))))
        self.assertIsNone(sqm.project_native_light(dict(native_light=dict(native_v1=fields,reads=1))))
        self.assertIsNone(sqm.project_native_light(dict(native_light=sqm.pack_native_light(dict(light,echo_matched=999999)))))
        data['metrics']['native_light']=light
        sqm.atomic_json(path,data)
        self.assertEqual(sqm.project_native_light(data['metrics']),light)
        self.assertEqual(sqm.isolated_metrics(self.state,self.status,self.now+1)['native_light'],light)
        for changes,reason in ((dict(light_shared_sets=2043),'shared_routes'),
                               (dict(light_cli_sets=0),'shared_routes'),
                               (dict(echo_matched=107562),'echo'),
                               (dict(reads=True),'schema'),(dict(extra='secret'),'schema'),
                               (dict(recoveries=3),'recovery'),(dict(rule_checks=9000),'shaper')):
            data['metrics']['native_light']=dict(light,**changes)
            sqm.atomic_json(path,data)
            stages=[]
            self.assertIsNone(sqm.isolated_metrics(self.state,self.status,self.now+1,trace=stages))
            self.assertEqual(stages[-1],'native_'+reason)
            view=sqm.isolated_metrics(self.state,self.status,self.now+1,display_only=True)
            self.assertNotIn('native_light',view)
            self.assertEqual(view['native_issue'],stages[-1])
            self.assertEqual(view['limit_mbps'],data['metrics']['limit_mbps'])
        data['observed_rates_kbit']=[False,1]
        sqm.atomic_json(path,data)
        self.assertIsNone(sqm.isolated_metrics(self.state,self.status,self.now+1,display_only=True))

    def test_metrics_trace_is_bounded_and_preserves_refusal(self):
        self.publish()
        path=self.state/'isolated-metrics.json'
        row=sqm.bounded_private_json(path,65536)
        row['metrics']['publication']['emit_bytes']=True
        sqm.atomic_json(path,row)
        stages=[]
        self.assertIsNone(sqm.isolated_metrics(self.state,self.status,self.now+1,trace=stages))
        self.assertEqual(stages[-1],'publication')
        self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_degraded_state_requires_matching_live_broker_and_fresh_heartbeat(self):
        import os
        self.publish()
        self.publisher.rebase()
        self.publisher.pause_notice('started')
        self.publisher.progress()
        now=time.time()
        health=sqm.runtime_health(self.state,now)
        self.assertEqual(health['state'],'degraded')
        self.assertFalse(health['ready'])
        self.assertFalse(health['probe_quorum'])
        self.assertIsNone(sqm.load_metrics(self.state,now))
        self.assertTrue(overview.overview(self.state)['supervisor']['degraded'])
        path=self.state/'isolated-pause.json'
        row=sqm.bounded_private_json(path,4096)
        for changed in (dict(session='b'*64),dict(broker_pid=102),
                        dict(supervisor_pid=103),dict(reason='unknown'),dict(schema=True)):
            sqm.atomic_json(path,dict(row,**changed))
            self.assertEqual(sqm.runtime_health(self.state,now)['state'],'waiting_metrics')
        sqm.atomic_json(path,row)
        os.utime(self.state/'heartbeat',(now-31,now-31))
        self.assertEqual(sqm.runtime_health(self.state,now)['state'],'waiting_metrics')
        self.publisher.progress()
        self.publisher.pause_notice('completed')
        self.assertFalse(path.exists())
        self.publish(sample(sequence=2,baseline_ready=False))
        self.assertEqual(sqm.runtime_health(self.state,time.time())['state'],'calibrating')
        self.assertFalse(overview.overview(self.state)['supervisor']['degraded'])

    def test_pause_marker_cannot_survive_rebase_or_terminal_status(self):
        self.publisher.pause_notice('started')
        self.publisher.progress()
        self.publisher.rebase()
        self.assertFalse((self.state/'isolated-pause.json').exists())
        self.publisher.pause_notice('started')
        self.publisher.progress()
        self.status['phase']='fault'
        sqm.atomic_json(self.state/'status.json',self.status)
        self.assertEqual(sqm.runtime_health(self.state,time.time())['state'],'reported_fault')


    def test_private_progress_compact_legacy_and_conflict(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        self.assertEqual(row['rates_v1'],[[200.,40.],[195.,1.]])
        self.assertEqual(row['progress_v1'],[1,0,0])
        named=sqm.expand_command_costs(row)
        self.assertEqual(sqm.pack_command_costs(named),row)
        self.assertEqual(sqm.expand_command_costs(named),named)
        legacy=dict(row)
        legacy['limit_mbps'],legacy['traffic_mbps']=legacy.pop('rates_v1')
        self.assertEqual(sqm.expand_command_costs(legacy),named)
        for invalid in (None,[],[1,0],[[],[]],[[200,40],[1,2],[]],[[200,40],[1,-1]]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,rates_v1=invalid)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
        for key in sqm._PROGRESS_V1+sqm._RATES_V1:
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:named[key]})))
        for key in ('commands_v1','signals_v1'):
            self.assertIsNone(sqm.expand_command_costs({k:v for k,v in row.items() if k!=key}))
        for invalid in (None,[],[1,0],[1,0,0,0],[True,0,0],[0,0,0],[1,0,1],[1,-1,0]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,progress_v1=invalid)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_private_latency_group_keeps_nullable_rtt_and_checks_quorum(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        valid=[None,None,True,True,3]
        named=sqm.expand_command_costs(dict(row,latency_v1=valid))
        self.assertIsNone(named['raw_excess_rtt_ms'])
        self.assertEqual(sqm.pack_command_costs(named),dict(row,latency_v1=valid))
        for key in sqm._LATENCY_V1:
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:named[key]})))
        for key in ('commands_v1','signals_v1'):
            self.assertIsNone(sqm.expand_command_costs({k:v for k,v in row.items() if k!=key}))
        for invalid in (None,[],valid[:-1],valid+[0],[0,0,True,False,3],
                        [0,-1,True,True,3],[0,0,1,True,3],[0,0,True,True,4]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,latency_v1=invalid)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))

    def test_advice_snapshot_roundtrip_and_refusal(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        advice=dict(target_kbit=[None,35300],reason='exact_epoch_advice',writable=True)
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True,learned_advice=advice))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        self.assertEqual(row['advice_v1'],[None,35300,'exact_epoch_advice',True])
        self.assertEqual(sqm.load_metrics(self.state,self.now+2)['learned_advice'],advice)
        named=sqm.expand_command_costs(row)
        self.assertEqual(sqm.pack_command_costs(named),row)
        self.assertIsNone(sqm.expand_command_costs(dict(row,learned_advice=advice)))
        for key in ('commands_v1','signals_v1'):
            self.assertIsNone(sqm.expand_command_costs({k:v for k,v in row.items() if k!=key}))
        named['learned_advice']['extra']=1
        self.assertNotIn('advice_v1',sqm.pack_command_costs(named))
        for bad in (None,[],[1,2,3],[None,True,'exact_epoch_advice',True],
                    [None,None,'exact_epoch_advice',True],[1,2,'other',False],[1,2,'exact_epoch_advice',1]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,advice_v1=bad)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))

    def test_usage_snapshot_preserves_null_and_rejects_conflicts(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        self.assertEqual(row['usage_v1'][2],1)
        for key in sqm._USAGE_V1:
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:None})))
        for key in ('commands_v1','signals_v1'):
            self.assertIsNone(sqm.expand_command_costs({k:v for k,v in row.items() if k!=key}))
        for invalid in (None,[],[1,2],[1,2,1,4],[1,2,True],[1,2,2],[1,-1,1],[False,0,1]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,usage_v1=invalid)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))
        legacy=sqm.expand_command_costs(dict(row,usage_v1=[None,None,1]))
        self.assertIsNone(legacy['worker_cpu_seconds'])
        self.assertEqual(sqm.pack_command_costs(legacy),dict(row,usage_v1=[None,None,1]))

    def test_compact_totals_never_override_named_evidence(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True,traffic_mbps=[2.,3.]))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        values=row['totals_v1']
        self.assertEqual(values,[0,0,0,2000,3000])
        self.assertEqual(sqm.load_metrics(self.state,self.now+2)['traffic_sample_sum_milli_mbps'],values[3:])
        for key in ('commands_v1','signals_v1'):
            self.assertIsNone(sqm.expand_command_costs({k:v for k,v in row.items() if k!=key}))
        for key in ('rate_writes','traffic_sample_sum_milli_mbps'):
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:None})))
        for bad in (None,values[:-1],values+[0],[True]+values[1:],[1]+values[1:],
                    values[:3]+[False,0],values[:-1]+[-1]):
            sqm.atomic_json(path,dict(env,metrics=dict(row,totals_v1=bad)))
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))

    def test_signal_snapshot_round_trip_and_rejection(self):
        self.publisher.metrics_interval=2
        path=self.state/'isolated-metrics.json'
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.],full_observation=True))
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        values=row['signals_v1']
        self.assertEqual(len(values),7)
        self.assertTrue(sqm.load_metrics(self.state,self.now+2)['observation']['last_full'])
        extended=dict(row,signals_v1=values+[0,False])
        self.assertEqual(sqm.pack_command_costs(sqm.expand_command_costs(extended)),extended)
        for bad in (None,values[:-1],values+[0],values+[0,True],[True]+values[1:],
                    values[:3]+[False]+values[4:],values[:4]+[0,0,True]):
            env['metrics']=dict(row,signals_v1=bad)
            sqm.atomic_json(path,env)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))
        for key in ('observation','probe_stats'):
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:{}})))
        self.assertIsNone(sqm.expand_command_costs(dict(signals_v1=values)))

    def test_command_snapshot_is_lossless_and_strict(self):
        self.publisher.metrics_interval=2
        self.clock=2.
        self.publish(sample(probe_replies_ms=[10.,12.,14.]))
        path=self.state/'isolated-metrics.json'
        env=sqm.bounded_private_json(path,65536)
        row=env['metrics']
        original=row['commands_v1']
        decoded=sqm.expand_command_costs(row)
        self.assertEqual(sqm.pack_command_costs(decoded),row)
        self.assertEqual(sqm.load_metrics(self.state,self.now+2)['subprocess_calls_total'],
                         decoded['subprocess_calls_total'])
        for bad in (original[:-1],original+[0],None,[True]+original[1:],
                    original[:5]+[-1]+original[6:],[0]*5+[1.]*5):
            env['metrics']=dict(row,commands_v1=bad)
            sqm.atomic_json(path,env)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+2))
        for key in ('subprocess_calls_total','subprocess_wall_seconds_total'):
            self.assertIsNone(sqm.expand_command_costs(dict(row,**{key:decoded[key]})))
            extra=dict(decoded,**{key:dict(decoded[key],unexpected=0)})
            self.assertIs(sqm.pack_command_costs(extra),extra)

    def test_native_command_counts_are_session_deltas_and_bounded(self):
        with patch.object(sqm,'COMMAND_COUNTS',{'route':50,'ping':60,'private':1}):
            self.publisher.command_start=self.publisher.command_counts()
            sqm.COMMAND_COUNTS.update(route=55,ping=63,ipfw=2)
            self.clock=1.
            self.publish(sample(probe_replies_ms=[10.,12.,14.],probe_quality=False))
            row=sqm.load_metrics(self.state,self.now+1)
            self.assertEqual(row['subprocess_calls_total'],dict(route=5,ping=3,ipfw=2,ifconfig=0,netstat=0))
            self.assertEqual(sqm.read_history(self.state,10)[0]['subprocess_calls_total'],
                             row['subprocess_calls_total'])
            self.publisher.rebase()
            sqm.COMMAND_COUNTS['route']+=3
            self.clock=2.
            self.publish(sample(sequence=2,probe_replies_ms=[10.,12.,14.],probe_quality=False))
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)['subprocess_calls_total']['route'],8)
            path=self.state/'isolated-metrics.json'
            envelope=sqm.bounded_private_json(path,65536)
            envelope['metrics']['subprocess_calls_total']['private']=1
            sqm.atomic_json(path,envelope)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))
            del envelope['metrics']['subprocess_calls_total']['private']
            envelope['metrics']['subprocess_calls_total']['route']=True
            sqm.atomic_json(path,envelope)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))


    def test_refresh_verified_by_supervisor_and_rebase(self):
        import supervise
        import os
        if os.utime not in os.supports_fd or not hasattr(os,'O_NOFOLLOW'):
            self.skipTest('No descriptor timestamp support')
        p=telemetry.Publisher(self.state,SESSION,101,100,'performance',
            clock=lambda:self.clock,metrics_interval=2)
        p.progress()
        path=self.state/'heartbeat'
        os.utime(path,(1,1))
        stamp=supervise.isolated_heartbeat(self.state,SESSION,101)
        self.assertIsNotNone(stamp)
        inode=path.stat().st_ino
        count=sqm.WRITE_BYTES['heartbeat']
        self.clock=5.
        p.progress()
        self.assertEqual((p.heartbeat_replacements,p.heartbeat_refreshes),(1,1))
        self.assertEqual(path.stat().st_ino,inode)
        self.assertEqual(sqm.WRITE_BYTES['heartbeat'],count)
        current=supervise.isolated_heartbeat(self.state,SESSION,101,stamp)
        self.assertGreater(current,stamp)
        self.assertIsNone(supervise.isolated_heartbeat(self.state,SESSION,101,current))
        self.assertIsNone(supervise.isolated_heartbeat(self.state,SESSION,102))
        p.rebase()
        self.assertEqual((p.heartbeat_replacements,p.heartbeat_refreshes),(2,1))
        with patch.object(os,'supports_fd',set()):
            self.clock=10.
            p.progress()
        self.assertEqual((p.heartbeat_replacements,p.heartbeat_refreshes),(3,1))

    def test_refresh_refuses_aliases_changed_identity_and_unsafe_mode(self):
        import os
        row=dict(schema=1,session=SESSION,broker_pid=101)
        other=self.state/'other'
        path=self.state/'heartbeat'
        sqm.atomic_json(other,row)
        original=other.stat().st_mtime_ns
        for link in (os.link,os.symlink):
            link(other,path)
            self.assertFalse(sqm.publish_ephemeral_json(self.state,'heartbeat',row,refresh=True))
            self.assertEqual(other.stat().st_mtime_ns,original)
            self.assertFalse(path.samefile(other))
            path.unlink()
        sqm.atomic_json(path,dict(row,broker_pid=102))
        self.assertFalse(sqm.publish_ephemeral_json(self.state,'heartbeat',row,refresh=True))
        self.assertEqual(sqm.read_json(path),row)
        path.chmod(0o644)
        self.assertFalse(sqm.publish_ephemeral_json(self.state,'heartbeat',row,refresh=True))
        self.assertEqual(path.stat().st_mode&0o777,0o600)

    def test_equal_nonzero_variations_share_storage_without_losing_weight(self):
        window=telemetry.PublicationProbeWindow()
        for i in range(250):
            window.add([1.+i,2.+i,3.+i])
        self.assertEqual(len(window._edges),119)
        self.assertEqual(len({id(edge) for edge in window._edges}),1)
        self.assertEqual(window._ordered,[1.]*357)
        for i in range(120):
            window.add([None]*3)
        self.assertEqual(window._ordered,[])

    def test_mask_rollover_all_five_observation_combinations(self):
        from itertools import product
        window=telemetry.PublicationProbeWindow()
        for series in product(range(8),repeat=5):
            missing=0
            for mask in series:
                missing|=mask
                window.add([None if mask&bit else 1. for bit in (1,2,4)])
            self.assertEqual(window.increase_allowed(),missing.bit_count()<=1)

    def test_ephemeral_publications_are_atomic_but_not_durable_transactions(self):
        with patch.object(sqm.os,'fsync') as sync:
            sqm.publish_ephemeral_json(self.state,'isolated-metrics.json',{'old':True})
            sqm.publish_ephemeral_json(self.state,'heartbeat',{'old':True})
            sync.assert_not_called()
            for name in ('recovery.json','binding.json','status.json','../heartbeat',
                         'isolated-pause.json','learned-rates.json','/tmp/heartbeat'):
                with self.subTest(name=name),self.assertRaises(ValueError):
                    sqm.publish_ephemeral_json(self.state,name,{'unsafe':True})
            with self.assertRaises(ValueError):
                sqm.publish_ephemeral_json(self.state,'isolated-metrics.json',{'x':float('nan')})
            self.assertEqual(sqm.read_json(self.state/'isolated-metrics.json'),{'old':True})
            self.assertFalse(list(self.state.glob('.sqm-*')))
            sqm.atomic_json(self.state/'recovery.json',{'durable':True})
            self.assertEqual(sync.call_count,2)
            self.assertEqual(sqm.read_json(self.state/'recovery.json'),{'durable':True})

    def test_ephemeral_publication_rejects_untrusted_directory(self):
        other=self.state/'public'
        other.mkdir(mode=0o755)
        # A private caller umask must not turn this negative fixture into a trusted directory.
        other.chmod(0o755)
        self.assertEqual(other.stat().st_mode & 0o777,0o755)
        with self.assertRaises(ValueError):
            sqm.publish_ephemeral_json(other,'heartbeat',{})
        self.assertFalse((other/'heartbeat').exists())
        link=self.state/'link'
        link.symlink_to(self.state,target_is_directory=True)
        with self.assertRaises(ValueError):
            sqm.publish_ephemeral_json(link,'heartbeat',{})

    def test_native_wall_duration_is_session_delta_and_validated(self):
        with patch.object(sqm,'COMMAND_COUNTS',{'route':40}), \
                patch.object(sqm,'COMMAND_WALL_SECONDS',{'route':2.,'private':50.}):
            self.publisher.command_start=self.publisher.command_counts()
            self.publisher.command_wall_start=self.publisher.command_wall_seconds()
            sqm.COMMAND_COUNTS.update(route=44,ping=3)
            sqm.COMMAND_WALL_SECONDS.update(route=2.500000123,ping=.75)
            self.clock=1.
            self.publish(sample(probe_replies_ms=[10.,12.,14.],probe_quality=False))
            row=sqm.load_metrics(self.state,self.now+1)
            self.assertEqual(row['subprocess_wall_seconds_total'],
                dict(route=.5,ping=.75,ifconfig=0.,netstat=0.,ipfw=0.))
            self.publisher.rebase()
            sqm.COMMAND_COUNTS['route']+=1
            sqm.COMMAND_WALL_SECONDS['route']+=.25
            self.clock=2.
            self.publish(sample(sequence=2,probe_replies_ms=[10.,12.,14.],probe_quality=False))
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)
                ['subprocess_wall_seconds_total']['route'],.75)
            path=self.state/'isolated-metrics.json'
            env=sqm.bounded_private_json(path,65536)
            clean=env['metrics']['subprocess_wall_seconds_total'].copy()
            for invalid in (dict(clean,private=1.),dict(clean,route=True),
                            dict(clean,route=-1.),dict(clean,netstat=1.),
                            dict(clean,route=10**400)):
                env['metrics']['subprocess_wall_seconds_total']=invalid
                sqm.atomic_json(path,env)
                self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_config_pause_reports_unknown_quorum_not_failed_probes(self):
        self.publish()
        self.publisher.rebase()
        self.publisher.pause_notice('started','config_lock_busy')
        self.publisher.progress()
        now=time.time()
        health=sqm.runtime_health(self.state,now)
        self.assertEqual(health['state'],'degraded')
        self.assertEqual(health['wait_reason'],'config_lock_busy')
        self.assertIsNone(health['probe_quorum'])
        self.assertFalse(health['ready'])
        self.assertIsNone(sqm.load_metrics(self.state,now))
        supervisor=overview.overview(self.state)['supervisor']
        self.assertTrue(supervisor['degraded'])
        self.assertEqual(supervisor['wait_reason'],'config_lock_busy')
        self.publisher.pause_notice('completed')
        self.assertFalse((self.state/'isolated-pause.json').exists())


    def test_wan_pause_is_distinct_from_probe_failure(self):
        self.publish()
        self.publisher.rebase()
        self.publisher.pause_notice('started','wan_route_unavailable')
        self.publisher.progress()
        now=time.time()
        health=sqm.runtime_health(self.state,now)
        self.assertEqual(health['state'],'degraded')
        self.assertEqual(health['wait_reason'],'wan_route_unavailable')
        self.assertIsNone(health['probe_quorum'])
        self.assertFalse(health['ready'])
        self.assertIsNone(sqm.load_metrics(self.state,now))
        self.assertEqual(overview.overview(self.state)['supervisor']['wait_reason'],'wan_route_unavailable')
        self.publisher.pause_notice('completed')
        self.assertFalse((self.state/'isolated-pause.json').exists())

    def test_firewall_reload_pause_is_reported_without_stale_metrics(self):
        self.publish()
        self.publisher.rebase()
        self.publisher.pause_notice('started','firewall_reload_pending')
        self.publisher.progress()
        now=time.time()
        health=sqm.runtime_health(self.state,now)
        self.assertEqual(health['state'],'degraded')
        self.assertEqual(health['wait_reason'],'firewall_reload_pending')
        self.assertFalse(health['ready'])
        self.assertIsNone(sqm.load_metrics(self.state,now))
        self.assertEqual(overview.overview(self.state)['supervisor']['wait_reason'],'firewall_reload_pending')
        self.publisher.pause_notice('completed')
        self.assertFalse((self.state/'isolated-pause.json').exists())

    def test_interval_traffic_totals_survive_rebase_and_are_not_archived(self):
        self.publish(sample(traffic_mbps=[1.2345,2.]))
        first=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(first['traffic_sample_sum_milli_mbps'],[1234,2000])
        self.publisher.rebase()
        self.publish(sample(sequence=2,traffic_mbps=[10.,0.]))
        second=sqm.load_metrics(self.state,self.now+1)
        self.assertEqual(second['traffic_sample_sum_milli_mbps'],[11234,2000])
        self.assertNotIn('traffic_sample_sum_milli_mbps',sqm.read_history(self.state,10)[-1])
        path=self.state/'isolated-metrics.json'
        envelope=sqm.bounded_private_json(path,65536)
        for invalid in ([True,2000],[9999,2000],[11234,200000001],[1,2,3]):
            envelope['metrics']['traffic_sample_sum_milli_mbps']=invalid
            sqm.atomic_json(path,envelope)
            self.assertIsNone(sqm.load_metrics(self.state,self.now+1))

    def test_compact_archive_preserves_each_recent_row_across_rebase(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                                          clock=lambda:self.clock,archive_batch=5)
        recent=[]
        with patch.object(sqm,'append_history',side_effect=lambda state,row:recent.append(dict(row))), \
                patch.object(sqm,'append_archive_batch') as archive:
            for i in range(5):
                self.clock=60.*i
                if i==3:
                    self.publisher.rebase()
                self.publish(sample(sequence=i+1))
            self.assertEqual(archive.call_args.args[1],recent)
            self.assertIsNone(self.publisher.archive_shape)
            self.assertIsNone(self.publisher.archive_day)

    def test_archive_separates_utc_days(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                                            clock=lambda:self.clock,archive_batch=sqm.ARCHIVE_BATCH)
        with patch.object(sqm,'append_archive_batch') as archive, patch.object(telemetry.time,'time',side_effect=lambda:self.now):
            self.now=(int(self.now//86400)+1)*86400-60.
            for i in range(2):
                self.clock=60.*i
                self.status['updated_at']=self.now
                sqm.atomic_json(self.state/'status.json',self.status)
                self.publish(sample(sequence=i+1))
                self.now+=60.
            self.assertEqual(archive.call_count,1)
            self.assertEqual(len(archive.call_args.args[1]),1)
            self.assertEqual(len(self.publisher.archive_pending),1)

    def test_archive_batch_preserves_recent_minutes_and_survives_rebase(self):
        self.publisher=telemetry.Publisher(self.state,SESSION,101,100,'performance',
                                            clock=lambda:self.clock,archive_batch=5)
        with patch.object(sqm,'append_archive_batch') as archive, \
                patch.object(telemetry.time,'time',side_effect=lambda:self.now):
            for i in range(5):
                self.clock=60.*i
                self.now+=60.
                self.status['updated_at']=self.now
                sqm.atomic_json(self.state/'status.json',self.status)
                if i==2:
                    self.publisher.rebase()
                self.publish(sample(sequence=i+1))
                self.assertEqual(len(sqm.read_history(self.state,10)),i+1)
                self.assertEqual(archive.call_count,int(i==4))
            rows=archive.call_args.args[1]
            self.assertEqual(len(rows),5)
            self.assertEqual(['resource_window' in r for r in rows],[False,True,False,True,True])
            self.assertEqual(self.publisher.archive_pending,[])

    def test_corrupt_archive_does_not_stop_live_measurements_or_recent_history(self):
        with patch.object(sqm,'append_archive',side_effect=RecursionError('corrupt')), \
                patch.object(sqm,'emit') as emit:
            self.publish()
            self.clock=60.
            self.publish(sample(sequence=2))
            self.assertEqual(len(sqm.read_history(self.state,10)),2)
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],2)
            emit.assert_called_once_with(event='history_error',
                error='isolated history publication failed',history_kind='archive')
            self.clock=900.
            self.publish(sample(sequence=3))
            self.assertEqual(emit.call_count,2)
        with patch.object(sqm,'append_archive') as archive,patch.object(sqm,'emit') as emit:
            self.clock=960.
            self.publish(sample(sequence=4))
            archive.assert_called_once()
            emit.assert_called_once_with(event='history_recovered',history_kind='archive')
            self.assertEqual(self.publisher.history_faults,{})

    def test_recent_history_failure_does_not_skip_archive(self):
        with patch.object(sqm,'append_history',side_effect=OSError('fixture')), \
                patch.object(sqm,'append_archive') as archive,patch.object(sqm,'emit') as emit:
            self.publish()
            archive.assert_called_once()
            emit.assert_called_once_with(event='history_error',
                error='isolated history publication failed',history_kind='recent')
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],1)


    def test_history_and_diagnostic_failure_does_not_skip_other_sink(self):
        with patch.object(sqm,'append_history',side_effect=OSError('fixture')), \
                patch.object(sqm,'append_archive') as archive, \
                patch.object(sqm,'emit',side_effect=OSError('log unavailable')):
            self.publisher.baseline_state=True
            self.publish()
            archive.assert_called_once()
            self.assertIn('recent',self.publisher.history_faults)
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],1)
        with patch.object(sqm,'append_history'),patch.object(sqm,'append_archive') as archive, \
                patch.object(sqm,'emit',side_effect=OSError('log unavailable')):
            self.clock=60.
            self.publish(sample(sequence=2))
            archive.assert_called_once()
            self.assertEqual(self.publisher.history_faults,{})
            self.assertEqual(sqm.load_metrics(self.state,self.now+1)['samples_total'],2)

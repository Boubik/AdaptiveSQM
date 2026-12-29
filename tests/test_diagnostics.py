import configparser
import json
import tempfile
import unittest
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
import diagnostics as d
import adaptive_sqm as sqm
import overview

STAMP='2026-12-13T10:00:00+00:00'

class DiagnosticsTests(unittest.TestCase):
    def test_native_light_events_are_bounded(self):
        row=dict(ts=STAMP,event='isolated_native_light',outcome='active',reason='telemetry',
                 direct_reads=18,parity_checks=2,rounds=15,secret='private')
        self.assertNotIn('secret',d.project_event(row))
        self.assertIsNone(d.project_event(dict(row,rounds=True)))
        self.assertIsNone(d.project_event(dict(row,reason='private')))
        self.assertEqual(d.project_event(dict(row,outcome='fallback',reason='echo')),
            dict(ts=STAMP,event='isolated_native_light',outcome='fallback',reason='echo',rounds=15))

    def test_bounded_transport_projection(self):
        row=dict(ts=STAMP,event='isolated_native_light',outcome='fallback',reason='transport',
                 rounds=77,transport_kind='network',transport_phase='probe',error='private')
        for kind in ('network','size','resources','endpoint','interrupted','descriptor','io','peer','permission'):
            self.assertEqual(d.project_event(dict(row,transport_kind=kind))['transport_kind'],kind)
        self.assertNotIn('transport_kind',d.project_event(dict(row,transport_kind='private')))
        self.assertNotIn('private',str(d.project_event(row)))
        self.assertNotIn('transport_phase',d.project_event(dict(row,transport_phase='private')))

    def test_native_retry_has_only_bounded_public_details(self):
        row=dict(ts=STAMP,event='isolated_native_light',outcome='scheduled',
                 reason='route_cli',seconds=30,raw='private')
        self.assertEqual(d.project_event(row),{k:v for k,v in row.items() if k!='raw'})
        self.assertIsNone(d.project_event(dict(row,reason='private')))
        self.assertIsNone(d.project_event(dict(row,seconds=-1)))

    def test_projection_redacts_raw_data(self):
        row=dict(ts=STAMP,event='applied',limit_mbps=[200,41],reason='decrease_delay',
                 error='SECRET',probe_targets=['192.168.1.1'],ids=[10000,10001])
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='applied',limit_mbps=[200,41],reason='decrease_delay'))
        self.assertIsNone(d.project_event(dict(ts=STAMP,mode='apply_service')))
        self.assertIsNone(d.project_event(dict(ts='<script>',event='applied')))
        self.assertNotIn('reason',d.project_event(dict(ts=STAMP,event='fatal',reason='<script>')))
    def test_calibration_recovery_projection_is_bounded(self):
        row=dict(ts=STAMP,event='isolated_calibration_recovery',
                 reason='probe_quorum_lost',outcome='preserved',raw='private')
        self.assertEqual(d.project_event(row),{k:v for k,v in row.items() if k!='raw'})
        self.assertEqual(d.project_event(dict(row,outcome='relearn'))['outcome'],'relearn')
        self.assertIsNone(d.project_event(dict(row,reason='unknown')))
        self.assertIsNone(d.project_event(dict(row,outcome='unknown')))

    def test_quorum_rollback_projection_is_bounded(self):
        row=dict(ts=STAMP,event='isolated_probe_rollback',reason='probe_quorum_lost',
                 outcome='completed',direction='down',before_mbps=193.1,after_mbps=191.8,
                 limit_mbps=[191.8,33.8],runtime_session='private',error='private')
        self.assertEqual(d.project_event(row),{k:v for k,v in row.items()
                         if k not in ('runtime_session','error')})
        for change in (dict(direction='up'),dict(before_mbps=191.8),
                       dict(after_mbps=True),dict(limit_mbps=[193.1,33.8]),
                       dict(reason='unknown'),dict(outcome='started')):
            self.assertIsNone(d.project_event(dict(row,**change)))

    def test_supervisor_stop_projection_is_bounded(self):
        row=dict(ts=STAMP,event='supervisor_stop_requested',reason='sigterm',
                 supervisor_pid=1234,runtime_session='private',sender='private')
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event=row['event'],reason='sigterm'))
        self.assertIsNone(d.project_event(dict(row,reason='unverified_sender')))

    def test_supervisor_terminal_projection_is_bounded(self):
        row=dict(ts=STAMP,event='supervisor_finished',reason='sigint',outcome='stopped',
                 stop_signal='sigint',requested_stop=True,fault=False,worker_status=0,
                 runtime_session='private',supervisor_pid=1234,error='private')
        expected={k:v for k,v in row.items() if k not in ('runtime_session','supervisor_pid','error')}
        self.assertEqual(d.project_event(row),expected)
        for change in (dict(worker_status=True),dict(worker_status=1),dict(fault=True),
                       dict(requested_stop=False),dict(stop_signal='sigterm'),
                       dict(reason='unknown'),dict(outcome='fault')):
            self.assertIsNone(d.project_event(dict(row,**change)))
        fault=dict(row,reason='unresolved_recovery',outcome='fault',fault=True)
        self.assertEqual(d.project_event(fault)['reason'],'unresolved_recovery')
        legacy=dict(ts=STAMP,event='supervisor_finished',worker_status=0,fault=False)
        self.assertEqual(d.project_event(legacy),dict(ts=STAMP,event='supervisor_finished'))

    def test_bounded_tail_and_partial_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'service.jsonl'
            row=lambda i: (json.dumps(dict(ts=STAMP,event='applied',limit_mbps=[i,41]))+'\n').encode()
            path.write_bytes(b''.join(row(i) for i in range(30))+b'bad\n'+row(31)+b'{"event":')
            with patch.object(d,'MAX_BYTES',600),patch.object(d,'MAX_EVENTS',3):
                r=d.read_events(path)
                self.assertTrue(r['tail_truncated'])
                self.assertLessEqual(r['tail_bytes'],600)
                self.assertEqual(len(r['events']),3)
                self.assertEqual(r['events'][-1]['limit_mbps'],[31,41])
    def test_exact_tail_boundary_keeps_first_complete_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'service.jsonl'
            row=lambda i: (json.dumps(dict(ts=STAMP,event='applied',limit_mbps=[i,41]))+'\n').encode()
            path.write_bytes(row(1)+row(2)+row(3))
            with patch.object(d,'MAX_BYTES',len(row(2)+row(3))):
                result=d.read_events(path)
            self.assertTrue(result['tail_truncated'])
            self.assertEqual([r['limit_mbps'][0] for r in result['events']],[2,3])
            with patch.object(d,'MAX_BYTES',len(row(2)+row(3))-1):
                result=d.read_events(path)
            self.assertEqual([r['limit_mbps'][0] for r in result['events']],[3])

    def test_deep_invalid_record_does_not_hide_other_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'service.jsonl'
            row=(json.dumps(dict(ts=STAMP,event='applied'))+'\n').encode()
            path.write_bytes(row+b'['*4000+b'0'+b']'*4000+b'\n'+row)
            result=d.read_events(path)
            self.assertEqual(len(result['events']),2)

    def test_unsafe_log_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'log'
            target=Path(tmp)/'secret'
            target.write_text('secret')
            p.symlink_to(target)
            with self.assertRaises(OSError): d.read_events(p)
            p.unlink()
            p.write_text('anything')
            p.chmod(0o666)
            with self.assertRaises(ValueError): d.read_events(p)
    def test_doctor_projection(self):
        row=dict(ok=True,checks={'shaper':{'ok':True,'error':'secret'}},recovery_journal_present=True,ids=[1,2])
        with patch.object(d.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(row),'')) as run:
            r=d.check('doctor')
            self.assertTrue(r['ok'])
            self.assertTrue(r['checks']['shaper'])
            self.assertTrue(r['recovery_journal_present'])
            self.assertNotIn('secret',json.dumps(r))
            self.assertNotIn('ids',r)
            run.assert_called_once_with(['/usr/sbin/service','adaptive_sqm','onedoctor'],capture_output=True,text=True,timeout=25)
    def test_setup_does_not_export_uuid(self):
        row=dict(state='ready',ready=True,proposed_action='reuse_existing_pair',bindings=[{'rule_uuid':'secret'}])
        with patch.object(d.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(row),'')):
            self.assertEqual(d.check('setup'),dict(schema=1,available=True,state='ready',ready=True,proposed_action='reuse_existing_pair'))
        with self.assertRaises(ValueError): d.check('restart')
    def test_diagnostics_acl_is_independent(self):
        root=Path(__file__).resolve().parents[1]/'contrib/opnsense'
        acl=ET.parse(root/'mvc/app/models/OPNsense/AdaptiveSQM/ACL/ACL.xml')
        diag={x.text for x in acl.findall('./page-services-adaptivesqm-diagnostics/patterns/pattern')}
        self.assertEqual(diag,{'ui/adaptivesqm/index/diagnostics','ui/adaptivesqm/index/logs'}|{'api/adaptivesqm/diagnostics/'+x for x in ('doctor','setup','events')})
        for other in ('page-firewall-adaptivesqm-overview','page-services-adaptivesqm-management'):
            self.assertFalse(diag&{x.text for x in acl.findall('./'+other+'/patterns/pattern')})
        c=configparser.ConfigParser(interpolation=None)
        c.read(root/'service/conf/actions.d/actions_adaptivesqm.conf')
        for action in ('doctor','setup','events'):
            self.assertEqual(c['diagnostics_'+action]['parameters'],'')
            self.assertTrue(c['diagnostics_'+action]['command'].endswith('diagnostics.py '+action))
    def test_probe_statistics(self):
        p=sqm.ProbeTelemetry()
        self.assertIsNone(p.summary()['probe_no_reply_pct'])
        for values in ([8,9,22],[10,None,23],[11,12,23]):
            p.add(dict(zip(sqm.TARGETS,values)))
        r=p.summary()
        self.assertEqual(r['probe_attempts'],9)
        self.assertAlmostEqual(r['probe_no_reply_pct'],100/9)
        # adjacent differences: 2,1,1,0; no cross-gap delta on second target.
        self.assertEqual(r['rtt_variation_ms'],1)
        self.assertEqual(overview.project({'probe_stats':r})['rtt_variation_ms'],1)
        self.assertIsNone(overview.project({})['probe_no_reply_pct'])
    def test_probe_window_bounded(self):
        p=sqm.ProbeTelemetry()
        p.add(dict.fromkeys(sqm.TARGETS,None))
        for i in range(120): p.add(dict.fromkeys(sqm.TARGETS,8))
        self.assertEqual(p.summary(),dict(probe_attempts=360,probe_no_reply_pct=0,rtt_variation_ms=0,increase_allowed=True))

    def test_isolated_fault_and_worker_exit_are_visible_without_raw_error(self):
        fault=dict(ts=STAMP,event='isolated_runtime_fault',reason='probe_quorum_lost',
                   module='trusted_measurements',error='secret',traceback='private')
        self.assertEqual(d.project_event(fault),dict(ts=STAMP,event='isolated_runtime_fault',
                         reason='probe_quorum_lost',module='trusted_measurements'))
        self.assertNotIn('module',d.project_event(dict(fault,module='/conf/config.xml')))
        row=dict(ts=STAMP,event='isolated_worker_exit',exit_status=-9,stderr='private')
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='isolated_worker_exit',exit_status=-9))
        self.assertNotIn('exit_status',d.project_event(dict(row,exit_status=True)))
        self.assertIsNotNone(d.project_event(dict(ts=STAMP,event='isolated_configured_reset')))
        event=dict(ts=STAMP,event='isolated_measurement_resync',
                   reason='counter_interval_long',outcome='completed',raw='private')
        self.assertEqual(d.project_event(event),dict(ts=STAMP,event='isolated_measurement_resync',
                         reason='counter_interval_long',outcome='completed'))


    def test_freshness_deferral_and_fault_location_projection(self):
        row=dict(ts=STAMP,event='isolated_operating_resume',outcome='deferred',
                 reason='evidence_freshness_expired',retry_seconds=30,raw='private')
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='isolated_operating_resume',
            outcome='deferred',reason='evidence_freshness_expired',retry_seconds=30))
        self.assertIsNone(d.project_event(dict(row,retry_seconds=50)))
        fault=dict(ts=STAMP,event='isolated_runtime_fault',reason='evidence_freshness_expired',
                   module='broker_evidence',function='collect',line=90,
                   exception_type='EvidenceFreshnessExpired',transaction_stage='readback',traceback='private')
        self.assertEqual(d.project_event(fault),{k:v for k,v in fault.items() if k!='traceback'})
        invalid=d.project_event(dict(fault,function='/conf/config.xml',line=-1,exception_type='private',transaction_stage='private'))
        for key in ('function','line','exception_type','transaction_stage'):
            self.assertNotIn(key,invalid)

    def test_lifecycle_events_project_only_safe_fields(self):
        row=dict(ts=STAMP,event='isolated_baseline',outcome='ready',samples_total=15,
                 limit_mbps=[155,30],runtime_session='secret',probe_replies_ms=[1,2,3])
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='isolated_baseline',
                         outcome='ready',samples_total=15,limit_mbps=[155,30]))
        self.assertNotIn('samples_total',d.project_event(dict(row,samples_total=True)))
        self.assertNotIn('samples_total',d.project_event(dict(row,samples_total=-1)))
        self.assertEqual(d.project_event(dict(ts=STAMP,event='isolated_worker_rotation',
                         outcome='completed',reason='sample_budget',pid=123)),
                         dict(ts=STAMP,event='isolated_worker_rotation',outcome='completed',
                              reason='sample_budget'))


    def test_rate_event_context_validated_and_bounded(self):
        row=dict(ts=STAMP,event='applied',reason='verified_increase',samples_total=20,
                 traffic_mbps=[154.,1.],excess_rtt_ms=0.,probe_replies=3,
                 raw_probe_replies=[1,2,3],worker_reason='private')
        projected=d.project_event(row)
        self.assertEqual(projected['traffic_mbps'],[154.,1.])
        self.assertEqual(projected['excess_rtt_ms'],0.)
        self.assertEqual(projected['probe_replies'],3)
        self.assertNotIn('raw_probe_replies',projected)
        invalid=d.project_event(dict(row,traffic_mbps=[True,1],excess_rtt_ms=-1,probe_replies=4))
        for key in ('traffic_mbps','excess_rtt_ms','probe_replies'):
            self.assertNotIn(key,invalid)


    def test_rate_bounds_are_strict_and_redact_configuration(self):
        row=dict(ts=STAMP,event='isolated_rate_bounds',limit_mbps=[155.,30.],
                 floor_mbps=[31.,6.],cap_mbps=[2000.,41.],cap_auto=[True,False],
                 private='secret')
        result=d.project_event(row)
        self.assertEqual(result['cap_auto'],[True,False])
        self.assertEqual(result['cap_mbps'],[2000.,41.])
        self.assertNotIn('private',result)
        for invalid in (dict(row,cap_auto=[1,False]),dict(row,cap_mbps=[200.,41.]),
                        dict(row,floor_mbps=[160.,6.]),dict(row,limit_mbps=[10**400,30.]),
                        dict(row,event=[])):
            self.assertIsNone(d.project_event(invalid))

    def test_learned_rate_event_is_bounded_and_does_not_export_scope(self):
        row=dict(ts=STAMP,event='isolated_learned_rates',outcome='available',
                 learned_mbps=[174.3,None],identity='a'*64,route='b'*64)
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='isolated_learned_rates',
                         outcome='available',learned_mbps=[174.3,None]))
        for invalid in ([True,None],[0,30.5],[10**400,None],[174.3,float('nan')],['174.3',None]):
            self.assertNotIn('learned_mbps',d.project_event(dict(row,learned_mbps=invalid)))


    def test_boot_wait_events_only_export_fixed_reasons(self):
        row=dict(ts=STAMP,event='isolated_boot_recovery_wait',outcome='waiting',
                 reason='evidence_freshness_expired',boot='a'*64)
        self.assertEqual(d.project_event(row),dict(ts=STAMP,event='isolated_boot_recovery_wait',
                         outcome='waiting',reason='evidence_freshness_expired'))
        self.assertIsNone(d.project_event(dict(row,reason='private')))

    def test_boot_recovery_event_does_not_export_boot_identity_or_journal(self):
        row=dict(ts=STAMP,event='isolated_boot_recovery',outcome='completed',
                 automatic=True,boot_epoch={'boot':'a'*64,'source':'b'*64},
                 route='c'*64,journal={'initial':[200.,40.]})
        self.assertEqual(d.project_event(row),dict(ts=STAMP,
                         event='isolated_boot_recovery',outcome='completed'))

    def test_wan_rebind_event_redacts_old_and_new_route_identity(self):
        row=dict(ts=STAMP,event='isolated_wan_rebind',outcome='completed',
                 automatic=True,old_route='a'*64,new_route='b'*64,
                 address='192.0.2.4')
        self.assertEqual(d.project_event(row),dict(ts=STAMP,
                         event='isolated_wan_rebind',outcome='completed'))

    def test_reload_across_midnight_uses_only_paired_utc_evidence(self):
        start=dict(event='isolated_measurement_resync',reason='firewall_reload_pending',
                   outcome='started',ts='2026-12-28T23:59:58+01:00')
        end=dict(start,outcome='completed',ts='2026-12-28T23:02:21Z')
        def latest(*rows):
            return d.pause_history(rows)['last_completed_firewall_reload']
        self.assertEqual(latest(start,end),dict(started_at='2026-12-28T22:59:58+00:00',
                         completed_at='2026-12-28T23:02:21+00:00',seconds=143.))
        for middle in (dict(start,event='isolated_runtime_fault'),dict(start,ts='broken')):
            self.assertIsNone(latest(start,middle,end))
        self.assertIsNone(latest(end,start))
        self.assertIsNone(latest(start,dict(end,ts='2026-12-28T22:59:57Z')))

    def test_pause_history_pairs_only_same_reason_and_session(self):
        def e(second,event='isolated_measurement_resync',**fields):
            return dict(ts=f'2026-12-13T10:00:{second:02d}+00:00',event=event,**fields)
        rows=[e(0,outcome='completed',reason='probe_quorum_lost'),
              e(1,outcome='started',reason='probe_quorum_lost'),
              e(7,outcome='completed',reason='probe_quorum_lost'),
              e(10,outcome='started',reason='wan_route_unavailable'),
              e(14,event='isolated_runtime_fault'),
              e(20,outcome='completed',reason='wan_route_unavailable'),
              e(21,outcome='started',reason='config_lock_busy'),
              e(24,outcome='completed',reason='config_lock_busy'),
              e(25,outcome='started',reason='probe_quorum_lost'),
              e(29,outcome='completed',reason='probe_quorum_lost'),
              e(30,outcome='started',reason='wan_route_unavailable')]
        h=d.pause_history(rows)
        self.assertEqual(h['unmatched_completions'],2)
        self.assertEqual(h['reasons']['probe_quorum_lost'],
                         dict(completed=2,total_seconds=10.,last_seconds=4.,longest_seconds=6.,incomplete=0))
        self.assertEqual(h['reasons']['config_lock_busy']['total_seconds'],3.)
        self.assertEqual(h['reasons']['wan_route_unavailable']['incomplete'],2)
        self.assertIsNone(h['reasons']['wan_route_unavailable']['last_seconds'])

    def test_controller_recovery_history_preserves_exact_pairing(self):
        def e(second,outcome,reason):
            return dict(ts=f'2026-12-13T10:00:{second:02d}+00:00',
                        event='isolated_measurement_resync',outcome=outcome,reason=reason)
        h=d.pause_history([e(0,'started','controller_sample_gap'),
                           e(4,'completed','controller_sample_gap'),
                           e(6,'started','controller_ack_eof'),
                           e(9,'completed','controller_sample_eof')])
        self.assertEqual(h['reasons']['controller_recovery']['completed'],1)
        self.assertEqual(h['reasons']['controller_recovery']['total_seconds'],4.)
        self.assertEqual(h['reasons']['controller_recovery']['incomplete'],1)
        self.assertEqual(h['unmatched_completions'],1)

    def test_pause_history_refuses_backward_clock_and_cross_reason(self):
        start=dict(ts=STAMP,event='isolated_measurement_resync',
                   outcome='started',reason='wan_route_unavailable')
        for end in (dict(start,ts='2026-12-13T09:59:59+00:00',outcome='completed'),
                    dict(start,outcome='completed',reason='config_lock_busy'),
                    dict(start,ts='invalid',outcome='completed')):
            h=d.pause_history([start,end])
            self.assertEqual(h['reasons']['wan_route_unavailable']['completed'],0)
            self.assertEqual(h['reasons']['wan_route_unavailable']['incomplete'],1)

    def test_history_sink_events_are_visible_without_raw_error(self):
        for name in ('history_error','history_recovered'):
            row=dict(ts=STAMP,event=name,history_kind='archive',error='private path')
            self.assertEqual(d.project_event(row),dict(ts=STAMP,event=name,history_kind='archive'))
            self.assertNotIn('history_kind',d.project_event(dict(row,history_kind='private')))

    def test_duplicate_and_nonfinite_diagnostic_records_are_not_projected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'service.jsonl'
            good=(json.dumps(dict(ts=STAMP,event='applied'))+'\n').encode()
            duplicate=good.replace(b'"event":',b'"event":"fatal","event":')
            invalid=good.replace(b'}',b',"unknown":NaN}')
            path.write_bytes(good+duplicate+invalid+good)
            self.assertEqual(len(d.read_events(path)['events']),2)


    def test_learned_decision_projection_is_direction_specific_and_bounded(self):
        row=dict(ts=STAMP,event='isolated_learned_decision',direction='up',
                 outcome='revoked',reason='rollback_uncertain_or_congested',
                 prior_hint_mbps=31.5,hint_mbps=None,verified_rate_mbps=30.9,writable=True)
        self.assertEqual(d.project_event(dict(row,identity='private',route='private')),row)
        for change in (dict(reason='private'),dict(direction='wan'),dict(outcome='confirmed'),
                       dict(hint_mbps=31.),dict(prior_hint_mbps=29.),dict(writable=1),
                       dict(verified_rate_mbps=float('nan')),dict(prior_hint_mbps=True)):
            self.assertIsNone(d.project_event(dict(row,**change)))
        for field in ('hint_mbps','prior_hint_mbps','verified_rate_mbps'):
            invalid=dict(row)
            invalid.pop(field)
            self.assertIsNone(d.project_event(invalid))
        retained=dict(row,outcome='retained',reason='rollback_clean_load_ended',hint_mbps=31.5)
        self.assertEqual(d.project_event(retained),retained)
        confirmed=dict(row,outcome='confirmed',reason='independent_gain',prior_hint_mbps=None,
                       hint_mbps=30.9)
        self.assertEqual(d.project_event(confirmed),confirmed)


    def test_lowered_advice_is_exact_verified_rate_and_does_not_export_provenance(self):
        row=dict(ts=STAMP,event='isolated_learned_decision',direction='down',
            outcome='lowered',reason='rollback_confirmed_step',prior_hint_mbps=186.9,
            hint_mbps=179.3,verified_rate_mbps=179.3,writable=True)
        self.assertEqual(d.project_event(dict(row,identity='private')),row)
        for change in (dict(hint_mbps=181.1),dict(prior_hint_mbps=179.3),
                       dict(prior_hint_mbps=None),dict(reason='independent_gain')):
            self.assertIsNone(d.project_event(dict(row,**change)))

"""Offline passive lab runner coverage and refusal tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_passive_shadow as shadow


def row(n=0):
    return dict(ok=True,closed=False,accepted_headers=2*n,
        freshness=dict(recent_samples=n,latest_age_seconds=.1 if n else None,saturated=False),
        rtt=dict(samples=n,median_ms=15. if n else None),
        recent_rtt=dict(samples=n,median_ms=15. if n else None,p90_ms=15. if n else None))


class PassiveShadowTests(unittest.TestCase):
    def test_coverage_and_cost_distinguish_empty_windows(self):
        now=[0.]
        rows=iter((row(0),row(3),row(1)))
        def collect():
            now[0]+=.02
            return next(rows)
        result=shadow.measure(3,collect,clock=lambda:now[0],cpu_clock=lambda:now[0]/10,
                              sleep=lambda v:now.__setitem__(0,now[0]+v))
        self.assertEqual(result['samples'],3)
        self.assertEqual(result['windows_with_rtt'],2)
        self.assertEqual(result['windows_with_fresh_coverage'],1)
        self.assertEqual(result['accepted_headers'],8)
        self.assertEqual(result['median_collect_wall_ms'],20.)
        self.assertEqual(result['elapsed_seconds'],.56)

    def test_invalid_observation_refuses_partial_report(self):
        for bad in (dict(row(),ok=False),dict(row(),closed=True),
                    dict(row(),accepted_headers=129),dict(row(),rtt=dict(samples=1,median_ms=float('nan')))):
            collect=Mock(side_effect=[row(),bad])
            with self.assertRaises(ValueError):
                shadow.measure(2,collect,sleep=lambda _:None)
            self.assertEqual(collect.call_count,2)

    def test_non_freebsd_refused_before_source_or_capture(self):
        with patch.object(shadow.platform,'system',return_value='Linux'), \
                patch.object(shadow.acceptance,'stopped_lease') as lease, \
                patch.object(shadow,'open_pair') as opened:
            result=shadow.collect(1)
        self.assertFalse(result['ok'])
        self.assertEqual(result['failed_stage'],'platform')
        lease.assert_not_called()
        opened.assert_not_called()

    def test_unverified_stopped_state_does_not_compile(self):
        from contextlib import nullcontext
        with patch.object(shadow.platform,'system',return_value='FreeBSD'), \
                patch.object(shadow.os,'geteuid',return_value=0), \
                patch.object(shadow.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                patch.object(shadow.acceptance,'stopped_observation',return_value=dict(ok=False)), \
                patch.object(shadow.subprocess,'run') as compile:
            result=shadow.collect(1)
        self.assertFalse(result['ok'])
        self.assertEqual(result['failed_stage'],'initial_state')
        compile.assert_not_called()

    def test_reference_is_optional_bounded_and_never_substitutes_missing_passive(self):
        now=[0.]
        rows=iter([row(0)]+[row(3)]*7+[row(0)])
        reference=Mock(side_effect=[(10.,12.,14.),(10.,12.,14.),(None,None,14.)])
        def collect():
            now[0]+=.02
            return next(rows)
        result=shadow.measure(9,collect,reference=reference,clock=lambda:now[0],
            cpu_clock=lambda:now[0]/10,sleep=lambda v:now.__setitem__(0,now[0]+v))
        self.assertEqual(reference.call_count,3)
        self.assertEqual(result['reference_rounds'],3)
        self.assertEqual(result['reference_quorum_rounds'],2)
        self.assertEqual(result['paired_fresh_windows'],1)
        self.assertEqual(result['reference_quorum_without_fresh_pair'],1)
        self.assertEqual(result['reference_echo_requests'],9)
        self.assertEqual(result['median_absolute_reference_difference_ms'],3.)
        self.assertEqual(result['windows_with_rtt'],7)

    def test_malformed_reference_refuses_instead_of_counting_as_loss(self):
        with self.assertRaises(ValueError):
            shadow.measure(1,lambda:row(3),reference=lambda:(float('nan'),2.,3.))

    def test_reference_to_capture_gap_is_not_a_fresh_pair(self):
        now=[0.]
        def collect():
            now[0]+=.6
            return row(3)
        result=shadow.measure(1,collect,reference=lambda:(10.,12.,14.),
            clock=lambda:now[0],cpu_clock=lambda:now[0]/10)
        self.assertEqual(result['paired_fresh_windows'],0)
        self.assertEqual(result['reference_quorum_without_fresh_pair'],1)
        self.assertIsNone(result['median_absolute_reference_difference_ms'])


    def test_recent_comparison_does_not_use_stale_window_median(self):
        sample=row(3)
        sample['rtt']['median_ms']=100.
        result=shadow.measure(1,lambda:sample,reference=lambda:(10.,12.,14.))
        self.assertEqual(result['median_absolute_reference_difference_ms'],88.)
        self.assertEqual(result['median_absolute_recent_reference_difference_ms'],3.)
        self.assertEqual(result['reference_fresh_pair_percent'],100.)
        stale=row()
        stale['rtt']=dict(samples=10,median_ms=100.)
        stale['freshness']['latest_age_seconds']=3.
        result=shadow.measure(1,lambda:stale,reference=lambda:(10.,12.,14.))
        self.assertEqual(result['stale_only_windows'],1)
        self.assertEqual(result['windows_with_recent_rtt'],0)
        self.assertEqual(result['reference_fresh_pair_percent'],0.)
        self.assertIsNone(result['median_absolute_recent_reference_difference_ms'])

    def test_inconsistent_recent_aggregate_is_refused(self):
        for recent in (dict(samples=2,median_ms=10.,p90_ms=12.),
                       dict(samples=3,median_ms=20.,p90_ms=10.),
                       dict(samples=3,median_ms=float('nan'),p90_ms=12.)):
            sample=dict(row(3),recent_rtt=recent)
            with self.assertRaises(ValueError):
                shadow.measure(1,lambda:sample)


    def test_disjoint_recent_changes_are_reported_without_reusing_old_reference(self):
        now=[0.]
        reference=Mock(side_effect=[(10.,10.,10.),(20.,20.,20.),
                                    (30.,30.,30.),(None,None,30.)])
        def collect():
            now[0]+=.01
            return row(3)
        result=shadow.measure(13,collect,reference=reference,clock=lambda:now[0],
            cpu_clock=lambda:now[0]/10,sleep=lambda v:now.__setitem__(0,now[0]+v))
        changes=result['paired_changes']
        self.assertEqual(changes['pairs'],3)
        self.assertEqual(changes['overlapping_pairs'],1)
        self.assertEqual(changes['disjoint_changes'],1)
        self.assertEqual(changes['active_only_rises'],1)
        self.assertEqual(changes['discontinuities'],1)
        self.assertEqual(changes['median_absolute_change_difference_ms'],20.)


    def test_partial_active_quorum_counts_coverage_but_not_trend(self):
        sample=row(3)
        result=shadow.measure(1,lambda:sample,reference=lambda:(10.,None,14.))
        self.assertEqual(result['paired_fresh_windows'],1)
        self.assertEqual(result['paired_changes']['pairs'],0)
        self.assertEqual(result['paired_changes']['discontinuities'],1)


    def test_slow_reference_or_combined_span_does_not_count_as_comparable_pair(self):
        for ref_duration,cap_duration,reason in ((.7,.01,'reference_too_slow'),
                                                (.4,.2,'capture_too_late'),
                                                (.01,.6,'capture_too_late')):
            now=[0.]
            def reference():
                now[0]+=ref_duration
                return (10.,12.,14.)
            def collect():
                now[0]+=cap_duration
                return row(3)
            result=shadow.measure(1,collect,reference=reference,
                clock=lambda:now[0],cpu_clock=lambda:now[0]/10)
            self.assertEqual(result['paired_fresh_windows'],0)
            self.assertEqual(result['reference_quorum_without_fresh_pair'],1)
            self.assertEqual(result['reference_exclusions'][reason],1)
            self.assertEqual(sum(result['reference_exclusions'].values()),1)

    def test_exclusion_counts_distinguish_missing_quorum_and_freshness(self):
        now=[0.]
        result=shadow.measure(5,lambda:row(),reference=Mock(side_effect=[
            (None,None,14.),(10.,12.,14.)]),clock=lambda:now[0],
            cpu_clock=lambda:0.,sleep=lambda v:now.__setitem__(0,now[0]+v))
        self.assertEqual(result['reference_exclusions'],dict(no_quorum=1,
            insufficient_freshness=1,reference_too_slow=0,capture_too_late=0))


    def test_coverage_breakdown_and_fresh_p90_exclude_sparse_or_stale_data(self):
        stale=row()
        stale['rtt']=dict(samples=10,median_ms=100.)
        stale['freshness']['latest_age_seconds']=3.
        aged=row(4)
        aged['freshness']['latest_age_seconds']=1.5
        fresh=row(3)
        fresh['recent_rtt']['p90_ms']=25.
        now=[0.]
        samples=iter([row(),stale,row(1),aged,fresh])
        result=shadow.measure(5,lambda:next(samples),clock=lambda:now[0],
            cpu_clock=lambda:0.,sleep=lambda v:now.__setitem__(0,now[0]+v))
        self.assertEqual(result['coverage_breakdown'],
            dict(empty=1,stale_only=1,sparse=1,aged=1,fresh=1))
        self.assertEqual(result['fresh_rtt_summary'],
            dict(median_of_medians_ms=15.,median_of_p90_ms=25.,median_p90_spread_ms=10.))
        self.assertEqual(result['fresh_coverage_percent'],20.)
        empty=shadow.measure(1,row)
        self.assertEqual(empty['fresh_rtt_summary'],
            dict(median_of_medians_ms=None,median_of_p90_ms=None,median_p90_spread_ms=None))


    def test_period_comparison_keeps_nominal_reference_cadence_and_measures_cost(self):
        for period,stride in ((250,4),(500,2)):
            now=[0.]
            reference=Mock(return_value=(10.,12.,14.))
            def collect():
                now[0]+=.02
                return row()
            result=shadow.measure(9,collect,reference=reference,period_ms=period,
                clock=lambda:now[0],cpu_clock=lambda:now[0]/10,
                sleep=lambda v:now.__setitem__(0,now[0]+v))
            self.assertEqual(reference.call_count,(9+stride-1)//stride)
            self.assertEqual(result['cadence'],dict(period_ms=period,reference_stride=stride,
                empty_header_windows=9,cycles_over_period=0,
                median_start_gap_ms=period+20.,max_start_gap_ms=period+20.,
                cpu_percent_of_one_core=10.))
        for invalid in (True,0,1000,250.,'500'):
            collect=Mock()
            with self.assertRaises(ValueError):
                shadow.measure(1,collect,period_ms=invalid)
            collect.assert_not_called()

    def test_slow_cycles_are_counted_without_catchup_burst(self):
        now=[0.]
        sleeps=[]
        def collect():
            now[0]+=.3
            return row(3)
        def sleep(v):
            sleeps.append(v)
            now[0]+=v
        result=shadow.measure(3,collect,clock=lambda:now[0],cpu_clock=lambda:0.,sleep=sleep)
        self.assertEqual(sleeps,[.25,.25])
        self.assertEqual(result['cadence']['cycles_over_period'],3)
        self.assertEqual(result['cadence']['max_start_gap_ms'],550.)
        self.assertEqual(result['cadence']['empty_header_windows'],0)


    def test_native_scope_guard_brackets_first_count_time_and_final(self):
        from passive_scope_shadow import ScopeGuard
        now=[0.]
        native=Mock(return_value=(7,('address',),('route',)))
        cli=Mock(return_value=native.return_value)
        scope=ScopeGuard(native,cli,clock=lambda:now[0])
        for _ in range(11):
            scope()
        self.assertEqual((scope.checks,scope.parity_checks,cli.call_count),(11,2,4))
        now[0]=2.
        scope()
        self.assertEqual(scope.parity_checks,3)
        scope(force=True)
        self.assertEqual((scope.checks,scope.parity_checks,cli.call_count),(13,4,8))

    def test_native_scope_fault_is_terminal_and_never_retries(self):
        from passive_scope_shadow import ScopeGuard
        for failure in ('native','cli','clock','deadline','first'):
            now=[0.]
            native=Mock(return_value=(7,('address',),('route',)))
            cli=Mock(return_value=native.return_value)
            scope=ScopeGuard(native,cli,clock=lambda:now[0])
            if failure=='first':
                cli.return_value=(8,(),())
            else:
                scope()
                if failure=='native':
                    native.return_value=(8,(),())
                elif failure=='cli':
                    now[0]=2.
                    cli.return_value=(8,(),())
                elif failure=='clock':
                    now[0]=-1.
                elif failure=='deadline':
                    now[0]=1.9
                    def slow():
                        now[0]=2.
                        return scope.pinned
                    native.side_effect=slow
            with self.assertRaises(ValueError):
                scope()
            self.assertTrue(scope.closed)
            self.assertEqual(scope.failure,{'native':'scope_changed','cli':'scope_parity',
                'clock':'scope_clock','deadline':'scope_deadline','first':'scope_parity'}[failure])
            calls=(native.call_count,cli.call_count)
            with self.assertRaises(ValueError):
                scope(force=True)
            self.assertEqual((native.call_count,cli.call_count),calls)

    def test_native_scope_requires_explicit_sandbox_before_target_access(self):
        with patch.object(shadow.acceptance,'stopped_lease') as lease:
            for invalid in (1,'yes',None):
                with self.assertRaises(ValueError):
                    shadow.collect(1,native_scope_guard=invalid)
            with self.assertRaises(ValueError):
                shadow.collect(1,native_scope_guard=True)
            lease.assert_not_called()


    def test_event_mode_requires_sandbox_and_disables_active_reference(self):
        with patch.object(shadow.acceptance,'stopped_lease') as lease:
            for options in (dict(event_driven=True),
                            dict(event_driven=True,sandbox_user='nobody',compare_active=True),
                            dict(event_driven=1,sandbox_user='nobody')):
                with self.assertRaises(ValueError):
                    shadow.collect(1,**options)
            lease.assert_not_called()


    def test_scope_fingerprint_matches_broker_route_identity_without_duplicate_commands(self):
        from passive_scope_shadow import cli_scope_fingerprint
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        output='pppoe0: flags=8051\n\tinet 192.0.2.1 --> 192.0.2.2 netmask 0xffffffff\n'
        values=(('pppoe0','192.0.2.2'),)*3
        with patch.object(shadow.sqm,'IFACE','pppoe0'), \
                patch.object(shadow.sqm,'TARGETS',names), \
                patch.object(shadow.sqm,'wan_interface_observation',return_value=output), \
                patch.object(shadow.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2\n') as run:
            expected=shadow.sqm.route_identity()
            self.assertEqual(run.call_count,3)
        self.assertEqual(cli_scope_fingerprint('pppoe0',names,output,values),expected)
        self.assertNotEqual(cli_scope_fingerprint('pppoe0',names,output.replace('192.0.2.1','192.0.2.3'),values),expected)
        with self.assertRaises(ValueError):
            cli_scope_fingerprint('pppoe0',names,output,(('other','192.0.2.2'),)*3)

    def test_scope_guard_rejects_slow_initial_bracket(self):
        from passive_scope_shadow import ScopeGuard
        scope=ScopeGuard(lambda:(7,(),()),lambda:(7,(),()),clock=Mock(side_effect=[0.,2.]))
        with self.assertRaises(ValueError):
            scope()
        self.assertTrue(scope.closed)
        self.assertEqual(scope.parity_checks,0)

    def test_scope_guard_forced_and_timed_brackets_renew_count_budget(self):
        from passive_scope_shadow import ScopeGuard
        now=[0.]
        native=Mock(return_value=(7,('address',),('route',)))
        cli=Mock(return_value=native.return_value)
        scope=ScopeGuard(native,cli,clock=lambda:now[0])
        brackets=[]
        for i in range(24):
            now[0]=0. if i<8 else 2.
            before=scope.parity_checks
            scope(force=i==6)
            if scope.parity_checks!=before:
                brackets.append(i)
            self.assertLess(i-brackets[-1],10)
        self.assertEqual(brackets,[0,6,8,18])
        self.assertEqual((scope.checks,scope.parity_checks,cli.call_count),(24,4,8))
        self.assertEqual(native.call_count,24)

    def test_scope_guard_leading_mismatch_stops_before_unnecessary_reads(self):
        from passive_scope_shadow import ScopeGuard
        for established in (False,True):
            native=Mock(return_value=(7,('address',),('route',)))
            cli=Mock(return_value=native.return_value)
            scope=ScopeGuard(native,cli,clock=lambda:0.)
            if established:
                scope()
            cli.return_value=(8,(),())
            before=(native.call_count,cli.call_count,scope.checks,scope.parity_checks)
            with self.assertRaises(ValueError):
                scope(force=True)
            self.assertEqual(scope.failure,'scope_parity')
            self.assertTrue(scope.closed)
            self.assertEqual(native.call_count,before[0]+int(not established))
            self.assertEqual(cli.call_count,before[1]+1)
            self.assertEqual((scope.checks,scope.parity_checks),before[2:])
            with self.assertRaises(ValueError):
                scope()
            self.assertEqual(cli.call_count,before[1]+1)

    def test_shared_cli_scope_reuses_single_interface_observation(self):
        from passive_scope_shadow import cli_scope_fingerprint
        from ipaddress import IPv4Address
        from unittest.mock import call
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        output='pppoe0: flags=8051\n\tinet 192.0.2.1 --> 192.0.2.2 netmask 0xffffffff\n'
        route=cli_scope_fingerprint('pppoe0',names,output,(('pppoe0','192.0.2.2'),)*3)
        local=IPv4Address('192.0.2.1').packed
        with patch.object(shadow.sqm,'IFACE','pppoe0'), \
                patch.object(shadow.sqm,'TARGETS',names), \
                patch.object(shadow.sqm,'wan_interface_observation',return_value=output) as observe, \
                patch.object(shadow.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2\n') as run:
            shadow.check_cli_scope('pppoe0',names,route,local)
            observe.assert_called_once_with()
            self.assertEqual(run.call_args_list,[call('/sbin/route','-n','get','-inet',host)
                                                  for host in names])
            observe.reset_mock()
            run.reset_mock()
            observe.return_value=output.replace('192.0.2.1','192.0.2.3')
            with self.assertRaises(ValueError):
                shadow.check_cli_scope('pppoe0',names,route,local)
            observe.assert_called_once_with()
            run.assert_not_called()

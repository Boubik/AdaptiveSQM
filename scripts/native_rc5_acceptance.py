#!/usr/bin/env python3
"""Consolidated non-deployment checks for the privilege separation candidate.

Existing service stays in its explicitly selected running or stopped state. Disposable native fixtures may create temporary
files, locks and alternate account databases, but never alter live accounts,
shaper settings or service configuration. This is not production acceptance.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import native_integrity
import native_observation_suite as shadows

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import management as mg
import native_backend
TESTS=('test_upgrade.py','test_isolated_bundle.py','test_isolated_telemetry.py',
       'test_isolated_publication.py','test_isolated_supervisor.py','test_isolated_stop.py',
       'test_supervised_runtime.py','test_session_lifecycle.py',
       'test_identity_system.py','test_identity_ownership_audit.py',
       'test_binding_migration.py','test_migration_coordinator.py',
       'test_worker_rotation.py','test_pinned_measurements.py',
       'test_rc5_counter_fault_diagnostics.py',
       'test_regulation_cycle.py','test_native_backend.py','test_broker_ipc.py',
       'test_controller_channel.py',
       'test_runtime_activation.py','test_native_rc5_acceptance.py',
       'test_recovery_health.py','test_native_recovery_review.py','test_reload_coordination.py',
       'test_native_config_change_review.py','test_setup.py',
       'test_controller.py','test_worker_runtime.py','test_measurement_sources.py','test_native_isolation.py','test_history.py','test_diagnostics.py','test_management.py','test_native_trial_report.py',
       'test_native_api_shadow.py','test_virtual_soak.py','test_virtual_capacity.py','test_wan_epoch_rebind.py','test_boot_recovery.py','test_rc_shutdown_lifecycle.py')


DEVELOPMENT_TESTS=('test_lean_measurements.py','test_virtual_restart_learning.py',
    'test_virtual_worker_budget.py','test_publication_probe_window.py','test_congestion_parity.py',
    'test_native_observation_suite.py','test_native_echo.py','test_native_echo_shadow.py',
    'test_native_passive_bpf.py','test_native_passive_reader.py','test_native_passive_shadow.py',
    'test_passive_stream_merge.py','test_passive_capture_batch.py','test_passive_bpf_filter.py',
    'test_passive_ipv4.py','test_passive_rtt.py','test_hybrid_probe_shadow.py','test_overview.py',
    'test_security_contract.py','test_broker_policy.py','test_broker_journal.py',
    'test_native_measurement_profiles.py','test_native_library.py','test_passive_sandbox.py','test_native_counter_shadow.py')


def commands(user,live,require_boot_recovery=False,development=False):
    py=(sys.executable,'-B')
    for pattern in TESTS+(DEVELOPMENT_TESTS if development else ()):
        yield pattern,py+('-m','unittest','discover','-s','tests','-p',pattern),False,90
    yield 'installation_plan',('/bin/sh','install.sh','--check'),False,90
    if require_boot_recovery:
        yield 'boot_recovery_capability',py+('scripts/native_boot_capability.py',),True,15
    for name in ('native_isolation','native_controller_channel','native_regulation_cycle',
                 'native_session_lifecycle','native_worker_rotation'):
        yield name,py+('scripts/'+name+'.py','--fixture-user',user),True,90
    yield 'alternate_account_database',py+('scripts/native_service_identity.py',),True,90
    yield 'migration_review',py+('scripts/native_migration_preflight.py',),True,90
    yield 'measurement_profile',py+('scripts/native_trusted_measurements.py',)+(
        () if live else ('--projection-only',)),True,90
    if live:
        yield 'measurement_profile_compact',py+('scripts/native_trusted_measurements.py','--compact-poll'),True,90
    if development:
        yield 'measurement_profile_lean',py+('scripts/native_trusted_measurements.py','--lean-poll'),True,90


def run_one(argv,report_json,timeout):
    started=time.monotonic()
    try:
        p=subprocess.run(argv,cwd=ROOT,capture_output=True,timeout=timeout,
            env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C',
                 'PYTHONDONTWRITEBYTECODE':'1'},close_fds=True)
        result=dict(ok=p.returncode==0,exit_code=p.returncode)
        if tuple(argv[1:5])==('-B','-m','unittest','discover'):
            # unittest discovery exits zero for an unmatched file pattern.
            # Require exactly one nonempty execution summary; never export
            # test names, arbitrary stdout/stderr or local paths.
            summaries=re.findall(rb'(?m)^Ran ([0-9]{1,6}) tests? in [0-9]+(?:\.[0-9]+)?s\r?
            if len(p.stdout)>65536:
                raise ValueError('Fixture report oversized')
            row=json.loads(p.stdout,object_pairs_hook=shadows.unique,
                           parse_constant=shadows.invalid_constant)
            # Also reject overflowing JSON floats, which parse_constant
            # does not see. Keep malformed reports from breaking the final
            # aggregate or being interpreted as successful checks.
            json.dumps(row,allow_nan=False)
            if (type(row) is not dict or type(row.get('schema')) is not int or
                    row['schema']!=1 or row.get('ok') is not True or
                    any(key in row and row[key] is not False
                        for key in ('production_authorization','native_backend_active'))):
                result['ok']=False
            if type(row) is dict:
                # All fixture outputs are already sanitized by the source
                # scripts. Expose only migration summary and performance data.
                # Preserve Boolean case results from fixed fixture reports,
                # never their free-form diagnostic messages or state hashes.
                cases=row.get('cases')
                if (type(cases) is dict and len(cases)<=64 and
                        all(type(k) is str and re.fullmatch(r'[a-z0-9_]{1,80}',k) and
                            type(v) is dict and type(v.get('match')) is bool
                            for k,v in cases.items())):
                    result['cases']={k:v['match'] for k,v in cases.items()}
                for key in ('binding','identity','blockers','candidate_uid','candidate_gid',
                            'ownership_audit','projection_benchmark','identity_benchmark',
                            'identity_observation_benchmark','observations','traffic_mean_mbps','traffic_peak_mbps',
                            'idle_cadence_shadow',
                            'collection_timing','measurement_cpu_ms','measurement_commands',
                            'measurement_mode','measurement_combined_cpu_ms','measurement_elapsed_seconds',
                            'samples','baseline_ready_samples','probe_quality_samples',
                            'failed_stage','error','boot_id_supported','boot_id_stable'):
                    if key in row:
                        result[key]=row[key]
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        result=dict(ok=False,error='fixture_refused_or_incomplete')
    result['elapsed_seconds']=round(time.monotonic()-started,3)
    return result


def health():
    return run_one(('/usr/sbin/service','adaptive_sqm','onehealth'),False,30)


@contextmanager
def stopped_lease():
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as verify:
        yield verify


def stopped_observation(lease):
    """Caller holds the stopped-service lifecycle lease."""
    state=native_backend.STATE
    lease()
    mg.stopped_clean(state)
    sqm.require_setup_finalized(state)
    if os.path.lexists(state/'broker-pending.json'):
        raise ValueError('Pending broker transaction')
    rc=mg.read_rc()
    if mg.diagnostic_rc_options(rc):
        raise ValueError('Custom rc settings')
    values=mg.service_settings(rc)
    sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
    token=sqm.configure_binding(state)
    selected=sqm.binding_rules(sqm.BINDING) if sqm.BINDING else None
    data=sqm.config_bytes()
    live=sqm.collect_inventory(values['interface'],selected)
    if not live.get('ready'):
        raise ValueError('Unverified shaper')
    sqm.IFACE=live['interface']
    route=sqm.route_identity()
    evidence=sqm.reload_evidence(data,live,sqm.BINDING,route)
    snapshot=sqm.snapshot()
    if ([sqm.creation_rate(v) for v in snapshot[1]]!=
            [sqm.creation_rate(v) for v in evidence['rates_mbps']] or
            sqm.config_bytes()!=data or mg.read_rc()!=rc or
            sqm.route_identity()!=route or
            sqm.binding_token(sqm.load_binding(state/'binding.json'))!=token):
        raise ValueError('Stopped evidence changed')
    lease()
    mg.stopped_clean(state)
    # Only a fingerprint leaves this helper; no rules or addresses.
    fingerprint=native_integrity.digest(json.dumps(
        [evidence,snapshot,mg.revision(rc)],sort_keys=True,
        separators=(',',':'),allow_nan=False).encode())
    return dict(ok=True,fingerprint=fingerprint,
                limit_mbps=evidence['rates_mbps'])


def stopped_state():
    """Short stopped observation for fixtures that acquire their own locks."""
    try:
        with stopped_lease() as lease:
            return stopped_observation(lease)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        return dict(ok=False,error='stopped_state_not_verified')


def source_check(expected,*,root=ROOT,run=subprocess.run):
    """Operational checkout pin; not a substitute for trusted source review.

    Fixed Git command, no index refresh, remote access, checkout or hooks.
    Do not publish status lines, local paths or Git errors.
    """
    if type(expected) is not str or not re.fullmatch(r'[a-f0-9]{40}',expected):
        raise ValueError('Invalid expected source commit')
    root=Path(root).resolve()
    argv=('/usr/local/bin/git','--no-optional-locks','-c','core.fsmonitor=false',
          '-c','core.untrackedCache=false','-c','core.hooksPath=/dev/null')
    env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C',
         'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_OPTIONAL_LOCKS':'0'}
    def query(*args):
        p=run(argv+args,cwd=root,env=env,stdin=subprocess.DEVNULL,
              capture_output=True,timeout=10,check=True,close_fds=True)
        if len(p.stdout)>65536:
            raise ValueError('Oversized Git response')
        return p.stdout
    if (query('rev-parse','--show-toplevel').rstrip(b'\n')!=os.fsencode(root) or
            query('rev-parse','--verify','HEAD').strip()!=expected.encode('ascii') or
            query('status','--porcelain=v1','--untracked-files=all','--ignore-submodules=none') or
            (root/'RELEASE_VERSION').read_bytes()!= (sqm.VERSION+'\n').encode('ascii')):
        raise ValueError('Candidate checkout differs from reviewed source')
    # This is an administrative guard. Git's ignore rules and index are
    # not a hostile-checkout sandbox; use an independently trusted clone.
    return dict(ok=True,source_commit=expected,source_version=sqm.VERSION)


def collect(user,live=False,stopped=False,require_boot_recovery=False,*,development=False,
            candidate_only=False,expected_source=None):
    if (type(development) is not bool or type(candidate_only) is not bool or
            (candidate_only and not development) or
            (development and not (live and stopped and require_boot_recovery))):
        raise ValueError('Extended suite requires stopped service, live measurements and boot capability')
    result=dict(schema=1,ok=False,production_authorization=False,
                live_measurements=live,require_boot_recovery=require_boot_recovery,service_mode='stopped' if stopped else 'running',checks={})
    if expected_source is not None:
        try:
            result['checks']['source_before']=source_check(expected_source)
        except (OSError,ValueError,subprocess.SubprocessError):
            result['checks']['source_before']=dict(ok=False,error='candidate_source_not_verified')
            return result
    try:
        before=native_integrity.collect()
    except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
        result['error']='initial_integrity_capture_failed'
        return result
    check=stopped_state if stopped else health
    prefix='stopped' if stopped else 'health'
    initial=check()
    def public(row):
        return {k:v for k,v in row.items() if k!='fingerprint'}
    result['checks'][prefix+'_before']=public(initial)
    if not initial['ok']:
        return result
    plan=list(commands(user,live,require_boot_recovery,development))
    if development:
        result['development_suite']=not candidate_only
        result['candidate_suite']=candidate_only
        result['native_shadows']=dict(ok=False,stages=[],not_run=True,
                                     intentionally_omitted=candidate_only)
    def shadow_guard():
        try:
            return check()==initial and not any(native_integrity.compare(
                before,native_integrity.collect()).values())
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            return False
    try:
        for name,argv,report_json,timeout in plan:
            if stopped and check()!=initial:
                result['checks']['stopped_drift']=dict(ok=False,error='stopped_state_changed')
                break
            result['checks'][name]=run_one(argv,report_json,timeout)
            if not result['checks'][name]['ok']:
                break
        else:
            if development and not candidate_only:
                result['native_shadows']=shadows.run(include_latency=True,
                    guard=shadow_guard,continue_on_failure=True,sandbox_user=user,include_profiles=True)
    finally:
        final=check()
        result['checks'][prefix+'_after']=public(final)
        if stopped and final!=initial:
            result['checks'][prefix+'_after']['ok']=False
            result['checks'][prefix+'_after']['error']='stopped_state_changed'
        if expected_source is not None:
            try:
                result['checks']['source_after']=source_check(expected_source)
            except (OSError,ValueError,subprocess.SubprocessError):
                result['checks']['source_after']=dict(ok=False,error='candidate_source_changed')
        try:
            delta=native_integrity.compare(before,native_integrity.collect())
            result['integrity']=dict(unchanged=not any(delta.values()),**delta)
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            result['integrity']=dict(unchanged=False,error='final_capture_failed')
    planned=[name for name,_,_,_ in plan]
    core_ok=(all(name in result['checks'] and result['checks'][name]['ok'] is True
                 for name in planned) and
             all(row['ok'] is True for row in result['checks'].values()) and
             result['integrity']['unchanged'] is True)
    result['ok']=bool(core_ok and
                      (not development or candidate_only or result['native_shadows']['ok'] is True))
    if development:
        native_planned=[name for name,_,_ in shadows.STAGES+shadows.LATENCY_STAGES+shadows.PROFILE_STAGES]
        native_results={r['stage']:r for r in result['native_shadows']['stages']}
        def counts(names,rows):
            return dict(planned=len(names),passed=sum(rows[n]['ok'] is True for n in names if n in rows),
                        failed=sum(rows[n]['ok'] is not True for n in names if n in rows),
                        not_run=sum(n not in rows for n in names))
        result['summary']=dict(core=counts(planned,result['checks']),
                               experimental=counts(native_planned,native_results))
        result['core_ok']=core_ok
        result['experimental_ok']=None if candidate_only or result['native_shadows'].get('not_run') else (
            result['native_shadows']['ok'] is True and
            result['summary']['experimental']['passed']==len(native_planned))
        if not candidate_only:
            result['ok']=bool(core_ok and result['experimental_ok'] is True)
    result['note']='Non-deployment checks only; migration blockers remain advisory. External configuration changes may invalidate comparison. No real isolated IPFW write, installation, account creation or soak test.'
    return result


def isolation_projection(check):
    """Keep permission observations separate from proven sandbox checks."""
    if type(check) is not dict:
        return None
    fields=('config_xml_read_access','configd_socket_write_access','installed_code_write_access')
    observations=check.get('observations')
    if (type(observations) is not dict or set(observations)!=set(fields) or
            any(type(observations[k]) is not bool for k in fields)):
        observations=None
    return dict(ok=check.get('ok') is True,pre_capsicum_permissions=observations,
        note='Fixture-account access observations before Capsicum; not proof of live worker access or complete isolation.')


def compact_report(row):
    """Presentation only: preserve verdicts, failed checks and useful measurements."""
    keys=('schema','ok','core_ok','experimental_ok','production_authorization',
          'service_mode','development_suite','candidate_suite','summary','integrity','error')
    result={k:row[k] for k in keys if k in row}
    checks=row.get('checks',{})
    result['failed_checks']={name:value for name,value in checks.items()
                             if value.get('ok') is not True}
    result['check_counts']=dict(passed=sum(v.get('ok') is True for v in checks.values()),
                                failed=sum(v.get('ok') is not True for v in checks.values()))
    modules=[value for name,value in checks.items()
             if name in TESTS+DEVELOPMENT_TESTS and type(value.get('tests_run')) is int]
    if modules:
        result['unittest_counts']=dict(modules_reported=len(modules),
            tests_run=sum(v['tests_run'] for v in modules),
            tests_skipped=sum(v.get('tests_skipped',0) for v in modules))
    for name in ('source_before','source_after','stopped_before','stopped_after'):
        if name in checks:
            result[name]=checks[name]
    if 'native_isolation' in checks:
        result['isolation']=isolation_projection(checks['native_isolation'])
    result['measurements']={}
    for name in ('measurement_profile','measurement_profile_compact','measurement_profile_lean'):
        if name in checks:
            fields=('ok','samples','measurement_mode','measurement_combined_cpu_ms',
                    'measurement_elapsed_seconds','measurement_commands','observations',
                    'traffic_mean_mbps','traffic_peak_mbps','collection_timing')
            result['measurements'][name]={k:checks[name][k] for k in fields if k in checks[name]}
    if 'native_shadows' in row:
        result['experimental_stages']=[
            {k:v for k,v in stage.items() if k in
             ('stage','ok','error','failed_stage','failure_code','native','cli','native_batch',
              'cli_batch','full_cli_snapshot','timing','sandboxed','datalink','windows_with_recent_rtt',
              'stale_only_windows','fresh_coverage_percent','coverage_breakdown','fresh_rtt_summary','reference_fresh_pair_percent',
              'median_absolute_recent_reference_difference_ms','paired_changes','collector_profile',
              'samples','native_replies','cli_replies','native_quorum_samples','cli_quorum_samples',
              'matching_quorum_samples','quorum_comparison','pair_timing','paired_replies','median_absolute_rtt_difference_ms',
              'max_absolute_rtt_difference_ms','target_comparison','idle_cadence','accepted_headers',
              'windows_with_rtt','windows_with_fresh_coverage','reference_rounds',
              'reference_quorum_rounds','paired_fresh_windows','reference_quorum_without_fresh_pair',
              'median_absolute_reference_difference_ms','cpu_seconds','median_collect_wall_ms',
              'max_collect_wall_ms','cadence','collection_commands','collection_guard_calls','reference_exclusions','counter_failure','probe_failure','measurement_failure')}
            for stage in row['native_shadows'].get('stages',[])]
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    parser.add_argument('--live-measurements',action='store_true')
    parser.add_argument('--stopped-service',action='store_true',
                        help='require stopped clean service and unchanged configured shaper')
    parser.add_argument('--require-boot-recovery',action='store_true',
                        help='require stable native kernel boot ID support')
    suites=parser.add_mutually_exclusive_group()
    suites.add_argument('--development-suite',action='store_true',
                        help='full stopped acceptance plus experimental observation suite; extra probes')
    suites.add_argument('--candidate-suite',action='store_true',
                        help='same core and offline regressions, omit non-installed native research backends')
    parser.add_argument('--expect-source-commit',help='require exact reviewed clean Git checkout before and after checks')
    parser.add_argument('--compact',action='store_true',help='short report with unchanged acceptance verdict and exit code')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD')
    extended=args.development_suite or args.candidate_suite
    if extended and not args.stopped_service:
        parser.error('Extended suite requires explicit --stopped-service')
    row=collect(args.fixture_user,args.live_measurements or extended,
                args.stopped_service,args.require_boot_recovery or extended,
                development=extended,candidate_only=args.candidate_suite,
                expected_source=args.expect_source_commit)
    print(json.dumps(compact_report(row) if args.compact else row,sort_keys=True,
                     indent=None if args.compact else 2,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())
,p.stderr)
            count=int(summaries[0]) if len(summaries)==1 else 0
            result['tests_run']=count
            if count==0:
                result.update(ok=False,error='unittest_empty_or_unverified')
            elif p.returncode==0:
                outcomes=re.findall(rb'(?m)^OK(?: \(([^\r\n]*)\))?\r?
            if len(p.stdout)>65536:
                raise ValueError('Fixture report oversized')
            row=json.loads(p.stdout,object_pairs_hook=shadows.unique,
                           parse_constant=shadows.invalid_constant)
            # Also reject overflowing JSON floats, which parse_constant
            # does not see. Keep malformed reports from breaking the final
            # aggregate or being interpreted as successful checks.
            json.dumps(row,allow_nan=False)
            if (type(row) is not dict or type(row.get('schema')) is not int or
                    row['schema']!=1 or row.get('ok') is not True or
                    any(key in row and row[key] is not False
                        for key in ('production_authorization','native_backend_active'))):
                result['ok']=False
            if type(row) is dict:
                # All fixture outputs are already sanitized by the source
                # scripts. Expose only migration summary and performance data.
                # Preserve Boolean case results from fixed fixture reports,
                # never their free-form diagnostic messages or state hashes.
                cases=row.get('cases')
                if (type(cases) is dict and len(cases)<=64 and
                        all(type(k) is str and re.fullmatch(r'[a-z0-9_]{1,80}',k) and
                            type(v) is dict and type(v.get('match')) is bool
                            for k,v in cases.items())):
                    result['cases']={k:v['match'] for k,v in cases.items()}
                for key in ('binding','identity','blockers','candidate_uid','candidate_gid',
                            'ownership_audit','projection_benchmark','identity_benchmark',
                            'identity_observation_benchmark','observations','traffic_mean_mbps','traffic_peak_mbps',
                            'idle_cadence_shadow',
                            'collection_timing','measurement_cpu_ms','measurement_commands',
                            'measurement_mode','measurement_combined_cpu_ms','measurement_elapsed_seconds',
                            'samples','baseline_ready_samples','probe_quality_samples',
                            'failed_stage','error','boot_id_supported','boot_id_stable'):
                    if key in row:
                        result[key]=row[key]
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        result=dict(ok=False,error='fixture_refused_or_incomplete')
    result['elapsed_seconds']=round(time.monotonic()-started,3)
    return result


def health():
    return run_one(('/usr/sbin/service','adaptive_sqm','onehealth'),False,30)


@contextmanager
def stopped_lease():
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as verify:
        yield verify


def stopped_observation(lease):
    """Caller holds the stopped-service lifecycle lease."""
    state=native_backend.STATE
    lease()
    mg.stopped_clean(state)
    sqm.require_setup_finalized(state)
    if os.path.lexists(state/'broker-pending.json'):
        raise ValueError('Pending broker transaction')
    rc=mg.read_rc()
    if mg.diagnostic_rc_options(rc):
        raise ValueError('Custom rc settings')
    values=mg.service_settings(rc)
    sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
    token=sqm.configure_binding(state)
    selected=sqm.binding_rules(sqm.BINDING) if sqm.BINDING else None
    data=sqm.config_bytes()
    live=sqm.collect_inventory(values['interface'],selected)
    if not live.get('ready'):
        raise ValueError('Unverified shaper')
    sqm.IFACE=live['interface']
    route=sqm.route_identity()
    evidence=sqm.reload_evidence(data,live,sqm.BINDING,route)
    snapshot=sqm.snapshot()
    if ([sqm.creation_rate(v) for v in snapshot[1]]!=
            [sqm.creation_rate(v) for v in evidence['rates_mbps']] or
            sqm.config_bytes()!=data or mg.read_rc()!=rc or
            sqm.route_identity()!=route or
            sqm.binding_token(sqm.load_binding(state/'binding.json'))!=token):
        raise ValueError('Stopped evidence changed')
    lease()
    mg.stopped_clean(state)
    # Only a fingerprint leaves this helper; no rules or addresses.
    fingerprint=native_integrity.digest(json.dumps(
        [evidence,snapshot,mg.revision(rc)],sort_keys=True,
        separators=(',',':'),allow_nan=False).encode())
    return dict(ok=True,fingerprint=fingerprint,
                limit_mbps=evidence['rates_mbps'])


def stopped_state():
    """Short stopped observation for fixtures that acquire their own locks."""
    try:
        with stopped_lease() as lease:
            return stopped_observation(lease)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        return dict(ok=False,error='stopped_state_not_verified')


def source_check(expected,*,root=ROOT,run=subprocess.run):
    """Operational checkout pin; not a substitute for trusted source review.

    Fixed Git command, no index refresh, remote access, checkout or hooks.
    Do not publish status lines, local paths or Git errors.
    """
    if type(expected) is not str or not re.fullmatch(r'[a-f0-9]{40}',expected):
        raise ValueError('Invalid expected source commit')
    root=Path(root).resolve()
    argv=('/usr/local/bin/git','--no-optional-locks','-c','core.fsmonitor=false',
          '-c','core.untrackedCache=false','-c','core.hooksPath=/dev/null')
    env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C',
         'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_OPTIONAL_LOCKS':'0'}
    def query(*args):
        p=run(argv+args,cwd=root,env=env,stdin=subprocess.DEVNULL,
              capture_output=True,timeout=10,check=True,close_fds=True)
        if len(p.stdout)>65536:
            raise ValueError('Oversized Git response')
        return p.stdout
    if (query('rev-parse','--show-toplevel').rstrip(b'\n')!=os.fsencode(root) or
            query('rev-parse','--verify','HEAD').strip()!=expected.encode('ascii') or
            query('status','--porcelain=v1','--untracked-files=all','--ignore-submodules=none') or
            (root/'RELEASE_VERSION').read_bytes()!= (sqm.VERSION+'\n').encode('ascii')):
        raise ValueError('Candidate checkout differs from reviewed source')
    # This is an administrative guard. Git's ignore rules and index are
    # not a hostile-checkout sandbox; use an independently trusted clone.
    return dict(ok=True,source_commit=expected,source_version=sqm.VERSION)


def collect(user,live=False,stopped=False,require_boot_recovery=False,*,development=False,
            candidate_only=False,expected_source=None):
    if (type(development) is not bool or type(candidate_only) is not bool or
            (candidate_only and not development) or
            (development and not (live and stopped and require_boot_recovery))):
        raise ValueError('Extended suite requires stopped service, live measurements and boot capability')
    result=dict(schema=1,ok=False,production_authorization=False,
                live_measurements=live,require_boot_recovery=require_boot_recovery,service_mode='stopped' if stopped else 'running',checks={})
    if expected_source is not None:
        try:
            result['checks']['source_before']=source_check(expected_source)
        except (OSError,ValueError,subprocess.SubprocessError):
            result['checks']['source_before']=dict(ok=False,error='candidate_source_not_verified')
            return result
    try:
        before=native_integrity.collect()
    except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
        result['error']='initial_integrity_capture_failed'
        return result
    check=stopped_state if stopped else health
    prefix='stopped' if stopped else 'health'
    initial=check()
    def public(row):
        return {k:v for k,v in row.items() if k!='fingerprint'}
    result['checks'][prefix+'_before']=public(initial)
    if not initial['ok']:
        return result
    plan=list(commands(user,live,require_boot_recovery,development))
    if development:
        result['development_suite']=not candidate_only
        result['candidate_suite']=candidate_only
        result['native_shadows']=dict(ok=False,stages=[],not_run=True,
                                     intentionally_omitted=candidate_only)
    def shadow_guard():
        try:
            return check()==initial and not any(native_integrity.compare(
                before,native_integrity.collect()).values())
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            return False
    try:
        for name,argv,report_json,timeout in plan:
            if stopped and check()!=initial:
                result['checks']['stopped_drift']=dict(ok=False,error='stopped_state_changed')
                break
            result['checks'][name]=run_one(argv,report_json,timeout)
            if not result['checks'][name]['ok']:
                break
        else:
            if development and not candidate_only:
                result['native_shadows']=shadows.run(include_latency=True,
                    guard=shadow_guard,continue_on_failure=True,sandbox_user=user,include_profiles=True)
    finally:
        final=check()
        result['checks'][prefix+'_after']=public(final)
        if stopped and final!=initial:
            result['checks'][prefix+'_after']['ok']=False
            result['checks'][prefix+'_after']['error']='stopped_state_changed'
        if expected_source is not None:
            try:
                result['checks']['source_after']=source_check(expected_source)
            except (OSError,ValueError,subprocess.SubprocessError):
                result['checks']['source_after']=dict(ok=False,error='candidate_source_changed')
        try:
            delta=native_integrity.compare(before,native_integrity.collect())
            result['integrity']=dict(unchanged=not any(delta.values()),**delta)
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            result['integrity']=dict(unchanged=False,error='final_capture_failed')
    planned=[name for name,_,_,_ in plan]
    core_ok=(all(name in result['checks'] and result['checks'][name]['ok'] is True
                 for name in planned) and
             all(row['ok'] is True for row in result['checks'].values()) and
             result['integrity']['unchanged'] is True)
    result['ok']=bool(core_ok and
                      (not development or candidate_only or result['native_shadows']['ok'] is True))
    if development:
        native_planned=[name for name,_,_ in shadows.STAGES+shadows.LATENCY_STAGES+shadows.PROFILE_STAGES]
        native_results={r['stage']:r for r in result['native_shadows']['stages']}
        def counts(names,rows):
            return dict(planned=len(names),passed=sum(rows[n]['ok'] is True for n in names if n in rows),
                        failed=sum(rows[n]['ok'] is not True for n in names if n in rows),
                        not_run=sum(n not in rows for n in names))
        result['summary']=dict(core=counts(planned,result['checks']),
                               experimental=counts(native_planned,native_results))
        result['core_ok']=core_ok
        result['experimental_ok']=None if candidate_only or result['native_shadows'].get('not_run') else (
            result['native_shadows']['ok'] is True and
            result['summary']['experimental']['passed']==len(native_planned))
        if not candidate_only:
            result['ok']=bool(core_ok and result['experimental_ok'] is True)
    result['note']='Non-deployment checks only; migration blockers remain advisory. External configuration changes may invalidate comparison. No real isolated IPFW write, installation, account creation or soak test.'
    return result


def isolation_projection(check):
    """Keep permission observations separate from proven sandbox checks."""
    if type(check) is not dict:
        return None
    fields=('config_xml_read_access','configd_socket_write_access','installed_code_write_access')
    observations=check.get('observations')
    if (type(observations) is not dict or set(observations)!=set(fields) or
            any(type(observations[k]) is not bool for k in fields)):
        observations=None
    return dict(ok=check.get('ok') is True,pre_capsicum_permissions=observations,
        note='Fixture-account access observations before Capsicum; not proof of live worker access or complete isolation.')


def compact_report(row):
    """Presentation only: preserve verdicts, failed checks and useful measurements."""
    keys=('schema','ok','core_ok','experimental_ok','production_authorization',
          'service_mode','development_suite','candidate_suite','summary','integrity','error')
    result={k:row[k] for k in keys if k in row}
    checks=row.get('checks',{})
    result['failed_checks']={name:value for name,value in checks.items()
                             if value.get('ok') is not True}
    result['check_counts']=dict(passed=sum(v.get('ok') is True for v in checks.values()),
                                failed=sum(v.get('ok') is not True for v in checks.values()))
    for name in ('source_before','source_after','stopped_before','stopped_after'):
        if name in checks:
            result[name]=checks[name]
    if 'native_isolation' in checks:
        result['isolation']=isolation_projection(checks['native_isolation'])
    result['measurements']={}
    for name in ('measurement_profile','measurement_profile_compact','measurement_profile_lean'):
        if name in checks:
            fields=('ok','samples','measurement_mode','measurement_combined_cpu_ms',
                    'measurement_elapsed_seconds','measurement_commands','observations',
                    'traffic_mean_mbps','traffic_peak_mbps','collection_timing')
            result['measurements'][name]={k:checks[name][k] for k in fields if k in checks[name]}
    if 'native_shadows' in row:
        result['experimental_stages']=[
            {k:v for k,v in stage.items() if k in
             ('stage','ok','error','failed_stage','failure_code','native','cli','native_batch',
              'cli_batch','full_cli_snapshot','timing','sandboxed','datalink','windows_with_recent_rtt',
              'stale_only_windows','fresh_coverage_percent','coverage_breakdown','fresh_rtt_summary','reference_fresh_pair_percent',
              'median_absolute_recent_reference_difference_ms','paired_changes','collector_profile',
              'samples','native_replies','cli_replies','native_quorum_samples','cli_quorum_samples',
              'matching_quorum_samples','quorum_comparison','pair_timing','paired_replies','median_absolute_rtt_difference_ms',
              'max_absolute_rtt_difference_ms','target_comparison','idle_cadence','accepted_headers',
              'windows_with_rtt','windows_with_fresh_coverage','reference_rounds',
              'reference_quorum_rounds','paired_fresh_windows','reference_quorum_without_fresh_pair',
              'median_absolute_reference_difference_ms','cpu_seconds','median_collect_wall_ms',
              'max_collect_wall_ms','cadence','collection_commands','collection_guard_calls','reference_exclusions','counter_failure','probe_failure','measurement_failure')}
            for stage in row['native_shadows'].get('stages',[])]
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    parser.add_argument('--live-measurements',action='store_true')
    parser.add_argument('--stopped-service',action='store_true',
                        help='require stopped clean service and unchanged configured shaper')
    parser.add_argument('--require-boot-recovery',action='store_true',
                        help='require stable native kernel boot ID support')
    suites=parser.add_mutually_exclusive_group()
    suites.add_argument('--development-suite',action='store_true',
                        help='full stopped acceptance plus experimental observation suite; extra probes')
    suites.add_argument('--candidate-suite',action='store_true',
                        help='same core and offline regressions, omit non-installed native research backends')
    parser.add_argument('--expect-source-commit',help='require exact reviewed clean Git checkout before and after checks')
    parser.add_argument('--compact',action='store_true',help='short report with unchanged acceptance verdict and exit code')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD')
    extended=args.development_suite or args.candidate_suite
    if extended and not args.stopped_service:
        parser.error('Extended suite requires explicit --stopped-service')
    row=collect(args.fixture_user,args.live_measurements or extended,
                args.stopped_service,args.require_boot_recovery or extended,
                development=extended,candidate_only=args.candidate_suite,
                expected_source=args.expect_source_commit)
    print(json.dumps(compact_report(row) if args.compact else row,sort_keys=True,
                     indent=None if args.compact else 2,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())
,p.stderr)
                if len(outcomes)!=1:
                    result.update(ok=False,error='unittest_empty_or_unverified')
                else:
                    skipped=re.search(rb'(?:^|, )skipped=([0-9]{1,6})(?:,|$)',outcomes[0])
                    skipped_count=int(skipped[1]) if skipped else 0
                    result['tests_skipped']=skipped_count
                    if skipped_count>=count:
                        result.update(ok=False,error='unittest_empty_or_unverified')
        if report_json:
            if len(p.stdout)>65536:
                raise ValueError('Fixture report oversized')
            row=json.loads(p.stdout,object_pairs_hook=shadows.unique,
                           parse_constant=shadows.invalid_constant)
            # Also reject overflowing JSON floats, which parse_constant
            # does not see. Keep malformed reports from breaking the final
            # aggregate or being interpreted as successful checks.
            json.dumps(row,allow_nan=False)
            if (type(row) is not dict or type(row.get('schema')) is not int or
                    row['schema']!=1 or row.get('ok') is not True or
                    any(key in row and row[key] is not False
                        for key in ('production_authorization','native_backend_active'))):
                result['ok']=False
            if type(row) is dict:
                # All fixture outputs are already sanitized by the source
                # scripts. Expose only migration summary and performance data.
                # Preserve Boolean case results from fixed fixture reports,
                # never their free-form diagnostic messages or state hashes.
                cases=row.get('cases')
                if (type(cases) is dict and len(cases)<=64 and
                        all(type(k) is str and re.fullmatch(r'[a-z0-9_]{1,80}',k) and
                            type(v) is dict and type(v.get('match')) is bool
                            for k,v in cases.items())):
                    result['cases']={k:v['match'] for k,v in cases.items()}
                for key in ('binding','identity','blockers','candidate_uid','candidate_gid',
                            'ownership_audit','projection_benchmark','identity_benchmark',
                            'identity_observation_benchmark','observations','traffic_mean_mbps','traffic_peak_mbps',
                            'idle_cadence_shadow',
                            'collection_timing','measurement_cpu_ms','measurement_commands',
                            'measurement_mode','measurement_combined_cpu_ms','measurement_elapsed_seconds',
                            'samples','baseline_ready_samples','probe_quality_samples',
                            'failed_stage','error','boot_id_supported','boot_id_stable'):
                    if key in row:
                        result[key]=row[key]
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        result=dict(ok=False,error='fixture_refused_or_incomplete')
    result['elapsed_seconds']=round(time.monotonic()-started,3)
    return result


def health():
    return run_one(('/usr/sbin/service','adaptive_sqm','onehealth'),False,30)


@contextmanager
def stopped_lease():
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as verify:
        yield verify


def stopped_observation(lease):
    """Caller holds the stopped-service lifecycle lease."""
    state=native_backend.STATE
    lease()
    mg.stopped_clean(state)
    sqm.require_setup_finalized(state)
    if os.path.lexists(state/'broker-pending.json'):
        raise ValueError('Pending broker transaction')
    rc=mg.read_rc()
    if mg.diagnostic_rc_options(rc):
        raise ValueError('Custom rc settings')
    values=mg.service_settings(rc)
    sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
    token=sqm.configure_binding(state)
    selected=sqm.binding_rules(sqm.BINDING) if sqm.BINDING else None
    data=sqm.config_bytes()
    live=sqm.collect_inventory(values['interface'],selected)
    if not live.get('ready'):
        raise ValueError('Unverified shaper')
    sqm.IFACE=live['interface']
    route=sqm.route_identity()
    evidence=sqm.reload_evidence(data,live,sqm.BINDING,route)
    snapshot=sqm.snapshot()
    if ([sqm.creation_rate(v) for v in snapshot[1]]!=
            [sqm.creation_rate(v) for v in evidence['rates_mbps']] or
            sqm.config_bytes()!=data or mg.read_rc()!=rc or
            sqm.route_identity()!=route or
            sqm.binding_token(sqm.load_binding(state/'binding.json'))!=token):
        raise ValueError('Stopped evidence changed')
    lease()
    mg.stopped_clean(state)
    # Only a fingerprint leaves this helper; no rules or addresses.
    fingerprint=native_integrity.digest(json.dumps(
        [evidence,snapshot,mg.revision(rc)],sort_keys=True,
        separators=(',',':'),allow_nan=False).encode())
    return dict(ok=True,fingerprint=fingerprint,
                limit_mbps=evidence['rates_mbps'])


def stopped_state():
    """Short stopped observation for fixtures that acquire their own locks."""
    try:
        with stopped_lease() as lease:
            return stopped_observation(lease)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        return dict(ok=False,error='stopped_state_not_verified')


def source_check(expected,*,root=ROOT,run=subprocess.run):
    """Operational checkout pin; not a substitute for trusted source review.

    Fixed Git command, no index refresh, remote access, checkout or hooks.
    Do not publish status lines, local paths or Git errors.
    """
    if type(expected) is not str or not re.fullmatch(r'[a-f0-9]{40}',expected):
        raise ValueError('Invalid expected source commit')
    root=Path(root).resolve()
    argv=('/usr/local/bin/git','--no-optional-locks','-c','core.fsmonitor=false',
          '-c','core.untrackedCache=false','-c','core.hooksPath=/dev/null')
    env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C',
         'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_OPTIONAL_LOCKS':'0'}
    def query(*args):
        p=run(argv+args,cwd=root,env=env,stdin=subprocess.DEVNULL,
              capture_output=True,timeout=10,check=True,close_fds=True)
        if len(p.stdout)>65536:
            raise ValueError('Oversized Git response')
        return p.stdout
    if (query('rev-parse','--show-toplevel').rstrip(b'\n')!=os.fsencode(root) or
            query('rev-parse','--verify','HEAD').strip()!=expected.encode('ascii') or
            query('status','--porcelain=v1','--untracked-files=all','--ignore-submodules=none') or
            (root/'RELEASE_VERSION').read_bytes()!= (sqm.VERSION+'\n').encode('ascii')):
        raise ValueError('Candidate checkout differs from reviewed source')
    # This is an administrative guard. Git's ignore rules and index are
    # not a hostile-checkout sandbox; use an independently trusted clone.
    return dict(ok=True,source_commit=expected,source_version=sqm.VERSION)


def collect(user,live=False,stopped=False,require_boot_recovery=False,*,development=False,
            candidate_only=False,expected_source=None):
    if (type(development) is not bool or type(candidate_only) is not bool or
            (candidate_only and not development) or
            (development and not (live and stopped and require_boot_recovery))):
        raise ValueError('Extended suite requires stopped service, live measurements and boot capability')
    result=dict(schema=1,ok=False,production_authorization=False,
                live_measurements=live,require_boot_recovery=require_boot_recovery,service_mode='stopped' if stopped else 'running',checks={})
    if expected_source is not None:
        try:
            result['checks']['source_before']=source_check(expected_source)
        except (OSError,ValueError,subprocess.SubprocessError):
            result['checks']['source_before']=dict(ok=False,error='candidate_source_not_verified')
            return result
    try:
        before=native_integrity.collect()
    except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
        result['error']='initial_integrity_capture_failed'
        return result
    check=stopped_state if stopped else health
    prefix='stopped' if stopped else 'health'
    initial=check()
    def public(row):
        return {k:v for k,v in row.items() if k!='fingerprint'}
    result['checks'][prefix+'_before']=public(initial)
    if not initial['ok']:
        return result
    plan=list(commands(user,live,require_boot_recovery,development))
    if development:
        result['development_suite']=not candidate_only
        result['candidate_suite']=candidate_only
        result['native_shadows']=dict(ok=False,stages=[],not_run=True,
                                     intentionally_omitted=candidate_only)
    def shadow_guard():
        try:
            return check()==initial and not any(native_integrity.compare(
                before,native_integrity.collect()).values())
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            return False
    try:
        for name,argv,report_json,timeout in plan:
            if stopped and check()!=initial:
                result['checks']['stopped_drift']=dict(ok=False,error='stopped_state_changed')
                break
            result['checks'][name]=run_one(argv,report_json,timeout)
            if not result['checks'][name]['ok']:
                break
        else:
            if development and not candidate_only:
                result['native_shadows']=shadows.run(include_latency=True,
                    guard=shadow_guard,continue_on_failure=True,sandbox_user=user,include_profiles=True)
    finally:
        final=check()
        result['checks'][prefix+'_after']=public(final)
        if stopped and final!=initial:
            result['checks'][prefix+'_after']['ok']=False
            result['checks'][prefix+'_after']['error']='stopped_state_changed'
        if expected_source is not None:
            try:
                result['checks']['source_after']=source_check(expected_source)
            except (OSError,ValueError,subprocess.SubprocessError):
                result['checks']['source_after']=dict(ok=False,error='candidate_source_changed')
        try:
            delta=native_integrity.compare(before,native_integrity.collect())
            result['integrity']=dict(unchanged=not any(delta.values()),**delta)
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            result['integrity']=dict(unchanged=False,error='final_capture_failed')
    planned=[name for name,_,_,_ in plan]
    core_ok=(all(name in result['checks'] and result['checks'][name]['ok'] is True
                 for name in planned) and
             all(row['ok'] is True for row in result['checks'].values()) and
             result['integrity']['unchanged'] is True)
    result['ok']=bool(core_ok and
                      (not development or candidate_only or result['native_shadows']['ok'] is True))
    if development:
        native_planned=[name for name,_,_ in shadows.STAGES+shadows.LATENCY_STAGES+shadows.PROFILE_STAGES]
        native_results={r['stage']:r for r in result['native_shadows']['stages']}
        def counts(names,rows):
            return dict(planned=len(names),passed=sum(rows[n]['ok'] is True for n in names if n in rows),
                        failed=sum(rows[n]['ok'] is not True for n in names if n in rows),
                        not_run=sum(n not in rows for n in names))
        result['summary']=dict(core=counts(planned,result['checks']),
                               experimental=counts(native_planned,native_results))
        result['core_ok']=core_ok
        result['experimental_ok']=None if candidate_only or result['native_shadows'].get('not_run') else (
            result['native_shadows']['ok'] is True and
            result['summary']['experimental']['passed']==len(native_planned))
        if not candidate_only:
            result['ok']=bool(core_ok and result['experimental_ok'] is True)
    result['note']='Non-deployment checks only; migration blockers remain advisory. External configuration changes may invalidate comparison. No real isolated IPFW write, installation, account creation or soak test.'
    return result


def isolation_projection(check):
    """Keep permission observations separate from proven sandbox checks."""
    if type(check) is not dict:
        return None
    fields=('config_xml_read_access','configd_socket_write_access','installed_code_write_access')
    observations=check.get('observations')
    if (type(observations) is not dict or set(observations)!=set(fields) or
            any(type(observations[k]) is not bool for k in fields)):
        observations=None
    return dict(ok=check.get('ok') is True,pre_capsicum_permissions=observations,
        note='Fixture-account access observations before Capsicum; not proof of live worker access or complete isolation.')


def compact_report(row):
    """Presentation only: preserve verdicts, failed checks and useful measurements."""
    keys=('schema','ok','core_ok','experimental_ok','production_authorization',
          'service_mode','development_suite','candidate_suite','summary','integrity','error')
    result={k:row[k] for k in keys if k in row}
    checks=row.get('checks',{})
    result['failed_checks']={name:value for name,value in checks.items()
                             if value.get('ok') is not True}
    result['check_counts']=dict(passed=sum(v.get('ok') is True for v in checks.values()),
                                failed=sum(v.get('ok') is not True for v in checks.values()))
    for name in ('source_before','source_after','stopped_before','stopped_after'):
        if name in checks:
            result[name]=checks[name]
    if 'native_isolation' in checks:
        result['isolation']=isolation_projection(checks['native_isolation'])
    result['measurements']={}
    for name in ('measurement_profile','measurement_profile_compact','measurement_profile_lean'):
        if name in checks:
            fields=('ok','samples','measurement_mode','measurement_combined_cpu_ms',
                    'measurement_elapsed_seconds','measurement_commands','observations',
                    'traffic_mean_mbps','traffic_peak_mbps','collection_timing')
            result['measurements'][name]={k:checks[name][k] for k in fields if k in checks[name]}
    if 'native_shadows' in row:
        result['experimental_stages']=[
            {k:v for k,v in stage.items() if k in
             ('stage','ok','error','failed_stage','failure_code','native','cli','native_batch',
              'cli_batch','full_cli_snapshot','timing','sandboxed','datalink','windows_with_recent_rtt',
              'stale_only_windows','fresh_coverage_percent','coverage_breakdown','fresh_rtt_summary','reference_fresh_pair_percent',
              'median_absolute_recent_reference_difference_ms','paired_changes','collector_profile',
              'samples','native_replies','cli_replies','native_quorum_samples','cli_quorum_samples',
              'matching_quorum_samples','quorum_comparison','pair_timing','paired_replies','median_absolute_rtt_difference_ms',
              'max_absolute_rtt_difference_ms','target_comparison','idle_cadence','accepted_headers',
              'windows_with_rtt','windows_with_fresh_coverage','reference_rounds',
              'reference_quorum_rounds','paired_fresh_windows','reference_quorum_without_fresh_pair',
              'median_absolute_reference_difference_ms','cpu_seconds','median_collect_wall_ms',
              'max_collect_wall_ms','cadence','collection_commands','collection_guard_calls','reference_exclusions','counter_failure','probe_failure','measurement_failure')}
            for stage in row['native_shadows'].get('stages',[])]
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    parser.add_argument('--live-measurements',action='store_true')
    parser.add_argument('--stopped-service',action='store_true',
                        help='require stopped clean service and unchanged configured shaper')
    parser.add_argument('--require-boot-recovery',action='store_true',
                        help='require stable native kernel boot ID support')
    suites=parser.add_mutually_exclusive_group()
    suites.add_argument('--development-suite',action='store_true',
                        help='full stopped acceptance plus experimental observation suite; extra probes')
    suites.add_argument('--candidate-suite',action='store_true',
                        help='same core and offline regressions, omit non-installed native research backends')
    parser.add_argument('--expect-source-commit',help='require exact reviewed clean Git checkout before and after checks')
    parser.add_argument('--compact',action='store_true',help='short report with unchanged acceptance verdict and exit code')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD')
    extended=args.development_suite or args.candidate_suite
    if extended and not args.stopped_service:
        parser.error('Extended suite requires explicit --stopped-service')
    row=collect(args.fixture_user,args.live_measurements or extended,
                args.stopped_service,args.require_boot_recovery or extended,
                development=extended,candidate_only=args.candidate_suite,
                expected_source=args.expect_source_commit)
    print(json.dumps(compact_report(row) if args.compact else row,sort_keys=True,
                     indent=None if args.compact else 2,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

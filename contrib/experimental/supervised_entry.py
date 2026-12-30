#!/usr/bin/env python3
"""Reserved installed broker entry point; development checkout refuses launch.

Installed as dormant source by the development installer; no activation.
"""
import hashlib
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

BASE=Path('/usr/local/opnsense/scripts/adaptive_sqm')
ENTRY=BASE/'contrib/experimental/supervised_entry.py'
STATE=Path('/var/db/adaptive_sqm')
CORE=('adaptive_sqm.py','sqm_controller.py','upgrade.py','install_guard.py',
      'release_check.py','deploy_ui.py','management.py')
MODULES=('broker_evidence.py','broker_policy.py','broker_ipc.py',
         'controller_channel.py','controller_client.py','controller_bridge.py',
         'gain_guard.py','identity_system.py','service_identity.py',
         'launch_identity.py','native_backend.py','regulation_cycle.py',
         'session_lifecycle.py','supervised_runtime.py','trusted_measurements.py',
         'worker_runtime.py','isolated_telemetry.py','binding_migration.py','identity_ownership_audit.py',
    'migration_coordinator.py','supervised_entry.py','native_counter_source.py','native_library.py','native_echo.py','native_light.py')
ASSETS=('native_counter_api.c','native_route_api.c','native_address_api.c','native_rule_api.c','native_topology_api.c','native_fq_api.c','native_echo_api.c')
# Set in the separate lab archive only. Never infer selection from file presence.
BETA_SHA256 = None
if BETA_SHA256 is not None:
    ASSETS+=('asqm-worker',)


def protected(path,directory):
    info=path.lstat()
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022 or
            (not directory and info.st_nlink!=1)):
        raise ValueError('Unsafe supervised source bundle')


def read_pinned(path,uid,mode,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        before=os.fstat(f.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=uid or
                stat.S_IMODE(before.st_mode)!=mode or before.st_nlink!=1 or
                not 0<before.st_size<=limit):
            raise ValueError('Unsafe pinned bundle file')
        data=f.read(limit+1)
        after=os.fstat(f.fileno())
        if (len(data)!=before.st_size or
                (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                not os.path.samestat(after,path.lstat())):
            raise ValueError('Pinned bundle file changed')
    return data


def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('Duplicate bundle field')
        result[k]=v
    return result


def pinned_sources(base,uid=0):
    paths=CORE+tuple('contrib/experimental/'+name for name in MODULES+ASSETS)
    manifest=read_pinned(base/'isolated-bundle.json',uid,0o600,16384)
    row=json.loads(manifest,object_pairs_hook=unique)
    if (type(row) is not dict or set(row)!={'schema','files'} or
            type(row['schema']) is not int or row['schema']!=1 or
            type(row['files']) is not dict or set(row['files'])!=set(paths)):
        raise ValueError('Invalid installed bundle manifest')
    result={}
    for name in paths:
        path=base/name
        mode=0o755 if path.name=='asqm-worker' else 0o750
        data=read_pinned(path,uid,mode,2*1024*1024)
        if path.name=='asqm-worker' and hashlib.sha256(data).hexdigest()!=BETA_SHA256:
            raise ValueError('Unexpected Rust worker build')
        if hashlib.sha256(data).hexdigest()!=row['files'][name]:
            raise ValueError('Installed bundle digest mismatch')
        result[path.stem]=(path,data)
    if read_pinned(base/'isolated-bundle.json',uid,0o600,16384)!=manifest:
        raise ValueError('Installed manifest changed')
    return result


class PinnedLoader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
    """Load exact verified source bytes, ignoring local bytecode and extra files."""
    def __init__(self,sources):
        self.sources=sources

    def find_spec(self,fullname,path=None,target=None):
        if fullname not in self.sources:
            return None
        file,_=self.sources[fullname]
        if file.suffix!='.py':
            return None
        return importlib.util.spec_from_file_location(fullname,file,loader=self)

    def create_module(self,spec):
        return None

    def exec_module(self,module):
        file,data=self.sources[module.__name__]
        if file.suffix!='.py':
            raise ValueError('Bundle asset is not Python source')
        exec(compile(data,str(file),'exec'),module.__dict__)  # nosec B102: verified fixed sources


def verify_bundle():
    if (Path(__file__).absolute()!=ENTRY or os.geteuid()!=0 or
            not sys.flags.isolated or not sys.flags.no_site):
        raise ValueError('Installed isolated broker bundle required')
    for path in reversed(ENTRY.parents):
        protected(path,True)
    sources=pinned_sources(BASE)
    if set(sources)&set(sys.modules):
        raise ValueError('Bundle module already imported')
    return sources


def migration_request(args):
    """Fixed administrator-only commands. No mutation without reviewed token."""
    import re
    if args==['--migration-review']:
        return None,False
    if (len(args)==3 and args[0]=='--migration-commit' and
            re.fullmatch(r'[0-9a-f]{64}',args[1]) and
            args[2]=='--reviewed-ownership-scope'):
        return args[1],True
    raise ValueError('Invalid migration command')


# Only fixed diagnostic codes, never raw exception text, arguments, paths,
# account records, worker frames or traceback contents.
FAULT_CODES={
    'echo_setup':'probe_echo_setup',
    'echo_transport':'probe_echo_transport',
    'echo_result':'probe_echo_result',
    'echo_scope':'probe_echo_scope',
    'Native probe preparation interrupted':'probe_prepare_interrupted',
    'Native probe preparation epoch changed':'probe_prepare_epoch_changed',
    'Unverified prepared probe quorum':'probe_prepare_quorum',
    'native_read':'counter_native_read',
    'native_schema':'counter_native_schema',
    'native_epoch':'counter_native_epoch',
    'cli_before':'counter_cli_before',
    'cli_after':'counter_cli_after',
    'cli_parity':'counter_cli_parity',
    'Native counter preparation epoch changed':'counter_prepare_epoch_changed',
    'Native counter preparation interrupted':'counter_prepare_interrupted',
    'Broker step exceeds approved envelope':'proposal_step_envelope',
    'Insufficient trusted pre-increase evidence':'increase_evidence',
    'Insufficient trusted increase demand':'increase_demand',
    'Proposal without trusted increase eligibility':'increase_ineligible_proposal',
    'No trusted reduction evidence':'reduction_evidence',
    'Unresolved upward probe expired':'gain_probe_expired',
    'Required gain rollback not proposed':'gain_rollback_missing',
    'Broker write cooldown':'broker_write_cooldown',
    'Independent gain confirmation changed':'gain_confirmation_changed',
    'Controller gain epoch mismatch':'gain_epoch_mismatch',
    'Unconfirmed increase must be resolved':'gain_probe_unresolved',
    'Measurement quorum unavailable':'probe_quorum_lost',
    'Quorum pause requires settled state':'quorum_pause_unsettled',
    'Quorum pause recovery state unresolved':'quorum_pause_unsettled',
    'Quorum pause recovery journal changed':'quorum_pause_journal_changed',
    'WAN pause requires settled state':'wan_pause_unsettled',
    'WAN pause recovery state unresolved':'wan_pause_unsettled',
    'WAN pause counter epoch unavailable':'wan_pause_counter_epoch',
    'WAN pause journal changed':'wan_pause_journal_changed',
    'WAN pause deadline exceeded':'wan_pause_timeout',
    'WAN pause interrupted by stop':'wan_pause_stopped',
    'WAN pause budget exhausted':'wan_pause_budget',
    'Verified WAN epoch changed':'wan_epoch_changed',
    'Verified route fingerprint changed':'wan_epoch_changed',
    'WAN rebind requires settled policy':'wan_rebind_unsettled',
    'WAN rebind settled pair outside original bounds':'wan_rebind_bounds',
    'WAN adapted recovery requires settled receipt':'wan_rebind_unsettled',
    'WAN adapted recovery evidence changed before replacement':'wan_rebind_drift',
    'WAN adapted recovery journal verification failed':'wan_rebind_receipt',
    'WAN adapted recovery source or route changed':'wan_rebind_identity',
    'WAN adapted restoration not verified':'wan_rebind_restore',
    'WAN rebind evidence mismatch':'wan_rebind_evidence',
    'WAN rebind receipt not settled':'wan_rebind_receipt',
    'WAN rebind configured pair or source changed':'wan_rebind_identity',
    'WAN rebind interrupted or expired':'wan_rebind_interrupted',
    'WAN rebind evidence changed during quiet interval':'wan_rebind_drift',
    'WAN rebind budget exhausted':'wan_rebind_budget',
    'Boot recovery readiness deferred':'boot_recovery_wait',
    'Boot recovery provenance not verified':'boot_recovery_provenance',
    'Boot recovery rate receipt invalid':'boot_recovery_receipt',
    'Boot recovery configured pair not verified':'boot_recovery_configured_pair',
    'Boot recovery observation changed':'boot_recovery_drift',
    'Unknown boot recovery archive':'boot_recovery_archive',
    'Invalid boot epoch provenance':'boot_recovery_provenance',
    'Operating resume outside fresh settled epoch':'operating_resume_epoch',
    'Operating resume receipt mismatch':'operating_resume_receipt',
    'Operating resume receipt changed':'operating_resume_receipt',
    'Operating resume receipt not durable':'operating_resume_receipt',
    'Operating resume result mismatch':'operating_resume_result',
    'Operating resume settlement not durable':'operating_resume_receipt',
    'Operating resume requires settled counter epoch':'operating_resume_epoch',
    'Operating resume settlement changed':'operating_resume_receipt',
    'controller_sample_gap':'controller_sample_gap',
    'controller_sample_timeout':'controller_sample_timeout',
    'controller_sample_eof':'controller_sample_eof',
    'controller_sample_io':'controller_sample_io',
    'controller_worker_sigkill':'controller_worker_sigkill',
    'controller_transaction_expired':'controller_transaction_expired',
    'Expired transaction dispatch unresolved':'transaction_dispatch_unresolved',
    'Expired transaction receipt changed':'transaction_receipt_changed',
    'Expired transaction settlement mismatch':'transaction_settlement_mismatch',
    'Expired transaction cancellation not durable':'transaction_cancel_not_durable',
    'controller_ack_timeout':'controller_ack_timeout',
    'controller_ack_eof':'controller_ack_eof',
    'controller_ack_io':'controller_ack_io',
    'worker_launch_resource':'worker_launch_resource',
    'worker_launch_timeout':'worker_launch_timeout',
    'worker_launch_sigkill':'worker_launch_sigkill',
    'Measurement epoch changed':'controller_measurement_epoch_invalid',
    'Pending proposal unresolved':'controller_proposal_unresolved',
    'Controller client closed':'controller_closed',
    'Invalid acknowledgement digest':'controller_ack_invalid',
    'No pending proposal':'controller_proposal_missing',
    'Observed rates differ from proposal':'controller_ack_rate_mismatch',
    'Proposal without recovered quorum':'controller_quorum_invalid',
    'Quorum lost':'controller_quorum_lost',
    'Controller recovery state unresolved':'controller_recovery_unsettled',
    'Controller recovery counter epoch unavailable':'controller_recovery_counter_epoch',
    'Controller acknowledgement recovery unsettled':'controller_ack_unsettled',
    'Initial live rates differ from configured recovery target':'initial_configured_rate_mismatch',
    'Configured recovery pipe missing or disabled':'initial_configured_pipe_missing',
    'WAN has no IPv4 address':'wan_no_ipv4',
    'Shaped WAN interface unavailable':'wan_interface_missing',
    'Probe route does not use shaped WAN':'probe_route_mismatch',
    'Ambiguous or missing native route fields':'native_route_fields_invalid',
    'Missing counter header':'native_counter_header_invalid',
    'Ambiguous or missing counter header':'native_counter_header_invalid',
    'Invalid AF_LINK counters':'native_counter_row_invalid',
    'Missing or ambiguous AF_LINK counters':'native_counter_row_invalid',
    'Config pause requires settled state':'config_pause_unsettled',
    'Config pause recovery state unresolved':'config_pause_unsettled',
    'Config pause counter epoch unavailable':'config_pause_counter_epoch',
    'Config pause journal changed':'config_pause_journal_changed',
    'Config pause quorum unavailable':'config_pause_quorum_unavailable',
    'Config pause deadline exceeded':'config_pause_timeout',
    'Config pause interrupted by stop':'config_pause_stopped',
    'Config pause budget exhausted':'config_pause_budget',
    'Quorum pause budget exhausted':'quorum_pause_budget',
    'Quorum pause deadline exceeded':'quorum_pause_timeout',
    'Quorum pause interrupted by stop':'quorum_pause_stopped',
    'Counter regressed during quorum pause':'counter_regressed',
    'Counter epoch changed or measurement gap':'counter_epoch_or_gap',
    'Counter epoch changed or measurement gap: rate_epoch':'counter_rate_epoch',
    'Counter epoch changed or measurement gap: invalid_interval':'counter_interval_invalid',
    'Counter epoch changed or measurement gap: short_interval':'counter_interval_short',
    'Counter epoch changed or measurement gap: long_interval':'counter_interval_long',
    'Counter epoch changed or measurement gap: counter_regressed':'counter_regressed',
    'Measurement resync budget exhausted':'measurement_resync_budget',
    'Measurement resync requires settled state':'measurement_resync_unsettled',
    'Measurement collection deadline exceeded':'collection_deadline',
    'Counter prime deadline exceeded':'prime_deadline',
    'Measurement source or route changed':'source_or_route_changed',
    'Measurement source or route changed during snapshot':'source_or_route_changed',
    'Measurement shaper epoch changed':'shaper_epoch_changed',
    'Pinned configuration changed':'configuration_changed',
    'Unverified broker evidence':'broker_evidence_invalid',
    'Evidence collection exceeded freshness window':'evidence_clock_invalid',
    'Worker no longer available':'worker_unavailable',
    'Worker recovery budget exhausted':'worker_recovery_budget',
    'Worker recovery counter epoch unavailable':'worker_recovery_counter_epoch',
    'Worker recovery evidence unavailable':'worker_recovery_evidence',
    'Vendor reload lock busy':'vendor_lock_busy',
    'Vendor reload lock replaced':'vendor_lock_replaced',
    'Vendor generation changed under shared lock':'vendor_generation_during_lease',
    'Vendor generation changed':'vendor_generation_changed',
    'Unsafe vendor lock directory':'vendor_lock_directory_unsafe',
    'Stop requested before vendor lease':'vendor_lease_stopped',
    'Unsafe vendor reload lock':'vendor_lock_unsafe',
    'Reload intersects an unresolved write':'reload_pending_write',
    'Reload configured pair or source changed':'reload_pair_changed',
    'Reload did not settle or service stopping':'reload_unsettled',
    'Reload stopped with unreconciled receipt':'reload_stopped_receipt_retained',
    'Reload configured pair not restored':'reload_pair_not_restored',
    'Missing vendor generation change':'reload_generation_missing',
    'Reload recovery receipt not settled':'reload_receipt_unsettled',
    'Reload evidence changed during quiet interval':'reload_quiet_drift',
    'Reload evidence changed before archive':'reload_before_archive_drift',
    'Reload evidence changed after archive':'reload_after_archive_drift',
    'Reload archive verification failed':'reload_archive_invalid',
    'Unrecognized automatic reload archive':'reload_archive_invalid',
    'Reload restart evidence changed':'reload_restart_drift',
    'Excessive unchanged vendor generations':'vendor_generation_budget',
    'Excessive firewall generations during WAN recovery':'wan_generation_budget',
    'Excessive firewall reload epochs':'reload_epoch_budget',
    'Vendor pause evidence changed':'vendor_pause_evidence',
    'Vendor pause quorum or receipt changed':'vendor_pause_quorum_or_receipt',
    'Vendor reconciliation requires settled state':'vendor_reconciliation_unsettled',
    'Vendor reconciliation counter epoch unavailable':'vendor_reconciliation_counters',
    'Vendor reconciliation evidence unavailable':'vendor_reconciliation_evidence',
    'Local stop configuration changed':'local_stop_config_changed',
    'Clean stop recovery state changed':'local_stop_state_changed',
    'Clean stop journal changed':'local_stop_journal_changed',
    'Clean stop restoration not verified':'local_stop_restore_unverified',
    'No safe worker rotation boundary':'rotation_unsettled',
    'Broker session not selected':'session_not_selected',
    'Invalid trusted telemetry projection':'telemetry_invalid',
    'Inconsistent verified rate projection':'telemetry_inconsistent',
    'Regulation epoch mismatch':'regulation_epoch_mismatch',
    'Native recovery ownership changed':'recovery_ownership_changed',
    'Native snapshot changed':'native_snapshot_changed',
    'Session stop requested before dispatch':'stop_during_dispatch',
    'Configuration read contention exhausted':'configuration_read_contention',
    'Unsafe configuration file':'configuration_file_unsafe',
    'config_changed':'configuration_changed',
    'runtime_scope_changed':'bound_shaper_configuration_changed',
    'runtime_scope:invalid_or_inconsistent':'bound_shaper_configuration_invalid',
    'runtime_scope_invalid':'bound_shaper_configuration_invalid',
    'account_sources_changed':'account_sources_changed',
}


# Fixed stage/code vocabulary from identity_system.source_step. Do not
# derive output from arbitrary exception strings, even if they look safe.
_IDENTITY_IO_CODES=(
    'missing','symlink_refused','permission_denied','not_directory','io_error',
    'invalid_encoding','invalid_or_inconsistent','not_regular','owner_mismatch',
    'unsafe_mode','link_count','size_limit','source_changed',
)
for _stage in ('master_read','group_read','master_recheck','group_recheck',
               'config_read','config_recheck','local_parse','nss_lookup','local_nss_reconcile'):
    for _code in _IDENTITY_IO_CODES:
        FAULT_CODES.setdefault(_stage+':'+_code,_stage+'_'+_code)
for _stage in ('config_read','config_recheck'):
    for _code in ('config_lock_busy','config_group_mismatch','config_owner_nss_mismatch'):
        FAULT_CODES[_stage+':'+_code]=_stage+'_'+_code
for _code in ('xml_unsupported','xml_parse','xml_system_missing','configured_name_invalid',
              'configured_name_conflict','configured_id_invalid','configured_membership_invalid'):
    FAULT_CODES['config_parse:'+_code]='config_parse_'+_code
FAULT_CODES.update({
    'local_parse:login_class_or_expiry':'identity_login_class_or_expiry',
    'local_nss_reconcile:local_nss_mismatch':'identity_local_nss_mismatch',
    'allocation_conflict':'identity_allocation_conflict',
    'service_home_exists':'identity_home_exists',
    'Dedicated worker identity not owned':'identity_not_owned',
    'Dedicated worker identity changed':'identity_receipt_changed',
    'Dedicated identity lease changed':'identity_lease_changed',
})


def fault_report(exc):
    row=dict(schema=1,ok=False,error='isolated_runtime_refused_or_fault',
             reason='unclassified_fault')
    if isinstance(exc,(ValueError,RuntimeError)) and len(exc.args)==1 and type(exc.args[0]) is str:
        row['reason']=FAULT_CODES.get(exc.args[0],row['reason'])
    elif isinstance(exc,TimeoutError):
        row['reason']='operation_timeout'
    elif isinstance(exc,EOFError):
        row['reason']='ipc_eof'
    elif isinstance(exc,OSError):
        row['reason']='os_error'
    # A fixed typed category distinguishes a coherent slow read from invalid
    # source/route/rates. Avoid importing project code during bundle failures.
    cls=type(exc)
    if cls.__module__=='broker_policy' and cls.__name__=='EvidenceFreshnessExpired':
        row['reason']='evidence_freshness_expired'
    stage=getattr(exc,'transaction_stage',None)
    if stage in ('authorization','prepare','pre_dispatch','dispatch','cancel','readback','settlement'):
        row['transaction_stage']=stage
    # Identify only the innermost verified project code location, not a raw traceback.
    known={str(BASE/name):Path(name).stem for name in CORE}
    known.update({str(BASE/'contrib/experimental'/name):Path(name).stem for name in MODULES})
    tb=exc.__traceback__
    while tb is not None:
        module=known.get(tb.tb_frame.f_code.co_filename)
        if module is not None:
            row['module']=module
            row['line']=tb.tb_lineno
            name=tb.tb_frame.f_code.co_name
            if name.isascii() and name.isidentifier() and len(name)<=80:
                row['function']=name
            else:
                row.pop('function',None)
        tb=tb.tb_next
    if 'module' in row:
        # Fixed names only; arbitrary class names/messages may carry data.
        kind=cls.__name__ if cls in (ValueError,RuntimeError,TimeoutError,EOFError,
            OSError,TypeError,NameError,AttributeError,KeyError,IndexError,
            AssertionError,MemoryError,FileNotFoundError,PermissionError) else 'OtherError'
        if row['reason']=='evidence_freshness_expired':
            kind='EvidenceFreshnessExpired'
        row['exception_type']=kind
    return row


def main():
    publisher=None
    # Import no project code before verifying protected installed paths.
    try:
        sources=verify_bundle()
        if sys.argv[1:2] in (['--migration-review'],['--migration-commit']):
            token,reviewed=migration_request(sys.argv[1:])
            sys.meta_path.insert(0,PinnedLoader(sources))
            import migration_coordinator
            def check():
                for path in reversed(ENTRY.parents):
                    protected(path,True)
                if pinned_sources(BASE)!=sources:
                    raise ValueError('Installed migration bundle changed')
            result=migration_coordinator.native_operation(token,scope_reviewed=reviewed,
                                                         bundle_check=check)
            print(json.dumps(result,sort_keys=True))
            return 0
        if len(sys.argv)!=4 or not all(v.isascii() and v.isdigit() and len(v)<=10
                                     for v in sys.argv[1:3]):
            raise ValueError('Invalid supervisor handoff')
        fd,parent_pid=map(int,sys.argv[1:3])
        sys.meta_path.insert(0,PinnedLoader(sources))
        import platform
        import signal
        import adaptive_sqm as sqm
        import supervised_runtime
        import worker_runtime
        import isolated_telemetry
        worker_runtime.PINNED_CONTROLLER=tuple(sources[name][1].decode('utf-8')
            for name in ('sqm_controller','controller_channel'))
        if platform.system()!='FreeBSD' or os.getppid()!=parent_pid:
            raise ValueError('Native supervisor required')
        if BETA_SHA256 is not None:
            worker_runtime.PINNED_RUST=(sources['asqm-worker'][0],BETA_SHA256)
            print(json.dumps(dict(schema=1,event='rust_worker_selected',
                                  sha256=BETA_SHA256)),flush=True)
        config=supervised_runtime.Config.decode(sys.argv[3])
        stopping=False
        import time
        session=os.environ.get('ADAPTIVE_SQM_ISOLATED_SESSION','')
        profile=os.environ.get('ADAPTIVE_SQM_ISOLATED_PROFILE','')
        publisher=isolated_telemetry.Publisher(STATE,session,os.getpid(),parent_pid,profile,
            archive_batch=sqm.ARCHIVE_BATCH if config.count is None else 1,
            metrics_interval=2 if config.count is None else 0)
        def stop(_signal,_frame):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGTERM,stop)
        signal.signal(signal.SIGINT,stop)
        # Parent must explicitly select this exact child and session. Allow
        # bounded startup synchronization, not discovery of an arbitrary run.
        deadline=time.monotonic()+5
        while True:
            if stopping or os.getppid()!=parent_pid:
                raise ValueError('Supervisor stopped before selection')
            try:
                publisher.selected()
                break
            except (OSError,ValueError,KeyError,TypeError):
                if time.monotonic()>=deadline:
                    raise ValueError('Supervisor did not select broker session')
                time.sleep(.05)
        result=supervised_runtime.run(config,fd,parent_pid,stopping=lambda:stopping,
            publish=publisher.publish,progress=publisher.progress,selection_check=publisher.selected,
            rule_source=tuple(sources[k][1] for k in ('native_rule_api','native_topology_api','native_fq_api')) if config.count is None else None,
            route_source=(sources['native_route_api'][1]+b'\n'+sources['native_address_api'][1]+b'\n'+sources['native_echo_api'][1]) if config.count is None else None,
            light_stats=publisher.light_stats,light_source=sources['native_counter_api'][1] if config.count is None else None,
            rotate_workers=True,rebase=publisher.rebase,pause_notice=publisher.pause_notice,
            operating_resume_notice=publisher.operating_resume,
            recovery_rollback_notice=publisher.recovery_rollback)
        if result.get('ok') is True and result.get('restored') is True:
            publisher.finish()
        print(json.dumps(result,sort_keys=True))
        return 0
    except Exception as exc:
        from datetime import datetime, timezone
        row=fault_report(exc)
        row.update(event='isolated_runtime_fault',
                   ts=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        if publisher is not None:
            try:
                publisher.record_fault(row)
            except Exception:
                # A failed diagnostic write must preserve the original exit.
                row['fault_record_unavailable']=True
        print(json.dumps(row,sort_keys=True),flush=True)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

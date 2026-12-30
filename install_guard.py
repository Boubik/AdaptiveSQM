#!/usr/bin/env python3
"""Read-only installer preflight for fixed privileged destinations."""
import os
from pathlib import Path
import stat
import sys

DIRECTORIES=('/usr/local/opnsense/scripts/adaptive_sqm','/usr/local/etc/rc.d',
             '/usr/local/etc/newsyslog.conf.d','/etc/rc.conf.d',
             '/var/db/adaptive_sqm','/var/log/adaptive_sqm',
             '/usr/local/opnsense/scripts/adaptive_sqm/contrib/experimental')
FILES=('/etc/rc.conf.d/adaptive_sqm','/usr/local/etc/rc.d/adaptive_sqm',
       '/usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf')
CORE=('native_operating_review.py','native_operating_save.php','sqm_controller.py','adaptive_sqm.py','supervise.py','overview.py','management.py','diagnostics.py',
      'stage_shaper.php','activate_shaper.php','release_check.py','installed.json','ui-manifest.json','ui-activation-pending.json')

BUNDLE_CORE=('adaptive_sqm.py','sqm_controller.py','upgrade.py','install_guard.py',
             'release_check.py','deploy_ui.py','management.py')
BUNDLE_MODULES=('broker_evidence.py','broker_policy.py','broker_ipc.py',
    'controller_channel.py','controller_client.py','controller_bridge.py',
    'gain_guard.py','identity_system.py','service_identity.py','launch_identity.py',
    'native_backend.py','regulation_cycle.py','session_lifecycle.py',
    'supervised_runtime.py','trusted_measurements.py','worker_runtime.py','isolated_telemetry.py','binding_migration.py','identity_ownership_audit.py',
    'migration_coordinator.py','supervised_entry.py','native_counter_source.py','native_library.py','native_echo.py','native_light.py')
BUNDLE_ASSETS=('native_counter_api.c','native_route_api.c','native_address_api.c','native_rule_api.c','native_topology_api.c','native_fq_api.c','native_echo_api.c')
# Set in the separate lab archive only. Never infer selection from file presence.
BETA_SHA256 = None
if BETA_SHA256 is not None:
    BUNDLE_ASSETS+=('asqm-worker',)
BUNDLE_PATHS=BUNDLE_CORE+tuple('contrib/experimental/'+name for name in BUNDLE_MODULES+BUNDLE_ASSETS)
BUNDLE_MANIFEST='isolated-bundle.json'

# Fixed state paths touched by the privileged runtime or installer. Optional
# legacy files may be absent. The consuming code still verifies exact private
# modes, schema and ownership when opening them.
STATE_FILES=('last-stop-save.json','stop-policy.json','last-operating-attempt.json','operating-rates.json','recovery.json','supervisor.lock','management.lock','upgrade-pending.json',
    'reload-pending.json','installer.lock','install-resume.json','service-identity.json',
    'service-identity.lock','isolated-metrics.json','broker-pending.json','binding.json',
    'setup-receipt.json','learned-rates.json','isolated-calibration.json','last-boot-recovery.json',
    'last-wan-adapted-recovery.json','last-wan-recovery.json','last-reload-recovery.json',
    'isolated-pause.json','last-isolated-stop.json','last-isolated-fault.json','status.json','heartbeat','metrics.json','state.json',
    'availability.json','history.jsonl','history.previous.jsonl')


def inspect(path, directory, uid):
    try:
        st=path.lstat()
    except FileNotFoundError:
        return
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode) or st.st_uid!=uid or st.st_mode&0o022 or (not directory and (st.st_nlink!=1 or st.st_mode&0o7000)):
        raise ValueError('Unsafe installation destination: '+str(path))

def check(root=Path('/'),uid=None):
    uid=os.geteuid() if uid is None else uid
    root=Path(root)
    paths=[(p,True) for p in DIRECTORIES]+[(p,False) for p in FILES]
    paths.extend((DIRECTORIES[0]+'/'+name,False) for name in
                 set(CORE+BUNDLE_PATHS+(BUNDLE_MANIFEST,)))
    for relative,directory in paths:
        path=root/relative.lstrip('/')
        for parent in reversed(path.relative_to(root).parents):
            inspect(root/parent,True,uid)
        inspect(path,directory,uid)
    # Existing backups are never overwritten or adopted.
    base=root/DIRECTORIES[0].lstrip('/')
    if base.exists():
        for p in base.glob('*.bak'):
            inspect(p,False,uid)
    for name in STATE_FILES:
        inspect(root/'var/db/adaptive_sqm'/name,False,uid)

if __name__=='__main__':
    try:
        check()
    except (OSError,ValueError) as exc:
        print('AdaptiveSQM preflight: '+str(exc),file=sys.stderr)
        sys.exit(1)

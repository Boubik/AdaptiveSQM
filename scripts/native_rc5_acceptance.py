#!/usr/bin/env python3
"""Consolidated non-deployment checks for the privilege separation candidate.

Existing service stays running. Disposable native fixtures may create temporary
files, locks and alternate account databases, but never alter live accounts,
shaper settings or service configuration. This is not production acceptance.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import native_integrity

ROOT=Path(__file__).resolve().parents[1]
TESTS=('test_upgrade.py','test_isolated_bundle.py','test_isolated_telemetry.py',
       'test_isolated_publication.py','test_isolated_supervisor.py',
       'test_supervised_runtime.py','test_session_lifecycle.py',
       'test_identity_system.py','test_identity_ownership_audit.py',
       'test_binding_migration.py','test_migration_coordinator.py',
       'test_worker_rotation.py','test_pinned_measurements.py',
       'test_regulation_cycle.py','test_native_backend.py','test_broker_ipc.py',
       'test_runtime_activation.py','test_native_rc5_acceptance.py')


def commands(user,live):
    py=(sys.executable,'-B')
    for pattern in TESTS:
        yield pattern,py+('-m','unittest','discover','-s','tests','-p',pattern),False,90
    yield 'installation_plan',('/bin/sh','install.sh','--check'),False,90
    for name in ('native_isolation','native_controller_channel','native_regulation_cycle',
                 'native_session_lifecycle','native_worker_rotation'):
        yield name,py+('scripts/'+name+'.py','--fixture-user',user),True,90
    yield 'alternate_account_database',py+('scripts/native_service_identity.py',),True,90
    yield 'migration_review',py+('scripts/native_migration_preflight.py',),True,90
    yield 'measurement_profile',py+('scripts/native_trusted_measurements.py',)+(
        () if live else ('--projection-only',)),True,90


def run_one(argv,report_json,timeout):
    started=time.monotonic()
    try:
        p=subprocess.run(argv,cwd=ROOT,capture_output=True,timeout=timeout,
            env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C',
                 'PYTHONDONTWRITEBYTECODE':'1'},close_fds=True)
        result=dict(ok=p.returncode==0,exit_code=p.returncode)
        if report_json:
            if len(p.stdout)>65536:
                raise ValueError('Fixture report oversized')
            row=json.loads(p.stdout)
            if type(row) is not dict or row.get('ok') is not True:
                result['ok']=False
            if type(row) is dict:
                # All fixture outputs are already sanitized by the source
                # scripts. Expose only migration summary and performance data.
                for key in ('binding','identity','blockers','candidate_uid','candidate_gid',
                            'ownership_audit','projection_benchmark','identity_benchmark',
                            'collection_timing','measurement_cpu_ms','measurement_commands',
                            'samples','baseline_ready_samples','probe_quality_samples',
                            'failed_stage','error'):
                    if key in row:
                        result[key]=row[key]
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        result=dict(ok=False,error='fixture_refused_or_incomplete')
    result['elapsed_seconds']=round(time.monotonic()-started,3)
    return result


def health():
    return run_one(('/usr/sbin/service','adaptive_sqm','health'),False,30)


def collect(user,live=False):
    result=dict(schema=1,ok=False,production_authorization=False,
                live_measurements=live,checks={})
    try:
        before=native_integrity.collect()
    except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
        result['error']='initial_integrity_capture_failed'
        return result
    result['checks']['health_before']=health()
    if not result['checks']['health_before']['ok']:
        return result
    try:
        for name,argv,report_json,timeout in commands(user,live):
            result['checks'][name]=run_one(argv,report_json,timeout)
            if not result['checks'][name]['ok']:
                break
    finally:
        result['checks']['health_after']=health()
        try:
            delta=native_integrity.compare(before,native_integrity.collect())
            result['integrity']=dict(unchanged=not any(delta.values()),**delta)
        except (OSError,ValueError,RuntimeError,ET.ParseError,subprocess.SubprocessError):
            result['integrity']=dict(unchanged=False,error='final_capture_failed')
    result['ok']=bool(all(row['ok'] for row in result['checks'].values()) and
                      result['integrity']['unchanged'])
    result['note']='Non-deployment checks only; migration blockers remain advisory. External configuration changes may invalidate comparison. No real isolated IPFW write, installation, account creation or soak test.'
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    parser.add_argument('--live-measurements',action='store_true')
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        parser.error('Requires root on FreeBSD')
    row=collect(args.fixture_user,args.live_measurements)
    print(json.dumps(row,sort_keys=True,indent=2))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

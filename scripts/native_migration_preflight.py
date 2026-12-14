#!/usr/bin/env python3
"""Read-only migration review on FreeBSD; never creates accounts or bindings."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import binding_migration
import identity_ownership_audit
import identity_system
import install_guard
import management as mg
import service_identity
import upgrade

STATE=Path('/var/db/adaptive_sqm')


def collect():
    result=dict(schema=1,read_only=True,authorization=False,ok=False,
                binding='unverified',identity='unverified',blockers=[])
    stage='installation'
    try:
        install_guard.check()
        stage='settings'
        data=mg.read_rc()
        if mg.diagnostic_rc_options(data):
            raise ValueError('Custom rc settings')
        values=mg.service_settings(data)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        def sources():
            hashes=upgrade.resume_config(Path('/'))
            if hashes[upgrade.RC]!=mg.revision(data):
                raise ValueError('RC changed')
            return hashes
        stage='identity'
        system=identity_system.System()
        status=service_identity.preview(STATE,system.records,system.validate_preview)
        result['identity']=status
        if status in ('absent','planned_absent'):
            result['candidate_uid']=system.candidate
            result['candidate_gid']=system.candidate
            result['ownership_audit']=identity_ownership_audit.audit(system.candidate,system.candidate)
            if not result['ownership_audit']['clear_in_scope']:
                result['blockers'].append('numeric_ownership_review')
        elif status!='owned':
            result['blockers'].append('identity_review')
        stage='binding'
        old=sqm.load_binding(STATE/'binding.json')
        def read_config():
            system.records()
            return system.config
        if old is None:
            row=binding_migration.plan(values['interface'],read_config,sqm.collect_inventory,sources,old)
            result['binding']='legacy_pair_verified'
            result['pairs']=row['binding']['pairs']
            result['interface']=row['interface']
        else:
            before=sources()
            config=read_config()
            selected=sqm.binding_rules(old)
            plan=sqm.setup_plan(sqm.persistent_shaper(config),
                                sqm.collect_inventory(values['interface'],selected),selected)
            sqm.verify_binding(old,plan)
            if read_config()!=config or sources()!=before:
                raise ValueError('Saved pair changed')
            result['binding']='existing_pair_verified'
        if sqm.load_binding(STATE/'binding.json')!=old:
            raise ValueError('Binding changed')
        stage='lifecycle'
        try:
            binding_migration.pending(STATE)
        except ValueError:
            result['blockers'].append('pending_lifecycle_or_active_recovery')
        result['ok']=True
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        result['failed_stage']=stage
    result['note']='Advisory rc fragment and live inventory only; no effective rc proof, ACL audit, account creation, binding write, or launch authorization.'
    return result


def main():
    if sys.argv[1:] or platform.system()!='FreeBSD' or os.geteuid()!=0:
        print(json.dumps(dict(schema=1,ok=False,read_only=True,error='native_root_fixture_required')))
        return 2
    row=collect()
    print(json.dumps(row,sort_keys=True,indent=2))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

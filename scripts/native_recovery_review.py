#!/usr/bin/env python3
"""Stopped recovery review: current configured pair vs an old settled journal.

Never restores, retires or edits a journal; does not prove a reload took place.
Takes cooperating lifecycle locks and performs extra read-only ICMP probes.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import management as mg
import native_backend
import upgrade


def assess(journal,evidence,snapshot):
    """A settled external reset can be reviewed, not automatically adopted."""
    required={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
    if (set(journal)-required-{'suspended'} or not required<=set(journal) or
            journal.get('suspended',False) is not False or len(journal['allowed'])!=1):
        raise ValueError('unsettled_or_unknown_receipt')
    if (journal['route']!=evidence['route'] or
            journal['binding_token']!=evidence['binding_token'] or
            journal['probe_targets']!=evidence['probe_targets']):
        raise ValueError('route_binding_or_targets_changed')
    if sqm.normalized((snapshot[0],snapshot[2]))!=journal['identity']:
        raise ValueError('native_identity_changed')
    current=list(snapshot[1])
    if [sqm.creation_rate(v) for v in current]!=[sqm.creation_rate(v) for v in evidence['rates_mbps']]:
        raise ValueError('snapshot_not_configured_rates')
    if sqm.same_rates(current,journal['allowed'][0]):
        raise ValueError('normal_recovery_still_applicable')
    return dict(initial_mbps=journal['initial'],last_authorized_mbps=journal['allowed'][0],
                configured_mbps=evidence['rates_mbps'],current_mbps=current,
                interface=evidence['interface'],binding_policy='legacy_names' if evidence['binding_token']=='legacy' else 'explicit_uuid',
                identity_matches=True,route_matches=True)


def stable_review(read,guard,online,wait=time.sleep):
    guard()
    journal,evidence,snapshot,sources=read()
    result=assess(journal,evidence,snapshot)
    # No implication that 30 seconds proves the absence of a later reload.
    wait(30)
    guard()
    online(evidence['route'])
    second=read()
    if second!=(journal,evidence,snapshot,sources):
        raise ValueError('review_state_changed')
    guard()
    return result


def native_review():
    native_backend.native_preflight()
    state=native_backend.STATE
    path=state/'recovery.json'
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as lease:
        def guard():
            lease()
            if mg.running():
                raise ValueError('service_running')
            sqm.require_no_reload(state)
            sqm.require_setup_finalized(state)
            for name in ('upgrade-pending.json','install-resume.json','broker-pending.json'):
                if os.path.lexists(state/name):
                    raise ValueError('pending_transaction')
        guard()
        rc=mg.read_rc()
        if mg.custom_rc_options(rc):
            raise ValueError('custom_rc_options')
        values=mg.service_settings(rc)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        token=sqm.configure_binding(state)
        selected=sqm.binding_rules(sqm.BINDING) if sqm.BINDING else None
        def read():
            journal=sqm.read_recovery(path)
            sources=upgrade.resume_config(Path('/'))
            if sources[upgrade.RC]!=mg.revision(rc):
                raise ValueError('settings_changed')
            data=sqm.config_bytes()
            live=sqm.collect_inventory(values['interface'],selected)
            if not live.get('ready'):
                raise ValueError('inventory_not_ready')
            sqm.IFACE=live['interface']
            route=sqm.route_identity()
            evidence=sqm.reload_evidence(data,live,sqm.BINDING,route)
            snapshot=sqm.snapshot()
            if (sqm.config_bytes()!=data or sqm.route_identity()!=route or
                    sqm.binding_token(sqm.load_binding(state/'binding.json'))!=token or
                    sqm.read_recovery(path)!=journal or upgrade.resume_config(Path('/'))!=sources):
                raise ValueError('observation_changed')
            return journal,evidence,snapshot,sources
        return stable_review(read,guard,sqm.verify_online)


def main():
    row=dict(schema=1,ok=False,authorization=False,journal_changed=False,
             shaper_written=False,service_started=False)
    try:
        if sys.argv[1:]:
            raise ValueError('no_arguments_supported')
        row.update(native_review())
        row['ok']=True
        row['state']='external_configured_rates_reviewed'
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        row['state']='review_required'
        codes={'unsettled_or_unknown_receipt','route_binding_or_targets_changed',
               'native_identity_changed','snapshot_not_configured_rates',
               'normal_recovery_still_applicable','review_state_changed','service_running',
               'pending_transaction','custom_rc_options','settings_changed',
               'inventory_not_ready','observation_changed','no_arguments_supported'}
        row['reason']=str(exc) if str(exc) in codes else 'native_verification_refused'
    row['note']='Stopped review only; lock files may be opened/created, no journal or shaper changes. Matching persistent rates do not identify the initiating process.'
    print(json.dumps(row,sort_keys=True,indent=2))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

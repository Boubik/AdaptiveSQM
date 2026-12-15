#!/usr/bin/env python3
"""Stopped recovery review: current configured pair vs an old settled journal.

Default is read-only. Explicit token-confirmed retirement archives the old
journal without writing rates or starting the service; no reload attribution.
Takes cooperating lifecycle locks and performs extra read-only ICMP probes.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import management as mg
import identity_system
import native_backend
import upgrade


def assess(journal,evidence,snapshot,*,changed_route=False):
    """A settled external reset can be reviewed, not automatically adopted."""
    required={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
    if (set(journal)-required-{'suspended','boot_epoch'} or not required<=set(journal) or
            journal.get('suspended',False) is not False or len(journal['allowed'])!=1):
        raise ValueError('unsettled_or_unknown_receipt')
    route_matches=journal['route']==evidence['route']
    if ((not route_matches and not changed_route) or
            journal['binding_token']!=evidence['binding_token'] or
            journal['probe_targets']!=evidence['probe_targets']):
        raise ValueError('route_binding_or_targets_changed')
    if sqm.normalized((snapshot[0],snapshot[2]))!=journal['identity']:
        raise ValueError('native_identity_changed')
    current=list(snapshot[1])
    if [sqm.creation_rate(v) for v in current]!=[sqm.creation_rate(v) for v in evidence['rates_mbps']]:
        raise ValueError('snapshot_not_configured_rates')
    if changed_route:
        # Explicit review only: no adoption of adapted live rates across WAN
        # epochs. Require saved UUID binding and the original initial pair.
        if (route_matches or type(journal['binding_token']) is not str or
                not re.fullmatch(r'[0-9a-f]{64}',journal['binding_token']) or
                any(type(v) is not str or not re.fullmatch(r'[0-9a-f]{64}',v)
                    for v in (journal['route'],evidence['route']))):
            raise ValueError('changed_route_review_requires_new_route_and_uuid_binding')
        if not sqm.same_rates(current,journal['initial']):
            raise ValueError('changed_route_requires_original_configured_rates')
        return dict(initial_mbps=journal['initial'],last_authorized_mbps=journal['allowed'][0],
                    configured_mbps=evidence['rates_mbps'],current_mbps=current,
                    interface=evidence['interface'],binding_policy='explicit_uuid',
                    identity_matches=True,route_matches=False,recovery_kind='changed_route_initial')
    settled=sqm.same_rates(current,journal['allowed'][0])
    if settled and not sqm.same_rates(current,journal['initial']):
        raise ValueError('normal_recovery_still_applicable')
    return dict(initial_mbps=journal['initial'],last_authorized_mbps=journal['allowed'][0],
                configured_mbps=evidence['rates_mbps'],current_mbps=current,
                interface=evidence['interface'],binding_policy='legacy_names' if evidence['binding_token']=='legacy' else 'explicit_uuid',
                identity_matches=True,route_matches=True,
                recovery_kind='settled_initial' if settled else 'external_reset')


def review_token(observation):
    return hashlib.sha256(json.dumps(observation,sort_keys=True,separators=(',',':'),
                                    allow_nan=False).encode()).hexdigest()


def stable_review(read,guard,online,wait=time.sleep,*,retire=None,changed_route=False):
    guard()
    journal,evidence,snapshot,sources=read()
    result=assess(journal,evidence,snapshot,changed_route=changed_route)
    # No implication that 30 seconds proves the absence of a later reload.
    wait(30)
    guard()
    online(evidence['route'])
    second=read()
    if second!=(journal,evidence,snapshot,sources):
        raise ValueError('review_state_changed')
    guard()
    token=review_token(second)
    result['confirmation_token']=token
    if retire is not None:
        result['archive']=retire(second,token)
    return result


def sync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def retire_reviewed(state,observation,token,confirmation,read,guard,*,changed_route=False):
    """Durable private archive first, then remove only the reviewed active receipt.

    An interruption before removal retains the active receipt and may leave an
    extra archive. Failure after removal leaves the durable archive. No rate
    restore, activation, or automatic retry. All lifecycle locks remain held.
    """
    if (type(confirmation) is not str or not re.fullmatch(r'[0-9a-f]{64}',confirmation) or
            token!=confirmation or review_token(observation)!=token):
        raise ValueError('confirmation_changed')
    state=Path(state)
    path=state/'recovery.json'
    journal,evidence,snapshot,sources=observation
    kind=assess(journal,evidence,snapshot,changed_route=changed_route)['recovery_kind']
    guard()
    if read()!=observation:
        raise ValueError('review_state_changed')
    # A fresh private directory prevents overwriting any existing archive.
    archive=Path(tempfile.mkdtemp(prefix='recovery-retired-',dir=state))
    sync_directory(state)
    sqm.atomic_json(archive/'recovery.json',journal)
    metadata=dict(schema=1,confirmation_token=token,
        reason=('administrator_accepted_changed_route_initial' if kind=='changed_route_initial'
                else 'administrator_accepted_settled_initial' if kind=='settled_initial'
                else 'administrator_accepted_configured_rates'),evidence=evidence,
        retired_at=time.time(),automatic=False)
    sqm.atomic_json(archive/'review.json',metadata)
    if (sqm.read_recovery(archive/'recovery.json')!=journal or
            sqm.bounded_private_json(archive/'review.json',131072)!=metadata):
        raise ValueError('archive_verification_failed')
    sync_directory(archive)
    guard()
    if read()!=observation or sqm.read_recovery(path)!=journal:
        raise ValueError('review_state_changed')
    guard()
    # The only active-state mutation; no old rates are written.
    path.unlink()
    sync_directory(state)
    return archive.name


def native_review(confirmation=None,*,changed_route=False):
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
        if mg.diagnostic_rc_options(rc):
            raise ValueError('custom_rc_options')
        values=mg.service_settings(rc)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        token=sqm.configure_binding(state)
        selected=sqm.binding_rules(sqm.BINDING) if sqm.BINDING else None
        system=identity_system.System()
        def config():
            system.records()
            return system.config
        gate=native_backend.FirewallEpoch() if changed_route else None
        def read_under_lease(stamp=None):
            journal=sqm.read_recovery(path)
            sources=upgrade.resume_config(Path('/'))
            if sources[upgrade.RC]!=mg.revision(rc):
                raise ValueError('settings_changed')
            data=config()
            live=sqm.collect_inventory(values['interface'],selected)
            if not live.get('ready'):
                raise ValueError('inventory_not_ready')
            sqm.IFACE=live['interface']
            route=sqm.route_identity()
            evidence=sqm.reload_evidence(data,live,sqm.BINDING,route)
            snapshot=sqm.snapshot()
            if gate is not None:
                # Fresh quorum on the newly observed route under the vendor
                # boundary, never from the old receipt or GUI telemetry.
                sqm.verify_online(route)
                if sqm.snapshot()!=snapshot:
                    raise ValueError('observation_changed')
            if (config()!=data or sqm.route_identity()!=route or
                    sqm.binding_token(sqm.load_binding(state/'binding.json'))!=token or
                    sqm.read_recovery(path)!=journal or upgrade.resume_config(Path('/'))!=sources):
                raise ValueError('observation_changed')
            if gate is not None:
                sources=dict(sources,vendor_generation=stamp)
            return journal,evidence,snapshot,sources
        def read():
            if gate is None:
                return read_under_lease()
            with gate.hold() as stamp:
                return read_under_lease(stamp)
        def retire(observation,token):
            if gate is None:
                return retire_reviewed(state,observation,token,confirmation,read,guard)
            # Pin the generation from the confirmed observation and keep
            # the shared vendor lease through the final archive/unlink.
            # The 30-second quiet interval happens OUTSIDE this lease.
            with gate.hold(observation[3]['vendor_generation']) as stamp:
                return retire_reviewed(state,observation,token,confirmation,
                    lambda:read_under_lease(stamp),guard,changed_route=True)
        return stable_review(read,guard,sqm.verify_online,
                             retire=retire if confirmation is not None else None,changed_route=changed_route)


def main():
    row=dict(schema=1,ok=False,authorization=False,journal_changed=False,
             shaper_written=False,service_started=False)
    try:
        args=sys.argv[1:]
        changed_route=bool(args and args[0]=='--changed-route')
        if changed_route:
            args=args[1:]
        confirmation=None
        if args:
            if len(args)!=2 or args[0]!='--retire-confirmed' or not re.fullmatch(r'[0-9a-f]{64}',args[1]):
                raise ValueError('invalid_arguments')
            confirmation=args[1]
        row.update(native_review(confirmation,changed_route=changed_route))
        row['ok']=True
        row['journal_changed']=confirmation is not None
        if row['recovery_kind']=='changed_route_initial':
            row['state']='changed_route_session_retired' if confirmation is not None else 'changed_route_initial_reviewed'
        elif row['recovery_kind']=='settled_initial':
            row['state']='settled_session_retired' if confirmation is not None else 'settled_initial_rates_reviewed'
        else:
            row['state']='external_session_retired' if confirmation is not None else 'external_configured_rates_reviewed'
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        row['state']='review_required'
        codes={'unsettled_or_unknown_receipt','route_binding_or_targets_changed',
               'native_identity_changed','snapshot_not_configured_rates',
               'normal_recovery_still_applicable','review_state_changed','service_running',
               'pending_transaction','custom_rc_options','settings_changed',
               'inventory_not_ready','observation_changed','invalid_arguments',
               'confirmation_changed','archive_verification_failed',
               'changed_route_review_requires_new_route_and_uuid_binding',
               'changed_route_requires_original_configured_rates'}
        row['reason']=str(exc) if str(exc) in codes else 'native_verification_refused'
    if '--retire-confirmed' in sys.argv[1:]:
        if not row['ok']:
            row['journal_changed']=None
        row['note']='Explicit stopped retirement only; no shaper writes or service start. On failure inspect active receipt and private archives before retry.'
    else:
        row['note']='Stopped review only; token pins current evidence, not proof of reload. No journal or shaper changes; lock files may be created.'
    print(json.dumps(row,sort_keys=True,indent=2))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

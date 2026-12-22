#!/usr/bin/env python3
"""Root-only, stopped, explicit promotion of scoped settled rates.

Default is a read-only preview. --save-confirmed TOKEN only saves the two
bound pipe bandwidths in the native model; it does not apply/reload or start.
No automatic promotion, IPFW write, recovery retirement or checkpoint rewrite.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import launch_identity
import management as mg
import native_backend
import supervised_runtime as runtime
import upgrade


def effective_config(values,interface,token):
    return runtime.Config(interface,token,sqm.probe_targets(values['probe_targets']),
        tuple(sqm.parse_floor(values['min_'+d]) for d in ('down','up')),
        tuple(sqm.parse_floor(values['max_'+d]) if values['max_'+d] else None
              for d in ('down','up')),sqm.profile_thresholds(values['profile']),None).validate()


def promotion(checkpoint,config,data,binding,live):
    """Only exact, unexpired entries accepted by the runtime checkpoint."""
    p=checkpoint.policy
    target=checkpoint.target()
    if not checkpoint.writable or target==p.rates:
        raise ValueError('no_matching_changed_operating_rates')
    if sqm.configured_binding_rates(sqm.persistent_shaper(data),binding)!=p.rates:
        raise ValueError('configured_pair_changed')
    signature,rates=broker_evidence.snapshot_fields(live)
    if rates!=p.rates:
        raise ValueError('live_pair_changed')
    config.bounds(target)
    spec=dict(schema=1,config_sha256=hashlib.sha256(data).hexdigest(),
              binding=binding,before_kbit=list(p.rates),after_kbit=list(target))
    # Token pins source, route, native signature, original/target and exact
    # per-direction checkpoint timestamps. Never export private scope/route.
    proof=dict(spec=spec,scope=checkpoint.scope,entries=checkpoint.entries,
               route=p.route,signature=signature)
    token=broker_evidence.fingerprint(proof)
    return spec,token


def expected_scope(data,spec):
    root=ET.fromstring(data)
    for i,pair in enumerate(spec['binding']['pairs']):
        if spec['before_kbit'][i]==spec['after_kbit'][i]:
            continue
        nodes=[n for n in root.findall('./OPNsense/TrafficShaper/pipes/pipe')
               if n.get('uuid','').lower()==pair['pipe_uuid']]
        if len(nodes)!=1 or len(nodes[0].findall('bandwidth'))!=1 or len(nodes[0].findall('bandwidthMetric'))!=1:
            raise ValueError('pipe_shape_changed')
        nodes[0].find('bandwidth').text=str(spec['after_kbit'][i])
        nodes[0].find('bandwidthMetric').text='Kbit'
    return sqm.runtime_shaper_scope_tree(root,spec['binding'])[0]


def save_native(spec):
    result=subprocess.run(['/usr/local/bin/php',str(ROOT/'scripts/native_operating_save.php')],
        input=json.dumps(spec),text=True,capture_output=True,timeout=20,check=False)
    if result.returncode!=0 or json.loads(result.stdout)!={'status':'saved'}:
        raise ValueError('native_save_uncertain')


def commit_review(first,confirmation,read,guard,*,save=save_native,
                  fetch_config=sqm.config_bytes,snapshot=sqm.snapshot):
    spec,token,data,live=first
    if confirmation!=token:
        raise ValueError('confirmation_changed')
    expected=expected_scope(data,spec)
    guard()
    if read()!=first:
        raise ValueError('observation_changed')
    # Native adapter locks and checks the FULL config hash again.
    # A failure after the save attempt is uncertain, not replayable.
    try:
        save(spec)
        saved=fetch_config()
        if (sqm.runtime_shaper_scope(saved,spec['binding'])[0]!=expected or
                sqm.configured_binding_rates(sqm.persistent_shaper(saved),spec['binding'])!=
                tuple(spec['after_kbit']) or snapshot()!=live):
            raise ValueError('native_save_uncertain')
        guard()
    except Exception as exc:
        raise ValueError('native_save_uncertain') from exc


def native_review(confirmation=None):
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as lease:
        def guard():
            lease()
            mg.stopped_clean(state)
            native_backend.lifecycle_guard()
        binding_token=sqm.configure_binding(state)
        guard()
        rc=mg.read_rc()
        values=mg.service_settings(rc)
        if (mg.diagnostic_rc_options(rc) or values['enable']!='NO' or values['active']!='YES' or
                mg.parse_rc(rc).get('adaptive_sqm_runtime')!='isolated'):
            raise ValueError('requires_stopped_isolated_autostart_disabled')
        rc_digest=mg.revision(rc)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        binding=sqm.BINDING
        gate=native_backend.FirewallEpoch()
        with launch_identity.authorized_identity(
                configuration_scope=lambda root:sqm.runtime_shaper_scope_tree(root,binding),
                scope_from_tree=True) as (_,__,identity), gate.hold():
            inventory=sqm.collect_inventory(values['interface'],sqm.binding_rules(binding))
            if not inventory.get('ready'):
                raise ValueError('inventory_not_ready')
            sqm.IFACE=inventory['interface']
            config=effective_config(values,sqm.IFACE,binding_token)
            def source():
                guard()
                own_rc=upgrade.digest(upgrade.existing(Path('/')/upgrade.RC))
                if own_rc!=rc_digest or mg.read_rc()!=rc:
                    raise ValueError('settings_changed')
                return runtime.runtime_source_fingerprint(identity(),own_rc,
                    sqm.binding_token(sqm.load_binding(state/'binding.json')),config)
            reader=broker_evidence.Reader(source,lambda:sqm.snapshot(persistent_reader=identity.persistent),
                sqm.route_identity,sqm.verify_online)
            def read():
                data=sqm.config_bytes()
                evidence=reader.collect()
                live=reader.snapshot()
                signature,rates=broker_evidence.snapshot_fields(live)
                if (evidence.identity!=broker_evidence.fingerprint([reader.source,signature]) or
                        rates!=evidence.rates):
                    raise ValueError('observation_changed')
                configured=sqm.reload_evidence(data,
                    sqm.collect_inventory(config.interface,sqm.binding_rules(binding)),binding,evidence.route)
                if tuple(sqm.creation_rate(v) for v in configured['rates_mbps'])!=rates:
                    raise ValueError('configured_pair_changed')
                floors,caps=config.bounds(rates)
                p=broker_policy.Policy('a'*64,evidence.identity,evidence.route,rates,floors,caps)
                checkpoint=runtime.OperatingCheckpoint(state/'operating-rates.json',p,reader.source)
                spec,token=promotion(checkpoint,config,data,binding,live)
                if (reader.sources()!=reader.source or reader.route()!=evidence.route or
                        reader.snapshot()!=live or sqm.config_bytes()!=data):
                    raise ValueError('observation_changed')
                return spec,token,data,live
            first=read()
            if read()!=first:
                raise ValueError('observation_changed')
            spec,token,data,live=first
            out=dict(configured_mbps=[v/1000 for v in spec['before_kbit']],
                     proposed_mbps=[v/1000 for v in spec['after_kbit']],
                     interface=config.interface,confirmation_token=token,
                     state='preview',config_saved=False,apply_required=False)
            if confirmation is not None:
                commit_review(first,confirmation,read,guard)
                out.update(state='saved_apply_required',config_saved=True,apply_required=True)
            return out


def main():
    args=sys.argv[1:]
    result=dict(schema=1,ok=False,service_started=False,shaper_written=False,
                config_saved=False,apply_required=False)
    try:
        if args and (len(args)!=2 or args[0]!='--save-confirmed' or not re.fullmatch(r'[0-9a-f]{64}',args[1])):
            raise ValueError('invalid_arguments')
        result.update(native_review(args[1] if args else None))
        result['ok']=True
    except (OSError,ValueError,TypeError,RuntimeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        # Never display raw config text, subprocess stderr, routes or paths.
        codes={'invalid_arguments','requires_stopped_isolated_autostart_disabled',
            'no_matching_changed_operating_rates','configured_pair_changed','live_pair_changed',
            'inventory_not_ready','observation_changed','settings_changed','confirmation_changed',
            'native_save_uncertain','pipe_shape_changed'}
        code=str(exc)
        result.update(state='review_required',reason=code if code in codes else 'preflight_refused')
        if code=='native_save_uncertain':
            result.update(config_saved=None,apply_required=None)
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 1


if __name__=='__main__':
    sys.exit(main())

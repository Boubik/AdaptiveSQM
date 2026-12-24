#!/usr/bin/env python3
"""Root-only, stopped, explicit promotion of scoped settled rates.

Default is a read-only preview. --save-confirmed TOKEN only saves the two
bound pipe bandwidths in the native model; it does not apply/reload or start.
A durable reload handoff prevents startup until explicit verified reconciliation.
Explicit --auto-after-stop opts into one guarded save. Only the session-bound
service Stop path can also apply, with separate permission. Never restart.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent if HERE.name=='scripts' else HERE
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


def target_scope(root,binding):
    """Only promotion targets ignore the model's generated save timestamp."""
    model=root.find('./OPNsense/TrafficShaper')
    if model is not None and model.get('version')=='1.0.3' and 'persisted_at' in model.attrib:
        if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,9})?',model.get('persisted_at')):
            raise ValueError('promotion_anchor_changed')
        del model.attrib['persisted_at']
    return sqm.runtime_shaper_scope_tree(root,binding)[0]


def legacy_scope_matches(root,receipt,directory=Path('/conf/backup')):
    """RC1/2 pinned the previous timestamp in the target hash. Only recover
    that one attribute from a matching backup. Never restore backup XML."""
    import stat
    model=root.find('./OPNsense/TrafficShaper')
    if model is None or model.get('version')!='1.0.3':
        return False
    try:
        paths=sorted((p for p in directory.iterdir() if re.fullmatch(
            r'config-[0-9]+(?:\.[0-9]+)?\.xml',p.name)),reverse=True)[:8]
    except OSError:
        return False
    for path in paths:
        try:
            with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
                info=os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size>sqm.CONFIG_LIMIT:
                    continue
                old=sqm._parse_shaper_config(f.read(sqm.CONFIG_LIMIT+1))
            old_hash,persistent=sqm.runtime_shaper_scope_tree(old,receipt['binding'])
            if (old_hash!=receipt['before_scope'] or
                    sqm.configured_binding_rates(persistent,receipt['binding'])!=tuple(receipt['before_kbit'])):
                continue
            stamp=old.find('./OPNsense/TrafficShaper').get('persisted_at')
            if stamp is None:
                return False
            model.set('persisted_at',stamp)
            return sqm.runtime_shaper_scope_tree(root,receipt['binding'])[0]==receipt['after_scope']
        except (OSError,ValueError,RecursionError):
            continue
    return False


def expected_scope(data,spec):
    root=sqm._parse_shaper_config(data)
    for i,pair in enumerate(spec['binding']['pairs']):
        if spec['before_kbit'][i]==spec['after_kbit'][i]:
            continue
        nodes=[n for n in root.findall('./OPNsense/TrafficShaper/pipes/pipe')
               if n.get('uuid','').lower()==pair['pipe_uuid']]
        if len(nodes)!=1 or len(nodes[0].findall('bandwidth'))!=1 or len(nodes[0].findall('bandwidthMetric'))!=1:
            raise ValueError('pipe_shape_changed')
        nodes[0].find('bandwidth').text=str(spec['after_kbit'][i])
        nodes[0].find('bandwidthMetric').text='Kbit'
    return target_scope(root,spec['binding'])


def check_native_root():
    try:
        result=subprocess.run(['/usr/local/bin/php',str(HERE/'native_operating_save.php'),'--check-root'],
            stdin=subprocess.DEVNULL,capture_output=True,timeout=5,check=False)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError('php_root_unverified') from exc
    if result.returncode!=0 or result.stdout:
        raise ValueError('php_root_unverified')


def save_native(spec):
    result=subprocess.run(['/usr/local/bin/php',str(HERE/'native_operating_save.php')],
        input=json.dumps(spec),text=True,capture_output=True,timeout=20,check=False)
    if result.returncode!=0 or json.loads(result.stdout)!={'status':'saved'}:
        raise ValueError('native_save_uncertain')


def promotion_receipt(first,rc_revision,interface):
    spec,token,data,live,route=first
    signature,rates=broker_evidence.snapshot_fields(live)
    if rates!=tuple(spec['before_kbit']):
        raise ValueError('live_pair_changed')
    return dict(schema=1,kind='operating_promotion',binding=spec['binding'],
                before_kbit=spec['before_kbit'],after_kbit=spec['after_kbit'],
                before_scope=sqm.runtime_shaper_scope(data,spec['binding'])[0],
                after_scope=expected_scope(data,spec),route=route,signature=signature,
                interface=interface,rc_revision=rc_revision,review_token=token)


def validate_receipt(row):
    return sqm.validate_promotion_receipt(row)


def pending_observation(receipt,data,live,route,binding,rc_revision,interface):
    """Classify exact original/target anchors, never infer a native reload."""
    r=validate_receipt(receipt)
    signature,rates=broker_evidence.snapshot_fields(live)
    if (binding!=r['binding'] or route!=r['route'] or signature!=r['signature'] or
            interface!=r['interface'] or rc_revision!=r['rc_revision']):
        raise ValueError('promotion_identity_changed')
    scope,persistent=sqm.runtime_shaper_scope(data,binding)
    configured=sqm.configured_binding_rates(persistent,binding)
    before,after=tuple(r['before_kbit']),tuple(r['after_kbit'])
    if scope==r['before_scope'] and configured==before and rates==before:
        outcome='original_anchor_verified'
    elif configured==after and rates in (before,after):
        root=sqm._parse_shaper_config(data)
        if (target_scope(root,binding)!=r['after_scope'] and scope!=r['after_scope'] and
                not legacy_scope_matches(root,r)):
            raise ValueError('promotion_anchor_changed')
        outcome='saved_apply_required' if rates==before else 'promoted_anchor_verified'
    else:
        raise ValueError('promotion_anchor_changed')
    # The completion token also pins current full configuration bytes. An
    # unrelated concurrent save invalidates the preview, not the receipt.
    token=broker_evidence.fingerprint([r,hashlib.sha256(data).hexdigest(),live,outcome])
    return dict(state=outcome,configured_mbps=[v/1000 for v in configured],
                live_mbps=[v/1000 for v in rates],confirmation_token=token,
                apply_required=outcome=='saved_apply_required',
                config_saved=outcome!='original_anchor_verified',handoff_pending=True)


def commit_review(first,confirmation,read,guard,*,path,rc_revision,interface,
                  save=save_native,observe_after,reserve=None):
    spec,token,data,live,route=first
    if confirmation!=token:
        raise ValueError('confirmation_changed')
    receipt=validate_receipt(promotion_receipt(first,rc_revision,interface))
    guard()
    if read()!=first:
        raise ValueError('observation_changed')
    # Durable before dispatch: even a killed PHP process leaves a startup
    # blocker. Never replace a foreign handoff or retry a possible save.
    if os.path.lexists(path):
        raise ValueError('promotion_handoff_pending')
    if reserve is not None:
        reserve(spec)
    sqm.atomic_json(path,receipt)
    try:
        guard(receipt)
        save(spec)
        after=observe_after(receipt)
        if after['state'] not in ('saved_apply_required','promoted_anchor_verified'):
            raise ValueError('native_save_uncertain')
        guard(receipt)
        return after
    except Exception as exc:
        raise ValueError('native_save_uncertain') from exc


APPLY_STEPS=(('template','reload','OPNsense/Shaper'),
             ('template','reload','OPNsense/IPFW'),('shaper','reload'),('ipfw','reload'))


def apply_saved(saved,read,check,finish):
    """Only invoked inline after a new successful save. No replay from disk."""
    if saved['state']=='saved_apply_required':
        if read()!=saved:
            raise ValueError('observation_changed')
        for index,step in enumerate(APPLY_STEPS):
            check()
            try:
                result=subprocess.run(['/usr/local/sbin/configctl',*step],stdin=subprocess.DEVNULL,
                                      capture_output=True,text=True,timeout=6,close_fds=True)
                if result.returncode or result.stdout.strip()!='OK':
                    raise ValueError('unexpected_response')
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                raise ValueError('apply_uncertain_'+str(index)) from exc
    elif saved['state']!='promoted_anchor_verified':
        raise ValueError('promotion_anchor_changed')
    check()
    applied=read()
    if applied['state']!='promoted_anchor_verified':
        raise ValueError('apply_uncertain')
    return finish(applied['confirmation_token'])


def finish_review(path,receipt,confirmation,read,guard):
    first=read()
    if first['state'] not in ('original_anchor_verified','promoted_anchor_verified'):
        raise ValueError('promotion_apply_required')
    if confirmation!=first['confirmation_token']:
        raise ValueError('confirmation_changed')
    guard(receipt)
    if read()!=first:
        raise ValueError('observation_changed')
    guard(receipt)
    path.unlink()
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return dict(first,state='handoff_completed',handoff_pending=False,
                resolved_anchor=first['state'])

def stable_stop(status,stop,history,spec,now,last=None):
    """Additional vetoes only. The scoped checkpoint remains mandatory."""
    session=status.get('runtime_session')
    pid=status.get('supervisor_pid')
    stamp=status.get('updated_at')
    if (not broker_policy.token(session) or type(pid) is not int or pid<=1 or
            status.get('phase')!='stopped' or status.get('runtime')!='isolated' or
            status.get('mode')!='active' or status.get('version')!=sqm.VERSION or
            type(stamp) not in (int,float) or not 0<=now-stamp<=300 or
            stop.get('runtime_session')!=session or stop.get('version')!=sqm.VERSION or
            stop.get('supervisor_pid')!=pid or stop.get('event')!='supervisor_finished' or
            stop.get('outcome')!='stopped' or stop.get('requested_stop') is not True or
            stop.get('fault') is not False or stop.get('reason')!='sigterm' or
            type(stop.get('worker_status')) is not int or stop['worker_status']!=0):
        raise ValueError('recent_clean_stop_required')
    if last is not None:
        if (type(last) is not dict or set(last)!={'session','attempted_at'} or
                not broker_policy.token(last['session']) or last['session']==session or
                type(last['attempted_at']) not in (int,float) or
                not 0<=last['attempted_at']<=now-86400):
            raise ValueError('automatic_save_cooldown')
    before,after=spec['before_kbit'],spec['after_kbit']
    if not any(abs(x-y)*100>=3*x for x,y in zip(before,after)):
        raise ValueError('change_below_threshold')
    target=[v/1000 for v in after]
    if len(history)!=16:
        raise ValueError('stable_history_required')
    prev=None
    for row in history:
        at=row.get('updated_at')
        agg=row.get('aggregate')
        if (row.get('version')!=sqm.VERSION or row.get('supervisor_pid')!=pid or
                row.get('mode')!='apply_service' or row.get('baseline_ready') is not True or
                row.get('probe_quorum') is not True or row.get('limit_mbps')!=target or
                type(at) not in (int,float) or not 0<=stamp-at<=1200 or
                (prev is not None and not 55<=at-prev<=75) or
                type(agg) is not dict or agg.get('limit_min_mbps')!=target or
                agg.get('limit_max_mbps')!=target or type(agg.get('samples')) is not int or
                not 40<=agg['samples']<=80):
            raise ValueError('stable_history_required')
        prev=at
    if stamp-prev>90 or prev-history[0]['updated_at']<900:
        raise ValueError('stable_history_required')
    return session


def automatic_check(state,spec,*,reserve=False):
    path=state/'last-operating-attempt.json'
    try:
        last=sqm.bounded_private_json(path,1024)
        if last is None:
            raise ValueError('automatic_save_cooldown')
    except FileNotFoundError:
        last=None
    now=time.time()
    session=stable_stop(sqm.bounded_private_json(state/'status.json',16384),
        sqm.bounded_private_json(state/'last-isolated-stop.json',4096),
        sqm.read_history(state,16),spec,now,last)
    if reserve:
        # Charge before dispatch. Interrupted attempts never cause a retry loop.
        sqm.atomic_json(path,dict(session=session,attempted_at=now))
    return session


def native_review(confirmation=None,*,pending=False,automatic=None,stop_session=None,policy_revision=None):
    if automatic is not None and (automatic not in ('check','save') or pending or confirmation is not None):
        raise ValueError('invalid_arguments')
    native_backend.native_preflight()
    state=native_backend.STATE
    path=state/sqm.RELOAD_RECEIPT
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as lease:
        receipt=validate_receipt(sqm.bounded_private_json(path,16384)) if pending else None
        def guard(expected=receipt):
            lease()
            mg.stopped_clean(state,expected_reload=expected)
            native_backend.lifecycle_guard(expected_reload=expected)
        binding_token=sqm.configure_binding(state)
        guard()
        rc=mg.read_rc()
        if stop_session is not None and (automatic!='save' or not mg.policy_view(state,rc)['active'] or
                mg.policy_view(state,rc)['revision']!=policy_revision):
            raise ValueError('stop_policy_changed')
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
                scope_from_tree=True) as (_,__,identity):
            with gate.hold():
                inventory=sqm.collect_inventory(values['interface'],sqm.binding_rules(binding))
                if not inventory.get('ready'):
                    raise ValueError('inventory_not_ready')
                sqm.IFACE=inventory['interface']
                config=effective_config(values,sqm.IFACE,binding_token)
            def stable_settings():
                own_rc=upgrade.digest(upgrade.existing(Path('/')/upgrade.RC))
                if own_rc!=rc_digest or mg.read_rc()!=rc:
                    raise ValueError('settings_changed')
                return own_rc
            def source():
                guard()
                return runtime.runtime_source_fingerprint(identity(),stable_settings(),
                    sqm.binding_token(sqm.load_binding(state/'binding.json')),config)
            def observe(expected,*,fresh_identity=True):
                # Before and after native model save the filter lock is held
                # only for observation, never while PHP takes Config::lock.
                with gate.hold():
                    guard(expected)
                    stable_settings()
                    data=sqm.config_bytes()
                    if fresh_identity:
                        reader=broker_evidence.Reader(source,lambda:sqm.snapshot(persistent_reader=identity.persistent),
                            sqm.route_identity,sqm.verify_online)
                        evidence=reader.collect()
                        live=reader.snapshot()
                        sig,rates=broker_evidence.snapshot_fields(live)
                        if (evidence.identity!=broker_evidence.fingerprint([reader.source,sig]) or
                                rates!=evidence.rates):
                            raise ValueError('observation_changed')
                        route=evidence.route
                    else:
                        # Old source hash intentionally changes after save.
                        # No worker or native write is authorized by this read.
                        route=sqm.route_identity()
                        live=sqm.snapshot()
                        sqm.verify_online(route)
                        rates=broker_evidence.snapshot_fields(live)[1]
                    inventory=sqm.collect_inventory(config.interface,sqm.binding_rules(binding))
                    sqm.reload_evidence(data,inventory,binding,route,
                                        authorized_live_rates=tuple(v/1000 for v in rates))
                    result=pending_observation(expected,data,live,route,binding,rc_digest,config.interface)
                    if (sqm.snapshot()!=live or sqm.route_identity()!=route or sqm.config_bytes()!=data):
                        raise ValueError('observation_changed')
                    stable_settings()
                    guard(expected)
                    return result
            if pending:
                read=lambda:observe(receipt)
                out=read()
                if confirmation is not None:
                    with gate.hold():
                        out=finish_review(path,receipt,confirmation,read,guard)
                return out
            def read():
                with gate.hold():
                    reader=broker_evidence.Reader(source,lambda:sqm.snapshot(persistent_reader=identity.persistent),
                        sqm.route_identity,sqm.verify_online)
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
                    return spec,token,data,live,evidence.route
            first=read()
            if read()!=first:
                raise ValueError('observation_changed')
            spec,token,data,live,route=first
            out=dict(configured_mbps=[v/1000 for v in spec['before_kbit']],
                     proposed_mbps=[v/1000 for v in spec['after_kbit']],
                     interface=config.interface,confirmation_token=token,
                     state='preview',config_saved=False,apply_required=False,handoff_pending=False)
            if automatic is not None:
                session=automatic_check(state,spec)
                if stop_session is not None and session!=stop_session:
                    raise ValueError("stop_policy_changed")
                out.update(state='automatic_save_eligible',automatic=True)
                if automatic=='save':
                    confirmation=token
            if confirmation is not None:
                check_native_root()
                reserve=(lambda plan:automatic_check(state,plan,reserve=True)) if automatic=='save' else None
                saved=commit_review(first,confirmation,read,guard,path=path,
                    rc_revision=rc_digest,interface=config.interface,reserve=reserve,
                    observe_after=lambda r:observe(r,fresh_identity=False))
                out.update(saved)
                if stop_session is not None and mg.policy_view(state,rc)['auto_apply']:
                    # The receipt is already durable. Never dispatch under a filter
                    # lock or replay a step after timeout, death or partial Apply.
                    handoff=validate_receipt(promotion_receipt(first,rc_digest,config.interface))
                    pinned=sqm.config_bytes()
                    def check():
                        guard(handoff)
                        stable_settings()
                        policy=mg.policy_view(state,rc)
                        if (not policy['active'] or not policy['auto_apply'] or policy['revision']!=policy_revision or
                                sqm.config_bytes()!=pinned or sqm.binding_token(sqm.load_binding(state/'binding.json'))!=binding_token):
                            raise ValueError('settings_changed')
                    def verify():
                        check()
                        return observe(handoff,fresh_identity=False)
                    def finish(token):
                        with gate.hold():
                            return finish_review(path,handoff,token,verify,guard)
                    out.update(apply_saved(saved,verify,check,finish))
            return out

def main():
    args=sys.argv[1:]
    result=dict(schema=1,ok=False,service_started=False,shaper_written=False,
                config_saved=False,apply_required=False)
    try:
        if not args:
            result.update(native_review())
        elif args in (['--check-auto'],['--auto-after-stop']):
            result.update(native_review(automatic='check' if args==['--check-auto'] else 'save'))
        elif len(args)==3 and args[0]=='--service-stop' and all(broker_policy.token(v) for v in args[1:]):
            result.update(native_review(automatic='save',stop_session=args[1],policy_revision=args[2]))
        elif args==['--pending']:
            result.update(native_review(pending=True))
        elif (len(args)==2 and args[0] in ('--save-confirmed','--finish-confirmed') and
                re.fullmatch(r'[0-9a-f]{64}',args[1])):
            result.update(native_review(args[1],pending=args[0]=='--finish-confirmed'))
        else:
            raise ValueError('invalid_arguments')
        result['ok']=True
    except (OSError,ValueError,TypeError,RuntimeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        # Never display raw config text, subprocess stderr, routes or paths.
        codes={'php_root_unverified','apply_uncertain','apply_uncertain_0','apply_uncertain_1','apply_uncertain_2','apply_uncertain_3','recent_clean_stop_required','automatic_save_cooldown','change_below_threshold',
            'stable_history_required','invalid_arguments','requires_stopped_isolated_autostart_disabled',
            'no_matching_changed_operating_rates','configured_pair_changed','live_pair_changed',
            'inventory_not_ready','observation_changed','settings_changed','confirmation_changed',
            'native_save_uncertain','pipe_shape_changed','promotion_handoff_pending',
            'invalid_promotion_receipt','promotion_identity_changed','promotion_anchor_changed',
            'promotion_apply_required'}
        code=str(exc)
        result.update(state='review_required',reason=code if code in codes else 'preflight_refused')
        if code=='native_save_uncertain':
            result.update(config_saved=None,apply_required=None,handoff_pending=None)
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 1


if __name__=='__main__':
    sys.exit(main())

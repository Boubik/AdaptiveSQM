#!/usr/bin/env python3
"""Restricted management bridge for configd. rc.conf remains the sole settings source."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import adaptive_sqm as sqm
from sqm_controller import NO_GAIN_RETRY_INITIAL, NO_GAIN_RETRY_MAX

RC=Path('/etc/rc.conf.d/adaptive_sqm')
STATE=Path('/var/db/adaptive_sqm')
DEFAULTS=dict(enable='NO',active='NO',interface='auto',profile='performance',
    probe_targets=','.join(sqm.DEFAULT_TARGETS),snapshot_interval='1',
    min_down='auto',min_up='auto',max_down='',max_up='')
PREFIX='adaptive_sqm_'
# Only a plain rc fragment is editable. Do not interpret shell syntax here.
ASSIGN=re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=(?:"([A-Za-z0-9_.,/+-]*)"|([A-Za-z0-9_.,/+-]*))')

def read_rc(path=RC):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022 or info.st_nlink!=1 or info.st_size>32768:
            raise ValueError('Unsafe rc configuration file')
        data=stream.read(32769)
        if len(data)>32768:
            raise ValueError('Oversized rc configuration file')
        return data

def parse_rc(data):
    values={}
    if any(b<32 and b not in (9,10) or b==127 for b in data):
        raise ValueError('Unexpected control characters in rc configuration')
    for line in data.decode('utf-8').split('\n'):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        m=ASSIGN.fullmatch(line.strip())
        if not m or not m[1].startswith(PREFIX) or m[1] in values:
            raise ValueError('Custom or duplicate rc assignments require CLI management')
        values[m[1]]=m[2] if m[2] is not None else m[3]
    return values

def validate(values):
    if not isinstance(values,dict) or set(values)!=set(DEFAULTS):
        raise ValueError('Unexpected settings fields')
    if any(not isinstance(v,str) or len(v)>100 for v in values.values()):
        raise ValueError('Invalid settings values')
    for key in ('enable','active'):
        if values[key] not in ('YES','NO'): raise ValueError('Invalid '+key)
    if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',values['interface']):
        raise ValueError('Invalid interface')
    if values['profile'] not in sqm.PROFILES: raise ValueError('Invalid profile')
    if ','.join(sqm.probe_targets(values['probe_targets']))!=values['probe_targets']:
        raise ValueError('Use canonical comma-separated IPv4 addresses without spaces')
    if not re.fullmatch('[1-5]',values['snapshot_interval']): raise ValueError('Invalid snapshot interval')
    for direction in ('down','up'):
        floor=values['min_'+direction]
        cap=values['max_'+direction]
        for rate in (floor,cap):
            if rate not in ('auto','') and not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,3})?',rate):
                raise ValueError('Rates must be decimal Mbps with up to three decimal places')
        if floor=='': raise ValueError('Minimum requires auto or a rate')
        if cap=='auto': raise ValueError('Maximum requires blank or a rate')
        f=sqm.parse_floor(floor)
        c=sqm.parse_floor(cap) if cap else None
        if f is not None and c is not None and f>c:
            raise ValueError('Minimum exceeds maximum')
    return values

def rate_policy_info():
    """Read-only UI metadata; never part of a settings write payload."""
    return dict(automatic_max_mbps=sqm.TECH_MAX,
                no_gain_initial_seconds=NO_GAIN_RETRY_INITIAL,
                no_gain_max_seconds=NO_GAIN_RETRY_MAX,
                native_bandwidth_bits=32)


def settings(data):
    parsed=parse_rc(data)
    return validate({k:parsed.get(PREFIX+k,v) for k,v in DEFAULTS.items()})

def revision(data):
    return hashlib.sha256(data).hexdigest()

def render(data,values):
    validate(values)
    parse_rc(data)
    output=[]
    for line in data.decode('utf-8').split('\n'):
        m=ASSIGN.fullmatch(line.strip())
        if m and m[1].startswith(PREFIX) and m[1][len(PREFIX):] in DEFAULTS:
            continue
        output.append(line)
    output.extend(PREFIX+k+'="'+v+'"' for k,v in values.items())
    return ('\n'.join(output)+'\n').encode()

def replace_rc(path,data):
    fd,tmp=tempfile.mkstemp(prefix='.adaptive-sqm-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def run_service(action,timeout=45):
    if action not in ('onestatus','onestop','onestart','onedoctor'):
        raise ValueError('Unknown service operation')
    command=['/usr/sbin/service','adaptive_sqm',action]
    if action=='onestart':
        # daemon(8) may keep its inherited output descriptors open after
        # the rc command exits. Waiting for pipe EOF then times out even
        # when the worker is healthy. Runtime logs go to service.jsonl.
        return subprocess.run(command,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            text=True,timeout=timeout,close_fds=True)
    return subprocess.run(command,stdin=subprocess.DEVNULL,
        capture_output=True,text=True,timeout=timeout,close_fds=True)

def running():
    p=run_service('onestatus')
    if p.returncode==0: return True
    if p.returncode==1 and 'AdaptiveSQM is stopped' in p.stdout: return False
    raise RuntimeError('Service state uncertain; inspect CLI')

def recovery_pending(state):
    path=Path(state)/'recovery.json'
    return path.exists() or path.is_symlink()


def setup_state(state):
    """Receipt-only state, not a live shaper readiness assertion."""
    try:
        sqm.require_setup_finalized(state)
        return 'no_pending_receipt'
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,RecursionError):
        return 'setup_review_required'


NATIVE_INTERVALS={'startup_timeout':('120',5,600),'log_interval':('10',1,300)}
NATIVE_FIELDS=frozenset(DEFAULTS)|frozenset(NATIVE_INTERVALS)


def service_settings(data):
    """One validated representation for all supported service settings."""
    parsed=parse_rc(data)
    values=settings(data)
    extras={}
    for key,(default,lo,hi) in NATIVE_INTERVALS.items():
        value=parsed.get(PREFIX+key,default)
        if not re.fullmatch(r'[0-9]{1,3}',value) or not lo<=int(value)<=hi:
            raise ValueError('Unsupported service interval; review CLI configuration')
        extras[key]=str(int(value))
    return dict(values,**extras)


def native_values(values):
    return {key:('1' if value=='YES' else '0') if key in ('enable','active') else value
            for key,value in values.items()}


def native_settings(config):
    """Strict read-only decoder for the candidate MVC model; no defaults here."""
    root=config_root(config)
    models=root.findall('./OPNsense/AdaptiveSQM')
    if not models:
        if root.findall('.//AdaptiveSQM'):
            raise ValueError('Unexpected native settings location')
        return None
    if len(models)!=1 or len(root.findall('.//AdaptiveSQM'))!=1:
        raise ValueError('Ambiguous native settings model')
    model=models[0]
    if model.get('version')!='1.0.0' or set(model.attrib)-{'version','description'}:
        raise ValueError('Unsupported native settings model version or attributes')
    if (model.text or '').strip() or len(model)!=len(NATIVE_FIELDS) or {n.tag for n in model}!=NATIVE_FIELDS:
        raise ValueError('Incomplete or duplicate native settings fields')
    values={}
    for node in model:
        if len(node) or node.attrib or (node.tail or '').strip():
            raise ValueError('Unexpected native settings structure')
        value=node.text or ''
        if node.tag in ('enable','active'):
            if value not in ('0','1'): raise ValueError('Invalid native boolean')
            value='YES' if value=='1' else 'NO'
        values[node.tag]=value
    # Reuse the exact worker/management field validation, including
    # cross-field bounds and canonical IPv4 target checks.
    validate({k:values[k] for k in DEFAULTS})
    for key,(_,lo,hi) in NATIVE_INTERVALS.items():
        value=values[key]
        if not re.fullmatch(r'[0-9]{1,3}',value) or str(int(value))!=value or not lo<=int(value)<=hi:
            raise ValueError('Invalid native service interval')
    return values


def config_root(config):
    if (len(config)>sqm.CONFIG_LIMIT or b'\x00' in config or
            re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',config,re.I)):
        raise ValueError('Unsupported native configuration XML')
    try:
        root=ET.fromstring(config)
    except ET.ParseError as exc:
        raise ValueError('Invalid native configuration XML') from exc
    if root.tag!='opnsense' or len(root.findall('./OPNsense'))>1:
        raise ValueError('Unexpected native configuration root')
    return root


def diagnostic_rc_options(data):
    """Read-only diagnostics may inspect explicit isolated selection.

    Do not use for MVC roundtrip, editing or migration equivalence: runtime
    is not represented in that model and must never be silently discarded.
    """
    parsed=parse_rc(data)
    return (any(k[len(PREFIX):] not in NATIVE_FIELDS|{'python','runtime'} for k in parsed) or
            parsed.get(PREFIX+'python','/usr/local/bin/python3')!='/usr/local/bin/python3' or
            parsed.get(PREFIX+'runtime','legacy') not in ('legacy','isolated'))


def custom_rc_options(data):
    parsed=parse_rc(data)
    supported=NATIVE_FIELDS|{'python'}
    return (any(k[len(PREFIX):] not in supported for k in parsed) or
            parsed.get(PREFIX+'python','/usr/local/bin/python3')!='/usr/local/bin/python3')


def native_roundtrip(data,config):
    """Compare an existing model to legacy settings without selecting a source."""
    if custom_rc_options(data):
        raise ValueError('Custom rc options prevent equivalence verification')
    values=service_settings(data)
    native=native_settings(config)
    return dict(schema=1,state='absent' if native is None else 'equivalent' if native==values else 'different',
                differing_fields=[] if native is None else sorted(k for k in NATIVE_FIELDS if values[k]!=native[k]),
                rc_revision=revision(data),config_revision=revision(config),
                authoritative_source='rc.conf',cutover=False)


def migration_plan(data,config,state):
    """Root-only dry-run. No runtime configuration is read from the MVC model."""
    # Preserve all supported service arguments; never silently discard a
    # custom executable or unknown option when proposing a new settings source.
    values=service_settings(data)
    root=config_root(config)
    existing=root.findall('.//AdaptiveSQM')
    blockers=[]
    if existing: blockers.append('native_model_already_present')
    if custom_rc_options(data): blockers.append('custom_rc_options')
    if recovery_pending(state): blockers.append('recovery_pending')
    for name in ('upgrade-pending.json','install-resume.json'):
        p=Path(state)/name
        if p.exists() or p.is_symlink(): blockers.append('installer_pending'); break
    if sqm.reload_pending(state): blockers.append('reload_pending')
    if setup_state(state)!='no_pending_receipt': blockers.append('setup_review_required')
    # UUID binding and setup receipts remain separate state in this prototype.
    for name in ('binding.json','setup-receipt.json'):
        p=Path(state)/name
        if p.exists() or p.is_symlink():
            blockers.append('binding_or_receipt_migration_required')
            break
    proposed=native_values(values)
    return dict(schema=1,state='review_required' if blockers else 'preview_ready',
                source='rc.conf',target='//OPNsense/AdaptiveSQM',model_version='1.0.0',
                blockers=blockers,proposed=proposed,
                rc_revision=revision(data),config_revision=revision(config),
                note='Read-only prototype; rc.conf remains authoritative. No save, start or migration.')


PENDING_SETTINGS='pending-settings.json'


def sync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def validate_service_edit(data,values):
    service_settings(data)
    validate(values)
    if diagnostic_rc_options(data):
        raise ValueError('Custom service settings require CLI management')
    if parse_rc(data).get(PREFIX+'runtime','legacy')=='isolated' and (
            values['active']!='YES' or values['snapshot_interval']!='1'):
        raise ValueError('Isolated runtime requires active mode and a one-second interval')


def pending_settings(state,data):
    try:
        row=sqm.bounded_private_json(Path(state)/PENDING_SETTINGS,16384)
    except FileNotFoundError:
        return None
    if (type(row) is not dict or set(row)!={'schema','base','target','settings'} or
            type(row['schema']) is not int or row['schema']!=1 or
            any(type(row[k]) is not str or not re.fullmatch(r'[a-f0-9]{64}',row[k])
                for k in ('base','target'))):
        raise ValueError('Invalid pending settings receipt')
    validate_service_edit(data,row['settings'])
    current=revision(data)
    if current==row['target']:
        if settings(data)!=row['settings']:
            raise ValueError('Pending settings target mismatch')
    elif current!=row['base'] or revision(render(data,row['settings']))!=row['target']:
        raise ValueError('Pending settings conflict with rc configuration; review CLI')
    return row


def settings_view(state,data):
    row=pending_settings(state,data)
    return dict(settings=row['settings'] if row else settings(data),
                revision=row['target'] if row else revision(data),
                active_settings=settings(data),
                settings_pending=bool(row and revision(data)!=row['target']))


def edit_guard(state):
    sqm.require_no_reload(state)
    sqm.require_setup_finalized(state)
    for name in ('install-resume.json','upgrade-pending.json','broker-pending.json'):
        if os.path.lexists(Path(state)/name):
            raise ValueError('Incomplete transaction; review before saving')


def stage_settings(state,data,values):
    row=dict(schema=1,base=revision(data),target=revision(render(data,values)),
             settings=values)
    path=Path(state)/PENDING_SETTINGS
    sqm.atomic_json(path,row)
    if pending_settings(state,data)!=row:
        raise ValueError('Pending settings verification failed')
    return row


def commit_pending(state,rc,data,row):
    # Caller owns settings, supervisor and writer locks. The durable receipt
    # survives interruption before or after the atomic rc replacement.
    stopped_clean(state)
    edit_guard(state)
    if read_rc(rc)!=data or pending_settings(state,data)!=row:
        raise ValueError('Settings changed; reload the page')
    if revision(data)!=row['target']:
        replace_rc(rc,render(data,row['settings']))
    committed=read_rc(rc)
    if revision(committed)!=row['target'] or pending_settings(state,committed)!=row:
        raise ValueError('Pending settings commit not verified')
    (Path(state)/PENDING_SETTINGS).unlink()
    sync_directory(state)


def promote_pending(state,rc=RC):
    """Internal pre-start operation. No service action or journal mutation."""
    state=Path(state)
    if not os.path.lexists(state/PENDING_SETTINGS):
        return True
    with sqm.open_lock(state/'settings.lock') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data=read_rc(rc)
        row=pending_settings(state,data)
        if row is None:
            return True
        if running():
            raise ValueError('Stop the service before applying pending settings')
        edit_guard(state)
        if recovery_pending(state):
            # Retain the old source fingerprint for reboot recovery.
            return False
        with sqm.open_lock(state/'supervisor.lock') as sl, sqm.open_lock(sqm.WRITER_LOCK) as wl:
            fcntl.flock(sl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(wl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            commit_pending(state,rc,data,row)
    return True


def stopped_clean(state):
    sqm.require_no_reload(state)
    resume=Path(state)/'install-resume.json'
    if resume.exists() or resume.is_symlink():
        raise ValueError('Interrupted installation; rerun installer before changing settings or starting')
    pending=Path(state)/'upgrade-pending.json'
    if pending.exists() or pending.is_symlink():
        raise ValueError('Incomplete core upgrade; rerun installer')
    if running(): raise ValueError('Stop the service before saving settings')
    if recovery_pending(state):
        raise ValueError('Unresolved recovery journal')

def apply_restart(payload,state,rc=RC):
    """One management-locked operation: validate, clean stop, save, start.

    No automatic journal recovery, forced kill, rollback or start retry.
    Caller holds the same management lock used by other GUI actions.
    """
    if (type(payload) is not dict or set(payload)!={'revision','settings','operation'} or
            payload['operation']!='apply_restart'):
        raise ValueError('Invalid apply request')
    values=validate(payload['settings'])
    data=read_rc(rc)
    if payload['revision']!=settings_view(state,data)['revision']:
        raise ValueError('Settings changed; reload the page')
    service_settings(data)
    if diagnostic_rc_options(data):
        raise ValueError('Custom service settings require CLI management')
    parsed=parse_rc(data)
    if parsed.get(PREFIX+'runtime','legacy')=='isolated' and (
            values['active']!='YES' or values['snapshot_interval']!='1'):
        raise ValueError('Isolated runtime requires active mode and a one-second interval')
    render(data,values)
    sqm.require_no_reload(state)
    sqm.require_setup_finalized(state)
    for name in ('install-resume.json','upgrade-pending.json'):
        path=Path(state)/name
        if path.exists() or path.is_symlink():
            raise ValueError('Incomplete installation; review before applying')
    if not running():
        raise ValueError('Service is no longer running; reload before applying')
    if read_rc(rc)!=data:
        raise ValueError('Settings changed; reload the page')
    stop(state)
    # A normal stop may intentionally retain an unresolved receipt.
    # Existing save() rechecks state, receipt, revision and writer locks.
    try:
        save(dict(revision=payload['revision'],settings=values),state,rc,allow_running=False)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
        return dict(status='failed',message='Service stopped; settings not confirmed saved. Check recovery and CLI status before retrying.')
    try:
        start(state)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
        return dict(status='failed',message='Settings saved; start not confirmed. Inspect CLI status and recovery before retrying.')
    return dict(status='ok',message='Settings saved; start requested. Check Overview for readiness.')


def save(payload,state,rc=RC,*,allow_running=True):
    if not isinstance(payload,dict) or set(payload)!= {'revision','settings'}:
        raise ValueError('Invalid request')
    values=validate(payload['settings'])
    with sqm.open_lock(state/'settings.lock') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        data=read_rc(rc)
        if payload['revision']!=settings_view(state,data)['revision']:
            raise ValueError('Settings changed; reload the page')
        validate_service_edit(data,values)
        edit_guard(state)
        if running():
            if not allow_running:
                raise ValueError('Service restarted during apply; settings not applied')
            if read_rc(rc)!=data:
                raise ValueError('Settings changed; reload the page')
            stage_settings(state,data,values)
            return dict(status='ok',message='Settings saved for next clean start. Running settings unchanged.')
        stopped_clean(state)
        with sqm.open_lock(state/'supervisor.lock') as sl, sqm.open_lock(sqm.WRITER_LOCK) as wl:
            fcntl.flock(sl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(wl,fcntl.LOCK_EX|fcntl.LOCK_NB)
            stopped_clean(state)
            if read_rc(rc)!=data:
                raise ValueError('Settings changed; reload the page')
            row=stage_settings(state,data,values)
            commit_pending(state,rc,data,row)
    return dict(status='ok',message='Settings saved. Start the service explicitly to apply.')

def start(state):
    stopped_clean(state)
    sqm.require_setup_finalized(state)
    if not promote_pending(state):
        raise ValueError('Resolve recovery before applying pending settings')
    validate(settings(read_rc()))
    if run_service('onedoctor').returncode!=0:
        raise ValueError('Doctor did not pass; check setup before starting')
    if run_service('onestart').returncode!=0:
        raise RuntimeError('Start failed; inspect service status')
    return dict(status='ok',message='Start requested. Check Overview for worker readiness.')

def stop(state):
    if running() and run_service('onestop').returncode!=0:
        raise RuntimeError('Stop failed; inspect service status')
    if running(): raise RuntimeError('Service still running; inspect CLI status')
    if recovery_pending(state):
        return dict(status='ok',message='Service stopped; recovery journal retained. Resolve before saving or starting.')
    return dict(status='ok',message='Service stopped.')

def decode(value):
    if not re.fullmatch(r'[A-Za-z0-9+/=]{1,4096}',value):
        raise ValueError('Invalid settings request')
    def unique(pairs):
        result={}
        for key,item in pairs:
            if key in result:
                raise ValueError('Duplicate JSON request key')
            result[key]=item
        return result
    def invalid_constant(value):
        raise ValueError('Non-finite JSON request value')
    return json.loads(base64.b64decode(value,validate=True),
                      object_pairs_hook=unique,parse_constant=invalid_constant)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=('get','save','start','stop','restart','migration-plan','migration-verify','promote-pending'))
    p.add_argument('payload',nargs='?')
    args=p.parse_args()
    try:
        if os.geteuid()!=0: raise ValueError('Root backend required')
        if (args.action=='save') != (args.payload is not None):
            raise ValueError('Unexpected payload')
        state=STATE if args.action in ('migration-plan','migration-verify') else sqm.private_dir(STATE)
        if args.action=='promote-pending':
            return 0 if promote_pending(state) else 3
        if args.action=='migration-verify':
            data=read_rc()
            config=sqm.config_bytes()
            result=native_roundtrip(data,config)
            if read_rc()!=data or sqm.config_bytes()!=config:
                raise ValueError('Configuration changed during verification')
        elif args.action=='migration-plan':
            data=read_rc()
            config=sqm.config_bytes()
            result=migration_plan(data,config,state)
            # Do not execute the rc service status when custom settings are
            # already known to require review (it can invoke a custom Python).
            if not result['blockers'] and running(): result['blockers'].append('service_running')
            if read_rc()!=data or sqm.config_bytes()!=config:
                result['blockers'].append('configuration_changed')
            if result['blockers']: result['state']='review_required'
        elif args.action=='get':
            data=read_rc()
            result=dict(status='ok',**settings_view(state,data),rate_policy=rate_policy_info(),
                        running=running(),
                        recovery_pending=recovery_pending(state),reload_pending=sqm.reload_pending(state),setup_state=setup_state(state))
        else:
            with sqm.open_lock(state/'management.lock') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if args.action=='save':
                    payload=decode(args.payload)
                    if type(payload) is dict and 'operation' in payload:
                        result=apply_restart(payload,state)
                    else:
                        result=save(payload,state)
                elif args.action=='stop': result=stop(state)
                else:
                    if args.action=='restart': stop(state)
                    result=start(state)
    except (ValueError,RuntimeError,argparse.ArgumentTypeError,UnicodeError) as e:
        result=dict(status='failed',message=str(e))
    except (OSError,subprocess.SubprocessError,RecursionError,OverflowError):
        result=dict(status='failed',message='Operation failed, busy or timed out. Check CLI status before retrying.')
    print(json.dumps(result,allow_nan=False))
    return 2 if args.action=='promote-pending' else 0

if __name__=='__main__':
    sys.exit(main())

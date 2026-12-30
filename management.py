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
import time
import xml.etree.ElementTree as ET
import adaptive_sqm as sqm
from sqm_controller import NO_GAIN_RETRY_INITIAL, NO_GAIN_RETRY_MAX

BETA_SERVICE = False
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

def render(data,values,*,stable=False):
    validate(values)
    parse_rc(data)
    output=[]
    for line in data.decode('utf-8').split('\n'):
        m=ASSIGN.fullmatch(line.strip())
        if m and m[1].startswith(PREFIX) and m[1][len(PREFIX):] in DEFAULTS:
            continue
        output.append(line)
    if stable:
        while output and not output[-1]:
            output.pop()
    output.extend(PREFIX+k+'="'+v+'"' for k,v in values.items())
    return ('\n'.join(output)+'\n').encode()

def replace_rc(path,data):
    fd,tmp=tempfile.mkstemp(prefix='.adaptive-sqm-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def run_service(action,timeout=45):
    if action not in ('onestatus','onestop','onestart','onedoctor'):
        raise ValueError('Unknown service operation')
    command=['/usr/sbin/service','adaptive_sqm',action]
    if action=='onestop':
        command=['/usr/local/etc/rc.d/adaptive_sqm','onestop','without-promotion']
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


def stopped_clean(state, *, expected_reload=None,recovery_review=None):
    sqm.require_no_reload(state,expected=expected_reload)
    resume=Path(state)/'install-resume.json'
    if resume.exists() or resume.is_symlink():
        raise ValueError('Interrupted installation; rerun installer before changing settings or starting')
    pending=Path(state)/'upgrade-pending.json'
    if pending.exists() or pending.is_symlink():
        raise ValueError('Incomplete core upgrade; rerun installer')
    if running(): raise ValueError('Stop the service before saving settings')
    if recovery_review is not None:
        if recovery_offer(state,read_rc())!=recovery_review:
            raise ValueError('Recovery state changed. Refresh Settings.')
    elif recovery_pending(state):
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
    if payload['revision']!=revision(data):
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
        save(dict(revision=payload['revision'],settings=values),state,rc)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
        return dict(status='failed',message='Service stopped; settings not confirmed saved. Check recovery and CLI status before retrying.')
    try:
        start(state)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
        return dict(status='failed',message='Settings saved; start not confirmed. Inspect CLI status and recovery before retrying.')
    return dict(status='ok',message='Settings saved; start requested. Check Overview for readiness.')


def save(payload,state,rc=RC):
    if not isinstance(payload,dict) or set(payload)!= {'revision','settings'}:
        raise ValueError('Invalid request')
    values=validate(payload['settings'])
    data=read_rc(rc)
    if payload['revision']!=revision(data): raise ValueError('Settings changed; reload the page')
    new=render(data,values)
    stopped_clean(state)
    # Prevent concurrent supervisor or foreground trial while changing settings.
    with sqm.open_lock(state/'supervisor.lock') as sl, sqm.open_lock(sqm.WRITER_LOCK) as wl:
        fcntl.flock(sl,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(wl,fcntl.LOCK_EX|fcntl.LOCK_NB)
        stopped_clean(state)
        if read_rc(rc)!=data: raise ValueError('Settings changed; reload the page')
        replace_rc(rc,new)
    return dict(status='ok',message='Settings saved. Start the service explicitly to apply.')

def recovery_offer(state,data):
    """Offer a broker check only. No management-side recovery or journal writes."""
    try:
        if not recovery_pending(state) or diagnostic_rc_options(data):
            return None
        values=service_settings(data)
        if (parse_rc(data).get(PREFIX+'runtime')!='isolated' or
                values['active']!='YES' or values['snapshot_interval']!='1' or
                os.path.lexists(state/'broker-pending.json')):
            return None
        boot=sqm.kernel_boot_token()
        row=sqm.read_recovery(state/'recovery.json')
        epoch=row.get('boot_epoch')
        binding=sqm.load_binding(state/'binding.json')
        if (not boot or not sqm.valid_boot_epoch(epoch) or not binding or
                row.get('binding_token')!=sqm.binding_token(binding) or row.get('suspended',False)):
            return None
        archive=None
        kind='previous_boot'
        if epoch['boot']==boot:
            archive=sqm.interrupted_reload(state,row,boot)
            if archive is None:
                return None
            kind='interrupted_reload'
        pinned=json.dumps([boot,row,archive],sort_keys=True,allow_nan=False).encode()
        return dict(kind=kind,revision=revision(data+b'\0'+pinned))
    except (ValueError,TypeError,KeyError,OSError,AttributeError,OverflowError,RecursionError):
        return None


def recovery_start(state,payload):
    offer=recovery_offer(state,read_rc())
    if not offer or payload!=dict(offer,operation='recovery_start'):
        raise ValueError('Recovery review unavailable or changed. Refresh Settings.')
    return start(state,recovery_review=offer)


def start(state,*,recovery_review=None):
    stopped_clean(state,recovery_review=recovery_review)
    sqm.require_setup_finalized(state)
    validate(settings(read_rc()))
    if run_service('onedoctor').returncode!=0:
        raise ValueError('Doctor did not pass; check setup before starting')
    if recovery_review is not None:
        stopped_clean(state,recovery_review=recovery_review)
        sqm.require_setup_finalized(state)
    if run_service('onestart').returncode!=0:
        raise RuntimeError('Start failed; inspect service status')
    if recovery_review is not None:
        return dict(status='ok',message='Recovery check requested. Verify readiness in Overview and inspect Log File if stopped.')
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

def stop_policy(state):
    """Private preference, bound to the reviewed rc and UUID pair."""
    try:
        row=sqm.bounded_private_json(state/'stop-policy.json',1024)
    except FileNotFoundError:
        row={'schema':1,'enabled':False}
    if (type(row) is not dict or type(row.get('schema')) is not int or row['schema']!=1 or
            type(row.get('enabled')) is not bool or
            type(row.get('auto_apply',False)) is not bool or
            set(row)-({'auto_apply'} if row['enabled'] else set())!=(
                {'schema','enabled','binding','rc'} if row['enabled'] else {'schema','enabled'})):
        raise ValueError('Invalid stop policy')
    return row


def policy_view(state,data):
    policy=stop_policy(state)
    active=False
    if policy['enabled']:
        binding=sqm.load_binding(state/'binding.json')
        active=bool(binding and policy['binding']==sqm.binding_token(binding) and policy['rc']==revision(data))
    return dict(enabled=policy['enabled'],active=active,auto_apply=policy.get('auto_apply',False),
                revision=revision(json.dumps(policy,sort_keys=True).encode()+data))


def display_stop_policy(state,data):
    try:
        return policy_view(state,data)
    except (ValueError,OSError,RecursionError,TypeError):
        return None


def set_stop_policy(state,payload):
    data=read_rc()
    if (set(payload)-{'auto_apply'}!={'operation','enabled','revision'} or type(payload['enabled']) is not bool or
            type(payload.get('auto_apply',False)) is not bool or
            (payload.get('auto_apply') and not payload['enabled']) or
            payload['revision']!=policy_view(state,data)['revision']):
        raise ValueError('Stop policy changed or invalid. Refresh settings.')
    row=dict(schema=1,enabled=payload['enabled'])
    if row['enabled']:
        values=service_settings(data)
        binding=sqm.load_binding(state/'binding.json')
        if (not binding or diagnostic_rc_options(data) or values['active']!='YES' or
                values['enable']!='NO' or parse_rc(data).get(PREFIX+'runtime')!='isolated'):
            raise ValueError('Requires active isolated mode, saved UUIDs and disabled autostart.')
        sqm.require_no_reload(state)
        row.update(binding=sqm.binding_token(binding),rc=revision(data))
        if payload.get('auto_apply'):
            row['auto_apply']=True
    if read_rc()!=data:
        raise ValueError('Settings changed. Refresh settings.')
    sqm.atomic_json(state/'stop-policy.json',row)
    return dict(status='ok',message='Stop policy saved. No restart required.')


def stop_promotion(state,session,policy_revision):
    if not session or not policy_view(state,read_rc())['active']:
        return dict(status='ok',message='Service stopped. Automatic save inactive.')
    helper=Path(__file__).resolve().with_name('native_operating_review.py')
    try:
        result=subprocess.run(['/usr/local/bin/python3','-I','-S','-B',str(helper),'--service-stop',session,policy_revision],
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=55,close_fds=True)
        code=classify_save(result,sqm.reload_pending(state))
    except subprocess.TimeoutExpired:
        code='timeout'
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        code='refused'
    message='Service stopped. '+sqm.STOP_RESULTS[code]
    try:
        sqm.atomic_json(state/'last-stop-save.json',dict(schema=1,at=int(time.time()),code=code))
    except (OSError,ValueError):
        message+=' Could not record diagnostic history.'
    ok=code in ('verified','manual','cooldown','unstable','small','unchanged','session')
    return dict(status='ok' if ok else 'failed',message=message)


def classify_save(result,pending):
    try:
        reply=json.loads(result.stdout)
    except (ValueError,RecursionError):
        return 'refused'
    if type(reply) is not dict:
        return 'refused'
    if result.returncode==0 and reply.get('ok') is True:
        if (not pending and reply.get('state')=='handoff_completed' and
                reply.get('resolved_anchor')=='promoted_anchor_verified'):
            return 'verified'
        if pending and reply.get('state')=='saved_apply_required':
            return 'manual'
    reason=reply.get('reason')
    if type(reason) is not str:
        return 'refused'
    if pending:
        return {'apply_uncertain_'+str(i):'step_'+str(i) for i in range(4)}.get(
            reason,'readback' if reason=='apply_uncertain' else 'uncertain')
    return {'php_root_unverified':'php_root','stable_history_required':'unstable','automatic_save_cooldown':'cooldown',
            'change_below_threshold':'small','no_matching_changed_operating_rates':'unchanged',
            'recent_clean_stop_required':'session'}.get(reason,'refused')


def selected_stop_session(state):
    try:
        if not (state/'stop-policy.json').exists():
            return None
        policy=policy_view(state,read_rc())
        if not policy['active']:
            return None
        row=sqm.bounded_private_json(state/'status.json',16384)
        token=row.get('runtime_session')
        if (row.get('phase')=='running' and row.get('version')==sqm.VERSION and
                type(token) is str and re.fullmatch('[a-f0-9]{64}',token)):
            return token,policy['revision']
    except (OSError,ValueError,TypeError,AttributeError,RecursionError):
        pass
    return None


BETA_REVISION = None
BETA_METADATA = Path(__file__).with_name('installed.json')


def editor_bytes(meta):
    return json.dumps(meta,sort_keys=True).encode()+b'\n'


def editor_context(state,rc,metadata):
    """Check the migration anchor and current generation before accepting any edit."""
    data=read_rc(rc)
    raw=sqm._bounded_private_bytes(metadata,4096)
    meta=json.loads(raw)
    backup=sqm._bounded_private_bytes(state/'rc40-switch.json',65536)
    record=json.loads(backup)
    if not isinstance(meta,dict) or not isinstance(record,dict):
        raise ValueError('Missing Beta migration state')
    edit=meta.get('editor')
    row=record.get('payload')
    if (not isinstance(edit,dict) or set(edit)!={'backup','generation','accepted'} or
            not isinstance(row,dict) or not isinstance(row.get('pins'),dict) or
            set(meta)!={'version','previous_version','source_commit','installed_at','editor'} or
            meta['source_commit']!=BETA_REVISION or not BETA_REVISION or
            meta['version']!=sqm.VERSION or meta['previous_version']!='1.21.0-rc40' or
            meta['installed_at']!=row.get('created') or raw!=editor_bytes(meta) or
            edit['backup']!=revision(backup) or
            type(edit['generation']) is not int or not 0<=edit['generation']<2**53 or
            type(edit['accepted']) is not list or len(edit['accepted']) not in (1,2) or
            not all(isinstance(v,str) and re.fullmatch('[a-f0-9]{64}',v) for v in edit['accepted']) or
            revision(data) not in edit['accepted']):
        raise ValueError('Beta settings or migration record changed. Verify via SSH.')
    for name in ('binding.json','service-identity.json'):
        if revision(sqm._bounded_private_bytes(state/name,2*1024*1024))!=row['pins'].get('var/db/adaptive_sqm/'+name):
            raise ValueError('Binding or service identity changed')
    if (stat.S_IMODE(rc.lstat().st_mode)!=row['saved']['etc/rc.conf.d/adaptive_sqm'][1] or
            any(stat.S_IMODE(path.lstat().st_mode)!=0o600 for path in
                (metadata,state/'rc40-switch.json',state/'binding.json',state/'service-identity.json'))):
        raise ValueError('Unexpected file permissions')
    cfg=service_settings(data)
    if (parse_rc(data).get(PREFIX+'runtime')!='isolated' or diagnostic_rc_options(data)
            or cfg['active']!='YES' or cfg['enable']!='NO' or cfg['snapshot_interval']!='1'):
        raise ValueError('Invalid isolated Beta configuration')
    return data,meta,revision(raw+b'\0'+data)


def require_complete_editor(state,rc,metadata):
    _,meta,_=editor_context(state,rc,metadata)
    if len(meta['editor']['accepted'])!=1:
        raise ValueError('Interrupted Beta edit. Save settings again before starting.')


def editor_commit(state,rc,metadata,current,new):
    """Hold management, supervisor and writer locks. Order both durable renames."""
    data,meta,_=current
    accepted=meta['editor']['accepted']
    if data==new and len(accepted)==1:
        return
    generation=meta['editor']['generation']+1
    def mark(hashes):
        changed=dict(meta,editor=dict(meta['editor'],generation=generation,accepted=hashes))
        sqm._atomic_json_bytes(metadata,editor_bytes(changed),durable=True)
        return changed
    if data!=new:
        staged=mark([revision(data),revision(new)])
        if editor_context(state,rc,metadata)[:2]!=(data,staged):
            raise ValueError('Settings changed during save')
        mode=stat.S_IMODE(rc.lstat().st_mode)
        fd,tmp=tempfile.mkstemp(prefix='.asqm-editor-',dir=rc.parent)
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(new)
                stream.flush()
                os.fchmod(stream.fileno(),mode)
                os.fsync(stream.fileno())
            if editor_context(state,rc,metadata)[:2]!=(data,staged):
                raise ValueError('Settings changed before replacement')
            os.replace(tmp,rc)
            directory=os.open(rc.parent,os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(tmp).unlink(missing_ok=True)
        if editor_context(state,rc,metadata)[:2]!=(new,staged):
            raise ValueError('Settings readback failed')
    final=mark([revision(new)])
    if editor_context(state,rc,metadata)[:2]!=(new,final):
        raise ValueError('Settings commit not confirmed')


def editor_scope(state,values):
    """Check proposed routes and persistent restoration limits, without writing IPFW."""
    try:
        binding=sqm.load_binding(state/'binding.json')
        selected=sqm.binding_rules(binding)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        config=sqm.read_persistent()
        live=sqm.collect_inventory(values['interface'],selected)
        sqm.verify_binding(binding,sqm.setup_plan(config,live,selected))
        rates=sqm.configured_binding_rates(config,binding)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError,TypeError,KeyError):
        raise ValueError('Check WAN, probe routes and the saved shaper binding.') from None
    for side,rate in zip(('down','up'),rates):
        floor=sqm.parse_floor(values['min_'+side])
        cap=values['max_'+side]
        if ((floor is not None and round(floor*1000)>rate) or
                (cap and round(float(cap)*1000)<rate)):
            raise ValueError('Limits must include the configured '+side+' rate of '+str(rate/1000)+' Mbit/s.')
    return rates,live['interface']


def beta_edit(payload,state,rc=RC,metadata=BETA_METADATA):
    """Only explicit Beta operations may write. Caller holds management.lock."""
    if (type(payload) is not dict or set(payload)!={'operation','revision','settings'}
            or payload['operation'] not in ('beta_save','beta_apply')):
        raise ValueError('Reload Beta Settings before editing')
    values=validate(payload['settings'])
    if values['enable']!='NO' or values['active']!='YES' or values['snapshot_interval']!='1':
        raise ValueError('Beta requires manual start, active mode and one-second samples')
    apply=payload['operation']=='beta_apply'
    current=editor_context(state,rc,metadata)
    data,meta,token=current
    if token!=payload['revision']:
        raise ValueError('Settings changed. Refresh and review before saving.')
    # Stable rendering avoids accumulating whitespace over repeated edits.
    new=render(data,values,stable=True)
    if len(new)>32768 or settings(new)!=values:
        raise ValueError('Invalid rendered settings')
    def guard():
        sqm.require_setup_finalized(state)
        sqm.require_no_reload(state)
        for name in ('install-resume.json','upgrade-pending.json','broker-pending.json'):
            if os.path.lexists(state/name):
                raise ValueError('Pending transaction. Check SSH status.')
        if editor_context(state,rc,metadata)!=current:
            raise ValueError('Settings changed. Refresh before saving.')
    guard()
    if running()!=apply:
        raise ValueError('Service state changed. Refresh before saving.')
    if values==settings(data) and len(meta['editor']['accepted'])==1:
        return dict(status='ok',message='No changes.')
    scope=editor_scope(state,values)
    guard()
    if apply:
        stop(state)
    try:
        stopped_clean(state)
        with sqm.open_lock(state/'supervisor.lock') as sl, sqm.open_lock(sqm.WRITER_LOCK) as wl:
            for stream in (sl,wl):
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            stopped_clean(state)
            if editor_scope(state,values)!=scope:
                raise ValueError('WAN or configured rates changed')
            guard()
            editor_commit(state,rc,metadata,current,new)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
        return dict(status='failed',message='Save not confirmed. Check service and settings via SSH before retrying.')
    if apply:
        try:
            start(state)
        except (ValueError,RuntimeError,OSError,subprocess.SubprocessError):
            return dict(status='failed',message='Settings saved. Start not confirmed. Inspect SSH status before retrying.')
    return dict(status='ok',message='Settings saved. '+('Start requested. Check Overview.' if apply else 'Service remains stopped.'))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=('get','save','start','stop','restart','migration-plan','migration-verify'))
    p.add_argument('payload',nargs='?')
    p.add_argument('--rc-stop',action='store_true')
    args=p.parse_args()
    try:
        if os.geteuid()!=0: raise ValueError('Root backend required')
        if BETA_SERVICE and args.action=='restart':
            raise ValueError('Use the explicit Beta Apply action.')
        if (args.action=='save') != (args.payload is not None):
            raise ValueError('Unexpected payload')
        if BETA_SERVICE and args.action=='save':
            request=decode(args.payload)
            if type(request) is not dict or request.get('operation') not in ('beta_save','beta_apply'):
                raise ValueError('Reload Beta Settings before editing')
        state=STATE if args.action in ('migration-plan','migration-verify') else sqm.private_dir(STATE)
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
            active=running()
            result=dict(status='ok',settings=settings(data),rate_policy=rate_policy_info(),
                        revision=revision(data),running=active,
                        recovery_offer=None if active else recovery_offer(state,data),
                        recovery_pending=recovery_pending(state),reload_pending=sqm.reload_pending(state),setup_state=setup_state(state),
                        stop_progress=sqm.stop_progress(state,time.time()) if active else None,
                        stop_save=sqm.stop_result_projection(state,time.time()),
                        promotion_handoff=sqm.promotion_handoff_projection(state),stop_policy=display_stop_policy(state,data))
            if BETA_SERVICE:
                result['beta_service']=True
                result['beta_editor']=False
                try:
                    actual,meta,token=editor_context(state,RC,BETA_METADATA)
                    if actual==data:
                        result.update(beta_editor=True,revision=token,
                                      pending_edit=len(meta['editor']['accepted'])==2)
                except (OSError,ValueError,TypeError,KeyError,IndexError,RecursionError):
                    result['beta_editor']=False
                result['recovery_offer']=None
        else:
            with sqm.open_lock(state/'management.lock') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if args.action=='save':
                    payload=request if BETA_SERVICE else decode(args.payload)
                    if BETA_SERVICE:
                        result=beta_edit(payload,state)
                    elif type(payload) is dict and payload.get('operation')=='stop_policy':
                        result=set_stop_policy(state,payload)
                    elif type(payload) is dict and payload.get('operation')=='recovery_start':
                        result=recovery_start(state,payload)
                    elif type(payload) is dict and 'operation' in payload:
                        result=apply_restart(payload,state)
                    else:
                        result=save(payload,state)
                elif args.action=='stop':
                    session=selected_stop_session(state) if not BETA_SERVICE and running() else None
                    result=stop(state)
                else:
                    if BETA_SERVICE:
                        require_complete_editor(state,RC,BETA_METADATA)
                    if args.action=='restart': stop(state)
                    result=start(state)
            if args.action=='stop' and session and not recovery_pending(state):
                result=stop_promotion(state,*session)
    except (ValueError,RuntimeError,argparse.ArgumentTypeError,UnicodeError) as e:
        result=dict(status='failed',message=str(e))
    except (OSError,subprocess.SubprocessError,RecursionError,OverflowError,KeyError,IndexError,TypeError):
        result=dict(status='failed',message='Operation failed, busy or timed out. Check CLI status before retrying.')
    print(json.dumps(result,allow_nan=False))
    return 1 if args.action=="stop" and result.get("status")!="ok" and args.rc_stop else 0

if __name__=='__main__':
    sys.exit(main())

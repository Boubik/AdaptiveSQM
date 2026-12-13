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
import adaptive_sqm as sqm

RC=Path('/etc/rc.conf.d/adaptive_sqm')
STATE=Path('/var/db/adaptive_sqm')
DEFAULTS=dict(enable='NO',active='YES',interface='auto',profile='performance',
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
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def run_service(action,timeout=45):
    if action not in ('onestatus','onestop','onestart','doctor'):
        raise ValueError('Unknown service operation')
    return subprocess.run(['/usr/sbin/service','adaptive_sqm',action],
        capture_output=True,text=True,timeout=timeout)

def running():
    p=run_service('onestatus')
    if p.returncode==0: return True
    if p.returncode==1 and 'AdaptiveSQM is stopped' in p.stdout: return False
    raise RuntimeError('Service state uncertain; inspect CLI')

def stopped_clean(state):
    if running(): raise ValueError('Stop the service before saving settings')
    if (state/'recovery.json').exists() or (state/'recovery.json').is_symlink():
        raise ValueError('Unresolved recovery journal')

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

def start(state):
    stopped_clean(state)
    sqm.require_setup_finalized(state)
    validate(settings(read_rc()))
    if run_service('doctor').returncode!=0:
        raise ValueError('Doctor did not pass; check setup before starting')
    if run_service('onestart').returncode!=0:
        raise RuntimeError('Start failed; inspect service status')
    return dict(status='ok',message='Start requested. Check Overview for worker readiness.')

def stop(state):
    if running() and run_service('onestop').returncode!=0:
        raise RuntimeError('Stop failed; inspect service status')
    stopped_clean(state)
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
    p.add_argument('action',choices=('get','save','start','stop','restart'))
    p.add_argument('payload',nargs='?')
    args=p.parse_args()
    try:
        if os.geteuid()!=0: raise ValueError('Root backend required')
        if (args.action=='save') != (args.payload is not None):
            raise ValueError('Unexpected payload')
        state=sqm.private_dir(STATE)
        if args.action=='get':
            data=read_rc()
            result=dict(status='ok',settings=settings(data),revision=revision(data),running=running())
        else:
            with sqm.open_lock(state/'management.lock') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if args.action=='save': result=save(decode(args.payload),state)
                elif args.action=='stop': result=stop(state)
                else:
                    if args.action=='restart': stop(state)
                    result=start(state)
    except (ValueError,RuntimeError,argparse.ArgumentTypeError,UnicodeError) as e:
        result=dict(status='failed',message=str(e))
    except (OSError,subprocess.SubprocessError):
        result=dict(status='failed',message='Operation failed, busy or timed out. Check CLI status before retrying.')
    print(json.dumps(result,allow_nan=False))
    return 0

if __name__=='__main__':
    sys.exit(main())

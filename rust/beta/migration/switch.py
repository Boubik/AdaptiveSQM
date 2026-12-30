"""One stopped, reversible RC40 -> pinned Beta switch. Never start or stop services."""
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
from types import SimpleNamespace
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
BETA = HERE/'AdaptiveSQM-Beta'
RC40 = 'c98136405703e1143b73c82d2af09733ad257f20'
REV = 'eba5b074e13f887158b8c95875e56e8f52faa4ca'
KIT = 'BUILD_DIGEST'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_kit():
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode,
            'Use python3 -I -S -B')
    files = {}
    for p in (*HERE.parents, HERE, *HERE.rglob('*')):
        st = p.lstat()
        if p in HERE.parents and os.geteuid() != 0:
            continue  # unprivileged fixture only
        require(st.st_uid == os.geteuid() and not st.st_mode & 0o7022,
                'Use a private root-owned directory under /root and tar -xzpf')
        if not stat.S_ISDIR(st.st_mode):
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'Unsafe kit file')
            if p != HERE/'switch.py':
                files[str(p.relative_to(HERE))] = sha(p.read_bytes())
    require(sha(json.dumps(files,sort_keys=True).encode()) == KIT, 'Changed migration kit')


verify_kit()
sys.path[:0] = [str(BETA), str(BETA/'scripts'), str(BETA/'contrib/experimental')]
import upgrade as u
import management as mg
import native_backend
import native_rc5_acceptance as acceptance
import launch_identity
import supervised_entry as entry

STATE = u.STATE
LIGHT = STATE+'/native-light.json'
BACKUP = STATE+'/rc40-switch.json'
MARKER = STATE+'/'+u.RECEIPT
WORKER = u.BASE+'/contrib/experimental/asqm-worker'
PINS = (STATE+'/binding.json', STATE+'/service-identity.json')
MUTABLE = (u.RC, u.INSTALL_METADATA, LIGHT)
OLD_VERSION = '1.21.0-rc40'


def cores():
    beta = u.candidate_core(BETA)
    old = {name: ((HERE/'RC40'/name).read_bytes(), mode) if name != WORKER else None
           for name, (_,mode) in beta.items()}
    return old, beta


def current(root, names):
    return {name:u.existing(root/name) for name in names}


def match(root, expected):
    for name,value in expected.items():
        require(u.existing(root/name) == value, 'Unexpected file or mode: '+name)


def settings(value):
    data,mode = value
    require(len(data)<=32768 and not mg.diagnostic_rc_options(data), 'Custom RC settings')
    cfg = mg.service_settings(data)
    require(mg.parse_rc(data).get('adaptive_sqm_runtime')=='isolated' and
            cfg['active']=='YES' and cfg['snapshot_interval']=='1',
            'Requires existing isolated active RC40 with one-second snapshots')
    if cfg['enable']=='YES':
        data = re.sub(rb'(?m)^([ \t]*adaptive_sqm_enable=)(?:"YES"|YES)(?=[ \t]*$)',
                      rb'\g<1>"NO"', data)
    require(mg.service_settings(data)==dict(cfg,enable='NO'), 'Cannot preserve settings')
    return data,mode


def snapshot(root):
    values = current(root, MUTABLE)
    require(values[u.RC] and values[u.INSTALL_METADATA], 'Missing settings or metadata')
    require(values[u.INSTALL_METADATA][1]==0o600 and u.metadata_version(root)==OLD_VERSION,
            'Expected RC40 metadata')
    info = json.loads(values[u.INSTALL_METADATA][0])
    require(info.get('source_commit') in (RC40,'unknown'), 'Unexpected RC40 source revision')
    settings(values[u.RC])
    if values[LIGHT]:
        require(values[LIGHT][1]==0o600 and len(values[LIGHT][0])<=512, 'Unsafe native policy')
    pins = current(root, PINS)
    require(all(v and v[1]==0o600 for v in pins.values()), 'Missing private binding or identity')
    return dict(schema=1, revision=REV, created=datetime.now(timezone.utc).isoformat(),
                pins={k:u.digest(v) for k,v in pins.items()},
                saved={k:[base64.b64encode(v[0]).decode(),v[1]] if v else None
                       for k,v in values.items()})


def encode(row):
    return json.dumps(row,sort_keys=True,separators=(',',':')).encode()


def backup_value(row):
    return encode(dict(payload=row,sha256=sha(encode(row)))),0o600


def read_backup(root):
    file = u.existing(root/BACKUP)
    require(file and file[1]==0o600 and len(file[0])<65536, 'Missing or unsafe RC40 backup')
    row = json.loads(file[0])['payload']
    require(file==backup_value(row) and row['revision']==REV and row['schema']==1 and
            set(row['saved'])==set(MUTABLE), 'Invalid RC40 backup')
    return row


def plans(root,row):
    old,beta = cores()
    for k,v in row['saved'].items():
        old[k] = (base64.b64decode(v[0],validate=True),v[1]) if v else None
        require(not v or (type(v[1]) is int and 0<=v[1]<=0o777 and not v[1]&0o022),
                'Unsafe backup mode')
    beta[u.RC] = settings(old[u.RC])
    meta = dict(version=u.sqm.VERSION,previous_version=OLD_VERSION,
                source_commit=REV,installed_at=row['created'])
    beta[u.INSTALL_METADATA] = (json.dumps(meta,sort_keys=True).encode()+b'\n',0o600)
    beta[LIGHT] = old[LIGHT]
    pins = current(root,PINS)
    require(all(v and v[1]==0o600 for v in pins.values()) and
            {k:u.digest(v) for k,v in pins.items()}==row['pins'], 'Binding or identity changed')
    return old,beta


def marker(row):
    return encode(dict(operation='asqm-rc40-switch',backup=sha(encode(row)))),0o600


def guard(root,lease,expected,*,full=True):
    lease()
    if full:
        u.install_guard.check(root)
    u.sqm.require_setup_finalized(root/STATE)
    u.sqm.require_no_reload(root/STATE)
    for name in ('recovery.json','broker-pending.json','install-resume.json'):
        require(not os.path.lexists(root/STATE/name), 'Resolve pending '+name+' before switching')
    require(not os.path.lexists(root/'var/run/adaptive_sqm.pid'), 'Stop service and check PID file')
    require(u.existing(root/MARKER)==expected, 'Foreign or changed upgrade receipt')


def replace(root,source,target,lease,row):
    receipt = marker(row)
    for name,before in source.items():
        if target[name]==before:
            continue
        guard(root,lease,receipt,full=False)
        if name not in (u.RC,LIGHT):
            u.check_destination(root,name)
        require(u.existing(root/name)==before, 'Changed during switch: '+name)
        if target[name] is None:
            u.remove(root/name)
        else:
            u.save(root/name,target[name])
        require(u.existing(root/name)==target[name], 'Readback failure: '+name)
    guard(root,lease,receipt)
    match(root,target)
    require(read_backup(root)==row, 'Backup changed')
    plans(root,row)
    u.remove(root/MARKER)


def verified_policy(root,value):
    import native_light
    binding=u.sqm.load_binding(root/PINS[0])
    require(binding and value[1]==0o600 and len(value[0])<=512, 'Invalid measurement policy')
    cfg=SimpleNamespace(count=None,binding=u.sqm.binding_token(binding))
    def asset(name):
        return (BETA/'contrib/experimental'/('native_'+name+'_api.c')).read_bytes()
    route=b'\n'.join(map(asset,('route','address','echo')))
    rules=tuple(map(asset,('rule','topology','fq')))
    require(native_light.requested(root/STATE,cfg,asset('counter'),route,rules)
            and u.existing(root/LIGHT)==value,'Unexpected measurement policy')


def restore(root,row,lease):
    old,beta = plans(root,row)
    now = current(root,old)
    pending = u.existing(root/MARKER)
    require(pending in (None,marker(row)), 'Unrelated upgrade transaction')
    guard(root,lease,pending)
    for name,value in now.items():
        if name==LIGHT and value!=old[name] and value:
            verified_policy(root,value)
            continue
        require(value in (old[name],beta[name]), 'Unexpected drift: '+name)
    if pending is None:
        require(now==old or all(now[k]==v for k,v in beta.items() if k!=LIGHT),
                'Unexpected mixed installation')
        if now==old:
            return
        u.save(root/MARKER,marker(row))
    replace(root,now,old,lease,row)


def migrate(root,lease,proof):
    guard(root,lease,None)
    row = snapshot(root)
    old,beta = plans(root,row)
    match(root,old)
    if os.path.lexists(root/BACKUP):
        previous=read_backup(root)
        match(root,plans(root,previous)[0])
    proof()
    guard(root,lease,None)
    match(root,old)
    u.save(root/BACKUP,backup_value(row))
    require(read_backup(root)==row,'Backup readback failed')
    u.save(root/MARKER,marker(row))
    try:
        replace(root,old,beta,lease,row)
    except Exception:
        restore(root,row,lease)
        raise


def run(action):
    root=Path('/')
    require(os.geteuid()==0 and platform.system()=='FreeBSD' and platform.machine()=='amd64'
            and platform.release().startswith('15.1-RELEASE') and
            Path('/usr/local/sbin/opnsense-version').is_file(), 'Requires OPNsense FreeBSD 15.1 amd64')
    native_backend.native_preflight()
    if action=='check':
        row=snapshot(root)
        match(root,plans(root,row)[0])
        require(not os.path.lexists(root/MARKER), 'Pending upgrade')
        if os.path.lexists(root/BACKUP):
            match(root,plans(root,read_backup(root))[0])
        require(u.sqm.load_binding(root/PINS[0]) is not None, 'Missing binding')
        cfg=mg.service_settings(mg.read_rc())
        return dict(rc40=True,profile=cfg['profile'],autostart=cfg['enable'],read_only=True)
    with acceptance.stopped_lease() as lease:
        if action=='rollback':
            restore(root,read_backup(root),lease)
            return dict(restored=OLD_VERSION,service_started=False)
        require(action=='apply','Use check, apply or rollback')
        with launch_identity.authorized_identity() as (_,_,verify):
            def proof():
                verify()
                before=acceptance.stopped_observation(lease)
                require(before['ok'] and u.sqm.BINDING is not None and
                        acceptance.stopped_observation(lease)==before,'Unstable native shaper')
                verify()
            migrate(root,lease,proof)
    return dict(installed=REV,service_started=False,autostart='NO')


if __name__=='__main__':
    try:
        require(len(sys.argv)==2,'Specify one action')
        print(json.dumps(dict(ok=True,**run(sys.argv[1]))))
    except Exception as exc:
        print('STOP:',type(exc).__name__,str(exc),file=sys.stderr)
        sys.exit(1)

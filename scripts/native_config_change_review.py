#!/usr/bin/env python3
"""Read-only local classification of configuration backups around a fault.

No values, XML, usernames, addresses, hashes or arbitrary element names are
exported. Backup mtime is a selection hint, not proof of the fault snapshot.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import identity_system as identity

BACKUPS=Path('/conf/backup')
KNOWN={'revision','system','interfaces','filter','nat','OPNsense','aliases',
       'gateways','staticroutes','dhcpd','dhcpdv6','dnsmasq','unbound','ppps',
       'virtualip','openvpn','ipsec','wireguard','cron','schedules','shaper',
       'load_balancer','hasync','syslog','cert','ca','monit','ntpd','vlans'}
MAX_ENTRIES=4096


def checked(stage,operation,*args,**kwargs):
    return identity.source_step(stage,operation,*args,**kwargs)


def stamp(value):
    return datetime.fromtimestamp(value,timezone.utc).isoformat(timespec='seconds')


def sections(data):
    if type(data) is not bytes or not 0<len(data)<=identity.LIMIT or b'\x00' in data or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',data,re.I):
        raise ValueError('Unsupported config')
    root=ET.fromstring(data,parser=ET.XMLParser(target=ET.TreeBuilder(
        insert_comments=True,insert_pis=True)))
    if root.tag!='opnsense':
        raise ValueError('Unexpected root')
    result={}
    for node in root:
        key=node.tag if isinstance(node.tag,str) and node.tag in KNOWN else 'other'
        result.setdefault(key,[]).append(ET.tostring(node,encoding='utf-8'))
    return result


def compare(before,after):
    left,right=sections(before),sections(after)
    changed=sorted(k for k in left.keys()|right.keys() if left.get(k)!=right.get(k))
    return dict(exact_bytes_equal=before==after,
                revision_only=before!=after and identity.revision_only_change(before,after),
                changed_sections=changed,
                note='Top-level categories only; empty categories do not prove byte equality.')


def candidates(directory,at,*,owner_check=None):
    directory=Path(directory)
    st=directory.lstat()
    if not stat.S_ISDIR(st.st_mode):
        raise identity.IdentitySourceError('not_directory')
    if owner_check is None:
        if st.st_uid!=os.geteuid():
            raise identity.IdentitySourceError('owner_mismatch')
    else:
        owner_check(st)
    if st.st_mode&0o022:
        raise identity.IdentitySourceError('unsafe_mode')
    rows=[]
    with os.scandir(directory) as entries:
        for index,entry in enumerate(entries):
            if index>=MAX_ENTRIES:
                raise identity.IdentitySourceError('scan_limit')
            if not re.fullmatch(r'config-[0-9][0-9._-]{0,63}\.xml',entry.name):
                continue
            info=entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                rows.append((info.st_mtime_ns,Path(entry.path)))
    before=[r for r in rows if r[0]<=at*1e9]
    after=[r for r in rows if r[0]>at*1e9]
    return (max(before,default=None),min(after,default=None))


def review(at):
    result=dict(schema=1,read_only=True,fault_utc=stamp(at),before=None,after=None,
                comparisons={},errors={},note='Backup selection by filesystem mtime; snapshots may not bracket the actual change.')
    local=checked('local_parse',identity.local_records,
        checked('master_read',identity.read_fixed,identity.MASTER,private=True),
        checked('group_read',identity.read_fixed,identity.GROUP))
    def owner(st):
        identity.check_config_owner(st,*local)
    def read(path):
        return identity.read_fixed(path,owner_check=owner)
    def attempt(stage,operation,*args,**kwargs):
        try:
            return checked(stage,operation,*args,**kwargs)
        except identity.IdentitySourceError as exc:
            result['errors'][stage]=exc.code
            return None
    current=attempt('current_read',read,identity.CONFIG)
    result['current_mtime_utc']=attempt('current_stat',lambda:stamp(Path(identity.CONFIG).lstat().st_mtime))
    found=attempt('backup_scan',candidates,BACKUPS,at,owner_check=owner)
    snapshots={}
    if current is not None:
        snapshots['current']=current
    if found is not None:
        for key,row in zip(('before','after'),found):
            if row is not None:
                result[key]=dict(mtime_utc=stamp(row[0]/1e9))
                data=attempt(key+'_read',read,row[1])
                if data is not None:
                    snapshots[key]=data
    for left,right in (('before','current'),('before','after'),('after','current')):
        if left in snapshots and right in snapshots:
            key=left+'_to_'+right
            comparison=attempt(key,compare,snapshots[left],snapshots[right])
            if comparison is not None:
                result['comparisons'][key]=comparison
    result['ok']=bool(result['comparisons']) and not result['errors']
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--at',required=True,help='Fault timestamp, including timezone')
    args=p.parse_args()
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Native root required')
        date=datetime.fromisoformat(args.at.replace('Z','+00:00'))
        if date.tzinfo is None:
            raise ValueError('Timezone required')
        result=review(date.timestamp())
    except identity.IdentitySourceError as exc:
        print(json.dumps(dict(schema=1,read_only=True,error='review_unavailable',reason=exc.code)))
        return 2
    except (OSError,ValueError,TypeError,OverflowError,ET.ParseError,KeyError):
        print(json.dumps(dict(schema=1,read_only=True,error='review_unavailable',reason='invalid_request_or_source')))
        return 2
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

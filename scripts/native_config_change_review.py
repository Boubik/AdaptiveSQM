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


def candidates(directory,at):
    directory=Path(directory)
    st=directory.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o022:
        raise ValueError('Unsafe backup directory')
    rows=[]
    with os.scandir(directory) as entries:
        for index,entry in enumerate(entries):
            if index>=MAX_ENTRIES:
                raise ValueError('Backup scan limit')
            if not re.fullmatch(r'config-[0-9][0-9._-]{0,63}\.xml',entry.name):
                continue
            info=entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                rows.append((info.st_mtime_ns,Path(entry.path)))
    before=[r for r in rows if r[0]<=at*1e9]
    after=[r for r in rows if r[0]>at*1e9]
    return (max(before,default=None),min(after,default=None))


def review(at):
    local=identity.local_records(identity.read_fixed(identity.MASTER,private=True),
                                 identity.read_fixed(identity.GROUP))
    def read(path):
        return identity.read_fixed(path,owner_check=lambda st:identity.check_config_owner(st,*local))
    before,after=candidates(BACKUPS,at)
    result=dict(schema=1,read_only=True,fault_utc=stamp(at),before=None,after=None,
                comparisons={},note='Backup selection by filesystem mtime; snapshots may not bracket the actual change.')
    current=read(identity.CONFIG)
    for key,row in (('before',before),('after',after)):
        if row is not None:
            result[key]=dict(mtime_utc=stamp(row[0]/1e9))
    if before:
        old=read(before[1])
        result['comparisons']['before_to_current']=compare(old,current)
        if after:
            result['comparisons']['before_to_after']=compare(old,read(after[1]))
    elif after:
        result['comparisons']['after_to_current']=compare(read(after[1]),current)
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
    except (OSError,ValueError,TypeError,OverflowError,ET.ParseError):
        print(json.dumps(dict(schema=1,read_only=True,error='review_unavailable')))
        return 2
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

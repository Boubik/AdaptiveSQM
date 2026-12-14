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
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import identity_system as identity

BACKUPS=Path('/conf/backup')
KNOWN={'revision','system','interfaces','filter','nat','OPNsense','aliases',
       'gateways','staticroutes','dhcpd','dhcpdv6','dnsmasq','unbound','ppps',
       'virtualip','openvpn','ipsec','wireguard','cron','schedules','shaper',
       'load_balancer','hasync','syslog','cert','ca','monit','ntpd','vlans'}
MAX_ENTRIES=4096
# Fixed structural labels only. Unknown plugin and field names are never
# exported; the local operator can inspect them in the vendor backup diff.
MODELS={
    'acmeclient':'AcmeClient','acme':'ACME','dyndns':'DynDNS','ddclient':'DDclient',
    'dynamicdns':'DynamicDNS','trafficshaper':'TrafficShaper','firewall':'Firewall',
    'filter':'Filter','nat':'NAT','interfaces':'Interfaces','routing':'Routing',
    'gateways':'Gateways','aliases':'Aliases','nginx':'Nginx','caddy':'Caddy',
    'haproxy':'HAProxy','crowdsec':'CrowdSec','suricata':'Suricata','ids':'IDS',
    'monit':'Monit','cron':'Cron','syslog':'Syslog','unbound':'Unbound',
    'dnsmasq':'Dnsmasq','kea':'Kea','dhcp':'DHCP','wireguard':'Wireguard',
    'openvpn':'OpenVPN','ipsec':'IPsec','trust':'Trust','system':'System',
    'proxy':'Proxy','captiveportal':'CaptivePortal','bind':'Bind','freeradius':'FreeRADIUS',
    'netflow':'Netflow','insight':'Insight','hostwatch':'Hostwatch','ntpd':'NTPd',
    'zenarmor':'Zenarmor','squid':'Squid','acme_client':'ACMEClient',
    'quagga':'Quagga','frr':'FRR','qemuguestagent':'QemuGuestAgent',
    'firmware':'Firmware','mvc':'MVC','webgui':'WebGUI','auth':'Auth',
    'ntopng':'Ntopng','wol':'WOL','backup':'Backup','tinc':'Tinc',
    'swanctl':'Swanctl','upnp':'UPnP','smart':'SMART','siproxd':'Siproxd',
    'radvd':'Radvd','openconnect':'OpenConnect','zabbixagent':'ZabbixAgent',
    'ddclientaccount':'DDclientAccount','adaptive_sqm':'AdaptiveSQM',
}
FIELD_NAMES={name.casefold():name for name in (
    'general','settings','config','configuration','accounts','account','services','service',
    'certificates','certificate','certs','cert','actions','action','automations','automation',
    'validations','validation','challenges','challenge','domains','domain','hosts','host',
    'clients','client','connections','connection','servers','server','entries','entry',
    'rules','rule','pipes','pipe','queues','queue','aliases','alias','jobs','job',
    'status','state','enabled','enable','lastRun','lastUpdate','lastUpdated','lastCheck',
    'lastRenewal','lastStatus','lastResult','lastSuccess','lastFailure','lastIP',
    'lastIP4','lastIP6','currentIP','cachedIP','lastIPUpdate','lastAttempt',
    'updated','updated_at','timestamp','time','mtime','date','last_change','last_updated',
    'last_update','last_run','last_check','last_status','last_ip','last_success',
    'ip','ipaddr','address','username','password','token','secret','key','description',
    'uuid','version','provider','interface','type','name','result','error','message',
    'certificateRef','certRef','statusCode','statusMessage','renewal','renewals',
    'renewalDate','expiry','expires','validFrom','validTo','cache','runtime','data',
    'dns','dns01','http01','settings','accountlist','certlist','automationlist',
    'validationlist','serviceSettings','acme','ddclient','dyndns','accountId',
)}
MAX_MODEL_ROWS=64
MAX_DIFF_DEPTH=10
MAX_DIFF_VISITS=20000


def checked(stage,operation,*args,**kwargs):
    return identity.source_step(stage,operation,*args,**kwargs)


def stamp(value):
    return datetime.fromtimestamp(value,timezone.utc).isoformat(timespec='seconds')


def document(data):
    if type(data) is not bytes or not 0<len(data)<=identity.LIMIT or b'\x00' in data or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',data,re.I):
        raise ValueError('Unsupported config')
    root=ET.fromstring(data,parser=ET.XMLParser(target=ET.TreeBuilder(
        insert_comments=True,insert_pis=True)))
    if root.tag!='opnsense':
        raise ValueError('Unexpected root')
    return root


def sections(data):
    root=document(data)
    result={}
    for node in root:
        key=node.tag if isinstance(node.tag,str) and node.tag in KNOWN else 'other'
        result.setdefault(key,[]).append(ET.tostring(node,encoding='utf-8'))
    return result


def model_changes(before,after):
    """Bounded structural comparison, never export raw tags, values or IDs.

    Ordering within repeated fields is significant. Unknown fields collapse
    to a fixed label; this result is diagnostic only, not an approval proof.
    """
    left=document(before).findall('OPNsense')
    right=document(after).findall('OPNsense')
    if len(left)!=1 or len(right)!=1:
        return dict(models=[],complete=False,reason='model_root_not_unique')
    def groups(node):
        result={}
        for child in node:
            result.setdefault(child.tag,[]).append(child)
        return result
    def same(a,b):
        return ET.tostring(a,encoding='utf-8')==ET.tostring(b,encoding='utf-8')
    def label(tag,known):
        return known.get(tag.casefold(),'other') if isinstance(tag,str) else 'other'
    rows={}
    complete=True
    visits=0
    def record(path,kind):
        nonlocal complete
        if path not in rows and len(rows)>=MAX_MODEL_ROWS:
            complete=False
            return
        rows.setdefault(path,set()).add(kind)
    def walk(a,b,path,depth):
        nonlocal complete,visits
        visits+=1
        if visits>MAX_DIFF_VISITS or depth>MAX_DIFF_DEPTH:
            complete=False
            record(path,'comparison_limit')
            return
        if same(a,b):
            return
        if a.attrib!=b.attrib:
            record(path,'attributes_changed')
        if a.text!=b.text:
            record(path,'text_changed')
        if a.tail!=b.tail:
            record(path,'tail_changed')
        ag,bg=groups(a),groups(b)
        if [c.tag for c in a]!=[c.tag for c in b]:
            record(path,'child_structure_changed')
        # Sorting is unnecessary: report ordering is normalized below, and
        # XML comments have non-string tags that cannot be sorted with strings.
        for tag in dict.fromkeys(list(ag)+list(bg)):
            aa,bb=ag.get(tag,[]),bg.get(tag,[])
            child_path=path+'/'+label(tag,FIELD_NAMES)
            if len(aa)!=len(bb):
                record(child_path,'count_changed')
            for x,y in zip(aa,bb):
                walk(x,y,child_path,depth+1)
                if visits>MAX_DIFF_VISITS:
                    return
    ag,bg=groups(left[0]),groups(right[0])
    for tag in dict.fromkeys(list(ag)+list(bg)):
        aa,bb=ag.get(tag,[]),bg.get(tag,[])
        path=label(tag,MODELS)
        if len(aa)!=len(bb):
            record(path,'count_changed')
        for x,y in zip(aa,bb):
            walk(x,y,path,0)
            if visits>MAX_DIFF_VISITS:
                break
        if visits>MAX_DIFF_VISITS:
            break
    if (left[0].attrib!=right[0].attrib or left[0].text!=right[0].text or
            left[0].tail!=right[0].tail or
            [c.tag for c in left[0]]!=[c.tag for c in right[0]]):
        record('model_root','structure_or_metadata_changed')
    models=sorted({path.split('/')[0] for path in rows})
    return dict(models=models,complete=complete,
                changes=[dict(path=path,kinds=sorted(kinds)) for path,kinds in sorted(rows.items())])


def compare(before,after):
    left,right=sections(before),sections(after)
    changed=sorted(k for k in left.keys()|right.keys() if left.get(k)!=right.get(k))
    result=dict(exact_bytes_equal=before==after,
                revision_only=before!=after and identity.revision_only_change(before,after),
                changed_sections=changed,
                note='Structural categories only; empty categories do not prove byte equality.')
    if 'OPNsense' in changed:
        result['opnsense_models']=model_changes(before,after)
    return result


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


def scoped_inputs():
    import adaptive_sqm as sqm
    import service_identity
    state=Path('/var/db/adaptive_sqm')
    fd=os.open(state,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd)
        if st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o700:
            raise ValueError('Unsafe state directory')
        row=service_identity.read_record(fd)
        binding=sqm.load_binding(state/'binding.json')
        if row is None or row['phase']!='owned' or binding is None:
            raise ValueError('Missing owned binding or identity')
        return binding,row
    finally:
        os.close(fd)


def scoped_compare(before,after,binding,row):
    import adaptive_sqm as sqm
    left,_=sqm.runtime_shaper_scope(before,binding)
    right,_=sqm.runtime_shaper_scope(after,binding)
    def clear(data):
        try:
            identity.valid_allocation(row,identity.configured_ids(data))
            return True
        except identity.IdentitySourceError as exc:
            if exc.code in ('allocation_conflict','configured_name_conflict'):
                return False
            raise
    a,b=clear(before),clear(after)
    return dict(bound_shaper_unchanged=left==right,
                reserved_identity_clear_before=a,reserved_identity_clear_after=b,
                scoped_configuration_unchanged=left==right and a and b,
                note='Configuration comparison only; not a live ownership or write authorization.')


def review(at,*,runtime_scope=False):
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
    inputs=attempt('runtime_scope_inputs',scoped_inputs) if runtime_scope else None
    for left,right in (('before','current'),('before','after'),('after','current')):
        if left in snapshots and right in snapshots:
            key=left+'_to_'+right
            comparison=attempt(key,compare,snapshots[left],snapshots[right])
            if comparison is not None:
                if inputs is not None:
                    scope=attempt(key+'_scope',scoped_compare,snapshots[left],snapshots[right],*inputs)
                    if scope is not None:
                        comparison['runtime_scope']=scope
                result['comparisons'][key]=comparison
    result['ok']=bool(result['comparisons']) and not result['errors']
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--at',required=True,help='Fault timestamp, including timezone')
    p.add_argument('--runtime-scope',action='store_true',help='Compare actual saved binding and reserved identity dependencies')
    args=p.parse_args()
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Native root required')
        date=datetime.fromisoformat(args.at.replace('Z','+00:00'))
        if date.tzinfo is None:
            raise ValueError('Timezone required')
        result=review(date.timestamp(),runtime_scope=args.runtime_scope)
    except identity.IdentitySourceError as exc:
        print(json.dumps(dict(schema=1,read_only=True,error='review_unavailable',reason=exc.code)))
        return 2
    except (OSError,ValueError,TypeError,OverflowError,ET.ParseError,KeyError,RecursionError):
        print(json.dumps(dict(schema=1,read_only=True,error='review_unavailable',reason='invalid_request_or_source')))
        return 2
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

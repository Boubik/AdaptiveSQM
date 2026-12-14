"""Experimental FreeBSD local identity adapter for explicit provisioning.

No usermod, userdel, groupmod or groupdel. The caller owns the installer
and identity locks. Configuration and account readers are not atomic
against unrelated privileged writers.
"""
import errno
import os
import stat
import subprocess
import xml.etree.ElementTree as ET

import service_identity as identity

MIN_ID=1500
MAX_ID=1999
CLASS='default'
LIMIT=32*1024*1024
CONFIG='/conf/config.xml'
MASTER='/etc/master.passwd'
GROUP='/etc/group'


class IdentitySourceError(ValueError):
    """Fixed diagnostic code, never raw account data or exception text."""
    def __init__(self,code):
        super().__init__(code)
        self.code=code


def source_step(stage,operation,*args,**kwargs):
    try:
        return operation(*args,**kwargs)
    except IdentitySourceError as exc:
        raise IdentitySourceError(stage+':'+exc.code) from exc
    except OSError as exc:
        kind={errno.ENOENT:'missing',errno.ELOOP:'symlink_refused',
              errno.EACCES:'permission_denied',errno.EPERM:'permission_denied',
              errno.ENOTDIR:'not_directory'}.get(exc.errno,'io_error')
        raise IdentitySourceError(stage+':'+kind) from exc
    except UnicodeError as exc:
        raise IdentitySourceError(stage+':invalid_encoding') from exc
    except (ValueError,KeyError,RuntimeError) as exc:
        raise IdentitySourceError(stage+':invalid_or_inconsistent') from exc


def read_fixed(path,limit=LIMIT,private=False,*,owner_check=None):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        st=os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise IdentitySourceError('not_regular')
        if owner_check is None:
            if st.st_uid!=os.geteuid():
                raise IdentitySourceError('owner_mismatch')
        else:
            owner_check(st)
        if st.st_mode&0o022 or (private and st.st_mode&0o077):
            raise IdentitySourceError('unsafe_mode')
        if st.st_nlink!=1:
            raise IdentitySourceError('link_count')
        if st.st_size>limit:
            raise IdentitySourceError('size_limit')
        data=stream.read(limit+1)
        after=os.fstat(stream.fileno())
        if (len(data)>limit or len(data)!=st.st_size or
                (st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_uid,st.st_gid,st.st_mode,st.st_nlink)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns,after.st_uid,after.st_gid,after.st_mode,after.st_nlink) or
                not os.path.samestat(after,os.lstat(path))):
            raise IdentitySourceError('source_changed')
    return data


def check_config_owner(st,users,groups):
    """Only OPNsense's documented root/wwwonly:wheel configuration owners.

    The exception applies exclusively to config.xml, never the account DB,
    installer receipt, executable, or other root-owned state.
    """
    import pwd
    import grp
    wheel=[g for g in groups if g[0]=='wheel']
    if (len(wheel)!=1 or wheel[0][1]!=0 or st.st_gid!=0 or
            grp.getgrnam('wheel').gr_gid!=0 or grp.getgrgid(0).gr_name!='wheel'):
        raise IdentitySourceError('config_group_mismatch')
    if st.st_uid==0:
        return
    matches=[u for u in users if u[0]=='wwwonly']
    if (len(matches)!=1 or matches[0][1]!=st.st_uid or
            not identity.identifier(st.st_uid) or
            sum(u[1]==st.st_uid for u in users)!=1):
        raise IdentitySourceError('owner_mismatch')
    try:
        by_name=pwd.getpwnam('wwwonly')
        by_uid=pwd.getpwuid(st.st_uid)
    except KeyError as exc:
        raise IdentitySourceError('config_owner_nss_mismatch') from exc
    if (by_name.pw_name!='wwwonly' or by_name.pw_uid!=st.st_uid or
            by_uid.pw_name!='wwwonly' or by_uid.pw_uid!=st.st_uid):
        raise IdentitySourceError('config_owner_nss_mismatch')


def read_config(local):
    users,groups=local
    return read_fixed(CONFIG,owner_check=lambda st:check_config_owner(st,users,groups))


def configured_ids(data):
    # No DTD or entity expansion, and no config contents in diagnostics.
    if b'\x00' in data or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise IdentitySourceError('xml_unsupported')
    try:
        root=ET.fromstring(data)
    except ET.ParseError as exc:
        raise IdentitySourceError('xml_parse') from exc
    system=root.find('system')
    if root.tag!='opnsense' or system is None or len(root.findall('system'))!=1:
        raise IdentitySourceError('xml_system_missing')
    used=set()
    for tag,key in (('user','uid'),('group','gid')):
        for item in system.findall(tag):
            name=item.findtext('name')
            value=item.findtext(key)
            if name is None or not name.strip():
                raise IdentitySourceError('configured_name_invalid')
            if name.strip().casefold()==identity.NAME:
                raise IdentitySourceError('configured_name_conflict')
            if value is None or not value.strip().isascii() or not value.strip().isdigit():
                raise IdentitySourceError('configured_id_invalid')
            number=int(value.strip())
            if not 0<=number<2**32-1:
                raise IdentitySourceError('configured_id_invalid')
            used.add(number)
            if tag=='group':
                for member in item.findall('member'):
                    for value in (member.text or '').split(','):
                        value=value.strip()
                        if not value:
                            continue
                        if not value.isascii() or not value.isdigit() or int(value)>=2**32-1:
                            raise IdentitySourceError('configured_membership_invalid')
                        used.add(int(value))
    return used


def revision_neutral(data):
    """Mask only a unique, strictly shaped root revision metadata block.

    All other bytes, including whitespace, comments, rules, identities and
    unknown plugin data, must remain identical. No DTD or external entities.
    This is used only on a changed byte snapshot, not every read.
    """
    from xml.parsers import expat
    if type(data) is not bytes or not 0<len(data)<=LIMIT or b'\x00' in data:
        raise ValueError('Unsupported revision document')
    parser=expat.ParserCreate()
    path=[]
    fields=set()
    span=[]
    seen=0
    def refuse(*args):
        raise ValueError('Unsupported revision document')
    def inside():
        return path[:2]==['opnsense','revision']
    def start(name,attrs):
        nonlocal seen
        path.append(name)
        if len(path)==1 and name!='opnsense':
            refuse()
        if not inside():
            return
        if attrs:
            refuse()
        if len(path)==2:
            seen+=1
            index=parser.CurrentByteIndex
            if seen!=1 or data[index:index+10]!=b'<revision>':
                refuse()
            span.append(index+10)
        elif len(path)==3:
            if name not in ('time','username','description') or name in fields:
                refuse()
            fields.add(name)
        else:
            refuse()
    def end(name):
        if inside() and len(path)==2:
            index=parser.CurrentByteIndex
            if data[index:index+11]!=b'</revision>' or fields!={'time','username','description'}:
                refuse()
            span.append(index)
        path.pop()
    def text(value):
        if inside() and len(path)==2 and value.strip():
            refuse()
    def markup(*args):
        if inside():
            refuse()
    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.CharacterDataHandler=text
    parser.CommentHandler=markup
    parser.ProcessingInstructionHandler=markup
    parser.StartCdataSectionHandler=markup
    parser.StartDoctypeDeclHandler=refuse
    parser.EntityDeclHandler=refuse
    parser.ExternalEntityRefHandler=refuse
    try:
        parser.Parse(data,True)
    except expat.ExpatError as exc:
        raise ValueError('Unsupported revision document') from exc
    if seen!=1 or len(span)!=2 or span[1]<span[0]:
        refuse()
    return data[:span[0]]+data[span[1]:]


def revision_only_change(before,after):
    try:
        return revision_neutral(before)==revision_neutral(after)
    except (ValueError,TypeError,OverflowError):
        return False


def nginx_ban_neutral(data):
    """Remove only validated direct Nginx ban records and their indentation.

    Preserve all other bytes, including the Nginx model version, general
    configuration, TLS, WAF, aliases and all unknown plugin fields.
    """
    import ipaddress
    import re
    from xml.parsers import expat
    # The revision parser also rejects DTDs and unsupported revision shapes.
    data=revision_neutral(data)
    parser=expat.ParserCreate()
    path=[]
    spans=[]
    current=None
    values={}
    uuids=set()
    roots=0
    models=0
    ban_path=['opnsense','OPNsense','Nginx','ban']
    def refuse(*args):
        raise ValueError('Unsupported Nginx ban structure')
    def inside():
        return path[:4]==ban_path
    def start(name,attrs):
        nonlocal current,values,roots,models
        path.append(name)
        if path==['opnsense','OPNsense']:
            roots+=1
        if path==ban_path[:3]:
            models+=1
        if not inside():
            return
        if len(path)==4:
            uid=attrs.get('uuid','')
            if (set(attrs)!={'uuid'} or
                    not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',uid) or
                    uid.lower() in uuids or len(uuids)>=100000):
                refuse()
            uuids.add(uid.lower())
            current=parser.CurrentByteIndex
            values={}
        elif len(path)==5:
            if attrs or name not in ('ip','time') or name in values:
                refuse()
            values[name]=''
        else:
            refuse()
    def chars(value):
        if inside():
            if len(path)==4:
                if value.strip():
                    refuse()
            elif len(path)==5:
                name=path[-1]
                values[name]+=value
                if len(values[name])>128:
                    refuse()
        elif path==ban_path[:3] and value.strip():
            refuse()
    def end(name):
        nonlocal current
        if path==ban_path:
            if set(values)!={'ip','time'}:
                refuse()
            address=values['ip']
            when=values['time']
            if (address!=address.strip() or '%' in address or
                    not re.fullmatch(r'[0-9]{1,19}',when) or int(when)>2**63-1):
                refuse()
            ipaddress.ip_network(address,strict=False)
            end_at=parser.CurrentByteIndex
            if data[end_at:end_at+6]!=b'</ban>':
                refuse()
            while current>0 and data[current-1] in b' \t\r\n':
                current-=1
            spans.append((current,end_at+6))
            current=None
        path.pop()
    def markup(*args):
        if inside():
            refuse()
    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.CharacterDataHandler=chars
    parser.CommentHandler=markup
    parser.ProcessingInstructionHandler=markup
    parser.StartCdataSectionHandler=markup
    parser.StartDoctypeDeclHandler=refuse
    parser.EntityDeclHandler=refuse
    parser.ExternalEntityRefHandler=refuse
    try:
        parser.Parse(data,True)
    except expat.ExpatError as exc:
        raise ValueError('Unsupported Nginx ban structure') from exc
    if roots!=1 or models!=1:
        refuse()
    parts=[]
    previous=0
    for start_at,end_at in spans:
        if start_at<previous:
            refuse()
        parts.append(data[previous:start_at])
        previous=end_at
    parts.append(data[previous:])
    return b''.join(parts)


def nginx_ban_only_change(before,after):
    if before==after or revision_only_change(before,after):
        return False
    try:
        return nginx_ban_neutral(before)==nginx_ban_neutral(after)
    except (ValueError,TypeError,OverflowError):
        return False


def local_records(master,group):
    text=master.decode('utf-8')
    users,groups=identity.parse_fixture(text,group.decode('utf-8'))
    for line in text.splitlines():
        if not line or line.startswith('#'):
            continue
        fields=line.split(':')
        if fields[0]==identity.NAME and (fields[4] not in ('',CLASS) or
                fields[5]!='0' or fields[6]!='0'):
            raise IdentitySourceError('login_class_or_expiry')
    return users,groups


def reconcile(local,nss):
    """Check exact target rows in local files and NSS; union IDs for allocation."""
    lu,lg=local
    nu,ng,extra=nss
    for left,right in ((lu,nu),(lg,ng)):
        if [x for x in left if x[0]==identity.NAME]!=[x for x in right if x[0]==identity.NAME]:
            raise IdentitySourceError('local_nss_mismatch')
    # Use NSS records for the normal lifecycle, but reject hidden local
    # aliases and memberships by including every distinct local record.
    return (nu+[x for x in lu if x not in nu],
            ng+[x for x in lg if x not in ng],extra)


def used_ids(users,groups,configured):
    return set(configured)|{u[1] for u in users}|{u[2] for u in users}|{g[1] for g in groups}


def direct_free(number):
    import pwd
    import grp
    for getter in (pwd.getpwuid,grp.getgrgid):
        try:
            getter(number)
        except KeyError:
            continue
        return False
    return True


def allocate(users,groups,configured,available=direct_free):
    used=used_ids(users,groups,configured)
    for number in range(MAX_ID,MIN_ID-1,-1):
        if number not in used and available(number):
            return number
    raise IdentitySourceError('allocation_exhausted')


def valid_allocation(row,configured):
    identity.valid_record(row)
    if (row['uid']!=row['gid'] or not MIN_ID<=row['uid']<=MAX_ID or
            row['uid'] in configured):
        raise IdentitySourceError('allocation_conflict')


def commands(row,alternate=None):
    valid_allocation(row,set())
    base=('/usr/sbin/pw',) if alternate is None else ('/usr/sbin/pw','-V',str(alternate))
    # Explicit class, expiry, group and disabled password. Ignore host
    # pw.conf defaults (including additional group or NIS configuration).
    return (base+('groupadd','-C','/dev/null','-n',identity.NAME,'-g',str(row['gid'])),
            base+('useradd','-C','/dev/null','-n',identity.NAME,'-u',str(row['uid']),
                  '-g',identity.NAME,'-G','','-L',CLASS,'-e','0','-p','0','-d',identity.HOME,
                  '-s',identity.SHELL,'-w','no','-c',identity.marker(row)))


def run_command(args):
    subprocess.run(args,check=True,timeout=15,stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                   env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'},close_fds=True)


class System:
    """Fixed real source adapter, no account mutation unless explicitly called."""
    def __init__(self,*,allow_revision_changes=False,allow_nginx_ban_changes=False):
        if type(allow_revision_changes) is not bool or type(allow_nginx_ban_changes) is not bool:
            raise ValueError('Invalid revision policy')
        self.allow_revision_changes=allow_revision_changes
        self.allow_nginx_ban_changes=allow_nginx_ban_changes
        self.last_change=None
        self.config=None
        self.configured=set()

    def records(self):
        if os.path.lexists(identity.HOME):
            raise IdentitySourceError('service_home_exists')
        master=source_step('master_read',read_fixed,MASTER,private=True)
        group=source_step('group_read',read_fixed,GROUP)
        local=source_step('local_parse',local_records,master,group)
        before=source_step('config_read',read_config,local)
        change=None
        if self.config is not None and self.config!=before:
            if self.allow_revision_changes and revision_only_change(self.config,before):
                change='revision'
            elif self.allow_nginx_ban_changes and nginx_ban_only_change(self.config,before):
                change='nginx_bans'
            else:
                raise IdentitySourceError('config_changed')
        # Reuse parsed IDs only after a fresh exact-byte read or proof that
        # every byte outside validated revision/ban records is identical.
        # Local/NSS reconciliation, ownership and second reads remain mandatory.
        configured=(source_step('config_parse',configured_ids,before)
                    if self.config is None else self.configured)
        nss=source_step('nss_lookup',identity.system_records)
        result=source_step('local_nss_reconcile',reconcile,local,nss)
        if (source_step('master_recheck',read_fixed,MASTER,private=True)!=master or
                source_step('group_recheck',read_fixed,GROUP)!=group or
                source_step('config_recheck',read_config,local)!=before):
            raise IdentitySourceError('account_sources_changed')
        self.config=before
        self.last_change=change
        self.configured=frozenset(configured)
        return result

    def verify_row(self,row):
        valid_allocation(row,self.configured)

    def validate_preview(self,row,users,groups,status):
        self.candidate=None
        if row is not None:
            self.verify_row(row)
        if status=='absent':
            self.candidate=source_step('allocation',allocate,users,groups,self.configured)
        elif status=='planned_absent':
            if row['uid'] in used_ids(users,groups,self.configured) or not direct_free(row['uid']):
                raise IdentitySourceError('planned_id_occupied')
            self.candidate=row['uid']
        elif status in ('owned','recoverable_complete'):
            self.candidate=row['uid']

    def provision(self,store,*,expected=None,guard=lambda:None,allocation_review=lambda row:None):
        guard()
        row=store.load()
        users,groups,extra=self.records()
        status=identity.lifecycle(users,groups,row,extra)
        self.validate_preview(row,users,groups,status)
        if status not in ('absent','planned_absent','owned','recoverable_complete'):
            raise ValueError('Identity provisioning blocked')
        if expected is not None and self.candidate!=expected:
            raise ValueError('Reviewed numeric identity changed')
        if status in ('owned','recoverable_complete') and extra is None:
            raise ValueError('Missing supplementary group evidence')
        if status in ('absent','planned_absent'):
            allocation_review(dict(uid=self.candidate,gid=self.candidate))
        def records():
            guard()
            return self.records()
        def group(row):
            guard()
            allocation_review(row)
            guard()
            self.create_group(row)
        def user(row):
            guard()
            allocation_review(row)
            guard()
            self.create_user(row)
        result=identity.provision(store,records,group,user,
                                  self.candidate,self.candidate)
        guard()
        users,groups,extra=self.records()
        self.verify_row(result)
        if extra is None or identity.lifecycle(users,groups,result,extra)!='owned' or store.load()!=result:
            raise ValueError('Final identity verification failed')
        return result

    def create_group(self,row):
        users,groups,extra=self.records()
        self.verify_row(row)
        if (identity.lifecycle(users,groups,row,extra)!='planned_absent' or
                row['uid'] in used_ids(users,groups,self.configured) or not direct_free(row['uid'])):
            raise ValueError('Identity allocation no longer free')
        run_command(commands(row)[0])

    def create_user(self,row):
        users,groups,extra=self.records()
        self.verify_row(row)
        if identity.lifecycle(users,groups,row,extra)!='partial_group_blocked':
            raise ValueError('Identity group no longer verified')
        import pwd
        try:
            pwd.getpwuid(row['uid'])
        except KeyError:
            pass
        else:
            raise ValueError('Service UID no longer free')
        run_command(commands(row)[1])

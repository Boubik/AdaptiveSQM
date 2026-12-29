"""Experimental FreeBSD local identity adapter for explicit provisioning.

No usermod, userdel, groupmod or groupdel. The caller owns the installer
and identity locks. Configuration and account readers are not atomic
against unrelated privileged writers.
"""
from contextlib import contextmanager
import errno
import fcntl
import time
import hashlib
import io
import os
import re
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


_TRANSIENT=frozenset({'account_sources_changed'} | {
    stage+':'+reason for stage in ('config_read','config_recheck')
    for reason in ('source_changed','missing','config_lock_busy')})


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


def file_stamp(st):
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns,
            st.st_uid,st.st_gid,st.st_mode,st.st_nlink)


def read_fixed(path,limit=LIMIT,private=False,*,owner_check=None,shared_lock=False,
               snapshot=False,cached=None,account_snapshot=False,compare=None):
    if compare is not None and (not shared_lock or not snapshot or type(compare) is not bytes):
        raise ValueError('Invalid comparison snapshot')
    # Account snapshots are only for the trusted read-only observation's
    # local bracket; never accept this mode for arbitrary paths or owners.
    if account_snapshot:
        if (path not in (MASTER,GROUP) or shared_lock or owner_check is not None
                or not snapshot or (path==MASTER and not private)):
            raise ValueError('Invalid account snapshot')
    elif (snapshot or cached is not None) and not shared_lock:
        raise ValueError('Configuration snapshot requires shared lock')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    # Single bounded read or a validated snapshot hit. A buffered
    # reader would allocate an unused read-ahead buffer on every hit.
    with os.fdopen(fd,'rb',buffering=0) as stream:
        if shared_lock:
            # OPNsense Config::save holds LOCK_EX on this same inode while
            # truncating/writing/flushing/backing up. Never read mid-write.
            # Nonblocking avoids lock-order deadlocks with the vendor reload lock.
            try:
                fcntl.flock(stream.fileno(),fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise IdentitySourceError('config_lock_busy') from exc
        st=os.fstat(stream.fileno())
        if shared_lock and (st.st_nlink==0 or not os.path.samestat(st,os.lstat(path))):
            raise IdentitySourceError('source_changed')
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
        stamp=file_stamp(st)
        # A cache hit still opens and validates the file and its path.
        # Configuration reads also hold the vendor shared lock; local account
        # files have no cooperating vendor lock and use the full stat bracket.
        if cached is not None and cached[0]==stamp:
            data=cached[1]
        elif compare is not None and len(compare)==st.st_size:
            # First read of a new observation still checks EVERY byte.
            # Only unchanged content may borrow the previous immutable object.
            # Reuse a single private buffer only within this locked read.
            # startswith compares the full buffer in C. No memoryview of
            # the full XML or mutable content escapes the descriptor.
            chunk=48*1024
            block=bytearray(min(chunk,st.st_size))
            for offset in range(0,st.st_size,chunk):
                remaining=st.st_size-offset
                if remaining<len(block):
                    del block[remaining:]
                if stream.readinto(block)!=len(block):
                    raise IdentitySourceError('source_changed')
                if not compare.startswith(block,offset):
                    # Late XML change. The locked prefix was compared byte
                    # for byte. Keep the differing block and read only the
                    # bounded suffix. Early changes still use a single read
                    # to avoid allocating a second large copy of the file.
                    tail=remaining-len(block)
                    # A verified prefix saves a second pass even for
                    # medium files. Keep the existing 384 KiB upper bound.
                    suffix_limit=max(chunk,min(8*chunk,st.st_size//4))
                    if offset and tail<=suffix_limit:
                        suffix=stream.read(tail+1)
                        if len(suffix)!=tail:
                            raise IdentitySourceError('source_changed')
                        data=b''.join((memoryview(compare)[:offset],block,suffix))
                    else:
                        stream.seek(0)
                        data=stream.read(st.st_size+1)
                    del block
                    break
            else:
                if stream.read(1):
                    raise IdentitySourceError('source_changed')
                data=compare
        else:
            data=stream.read(st.st_size+1)
        after=os.fstat(stream.fileno())
        if (len(data)>limit or len(data)!=st.st_size or
                stamp!=file_stamp(after) or
                not os.path.samestat(after,os.lstat(path))):
            raise IdentitySourceError('source_changed')
    return (stamp,data) if snapshot else data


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
    return read_fixed(CONFIG,owner_check=lambda st:check_config_owner(st,users,groups),shared_lock=True)


def read_config_snapshot(local,cached=None,*,compare=None):
    users,groups=local
    return read_fixed(CONFIG,owner_check=lambda st:check_config_owner(st,users,groups),
                      shared_lock=True,snapshot=True,cached=cached,compare=compare)


_XML_DECLARATION=re.compile(br'<!\s*(?:DOCTYPE|ENTITY)\b',re.I)


def _unsupported_declaration(data):
    # Quickly skip documents with no markup declarations. With a sparse
    # exclamation mark (passwords, messages) avoid scanning every XML tag
    # in the regex engine. Bound the number of Python probes on dense input.
    start=0
    # Allow more single-byte scans on large sparse plugin documents.
    # Dense runs switch immediately after four nearby markers.
    for index in range(4+min(60,len(data)>>15)):
        pos=data.find(b'!',start)
        if pos<0:
            return False
        if pos and data[pos-1]==ord('<') and _XML_DECLARATION.match(data,pos-1):
            return True
        start=pos+1
        if index>=3 and start<(index+1)*1024:
            break
    return _XML_DECLARATION.search(data,start-1) is not None



def parse_config(data):
    # Shared bounded parser for trusted local configuration. No DTD or entity
    # expansion, and no config contents in diagnostics.
    if (type(data) is not bytes or not 0<len(data)<=LIMIT or b'\x00' in data or
            _unsupported_declaration(data)):
        raise IdentitySourceError('xml_unsupported')
    try:
        # Feed large documents in bounded chunks through ElementTree.
        # Parse to EOF, retaining the full tree for external UUID references.
        if len(data)>=1024*1024:
            with io.BytesIO(data) as stream:
                return ET.parse(stream).getroot()
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise IdentitySourceError('xml_parse') from exc


def configured_ids(data):
    return configured_ids_tree(parse_config(data))


def _identity_text(item,key,error):
    # One direct-child scan. Do not materialise a list of duplicate
    # identity fields from a malformed configuration.
    nodes=item.iterfind(key)
    node=next(nodes,None)
    if node is None or len(node) or not node.text or next(nodes,None) is not None:
        raise IdentitySourceError(error)
    return node.text.strip()


def _configured_number(value,error):
    if not value.isascii() or not value.isdigit():
        raise IdentitySourceError(error)
    digits=value.lstrip('0') or '0'
    if len(digits)>10 or (number:=int(digits))>=2**32-1:
        raise IdentitySourceError(error)
    return number


def configured_ids_tree(root):
    systems=root.iterfind('system')
    system=next(systems,None)
    if root.tag!='opnsense' or system is None or next(systems,None) is not None:
        raise IdentitySourceError('xml_system_missing')
    used=set()
    for tag,key in (('user','uid'),('group','gid')):
        for item in system.iterfind(tag):
            name=_identity_text(item,'name','configured_name_invalid')
            if not name:
                raise IdentitySourceError('configured_name_invalid')
            if name.casefold()==identity.NAME:
                raise IdentitySourceError('configured_name_conflict')
            value=_identity_text(item,key,'configured_id_invalid')
            used.add(_configured_number(value,'configured_id_invalid'))
            if tag=='group':
                for member in item.iterfind('member'):
                    if len(member):
                        raise IdentitySourceError('configured_membership_invalid')
                    # OPNsense also emits one member per element. Do not
                    # allocate a regex iterator for a plain decimal ID.
                    text=member.text
                    if not text:
                        continue
                    if ',' not in text:
                        value=text.strip()
                        if value:
                            used.add(_configured_number(value,'configured_membership_invalid'))
                        continue
                    # Preserve empty fields without materialising a token list.
                    for token in re.finditer('[^,]+',text):
                        value=token.group().strip()
                        if value:
                            used.add(_configured_number(value,'configured_membership_invalid'))
    return used


def _revision_span(data):
    """Mask only a unique, strictly shaped root revision metadata block.

    All other bytes, including whitespace, comments, rules, identities and
    unknown plugin data, must remain identical. No DTD or external entities.
    This is used only on a changed byte snapshot, not every read.
    """
    from xml.parsers import expat
    if type(data) is not bytes or not 0<len(data)<=LIMIT or b'\x00' in data:
        raise ValueError('Unsupported revision document')
    # Do not retain a Python dictionary of every distinct plugin tag.
    # Handlers compare by value and never depend on interned names.
    parser=expat.ParserCreate(intern=None)
    # Expat validates nesting. Retain only depth and whether the
    # current root child is the one permitted revision element.
    depth=0
    revision=False
    fields=set()
    span=[]
    seen=0
    def refuse(*args):
        raise ValueError('Unsupported revision document')
    def start(name,attrs):
        nonlocal seen,depth,revision
        depth+=1
        if depth==1:
            if name!='opnsense':
                refuse()
            return
        if depth==2:
            revision=name=='revision'
        if not revision:
            return
        if attrs:
            refuse()
        if depth==2:
            seen+=1
            index=parser.CurrentByteIndex
            if seen!=1 or not data.startswith(b'<revision>',index):
                refuse()
            span.append(index+10)
            parser.CharacterDataHandler=text
        elif depth==3:
            if name not in ('time','username','description') or name in fields:
                refuse()
            fields.add(name)
        else:
            refuse()
    def end(name):
        nonlocal depth,revision
        if revision and depth==2:
            index=parser.CurrentByteIndex
            if not data.startswith(b'</revision>',index) or fields!={'time','username','description'}:
                refuse()
            span.append(index)
            parser.CharacterDataHandler=None
            revision=False
        depth-=1
    def text(value):
        if depth==2 and value.strip():
            refuse()
    def markup(*args):
        if revision:
            refuse()
    parser.StartElementHandler=start
    parser.EndElementHandler=end
    parser.CommentHandler=markup
    parser.ProcessingInstructionHandler=markup
    parser.StartCdataSectionHandler=markup
    parser.StartDoctypeDeclHandler=refuse
    parser.EntityDeclHandler=refuse
    parser.ExternalEntityRefHandler=refuse
    try:
        # No character callbacks for unrelated plugin payloads. Feed bytes
        # through a bounded view while preserving Expat absolute offsets.
        view=memoryview(data)
        for offset in range(0,len(data),16384):
            parser.Parse(view[offset:offset+16384],offset+16384>=len(data))
    except expat.ExpatError as exc:
        raise ValueError('Unsupported revision document') from exc
    finally:
        # Break parser -> handlers -> parser without waiting for cyclic GC.
        # The handlers close over the complete private configuration.
        parser.StartElementHandler=parser.EndElementHandler=parser.CharacterDataHandler=None
    if seen!=1 or len(span)!=2 or span[1]<span[0]:
        refuse()
    return span


def revision_neutral(data):
    start,end=_revision_span(data)
    view=memoryview(data)
    return b''.join((view[:start],view[end:]))


def revision_only_change(before,after):
    try:
        if type(after) is not bytes or not 0<len(after)<=LIMIT:
            return False
        # A literal tag in a comment can only expand this outer bound.
        # This is a rejection filter only. Never infer XML identity here.
        left=right=-1
        if type(before) is bytes and 65536<=len(before)<=LIMIT:
            left=before.find(b'<revision>')
            right=before.rfind(b'</revision>')
            outer=memoryview(before)
            if (left<0 or right<=left or not after.startswith(outer[:left]) or
                    not after.endswith(outer[right:])):
                return False
        a,b=_revision_span(before)
        # Reject changes outside the only possible replacement span
        # before parsing a second large plugin tree. Positive matches
        # still require complete validation of both XML documents.
        end=len(after)-(len(before)-b)
        if end<a:
            return False
        # The outer checks already proved equality up to the opening
        # tag and from the closing tag. Skip a second full comparison
        # only when Expat confirms those exact bounds. Both parsers
        # require a literal ten-byte opening tag at the same offset.
        if left<0 or a!=left+10 or b!=right:
            view=memoryview(before)
            if not after.startswith(view[:a]) or not after.endswith(view[b:]):
                return False
        return _revision_span(after)==[a,end]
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


def copy_records(records):
    # Local and NSS users are tuples of strings and integers. Isolate
    # mutable result lists, every membership list and supplementary IDs.
    users,groups=records[:2]
    result=(users.copy(),[(name,gid,members.copy()) for name,gid,members in groups])
    if len(records)==2:
        return result
    return (*result,None if records[2] is None else records[2].copy())


def reconcile(local,nss):
    """Check exact target rows in local files and NSS; union IDs for allocation."""
    lu,lg=local
    nu,ng,extra=nss
    for left,right in ((lu,nu),(lg,ng)):
        if [x for x in left if x[0]==identity.NAME]!=[x for x in right if x[0]==identity.NAME]:
            raise IdentitySourceError('local_nss_mismatch')
    # Use NSS records for the normal lifecycle, but reject hidden local
    # aliases and memberships by including every distinct local record.
    # Preserve ordered NSS output and local duplicates. Membership order
    # matters. Keep list equality for the small account sets common on routers.
    if len(lu)+len(lg)<64:
        return (nu+[x for x in lu if x not in nu],
                ng+[x for x in lg if x not in ng],extra)
    users=set(nu)
    groups={(name,gid,tuple(members)) for name,gid,members in ng}
    return (nu+[x for x in lu if x not in users],
            ng+[x for x in lg if (x[0],x[1],tuple(x[2])) not in groups],extra)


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
    def __init__(self,*,configuration_scope=None,scope_from_tree=False):
        # Provisioning/migration keep their original strict byte pin. Runtime
        # supplies a trusted projection of its actual configuration dependencies.
        if (configuration_scope is not None and not callable(configuration_scope) or
                type(scope_from_tree) is not bool or (scope_from_tree and configuration_scope is None)):
            raise ValueError('Invalid runtime configuration scope')
        self.configuration_scope=configuration_scope
        self.scope_from_tree=scope_from_tree
        self.config=None
        self.configured=set()
        self.scope=None
        self.projection=None
        self._local_digest=None
        self._local_records=None
        self._observing=False
        self._observation_cache=None
        self._account_observation=None

    @contextmanager
    def observation(self):
        """Reuse bytes only within a single trusted read-only measurement.

        No cache survives dispatch, failure, recovery or even the next sample.
        All non-observation calls keep the original two full locked reads.
        """
        if self.configuration_scope is None or self._observing:
            raise ValueError('Invalid configuration observation scope')
        self._observing=True
        self._observation_cache=None
        self._account_observation=None
        try:
            yield
        finally:
            self._observation_cache=None
            self._account_observation=None
            self._observing=False

    def records(self):
        # Scoped reads may collide with an ordinary OPNsense config save.
        # Only explicitly transient read-only conditions retry. No cached
        # proof is accepted on failure; the total extra sleep is at most .35 s.
        delays=(.05,.10,.20) if self.configuration_scope is not None else ()
        for attempt in range(len(delays)+1):
            try:
                return self._records()
            except IdentitySourceError as exc:
                self._observation_cache=None
                self._account_observation=None
                if attempt==len(delays) or exc.code not in _TRANSIENT:
                    raise
                time.sleep(delays[attempt])

    def _records(self):
        if os.path.lexists(identity.HOME):
            raise IdentitySourceError('service_home_exists')
        if self._observing:
            master_snapshot=source_step('master_read',read_fixed,MASTER,private=True,
                                        snapshot=True,account_snapshot=True)
            group_snapshot=source_step('group_read',read_fixed,GROUP,
                                       snapshot=True,account_snapshot=True)
            master,group=master_snapshot[1],group_snapshot[1]
        else:
            master=source_step('master_read',read_fixed,MASTER,private=True)
            group=source_step('group_read',read_fixed,GROUP)
        # Cache parsing by content digest only, never retain raw password files
        # on System. Every records() starts with fresh local bytes; NSS may be
        # reused inside one sample. Only the read-only post-check can skip
        # rereading bytes when the complete descriptor/path stamp is unchanged.
        # Scope mode is read-only and never mutates the cached records.
        source=(hashlib.sha256(master).digest(),hashlib.sha256(group).digest()) if self.configuration_scope is not None else None
        if self.configuration_scope is not None and self._local_digest==source:
            # Config ownership reads only. Copy before reconcile when its
            # result could expose a mutable local membership to the caller.
            local=self._local_records
        else:
            local=source_step('local_parse',local_records,master,group)
        if self._observing:
            if self._observation_cache is None and type(self.config) is bytes and len(self.config)>=262144:
                before_stamp,before=source_step('config_read',read_config_snapshot,local,compare=self.config)
            else:
                before_stamp,before=source_step('config_read',read_config_snapshot,local,self._observation_cache)
        else:
            before=source_step('config_read',read_config,local)
        changed=self.config!=before
        if self.config is not None and changed and self.configuration_scope is None:
            raise IdentitySourceError('config_changed')
        # Production runtime can share one validated local tree across both
        # checks. Nothing from this tree is retained after the read bracket.
        scope_input=before if changed else None
        if changed and self.scope_from_tree:
            scope_input=source_step('config_parse',parse_config,before)
            configured=source_step('config_parse',configured_ids_tree,scope_input)
        else:
            configured=(source_step('config_parse',configured_ids,before)
                        if changed else self.configured)
        scope,projection=self.scope,self.projection
        if changed and self.configuration_scope is not None:
            scope,projection=source_step('runtime_scope',self.configuration_scope,scope_input)
            # Drop the parsed tree before NSS and the second locked read.
            del scope_input
            if (type(scope) is not str or len(scope)!=64 or
                    any(c not in '0123456789abcdef' for c in scope) or type(projection) is not dict):
                raise IdentitySourceError('runtime_scope_invalid')
            if self.scope is not None and scope!=self.scope:
                raise IdentitySourceError('runtime_scope_changed')
        # NSS enumeration is expensive and does not change the credentials
        # of an already isolated process. Reuse it only inside this one
        # pre-dispatch read-only sample, with identical account bytes and
        # a freshly locked, identical config snapshot. All write, launch,
        # recovery and provisioning calls remain outside this scope.
        if not changed:
            # Equal bytes were checked above. Keep one copy alive during
            # account reconciliation and the independent post-check.
            before=self.config
        key=(source,before_stamp) if self._observing else None
        cached=self._account_observation
        if key is not None and cached is not None and cached[0]==key and not changed:
            result=copy_records(cached[1])
        else:
            nss=source_step('nss_lookup',identity.system_records)
            result=source_step('local_nss_reconcile',reconcile,local,nss)
            if local is self._local_records:
                # reconcile only borrows local membership lists for groups
                # missing from NSS. Copy those additions, not every NSS group.
                groups=result[1]
                for i in range(len(nss[1]),len(groups)):
                    name,gid,members=groups[i]
                    groups[i]=(name,gid,members.copy())
        if self._observing:
            if (source_step('master_recheck',read_fixed,MASTER,private=True,
                            snapshot=True,account_snapshot=True,cached=master_snapshot)!=master_snapshot or
                    source_step('group_recheck',read_fixed,GROUP,
                                snapshot=True,account_snapshot=True,cached=group_snapshot)!=group_snapshot):
                raise IdentitySourceError('account_sources_changed')
        elif (source_step('master_recheck',read_fixed,MASTER,private=True)!=master or
                source_step('group_recheck',read_fixed,GROUP)!=group):
            raise IdentitySourceError('account_sources_changed')
        if self._observing:
            # Only reuse an unchanged, previously parsed document within this
            # observation. First sight and XML changes require two full reads.
            # read_fixed still reopens, locks and checks path, owner and stamp.
            reuse=None if changed else (before_stamp,before)
            if changed and len(before)>=262144:
                # The first snapshot is fully parsed. Independently reopen
                # and compare every byte, including when stamps still match.
                after_stamp,after=source_step('config_recheck',read_config_snapshot,local,compare=before)
            else:
                after_stamp,after=source_step('config_recheck',read_config_snapshot,local,reuse)
            if before_stamp!=after_stamp or before!=after:
                raise IdentitySourceError('account_sources_changed')
        elif source_step('config_recheck',read_config,local)!=before:
            raise IdentitySourceError('account_sources_changed')
        if self.configuration_scope is not None and self._local_digest!=source:
            self._local_records=copy_records(local)
            self._local_digest=source
        if changed:
            self.config=before
        self.configured=frozenset(configured)
        self.scope,self.projection=scope,projection
        if self._observing:
            self._observation_cache=(before_stamp,self.config)
            if cached is None or cached[0]!=key or changed:
                self._account_observation=(key,copy_records(result))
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

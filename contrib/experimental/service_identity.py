"""Prospective dedicated service identity; no live account mutation.

An existing name is never adopted based solely on its properties. Production
ownership records are experimental; live installer lifecycle is separate.
"""
import fcntl
import json
from functools import lru_cache
import os
import re
import secrets
import stat

NAME='adaptive_sqm'
COMMENT='AdaptiveSQM isolated worker'
HOME='/nonexistent'
SHELL='/usr/sbin/nologin'


def identifier(v):
    return type(v) is int and 0<v<2**32-1


def receipt_valid(row):
    return (type(row) is dict and set(row)=={'schema','uid','gid'} and
            type(row['schema']) is int and row['schema']==1 and
            identifier(row['uid']) and identifier(row['gid']))


def check(users,groups,receipt=None,extra_groups=None,*,expected_comment=COMMENT):
    """Pure classification using trusted local account records.

    Users are (name, uid, gid, shell, home, password, comment).
    Groups are (name, gid, members). No passwords are returned or logged.
    """
    if receipt is not None and not receipt_valid(receipt):
        return 'conflict'
    u=[x for x in users if x[0]==NAME]
    g=[x for x in groups if x[0]==NAME]
    if not u and not g:
        return 'absent' if receipt is None else 'conflict'
    if len(u)!=1 or len(g)!=1 or receipt is None:
        return 'conflict'
    name,uid,gid,shell,home,password,comment=u[0]
    group,group_id,members=g[0]
    if (not identifier(uid) or not identifier(gid) or uid!=receipt['uid'] or
            gid!=receipt['gid'] or gid!=group_id or shell!=SHELL or home!=HOME or
            password not in ('*','*LOCKED**') or comment!=expected_comment or
            set(members)-{NAME}):
        return 'conflict'
    if (sum(x[1]==uid for x in users)!=1 or sum(x[1]==gid for x in groups)!=1 or
            any(x[0]!=NAME and x[2]==gid for x in users) or
            any(x[0]!=NAME and NAME in x[2] for x in groups) or
            (extra_groups is not None and set(extra_groups)!={gid})):
        return 'conflict'
    return 'owned'


def inspect_system(receipt=None):
    import pwd
    import grp
    users=[(u.pw_name,u.pw_uid,u.pw_gid,u.pw_shell,u.pw_dir,u.pw_passwd,u.pw_gecos)
           for u in pwd.getpwall()]
    groups=[(g.gr_name,g.gr_gid,g.gr_mem) for g in grp.getgrall()]
    # The real installer must read a root-owned receipt with no-follow
    # validation. This read-only experiment deliberately does not adopt one.
    try:
        u=pwd.getpwnam(NAME)
    except KeyError:
        extra=None
        if any(x[0]==NAME for x in users):
            return 'conflict'
    else:
        if not any(x[0]==NAME and x[1]==u.pw_uid for x in users):
            return 'conflict'
        extra=os.getgrouplist(NAME,u.pw_gid)
    try:
        g=grp.getgrnam(NAME)
    except KeyError:
        if any(x[0]==NAME for x in groups):
            return 'conflict'
    else:
        if not any(x[0]==NAME and x[1]==g.gr_gid for x in groups):
            return 'conflict'
    return check(users,groups,receipt,extra)


def fixture_commands(directory,uid,gid,*,comment=COMMENT):
    """Only commands for a private alternate account database, not /etc."""
    if not identifier(uid) or not identifier(gid):
        raise ValueError('Invalid fixture IDs')
    base=('/usr/sbin/pw','-V',str(directory))
    return (
        base+('groupadd','-n',NAME,'-g',str(gid)),
        base+('useradd','-n',NAME,'-u',str(uid),'-g',NAME,'-d',HOME,
              '-s',SHELL,'-w','no','-c',comment),
    )


def parse_fixture(master,group):
    users=[]
    for row in master.splitlines():
        if not row or row.startswith('#'):
            continue
        name,password,uid,gid,_,_,_,comment,home,shell=row.split(':')
        users.append((name,int(uid),int(gid),shell,home,password,comment))
    groups=[]
    for row in group.splitlines():
        if not row or row.startswith('#'):
            continue
        name,_,gid,members=row.split(':')
        groups.append((name,int(gid),members.split(',') if members else []))
    return users,groups


# Experimental provisioning receipt. No live account mutation is exposed.
RECEIPT='service-identity.json'
LOCK='service-identity.lock'
LIMIT=1024
NONCE=re.compile(r'[0-9a-f]{32}\Z')


def valid_record(row):
    if (type(row) is not dict or set(row)!={'schema','uid','gid','phase','nonce'} or
            type(row['schema']) is not int or row['schema']!=1 or
            not identifier(row['uid']) or not identifier(row['gid']) or
            row['phase'] not in ('planned','owned') or
            type(row['nonce']) is not str or NONCE.fullmatch(row['nonce']) is None):
        raise ValueError('Invalid identity ownership record')
    return row


def marker(row):
    return COMMENT+' '+valid_record(row)['nonce']


def lifecycle(users,groups,row=None,extra_groups=None):
    """Classify trusted account records; never create, adopt or remove an account.

    Group-only creation has no ownership marker, so it remains a manual
    recovery blocker even if the numeric GID matches the plan.
    """
    if row is None:
        if any(NAME in g[2] for g in groups):
            return 'conflict'
        return check(users,groups)
    valid_record(row)
    receipt=dict(schema=1,uid=row['uid'],gid=row['gid'])
    if check(users,groups,receipt,extra_groups,expected_comment=marker(row))=='owned':
        return 'owned' if row['phase']=='owned' else 'recoverable_complete'
    if row['phase']=='owned':
        return 'conflict'
    if (any(u[0]==NAME or u[1]==row['uid'] or u[2]==row['gid'] for u in users) or
            any(NAME in g[2] for g in groups)):
        return 'conflict'
    matches=[g for g in groups if g[0]==NAME or g[1]==row['gid']]
    if not matches:
        return 'planned_absent'
    if len(matches)==1 and matches[0][0]==NAME and matches[0][1]==row['gid'] and not matches[0][2]:
        return 'partial_group_blocked'
    return 'conflict'


def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError('Duplicate identity field')
        result[key]=value
    return result


class IdentityStore:
    """Private descriptor-relative ownership store with exclusive lifecycle lock.

    Caller must establish a protected ancestor and supply fresh trusted local
    account records under installer lifecycle coordination. This store alone
    cannot serialize unrelated administrators or account database writers.
    """
    def __init__(self,directory):
        self.directory=directory
        self.fd=self.lock=None

    def __enter__(self):
        if self.fd is not None or self.lock is not None:
            raise ValueError('Identity store already open')
        self.fd=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            info=os.fstat(self.fd)
            if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
                raise ValueError('Unsafe identity directory')
            self.lock=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,
                              0o600,dir_fd=self.fd)
            self._check(self.lock)
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def __exit__(self,*args):
        for attr in ('lock','fd'):
            fd=getattr(self,attr)
            if fd is not None:
                os.close(fd)
                setattr(self,attr,None)

    @staticmethod
    def _check(fd):
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or
                stat.S_IMODE(info.st_mode)!=0o600 or info.st_nlink!=1 or
                info.st_size>LIMIT):
            raise ValueError('Unsafe identity record')

    def _require_lock(self):
        if self.fd is None or self.lock is None:
            raise ValueError('Identity store not locked')

    def load(self):
        self._require_lock()
        return read_record(self.fd)

    def _write_new(self,name,row):
        self._require_lock()
        data=json.dumps(valid_record(row),sort_keys=True,separators=(',',':')).encode('ascii')
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        with os.fdopen(fd,'wb') as stream:
            self._check(stream.fileno())
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    def plan(self,users,groups,uid,gid):
        if self.load() is not None or lifecycle(users,groups)!='absent':
            raise ValueError('Identity already exists or provisioning pending')
        row=valid_record(dict(schema=1,uid=uid,gid=gid,phase='planned',nonce=secrets.token_hex(16)))
        if lifecycle(users,groups,row)!='planned_absent':
            raise ValueError('Identity allocation collision')
        self._write_new(RECEIPT,row)
        os.fsync(self.fd)
        if self.load()!=row:
            raise ValueError('Identity plan verification failed')
        return row

    def confirm(self,users,groups,extra_groups=None):
        row=self.load()
        if row is None or lifecycle(users,groups,row,extra_groups)!='recoverable_complete':
            raise ValueError('Identity completion refused')
        owned=dict(row,phase='owned')
        # A failed promotion retains the original plan or the exact owned
        # record; never replace an invalid or unrelated receipt.
        tmp='.identity-'+secrets.token_hex(16)
        self._write_new(tmp,owned)
        if self.load()!=row:
            raise ValueError('Identity plan changed')
        os.replace(tmp,RECEIPT,src_dir_fd=self.fd,dst_dir_fd=self.fd)
        os.fsync(self.fd)
        if self.load()!=owned:
            raise ValueError('Identity completion verification failed')
        return owned


def provision(store,records,create_group,create_user,uid=None,gid=None):
    """Trusted provisioning coordinator; no live command implementation.

    records returns (users, groups, extra_groups). Callbacks are trusted
    local operations, not worker requests. A failed command is never
    retried within this call. A group-only restart remains blocked.
    """
    row=store.load()
    users,groups,extra=records()
    status=lifecycle(users,groups,row,extra)
    if row is not None and ((uid is not None and uid!=row['uid']) or
                            (gid is not None and gid!=row['gid'])):
        raise ValueError('Identity allocation changed')
    if status=='owned':
        return row
    if status=='recoverable_complete':
        return store.confirm(users,groups,extra)
    if status=='absent':
        if uid is None or gid is None:
            raise ValueError('Explicit trusted identity allocation required')
        row=store.plan(users,groups,uid,gid)
        users,groups,extra=records()
        status=lifecycle(users,groups,row,extra)
    if status!='planned_absent':
        raise ValueError('Identity provisioning blocked')
    if (uid is not None and uid!=row['uid']) or (gid is not None and gid!=row['gid']):
        raise ValueError('Identity allocation changed')
    create_group(row)
    users,groups,extra=records()
    if lifecycle(users,groups,row,extra)!='partial_group_blocked':
        raise ValueError('Group creation verification failed')
    # Only a successful group creation in this invocation permits the
    # user command; a group found on entry is never adopted.
    create_user(row)
    users,groups,extra=records()
    return store.confirm(users,groups,extra)


def read_record(directory_fd):
    """Read a bounded record without creating or changing any file."""
    try:
        fd=os.open(RECEIPT,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory_fd)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as stream:
        IdentityStore._check(stream.fileno())
        data=stream.read(LIMIT+1)
    if not 1<=len(data)<=LIMIT:
        raise ValueError('Invalid identity record size')
    return dict(_parsed_record(data))


@lru_cache(maxsize=1)
def _parsed_record(data):
    # Only immutable scalars. Always reopen, check permissions and read all bytes.
    return tuple(valid_record(json.loads(data.decode('ascii'),object_pairs_hook=_unique)).items())


def preview(directory,records,validate=None):
    """Advisory read-only snapshot. Not authorization to provision or launch."""
    try:
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    except FileNotFoundError:
        users,groups,extra=records()
        status=lifecycle(users,groups,None,extra)
        if validate is not None:
            validate(None,users,groups,status)
        return status
    try:
        info=os.fstat(fd)
        if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
            raise ValueError('Unsafe identity directory')
        row=read_record(fd)
        users,groups,extra=records()
        if read_record(fd)!=row:
            raise ValueError('Identity record changed during preview')
        status=lifecycle(users,groups,row,extra)
        if validate is not None:
            validate(row,users,groups,status)
        return status
    finally:
        os.close(fd)


def system_records():
    """Read local FreeBSD NSS records, corroborating targeted lookups.

    This is an advisory snapshot, not an atomic account-database lock.
    """
    import pwd
    import grp
    def user(u):
        return (u.pw_name,u.pw_uid,u.pw_gid,u.pw_shell,u.pw_dir,u.pw_passwd,u.pw_gecos)
    def group(g):
        return (g.gr_name,g.gr_gid,g.gr_mem)
    users=[user(u) for u in pwd.getpwall()]
    groups=[group(g) for g in grp.getgrall()]
    try:
        u=user(pwd.getpwnam(NAME))
    except KeyError:
        u=None
    try:
        g=group(grp.getgrnam(NAME))
    except KeyError:
        g=None
    if [x for x in users if x[0]==NAME]!=([] if u is None else [u]) or (
            [x for x in groups if x[0]==NAME]!=([] if g is None else [g])):
        raise ValueError('Inconsistent identity lookup')
    extra=None
    if u is not None:
        if user(pwd.getpwuid(u[1]))!=u:
            raise ValueError('Inconsistent UID lookup')
        extra=os.getgrouplist(NAME,u[2])
    if g is not None and group(grp.getgrgid(g[1]))!=g:
        raise ValueError('Inconsistent GID lookup')
    return users,groups,extra

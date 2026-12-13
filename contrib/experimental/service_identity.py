"""Prospective dedicated service identity; no live account mutation.

An existing name is never adopted based solely on its properties. Production
ownership receipt creation and installer lifecycle are separate future work.
"""
import os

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


def check(users,groups,receipt=None,extra_groups=None):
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
            password not in ('*','*LOCKED**') or comment!=COMMENT or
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


def fixture_commands(directory,uid,gid):
    """Only commands for a private alternate account database, not /etc."""
    if not identifier(uid) or not identifier(gid):
        raise ValueError('Invalid fixture IDs')
    base=('/usr/sbin/pw','-V',str(directory))
    return (
        base+('groupadd','-n',NAME,'-g',str(gid)),
        base+('useradd','-n',NAME,'-u',str(uid),'-g',NAME,'-d',HOME,
              '-s',SHELL,'-w','no','-c',COMMENT),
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

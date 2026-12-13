#!/usr/bin/env python3
"""Exercise FreeBSD account creation only in a freshly created alternate database."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import service_identity as identity
import identity_system

SYSTEM=('/etc/master.passwd','/etc/passwd','/etc/group','/etc/pwd.db','/etc/spwd.db')
UID=987
GID=988


def system_fingerprints():
    # Never print account data or hashes. Read-only comparison detects
    # unexpected changes to the real account databases during the fixture.
    return tuple(hashlib.sha256(Path(p).read_bytes()).digest() for p in SYSTEM)


def command(args):
    subprocess.run(args,check=True,timeout=10,stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                   env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'},
                   close_fds=True)


def ownership_fixture(root,checks):
    # A second, independent alternate account database. The receipt is kept
    # outside the database directory and reopened between provisioning stages.
    db=root/'lifecycle-db'
    state=root/'identity-state'
    db.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    seed=db/'seed'
    seed.write_text('root:*:0:0::0:0:Fixture:/root:/bin/sh\n')
    seed.chmod(0o600)
    (db/'group').write_text('wheel:*:0:root\n')
    command(('/usr/sbin/pwd_mkdb','-d',str(db),'-p',str(seed)))

    def records():
        return identity.parse_fixture((db/'master.passwd').read_text(),
                                      (db/'group').read_text())

    with identity.IdentityStore(state) as store:
        row=store.plan(*records(),UID,GID)
    with identity.IdentityStore(state) as store:
        checks['durable_plan_reopened']=(store.load()==row and
            identity.lifecycle(*records(),row)=='planned_absent')
        groupadd,useradd=identity.fixture_commands(db,UID,GID,comment=identity.marker(row))
        command(groupadd)
    with identity.IdentityStore(state) as store:
        checks['partial_group_blocked']=identity.lifecycle(*records(),store.load())=='partial_group_blocked'
        try:
            store.confirm(*records())
        except ValueError:
            checks['partial_confirmation_refused']=store.load()==row
        else:
            checks['partial_confirmation_refused']=False
        # The controlled fixture knows it just created this group. Production
        # recovery must not automatically continue a group-only interruption.
        command(useradd)
    with identity.IdentityStore(state) as store:
        users,groups=records()
        checks['marked_account_recoverable']=identity.lifecycle(users,groups,store.load())=='recoverable_complete'
        wrong=dict(row,nonce='0'*32 if row['nonce']!='0'*32 else '1'*32)
        checks['wrong_marker_refused']=identity.lifecycle(users,groups,wrong)=='conflict'
        owned=store.confirm(users,groups)
    with identity.IdentityStore(state) as store:
        checks['durable_owned_reopened']=(store.load()==owned and
            identity.lifecycle(*records(),owned)=='owned')
        checks['missing_owned_identity_refused']=identity.lifecycle(
            users[:1],groups[:1],owned)=='conflict'
        checks['privileged_membership_refused']=identity.lifecycle(
            users,groups,owned,[GID,0])=='conflict'
        checks['lifecycle_unrelated_identity_preserved']=(
            len(users)==2 and len(groups)==2 and
            ('root',0,0,'/bin/sh','/root','*','Fixture') in users and
            ('wheel',0,['root']) in groups)


def coordinator_fixture(root,checks):
    for fault in ('none','group','user'):
        db=root/('coordinator-db-'+fault)
        state=root/('coordinator-state-'+fault)
        db.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        seed=db/'seed'
        seed.write_text('root:*:0:0::0:0:Fixture:/root:/bin/sh\n')
        seed.chmod(0o600)
        (db/'group').write_text('wheel:*:0:root\n')
        command(('/usr/sbin/pwd_mkdb','-d',str(db),'-p',str(seed)))
        calls=[]
        def records():
            return (*identity.parse_fixture((db/'master.passwd').read_text(),
                                             (db/'group').read_text()),None)
        def group(row):
            calls.append('group')
            command(identity.fixture_commands(db,row['uid'],row['gid'],
                        comment=identity.marker(row))[0])
            if fault=='group':
                raise OSError('fixture interruption')
        def user(row):
            calls.append('user')
            command(identity.fixture_commands(db,row['uid'],row['gid'],
                        comment=identity.marker(row))[1])
            if fault=='user':
                raise OSError('fixture interruption')
        with identity.IdentityStore(state) as store:
            try:
                row=identity.provision(store,records,group,user,UID,GID)
            except OSError:
                if fault=='none':
                    raise
            else:
                if fault!='none' or row['phase']!='owned':
                    raise ValueError('Unexpected provisioning result')
        def forbidden(row):
            raise ValueError('Account command repeated')
        with identity.IdentityStore(state) as store:
            if fault=='group':
                try:
                    identity.provision(store,records,forbidden,forbidden)
                except ValueError:
                    checks['coordinator_group_restart_blocked']=(
                        calls==['group'] and store.load()['phase']=='planned' and
                        identity.lifecycle(*records()[:2],store.load())=='partial_group_blocked')
                else:
                    checks['coordinator_group_restart_blocked']=False
            else:
                row=identity.provision(store,records,forbidden,forbidden)
                checks['coordinator_'+fault+'_restart_verified']=(
                    row['phase']=='owned' and calls==['group','user'] and
                    identity.lifecycle(*records()[:2],row)=='owned')


def native_command_fixture(root,checks):
    db=root/'native-command-db'
    state=root/'native-command-state'
    db.mkdir(mode=0o700)
    state.mkdir(mode=0o700)
    seed=db/'seed'
    seed.write_text('root:*:0:0::0:0:Fixture:/root:/bin/sh\n')
    seed.chmod(0o600)
    (db/'group').write_text('wheel:*:0:root\n')
    command(('/usr/sbin/pwd_mkdb','-d',str(db),'-p',str(seed)))
    def records():
        return (*identity_system.local_records((db/'master.passwd').read_bytes(),
                                               (db/'group').read_bytes()),None)
    number=identity_system.allocate(*records()[:2],{1999},lambda n:True)
    checks['native_allocation_excludes_configured_id']=number==1998
    def group(row):
        identity_system.run_command(identity_system.commands(row,db)[0])
    def user(row):
        identity_system.run_command(identity_system.commands(row,db)[1])
    with identity.IdentityStore(state) as store:
        row=identity.provision(store,records,group,user,number,number)
        checks['native_fixed_commands_owned']=(
            identity.lifecycle(*records()[:2],row)=='owned' and
            store.load()==row and row['phase']=='owned')
    users,groups,_=records()
    checks['native_fixed_commands_other_accounts_preserved']=(
        len(users)==2 and len(groups)==2 and
        ('root',0,0,'/bin/sh','/root','*','Fixture') in users and
        ('wheel',0,['root']) in groups)


def probe():
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root fixture required')
    before=system_fingerprints()
    checks={}
    stage='system_identity_preflight'
    try:
        state=identity.inspect_system()
        # An existing name is reported, not adopted or modified.
        checks[stage]=state in ('absent','conflict')
        with tempfile.TemporaryDirectory(prefix='adaptivesqm-account-') as tmp:
            root=Path(tmp)
            stage='alternate_database'
            seed=root/'seed'
            seed.write_text('root:*:0:0::0:0:Fixture:/root:/bin/sh\n')
            seed.chmod(0o600)
            (root/'group').write_text('wheel:*:0:root\n')
            command(('/usr/sbin/pwd_mkdb','-d',tmp,'-p',str(seed)))
            checks[stage]=True
            stage='alternate_account_creation'
            for args in identity.fixture_commands(root,UID,GID):
                command(args)
            checks[stage]=True
            stage='locked_dedicated_identity'
            users,groups=identity.parse_fixture((root/'master.passwd').read_text(),
                                                (root/'group').read_text())
            receipt=dict(schema=1,uid=UID,gid=GID)
            checks[stage]=identity.check(users,groups,receipt)=='owned'
            stage='unowned_identity_refused'
            checks[stage]=identity.check(users,groups)=='conflict'
            stage='collision_refused'
            checks[stage]=identity.check(users,groups,dict(receipt,uid=UID+1))=='conflict'
            stage='unrelated_fixture_identity_preserved'
            checks[stage]=(len(users)==2 and len(groups)==2 and
                ('root',0,0,'/bin/sh','/root','*','Fixture') in users and
                ('wheel',0,['root']) in groups)
            stage='ownership_lifecycle'
            ownership_fixture(root,checks)
            checks[stage]=True
            stage='provisioning_coordinator'
            coordinator_fixture(root,checks)
            checks[stage]=True
            stage='native_fixed_command_fixture'
            native_command_fixture(root,checks)
            checks[stage]=True
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError):
        checks[stage]=False
    checks['real_account_databases_unchanged']=before==system_fingerprints()
    return dict(schema=1,ok=len(checks)==26 and all(checks.values()),checks=checks,
                note='Alternate synthetic password/group databases and disposable ownership receipt only; no live account creation or adoption.')


if __name__=='__main__':
    try:
        result=probe()
    except (OSError,ValueError,RuntimeError):
        result=dict(schema=1,ok=False,error='fixture_unavailable')
    print(json.dumps(result,sort_keys=True,indent=2))
    sys.exit(0 if result['ok'] else 2)

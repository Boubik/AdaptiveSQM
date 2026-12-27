from pathlib import Path
import sys
import os
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import service_identity as i


class IdentityTests(unittest.TestCase):
    def records(self):
        u=[('root',0,0,'/bin/sh','/root','*','root'),
           (i.NAME,987,988,i.SHELL,i.HOME,'*',i.COMMENT)]
        g=[('wheel',0,['root']),(i.NAME,988,[])]
        return u,g

    def test_identity_cache_cannot_mask_replacement_or_mode_change(self):
        with tempfile.TemporaryDirectory() as tmp, i.IdentityStore(Path(tmp)) as store:
            path=Path(tmp)/i.RECEIPT
            row=dict(schema=1,uid=987,gid=988,nonce='1'*32,phase='owned')
            store._write_new(i.RECEIPT,row)
            store.load()['uid']=111
            self.assertEqual(store.load(),row)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                store.load()
            path.chmod(0o600)
            path.write_bytes(path.read_bytes().replace(b'987',b'989'))
            self.assertEqual(store.load()['uid'],989)

    def test_absent_and_refuse_adopting_existing_name(self):
        u,g=self.records()
        receipt=dict(schema=1,uid=987,gid=988)
        self.assertEqual(i.check(u[:1],g[:1]),'absent')
        self.assertEqual(i.check(u,g),'conflict')
        self.assertEqual(i.check(u,g,receipt,[988]),'owned')
        self.assertEqual(i.check(u[:1],g,receipt),'conflict')
        self.assertEqual(i.check(u,g[:1],receipt),'conflict')
        self.assertEqual(i.check(u[:1],g[:1],receipt),'conflict')

    def test_collision_and_privileged_groups(self):
        u,g=self.records()
        receipt=dict(schema=1,uid=987,gid=988)
        for users,groups,extra in (
                (u+[('alias',987,10,'/bin/sh','/tmp','*','alias')],g,[988]),
                (u+[('other',999,988,'/bin/sh','/tmp','*','other')],g,[988]),
                (u,g+[('alias',988,[])],[988]),
                (u,[('wheel',0,['root',i.NAME]),g[1]],[988,0]),
                (u,[g[0],(i.NAME,988,['other'])],[988]),
                (u,g,[988,0])):
            self.assertEqual(i.check(users,groups,receipt,extra),'conflict')

    def test_login_password_home_and_receipt_constraints(self):
        u,g=self.records()
        receipt=dict(schema=1,uid=987,gid=988)
        for index,value in ((3,'/bin/sh'),(4,'/home/worker'),(5,''),(5,'hash'),(6,'other')):
            wrong=list(u[1]); wrong[index]=value
            self.assertEqual(i.check([u[0],tuple(wrong)],g,receipt),'conflict')
        for row in (dict(receipt,uid=True),dict(receipt,gid=0),
                    dict(receipt,schema=True),dict(receipt,extra=1)):
            self.assertEqual(i.check(u,g,row),'conflict')

    def test_alternate_database_commands_and_parser(self):
        commands=i.fixture_commands('/tmp/fixture',987,988)
        for command in commands:
            self.assertEqual(command[:3],('/usr/sbin/pw','-V','/tmp/fixture'))
            self.assertNotIn('-m',command)
        self.assertIn('-w',commands[1])
        self.assertEqual(commands[1][commands[1].index('-w')+1],'no')
        users,groups=i.parse_fixture(
            'root:*:0:0::0:0:Fixture:/root:/bin/sh\n'+
            'adaptive_sqm:*:987:988::0:0:AdaptiveSQM isolated worker:/nonexistent:/usr/sbin/nologin\n',
            'wheel:*:0:root\nadaptive_sqm:*:988:\n')
        self.assertEqual(i.check(users,groups,dict(schema=1,uid=987,gid=988)),'owned')


class OwnershipTests(unittest.TestCase):
    records=IdentityTests.records
    def marked(self,row):
        users,groups=self.records()
        users[1]=users[1][:-1]+(i.marker(row),)
        return users,groups

    def test_durable_plan_reopen_confirm_and_owned_reopen(self):
        users,groups=self.records()
        with tempfile.TemporaryDirectory() as tmp:
            with i.IdentityStore(tmp) as store:
                row=store.plan(users[:1],groups[:1],987,988)
                self.assertEqual(i.lifecycle(users[:1],groups[:1],row),'planned_absent')
                self.assertEqual(i.lifecycle(users[:1],groups,row),'partial_group_blocked')
                with self.assertRaises(ValueError):
                    store.confirm(users[:1],groups)
                with self.assertRaises(ValueError):
                    store.confirm(users,groups)
                with self.assertRaises(ValueError):
                    store.plan(users[:1],groups[:1],987,988)
            users,groups=self.marked(row)
            with i.IdentityStore(tmp) as store:
                self.assertEqual(store.load(),row)
                self.assertEqual(i.lifecycle(users,groups,row,[988]),'recoverable_complete')
                owned=store.confirm(users,groups,[988])
            with i.IdentityStore(tmp) as store:
                self.assertEqual(store.load(),owned)
                self.assertEqual(i.lifecycle(users,groups,owned,[988]),'owned')
                self.assertEqual(i.lifecycle(users[:1],groups[:1],owned),'conflict')
                self.assertEqual(i.lifecycle(users,groups,owned,[988,0]),'conflict')
                with self.assertRaises(ValueError):
                    store.confirm(users,groups)

    def test_conflicting_uid_gid_and_group_membership(self):
        u,g=self.records()
        with tempfile.TemporaryDirectory() as tmp, i.IdentityStore(tmp) as store:
            for users,groups in (
                (u,g[:1]),
                (u[:1]+[('alias',987,1,'/bin/sh','/tmp','*','alias')],g[:1]),
                (u[:1]+[('alias',123,988,'/bin/sh','/tmp','*','alias')],g[:1]),
                (u[:1],g[:1]+[('alias',988,[])]),
                (u[:1],[('wheel',0,['root',i.NAME])])):
                with self.assertRaises(ValueError):
                    store.plan(users,groups,987,988)
                self.assertIsNone(store.load())

    def test_private_files_and_exclusive_lock(self):
        u,g=self.records()
        with tempfile.TemporaryDirectory() as tmp, i.IdentityStore(tmp) as store:
            with self.assertRaises(OSError):
                with i.IdentityStore(tmp):
                    pass
            p=Path(tmp)/i.RECEIPT
            p.symlink_to(Path(tmp)/'missing')
            with self.assertRaises(OSError):
                store.load()
            p.unlink()
            row=store.plan(u[:1],g[:1],987,988)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                store.load()
            p.chmod(0o600)
            alias=Path(tmp)/'alias'
            os.link(p,alias)
            with self.assertRaises(ValueError):
                store.load()
            alias.unlink()
            self.assertEqual(store.load(),row)
            p.write_text('{"schema":1,"schema":1}')
            with self.assertRaises(ValueError):
                store.load()
            with self.assertRaises(ValueError):
                store.plan(u[:1],g[:1],987,988)

    def test_unsafe_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp,0o755)
            with self.assertRaises(ValueError):
                with i.IdentityStore(tmp):
                    pass

    def test_unlocked_store_and_reentry_refused(self):
        u,g=self.records()
        with tempfile.TemporaryDirectory() as tmp:
            store=i.IdentityStore(tmp)
            with self.assertRaises(ValueError):
                store.load()
            with self.assertRaises(ValueError):
                store.plan(u[:1],g[:1],987,988)
            with store:
                with self.assertRaises(ValueError):
                    store.__enter__()
                self.assertIsNone(store.load())
            with self.assertRaises(ValueError):
                store.confirm(u,g)

    def test_interrupted_promotion_before_replace_retains_plan(self):
        u,g=self.records()
        with tempfile.TemporaryDirectory() as tmp:
            with i.IdentityStore(tmp) as store:
                row=store.plan(u[:1],g[:1],987,988)
                users,groups=self.marked(row)
                with patch.object(i.os,'replace',side_effect=OSError('fixture interruption')):
                    with self.assertRaises(OSError):
                        store.confirm(users,groups)
            with i.IdentityStore(tmp) as store:
                self.assertEqual(store.load(),row)
                self.assertEqual(store.confirm(users,groups)['phase'],'owned')


class ProvisionTests(unittest.TestCase):
    def backend(self):
        users=[('root',0,0,'/bin/sh','/root','*','root')]
        groups=[('wheel',0,['root'])]
        calls=[]
        def records():
            return list(users),list(groups),None
        def group(row):
            calls.append('group')
            groups.append((i.NAME,row['gid'],[]))
        def user(row):
            calls.append('user')
            users.append((i.NAME,row['uid'],row['gid'],i.SHELL,i.HOME,'*',i.marker(row)))
        return records,group,user,calls

    def test_provision_and_idempotent_restart(self):
        records,group,user,calls=self.backend()
        with tempfile.TemporaryDirectory() as tmp:
            with i.IdentityStore(tmp) as store:
                row=i.provision(store,records,group,user,987,988)
                self.assertEqual(row['phase'],'owned')
                self.assertEqual(calls,['group','user'])
            with i.IdentityStore(tmp) as store:
                self.assertEqual(i.provision(store,records,group,user),row)
                with self.assertRaises(ValueError):
                    i.provision(store,records,group,user,999,988)
                self.assertEqual(calls,['group','user'])

    def test_group_only_restart_is_blocked(self):
        records,group,user,calls=self.backend()
        def interrupted(row):
            group(row)
            raise OSError('fixture interrupted')
        with tempfile.TemporaryDirectory() as tmp:
            with i.IdentityStore(tmp) as store:
                with self.assertRaises(OSError):
                    i.provision(store,records,interrupted,user,987,988)
            with i.IdentityStore(tmp) as store:
                with self.assertRaises(ValueError):
                    i.provision(store,records,group,user)
                self.assertEqual(store.load()['phase'],'planned')
                self.assertEqual(calls,['group'])

    def test_complete_account_recovery_without_repeating_commands(self):
        records,group,user,calls=self.backend()
        def interrupted(row):
            user(row)
            raise OSError('fixture interrupted')
        with tempfile.TemporaryDirectory() as tmp:
            with i.IdentityStore(tmp) as store:
                with self.assertRaises(OSError):
                    i.provision(store,records,group,interrupted,987,988)
            with i.IdentityStore(tmp) as store:
                self.assertEqual(i.provision(store,records,group,user)['phase'],'owned')
                self.assertEqual(calls,['group','user'])

    def test_unverified_group_or_user_never_promotes(self):
        for bad_group in (True,False):
            records,group,user,calls=self.backend()
            with tempfile.TemporaryDirectory() as tmp, i.IdentityStore(tmp) as store:
                with self.assertRaises(ValueError):
                    i.provision(store,records,(lambda row: None) if bad_group else group,
                                user if bad_group else (lambda row: None),987,988)
                self.assertEqual(store.load()['phase'],'planned')
                self.assertEqual(calls,[] if bad_group else ['group'])


class PreviewTests(unittest.TestCase):
    def test_missing_directory_and_existing_directory_are_read_only(self):
        u,g=IdentityTests.records(self)
        records=lambda: (u[:1],g[:1],None)
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)/'state'
            self.assertEqual(i.preview(state,records),'absent')
            self.assertFalse(state.exists())
            state.mkdir(mode=0o700)
            self.assertEqual(i.preview(state,records),'absent')
            self.assertEqual(list(state.iterdir()),[])
            with i.IdentityStore(state) as store:
                row=store.plan(u[:1],g[:1],987,988)
            before={p.name:p.read_bytes() for p in state.iterdir()}
            self.assertEqual(i.preview(state,records),'planned_absent')
            self.assertEqual({p.name:p.read_bytes() for p in state.iterdir()},before)
            marked=[u[0],u[1][:-1]+(i.marker(row),)]
            self.assertEqual(i.preview(state,lambda:(marked,g,[988])),'recoverable_complete')
            self.assertEqual(i.preview(state,lambda:(u,g,[988])),'conflict')
            self.assertEqual({p.name:p.read_bytes() for p in state.iterdir()},before)

    def test_unsafe_preview_and_orphan_membership(self):
        u,g=IdentityTests.records(self)
        records=lambda:(u[:1],g[:1],None)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(i.preview(tmp,lambda:(u[:1],[('wheel',0,['root',i.NAME])],None)),
                             'conflict')
            p=Path(tmp)/i.RECEIPT
            p.symlink_to(Path(tmp)/'missing')
            with self.assertRaises(OSError):
                i.preview(tmp,records)
            p.unlink()
            os.chmod(tmp,0o755)
            with self.assertRaises(ValueError):
                i.preview(tmp,records)

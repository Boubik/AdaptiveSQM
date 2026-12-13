from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import service_identity as i


class IdentityTests(unittest.TestCase):
    def records(self):
        u=[('root',0,0,'/bin/sh','/root','*','root'),
           (i.NAME,987,988,i.SHELL,i.HOME,'*',i.COMMENT)]
        g=[('wheel',0,['root']),(i.NAME,988,[])]
        return u,g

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

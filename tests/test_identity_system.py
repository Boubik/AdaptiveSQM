from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import identity_system as s
import service_identity as i


class SystemIdentityTests(unittest.TestCase):
    def test_unique_empty_system_and_duplicate_containers(self):
        self.assertEqual(s.configured_ids(b'<opnsense><system/></opnsense>'),set())
        with self.assertRaises(s.IdentitySourceError):
            s.configured_ids(b'<opnsense>'+b'<system/>'*10000+b'</opnsense>')

    def test_locked_content_reuse_requires_every_byte_and_valid_owner_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cfg'
            old=b'a'*1048579
            def read():
                return s.read_fixed(path,shared_lock=True,snapshot=True,compare=old)[1]
            path.write_bytes(old)
            self.assertIs(read(),old)
            for i in (0,49151,49152,49153,65535,65536,98303,98304,131071,131072,len(old)-1):
                changed=old[:i]+b'b'+old[i+1:]
                path.write_bytes(changed)
                self.assertEqual(read(),changed)
            for resized in (old+b'new',old[:-8192]+b'changed',old[:49152*20],
                            old[:49152]+b'x'+old[49152:],old[:-49152],old+b'x'*49153):
                path.write_bytes(resized)
                self.assertEqual(read(),resized)
            path.write_bytes(old[:-1])
            self.assertEqual(read(),old[:-1])
            path.write_bytes(old)
            path.chmod(0o666)
            with self.assertRaises(s.IdentitySourceError):
                read()
            with self.assertRaises(ValueError):
                s.read_fixed(path,compare=old)

    def test_late_revision_no_rewind_and_short_suffix_rejected(self):
        from unittest.mock import MagicMock
        chunk=48*1024
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cfg'
            opened=s.os.fdopen
            for chunks,index,trim in ((20,19,0),(20,19,2),(20,16,0),(20,16,2),
                                      (32,24,0),(32,24,2),(64,56,0),(64,56,2)):
                old=b'x'*(chunks*chunk+123)
                offset=index*chunk
                changed=old[:offset]+b'y'+old[offset+1:-1]+b'z'
                path.write_bytes(changed)
                def checked(fd,*args,**kwargs):
                    stream=opened(fd,*args,**kwargs)
                    wrapped=MagicMock(wraps=stream)
                    wrapped.__enter__.return_value=wrapped
                    wrapped.__exit__.side_effect=stream.__exit__
                    wrapped.seek.side_effect=AssertionError('unexpected rewind')
                    wrapped.read.side_effect=lambda n:stream.read(n-trim)
                    return wrapped
                with patch.object(s.os,'fdopen',side_effect=checked):
                    if trim:
                        with self.assertRaises(s.IdentitySourceError):
                            s.read_fixed(path,shared_lock=True,snapshot=True,compare=old)
                    else:
                        self.assertEqual(s.read_fixed(path,shared_lock=True,snapshot=True,compare=old)[1],changed)

    def test_short_comparison_read_refuses_prior_bytes(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cfg'
            old=b'x'*262144
            path.write_bytes(old)
            opened=s.os.fdopen
            def short(fd,*args,**kwargs):
                stream=opened(fd,*args,**kwargs)
                wrapped=MagicMock(wraps=stream)
                wrapped.__enter__.return_value=wrapped
                wrapped.__exit__.side_effect=stream.__exit__
                wrapped.readinto.side_effect=lambda block:stream.readinto(memoryview(block)[:-1])
                return wrapped
            with patch.object(s.os,'fdopen',side_effect=short),self.assertRaises(s.IdentitySourceError) as error:
                s.read_fixed(path,shared_lock=True,snapshot=True,compare=old)
            self.assertEqual(error.exception.code,'source_changed')

    def test_identity_fields_require_single_plain_values(self):
        for fields in ('<name>alias</name>', '<gid>2</gid>', '<member>3<x/></member>',
                       '<member>'+('9'*5000)+'</member>'):
            doc='<opnsense><system><group><name>g</name><gid>4</gid>'+fields+'</group></system></opnsense>'
            with self.assertRaises(s.IdentitySourceError):
                s.configured_ids(doc.encode())
        doc=b'<opnsense><system><group><name>g</name><gid>4</gid><member>'+b' 5,,'*10000+b'00006</member></group></system></opnsense>'
        self.assertEqual(s.configured_ids(doc),{4,5,6})

    def test_single_member_and_dense_duplicate_fields(self):
        def read(fields):
            return s.configured_ids(('<opnsense><system><group><name>staff</name><gid>42</gid>'+
                                     fields+'</group></system></opnsense>').encode())
        self.assertEqual(read('<member> 07 </member><member/><member> </member><member>1,3</member>'),{1,3,7,42})
        for fields in ('<name>staff</name>'*10000,'<gid>42</gid>'*10000,
                       '<member>4294967295</member>','<member>+7</member>','<member>٧</member>'):
            with self.assertRaises(s.IdentitySourceError):
                read(fields)

    def test_large_reconciliation_keeps_aliases_and_membership_order(self):
        users=[('u'+str(i),i) for i in range(70)]
        groups=[('staff',1,['a','b'])]
        local=(users+users[:1],groups+[('staff',1,['b','a'])])
        nss=(users[1:],groups,None)
        self.assertEqual(s.reconcile(local,nss),(users[1:]+users[:1]*2,local[1],None))

    def test_cached_accounts_have_no_shared_mutable_rows(self):
        accounts=([('name',1,2,'shell','home','locked','')],[('group',2,['name'])],[2])
        result=s.copy_records(accounts)
        self.assertEqual(result,accounts)
        result[0].clear()
        result[1][0][2].append('other')
        result[1].clear()
        result[2].clear()
        self.assertEqual(accounts[0][0][0],'name')
        self.assertEqual(accounts[1],[('group',2,['name'])])
        self.assertEqual(accounts[2],[2])

    def test_config_ids_include_unassigned_users_and_group_members(self):
        xml=b'<opnsense><system><user><name>admin</name><uid>0</uid></user><user><name>other</name><uid>1999</uid></user><group><name>g</name><gid>1998</gid><member>1997,1996</member><member>1995</member></group></system></opnsense>'
        ids=s.configured_ids(xml)
        self.assertEqual(ids,{0,1999,1998,1997,1996,1995})
        self.assertEqual(s.allocate([],[],ids,lambda n:True),1994)

    def test_shared_tree_scope_parses_once_per_changed_verified_document(self):
        import adaptive_sqm as sqm
        from test_setup import config,live,P1,Q1
        first=config(extra='<system/>')
        changed=config(extra='<system/><unrelated>changed</unrelated>')
        binding=sqm.binding_from_plan(sqm.setup_plan(sqm.persistent_shaper(first),live()))
        system=s.System(configuration_scope=lambda root:sqm.runtime_shaper_scope_tree(root,binding),
                        scope_from_tree=True)
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',return_value=first) as cfg, \
                patch.object(s.identity,'system_records',return_value=([],[],None)), \
                patch.object(s,'parse_config',wraps=s.parse_config) as parse:
            system.records()
            system.records()
            self.assertEqual(parse.call_count,1)
            expected=sqm.runtime_shaper_scope(first,binding)
            self.assertEqual((system.scope,system.projection),expected)
            cfg.return_value=changed
            system.records()
            self.assertEqual(parse.call_count,2)
            self.assertEqual((system.scope,system.projection),expected)
            cfg.return_value=config(extra=f'<system/><foreign>{Q1}</foreign>')
            with self.assertRaisesRegex(s.IdentitySourceError,'runtime_scope_changed'):
                system.records()
            self.assertEqual(system.config,changed)
            self.assertEqual(system.scope,expected[0])
            cfg.return_value=config(extra='<system><user><name>adaptive_sqm</name><uid>1998</uid></user></system>')
            with self.assertRaisesRegex(s.IdentitySourceError,'configured_name_conflict'):
                system.records()
            self.assertEqual(system.config,changed)

    def test_large_document_checks_the_last_element_and_eof(self):
        blob=b'<opnsense><blob>'+b'x'*(1024*1024)+b'</blob>'
        doc=blob+b'<system><user><name>other</name><uid>42</uid></user></system></opnsense>'
        self.assertEqual(s.configured_ids(doc),{42})
        for bad in (doc+b'<trailing/>',doc[:-1],blob+b'<!DOCTYPE x></opnsense>',doc+b'\0'):
            with self.assertRaises(s.IdentitySourceError):
                s.parse_config(bad)
        with self.assertRaises(s.IdentitySourceError):
            s.configured_ids(blob+b'<system/><system/></opnsense>')

    def test_shared_tree_parser_rejects_unsupported_documents(self):
        for data in (b'',b'<!DOCTYPE x><opnsense><system/></opnsense>',
                     b'<! ENTITY x><opnsense><system/></opnsense>',
                     b'<opnsense>\x00</opnsense>'):
            with self.subTest(data=data),self.assertRaisesRegex(s.IdentitySourceError,'xml_unsupported'):
                s.parse_config(data)
        with self.assertRaises(ValueError):
            s.System(scope_from_tree=True)

    def test_config_refuses_names_and_malformed_data(self):
        for xml in (b'<opnsense/>',b'<opnsense><system>',b'<!DOCTYPE a><opnsense><system/></opnsense>',
                    b'<opnsense><system><user><name>adaptive_sqm</name><uid>2000</uid></user></system></opnsense>',
                    b'<opnsense><system><group><name>g</name><gid>12</gid><member>bad</member></group></system></opnsense>'):
            with self.subTest(xml=xml),self.assertRaises(ValueError):
                s.configured_ids(xml)

    def test_allocation_respects_local_nss_and_primary_gid(self):
        u=[('existing',1999,1998,'/bin/sh','/home/x','*','')]
        g=[('existing',1997,[])]
        self.assertEqual(s.allocate(u,g,{1996},lambda n:n!=1995),1994)
        with self.assertRaises(ValueError):
            s.allocate([],[],set(range(1500,2000)),lambda n:True)

    def test_local_class_and_expiration(self):
        line='adaptive_sqm:*:1999:1999:default:0:0:Fixture:/nonexistent:/usr/sbin/nologin\n'
        g=b'adaptive_sqm:*:1999:\n'
        self.assertEqual(s.local_records(line.encode(),g)[0][0][0],i.NAME)
        for bad in (line.replace(':default:',':staff:'),line.replace(':0:0:',':1:0:'),
                    line.replace(':0:0:',':0:1:')):
            with self.assertRaises(ValueError):
                s.local_records(bad.encode(),g)

    def test_local_nss_disagreement_and_hidden_aliases(self):
        u=(i.NAME,1999,1999,i.SHELL,i.HOME,'*',i.COMMENT)
        g=(i.NAME,1999,[])
        with self.assertRaises(ValueError):
            s.reconcile(([u],[g]),([],[],None))
        alias=('alias',1999,100,'/bin/sh','/tmp','*','')
        self.assertIn(alias,s.reconcile(([u,alias],[g]),([u],[g],[1999]))[0])

    def test_fixed_commands_and_invalid_receipt(self):
        row=dict(schema=1,uid=1999,gid=1999,phase='planned',nonce='a'*32)
        group,user=s.commands(row)
        self.assertEqual(group[:2],('/usr/sbin/pw','groupadd'))
        self.assertEqual(user[:2],('/usr/sbin/pw','useradd'))
        self.assertIn('-w',user)
        self.assertEqual(user[user.index('-w')+1],'no')
        self.assertEqual(user[user.index('-G')+1],'')
        self.assertEqual(user[user.index('-L')+1],'default')
        self.assertNotIn('-m',user)
        self.assertNotIn('-o',user)
        self.assertIn(i.marker(row),user)
        for bad in (dict(row,uid=2000,gid=2000),dict(row,gid=1998)):
            with self.assertRaises(ValueError):
                s.commands(bad)
        with self.assertRaises(ValueError):
            s.valid_allocation(row,{1999})

    def test_bounded_fixed_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'source'
            p.write_bytes(b'abc')
            p.chmod(0o600)
            self.assertEqual(s.read_fixed(p,3,True),b'abc')
            with self.assertRaises(ValueError):
                s.read_fixed(p,2,True)
            link=Path(tmp)/'link'
            link.symlink_to(p)
            with self.assertRaises(OSError):
                s.read_fixed(link)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                s.read_fixed(p,private=True)


    def test_diagnostic_source_codes_do_not_expose_input(self):
        import errno
        for error,expected in (
                (OSError(errno.ELOOP,'private path'),'config_read:symlink_refused'),
                (OSError(errno.EACCES,'private path'),'config_read:permission_denied'),
                (ValueError('private account contents'),'config_read:invalid_or_inconsistent'),
                (UnicodeDecodeError('utf-8',b'\xff',0,1,'private contents'),'config_read:invalid_encoding')):
            with self.subTest(expected=expected):
                with self.assertRaises(s.IdentitySourceError) as ctx:
                    s.source_step('config_read',lambda: (_ for _ in ()).throw(error))
                self.assertEqual(ctx.exception.code,expected)
                self.assertNotIn('private',str(ctx.exception))

    def test_config_and_file_failures_have_specific_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'source'
            p.write_bytes(b'abc')
            p.chmod(0o644)
            with self.assertRaises(s.IdentitySourceError) as ctx:
                s.source_step('master_read',s.read_fixed,p,private=True)
            self.assertEqual(ctx.exception.code,'master_read:unsafe_mode')
        with self.assertRaises(s.IdentitySourceError) as ctx:
            s.source_step('config_parse',s.configured_ids,b'<opnsense><system>')
        self.assertEqual(ctx.exception.code,'config_parse:xml_parse')


    def test_config_owner_policy_is_specific_and_corroborated(self):
        users=[('root',0,0,'/bin/sh','/root','*','root'),
               ('wwwonly',944,944,'/usr/sbin/nologin','/nonexistent','*','fixture')]
        groups=[('wheel',0,['root']),('wwwonly',944,[])]
        web=SimpleNamespace(pw_name='wwwonly',pw_uid=944)
        wheel=SimpleNamespace(gr_name='wheel',gr_gid=0)
        with patch('pwd.getpwnam',return_value=web),patch('pwd.getpwuid',return_value=web), \
                patch('grp.getgrnam',return_value=wheel),patch('grp.getgrgid',return_value=wheel):
            for uid in (0,944):
                s.check_config_owner(SimpleNamespace(st_uid=uid,st_gid=0),users,groups)
            for uid,gid in ((999,0),(944,944),(0,944)):
                with self.subTest(uid=uid,gid=gid),self.assertRaises(s.IdentitySourceError):
                    s.check_config_owner(SimpleNamespace(st_uid=uid,st_gid=gid),users,groups)
            with self.assertRaises(s.IdentitySourceError):
                s.check_config_owner(SimpleNamespace(st_uid=944,st_gid=0),users[:1],groups)
            with self.assertRaises(s.IdentitySourceError):
                s.check_config_owner(SimpleNamespace(st_uid=944,st_gid=0),
                    users+[('alias',944,944,'/bin/sh','/tmp','*','')],groups)
            with patch('pwd.getpwuid',return_value=SimpleNamespace(pw_name='alias',pw_uid=944)):
                with self.assertRaisesRegex(s.IdentitySourceError,'config_owner_nss_mismatch'):
                    s.check_config_owner(SimpleNamespace(st_uid=944,st_gid=0),users,groups)

    def test_config_owner_exception_does_not_bypass_file_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'source'
            p.write_bytes(b'config')
            p.chmod(0o640)
            with patch.object(s.os,'geteuid',return_value=p.stat().st_uid+1):
                with self.assertRaisesRegex(s.IdentitySourceError,'owner_mismatch'):
                    s.read_fixed(p)
                self.assertEqual(s.read_fixed(p,owner_check=lambda st:None),b'config')
            for mode in (0o660,0o646):
                p.chmod(mode)
                with self.assertRaisesRegex(s.IdentitySourceError,'unsafe_mode'):
                    s.read_fixed(p,owner_check=lambda st:None)
            p.chmod(0o640)
            alias=Path(tmp)/'alias'
            alias.hardlink_to(p)
            with self.assertRaisesRegex(s.IdentitySourceError,'link_count'):
                s.read_fixed(p,owner_check=lambda st:None)


    def test_candidate_cli_cannot_provision(self):
        import contextlib
        import importlib.util
        import io
        import json
        import subprocess
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('identity_preflight_fixture',root/'scripts/identity_preflight.py')
        cli=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        output=io.StringIO()
        with patch.object(cli.sys,'argv',['identity_preflight.py','--provision']), \
                patch.object(cli.platform,'system',return_value='FreeBSD'), \
                patch.object(cli.os,'geteuid',return_value=0), \
                patch.object(cli.install_guard,'check') as preflight, \
                patch.object(cli.identity_system.System,'provision') as provision, \
                contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(),2)
        preflight.assert_not_called()
        provision.assert_not_called()
        self.assertTrue(json.loads(output.getvalue())['read_only'])
        result=subprocess.run(['sh',str(root/'install.sh'),'--provision-identity'],
                              capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,2)
        self.assertIn('not enabled',result.stderr)


    def test_large_xml_checks_before_and_after_first_bang(self):
        import adaptive_sqm as sqm
        prefix=b' '*1200000
        for parse in (s.parse_config,sqm._parse_shaper_config):
            self.assertEqual(parse(prefix+b'<opnsense><note>!</note></opnsense>').tag,'opnsense')
            for count in range(10):
                # Include the exact switch from sparse scan to dense fallback.
                doc=b'<!--'+b'!'*count+b'-->'
                self.assertEqual(parse(doc+b'<opnsense/>').tag,'opnsense')
                with self.assertRaises((s.IdentitySourceError,ValueError)):
                    parse(doc+b'<!DOCTYPE opnsense><opnsense/>')
            for doc in (b'<!DOCTYPE opnsense><opnsense/>',
                        b'<!--! --><!DOCTYPE opnsense><opnsense/>'):
                with self.assertRaises((s.IdentitySourceError,ValueError)): parse(prefix+doc)

    def test_sparse_and_dense_markers_match_full_declaration_scan(self):
        import adaptive_sqm as sqm
        for count in (3,4,5,39,40,63,64,65):
            for spacing in (0,32768):
                prefix=(b'x'*spacing+b'!')*count
                for suffix in (b'<! DoCtYpE x>',b'<!ENTITY x>',b'<!ENTITYmore>',b'<!-- -->'):
                    data=prefix+suffix
                    expected=bool(s._XML_DECLARATION.search(data))
                    for module in (s,sqm):
                        self.assertEqual(module._unsupported_declaration(data),expected)

    def test_large_revision_decoy_does_not_hide_plugin_changes(self):
        real=b'<revision><time>1</time><username>x</username><description>d</description></revision>'
        decoy=b'<!--<revision>comment</revision>-->'
        old=b'<opnsense>'+decoy+b'<plugin>'+b'a'*300000+b'</plugin>'+real+decoy+b'</opnsense>'
        new=old.replace(b'<time>1',b'<time>22')
        self.assertTrue(s.revision_only_change(old,new))
        self.assertFalse(s.revision_only_change(old,new.replace(b'aaa',b'aab',1)))
        self.assertFalse(s.revision_only_change(old,new.replace(b'comment',b'changed')))
        plain=old.replace(decoy,b'')
        self.assertFalse(s.revision_only_change(plain,plain.replace(b'<revision>',b'<revision >')))

    def test_nested_revision_decoys_are_never_metadata(self):
        decoy=b'<plugin>'*100+b'<revision>keep</revision>'+b'</plugin>'*100
        rev=b'<revision><time>1</time><username>x</username><description>d</description></revision>'
        old=b'<opnsense>'+decoy+rev+decoy+b'</opnsense>'
        new=old.replace(b'<time>1',b'<time>2')
        self.assertTrue(s.revision_only_change(old,new))
        self.assertFalse(s.revision_only_change(old,new.replace(b'keep',b'edit',1)))
        self.assertFalse(s.revision_only_change(old,new.replace(b'</opnsense>',rev+b'</opnsense>')))

    def test_revision_only_change_is_exact_outside_known_metadata(self):
        before=(b'<?xml version="1.0"?><opnsense><system/><revision>'
                b'<time>1</time><username>admin</username><description>old</description>'
                b'</revision><filter><rule/></filter></opnsense>')
        after=before.replace(b'<time>1</time>',b'<time>2</time>').replace(
            b'<description>old</description>',b'<description>new &amp; longer</description>')
        self.assertTrue(s.revision_only_change(before,after))
        for changed in (after.replace(b'<rule/>',b'<deny/>'),after.replace(b'<system/>',b'<sys/>')):
            with patch.object(s,'_revision_span',wraps=s._revision_span) as parse:
                self.assertFalse(s.revision_only_change(before,changed))
                parse.assert_called_once_with(before)
        with patch.object(s,'_revision_span',wraps=s._revision_span) as parse:
            self.assertFalse(s.revision_only_change(before,after.replace(b'<time>',b'<time a="1">')))
            self.assertEqual(parse.call_count,2)
        rich=before.replace(b'<system/>',b''.join(b'<tag%d/>'%i for i in range(12000)))
        masked=s.revision_neutral(rich)
        self.assertEqual(masked,rich[:rich.index(b'<time>')]+rich[rich.index(b'</revision>'):])
        with patch.object(s,'_revision_span',side_effect=AssertionError):
            self.assertFalse(s.revision_only_change(rich,rich.replace(b'tag11999',b'tag11998')))
        big=before.replace(b'<system/>',b'<system>'+b'a'*300000+b'</system>')
        with patch.object(s,'_revision_span',side_effect=AssertionError):
            for token in (b'system',b'rule'):
                self.assertFalse(s.revision_only_change(big,big.replace(token,b'changed')))
        decoy=big.replace(b'<system>',b'<!-- <revision> --><system>')
        self.assertFalse(s.revision_only_change(decoy,decoy.replace(b'aaa',b'baa',1)))
        for boundary in (65530,65575,1048575):
            prefix=b'<plugin>'+b'a'*(boundary-before.index(b'<revision>')-17)+b'</plugin>'
            a=before.replace(b'<revision>',prefix+b'<revision>')
            b=after.replace(b'<revision>',prefix+b'<revision>')
            self.assertTrue(s.revision_only_change(a,b))
            self.assertFalse(s.revision_only_change(a,b.replace(b'</revision>',b'x</revision>')))
            self.assertFalse(s.revision_only_change(a,b.replace(b'</plugin>',b'x</plugin>')))
        for bad in (after.replace(b'<rule/>',b'<rule enabled="1"/>'),
                    after.replace(b'<system/>',b'<system></system>'),
                    after.replace(b'<revision>',b'<revision attribute="x">'),
                    after.replace(b'<time>2</time>',b'<time><nested/></time>'),
                    after.replace(b'<time>2</time>',b'<time>2</time><time>3</time>'),
                    after.replace(b'<username>admin</username>',b'<unknown>admin</unknown>'),
                    after.replace(b'<username>admin</username>',b''),
                    after.replace(b'<time>2</time>',b'<!--hidden--><time>2</time>'),
                    after.replace(b'<time>2</time>',b'<?test x?><time>2</time>'),
                    after.replace(b'</revision>',b'</revision><revision/>'),
                    after.replace(b'<opnsense>',b'<opnsense xmlns="urn:other">'),
                    after.replace(b'<opnsense>',b'<!DOCTYPE opnsense><opnsense>')):
            with self.subTest(bad=bad):
                self.assertFalse(s.revision_only_change(before,bad))

    def test_scoped_config_update_reparses_ids_and_refreshes_projection(self):
        initial=b'<opnsense><system/><OPNsense><NewPlugin/></OPNsense></opnsense>'
        updated=initial.replace(b'<NewPlugin/>',b'<NewPlugin><anything>new</anything></NewPlugin>')
        system=s.System(configuration_scope=lambda data:('a'*64,{'length':len(data)}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',return_value=initial) as cfg, \
                patch.object(s.identity,'system_records',return_value=([],[],None)) as nss, \
                patch.object(s,'configured_ids',wraps=s.configured_ids) as parse:
            system.records()
            cfg.return_value=updated
            system.records()
            self.assertEqual(system.config,updated)
            self.assertEqual(system.projection,{'length':len(updated)})
            self.assertEqual(nss.call_count,2)
            self.assertEqual(parse.call_count,2)
            system.records()
            self.assertEqual(parse.call_count,2)
            cfg.return_value=updated.replace(b'<system/>',b'<system><user><name>other</name><uid>1998</uid></user></system>')
            system.records()
            with self.assertRaisesRegex(ValueError,'allocation_conflict'):
                system.verify_row(dict(schema=1,uid=1998,gid=1998,phase='owned',nonce='a'*32))

    def test_scoped_read_retries_only_unstable_observation(self):
        initial=b'<opnsense><system/></opnsense>'
        updated=initial.replace(b'<system/>',b'<system></system>')
        system=s.System(configuration_scope=lambda data:('a'*64,{'length':len(data)}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',side_effect=[initial,updated,updated,updated]) as cfg, \
                patch.object(s.identity,'system_records',return_value=([],[],None)):
            system.records()
            self.assertEqual(cfg.call_count,4)
            self.assertEqual(system.config,updated)
            self.assertEqual(system.projection,{'length':len(updated)})

    def test_scoped_change_refused_without_replacing_proof(self):
        initial=b'<opnsense><system/></opnsense>'
        updated=initial.replace(b'<system/>',b'<system></system>')
        system=s.System(configuration_scope=lambda data:('a'*64 if data==initial else 'b'*64,{}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',return_value=initial) as cfg, \
                patch.object(s.identity,'system_records',return_value=([],[],None)):
            system.records()
            cfg.return_value=updated
            with self.assertRaisesRegex(ValueError,'runtime_scope_changed'):
                system.records()
            self.assertEqual(system.config,initial)
            self.assertEqual(system.scope,'a'*64)


    def test_shared_config_read_does_not_read_during_vendor_write(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'config.xml'
            p.write_bytes(b'<opnsense><system/></opnsense>')
            p.chmod(0o600)
            with p.open('r+b') as writer:
                fcntl.flock(writer.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                writer.truncate(0)
                with self.assertRaisesRegex(s.IdentitySourceError,'config_lock_busy'):
                    s.read_fixed(p,shared_lock=True)
                writer.write(b'<opnsense><system/></opnsense>')
                writer.flush()
                fcntl.flock(writer.fileno(),fcntl.LOCK_UN)
            self.assertEqual(s.read_fixed(p,shared_lock=True),b'<opnsense><system/></opnsense>')
            with p.open('rb') as reader:
                fcntl.flock(reader.fileno(),fcntl.LOCK_SH|fcntl.LOCK_NB)
                self.assertEqual(s.read_fixed(p,shared_lock=True),b'<opnsense><system/></opnsense>')
            with p.open('r+b') as writer:
                # No leaked shared lock.
                fcntl.flock(writer.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_config_read_uses_vendor_shared_lock(self):
        with patch.object(s,'read_fixed',return_value=b'fixture') as read:
            self.assertEqual(s.read_config(([],[])),b'fixture')
            self.assertIs(read.call_args.kwargs['shared_lock'],True)

    def test_scoped_config_writer_contention_retries_without_cached_proof(self):
        data=b'<opnsense><system/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{'length':len(b)}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',side_effect=[
                    s.IdentitySourceError('config_lock_busy'),
                    data,s.IdentitySourceError('config_lock_busy'),data,data]) as cfg, \
                patch.object(s.identity,'system_records',return_value=([],[],None)), \
                patch.object(s.time,'sleep') as sleep:
            system.records()
            self.assertEqual(cfg.call_count,5)
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[.05,.10])
            self.assertEqual(system.config,data)
            self.assertEqual(system.scope,'a'*64)
            cfg.side_effect=s.IdentitySourceError('config_lock_busy')
            sleep.reset_mock()
            with self.assertRaisesRegex(s.IdentitySourceError,'config_read:config_lock_busy'):
                system.records()
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[.05,.10,.20])
            self.assertEqual(system.config,data)
            self.assertEqual(system.scope,'a'*64)

    def test_security_failures_and_stable_invalid_xml_do_not_retry(self):
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config') as cfg, \
                patch.object(s.time,'sleep') as sleep:
            for code in ('unsafe_mode','owner_mismatch','link_count','config_owner_nss_mismatch'):
                cfg.side_effect=s.IdentitySourceError(code)
                with self.assertRaisesRegex(s.IdentitySourceError,'config_read:'+code):
                    system.records()
            cfg.side_effect=None
            cfg.return_value=b'<opnsense><system>'
            with self.assertRaisesRegex(s.IdentitySourceError,'config_parse:xml_parse'):
                system.records()
            sleep.assert_not_called()
            self.assertIsNone(system.config)
            self.assertIsNone(system.scope)

    def test_fault_report_preserves_only_known_identity_codes(self):
        from supervised_entry import fault_report
        for code in ('config_read:config_lock_busy','config_recheck:source_changed',
                     'config_parse:xml_parse','config_read:unsafe_mode','master_read:missing'):
            self.assertEqual(fault_report(s.IdentitySourceError(code))['reason'],code.replace(':','_'))
        self.assertEqual(fault_report(s.IdentitySourceError('config_read:private_value'))['reason'],
                         'unclassified_fault')


    def test_locked_snapshot_cache_reuses_bytes_only_for_same_file_stamp(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'config.xml'
            data=b'<opnsense><system/></opnsense>'
            path.write_bytes(data)
            first=s.read_fixed(path,shared_lock=True,snapshot=True)
            with patch.object(s,'file_stamp',wraps=s.file_stamp) as stamp:
                second=s.read_fixed(path,shared_lock=True,snapshot=True,cached=first)
                self.assertIs(second[1],first[1])
                self.assertEqual(stamp.call_count,2)
            with path.open('r+b') as writer:
                fcntl.flock(writer.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(s.IdentitySourceError,'config_lock_busy'):
                    s.read_fixed(path,shared_lock=True,snapshot=True,cached=first)
                writer.seek(0)
                writer.truncate(0)
                writer.write(data.replace(b'<system/>',b'<system><x/></system>'))
                writer.flush()
                fcntl.flock(writer.fileno(),fcntl.LOCK_UN)
            third=s.read_fixed(path,shared_lock=True,snapshot=True,cached=first)
            self.assertNotEqual(third[0],first[0])
            self.assertNotEqual(third[1],first[1])
            # Even unchanged bytes cannot bypass permissions.
            path.chmod(0o666)
            with self.assertRaisesRegex(s.IdentitySourceError,'unsafe_mode'):
                s.read_fixed(path,shared_lock=True,snapshot=True,cached=third)

    def test_account_snapshot_recheck_validates_stamp_path_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'master.passwd'
            path.write_bytes(b'fixture')
            path.chmod(0o600)
            with patch.object(s,'MASTER',path):
                first=s.read_fixed(path,private=True,snapshot=True,account_snapshot=True)
                second=s.read_fixed(path,private=True,snapshot=True,account_snapshot=True,cached=first)
                self.assertIs(second[1],first[1])
                path.write_bytes(b'changed')
                third=s.read_fixed(path,private=True,snapshot=True,account_snapshot=True,cached=first)
                self.assertNotEqual(third[0],first[0])
                self.assertEqual(third[1],b'changed')
                path.chmod(0o644)
                with self.assertRaisesRegex(s.IdentitySourceError,'unsafe_mode'):
                    s.read_fixed(path,private=True,snapshot=True,account_snapshot=True,cached=third)
                with self.assertRaisesRegex(ValueError,'Invalid account snapshot'):
                    s.read_fixed(path,snapshot=True,account_snapshot=True)
                replacement=Path(tmp)/'replacement'
                replacement.write_bytes(b'changed')
                replacement.chmod(0o600)
                replacement.replace(path)
                new=s.read_fixed(path,private=True,snapshot=True,account_snapshot=True,cached=third)
                self.assertNotEqual(new[0],third[0])
                path.unlink()
                path.symlink_to(Path(tmp)/'missing')
                with self.assertRaises(OSError):
                    s.read_fixed(path,private=True,snapshot=True,account_snapshot=True,cached=new)
            with self.assertRaisesRegex(ValueError,'Invalid account snapshot'):
                s.read_fixed(path,private=True,snapshot=True,account_snapshot=True)

    def test_account_snapshot_only_reuses_postcheck_inside_observation(self):
        data=b'<opnsense><system/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        def account_read(*args,**kwargs):
            return ((1,),b'fixture') if kwargs.get('account_snapshot') else b'fixture'
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=account_read) as read, \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',return_value=((1,),data)), \
                patch.object(s,'read_config',return_value=data), \
                patch.object(s.identity,'system_records',return_value=([],[],None)):
            with system.observation():
                system.records()
                system.records()
            self.assertEqual([bool(c.kwargs.get('cached')) for c in read.call_args_list],
                             [False,False,True,True]*2)
            read.reset_mock()
            system.records()
            self.assertEqual(read.call_count,4)
            self.assertTrue(all(not c.kwargs.get('account_snapshot') for c in read.call_args_list))

    def test_cached_local_group_additions_never_escape(self):
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        with patch.object(s.os.path,'lexists',return_value=False), patch.object(
                s,'read_fixed',return_value=b'fixture'), patch.object(
                s,'local_records',return_value=([],[('local',4,['member'])])), patch.object(
                s,'read_config',return_value=b'<opnsense><system/></opnsense>'), patch.object(
                s.identity,'system_records',return_value=([],[('nss',5,[])],None)):
            for _ in range(3):
                groups=system.records()[1]
                self.assertEqual(groups[-1],('local',4,['member']))
                groups[-1][2].clear()

    def test_account_snapshot_changed_stamp_invalidates_nss_before_retry(self):
        data=b'<opnsense><system/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        reads=[((1,),b'fixture')]*4
        reads.extend([((1,),b'fixture'),((1,),b'fixture'),((2,),b'fixture')])
        reads.extend([((2,),b'fixture'),((1,),b'fixture'),((2,),b'fixture'),((1,),b'fixture')])
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=reads), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',return_value=((1,),data)), \
                patch.object(s.identity,'system_records',return_value=([],[],None)) as nss, \
                patch.object(s.time,'sleep') as sleep:
            with system.observation():
                system.records()
                system.records()
            self.assertEqual(nss.call_count,2)
            sleep.assert_called_once_with(.05)
            self.assertIsNone(system._account_observation)

    def test_large_config_recheck_detects_changed_bytes_even_with_same_stamp(self):
        data=b'<opnsense><system/><plugin>'+b'a'*300000+b'</plugin></opnsense>'
        changed=data.replace(b'aaa</plugin>',b'aab</plugin>')
        system=s.System(configuration_scope=lambda root:('a'*64,{}),scope_from_tree=True)
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',return_value=((1,),b'fixture')), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',side_effect=[((1,),data),((1,),changed)]*4) as read, \
                patch.object(s.time,'sleep'), \
                patch.object(s.identity,'system_records',return_value=([],[],None)):
            with self.assertRaisesRegex(s.IdentitySourceError,'account_sources_changed'):
                with system.observation():
                    system.records()
            self.assertIs(read.call_args.kwargs['compare'],data)
            self.assertIsNone(system.config)
            self.assertIsNone(system._observation_cache)

    def test_observation_cache_is_local_to_sample_and_strict_reads_remain(self):
        data=b'<opnsense><system/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        stamp=(1,2,3)
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=lambda *a,**kw: ((1,),b'fixture') if kw.get('account_snapshot') else b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config',return_value=data) as strict, \
                patch.object(s,'read_config_snapshot',return_value=(stamp,data)) as observed, \
                patch.object(s.identity,'system_records',return_value=([],[],None)) as nss:
            system.records()
            with system.observation():
                system.records()
                system.records()
                self.assertEqual([c.args[1] for c in observed.call_args_list],
                                 [None,(stamp,data),(stamp,data),(stamp,data)])
                with self.assertRaisesRegex(ValueError,'Invalid configuration observation scope'):
                    with system.observation():
                        pass
            self.assertIsNone(system._observation_cache)
            system.records()
            self.assertEqual(strict.call_count,4)
            with system.observation():
                system.records()
            self.assertEqual([c.args[1] for c in observed.call_args_list[-2:]],[None,(stamp,data)])
            self.assertEqual(nss.call_count,4)
            self.assertIsNone(system._account_observation)
            self.assertFalse(system._observing)

    def test_observation_nss_reuse_never_survives_account_or_config_change(self):
        data=b'<opnsense><system/></opnsense>'
        changed=b'<opnsense><system/><revision/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        records=([],[],None)
        account_bytes=[b'fixture']
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=lambda *a,**kw: ((1,),account_bytes[0]) if kw.get('account_snapshot') else account_bytes[0]) as read, \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',return_value=((1,),data)) as config, \
                patch.object(s,'read_config',return_value=changed), \
                patch.object(s.identity,'system_records',return_value=records) as nss:
            with system.observation():
                system.records()[0].append(('fixture',1))
                self.assertEqual(system.records(),records)
                self.assertEqual(nss.call_count,1)
                account_bytes[0]=b'changed accounts'
                system.records()
                self.assertEqual(nss.call_count,2)
                config.return_value=((2,),changed)
                system.records()
                self.assertIsNone(config.call_args.args[1])  # changed document needs full recheck
                self.assertEqual(nss.call_count,3)
                system.records()
                self.assertEqual(nss.call_count,3)
                self.assertEqual(read.call_count,20)
            self.assertIsNone(system._account_observation)
            system.records()
            self.assertEqual(nss.call_count,4)

    def test_observation_nss_reuse_discarded_on_transient_failure(self):
        data=b'<opnsense><system/></opnsense>'
        system=s.System(configuration_scope=lambda b:('a'*64,{}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=lambda *a,**kw: ((1,),b'fixture') if kw.get('account_snapshot') else b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',side_effect=[
                    ((1,),data),((1,),data),s.IdentitySourceError('config_lock_busy'),
                    ((1,),data),((1,),data)]), \
                patch.object(s.identity,'system_records',return_value=([],[],None)) as nss, \
                patch.object(s.time,'sleep'):
            with system.observation():
                system.records()
                system.records()
                self.assertEqual(nss.call_count,2)
            self.assertIsNone(system._account_observation)

    def test_observation_detects_changed_scope_and_discards_cache_on_failure(self):
        data=b'<opnsense><system/></opnsense>'
        changed=data.replace(b'<system/>',b'<system></system>')
        system=s.System(configuration_scope=lambda b:('a'*64 if b==data else 'b'*64,{}))
        with patch.object(s.os.path,'lexists',return_value=False), \
                patch.object(s,'read_fixed',side_effect=lambda *a,**kw: ((1,),b'fixture') if kw.get('account_snapshot') else b'fixture'), \
                patch.object(s,'local_records',return_value=([],[])), \
                patch.object(s,'read_config_snapshot',side_effect=[
                    ((1,),data),((1,),data),((2,),changed)]), \
                patch.object(s.identity,'system_records',return_value=([],[],None)):
            with self.assertRaisesRegex(s.IdentitySourceError,'runtime_scope_changed'):
                with system.observation():
                    system.records()
                    system.records()
            self.assertFalse(system._observing)
            self.assertIsNone(system._observation_cache)
            self.assertEqual(system.config,data)
            self.assertEqual(system.scope,'a'*64)

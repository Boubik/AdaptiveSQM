"""Cache only verified XML projection, never native observations or account proof."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
sys.path.insert(0,str(ROOT/'scripts'))
import adaptive_sqm as sqm
import identity_system as identity
from trusted_measurements import PinnedPersistent
from test_setup import config
from test_binding import plan
from test_selection import CUSTOM
from test_inventory import QUEUES,SCHED
import native_trusted_measurements as diagnostic


class ProjectionTests(unittest.TestCase):
    def test_prepared_projection_does_not_share_mutable_output(self):
        from launch_identity import projection_factory
        for extra in ('v',[1]):
            data=dict(model_version='1',pipes=[dict(extra=extra)],queues=[],rules=[],
                      external_target_references=['x'])
            clone=projection_factory(data)
            first=clone()
            first['external_target_references'].clear()
            first['pipes'][0].clear()
            self.assertEqual(clone(),data)
            self.assertNotEqual(first,data)

    def test_scoped_projection_owns_all_containers(self):
        from launch_identity import copy_projection
        data=dict(model_version='1',pipes=[dict(enabled=True)],queues=[],rules=[],
                  external_target_references=['x'])
        for nested in (False,True):
            if nested:
                data['pipes'][0]['extra']=[1]
            copy=copy_projection(data)
            self.assertEqual(copy,data)
            copy['external_target_references'].clear()
            copy['pipes'][0]['enabled']=False
            copy['rules'].append({})
            if nested:
                copy['pipes'][0]['extra'].clear()
                self.assertEqual(data['pipes'][0]['extra'],[1])
            self.assertEqual(data['external_target_references'],['x'])
            self.assertTrue(data['pipes'][0]['enabled'])
            self.assertFalse(data['rules'])


    def setUp(self):
        self.data=config()
        self.read=Mock(return_value=self.data)
        self.parse=Mock(wraps=sqm.persistent_shaper)
        self.cache=PinnedPersistent(self.read,self.parse,
                                   hashlib.sha256(self.data).hexdigest(),sqm.CONFIG_LIMIT)

    def test_exact_bytes_read_every_time_parse_once_and_copy(self):
        first=self.cache.read()
        first['pipes'].clear()
        for _ in range(4):
            self.assertEqual(self.cache.read(),sqm.persistent_shaper(self.data))
        self.assertEqual(self.parse.call_count,1)
        self.assertEqual(self.read.call_count,5)

    def test_same_length_configuration_change_invalidates_permanently(self):
        self.cache.read()
        self.read.return_value=self.data.replace(b'<bandwidth>200</bandwidth>',
                                                 b'<bandwidth>201</bandwidth>')
        self.assertEqual(len(self.read.return_value),len(self.data))
        self.assertNotEqual(self.read.return_value,self.data)
        with self.assertRaisesRegex(ValueError,'Pinned configuration changed'):
            self.cache.read()
        self.read.return_value=self.data
        with self.assertRaisesRegex(ValueError,'invalidated'):
            self.cache.read()
        self.assertEqual(self.parse.call_count,1)

    def test_read_failure_never_returns_cached_projection(self):
        self.cache.read()
        self.read.side_effect=OSError('fixture')
        with self.assertRaises(OSError):
            self.cache.read()
        self.read.side_effect=None
        with self.assertRaises(ValueError):
            self.cache.read()

    def test_initial_invalid_projection_never_reused(self):
        self.parse.side_effect=ValueError('fixture')
        with self.assertRaises(ValueError):
            self.cache.read()
        self.parse.side_effect=None
        with self.assertRaises(ValueError):
            self.cache.read()
        self.assertEqual(self.parse.call_count,1)

    def test_bound_snapshot_still_reads_native_state_every_time(self):
        binding=sqm.binding_from_plan(plan())
        with patch.multiple(sqm,BINDING=binding,BINDING_PATH=None,
                            BINDING_TOKEN=sqm.binding_token(binding),IFACE='igc0'), \
                patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED]*3) as run, \
                patch.object(sqm,'read_persistent',return_value=sqm.persistent_shaper(self.data)) as strict:
            a=sqm.snapshot(persistent_reader=self.cache.read)
            b=sqm.snapshot(persistent_reader=self.cache.read)
            c=sqm.snapshot()
            self.assertEqual(a,b)
            self.assertEqual(b,c)
            self.assertEqual(run.call_count,9)
            self.assertEqual(strict.call_count,1)
        self.assertEqual(self.read.call_count,2)
        self.assertEqual(self.parse.call_count,1)

    def test_cached_xml_does_not_hide_native_rule_removal(self):
        binding=sqm.binding_from_plan(plan())
        with patch.multiple(sqm,BINDING=binding,BINDING_PATH=None,
                            BINDING_TOKEN=sqm.binding_token(binding),IFACE='igc0'), \
                patch.object(sqm,'run',side_effect=[CUSTOM,QUEUES,SCHED,'',QUEUES,SCHED]):
            sqm.snapshot(persistent_reader=self.cache.read)
            with self.assertRaises(ValueError):
                sqm.snapshot(persistent_reader=self.cache.read)


class IdentityParseTests(unittest.TestCase):
    def test_config_parse_reused_but_sources_and_nss_rechecked(self):
        system=identity.System()
        data=b'<opnsense><system/></opnsense>'
        with patch.object(identity.os.path,'lexists',return_value=False), \
                patch.object(identity,'read_fixed',return_value=b'fixture') as raw, \
                patch.object(identity,'local_records',return_value=([],[])), \
                patch.object(identity,'read_config',return_value=data) as cfg, \
                patch.object(identity.identity,'system_records',return_value=([],[],None)) as nss, \
                patch.object(identity,'configured_ids',wraps=identity.configured_ids) as parse:
            self.assertEqual(system.records(),([],[],None))
            self.assertEqual(system.records(),([],[],None))
            self.assertEqual(raw.call_count,8)
            self.assertEqual(cfg.call_count,4)
            self.assertEqual(nss.call_count,2)
            self.assertEqual(parse.call_count,1)
            cfg.return_value=data.replace(b'<system/>',b'<system></system>')
            with self.assertRaisesRegex(ValueError,'config_changed'):
                system.records()
            self.assertEqual(parse.call_count,1)

    def test_nss_failure_not_hidden_by_parsed_config(self):
        system=identity.System()
        with patch.object(identity.os.path,'lexists',return_value=False), \
                patch.object(identity,'read_fixed',return_value=b'fixture'), \
                patch.object(identity,'local_records',return_value=([],[])), \
                patch.object(identity,'read_config',return_value=b'<opnsense><system/></opnsense>'), \
                patch.object(identity.identity,'system_records',side_effect=[([],[],None),ValueError('fixture')]):
            system.records()
            with self.assertRaisesRegex(ValueError,'nss_lookup'):
                system.records()


    def test_replaced_source_path_during_read_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'original'
            other=Path(tmp)/'replacement'
            for item in (path,other):
                item.write_bytes(b'identical')
                item.chmod(0o600)
            replacement=other.stat()
            with patch.object(identity.os,'lstat',return_value=replacement):
                with self.assertRaisesRegex(ValueError,'source_changed'):
                    identity.read_fixed(path,private=True)


class BenchmarkTests(unittest.TestCase):
    def test_projection_benchmark_checks_equivalent_outputs_without_commands(self):
        with patch.object(diagnostic,'bounded_read',return_value=config()), \
                patch.object(sqm,'run') as command,patch.object(sqm,'ping') as ping:
            result=diagnostic.projection_benchmark()
            self.assertEqual(result['samples_per_mode'],8)
            self.assertIn('median_ms',result['full_parse_cpu'])
            self.assertIn('max_ms',result['pinned_projection_wall'])
            command.assert_not_called()
            ping.assert_not_called()

    def test_projection_only_does_not_enter_live_collector(self):
        with patch.object(diagnostic,'projection_benchmark',return_value={'samples_per_mode':8}), \
                patch.object(diagnostic,'identity_benchmark',return_value={'samples_per_mode':4}), \
                patch.object(diagnostic,'identity_observation_benchmark',return_value={'samples_per_mode':4}), \
                patch.object(diagnostic,'collect') as live:
            self.assertTrue(diagnostic.benchmark_only()['ok'])
            live.assert_not_called()

    def test_failed_benchmark_does_not_export_source_details(self):
        with patch.object(diagnostic,'projection_benchmark',side_effect=ValueError('fixture private data')):
            row=diagnostic.benchmark_only()
        self.assertFalse(row['ok'])
        self.assertNotIn('private data',str(row))


class ScopedProjectionTests(unittest.TestCase):
    def setUp(self):
        self.binding=sqm.binding_from_plan(plan())
        self.base=config(extra='<system/><revision><time>1</time></revision>')
        self.digest,self.projection=sqm.runtime_shaper_scope(self.base,self.binding)

    def scope(self,data):
        return sqm.runtime_shaper_scope(data,self.binding)[0]

    def test_unknown_plugins_and_unrelated_accounts_are_not_pinned(self):
        for plugin in ('Nginx','AcmeClient','FutureUnknownPlugin'):
            changed=self.base.replace(b'</OPNsense>',
                ('<'+plugin+' arbitrary="new"><data><ip>192.0.2.1</ip>'
                 '<unknown>new value</unknown></data></'+plugin+'></OPNsense>').encode())
            changed=changed.replace(b'<time>1',b'<time>2').replace(b'<system/>',
                b'<system><user><name>other</name><uid>1997</uid></user></system>')
            self.assertEqual(self.scope(changed),self.digest)

    def test_selected_fields_and_unknown_selected_fields_are_pinned(self):
        for changed in (self.base.replace(b'<bandwidth>200',b'<bandwidth>201'),
                        self.base.replace(b'<scheduler>fq_codel',b'<scheduler>other'),
                        self.base.replace(b'<interface>wan',b'<interface>opt1'),
                        self.base.replace(b'1.0.3',b'1.0.4'),
                        self.base.replace(b'</pipe>',b'<futureSetting>1</futureSetting></pipe>',1)):
            self.assertNotEqual(self.scope(changed),self.digest)

    def test_independent_shaper_changes_refresh_projection_not_fingerprint(self):
        from test_setup import P1,Q1
        other=b'77777777-7777-4777-8777-777777777777'
        changed=self.base.replace(b'</pipes>',b'<pipe uuid="'+other+
            b'"><number>10002</number><enabled>1</enabled><bandwidth>100</bandwidth></pipe></pipes>')
        digest,projection=sqm.runtime_shaper_scope(changed,self.binding)
        self.assertEqual(digest,self.digest)
        self.assertEqual(len(projection['pipes']),3)
        self.assertEqual(len(self.projection['pipes']),2)
        shared=self.base.replace(b'</queues>',b'<queue uuid="'+other+
            b'"><number>10012</number><enabled>0</enabled><pipe>'+P1.encode()+b'</pipe></queue></queues>')
        self.assertNotEqual(self.scope(shared),self.digest)
        external=self.base.replace(b'</opnsense>',b'<UnknownPlugin><target>'+Q1.encode()+
            b'</target></UnknownPlugin></opnsense>')
        self.assertNotEqual(self.scope(external),self.digest)

    def test_xml_indentation_and_attribute_order_are_not_configuration_changes(self):
        changed=self.base.replace(b'><',b'>\n  <')
        self.assertEqual(self.scope(changed),self.digest)

    def test_missing_duplicate_or_malformed_binding_is_refused(self):
        for bad in (self.base.replace(b'<pipes>',b'<pipes/><pipes>'),
                    self.base.replace(b'</opnsense>',b'<OPNsense/></opnsense>'),
                    self.base.replace(b'<TrafficShaper',b'<OtherModel',1).replace(b'</TrafficShaper>',b'</OtherModel>')):
            with self.assertRaises(ValueError):
                self.scope(bad)
        with self.assertRaises(ValueError):
            sqm.runtime_shaper_scope(self.base,None)


    def test_external_uuid_and_declaration_checks(self):
        key=self.projection['pipes'][0]['uuid']
        for text in ('  '+key.upper()+' ', 'other, '+key+', end'):
            data=self.base.replace(b'<system/>',('<system><ref>'+text+'</ref></system>').encode())
            self.assertIn(key,sqm.persistent_shaper(data)['external_target_references'])
        for bad in (b'<!DOCTYPE opnsense>',b'<!ENTITY foo "x">',b'\x00'):
            with self.assertRaisesRegex(ValueError,'Unsupported'):
                sqm.persistent_shaper(bad+self.base)

    def test_external_reference_in_large_single_plugin_value(self):
        key=self.projection['pipes'][0]['uuid']
        blank='\u2003'*4096
        for text,present in ((blank+key.upper()+blank,True),(key+blank,True),
                ('x-'+key+blank,False),(blank+key+blank+'x',False),
                ('-----BEGIN-----'+'a'*65536,False),('other,'+blank+key,True)):
            data=self.base.replace(b'<system/>',('<system><ref>'+text+'</ref></system>').encode())
            self.assertEqual(key in sqm.persistent_shaper(data)['external_target_references'],present)

    def test_scoped_projection_parses_xml_once(self):
        with patch.object(sqm.ET,'fromstring',wraps=sqm.ET.fromstring) as parser:
            digest,projection=sqm.runtime_shaper_scope(self.base,self.binding)
            self.assertEqual(parser.call_count,1)
        self.assertEqual(digest,self.digest)
        self.assertEqual(projection,sqm.persistent_shaper(self.base))


class ScopedAccountCacheTests(unittest.TestCase):
    def test_cache_reuses_parse_not_source_reads_or_nss(self):
        system=identity.System(configuration_scope=lambda data:('a'*64,{}))
        files={identity.MASTER:b'first',identity.GROUP:b'group'}
        with patch.object(identity.os.path,'lexists',return_value=False), \
                patch.object(identity,'read_fixed',side_effect=lambda path,**kw:files[path]) as raw, \
                patch.object(identity,'local_records',return_value=([],[])) as parse, \
                patch.object(identity,'read_config',return_value=b'<opnsense><system/></opnsense>') as cfg, \
                patch.object(identity.identity,'system_records',return_value=([],[],None)) as nss:
            system.records()
            system.records()
            self.assertEqual(parse.call_count,1)
            self.assertEqual(raw.call_count,8)
            self.assertEqual(cfg.call_count,4)
            self.assertEqual(nss.call_count,2)
            files[identity.MASTER]=b'other'
            system.records()
            self.assertEqual(parse.call_count,2)
            nss.side_effect=ValueError('fixture')
            with self.assertRaisesRegex(ValueError,'nss_lookup'):
                system.records()
            self.assertEqual(parse.call_count,2)
            self.assertEqual(nss.call_count,4)

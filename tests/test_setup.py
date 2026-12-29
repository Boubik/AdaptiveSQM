import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm
from test_inventory import RULES, QUEUES, SCHED

P1='11111111-1111-4111-8111-111111111111'
P2='22222222-2222-4222-8222-222222222222'
Q1='33333333-3333-4333-8333-333333333333'
Q2='44444444-4444-4444-8444-444444444444'
R1='12345678-1234-1234-1234-123456789abc'
R2='66666666-6666-4666-8666-666666666666'

def config(extra='', transform=lambda s:s):
    pipes=''.join(f'<pipe uuid="{p}"><number>{n}</number><enabled>1</enabled><bandwidth>{v}</bandwidth><bandwidthMetric>Mbit</bandwidthMetric><scheduler>fq_codel</scheduler><mask>none</mask></pipe>' for p,n,v in [(P1,10000,200),(P2,10001,41)])
    queues=''.join(f'<queue uuid="{q}"><number>{n}</number><enabled>1</enabled><pipe>{p}</pipe><mask>none</mask></queue>' for q,n,p in [(Q1,10010,P1),(Q2,10011,P2)])
    rules=''.join(f'<rule uuid="{r}"><enabled>1</enabled><target>{q}</target><interface>wan</interface><direction>{d}</direction><proto>ip</proto><source>any</source><destination>any</destination><src_port>any</src_port><dst_port>any</dst_port></rule>' for r,q,d in [(R1,Q1,'in'),(R2,Q2,'out')])
    return transform(f'<opnsense><OPNsense><TrafficShaper version="1.0.3"><pipes>{pipes}</pipes><queues>{queues}</queues><rules>{rules}</rules></TrafficShaper></OPNsense>{extra}</opnsense>').encode()

def live():
    rules=RULES.replace(R1+' SQM_DOWN_QUEUE',R1+' wan: SQM_DOWN_QUEUE').replace('synthetic SQM_UP_QUEUE',R2+' wan: SQM_UP_QUEUE')
    return sqm.inventory_from_text(rules,QUEUES,SCHED,'auto',('igc0',)*3)

class SetupTests(unittest.TestCase):
    def test_all_target_references_can_stop_only_after_full_validation(self):
        targets=[P1,P2,Q1,Q2]
        text=','.join(targets*1000)
        data=config(extra=f'<plugin>{text}</plugin>')
        self.assertEqual(sqm.persistent_shaper(data)['external_target_references'],targets)
        with self.assertRaises(ValueError):
            sqm.persistent_shaper(data+b'<bad>')
        with self.assertRaises(ValueError):
            sqm.persistent_shaper(config(extra=f'<plugin>{text}</plugin><OPNsense><TrafficShaper/></OPNsense>'))

    def test_creation_requires_one_unambiguous_enabled_assignment(self):
        def create(fields,other=''):
            xml=f'<opnsense><interfaces><wan>{fields}</wan>{other}</interfaces></opnsense>'
            return sqm.creation_context(xml.encode(),'wan','em0')
        wan='<enable>1</enable><if>em0</if>'
        self.assertTrue(create(wan,'<lan><if>em1</if></lan>'))
        for fields,other in ((wan+'<if>em1</if>',''),(wan+'<enable>1</enable>',''),
                (wan.replace('1','1<other/>'),''),(wan.replace('em0','em0<other/>'),''),
                (wan,'<lan><if>em1</if><if> em0 </if></lan>'),(wan,'<wan/>'),
                (wan,'<lan><if>em0</if></lan>')):
            with self.subTest(fields=fields,other=other),self.assertRaises(ValueError):
                create(fields,other)

    def test_duplicate_models_and_empty_collections_are_ambiguous(self):
        for body in ('<TrafficShaper/>'*10000,'<TrafficShaper><pipes/><pipes/></TrafficShaper>'):
            with self.assertRaises(ValueError):
                sqm.persistent_shaper(f'<opnsense><OPNsense>{body}</OPNsense></opnsense>'.encode())

    def test_creation_and_stage_parse_once(self):
        blank=(b'<opnsense><interfaces><wan><enable>1</enable><if>em0</if></wan></interfaces>'
               b'<OPNsense><TrafficShaper version="1.0.3"/></OPNsense></opnsense>')
        data=config()
        binding=sqm.binding_from_plan(sqm.setup_plan(sqm.persistent_shaper(data),live()))
        with patch.object(sqm.ET,'fromstring',wraps=sqm.ET.fromstring) as parse:
            sqm.creation_context(blank,'wan','em0')
            self.assertEqual(parse.call_count,1)
            sqm.staged_identity(data,binding,True)
            self.assertEqual(parse.call_count,2)

    def test_configured_recovery_anchor_uses_exact_selected_pipes_only(self):
        from copy import deepcopy
        persistent=sqm.persistent_shaper(config())
        binding=sqm.binding_from_plan(sqm.setup_plan(persistent,live()))
        self.assertEqual(sqm.configured_binding_rates(persistent,binding),(200000,41000))
        independent=dict(persistent['pipes'][0],uuid='77777777-7777-4777-8777-777777777777')
        persistent['pipes'].append(independent)
        self.assertEqual(sqm.configured_binding_rates(persistent,binding),(200000,41000))
        for value,unit,expected in (('200123','Kbit',200123),('1.5','Gbit',1500000)):
            changed=deepcopy(persistent)
            pipe=changed['pipes'][0]
            pipe.update(bandwidth=value,bandwidthMetric=unit)
            self.assertEqual(sqm.configured_binding_rates(changed,binding),(expected,41000))
        for value,unit in (('1.5001','Gbit'),('nan','Mbit'),('inf','Mbit'),
                           ('200.0001','Mbit'),('200','unknown'),('0','Mbit')):
            changed=deepcopy(persistent)
            changed['pipes'][0].update(bandwidth=value,bandwidthMetric=unit)
            with self.subTest(value=value,unit=unit),self.assertRaises(ValueError):
                sqm.configured_binding_rates(changed,binding)
        for pipes in (persistent['pipes'][1:],persistent['pipes']+[persistent['pipes'][0]]):
            changed=dict(persistent,pipes=pipes)
            with self.assertRaises(ValueError):
                sqm.configured_binding_rates(changed,binding)

    def test_reload_evidence_keeps_configured_target_separate_from_settled_live(self):
        inventory=live()
        binding=sqm.binding_from_plan(sqm.setup_plan(sqm.persistent_shaper(config()),inventory))
        # The live verified scheduler rate is not a persistent rate change.
        inventory['bindings'][0]['limit_mbps']=205.
        with self.assertRaises(ValueError):
            sqm.reload_evidence(config(),inventory,binding,'a'*64)
        evidence=sqm.reload_evidence(config(),inventory,binding,'a'*64,
                                     authorized_live_rates=(205.,41.))
        self.assertEqual(evidence['rates_mbps'],[200.,41.])
        for pair in ((206.,41.),(205.,40.),(True,41.),(205.,),[205.,41.]):
            with self.assertRaises(ValueError):
                sqm.reload_evidence(config(),inventory,binding,'a'*64,
                                     authorized_live_rates=pair)
        with self.assertRaises(ValueError):
            sqm.reload_evidence(config(),inventory,None,'a'*64,
                                 authorized_live_rates=(205.,41.))

    def test_uuid_mapping(self):
        r=sqm.setup_plan(sqm.persistent_shaper(config()),live())
        self.assertTrue(r['ready'],r)
        self.assertEqual(r['bindings'][0]['pipe_uuid'],P1)
        self.assertEqual(r['bindings'][0]['queue_uuid'],Q1)
        self.assertEqual(r['bindings'][1]['rule_uuid'],R2)
        self.assertEqual(r['bindings'][0]['queue_id'],10010)

    def test_dynamic_rates_need_not_equal_persistent_rate(self):
        r=live()
        r['bindings'][0]['limit_mbps']=190
        self.assertTrue(sqm.setup_plan(sqm.persistent_shaper(config()),r)['ready'])

    def test_mismatched_runtime_id(self):
        r=live()
        r['bindings'][0]['queue_id']=10009
        self.assertFalse(sqm.setup_plan(sqm.persistent_shaper(config()),r)['ready'])

    def test_disabled_object(self):
        p=sqm.persistent_shaper(config(transform=lambda s:s.replace('<enabled>1</enabled>','<enabled>0</enabled>',1)))
        self.assertFalse(sqm.setup_plan(p,live())['ready'])

    def test_exact_width_plugin_references(self):
        uid='abcdefab-1234-4345-8abc-abcdefabcdef'
        for value,expected in ((uid.upper(),[uid]),(' '+uid+' ',[uid]),
                               (uid[:35]+',',[]),(' '+uid[1:],[]),('x'*36,[])):
            data=config(extra=f'<plugin>{value}</plugin>',transform=lambda s:s.replace(Q1,uid))
            self.assertEqual(sqm.persistent_shaper(data)['external_target_references'],expected)

    def test_external_references_without_secret_export(self):
        p=sqm.persistent_shaper(config(extra=f'<filter><rule><shaper1>{Q1}</shaper1><password>not-for-output</password></rule></filter>'))
        self.assertEqual(p['external_target_references'],[Q1])
        r=sqm.setup_plan(p,live())
        self.assertFalse(r['ready'])
        self.assertNotIn('not-for-output',json.dumps(r))

    def test_external_reference_filter_preserves_exact_previous_semantics(self):
        extra=f'<plugin><blob>{"A"*100000}</blob><value> ignored, {Q1.upper()} , {P1}, extra </value><notref>prefix{Q2}</notref><notref>{P2}suffix</notref></plugin>'
        data=config(extra=extra)
        root=sqm._parse_shaper_config(data)
        model=root.find('./OPNsense/TrafficShaper')
        internal={id(n) for n in model.iter()}
        targets={P1,P2,Q1,Q2}
        expected=set()
        for node in root.iter():
            if id(node) not in internal and node.text:
                expected.update(targets.intersection(x.strip().lower() for x in node.text.split(',')))
        self.assertEqual(expected,{Q1,P1})
        self.assertEqual(sqm.persistent_shaper(data)['external_target_references'],sorted(expected))

    def test_padded_single_external_reference_is_not_lost(self):
        extra='<plugin><value>'+' '*100000+Q1.upper()+'\u2003</value></plugin>'
        self.assertEqual(sqm.persistent_shaper(config(extra=extra))['external_target_references'],[Q1])

    def test_external_uuid_block_boundaries_preserve_nonspace_prefixes(self):
        for count in (255,256,257,511,512,513,100000):
            pad='\u2003'*count
            text=f'not-a-field{pad}{Q1}, {pad}{Q2.upper()} ,x{pad}{P1}, {pad}{P2}y'
            self.assertEqual(list(sqm._reference_fields(text,uuid_only=True)),[Q2.upper()])

    def test_only_the_selected_model_is_excluded_from_external_scan(self):
        data=config(extra=f'<OPNsense><other><TrafficShaper>{P2}</TrafficShaper></other></OPNsense>')
        root=sqm._parse_shaper_config(data)
        root.text=Q1
        root[0].text=P1
        sqm.ET.SubElement(root[0],'other').text=Q2
        self.assertEqual(sqm._persistent_shaper_tree(root)['external_target_references'],
                         sorted([P1,P2,Q1,Q2]))

    def test_uuid_only_exact_fields_across_large_plugin_values(self):
        u='abcdef01-2345-6789-abcd-0123456789ab'
        fields=['prefix'+u, ' '*50000+u+'\u2003', u+u, '', u.upper(),
                u+' suffix','-aaaa-'*3000, '\t'+u+'\n', u[:-1],u]
        expected=[v.strip() for v in fields if sqm.UUID_RE.fullmatch(v.strip())]
        self.assertEqual(list(sqm._reference_fields(','.join(fields),uuid_only=True)),expected)

    def test_reference_runs_only_skip_whole_exact_fields(self):
        for count in (1,2,31,32,33,64,20000):
            for tail in (Q1, ' '+Q1+' ', Q1+'x', 'x'+Q1, P1+Q1, Q1.upper()):
                text=(P1+',')*count+tail
                expected=set(sqm._reference_fields(text,uuid_only=True))
                self.assertEqual(set(sqm._reference_fields(text,uuid_only=True,collapse_runs=True)),expected)

    def test_spaced_plugin_runs_preserve_distinct_tail(self):
        for separator in (' , ', '\t ,\n ', ' '*16+', ', ' '*17+', ', ', ', ',  ', ',\t', ',', ',\n    ', ','+' '*16, ','+' '*17):
            for tail in (Q1, Q1+'x', 'x'+Q1, ' '+Q1+' ', P1.upper()+', '+Q1):
                text=(P1+separator)*1025+tail
                expected={v.strip() for v in text.split(',') if sqm.UUID_RE.fullmatch(v.strip())}
                self.assertEqual(set(sqm._reference_fields(text,uuid_only=True,collapse_runs=True)),expected)

    def test_duplicate_uuid_run_preserves_adjacent_distinct_fields(self):
        for count in (1,2,3,31,32,33,34,35,65,66,67):
            for sep in (',',', ', ',\t', ',\n    '):
                text=(P1+sep)*count+Q1.upper()+sep+P1+sep+Q2
                self.assertEqual(set(sqm._reference_fields(text,uuid_only=True,collapse_runs=True)),
                                 {P1,Q1.upper(),Q2})

    def test_reference_fields_preserve_edges_and_long_fields(self):
        for size in (16383,16384,16385,50000):
            text=','.join(['-'*size,P1,' '*size+Q1+' '*size,'',P2.upper(),Q2+'suffix'])
            expected=[part.strip() for part in text.split(',') if len(part)>=36 and '-' in part]
            self.assertEqual(list(sqm._reference_fields(text)),expected)

    def test_large_plugin_lists_keep_only_exact_external_uuid_fields(self):
        blob='not-a-reference,'*70000
        extra=f'<plugin>{blob}prefix{Q2}, {P2}tail, {P1.upper()},,\u2003{Q1}\t,{P1}</plugin>'
        data=config(extra=extra)
        self.assertGreater(len(data),1<<20)
        self.assertEqual(sqm.persistent_shaper(data)['external_target_references'],sorted([P1,Q1]))
        for bad in (data+b'<trailing/>',data[:-10],b'<!DOCTYPE opnsense>'+data):
            with self.assertRaises(ValueError):
                sqm.persistent_shaper(bad)

    def test_shared_queue_ref_even_disabled(self):
        extra=f'<rule uuid="77777777-7777-4777-8777-777777777777"><enabled>0</enabled><target>{Q1}</target></rule>'
        p=sqm.persistent_shaper(config(transform=lambda s:s.replace('</rules>',extra+'</rules>')))
        self.assertFalse(sqm.setup_plan(p,live())['ready'])

    def test_wrong_logical_interface(self):
        p=sqm.persistent_shaper(config(transform=lambda s:s.replace('<interface>wan</interface>','<interface>opt1</interface>',1)))
        self.assertFalse(sqm.setup_plan(p,live())['ready'])

    def test_empty_model_and_empty_live_requires_user_rates(self):
        p=sqm.persistent_shaper(b'<opnsense><OPNsense><TrafficShaper><pipes/><queues/><rules/></TrafficShaper></OPNsense></opnsense>')
        r=sqm.setup_plan(p,dict(state='setup_required',interface='igc0',ready=False))
        self.assertEqual(r['proposed_action'],'create_dedicated_pair')
        self.assertEqual(r['proposed_counts'],dict(pipes=2,queues=2,rules=2))
        self.assertFalse(r['ready'])
        self.assertEqual(len(r['required_inputs']),2)
        self.assertEqual(sqm.setup_plan(p,live())['state'],'review_required')

    def test_existing_persistent_objects_with_empty_live_not_create(self):
        r=sqm.setup_plan(sqm.persistent_shaper(config()),dict(state='setup_required',interface='igc0',ready=False))
        self.assertEqual(r['state'],'review_required')
        self.assertEqual(r['proposed_action'],'none')

    def test_unknown_or_unsafe_config(self):
        for data in (b'<opnsense/>',b'<!DOCTYPE opnsense><opnsense/>',b'<bad/>',b'<opnsense>'):
            with self.assertRaises(ValueError):
                sqm.persistent_shaper(data)

    def test_duplicate_uuid(self):
        with self.assertRaises(ValueError):
            sqm.persistent_shaper(config(transform=lambda s:s.replace(P2,P1)))

    def test_preview_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'config.xml'
            f.write_bytes(config())
            before=f.read_bytes()
            with patch.object(sqm,'collect_inventory',return_value=live()),patch.object(sqm,'write_rate') as write,patch.object(sqm,'atomic_json') as save,contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(sqm.setup_preview('auto',str(f)),0)
                self.assertTrue(json.loads(out.getvalue())['ready'])
                write.assert_not_called()
                save.assert_not_called()
            self.assertEqual(f.read_bytes(),before)

    def test_missing_config_no_live_probe(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'collect_inventory') as collect,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sqm.setup_preview('auto',str(Path(d)/'missing')),1)
            self.assertEqual(json.loads(out.getvalue())['state'],'unavailable')
            collect.assert_not_called()


    def test_core_configuration_read_respects_writer_lock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'config.xml'
            path.write_bytes(config())
            with path.open('r+b') as writer:
                fcntl.flock(writer.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                writer.truncate(0)
                with patch.object(sqm.time,'sleep') as sleep:
                    with self.assertRaisesRegex(ValueError,'Configuration read contention exhausted'):
                        sqm.read_persistent(path)
                    self.assertEqual([c.args[0] for c in sleep.call_args_list],[.05,.10,.20])
                writer.write(config())
                writer.flush()
                fcntl.flock(writer.fileno(),fcntl.LOCK_UN)
            self.assertEqual(sqm.config_bytes(path),config())
            self.assertEqual(sqm.read_persistent(path),sqm.persistent_shaper(config()))

    def test_core_config_reader_rejects_symlinks_and_hardlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'config.xml'
            path.write_bytes(config())
            alias=Path(tmp)/'alias'
            alias.symlink_to(path)
            with self.assertRaises(OSError):
                sqm.config_bytes(alias)
            alias.unlink()
            alias.hardlink_to(path)
            with self.assertRaisesRegex(ValueError,'Unsafe configuration file'):
                sqm.config_bytes(path)

    def test_core_config_read_retries_and_reads_new_content_not_old(self):
        import fcntl
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'config.xml'
            path.write_bytes(config())
            new=config(extra='<revision/>')
            with path.open('r+b') as writer:
                fcntl.flock(writer.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                def release(_):
                    writer.truncate(0)
                    writer.seek(0)
                    writer.write(new)
                    writer.flush()
                    fcntl.flock(writer.fileno(),fcntl.LOCK_UN)
                with patch.object(sqm.time,'sleep',side_effect=release) as sleep:
                    self.assertEqual(sqm.config_bytes(path),new)
                    sleep.assert_called_once_with(.05)

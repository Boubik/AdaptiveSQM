from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_config_change_review as review


class ConfigReviewTests(unittest.TestCase):
    def test_redacted_categories_and_revision_only(self):
        old=(b'<opnsense><system/><revision><time>1</time><username>private</username>'
             b'<description>old</description></revision><filter/><privateTag>secret</privateTag></opnsense>')
        changed=old.replace(b'<time>1',b'<time>2')
        result=review.compare(old,changed)
        self.assertEqual(result['changed_sections'],['revision'])
        self.assertTrue(result['revision_only'])
        result=review.compare(old,changed.replace(b'<filter/>',b'<filter><rule/></filter>')
                              .replace(b'secret',b'private data'))
        self.assertEqual(result['changed_sections'],['filter','other','revision'])
        self.assertFalse(result['revision_only'])
        for sensitive in ('privateTag','secret','private data','username'):
            self.assertNotIn(sensitive,str(result))

    def test_candidate_selection_ignores_symlinks_and_unknown_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,mtime in [('config-1.xml',100),('config-2.xml',200),('config-3.xml',300),
                               ('not-config.xml',201)]:
                file=root/name
                file.write_text('fixture')
                os.utime(file,(mtime,mtime))
            (root/'config-4.xml').symlink_to(root/'config-2.xml')
            before,after=review.candidates(root,250)
            self.assertEqual(before[1].name,'config-2.xml')
            self.assertEqual(after[1].name,'config-3.xml')

    def test_unsupported_xml_refused(self):
        for data in (b'<!DOCTYPE x><opnsense/>',b'<other/>',b'<opnsense>'):
            with self.assertRaises((ValueError,review.ET.ParseError)):
                review.sections(data)


    def test_partial_review_retains_comparison_and_safe_error(self):
        current=b'<opnsense><system/><filter/></opnsense>'
        old=b'<opnsense><system/><filter><rule/></filter></opnsense>'
        def read(path,*args,**kwargs):
            if path==review.identity.MASTER or path==review.identity.GROUP:
                return b'fixture'
            if path==review.identity.CONFIG:
                return current
            if path==Path('/fixture/before'):
                return old
            raise review.identity.IdentitySourceError('unsafe_mode')
        with patch.object(review.identity,'read_fixed',side_effect=read), \
                patch.object(review.identity,'local_records',return_value=([],[])), \
                patch.object(review,'candidates',return_value=((100000000000,Path('/fixture/before')),
                                                               (200000000000,Path('/fixture/after')))), \
                patch.object(review.Path,'lstat',return_value=type('Stat',(),{'st_mtime':200.})()):
            result=review.review(150.)
        self.assertFalse(result['ok'])
        self.assertEqual(result['errors'],{'after_read':'after_read:unsafe_mode'})
        self.assertEqual(result['comparisons']['before_to_current']['changed_sections'],['filter'])
        self.assertNotIn('/fixture',str(result))

    def test_backup_scan_error_is_not_generic(self):
        with patch.object(review.identity,'read_fixed',return_value=b'<opnsense/>'), \
                patch.object(review.identity,'local_records',return_value=([],[])), \
                patch.object(review,'candidates',side_effect=review.identity.IdentitySourceError('owner_mismatch')), \
                patch.object(review.Path,'lstat',return_value=type('Stat',(),{'st_mtime':200.})()):
            result=review.review(150.)
        self.assertEqual(result['errors'],{'backup_scan':'backup_scan:owner_mismatch'})
        self.assertFalse(result['ok'])
        self.assertEqual(result['comparisons'],{})

    def test_directory_owner_check_does_not_bypass_write_mode_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            root.chmod(0o770)
            with self.assertRaisesRegex(ValueError,'unsafe_mode'):
                review.candidates(root,100.,owner_check=lambda st:None)


    def test_model_details_identify_known_plugin_without_values(self):
        old=(b'<opnsense><OPNsense><DynDNS><accounts><account uuid="private-id">'
             b'<lastUpdate>123</lastUpdate><password>secret</password>'
             b'</account></accounts></DynDNS><TrafficShaper><pipes/></TrafficShaper>'
             b'</OPNsense></opnsense>')
        changed=old.replace(b'123',b'456')
        result=review.compare(old,changed)['opnsense_models']
        self.assertTrue(result['complete'])
        self.assertEqual(result['models'],['DynDNS'])
        self.assertEqual(result['changes'],[
            dict(path='DynDNS/accounts/account/lastUpdate',kinds=['text_changed'])])
        for private in ('private-id','secret','123','456'):
            self.assertNotIn(private,str(result))

    def test_unknown_names_never_exported_and_attributes_reported(self):
        old=b'<opnsense><OPNsense><PrivatePlugin><SecretField uuid="hidden"/></PrivatePlugin></OPNsense></opnsense>'
        changed=old.replace(b'hidden',b'new-hidden')
        result=review.compare(old,changed)['opnsense_models']
        self.assertEqual(result['models'],['other'])
        self.assertEqual(result['changes'],[dict(path='other/other',kinds=['attributes_changed'])])
        for private in ('PrivatePlugin','SecretField','hidden'):
            self.assertNotIn(private,str(result))

    def test_model_reordering_and_duplicate_root_are_not_silent(self):
        old=b'<opnsense><OPNsense><TrafficShaper/><Firewall/></OPNsense></opnsense>'
        changed=old.replace(b'<TrafficShaper/><Firewall/>',b'<Firewall/><TrafficShaper/>')
        result=review.compare(old,changed)['opnsense_models']
        self.assertEqual(result['models'],['model_root'])
        duplicate=old.replace(b'</opnsense>',b'<OPNsense/></opnsense>')
        self.assertFalse(review.compare(old,duplicate)['opnsense_models']['complete'])

    def test_model_report_bound_is_explicit(self):
        old=b'<opnsense><OPNsense><DynDNS><status>1</status><lastUpdate>1</lastUpdate></DynDNS></OPNsense></opnsense>'
        changed=old.replace(b'>1<',b'>2<')
        with patch.object(review,'MAX_MODEL_ROWS',1):
            result=review.compare(old,changed)['opnsense_models']
        self.assertFalse(result['complete'])
        self.assertEqual(len(result['changes']),1)


    def test_scoped_comparison_ignores_unknown_plugin_but_not_bound_settings(self):
        import adaptive_sqm as sqm
        from test_setup import config
        from test_binding import plan
        binding=sqm.binding_from_plan(plan())
        row=dict(schema=1,uid=1998,gid=1998,phase='owned',nonce='a'*32)
        old=config(extra='<system/>')
        new=old.replace(b'</OPNsense>',b'<NewPlugin version="2"><foo/></NewPlugin></OPNsense>')
        result=review.scoped_compare(old,new,binding,row)
        self.assertTrue(result['scoped_configuration_unchanged'])
        self.assertTrue(result['bound_shaper_unchanged'])
        result=review.scoped_compare(old,new.replace(b'<bandwidth>200',b'<bandwidth>201'),binding,row)
        self.assertFalse(result['scoped_configuration_unchanged'])
        self.assertFalse(result['bound_shaper_unchanged'])
        collision=new.replace(b'<system/>',b'<system><user><name>other</name><uid>1998</uid></user></system>')
        result=review.scoped_compare(old,collision,binding,row)
        self.assertTrue(result['bound_shaper_unchanged'])
        self.assertFalse(result['reserved_identity_clear_after'])
        self.assertFalse(result['scoped_configuration_unchanged'])
        self.assertNotIn('1998',str(result))
        self.assertNotIn('a'*32,str(result))

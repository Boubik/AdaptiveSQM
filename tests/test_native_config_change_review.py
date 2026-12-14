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

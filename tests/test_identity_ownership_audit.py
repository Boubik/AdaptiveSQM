import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import identity_ownership_audit as audit


class OwnershipAuditTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.uid=1998 if os.geteuid()==0 else os.geteuid()
        self.gid=1998 if os.getegid()==0 else os.getegid()

    def scan(self,**kw):
        return audit.audit(self.uid,self.gid,roots=(self.root,),**kw)

    def test_numeric_owner_detected_and_no_authorization(self):
        path=self.root/'owned'
        path.touch()
        if os.geteuid()==0:
            os.chown(path,self.uid,self.gid)
        row=self.scan()
        self.assertTrue(row['complete'])
        self.assertGreaterEqual(row['uid_matches'],1)
        self.assertFalse(row['clear_in_scope'])
        self.assertFalse(row['authorization'])
        self.assertFalse(row['acl_checked'])

    def test_symlink_not_followed(self):
        (self.root/'loop').symlink_to(self.root,target_is_directory=True)
        row=self.scan()
        self.assertTrue(row['complete'])
        self.assertEqual(row['entries'],2)
        self.assertEqual(row['symlinks'],1)

    def test_budget_is_not_clearance(self):
        (self.root/'a').touch()
        row=self.scan(limit=1)
        self.assertFalse(row['complete'])
        self.assertFalse(row['clear_in_scope'])

    def test_missing_root_and_symlink_root_are_incomplete(self):
        path=self.root/'missing'
        row=audit.audit(self.uid,self.gid,roots=(path,))
        self.assertFalse(row['complete'])
        path.symlink_to(self.root,target_is_directory=True)
        row=audit.audit(self.uid,self.gid,roots=(path,))
        self.assertFalse(row['complete'])
        self.assertEqual(row['errors'],1)

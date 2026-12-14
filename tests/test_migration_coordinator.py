"""Combined migration tests with actual binding/ownership receipts, no host account commands."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import identity_system
import service_identity as identity
import migration_coordinator as migration
from test_setup import config,live


class FixtureSystem(identity_system.System):
    def __init__(self):
        super().__init__()
        self.config=config()
        self.configured=frozenset()
        self.users=[]
        self.groups=[]
        self.extra=None
        self.commands=[]
        self.fail_user=False

    def records(self):
        return copy.deepcopy((self.users,self.groups,self.extra))

    def create_group(self,row):
        self.commands.append('group')
        self.groups.append((identity.NAME,row['gid'],[]))

    def create_user(self,row):
        self.commands.append('user')
        if self.fail_user:
            raise OSError('Fixture account creation failure')
        self.users.append((identity.NAME,row['uid'],row['gid'],identity.SHELL,
                           identity.HOME,'*',identity.marker(row)))
        self.extra=[row['gid']]


def clear(uid,gid):
    return dict(clear_in_scope=True,complete=True,scope='fixed_sensitive_roots',
                authorization=False,acl_checked=False,uid_matches=0,gid_matches=0,
                errors=0,other_devices=0,missing_roots=0)


class MigrationCoordinatorTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.system=FixtureSystem()
        self.store=identity.IdentityStore(self.state)
        self.store.__enter__()
        self.addCleanup(self.store.__exit__,None,None,None)
        self.guard=Mock()
        self.audit=Mock(side_effect=clear)
        self.source={'rc':'fixture'}
        self.saves=0
        direct=patch.object(identity_system,'direct_free',return_value=True)
        direct.start()
        self.addCleanup(direct.stop)
        allocation=patch.object(identity_system,'allocate',return_value=1998)
        allocation.start()
        self.addCleanup(allocation.stop)

    def pair(self):
        return migration.read_pair(self.state,'auto',lambda:self.system.config,
                lambda requested,selected:live(),lambda:self.source)

    def save(self,value):
        self.saves+=1
        self.assertFalse((self.state/'binding.json').exists())
        sqm.atomic_json(self.state/'binding.json',value)

    def review(self):
        return migration.review(self.store,self.system,self.pair,self.audit,self.guard)

    def apply(self,row,approved=True):
        return migration.commit(self.store,self.system,self.pair,self.save,self.audit,
                  self.guard,row['confirmation_token'],scope_reviewed=approved)

    def test_complete_migration_preserves_exact_pair_and_never_activates(self):
        row=self.review()
        with patch.object(sqm,'write_rate') as writer,patch.object(migration.mg,'start') as start:
            result=self.apply(row)
        writer.assert_not_called()
        start.assert_not_called()
        self.assertEqual(self.system.commands,['group','user'])
        self.assertEqual(self.store.load()['phase'],'owned')
        self.assertEqual(sqm.load_binding(self.state/'binding.json'),row['pair']['binding'])
        self.assertFalse(result['activated'])
        self.assertEqual(result['uid'],1998)
        self.assertEqual(self.saves,1)
        self.assertGreaterEqual(self.audit.call_count,4)

    def test_explicit_review_and_stale_confirmation_required(self):
        row=self.review()
        with self.assertRaises(ValueError):
            self.apply(row,False)
        self.source={'rc':'changed'}
        with self.assertRaises(ValueError):
            self.apply(row)
        self.assertEqual(self.saves,0)
        self.assertEqual(self.system.commands,[])
        self.assertIsNone(self.store.load())

    def test_incomplete_audit_never_creates_binding_or_account(self):
        row=self.review()
        self.audit.side_effect=lambda *a:dict(clear(*a),complete=False)
        with self.assertRaises(ValueError):
            self.apply(row)
        self.assertEqual(self.saves,0)
        self.assertIsNone(self.store.load())

    def test_partial_group_failure_preserves_binding_and_blocks_retry(self):
        row=self.review()
        self.system.fail_user=True
        with self.assertRaises(OSError):
            self.apply(row)
        self.assertEqual(self.system.commands,['group','user'])
        self.assertEqual(self.store.load()['phase'],'planned')
        self.assertEqual(sqm.load_binding(self.state/'binding.json'),row['pair']['binding'])
        with self.assertRaises(ValueError):
            self.review()
        self.assertEqual(self.system.commands,['group','user'])
        self.assertEqual(self.saves,1)

    def test_existing_owned_identity_and_binding_are_not_recreated(self):
        self.apply(self.review())
        row=self.review()
        self.assertFalse(row['pair']['legacy'])
        self.assertEqual(row['identity']['status'],'owned')
        self.apply(row)
        self.assertEqual(self.system.commands,['group','user'])
        self.assertEqual(self.saves,1)

    def test_late_ownership_conflict_after_binding_blocks_account_commands(self):
        row=self.review()
        original=self.save
        def save(value):
            original(value)
            self.audit.side_effect=lambda *a:dict(clear(*a),uid_matches=1,clear_in_scope=False)
        self.save=save
        with self.assertRaises(ValueError):
            self.apply(row)
        self.assertEqual(self.system.commands,[])
        self.assertIsNone(self.store.load())
        self.assertEqual(self.saves,1)

    def test_changed_pair_after_binding_blocks_account_commands(self):
        row=self.review()
        original=self.save
        def save(value):
            original(value)
            self.source={'rc':'changed'}
        self.save=save
        with self.assertRaises(ValueError):
            self.apply(row)
        self.assertEqual(self.system.commands,[])
        self.assertIsNone(self.store.load())

    def test_owned_identity_without_supplementary_proof_refused(self):
        self.apply(self.review())
        self.system.extra=None
        with self.assertRaises(ValueError):
            self.review()

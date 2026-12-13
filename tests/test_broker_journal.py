import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import broker_journal as journal
import broker_policy as policy


class BrokerJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.p=policy.Policy('a'*64,'b'*64,'c'*64,(200000,40000),
                             (40000,8000),(300000,60000),active=True,clock=lambda:10.)
        frame=json.dumps(dict(schema=1,session='a'*64,sequence=1,operation='set_rate',
                              direction='down',rate_kbit=195000)).encode()
        self.intent=self.p.authorize(frame,self.evidence())

    def evidence(self,rates=(200000,40000),route='c'*64,at=10.,quorum=True):
        return policy.Evidence('b'*64,route,rates,at,quorum)

    def test_durable_receipt_survives_reopen_and_requires_verified_after(self):
        with journal.Journal(self.path) as j:
            self.assertIsNone(j.load())
            row=j.prepare(self.p,self.intent)
        with journal.Journal(self.path) as j:
            self.assertEqual(j.load(),row)
            self.assertEqual(journal.classify(row,self.evidence(),10.),'before')
            with self.assertRaises(ValueError): j.complete(row,self.evidence(),10.)
            with self.assertRaises(FileExistsError): j.prepare(self.p,self.intent)
            self.assertEqual(j.load(),row)
            after=self.evidence(self.intent.desired)
            self.assertEqual(journal.classify(row,after,10.),'after')
            j.complete(row,after,10.)
            self.assertIsNone(j.load())

    def test_unknown_route_rates_quorum_and_stale_evidence(self):
        with journal.Journal(self.path) as j:
            row=j.prepare(self.p,self.intent)
            for evidence in (self.evidence(route='d'*64),self.evidence(at=1.),
                             self.evidence(quorum=False),self.evidence(at=11.)):
                self.assertEqual(journal.classify(row,evidence,10.),'unverified')
                with self.assertRaises(ValueError): j.complete(row,evidence,10.)
            self.assertEqual(journal.classify(row,self.evidence((195000,39000)),10.),'external_or_partial')
            self.assertEqual(j.load(),row)

    def test_duplicate_corrupt_oversize_and_extra_fields(self):
        with journal.Journal(self.path) as j:
            row=j.prepare(self.p,self.intent)
            path=self.path/journal.RECEIPT
            for data in (b'{',b'{}',b'x'*4097,
                         json.dumps(dict(row,command='invalid')).encode(),
                         json.dumps(row).encode().replace(b'"schema": 1',b'"schema": 1,"schema": 1')):
                path.write_bytes(data)
                with self.assertRaises(ValueError): j.load()
                with self.assertRaises(FileExistsError): j.prepare(self.p,self.intent)

    def test_symlink_fifo_hardlink_and_mode(self):
        with journal.Journal(self.path) as j:
            p=self.path/journal.RECEIPT
            target=self.path/'target'
            target.write_bytes(b'untouched')
            target.chmod(0o600)
            for kind in ('symlink','fifo','hardlink','mode'):
                if kind=='symlink': p.symlink_to(target)
                elif kind=='fifo': os.mkfifo(p,0o600)
                elif kind=='hardlink': os.link(target,p)
                else:
                    p.write_bytes(b'{}')
                    p.chmod(0o644)
                with self.assertRaises((ValueError,OSError)): j.load()
                with self.assertRaises(FileExistsError): j.prepare(self.p,self.intent)
                p.unlink()
            self.assertEqual(target.read_bytes(),b'untouched')

    def test_private_directory_and_exclusive_lock(self):
        with journal.Journal(self.path):
            with self.assertRaises(BlockingIOError):
                with journal.Journal(self.path): pass
        self.path.chmod(0o755)
        with self.assertRaises(ValueError):
            with journal.Journal(self.path): pass

    def test_process_exit_after_durable_prepare_leaves_blocker(self):
        import subprocess
        code = """
import json, os, sys
import broker_journal as j
import broker_policy as p
policy=p.Policy('a'*64,'b'*64,'c'*64,(200000,40000),(40000,8000),(300000,60000),
                active=True,clock=lambda:10.)
frame=json.dumps(dict(schema=1,session='a'*64,sequence=1,operation='set_rate',
                      direction='down',rate_kbit=195000)).encode()
intent=policy.authorize(frame,p.Evidence('b'*64,'c'*64,(200000,40000),10.,True))
with j.Journal(sys.argv[1]) as store:
    store.prepare(policy,intent)
    os._exit(73)
"""
        run=subprocess.run([sys.executable,'-c',code,str(self.path)],
             cwd=Path(journal.__file__).parent,timeout=10)
        self.assertEqual(run.returncode,73)
        with journal.Journal(self.path) as j:
            row=j.load()
            self.assertEqual(journal.classify(row,self.evidence(),10.),'before')
            with self.assertRaises(FileExistsError): j.prepare(self.p,self.intent)

    def test_reject_unapproved_or_closed_intent(self):
        with journal.Journal(self.path) as j:
            with self.assertRaises(ValueError):
                j.prepare(self.p,policy.Intent('up',(200000,40000),(200000,39000)))
            self.p.close()
            with self.assertRaises(ValueError): j.prepare(self.p,self.intent)
            self.assertIsNone(j.load())

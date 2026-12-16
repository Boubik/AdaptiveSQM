"""Mocked compiler/loader only; no privileged commands or actual native execution."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import native_library as lib


class NativeLibraryTests(unittest.TestCase):
    source=b'fixed fixture source'
    sha=hashlib.sha256(source).hexdigest()

    def test_platform_and_digest_refused_before_compiler(self):
        guard=Mock()
        with patch.object(lib.platform,'system',return_value='Linux'), \
                patch.object(lib.subprocess,'run') as compiler:
            with self.assertRaises(ValueError):
                with lib.counter_library(self.source,self.sha,guard):
                    self.fail('unexpected')
            for source,sha in ((self.source,'0'*64),(b'',self.sha),('text',self.sha)):
                with self.assertRaises(ValueError):
                    with lib._build_counter(source,sha,guard):
                        self.fail('unexpected')
            compiler.assert_not_called()
            guard.assert_not_called()

    def test_scope_library_only_accepts_fixed_kinds_and_pinned_bytes(self):
        guard=Mock()
        with patch.object(lib.platform,'system',return_value='FreeBSD'), \
                patch.object(lib.os,'geteuid',return_value=0), \
                patch.object(lib.subprocess,'run') as compiler:
            for kind in ('counter','../route','other',True,None):
                with self.assertRaises(ValueError):
                    with lib.scope_library(kind,self.source,self.sha,guard):
                        self.fail('unexpected')
            for kind in ('route','address'):
                with self.assertRaises(ValueError):
                    with lib.scope_library(kind,self.source,'0'*64,guard):
                        self.fail('unexpected')
            compiler.assert_not_called()
            guard.assert_not_called()

    def test_shaper_library_refuses_unapproved_kinds_and_digest(self):
        guard=Mock()
        with patch.object(lib.platform,'system',return_value='FreeBSD'), \
                patch.object(lib.os,'geteuid',return_value=0), \
                patch.object(lib.subprocess,'run') as compiler:
            for kind in ('counter','route','address','../fq',True,None):
                with self.assertRaises(ValueError):
                    with lib.shaper_library(kind,self.source,self.sha,guard):
                        self.fail('unexpected')
            for kind in ('topology','fq'):
                with self.assertRaises(ValueError):
                    with lib.shaper_library(kind,self.source,'0'*64,guard):
                        self.fail('unexpected')
            compiler.assert_not_called()
            guard.assert_not_called()

    def test_scope_build_uses_private_fixed_names(self):
        guard=Mock()
        for kind in ('route','address','topology','fq'):
            paths=[]
            def compile_fixture(argv,**kwargs):
                directory=kwargs['cwd']
                paths.append(directory)
                self.assertEqual((directory/(kind+'.c')).read_bytes(),self.source)
                self.assertEqual(directory.stat().st_mode&0o777,0o700)
                (directory/(kind+'.so')).write_bytes(b'\x7fELFfixture')
            with patch.object(lib.platform,'system',return_value='FreeBSD'), \
                    patch.object(lib.os,'geteuid',return_value=os.geteuid()), \
                    patch.object(lib.subprocess,'run',side_effect=compile_fixture), \
                    patch.object(lib.ctypes,'CDLL',return_value=Mock()) as load:
                # The underlying build contract can be tested without root.
                with lib._build_counter(self.source,self.sha,guard,kind=kind):
                    self.assertTrue(paths[0].exists())
                self.assertEqual(Path(load.call_args.args[0]).name,kind+'.so')
            self.assertFalse(paths[0].exists())

    def test_private_build_guard_and_cleanup(self):
        guard=Mock()
        loaded=Mock()
        paths=[]
        def compile_fixture(argv,**kwargs):
            directory=kwargs['cwd']
            paths.append(directory)
            self.assertEqual(directory.stat().st_mode&0o777,0o700)
            self.assertEqual(argv[0],lib.CC)
            self.assertEqual((directory/'counter.c').read_bytes(),self.source)
            self.assertEqual((directory/'counter.c').stat().st_mode&0o777,0o600)
            self.assertEqual(kwargs['env']['TMPDIR'],str(directory))
            self.assertTrue(kwargs['close_fds'])
            self.assertEqual(kwargs['timeout'],30)
            (directory/'counter.so').write_bytes(b'\x7fELFfixture')
        def load_fixture(path,**kwargs):
            self.assertGreaterEqual(guard.call_count,4)
            self.assertEqual(Path(path).stat().st_mode&0o777,0o500)
            self.assertEqual(kwargs['mode'],os.RTLD_LOCAL|os.RTLD_NOW)
            return loaded
        with patch.object(lib.subprocess,'run',side_effect=compile_fixture), \
                patch.object(lib.ctypes,'CDLL',side_effect=load_fixture):
            with lib._build_counter(self.source,self.sha,guard) as result:
                self.assertIs(result,loaded)
                self.assertTrue(paths[0].exists())
            self.assertFalse(paths[0].exists())
        self.assertGreaterEqual(guard.call_count,5)

    def test_bad_output_source_mutation_or_guard_failure_never_loads(self):
        for fault in ('not_elf','symlink','hardlink','source','mode','guard','compile'):
            with self.subTest(fault=fault):
                paths=[]
                guard=Mock(side_effect=[None,None,ValueError('fixture')] if fault=='guard' else None)
                def compile_fixture(argv,**kwargs):
                    directory=kwargs['cwd']
                    paths.append(directory)
                    target=directory/'counter.so'
                    if fault=='compile':
                        raise subprocess.CalledProcessError(1,argv)
                    if fault in ('symlink','hardlink'):
                        other=directory/'other'
                        other.write_bytes(b'\x7fELFfixture')
                        if fault=='symlink':
                            target.symlink_to(other)
                        else:
                            os.link(other,target)
                    else:
                        target.write_bytes(b'wrong' if fault=='not_elf' else b'\x7fELFfixture')
                    if fault=='mode':
                        target.chmod(0o666)
                    if fault=='source':
                        (directory/'counter.c').write_bytes(b'changed')
                with patch.object(lib.subprocess,'run',side_effect=compile_fixture), \
                        patch.object(lib.ctypes,'CDLL') as load:
                    with self.assertRaises((OSError,ValueError,subprocess.SubprocessError)):
                        with lib._build_counter(self.source,self.sha,guard):
                            self.fail('unexpected')
                    load.assert_not_called()
                self.assertEqual(len(paths),1)
                self.assertFalse(paths[0].exists())


    def test_finite_factory_brackets_every_read_and_retires_before_library_exit(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        cli=Mock(return_value=(100,200))
        owned=[]
        @contextmanager
        def library(*_args):
            try:
                yield Mock()
            finally:
                self.assertTrue(owned[0].closed)
                self.assertIsNone(owned[0].reader)
                self.assertIsNone(owned[0].cli)
                self.assertIsNone(owned[0].clock)
        with patch.object(lib,'counter_library',side_effect=library), \
                patch.object(counters,'CounterReader',return_value=reader):
            factory=lib.finite_counter_factory(self.source,self.sha)
            with factory('pppoe0',cli,Mock()) as source:
                owned.append(source)
                self.assertEqual(source(),(100,200))
                self.assertEqual(source(),(100,200))
                self.assertEqual(source.parity_checks,2)
            self.assertEqual(cli.call_count,4)
            with self.assertRaises(ValueError):
                source()


    def test_counter_fault_drops_reader_and_callbacks_before_context_exit(self):
        import native_counter_source as counters
        reader=Mock()
        reader.collect.side_effect=OSError('private')
        cli=Mock(return_value=(100,200))
        source=counters.PinnedCounter(reader,'pppoe0',cli)
        with self.assertRaises(ValueError):
            source()
        self.assertTrue(source.closed)
        self.assertEqual(source.failure,'native_read')
        self.assertFalse(source.last_bracketed)
        for key in ('reader','cli','clock'):
            self.assertIsNone(getattr(source,key))
        source.retire()
        with self.assertRaises(ValueError):
            source()
        reader.collect.assert_called_once()


    def test_finite_counter_factory_never_builds_twice_even_after_failure(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        for fail in (False,True):
            with self.subTest(fail=fail):
                entries=[]
                @contextmanager
                def library(*args):
                    entries.append(True)
                    if fail:
                        raise ValueError('fixture setup failure')
                    yield Mock()
                with patch.object(lib,'counter_library',side_effect=library), \
                     patch.object(counters,'CounterReader',return_value=Mock()):
                    factory=lib.finite_counter_factory(self.source,self.sha)
                    if fail:
                        with self.assertRaisesRegex(ValueError,'fixture setup failure'):
                            with factory('pppoe0',Mock(),Mock()):
                                self.fail('unexpected source')
                    else:
                        with factory('pppoe0',Mock(),Mock()):
                            with self.assertRaisesRegex(ValueError,'already consumed'):
                                with factory('pppoe0',Mock(),Mock()):
                                    self.fail('duplicate source')
                    with self.assertRaisesRegex(ValueError,'already consumed'):
                        with factory('pppoe0',Mock(),Mock()):
                            self.fail('duplicate build')
                self.assertEqual(entries,[True])


    def test_owner_reuses_one_build_but_recreates_counter_epoch(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        builds=[]
        readers=[]
        guard=Mock()
        library=Mock()
        @contextmanager
        def build(*args):
            builds.append(args)
            yield library
        def reader_factory(loaded):
            self.assertIs(loaded,library)
            reader=Mock()
            # A different interface index and lower counters are allowed
            # only in a freshly and independently guarded epoch.
            reader.collect.return_value=dict(schema=1,ifindex=7+len(readers),
                counters=[100-len(readers),200-len(readers)])
            readers.append(reader)
            return reader
        with patch.object(lib,'counter_library',side_effect=build), \
             patch.object(counters,'CounterReader',side_effect=reader_factory):
            with lib.counter_epoch_owner(self.source,self.sha,guard,max_epochs=3) as owner:
                stale=[]
                for i in range(3):
                    cli=Mock(return_value=(100-i,200-i))
                    fresh_guard=Mock()
                    with owner.epoch('pppoe0',cli,fresh_guard) as epoch:
                        self.assertIsNone(epoch.index)
                        self.assertIsNone(epoch.minimum)
                        self.assertEqual(epoch(),(100-i,200-i))
                        self.assertTrue(epoch.last_bracketed)
                        self.assertEqual(epoch.parity_checks,1)
                        self.assertEqual(epoch.index,7+i)
                        with self.assertRaises(ValueError):
                            with owner.epoch('pppoe0',cli,fresh_guard):
                                self.fail('overlapping epoch')
                        self.assertEqual(cli.call_count,2)
                    stale.append(epoch)
                    self.assertTrue(epoch.closed)
                    self.assertIsNone(epoch.reader)
                    self.assertIsNone(epoch.cli)
                    self.assertIsNone(owner.active)
                    for retired in stale:
                        with self.assertRaises(ValueError):
                            retired()
                with self.assertRaises(ValueError):
                    with owner.epoch('pppoe0',Mock(),Mock()):
                        self.fail('budget exceeded')
                self.assertEqual(owner.epochs,3)
            self.assertTrue(owner.closed)
            self.assertIsNone(owner.library)
            self.assertIsNone(owner.guard)
            self.assertEqual(len(builds),1)
            self.assertEqual(len(readers),3)
            self.assertTrue(all(reader.collect.call_count==1 for reader in readers))

    def test_owner_lifetime_guard_failure_retires_active_epoch(self):
        import native_counter_source as counters
        owner=lib.CounterEpochOwner(Mock(),Mock(),2)
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(counters,'CounterReader',return_value=reader):
            with self.assertRaises(ValueError):
                with owner.epoch('pppoe0',Mock(return_value=(100,200)),Mock()) as epoch:
                    owner.guard.side_effect=ValueError('outer lease changed')
                    epoch()
            self.assertTrue(epoch.closed)
            self.assertTrue(owner.closed)
            self.assertIsNone(owner.library)
            self.assertIsNone(owner.active)
            reader.collect.assert_not_called()
            with self.assertRaises(ValueError):
                with owner.epoch('pppoe0',Mock(),Mock()):
                    self.fail('retired owner')

    def test_owner_failed_epoch_consumes_budget_and_never_reuses_source(self):
        import native_counter_source as counters
        owner=lib.CounterEpochOwner(Mock(),Mock(),2)
        with patch.object(counters,'CounterReader',return_value=Mock()) as reader:
            with self.assertRaises(ValueError):
                with owner.epoch('pppoe0',Mock(),Mock(side_effect=ValueError('epoch changed'))):
                    self.fail('invalid epoch')
            reader.assert_not_called()
            self.assertFalse(owner.busy)
            with owner.epoch('pppoe0',Mock(),Mock()) as epoch:
                owner.retire()
                self.assertTrue(epoch.closed)
                with self.assertRaises(ValueError):
                    epoch()
            self.assertEqual(owner.epochs,2)
            self.assertTrue(owner.closed)

    def test_owner_budget_validation_precedes_build(self):
        with patch.object(lib,'counter_library') as build:
            for invalid in (0,17,True,1.5,None):
                with self.assertRaises(ValueError):
                    with lib.counter_epoch_owner(self.source,self.sha,Mock(),max_epochs=invalid):
                        self.fail('invalid budget')
            build.assert_not_called()


    def test_owner_guard_cannot_retire_and_return_success(self):
        import native_counter_source as counters
        for where in ('outer','epoch','cli'):
            owner=lib.CounterEpochOwner(Mock(),Mock(),2)
            guard=Mock()
            cli=Mock(return_value=(100,200))
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            if where=='outer':
                owner.guard.side_effect=owner.retire
            elif where=='epoch':
                guard.side_effect=owner.retire
            else:
                cli.side_effect=lambda:(owner.retire(),(100,200))[1]
            with patch.object(counters,'CounterReader',return_value=reader) as new:
                with self.assertRaises(ValueError):
                    with owner.epoch('pppoe0',cli,guard) as source:
                        source()
                if where!='cli':
                    new.assert_not_called()
            self.assertTrue(owner.closed)
            self.assertFalse(owner.busy)
            self.assertIsNone(owner.active)
            reader.collect.assert_not_called()


    def test_retirement_inside_counter_callback_cannot_publish_new_proof(self):
        import native_counter_source as counters
        for where in ('first','native','last','clock'):
            with self.subTest(where=where):
                reader=Mock()
                row=dict(schema=1,ifindex=7,counters=[100,200])
                reader.collect.return_value=row
                cli=Mock(return_value=(100,200))
                clock=Mock(return_value=10.)
                source=counters.PinnedCounter(reader,'pppoe0',cli,
                    parity_interval=1,max_parity_seconds=2.,clock=clock)
                def revoke(value):
                    source.retire()
                    return value
                if where=='first':
                    cli.side_effect=lambda:revoke((100,200))
                elif where=='last':
                    cli.side_effect=[(100,200)]
                    def read_cli():
                        return (100,200) if cli.call_count==1 else revoke((100,200))
                    cli.side_effect=read_cli
                elif where=='native':
                    reader.collect.side_effect=lambda _:revoke(row)
                else:
                    clock.side_effect=lambda:10. if clock.call_count==1 else revoke(10.)
                with self.assertRaises(ValueError):
                    source()
                self.assertTrue(source.closed)
                self.assertFalse(source.last_bracketed)
                self.assertEqual(source.native_reads,0)
                self.assertEqual(source.parity_checks,0)
                self.assertIsNone(source.minimum)
                self.assertIsNone(source.index)

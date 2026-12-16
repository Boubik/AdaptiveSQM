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

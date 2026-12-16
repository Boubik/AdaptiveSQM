"""Native library ownership tests, including a harmless local C fixture."""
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

    def test_owner_reuses_one_library_across_serial_clean_epochs_only(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        loaded=Mock()
        entries=[]
        retired=[]
        @contextmanager
        def library(*args):
            entries.append(args)
            try:
                yield loaded
            finally:
                self.assertTrue(owner.closed)
                self.assertIsNone(owner._library)
        def new_reader(value):
            self.assertIs(value,loaded)
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            return reader
        cli=Mock(return_value=(100,200))
        guard=Mock()
        with patch.object(lib,'counter_library',side_effect=library), \
                patch.object(counters,'CounterReader',side_effect=new_reader) as reader:
            with lib.counter_epoch_owner(self.source,self.sha,guard) as owner:
                for _ in range(32):
                    with owner.open('pppoe0',cli,guard) as source:
                        self.assertEqual(source.native_reads,0)
                        self.assertIsNone(source.index)
                        self.assertEqual(source(),(100,200))
                        with self.assertRaises(ValueError):
                            with owner.open('pppoe0',cli,guard):
                                self.fail('overlapping epoch')
                    self.assertTrue(source.closed)
                    self.assertIsNone(source.reader)
                    retired.append(source)
                self.assertFalse(owner.closed)
            self.assertEqual(reader.call_count,32)
        self.assertEqual(len(entries),1)
        self.assertEqual(cli.call_count,64)
        self.assertEqual(guard.call_count,64)
        with self.assertRaises(ValueError):
            with owner.open('pppoe0',cli,guard):
                self.fail('retired owner')
        for source in retired:
            with self.assertRaises(ValueError):
                source()

    def test_owner_fails_closed_after_guard_fault_or_caught_native_fault(self):
        import native_counter_source as counters
        for failure in ('before','after','caught','body','external'):
            with self.subTest(failure=failure):
                reader=Mock()
                reader.collect.side_effect=ValueError('fixture native failure')
                guard=Mock(side_effect=ValueError('fixture guard') if failure=='before' else
                           [None,ValueError('fixture guard')] if failure=='after' else None)
                owner=lib.CounterEpochOwner(Mock())
                cli=Mock(return_value=(100,200))
                with patch.object(counters,'CounterReader',return_value=reader) as create:
                    if failure in ('caught','external'):
                        with owner.open('pppoe0',cli,guard) as source:
                            if failure=='caught':
                                with self.assertRaises(counters.CounterEpochFault):
                                    source()
                            else:
                                owner.retire()
                            self.assertTrue(source.closed)
                    else:
                        with self.assertRaises(ValueError):
                            with owner.open('pppoe0',cli,guard):
                                raise ValueError('fixture body')
                    self.assertTrue(owner.closed)
                    self.assertIsNone(owner._active)
                    self.assertIsNone(owner._library)
                    calls=create.call_count
                    with self.assertRaises(ValueError):
                        with owner.open('pppoe0',cli,guard):
                            self.fail('unexpected replacement')
                    self.assertEqual(create.call_count,calls)

    @unittest.skipUnless(sys.platform.startswith(('linux','freebsd')) and
                         os.access(lib.CC,os.X_OK),'ELF C compiler unavailable')
    def test_real_compiled_fixture_reuses_one_load_for_independent_epochs(self):
        # Exercise the actual compiler, loader and ctypes ABI on a tiny
        # fixed fixture. No kernel interface reads or privileged actions.
        source=b"""
#include <stdint.h>
#include <string.h>
__attribute__((visibility("default")))
uint32_t asqm_counter_abi(void) { return 1; }
__attribute__((visibility("default")))
int asqm_read_counters(const char *name, uint32_t *index,
                       uint64_t *rx, uint64_t *tx) {
    if (strcmp(name, "pppoe0") != 0) return 1;
    *index = 7; *rx = 100; *tx = 200;
    return 0;
}
"""
        sha=lib.digest(source)
        guard=Mock()
        cli=Mock(return_value=(100,200))
        with patch.object(lib,'counter_library',side_effect=lib._build_counter), \
                patch.object(lib.subprocess,'run',wraps=lib.subprocess.run) as build, \
                patch.object(lib.ctypes,'CDLL',wraps=lib.ctypes.CDLL) as load:
            with lib.counter_epoch_owner(source,sha,guard) as owner:
                for _ in range(64):
                    with owner.open('pppoe0',cli,guard) as epoch:
                        self.assertEqual(epoch.native_reads,0)
                        self.assertEqual(epoch(),(100,200))
                        self.assertEqual((epoch.index,epoch.native_reads,epoch.parity_checks),(7,1,1))
                    self.assertTrue(epoch.closed)
                    self.assertIsNone(epoch.reader)
                    with self.assertRaises(ValueError):
                        epoch()
                self.assertFalse(owner.closed)
            self.assertTrue(owner.closed)
            self.assertIsNone(owner._library)
            build.assert_called_once()
            load.assert_called_once()
            self.assertFalse(Path(load.call_args.args[0]).exists())
        self.assertEqual(cli.call_count,128)

    def test_owner_preserves_independent_highwater_and_index_across_clean_epochs(self):
        import native_counter_source as counters
        for fault in ('none','interface','index','leading','native','empty'):
            with self.subTest(fault=fault):
                owner=lib.CounterEpochOwner(Mock())
                first=Mock()
                first.collect.return_value=dict(schema=1,ifindex=7,counters=[110,210])
                second=Mock()
                second.collect.return_value=dict(schema=1,ifindex=8 if fault=='index' else 7,
                    counters=[119,230] if fault=='native' else [130,230])
                guard=Mock()
                cli=Mock(side_effect=[(100,200),(120,220),
                    (119,220) if fault=='leading' else (120,220),(140,240)])
                with patch.object(counters,'CounterReader',side_effect=[first,second]) as create:
                    with owner.open('pppoe0',cli,guard) as source:
                        self.assertEqual(source(),(110,210))
                    self.assertTrue(source.closed)
                    self.assertEqual(owner._minimum,(120,220))
                    self.assertEqual(owner._index,7)
                    if fault in ('none','empty'):
                        with owner.open('pppoe0',cli,guard) as next_source:
                            self.assertIsNone(next_source.index)
                            self.assertIsNone(next_source.previous)
                            self.assertEqual(next_source.native_reads,0)
                            if fault=='none':
                                self.assertEqual(next_source(),(130,230))
                        self.assertFalse(owner.closed)
                        self.assertEqual(owner._minimum,(140,240) if fault=='none' else (120,220))
                        self.assertEqual(owner._index,7)
                    else:
                        with self.assertRaises(ValueError):
                            with owner.open('wan0' if fault=='interface' else 'pppoe0',cli,guard) as next_source:
                                next_source()
                        self.assertTrue(owner.closed)
                        self.assertIsNone(owner._minimum)
                        self.assertIsNone(owner._library)
                        if fault=='interface':
                            self.assertEqual(create.call_count,1)
                        if fault in ('interface','leading'):
                            second.collect.assert_not_called()
                        self.assertEqual(cli.call_count,2 if fault=='interface' else 3)
                owner.retire()
                self.assertIsNone(owner._index)
                self.assertIsNone(owner._minimum)

    def test_counter_seed_requires_complete_typed_identity_and_floor(self):
        import native_counter_source as counters
        reader,cli=Mock(),Mock()
        for index,minimum in ((None,(1,2)),(7,None),(True,(1,2)),(0,(1,2)),
                              (7,(True,2)),(7,[1,2]),(7,(1,)),(7,(1,2**64))):
            with self.assertRaises(ValueError):
                counters.PinnedCounter(reader,'pppoe0',cli,
                    expected_index=index,minimum_counters=minimum)
        reader.collect.assert_not_called()
        cli.assert_not_called()


    @unittest.skipUnless(sys.platform.startswith(('linux','freebsd')) and
                         os.access(lib.CC,os.X_OK),'ELF C compiler unavailable')
    def test_real_compiled_serial_factory_builds_once_on_first_epoch(self):
        source=b"""
#include <stdint.h>
#include <string.h>
__attribute__((visibility("default")))
uint32_t asqm_counter_abi(void) { return 1; }
__attribute__((visibility("default")))
int asqm_read_counters(const char *name, uint32_t *index,
                       uint64_t *rx, uint64_t *tx) {
    if (strcmp(name, "pppoe0") != 0) return 1;
    *index = 7; *rx = 100; *tx = 200;
    return 0;
}
"""
        sha=lib.digest(source)
        cli=Mock(return_value=(100,200))
        with patch.object(lib,'counter_library',side_effect=lib._build_counter), \
                patch.object(lib.subprocess,'run',wraps=lib.subprocess.run) as build, \
                patch.object(lib.ctypes,'CDLL',wraps=lib.ctypes.CDLL) as load:
            with lib.serial_counter_factory(source,sha) as factory:
                build.assert_not_called()
                load.assert_not_called()
                for _ in range(32):
                    with factory('pppoe0',cli,Mock()) as epoch:
                        self.assertEqual(epoch(),(100,200))
                        self.assertEqual((epoch.index,epoch.native_reads,epoch.parity_checks),(7,1,1))
                    self.assertTrue(epoch.closed)
                    self.assertIsNone(epoch.reader)
                build.assert_called_once()
                load.assert_called_once()
                self.assertTrue(Path(load.call_args.args[0]).exists())
            self.assertFalse(Path(load.call_args.args[0]).exists())
            with self.assertRaises(ValueError):
                with factory('pppoe0',cli,Mock()):
                    self.fail('escaped compiled factory')
        self.assertEqual(cli.call_count,64)


    def test_serial_factory_loads_lazily_and_reuses_only_clean_epochs(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        loaded=Mock()
        entries=[]
        exits=[]
        guards=[]
        @contextmanager
        def library(source,digest,guard):
            entries.append((source,digest))
            guards.append(guard)
            guard()
            try:
                yield loaded
            finally:
                exits.append(True)
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        cli=Mock(return_value=(100,200))
        with patch.object(lib,'counter_library',side_effect=library), \
                patch.object(counters,'CounterReader',return_value=reader) as create:
            with lib.serial_counter_factory(self.source,self.sha) as factory:
                self.assertEqual(entries,[])
                for _ in range(12):
                    guard=Mock()
                    with factory('pppoe0',cli,guard) as adapter:
                        self.assertEqual(adapter(),(100,200))
                        with self.assertRaises(ValueError):
                            with factory('pppoe0',cli,guard):
                                self.fail('overlapping epoch')
                    self.assertTrue(adapter.closed)
                    self.assertEqual(guard.call_count,3 if _==0 else 2)
                    self.assertEqual(exits,[])
                with self.assertRaises(ValueError):
                    guards[0]()
            self.assertEqual(entries,[(self.source,self.sha)])
            self.assertEqual(exits,[True])
            self.assertEqual(create.call_count,12)
            self.assertEqual(cli.call_count,24)
            with self.assertRaises(ValueError):
                with factory('pppoe0',cli,Mock()):
                    self.fail('escaped factory')
            self.assertEqual(create.call_count,12)

    def test_serial_factory_never_reloads_after_terminal_fault(self):
        from contextlib import contextmanager
        import native_counter_source as counters
        for fault in ('build','guard','body','caught'):
            entries=[]
            exits=[]
            reader=Mock()
            reader.collect.side_effect=ValueError('fixture native failure')
            @contextmanager
            def library(_source,_digest,guard):
                entries.append(True)
                if fault=='build':
                    raise ValueError('fixture build')
                try:
                    guard()
                    yield Mock()
                finally:
                    exits.append(True)
            guard=Mock(side_effect=ValueError('fixture guard') if fault=='guard' else None)
            with patch.object(lib,'counter_library',side_effect=library), \
                    patch.object(counters,'CounterReader',return_value=reader):
                with lib.serial_counter_factory(self.source,self.sha) as factory:
                    if fault=='caught':
                        with factory('pppoe0',Mock(return_value=(1,2)),guard) as epoch:
                            with self.assertRaises(counters.CounterEpochFault):
                                epoch()
                    else:
                        with self.assertRaises(ValueError):
                            with factory('pppoe0',Mock(),guard):
                                raise ValueError('fixture body')
                    with self.assertRaises(ValueError):
                        with factory('pppoe0',Mock(),Mock()):
                            self.fail('terminal retry')
                    self.assertEqual(entries,[True])
                    self.assertEqual(exits,[] if fault=='build' else [True])
                self.assertEqual(entries,[True])

    def test_unused_serial_factory_never_builds_and_rejects_bad_digest(self):
        with patch.object(lib,'counter_library') as library:
            with lib.serial_counter_factory(self.source,self.sha):
                pass
            with self.assertRaises(ValueError):
                with lib.serial_counter_factory(self.source,'0'*64):
                    self.fail('invalid digest')
            library.assert_not_called()

"""Dormant native library build boundary; no installation or runtime selector.

The trusted caller must supply previously verified source bytes and digest,
and hold the lifecycle lease. A library is built only for this invocation.
Never load an existing binary from a checkout, state file or user path.
"""
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import tempfile

SOURCE_LIMIT=32768
LIBRARY_LIMIT=2*1024*1024
CC='/usr/bin/cc'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def protected_directory(path):
    info=path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or
            stat.S_IMODE(info.st_mode)!=0o700):
        raise ValueError('Unsafe native build directory')
    return info


def read_private(path,limit,*,mode=None):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        before=os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.geteuid() or
                before.st_nlink!=1 or before.st_mode&0o7022 or
                (mode is not None and stat.S_IMODE(before.st_mode)!=mode) or
                not 0<before.st_size<=limit):
            raise ValueError('Unsafe native build file')
        data=stream.read(limit+1)
        after=os.fstat(stream.fileno())
        if (len(data)!=before.st_size or
                (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                not os.path.samestat(after,path.lstat())):
            raise ValueError('Native build file changed')
    return data


@contextmanager
def _build_counter(source,expected_digest,guard,*,kind='counter'):
    if (type(kind) is not str or kind not in ('counter','route','address','topology','fq') or
            type(source) is not bytes or not 0<len(source)<=SOURCE_LIMIT or
            type(expected_digest) is not str or
            not re.fullmatch(r'[0-9a-f]{64}',expected_digest) or
            digest(source)!=expected_digest or not callable(guard)):
        raise ValueError('Invalid pinned native source')
    guard()
    with tempfile.TemporaryDirectory(prefix='asqm-'+kind+'-',dir='/tmp') as tmp:
        directory=Path(tmp)
        initial=protected_directory(directory)
        def check():
            if not os.path.samestat(initial,protected_directory(directory)):
                raise ValueError('Native build directory replaced')
            guard()
        cfile=directory/(kind+'.c')
        library=directory/(kind+'.so')
        fd=os.open(cfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as stream:
            stream.write(source)
        if read_private(cfile,SOURCE_LIMIT,mode=0o600)!=source:
            raise ValueError('Native source staging mismatch')
        check()
        subprocess.run([CC,'-std=gnu11','-O2','-Wall','-Wextra','-Werror',
            '-fPIC','-shared','-fvisibility=hidden',str(cfile),'-o',str(library)],
            cwd=directory,env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C',
                               'TMPDIR':str(directory)},
            stdin=subprocess.DEVNULL,capture_output=True,timeout=30,check=True,close_fds=True)
        check()
        if read_private(cfile,SOURCE_LIMIT,mode=0o600)!=source:
            raise ValueError('Native source changed during build')
        binary=read_private(library,LIBRARY_LIMIT)
        if not binary.startswith(b'\x7fELF'):
            raise ValueError('Native output is not ELF')
        # The directory is private and pinned. Refuse a substituted or
        # writable output before calling the dynamic loader.
        library.chmod(0o500)
        if read_private(library,LIBRARY_LIMIT,mode=0o500)!=binary:
            raise ValueError('Native output changed')
        check()
        loaded=ctypes.CDLL(str(library),mode=os.RTLD_LOCAL|os.RTLD_NOW)
        check()
        if read_private(library,LIBRARY_LIMIT,mode=0o500)!=binary:
            raise ValueError('Native library changed during load')
        yield loaded


@contextmanager
def counter_library(source,expected_digest,guard):
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root library build required')
    with _build_counter(source,expected_digest,guard) as library:
        yield library


@contextmanager
def scope_library(kind,source,expected_digest,guard):
    """Fixed read-only route/address build for stopped laboratory use."""
    if (type(kind) is not str or kind not in ('route','address') or
            platform.system()!='FreeBSD' or os.geteuid()!=0):
        raise ValueError('Native root scope library build required')
    with _build_counter(source,expected_digest,guard,kind=kind) as library:
        yield library


@contextmanager
def shaper_library(kind,source,expected_digest,guard):
    """Fixed read-only Dummynet libraries for stopped laboratory use."""
    if (type(kind) is not str or kind not in ('topology','fq') or
            platform.system()!='FreeBSD' or os.geteuid()!=0):
        raise ValueError('Native root shaper library build required')
    with _build_counter(source,expected_digest,guard,kind=kind) as library:
        yield library


def finite_counter_factory(source,expected_digest):
    """Trusted, explicit finite-trial factory. Never called by installed entry.

    Every read is independently bracketed by CLI during the initial
    integration stage. No native-only write evidence or silent fallback.
    The prepared source is retired before its build context is removed.
    """
    used=False
    @contextmanager
    def open_epoch(interface,cli,guard):
        nonlocal used
        # A finite experiment owns one build/load. Never recompile after
        # a failure or rotation. Dropping CDLL references is not proof
        # that the platform dynamic loader unmapped the object.
        if used:
            raise ValueError('Native counter factory already consumed')
        used=True
        from native_counter_source import CounterReader,PinnedCounter
        with counter_library(source,expected_digest,guard) as library:
            source_reader=PinnedCounter(CounterReader(library),interface,cli,
                                       parity_interval=1)
            try:
                yield source_reader
            finally:
                source_reader.retire()
    return open_epoch


class CounterEpochOwner:
    """Sequential laboratory epochs over one pinned library.

    The caller holds the outer lifecycle lease for the owner's lifetime
    and supplies a fresh, independent epoch guard at every open. This
    object is synchronous and single-threaded, not a runtime selector.
    Every endpoint retains strict independent CLI parity.
    """
    def __init__(self,library,guard,max_epochs):
        if not callable(guard) or type(max_epochs) is not int or not 1<=max_epochs<=16:
            raise ValueError('Invalid native owner budget')
        self.library,self.guard=library,guard
        self.max_epochs=max_epochs
        self.epochs=0
        self.closed=False
        self.busy=False
        self.active=None

    def check(self):
        if self.closed:
            raise ValueError('Native counter owner retired')
        try:
            self.guard()
            if self.closed:
                raise ValueError('Native counter owner retired during guard')
        except BaseException:
            self.retire()
            raise

    def retire(self):
        self.closed=True
        if self.active is not None:
            self.active.retire()
        self.active=None
        self.library=self.guard=None

    @contextmanager
    def epoch(self,interface,cli,guard):
        from native_counter_source import CounterReader,PinnedCounter
        if (self.closed or self.busy or self.epochs>=self.max_epochs or
                not callable(cli) or not callable(guard)):
            raise ValueError('Native counter epoch unavailable')
        self.busy=True
        self.epochs+=1  # Failed setup also consumes the bounded budget.
        source=None
        try:
            self.check()
            guard()
            self.check()
            def guarded_cli():
                self.check()
                guard()
                self.check()
                value=cli()
                guard()
                self.check()
                return value
            source=PinnedCounter(CounterReader(self.library),interface,guarded_cli,
                                 parity_interval=1)
            self.active=source
            guard()
            self.check()
            yield source
            if not self.closed:
                guard()
                self.check()
        finally:
            if source is not None:
                source.retire()
            self.active=None
            self.busy=False


@contextmanager
def counter_epoch_owner(source,expected_digest,guard,*,max_epochs=8):
    """One explicit, bounded lab build, no installation or native writes."""
    if type(max_epochs) is not int or not 1<=max_epochs<=16 or not callable(guard):
        raise ValueError('Invalid native owner budget')
    with counter_library(source,expected_digest,guard) as library:
        owner=CounterEpochOwner(library,guard,max_epochs)
        try:
            owner.check()
            yield owner
        finally:
            owner.retire()

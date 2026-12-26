"""Pinned native library build boundary for explicit trials.

The trusted caller must supply previously verified source bytes and digest,
and hold the lifecycle lease. A library is built only for this invocation.
Never load an existing binary from a checkout, state file or user path.
"""
from contextlib import ExitStack, contextmanager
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
def _build_counter(source,expected_digest,guard,*,timeout=30):
    if (type(source) is not bytes or not 0<len(source)<=SOURCE_LIMIT or
            type(expected_digest) is not str or
            not re.fullmatch(r'[0-9a-f]{64}',expected_digest) or
            digest(source)!=expected_digest or not callable(guard)):
        raise ValueError('Invalid pinned native source')
    guard()
    with tempfile.TemporaryDirectory(prefix='asqm-counter-',dir='/tmp') as tmp:
        directory=Path(tmp)
        initial=protected_directory(directory)
        def check():
            if not os.path.samestat(initial,protected_directory(directory)):
                raise ValueError('Native build directory replaced')
            guard()
        cfile=directory/'counter.c'
        library=directory/'counter.so'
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
            stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,check=True,close_fds=True)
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
def counter_library(source,expected_digest,guard,*,continuous=False):
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root library build required')
    build=(_build_counter(source,expected_digest,guard,timeout=8) if continuous else
           _build_counter(source,expected_digest,guard))
    with build as library:
        yield library


class CounterEpochOwner:
    """One pinned library, serial independent fully bracketed epochs.

    Source-only lifecycle helper. No policy, journal, automatic fallback,
    or authority to reuse a library after a failed epoch. Actual loader
    mapping lifetime belongs to the hosting process, not this object.
    """
    def __init__(self,library):
        self._library=library
        self._active=None
        self._interface=None
        self._index=self._minimum=None
        self._opening=False
        self.closed=False

    def retire(self):
        self.closed=True
        active,self._active=self._active,None
        self._library=None
        self._interface=self._index=self._minimum=None
        if active is not None:
            active.retire()

    @contextmanager
    def open(self,interface,cli,guard):
        from native_counter_source import CounterReader,PinnedCounter
        if self.closed or self._opening or self._active is not None or not callable(guard):
            raise ValueError('Counter library owner unavailable')
        self._opening=True
        source=None
        try:
            guard()
            if self.closed:
                raise ValueError('Counter library owner retired during preparation')
            if self._interface is not None and interface!=self._interface:
                raise ValueError('Counter library owner interface changed')
            source=PinnedCounter(CounterReader(self._library),interface,cli,
                                 parity_interval=1,max_parity_seconds=10,
                                 expected_index=self._index,minimum_counters=self._minimum)
            self._interface=interface
            self._active=source
            guard()
            if self.closed or source.closed:
                raise ValueError('Counter epoch retired during preparation')
            self._opening=False
            yield source
            if source.closed:
                # A caught terminal fault or premature external retirement
                # does not authorize another epoch in the same owner.
                self.retire()
            elif source.native_reads:
                # Carry only independent identity and a lower bound,
                # never an interval, calibration or policy evidence.
                if not source.last_bracketed or source.parity_checks!=source.native_reads:
                    raise ValueError('Counter owner endpoint not independently verified')
                self._index,self._minimum=source.index,source.minimum
        except BaseException:
            self.retire()
            raise
        finally:
            self._opening=False
            if source is not None:
                source.retire()
            self._active=None


@contextmanager
def counter_epoch_owner(source,expected_digest,guard):
    """Build/load once, retire all access paths before removing staging.

    Caller must independently authorize every new epoch and hold the
    required native lifecycle leases. Never force dlclose through ctypes.
    """
    with counter_library(source,expected_digest,guard) as library:
        owner=CounterEpochOwner(library)
        try:
            yield owner
        finally:
            owner.retire()


def finite_counter_factory(source,expected_digest):
    """Trusted, explicit finite-trial factory. Never called by installed entry.

    Every read is independently bracketed by CLI during the initial
    integration stage. No native-only write evidence or silent fallback.
    The prepared source is retired before its build context is removed.
    """
    @contextmanager
    def open_epoch(interface,cli,guard):
        with counter_epoch_owner(source,expected_digest,guard) as owner:
            with owner.open(interface,cli,guard) as source_reader:
                yield source_reader
    return open_epoch

@contextmanager
def serial_counter_factory(source,expected_digest):
    """Lazy single-load factory for an explicitly bounded renewal trial.

    Enter this outer context around the trusted invocation, never around
    an installed service. The first epoch's guard authorizes the build;
    each later epoch supplies its own independent guard. No retry after
    any terminal source/guard/body fault, and no library load until used.
    """
    if (type(source) is not bytes or not 0<len(source)<=SOURCE_LIMIT or
            type(expected_digest) is not str or digest(source)!=expected_digest):
        raise ValueError('Invalid pinned native source')
    closed=False
    opening=False
    owner=None
    with ExitStack() as lifetime:
        @contextmanager
        def open_epoch(interface,cli,guard):
            nonlocal closed,opening,owner
            if closed or opening or not callable(guard):
                raise ValueError('Serial counter factory unavailable')
            opening=True
            try:
                if owner is None:
                    # Do not keep the first epoch's guard alive through
                    # the suspended loader context after construction.
                    preparation=[guard]
                    def build_guard():
                        if not preparation:
                            raise ValueError('Native build guard retired')
                        preparation[0]()
                    try:
                        owner=lifetime.enter_context(counter_epoch_owner(
                            source,expected_digest,build_guard))
                    finally:
                        preparation.clear()
                with owner.open(interface,cli,guard) as epoch:
                    yield epoch
                if owner.closed:
                    closed=True
                    lifetime.close()
                    owner=None
            except BaseException:
                closed=True
                try:
                    lifetime.close()
                finally:
                    owner=None
                raise
            finally:
                opening=False
        try:
            yield open_epoch
        finally:
            closed=True
            try:
                lifetime.close()
            finally:
                owner=None

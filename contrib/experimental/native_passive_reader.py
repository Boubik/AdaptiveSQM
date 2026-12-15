"""Lab-only owner of two restricted read-only native BPF descriptors.

No installation, subprocess, network transmission, service integration or
write authority. The trusted caller supplies a preloaded verified library,
an independently pinned WAN source and route guard. No untrusted IPC.
"""
from contextlib import contextmanager
import ctypes
import os
import platform
import re
import secrets
import select
import time

from passive_ipv4 import IPv4Handshake
from passive_stream_merge import StreamMerge,MAX_PENDING,ns,drop

MAX_READS_PER_DIRECTION=8
MAX_BUFFER=16384


OPEN_FAILURES={-11:'bpf_layout_changed',-12:'bpf_descriptor_metadata',-1:'bpf_scope',-2:'bpf_version',-3:'bpf_buffer',
               -4:'bpf_attach',-5:'bpf_datalink',-6:'bpf_direction',
               -7:'bpf_timestamp',-8:'bpf_filter',-9:'bpf_rights',-10:'bpf_device',
               -13:'bpf_reject_filter',-14:'bpf_buffer_mode',-15:'bpf_buffer_set',
               -16:'bpf_immediate',-17:'bpf_buffer_readback',-18:'bpf_interface_changed',
               -19:'bpf_lock',-20:'bpf_ioctl_limit',-21:'bpf_cap_limit',-22:'bpf_cap_verify'}
READ_FAILURES={-1:'bpf_read_scope',-2:'bpf_stats_before',-3:'bpf_read_io',
               -4:'bpf_stats_after',-5:'bpf_drop',-6:'bpf_decode'}
CAPTURE_FAILURES=tuple(READ_FAILURES.values())+('bpf_read_unknown','capture_record',
    'capture_drop','capture_batch','capture_timestamp','capture_budget','capture_drain',
    'capture_merge','capture_internal','capture_wait')


class CaptureReadError(ValueError):
    def __init__(self,code):
        self.code=code if type(code) is str and code in CAPTURE_FAILURES else 'capture_internal'
        super().__init__(self.code)


class CaptureOpenError(ValueError):
    def __init__(self,code):
        self.code=OPEN_FAILURES.get(code,'bpf_unknown') if type(code) is int else 'bpf_unknown'
        super().__init__(self.code)


class Record(ctypes.Structure):
    _fields_=[('sec',ctypes.c_uint64),('nsec',ctypes.c_uint32),
              ('len',ctypes.c_uint32),('data',ctypes.c_ubyte*120)]


class NativeReader:
    def __init__(self,library,interface,local):
        if type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
            raise ValueError('Invalid capture interface')
        # Validate the exact IPv4 scope before any descriptor allocation.
        IPv4Handshake(local,bytes(32))
        self.interface,self.local=interface,local
        # Single-owner sequential reader. Reuse bounded ctypes storage;
        # each returned packet is an independent immutable bytes object.
        self._rows=(Record*MAX_PENDING)()
        self._drops=ctypes.c_uint32()
        self._reading=False
        self.library=library
        library.asqm_bpf_abi.argtypes=[]
        library.asqm_bpf_abi.restype=ctypes.c_uint32
        if library.asqm_bpf_abi()!=2:
            raise ValueError('BPF reader ABI mismatch')
        self.open=library.asqm_bpf_open
        self.open.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint,
                            ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint32)]
        self.open.restype=ctypes.c_int
        self.read=library.asqm_bpf_read
        self.read.argtypes=[ctypes.c_int,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint,ctypes.c_uint,
                            ctypes.POINTER(Record),ctypes.c_size_t,
                            ctypes.POINTER(ctypes.c_uint32)]
        self.read.restype=ctypes.c_int

    def acquire(self,out):
        if type(out) is not int or out not in (0,1):
            raise ValueError('Invalid capture direction')
        size=ctypes.c_uint32()
        layout=ctypes.c_uint32(0xffffffff)
        fd=self.open(self.interface.encode('ascii'),self.local,out,ctypes.byref(size),ctypes.byref(layout))
        if fd<0:
            raise CaptureOpenError(fd)
        if fd<3 or not 0<size.value<=MAX_BUFFER or layout.value not in (0,4):
            os.close(fd)
            raise CaptureOpenError(-12)
        return fd,size.value,layout.value

    def collect(self,handle,out):
        if (type(handle) is not tuple or len(handle)!=3 or
                any(type(v) is not int for v in handle) or
                handle[0]<3 or not 0<handle[1]<=MAX_BUFFER or handle[2] not in (0,4) or
                type(out) is not int or out not in (0,1)):
            raise ValueError('Invalid BPF read scope')
        fd,size,layout=handle
        if self._reading:
            raise CaptureReadError('capture_internal')
        self._reading=True
        n=None
        try:
            self._drops.value=0
            n=self.read(fd,size,self.local,out,layout,self._rows,MAX_PENDING,ctypes.byref(self._drops))
            if not 0<=n<=MAX_PENDING:
                raise CaptureReadError(READ_FAILURES.get(n,'bpf_read_unknown'))
            if n==0:
                return (),self._drops.value
            result=[]
            for i in range(n):
                row=self._rows[i]
                at=row.sec*1000000000+row.nsec
                if not ns(at) or row.nsec>=1000000000 or not 40<=row.len<=120:
                    raise CaptureReadError('capture_record')
                result.append((at,bytes(row.data[:row.len])))
            return tuple(result),self._drops.value
        finally:
            # Do not retain previously observed headers in the reusable buffer.
            # The empty fast path does not touch the record storage.
            if type(n) is not int or not 0<=n<=MAX_PENDING:
                ctypes.memset(self._rows,0,ctypes.sizeof(self._rows))
            elif n:
                ctypes.memset(self._rows,0,n*ctypes.sizeof(Record))
            self._reading=False


class Pair:
    """One pinned capture epoch. Invalidating it closes both descriptors."""
    def __init__(self,reader,handles,local,guard,*,clock=time.monotonic_ns,
                 random_bytes=secrets.token_bytes,close=os.close):
        self.reader,self.handles,self.guard=reader,handles,guard
        if (type(handles) is not tuple or len(handles)!=2 or
                any(type(h) is not tuple or len(h)!=3 or h[2] not in (0,4) for h in handles) or
                handles[0][2]!=handles[1][2]):
            raise CaptureOpenError(-11)
        self.datalink='null' if handles[0][2]==4 else 'raw'
        self.clock,self._close=clock,close
        self.closed=False
        self.epoch=random_bytes(16)
        self.merge=StreamMerge(local,random_bytes(32),self.epoch)
        self.start=clock()
        if not ns(self.start):
            raise ValueError('Invalid capture start time')

    def close(self):
        if not self.closed:
            self.closed=True
            error=None
            for fd,_,_ in self.handles:
                try:
                    self._close(fd)
                except OSError as exc:
                    error=exc
            if error is not None:
                raise error

    def wait_readable(self,timeout_ms,*,poll_factory=select.poll):
        """Bounded readiness hint only; never substitute for a complete drain."""
        if self.closed:
            raise ValueError('Capture descriptor pair closed')
        try:
            if type(timeout_ms) is not int or timeout_ms not in (250,500):
                raise CaptureReadError('capture_wait')
            descriptors={h[0] for h in self.handles}
            if len(descriptors)!=2 or min(descriptors)<3:
                raise CaptureReadError('capture_wait')
            poll=poll_factory()
            for fd in sorted(descriptors):
                poll.register(fd,select.POLLIN)
            events=poll.poll(timeout_ms)
            seen=set()
            for fd,flags in events:
                if fd not in descriptors or fd in seen or flags!=select.POLLIN:
                    raise CaptureReadError('capture_wait')
                seen.add(fd)
            return bool(seen)
        except (OSError,ValueError,TypeError,OverflowError) as exc:
            self.close()
            raise CaptureReadError('capture_wait') from exc
        except BaseException:
            self.close()
            raise

    def _drain(self,out,remaining):
        records=[]
        previous=None
        for _ in range(MAX_READS_PER_DIRECTION):
            rows,drops=self.reader.collect(self.handles[out],out)
            if not drop(drops) or drops:
                raise CaptureReadError('capture_drop')
            if type(rows) is not tuple or len(rows)>MAX_PENDING:
                raise CaptureReadError('capture_batch')
            if not rows:
                return tuple(records),drops
            for at,packet in rows:
                if not ns(at) or (previous is not None and at<previous):
                    raise CaptureReadError('capture_timestamp')
                previous=at
                # Initial descriptor attachment times differ. Never pair
                # packets captured before the common epoch began.
                if at<self.start:
                    continue
                records.append((at,packet))
                if len(records)>remaining:
                    raise CaptureReadError('capture_budget')
        raise CaptureReadError('capture_drain')

    def collect(self):
        if self.closed:
            raise ValueError('Capture descriptor pair closed')
        try:
            self.guard()
            watermark=self.clock()
            inbound,a=self._drain(0,MAX_PENDING)
            outbound,b=self._drain(1,MAX_PENDING-len(inbound))
            self.guard()
            now=self.clock()
            row=self.merge.consume(now_ns=now,watermark_ns=watermark,epoch=self.epoch,
                inbound=inbound,outbound=outbound,drops=(a,b),drained=(True,True))
            if not row['ok']:
                raise CaptureReadError('capture_merge')
            return row
        except BaseException:
            self.close()
            raise


@contextmanager
def open_pair(library,interface,local,guard,*,clock=time.monotonic_ns):
    """Explicit authorized lab access; no production caller.

    Descriptor rights are restricted in C; this is not yet a non-root
    process sandbox. A privileged setup owner must not serve untrusted
    requests or hand descriptors to the controller.
    """
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not callable(guard):
        raise ValueError('Requires authorized FreeBSD lab capture')
    reader=NativeReader(library,interface,local)
    handles=[]
    pair=None
    try:
        guard()
        for direction in (0,1):
            handle=reader.acquire(direction)
            if any(handle[0]==old[0] for old in handles):
                raise ValueError('Duplicate capture descriptor')
            handles.append(handle)
        if handles[0][2]!=handles[1][2]:
            raise CaptureOpenError(-11)
        guard()
        pair=Pair(reader,tuple(handles),local,guard,clock=clock,close=os.close)
        yield pair
    finally:
        if pair is not None:
            pair.close()
        else:
            # Close every successfully acquired descriptor, even if a
            # subsequent allocation or source check failed.
            error=None
            for fd,_,_ in handles:
                try:
                    os.close(fd)
                except OSError as exc:
                    error=exc
            if error is not None:
                raise error

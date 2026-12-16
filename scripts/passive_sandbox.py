"""Stopped-lab-only non-root BPF aggregate process; no production caller.

Parent opens locked read-only capture descriptors, pins WAN independently
and accepts bounded advisory aggregates only. Child cannot authorize rates.
"""
from contextlib import contextmanager,nullcontext
import json
import os
from pathlib import Path
import platform
import pwd
import socket
import stat
import statistics
import time
import subprocess
import sys

import native_api_shadow as shadow
from native_passive_reader import NativeReader,CaptureOpenError,CaptureReadError
from hybrid_probe_shadow import freshness,number
import broker_ipc
import controller_channel as channel

MODULES=('native_passive_reader','passive_stream_merge','passive_capture_batch',
         'passive_ipv4','passive_rtt')
MAX_SAMPLES=60
OPEN_CODES=('sandbox_stage','sandbox_reader','sandbox_guard','sandbox_descriptor',
            'sandbox_spawn','sandbox_ready','sandbox_child_identity','sandbox_child_limits',
            'sandbox_child_import','sandbox_child_library','sandbox_child_pair',
            'sandbox_child_capsicum','sandbox_child_rights','sandbox_child_namespace')
CHILD_CODES=dict(enumerate(OPEN_CODES[6:],40))


class SandboxOpenError(ValueError):
    def __init__(self,code):
        self.code=code if code in OPEN_CODES else 'sandbox_ready'
        super().__init__(self.code)

BOOT=r'''
import ctypes, json, os, resource, socket, struct, sys
phase=40
def startup_error(*_args):
    os._exit(phase)
sys.excepthook=startup_error
uid,gid,ipc,count,fd0,size0,layout0,fd1,size1,layout1=map(int,sys.argv[1:11])
stage,interface,local=sys.argv[11:14]
event_wait_ms=int(sys.argv[14])
if (uid<=0 or gid<=0 or not 1<=count<=60 or event_wait_ms not in (0,250,500) or
        os.getresuid()!=(uid,uid,uid) or os.getresgid()!=(gid,gid,gid) or
        set(os.getgroups())-{gid} or len({ipc,fd0,fd1})!=3 or
        min(ipc,fd0,fd1)<3 or layout0 not in (0,4) or layout0!=layout1 or
        not all(0<n<=16384 for n in (size0,size1))):
    raise RuntimeError("Invalid capture worker identity or descriptor budget")
phase=41
for kind,maximum in ((resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0),
        (resource.RLIMIT_AS,256*1024*1024),(resource.RLIMIT_NOFILE,64),
        (resource.RLIMIT_CPU,5)):
    soft,hard=resource.getrlimit(kind)
    value=min([maximum]+[v for v in (soft,hard) if v!=resource.RLIM_INFINITY])
    resource.setrlimit(kind,(value,value))
phase=42
# FileFinder needs directory listing permission, which the staged 0711
# directory deliberately denies. Load only the exact trusted staged files,
# in dependency order, without adding a search directory to sys.path.
import importlib.util
for name in ("passive_rtt","passive_ipv4","passive_capture_batch",
             "passive_stream_merge","native_passive_reader"):
    if name in sys.modules:
        raise RuntimeError("Unexpected capture module already loaded")
    spec=importlib.util.spec_from_file_location(name,stage+"/"+name+".py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Missing capture module loader")
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
from native_passive_reader import NativeReader,Pair,CaptureReadError
local=bytes.fromhex(local)
phase=43
library=ctypes.CDLL(stage+"/passive.so",mode=os.RTLD_LOCAL|os.RTLD_NOW)
reader=NativeReader(library,interface,local)
# Generate epoch and opaque flow salt before entering capability mode.
phase=44
pair=Pair(reader,((fd0,size0,layout0),(fd1,size1,layout1)),local,lambda:None)
s=socket.socket(fileno=ipc)
phase=45
libc=ctypes.CDLL(None,use_errno=True)
mode=ctypes.c_uint()
if libc.cap_enter()!=0 or libc.cap_getmode(ctypes.byref(mode))!=0 or mode.value!=1:
    raise RuntimeError("Capsicum required")
phase=46
verify=library.asqm_bpf_verify
verify.argtypes=[ctypes.c_int]
verify.restype=ctypes.c_int
if verify(fd0)!=0 or verify(fd1)!=0:
    raise RuntimeError("Capture capability rights not verified")
# Harmless negative namespace check: no access even to a new /dev/null.
phase=47
try:
    unexpected=os.open("/dev/null",os.O_RDONLY)
except OSError:
    pass
else:
    os.close(unexpected)
    raise RuntimeError("Capability namespace unexpectedly accessible")
def send(row):
    data=json.dumps(row,separators=(",",":"),allow_nan=False).encode("ascii")
    if not 1<=len(data)<=512:
        raise ValueError("Invalid aggregate frame")
    s.settimeout(2.)
    s.sendall(struct.pack("!H",len(data))+data)
sys.excepthook=sys.__excepthook__
try:
    send(dict(schema=1,ready=True,capsicum=True))
    for sequence in range(1,count+1):
        s.settimeout(10.)
        if s.recv(1)!=(b"W" if event_wait_ms else b"R"):
            raise ValueError("Invalid fixed capture request")
        try:
            if event_wait_ms:
                readable=pair.wait_readable(event_wait_ms)
                send(dict(schema=1,sequence=sequence,readable=readable))
                s.settimeout(10.)
                if s.recv(1)!=b"R":
                    raise ValueError("Invalid fixed drain request")
            row=pair.collect()
            if row.get("ok") is not True or pair.closed:
                raise CaptureReadError("capture_merge")
        except CaptureReadError as exc:
            send(dict(schema=1,ok=False,sequence=sequence,failure_code=exc.code))
            raise SystemExit(2)
        row["sequence"]=sequence
        send(row)
finally:
    pair.close()
    s.close()
'''


def fixture_identity(name):
    if type(name) is not str or not name or len(name)>64:
        raise ValueError('Invalid existing fixture identity')
    user=pwd.getpwnam(name)
    if (user.pw_uid<=0 or user.pw_gid<=0 or user.pw_shell not in
            ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false')):
        raise ValueError('Non-login fixture identity required')
    return user.pw_uid,user.pw_gid


def stage_sources(stage):
    """Stage only fixed verified program sources, never captured packets."""
    stage=Path(stage)
    parent=stage.parent.lstat()
    info=stage.lstat()
    library=(stage/'passive.so').lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=0 or
            (parent.st_mode&0o022 and not parent.st_mode&stat.S_ISVTX) or
            not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or
            stat.S_IMODE(info.st_mode)!=0o700 or not stat.S_ISREG(library.st_mode) or
            library.st_uid!=0 or library.st_nlink!=1 or library.st_mode&0o022):
        raise ValueError('Unsafe capture sandbox staging')
    for name in MODULES:
        data=shadow.read_source(shadow.ROOT/'contrib/experimental'/(name+'.py'))
        with (stage/(name+'.py')).open('xb') as stream:
            stream.write(data)
        (stage/(name+'.py')).chmod(0o444)
    (stage/'passive.so').chmod(0o555)
    # Only code needs to be readable by the non-root child. No directory
    # writes or listing permissions; parent owns all staged source bytes.
    stage.chmod(0o711)


def aggregate(row,sequence):
    if (type(row) is not dict or set(row)!={'schema','ok','reason','accepted_headers',
                'rtt','recent_rtt','freshness','closed','watermark_age_seconds','sequence'} or
            type(row['schema']) is not int or row['schema']!=1 or
            type(row['sequence']) is not int or row['sequence']!=sequence or
            row['ok'] is not True or row['closed'] is not False or row['reason']!='observed' or
            type(row['accepted_headers']) is not int or not 0<=row['accepted_headers']<=128 or
            not number(row['watermark_age_seconds'],0,1)):
        raise ValueError('Invalid sandbox capture frame')
    rtt=row['rtt']
    if (type(rtt) is not dict or set(rtt)!={'schema','source','samples','median_ms','p90_ms','saturated'} or
            type(rtt['schema']) is not int or rtt['schema']!=1 or
            rtt['source']!='passive_tcp_handshake' or rtt['saturated'] is not False or
            type(rtt['samples']) is not int or not 0<=rtt['samples']<=256 or
            any((v is not None if rtt['samples']==0 else not number(v,0,2000))
                for v in (rtt['median_ms'],rtt['p90_ms']))):
        raise ValueError('Invalid sandbox RTT aggregate')
    freshness(row['freshness'])
    if row['freshness']['saturated'] or row['freshness']['recent_samples']>rtt['samples']:
        raise ValueError('Inconsistent sandbox freshness')
    recent=row['recent_rtt']
    if (type(recent) is not dict or set(recent)!={'samples','median_ms','p90_ms'} or
            type(recent['samples']) is not int or recent['samples']!=row['freshness']['recent_samples'] or
            any((v is not None if recent['samples']==0 else not number(v,0,2000))
                for v in (recent['median_ms'],recent['p90_ms'])) or
            (recent['samples'] and recent['median_ms']>recent['p90_ms']) or
            (rtt['samples'] and rtt['median_ms']>rtt['p90_ms'])):
        raise ValueError('Inconsistent recent passive RTT aggregate')
    return {k:v for k,v in row.items() if k!='sequence'}


class Client:
    def __init__(self,sock,proc,guard,count,*,datalink=None,event_wait_ms=0):
        if type(event_wait_ms) is not int or event_wait_ms not in (0,250,500):
            raise ValueError('Invalid capture wait budget')
        self.event_wait_ms=event_wait_ms
        self.ready_wakes=self.timeout_wakes=0
        self._timings={'readiness':[],'lease_acquire':[],'guarded_drain':[]}
        self.sock,self.proc,self.guard,self.count=sock,proc,guard,count
        self.sequence=0
        self.datalink=datalink
        self.closed=False

    def retire(self):
        # The launch context owns actual socket close and process reaping.
        # Revoke escaped client references immediately, including direct
        # frame reads. Keep only the bounded accounting for reports.
        self.closed=True
        self.sock=self.proc=self.guard=None

    def event_timing(self):
        if not self.event_wait_ms or self.sequence!=self.count or any(
                len(v)!=self.sequence for v in self._timings.values()):
            raise ValueError('Incomplete capture timing')
        return {name:dict(median_ms=round(statistics.median(values)*1000,3),
                         max_ms=round(max(values)*1000,3))
                for name,values in self._timings.items()}

    def _receive(self):
        if self.closed:
            raise ValueError('Capture sandbox closed')
        raw=channel.decode(broker_ipc.read_frame(self.sock,max_size=512))
        if (type(raw) is dict and set(raw)=={'schema','ok','sequence','failure_code'} and
                type(raw['schema']) is int and raw['schema']==1 and raw['ok'] is False and
                type(raw['sequence']) is int and raw['sequence']==self.sequence+1):
            raise CaptureReadError(raw['failure_code'])
        return raw

    def collect(self,*,boundary=nullcontext):
        if self.closed or self.sequence>=self.count:
            raise ValueError('Capture sandbox closed')
        try:
            readable=None
            if self.event_wait_ms:
                started=time.monotonic()
                # Readiness is not a measurement. No drain or aggregate can
                # occur until the parent acquires the original vendor epoch.
                if self.proc.poll() is not None:
                    raise ValueError('Capture sandbox exited')
                self.sock.settimeout(1.)
                self.sock.sendall(b'W')
                hint=self._receive()
                if (type(hint) is not dict or set(hint)!={'schema','sequence','readable'} or
                        type(hint['schema']) is not int or hint['schema']!=1 or
                        type(hint['sequence']) is not int or hint['sequence']!=self.sequence+1 or
                        type(hint['readable']) is not bool):
                    raise ValueError('Invalid capture readiness frame')
                readable=hint['readable']
                waiting_done=time.monotonic()
            with boundary():
                if self.event_wait_ms:
                    acquired=time.monotonic()
                self.guard()
                if self.proc.poll() is not None:
                    raise ValueError('Capture sandbox exited')
                self.sock.settimeout(1.)
                self.sock.sendall(b'R')
                try:
                    raw=self._receive()
                except CaptureReadError:
                    self.guard()
                    raise
                row=aggregate(raw,self.sequence+1)
                self.guard()
                if self.sequence+1==self.count:
                    # Reap before accounting CPU; abnormal exit invalidates
                    # the final aggregate.
                    if self.proc.wait(timeout=3)!=0:
                        raise ValueError('Capture sandbox did not exit cleanly')
            # Do not publish or advance the sequence until the boundary's
            # exit check also succeeds.
            if self.event_wait_ms:
                finished=time.monotonic()
                times=(waiting_done-started,acquired-waiting_done,finished-acquired)
                if not all(0<=v<=60 for v in times):
                    raise ValueError('Invalid capture phase timing')
                for name,value in zip(self._timings,times):
                    self._timings[name].append(value)
            self.sequence+=1
            if self.sequence==self.count:
                self.retire()
            if readable is not None:
                self.ready_wakes+=int(readable)
                self.timeout_wakes+=int(not readable)
            return row
        except BaseException:
            self.retire()
            raise


@contextmanager
def open_sandbox(library,stage,interface,local,guard,uid,gid,count,*,event_wait_ms=0):
    if (platform.system()!='FreeBSD' or os.geteuid()!=0 or not callable(guard) or
            type(uid) is not int or not 0<uid<2**32-1 or
            type(gid) is not int or not 0<gid<2**32-1 or
            type(count) is not int or not 1<=count<=MAX_SAMPLES or
            type(event_wait_ms) is not int or event_wait_ms not in (0,250,500)):
        raise ValueError('Invalid stopped capture sandbox launch')
    phase='sandbox_stage'
    handles=[]
    proc=None
    entered=False
    try:
        stage_sources(stage)
        phase='sandbox_reader'
        reader=NativeReader(library,interface,local)
        phase='sandbox_guard'
        guard()
        phase='sandbox_descriptor'
        for direction in (0,1):
            item=reader.acquire(direction)
            if item[0]<3 or any(item[0]==v[0] for v in handles):
                if item[0]<3:
                    os.close(item[0])
                raise ValueError('Invalid capture descriptor')
            handles.append(item)
        if handles[0][2]!=handles[1][2]:
            raise CaptureOpenError(-11)
        phase='sandbox_guard'
        guard()
        datalink='null' if handles[0][2]==4 else 'raw'
        phase='sandbox_spawn'
        parent,child=socket.socketpair()
        with parent,child:
            proc=subprocess.Popen([sys.executable,'-I','-S','-B','-c',BOOT,
                str(uid),str(gid),str(child.fileno()),str(count),
                *(str(v) for item in handles for v in item),
                str(stage),interface,local.hex(),str(event_wait_ms)],
                user=uid,group=gid,extra_groups=[],umask=0o077,cwd='/',
                env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},close_fds=True,
                pass_fds=(child.fileno(),*(fd for fd,_,_ in handles)),
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            child.close()
            while handles:
                fd,_,_=handles.pop()
                os.close(fd)
            phase='sandbox_ready'
            row=channel.decode(broker_ipc.read_frame(parent,timeout=2,max_size=512))
            if (type(row) is not dict or set(row)!={'schema','ready','capsicum'} or
                    type(row['schema']) is not int or row['schema']!=1 or
                    row['ready'] is not True or row['capsicum'] is not True or proc.poll() is not None):
                raise ValueError('Capture sandbox not ready')
            phase='sandbox_guard'
            guard()
            entered=True
            client=Client(parent,proc,guard,count,datalink=datalink,event_wait_ms=event_wait_ms)
            try:
                yield client
            finally:
                client.retire()
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,EOFError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        if entered or isinstance(exc,CaptureOpenError):
            raise
        if phase=='sandbox_ready' and proc is not None:
            # EOF may arrive just before waitpid reports the child's exit.
            try:
                code=proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                code=None
            if type(code) is int:
                phase=CHILD_CODES.get(code,phase)
        raise SandboxOpenError(phase) from exc
    finally:
        try:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=3)
        finally:
            error=None
            for fd,_,_ in handles:
                try:
                    os.close(fd)
                except OSError as exc:
                    error=exc
            if error is not None:
                raise error

"""Bounded experimental controller process launcher; no native writer or CLI.

Only trusted parent code supplies session configuration and source directory.
The finite CPU budget scales with the fixed sample budget, not wall time.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import socket
import signal
import subprocess
import sys

import broker_ipc
import controller_channel as channel
import controller_client
from identity_system import read_fixed

ROOT=Path(__file__).resolve().parents[2]
class WorkerExited(ValueError):
    """Kernel-observed child termination, never inferred from IPC text."""
    def __init__(self,status):
        super().__init__('Worker no longer available')
        self.status=status

    @property
    def recoverable(self):
        # SIGKILL may be an external kill/OOM; do not infer the cause.
        # Security/resource violations and unexplained ordinary exits remain fatal.
        return type(self.status) is int and self.status==-signal.SIGKILL


class WorkerLaunchUnavailable(ValueError):
    """Known transient launch failure; never a malformed sandbox handshake."""
    REASONS=('worker_launch_resource','worker_launch_timeout','worker_launch_sigkill')
    def __init__(self,reason):
        if reason not in self.REASONS:
            raise ValueError('Unknown worker launch interruption')
        super().__init__(reason)
        self.reason=reason


MAX_SAMPLES=3600
DEFAULT_THRESHOLDS=(20.,30.,50.)
PINNED_CONTROLLER=None

BOOT=r'''
import hashlib, json, math, os, resource, socket, statistics, struct, sys, time
from collections import deque
uid,gid,fd,count,capsicum=map(int,sys.argv[1:6])
if not 1<=count<=3600:
    raise RuntimeError('Invalid worker budget')
rates,floors,caps,thresholds=json.loads(sys.argv[6])
holds=json.loads(sys.argv[7])
learned=json.loads(sys.argv[8]) if len(sys.argv)>8 else [None,None]
diagnostic_history=int(sys.argv[9]) if len(sys.argv)>9 else 1
if diagnostic_history not in (0,1):
    raise RuntimeError('Invalid worker diagnostics mode')
if (uid<=0 or gid<=0 or os.getresuid()!=(uid,uid,uid) or
        os.getresgid()!=(gid,gid,gid) or set(os.getgroups())-{gid}):
    raise RuntimeError("Worker identity mismatch")
def ceiling(kind,maximum):
    soft,hard=resource.getrlimit(kind)
    limit=min([maximum]+[v for v in (soft,hard) if v!=resource.RLIM_INFINITY])
    resource.setrlimit(kind,(limit,limit))
for kind,limit in ((resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0),
                   (resource.RLIMIT_AS,512*1024*1024),(resource.RLIMIT_NOFILE,64),
                   (resource.RLIMIT_CPU,5+(count+59)//60)):
    ceiling(kind,limit)
if fd<3:
    raise RuntimeError("Invalid worker IPC descriptor")
s=socket.socket(fileno=fd)
if s.family!=socket.AF_UNIX or s.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_STREAM:
    raise RuntimeError("Invalid worker IPC socket")
s.getpeername()  # Require a connected socket before entering capability mode.
s.settimeout(5)
# Enter capability mode before evaluating the pinned controller/channel
# source, not merely before their first IPC request. All of their imports
# are preloaded above. No request can be processed outside the sandbox.
if capsicum:
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    mode=ctypes.c_uint()
    if libc.cap_enter()!=0 or libc.cap_getmode(ctypes.byref(mode))!=0 or mode.value!=1:
        raise RuntimeError("Capsicum required")
def exact(n,deadline):
    data=bytearray()
    while len(data)<n:
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise TimeoutError("Worker frame deadline")
        s.settimeout(remaining)
        chunk=s.recv(n-len(data))
        if not chunk: raise EOFError("Worker disconnected")
        data.extend(chunk)
    return bytes(data)
def send(row):
    data=json.dumps(row,separators=(",",":"),allow_nan=False).encode("ascii")
    if not 1<=len(data)<=512: raise ValueError("Invalid frame")
    s.settimeout(5.)
    s.sendall(struct.pack("!H",len(data))+data)
'''

LOOP=r'''
def receive():
    deadline=time.monotonic()+5.
    size,=struct.unpack("!H",exact(2,deadline))
    if not 1<=size<=512: raise ValueError("Invalid frame")
    return decode(exact(size,deadline))
ctl=Controller(tuple(v/1000 for v in floors),tuple(v/1000 for v in caps),*thresholds,
               diagnostic_history=bool(diagnostic_history))
ctl.learned_hint=[v/1000 if v is not None else None for v in learned]
ctl.blocked_until=[holds[0]]*2
ctl.down_until=[holds[1]]*2
engine=Engine(ctl,rates,floors,caps,holds=holds)
send({"schema":1,"ready":True,"capsicum":bool(capsicum)})
for seq in range(1,count+1):
    send(engine.step(receive()))
    if engine.pending is not None:
        send(engine.acknowledge(receive()))
s.close()
'''


def settings(rates,floors,caps,thresholds=DEFAULT_THRESHOLDS):
    if (not all(channel.pair(v) for v in (rates,floors,caps)) or
            not all(lo<=v<=hi for lo,v,hi in zip(floors,rates,caps)) or
            type(thresholds) not in (list,tuple) or len(thresholds)!=3 or
            not all(channel.number(v,1,1000) for v in thresholds) or
            not thresholds[0]<thresholds[1]<thresholds[2]):
        raise ValueError('Invalid trusted worker settings')
    return [list(rates),list(floors),list(caps),list(thresholds)]


def child_source():
    if PINNED_CONTROLLER is not None:
        return '\n'.join((BOOT,*PINNED_CONTROLLER,LOOP))
    # Parent loads only fixed source files, never a worker-provided path.
    # Checkout ancestors must be trusted; installed immutable source pinning
    # is a separate deployment requirement.
    return '\n'.join((BOOT,read_fixed(ROOT/'sqm_controller.py',256*1024).decode('utf-8'),
        read_fixed(ROOT/'contrib/experimental/controller_channel.py',64*1024).decode('utf-8'),LOOP))


def validate_holds(holds):
    if (type(holds) not in (tuple,list) or len(holds)!=2 or
            not all(channel.number(v,0,10**9) for v in holds) or holds[0]<holds[1]):
        raise ValueError('Invalid trusted rotation cooldown')
    return list(holds)


def validate_learned(learned,floors,caps):
    if (type(learned) not in (tuple,list) or len(learned)!=2 or any(
            v is not None and not channel.integer(v,lo,hi)
            for v,lo,hi in zip(learned,floors,caps))):
        raise ValueError('Invalid advisory learned rates')
    return list(learned)


# Set only by the installed, manifest-verified entry point of a staged Beta.
PINNED_RUST = None
RUST_BOOT = r"""
import os, resource, socket, struct, sys
uid, gid, count, exe = map(int, sys.argv[1:5])
if (uid <= 0 or gid <= 0 or os.getresuid() != (uid,)*3 or
        os.getresgid() != (gid,)*3 or set(os.getgroups())-{gid} or
        not 1 <= count <= 3600 or exe < 3):
    raise RuntimeError("Invalid Rust worker identity or budget")
for kind, maximum in ((resource.RLIMIT_CORE,0), (resource.RLIMIT_FSIZE,0),
                     (resource.RLIMIT_AS,512*1024*1024), (resource.RLIMIT_NOFILE,64),
                     (resource.RLIMIT_CPU,5+(count+59)//60)):
    limit=min([maximum]+[n for n in resource.getrlimit(kind) if n!=resource.RLIM_INFINITY])
    resource.setrlimit(kind,(limit,limit))
sock = socket.socket(fileno=0)
if sock.family != socket.AF_UNIX or sock.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_STREAM:
    raise RuntimeError("Invalid worker socket")
sock.getpeername()
for option in (socket.SO_SNDTIMEO,socket.SO_RCVTIMEO):
    sock.setsockopt(socket.SOL_SOCKET,option,struct.pack('@ll',5,0))
sock.detach()
os.set_inheritable(exe, False)
os.execve(exe, ['asqm-worker','--capsicum',str(count),sys.argv[5]], {})
"""


def rust_start(child,uid,gid,count,config,holds,learned):
    """Execute the same regular file descriptor whose bytes were verified."""
    import hashlib
    import stat
    rates,floors,caps,thresholds=config
    payload=channel.encode(dict(schema=1,kind='reset',rates=rates,floors=floors,
        caps=caps,thresholds=thresholds,holds=validate_holds(holds),
        hints=validate_learned(learned,floors,caps),diagnostics=False))
    path,digest=PINNED_RUST
    if os.execve not in os.supports_fd:
        raise ValueError('Descriptor execution unavailable')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as binary:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_nlink!=1 or
                stat.S_IMODE(info.st_mode)!=0o755 or not 0<info.st_size<=2*1024*1024):
            raise ValueError('Unsafe Rust worker binary')
        data=binary.read(info.st_size+1)
        if (len(data)!=info.st_size or hashlib.sha256(data).hexdigest()!=digest or
                not os.path.samestat(info,path.lstat())):
            raise ValueError('Rust worker binary changed')
        return subprocess.Popen([sys.executable,'-I','-S','-B','-c',RUST_BOOT,
            str(uid),str(gid),str(count),str(fd),payload.decode('ascii')],
            user=uid,group=gid,extra_groups=[],umask=0o077,cwd='/',env={},
            start_new_session=True,close_fds=True,pass_fds=(fd,),stdin=child,stdout=child,stderr=subprocess.DEVNULL)


def start(child,uid,gid,count,capsicum,rates,floors,caps,thresholds=DEFAULT_THRESHOLDS,*,holds=(0.,0.),learned=(None,None),diagnostic_history=True):
    if (type(diagnostic_history) is not bool or os.geteuid()!=0 or not channel.integer(uid,1,2**32-2) or
            not channel.integer(gid,1,2**32-2) or
            not channel.integer(count,1,MAX_SAMPLES) or type(capsicum) is not bool or
            (platform.system()=='FreeBSD' and not capsicum) or
            (capsicum and platform.system()!='FreeBSD')):
        raise ValueError('Invalid trusted worker launch')
    config=settings(rates,floors,caps,thresholds)
    fd=child.fileno()
    if not channel.integer(fd,3,2**31-1):
        raise ValueError('Invalid trusted worker descriptor')
    if PINNED_RUST is not None:
        if not capsicum or diagnostic_history:
            raise ValueError('Isolated Rust worker mode required')
        return rust_start(child,uid,gid,count,config,holds,learned)
    return subprocess.Popen([sys.executable,'-I','-S','-c',child_source(),
        str(uid),str(gid),str(fd),str(count),str(int(capsicum)),
        json.dumps(config,separators=(',',':'),allow_nan=False),
        json.dumps(validate_holds(holds),separators=(',',':'),allow_nan=False),
        json.dumps(validate_learned(learned,floors,caps),separators=(',',':'),allow_nan=False),
        str(int(diagnostic_history))],
        user=uid,group=gid,extra_groups=[],umask=0o077,cwd='/',
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C'},close_fds=True,
        pass_fds=(fd,),stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def ready(parent,capsicum):
    # Only a small fixed-schema acknowledgement is valid before sampling.
    row=channel.decode(broker_ipc.read_frame(parent,max_size=96))
    if (type(capsicum) is not bool or type(row) is not dict or
            set(row)!={'schema','ready','capsicum'} or
            type(row['schema']) is not int or row['schema']!=1 or
            row['ready'] is not True or row['capsicum'] is not capsicum):
        raise ValueError('Sandbox not ready')


@contextmanager
def session(uid,gid,count,rates,floors,caps,thresholds=DEFAULT_THRESHOLDS,*,holds=(0.,0.),learned=(None,None)):
    """FreeBSD-only bounded worker lifecycle, no service account creation."""
    if platform.system()!='FreeBSD':
        raise ValueError('Native Capsicum required')
    try:
        parent,child=socket.socketpair()
    except OSError as exc:
        if exc.errno not in controller_client.RESOURCE_ERRNOS:
            raise
        raise WorkerLaunchUnavailable('worker_launch_resource') from exc
    with parent,child:
        try:
            proc=start(child,uid,gid,count,True,rates,floors,caps,thresholds,holds=holds,learned=learned,
                       diagnostic_history=False)
        except OSError as exc:
            if exc.errno not in controller_client.RESOURCE_ERRNOS:
                raise
            raise WorkerLaunchUnavailable('worker_launch_resource') from exc
        client=None
        active=False
        try:
            child.close()
            client=controller_client.Client(parent,rates,floors,caps)
            try:
                ready(parent,True)
            except TimeoutError as exc:
                raise WorkerLaunchUnavailable('worker_launch_timeout') from exc
            except EOFError as exc:
                if proc.poll()==-signal.SIGKILL:
                    raise WorkerLaunchUnavailable('worker_launch_sigkill') from exc
                raise
            def alive():
                if not active:
                    raise ValueError('Worker session retired')
                status=proc.poll()
                if status is not None:
                    raise WorkerExited(status)
                if client.closed:
                    raise ValueError('Worker no longer available')
            active=True
            alive()
            yield client,alive
        finally:
            active=False
            # Cleanup is mandatory even if IPC close or advisory logging
            # fails. Never allow a broken log sink to leave a child alive.
            exited=proc.poll()
            try:
                if client is not None:
                    client.close()
            finally:
                try:
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                finally:
                    proc.wait(timeout=3)
            if exited is not None and exited!=0:
                from datetime import datetime, timezone
                try:
                    print(json.dumps(dict(schema=1,event='isolated_worker_exit',
                        ts=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                        exit_status=exited)),flush=True)
                except OSError:
                    pass

"""Experimental native broker backend, not a service entry point.

Use the existing session recovery journal as the sole authority for native
writes. The trusted runtime must supply the independently configured Reader
and Policy, never worker-supplied objects. No listener or CLI is provided.
"""
from contextlib import contextmanager, ExitStack
import fcntl
import os
from pathlib import Path
import platform
import stat

import adaptive_sqm as sqm
import install_guard
from broker_evidence import snapshot_fields, fingerprint
from broker_policy import DIRECTIONS, Intent, Policy

STATE=Path('/var/db/adaptive_sqm')


class Backend:
    """Trusted coordinator; the native factory below owns its lock lease."""
    def __init__(self,policy,reader,path,guard,ops=sqm):
        if not isinstance(policy,Policy) or not policy.active or policy.closed:
            raise ValueError('Active trusted policy required')
        self.policy,self.reader,self.path=policy,reader,Path(path)
        self.guard,self.ops=guard,ops
        self.prepared=None
        self.last=None
        self.authorized=None

    def evidence(self):
        self.guard()
        self.last=self.reader.collect()
        return self.last

    def snapshot(self,rates):
        self.guard()
        live=self.ops.snapshot()
        signature,observed=snapshot_fields(live)
        if (observed!=rates or
                fingerprint([self.reader.source,signature])!=self.policy.identity):
            raise ValueError('Native snapshot changed')
        return live

    def journal(self,live):
        j=self.ops.read_recovery(self.path)
        if (j.get('suspended',False) or j['route']!=self.policy.route or
                j['identity']!=self.ops.normalized((live[0],live[2])) or
                j.get('binding_token','legacy')!=self.ops.BINDING_TOKEN or
                tuple(j.get('probe_targets',self.ops.DEFAULT_TARGETS))!=self.ops.TARGETS):
            raise ValueError('Native recovery ownership changed')
        return j

    def prepare(self,intent):
        p=self.policy
        if (self.prepared is not None or p.closed or p.pending!=intent or
                not isinstance(intent,Intent) or p.rates!=intent.previous):
            raise ValueError('No native write authorization')
        p.verify(self.last,intent.previous,p.clock())
        self.authorized=self.last
        live=self.snapshot(intent.previous)
        j=self.journal(live)
        before=list(live[1])
        if j['allowed']!=[before]:
            raise ValueError('Previous native write unresolved')
        i=DIRECTIONS.index(intent.direction)
        after=[v/1000 for v in intent.desired]
        pending=j.get('unconfirmed_increase')
        if pending is not None:
            # No worker-provided reason or gain claim can clear this marker.
            if pending!={'direction':i,'before':after,'after':before}:
                raise ValueError('Unconfirmed increase must be resolved')
        elif after[i]>before[i]:
            j['unconfirmed_increase']={'direction':i,'before':before,'after':after}
        j['allowed']=[before,after]
        self.ops.atomic_json(self.path,j)
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery prepare verification failed')
        self.prepared=(intent,j,pending is not None)

    def write(self,intent):
        p=self.policy
        if p.closed or p.pending!=intent or self.prepared is None or self.prepared[0]!=intent:
            raise ValueError('Native write not prepared')
        if self.ops.read_recovery(self.path)!=self.prepared[1]:
            raise ValueError('Native recovery receipt changed')
        # Fresh independently collected evidence after durable preparation,
        # plus original authorization age. The real write_rate rechecks the
        # full native snapshot immediately before its fixed IPFW command.
        evidence=self.evidence()
        live=self.snapshot(intent.previous)
        self.ops.checked_route(p.route)
        self.guard()
        p.verify(self.authorized,intent.previous,p.clock())
        p.verify(evidence,intent.previous,p.clock())
        i=DIRECTIONS.index(intent.direction)
        result=self.ops.write_rate(live,i,intent.desired[i]/1000)
        signature,observed=snapshot_fields(result)
        if (observed!=intent.desired or
                fingerprint([self.reader.source,signature])!=p.identity):
            raise ValueError('Native writer result mismatch')
        self.ops.checked_route(p.route)

    def complete(self,intent):
        p=self.policy
        if (self.prepared is None or self.prepared[0]!=intent or p.closed or
                p.pending is not None or p.rates!=intent.desired):
            raise ValueError('Native commit not verified')
        self.guard()
        p.verify(self.last,intent.desired,p.clock())
        _,j,rollback=self.prepared
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery receipt changed')
        j=dict(j,allowed=[[v/1000 for v in intent.desired]])
        if rollback:
            j.pop('unconfirmed_increase',None)
        self.ops.atomic_json(self.path,j)
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery commit verification failed')
        self.prepared=None
        self.authorized=None


@contextmanager
def lease(paths,opener=sqm.open_lock):
    """Hold the same inode locks as the existing lifecycle for this scope."""
    with ExitStack() as stack:
        locks=[]
        for path in paths:
            lock=stack.enter_context(opener(path))
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            locks.append(lock)
        def verify():
            if any(lock.closed or not os.path.samestat(os.fstat(lock.fileno()),path.lstat())
                   for path,lock in zip(paths,locks)):
                raise ValueError('Native broker lock lease lost')
        verify()
        yield verify


@contextmanager
def open_backend(policy,reader):
    """Acquire the existing service locks and create a fresh native journal.

    Intended only for a future trusted supervisor. No automatic restore,
    activation, resume, or replay; leave the normal recovery journal for
    guarded recovery. Requires explicit persistent UUID binding.
    """
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root backend required')
    install_guard.check()
    info=STATE.lstat()
    if info.st_uid!=0 or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('Unsafe native broker state')
    # Standalone test-session lifecycle; a future supervised worker must
    # inherit its supervisor's ownership rather than hold the installer
    # lock across normal service lifetime.
    paths=(STATE/'installer.lock',STATE/'management.lock',STATE/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with lease(paths) as verify_lease:
        def guard():
            verify_lease()
            sqm.require_no_reload(STATE)
            sqm.require_setup_finalized(STATE)
            for name in ('upgrade-pending.json','install-resume.json','broker-pending.json'):
                if os.path.lexists(STATE/name):
                    raise ValueError('Pending lifecycle transaction')
            if (sqm.BINDING is None or sqm.BINDING_PATH!=STATE/'binding.json' or
                    sqm.binding_token(sqm.load_binding(STATE/'binding.json'))!=sqm.BINDING_TOKEN):
                raise ValueError('Explicit native broker binding required')
        backend=Backend(policy,reader,STATE/'recovery.json',guard)
        try:
            install_guard.check()
            guard()
            if os.path.lexists(backend.path):
                raise ValueError('Existing recovery journal')
            evidence=backend.evidence()
            policy.verify(evidence,policy.rates,policy.clock())
            live=backend.snapshot(policy.rates)
            sqm.checked_route(policy.route)
            sqm.begin_journal(backend.path,policy.route,live)
            yield backend
        finally:
            policy.close()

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
import time

import adaptive_sqm as sqm
import install_guard
from broker_evidence import snapshot_fields, fingerprint, EvidenceFreshnessExpired
from broker_policy import DIRECTIONS, Intent, Policy, integer, observable_rate_kbit
from gain_guard import GainGuard

STATE=Path('/var/db/adaptive_sqm')



class ReloadBoundary(ValueError):
    """A root-owned vendor lock generation changed between trusted cycles."""


class FirewallEpoch:
    """Short shared lease on OPNsense's existing filter reload lock.

    Never create, truncate, replace or write the vendor file. A changed
    generation is a boundary, not proof of a successful filter reload.
    """
    def __init__(self,path=Path('/tmp/rules.debug'),*,uid=0,clock=time.monotonic,sleep=time.sleep):
        self.path=Path(path)
        self.uid,self.clock,self.sleep=uid,clock,sleep
        self.inode=None

    def generation(self,fd):
        st=os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=self.uid or st.st_gid!=0 and self.uid==0 or
                stat.S_IMODE(st.st_mode)!=0o600 or st.st_nlink!=1 or
                not os.path.samestat(st,self.path.lstat())):
            raise ValueError('Unsafe vendor reload lock')
        inode=(st.st_dev,st.st_ino)
        if self.inode is None:
            self.inode=inode
        elif self.inode!=inode:
            raise ValueError('Vendor reload lock replaced')
        return inode+(st.st_size,st.st_mtime_ns,st.st_ctime_ns)

    @contextmanager
    def hold(self,expected=None,*,stopping=lambda:False):
        parent=self.path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=self.uid or
                (parent.st_mode&0o022 and not parent.st_mode&stat.S_ISVTX)):
            raise ValueError('Unsafe vendor lock directory')
        fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
        try:
            self.generation(fd)
            end=self.clock()+8.
            while True:
                if stopping():
                    raise ValueError('Stop requested before vendor lease')
                try:
                    fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if self.clock()>=end:
                        raise ValueError('Vendor reload lock busy')
                    self.sleep(.1)
            stamp=self.generation(fd)
            if expected is not None and stamp!=expected:
                raise ReloadBoundary('Vendor generation changed')
            yield stamp
            current=self.generation(fd)
            # OPNsense FileObject opens rules.debug and applies chmod(0600)
            # before acquiring LOCK_EX. That metadata-only operation can
            # advance ctime while our shared lease still excludes rule writes.
            # All path, inode, owner, mode and link checks above remain strict;
            # size/mtime drift is still fatal. Keep ctime in the returned stamp
            # so the next acquisition independently reconciles any drift.
            if current[:4]!=stamp[:4]:
                raise ValueError('Vendor generation changed under shared lock')
        finally:
            os.close(fd)


class OperatingResumeDeferred(ValueError):
    """The first resume proof expired before any journal prepare or write."""


class Backend:
    """Trusted coordinator; the native factory below owns its lock lease."""
    def __init__(self,policy,reader,path,guard,ops=sqm,*,high=30.):
        if not isinstance(policy,Policy) or not policy.active or policy.closed:
            raise ValueError('Active trusted policy required')
        self.policy,self.reader,self.path=policy,reader,Path(path)
        self.guard,self.ops=guard,ops
        self.prepared=None
        self.last=None
        self.authorized=None
        self.gain=GainGuard(policy,high)
        self.dispatch_check=None
        self.prepare_attempted=False
        self.dispatch_attempted=False
        self.before_prepare=None

    def observe_gain(self,evidence,traffic,raw,delay,ready,quality):
        """Trusted local collector only; not an IPC operation."""
        try:
            self.guard()
            if self.prepared is not None:
                raise ValueError('Write still pending')
            self.gain.observe(evidence,traffic,raw,delay,ready,quality)
        except BaseException:
            self.policy.close()
            raise

    def confirm_gain(self,*,defer_freshness=False):
        """Clear the marker only after independent, current native evidence."""
        p=self.policy
        mutation_attempted=False
        try:
            if p.closed or p.pending is not None or self.prepared is not None or self.gain.probe is None:
                raise ValueError('No verified gain probe')
            intent=self.gain.probe[0]
            if not self.gain.confirmed(intent):
                return False
            evidence=self.evidence()
            edges=getattr(self.reader,'commit_edges',None)
            paired=edges is not None and getattr(edges.collector,'dispatch_pair',False) is True and edges.warm()
            live=self.snapshot(intent.desired,supplemental=paired)
            j=self.journal(live)
            i=DIRECTIONS.index(intent.direction)
            marker=dict(direction=i,before=[v/1000 for v in intent.previous],
                        after=[v/1000 for v in intent.desired])
            if j['allowed']!=[marker['after']] or j.get('unconfirmed_increase')!=marker:
                raise ValueError('Gain recovery marker changed')
            self.ops.checked_route(p.route)
            self.guard()
            p.verify(evidence,intent.desired,p.clock())
            if not self.gain.confirmed(intent):
                return False
            if self.ops.read_recovery(self.path)!=j:
                raise ValueError('Gain recovery journal changed')
            j.pop('unconfirmed_increase')
            mutation_attempted=True
            self.ops.atomic_json(self.path,j)
            if self.ops.read_recovery(self.path)!=j:
                raise ValueError('Gain confirmation not durable')
            self.gain.reset()
            return True
        except EvidenceFreshnessExpired:
            if not defer_freshness or mutation_attempted:
                p.close()
            raise
        except BaseException:
            p.close()
            raise

    def evidence(self):
        self.guard()
        edges=getattr(self.reader,'commit_edges',None)
        if edges is not None:
            edges.expected_rates=self.policy.rates
        try:
            self.last=self.reader.collect()
        except sqm.WANInterrupted as exc:
            # One fresh proof after a returned rollback only. Never retry
            # dispatch, a speculative gain, or evidence before the write.
            if (exc.reason!='probe_quorum_lost' or not self.dispatch_attempted or
                    self.prepared is None or self.prepared[2] is not True or
                    self.policy.closed or self.policy.pending!=self.prepared[0]):
                raise
            intent,receipt,_,_=self.prepared
            if edges is not None:
                edges.cancelled=True
                edges.local=edges.live=edges.observation=edges.prepared_anchor=None
            self.guard()
            if self.ops.read_recovery(self.path)!=receipt:
                raise ValueError('Rollback recovery receipt changed')
            self.snapshot(intent.desired)
            self.ops.checked_route(self.policy.route)
            self.guard()
            # Independent strict reader, including both route and shaper
            # boundaries. A second loss leaves the original receipt intact.
            from broker_evidence import Reader
            strict=Reader(self.reader.sources,self.reader.snapshot,self.reader.route,self.ops.verify_online,clock=self.reader.clock)
            if strict.source!=self.reader.source:
                raise ValueError('Rollback recovery source changed')
            self.last=strict.collect()
            self.guard()
            if self.ops.read_recovery(self.path)!=receipt:
                raise ValueError('Rollback recovery receipt changed')
        return self.last

    def snapshot(self,rates,*,supplemental=False):
        self.guard()
        edges=getattr(self.reader,'commit_edges',None) if supplemental and self.ops is sqm else None
        live=edges.supplemental() if edges is not None else None
        if live is None:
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

    def resume_operating(self,initial,target,*,stopping):
        """One startup-only, broker-local transition using a validated checkpoint.

        The caller has reaped the worker and holds the exact vendor/writer
        leases. Every direction is its own durable before/after transaction;
        an uncertain mutation is terminal and is never replayed. The original
        configured recovery anchor is NOT replaced by the checkpoint.
        """
        p=self.policy
        if (p.closed or not p.active or p.sequence!=0 or p.rates!=initial or
                p.pending is not None or self.prepared is not None or
                self.gain.probe is not None or self.dispatch_check is not None or
                type(target) is not tuple or len(target)!=2 or target==initial or
                not all(integer(v,lo,hi) and observable_rate_kbit(v)
                        for v,lo,hi in zip(target,p.floors,p.caps))):
            raise ValueError('Operating resume outside fresh settled epoch')
        mutation_started=False
        try:
            for i,rate in enumerate(target):
                if stopping():
                    break
                before=p.rates
                if before[i]==rate:
                    continue
                desired=list(before)
                desired[i]=rate
                desired=tuple(desired)
                evidence=self.evidence()
                live=self.snapshot(before)
                j=self.journal(live)
                old=list(live[1])
                new=[v/1000 for v in desired]
                if (j['initial']!=[v/1000 for v in initial] or
                        j['allowed']!=[old] or 'unconfirmed_increase' in j):
                    raise ValueError('Operating resume receipt mismatch')
                self.ops.checked_route(p.route)
                self.guard()
                p.verify(evidence,before,p.clock())
                if self.ops.read_recovery(self.path)!=j:
                    raise ValueError('Operating resume receipt changed')
                j=dict(j,allowed=[old,new])
                # Set before the durable prepare attempt, not after it. An
                # exception from this point on is never a deferral.
                mutation_started=True
                self.ops.atomic_json(self.path,j)
                if self.ops.read_recovery(self.path)!=j:
                    raise ValueError('Operating resume receipt not durable')
                evidence=self.evidence()
                live=self.snapshot(before)
                self.ops.checked_route(p.route)
                self.guard()
                p.verify(evidence,before,p.clock())
                if self.ops.read_recovery(self.path)!=j:
                    raise ValueError('Operating resume receipt changed')
                result=self.ops.write_rate(live,i,rate/1000)
                signature,observed=snapshot_fields(result)
                if (observed!=desired or
                        fingerprint([self.reader.source,signature])!=p.identity):
                    raise ValueError('Operating resume result mismatch')
                evidence=self.evidence()
                live=self.snapshot(desired)
                if self.journal(live)!=j:
                    raise ValueError('Operating resume receipt changed')
                self.ops.checked_route(p.route)
                self.guard()
                p.verify(evidence,desired,p.clock())
                j=dict(j,allowed=[new])
                self.ops.atomic_json(self.path,j)
                if self.ops.read_recovery(self.path)!=j:
                    raise ValueError('Operating resume settlement not durable')
                p.rates=desired
                p.last_write=p.clock()
            self.gain.reset()
            return p.rates
        except EvidenceFreshnessExpired as exc:
            if not mutation_started and p.rates==initial and not p.closed:
                raise OperatingResumeDeferred('Operating resume evidence expired before prepare') from exc
            p.close()
            raise
        except BaseException:
            p.close()
            raise

    def prepare(self,intent):
        p=self.policy
        if (self.prepared is not None or p.closed or p.pending!=intent or
                not isinstance(intent,Intent) or p.rates!=intent.previous):
            raise ValueError('No native write authorization')
        p.verify(self.last,intent.previous,p.clock())
        self.authorized=self.last
        live=self.snapshot(intent.previous,supplemental=True)
        j=self.journal(live)
        before=list(live[1])
        if j['allowed']!=[before]:
            raise ValueError('Previous native write unresolved')
        i=DIRECTIONS.index(intent.direction)
        after=[v/1000 for v in intent.desired]
        pending=j.get('unconfirmed_increase')
        baseline=None
        if pending is not None:
            # No worker-provided reason or gain claim can clear this marker.
            if pending!={'direction':i,'before':after,'after':before}:
                raise ValueError('Unconfirmed increase must be resolved')
        elif after[i]>before[i]:
            baseline=self.gain.baseline(intent)
            j['unconfirmed_increase']={'direction':i,'before':before,'after':after}
        # Pin the complete prior receipt, including any pending gain marker.
        # Mark the attempt before entering storage code; a failed write is
        # never interpreted as an unprepared transaction.
        self.before_prepare=dict(j,allowed=[before])
        if pending is None:
            self.before_prepare.pop('unconfirmed_increase',None)
        j['allowed']=[before,after]
        self.prepare_attempted=True
        self.ops.atomic_json(self.path,j)
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery prepare verification failed')
        self.prepared=(intent,j,pending is not None,baseline)

    def write(self,intent):
        p=self.policy
        if p.closed or p.pending!=intent or self.prepared is None or self.prepared[0]!=intent:
            raise ValueError('Native write not prepared')
        if self.ops.read_recovery(self.path)!=self.prepared[1]:
            raise ValueError('Native recovery receipt changed')
        # Fresh independently collected evidence after durable preparation,
        # plus original authorization age. The real write_rate rechecks the
        # full native snapshot immediately before its fixed IPFW command.
        edges=getattr(self.reader,'commit_edges',None) if self.ops is sqm else None
        if edges is not None:
            edges.dispatching=True
        try:
            evidence=self.evidence()
            live=self.snapshot(intent.previous,supplemental=True)
            # A full CLI triplet closed evidence. Read all paths again,
            # including address and index, after the supplemental check.
            if edges is not None and edges.paired_dispatch():
                edges.check_paths(p.route)
            else:
                self.ops.checked_route(p.route)
        finally:
            if edges is not None:
                edges.dispatching=False
                edges.opening=None
        self.guard()
        p.verify(self.authorized,intent.previous,p.clock())
        p.verify(evidence,intent.previous,p.clock())
        if self.dispatch_check is not None:
            self.dispatch_check()
        i=DIRECTIONS.index(intent.direction)
        edges=getattr(self.reader,'commit_edges',None)
        if edges is not None:
            edges.prepared_anchor=None
        self.dispatch_attempted=True
        result=self.ops.write_rate(live,i,intent.desired[i]/1000)
        signature,observed=snapshot_fields(result)
        if (observed!=intent.desired or
                fingerprint([self.reader.source,signature])!=p.identity):
            raise ValueError('Native writer result mismatch')
        if not (self.ops is sqm and edges is not None and edges.returned_route(result,p.route)):
            self.ops.checked_route(p.route)

    def fresh_receipt(self,rates,receipt):
        """Bounded independent proof; no writes, no stale evidence reuse."""
        p=self.policy
        for attempt in range(3):
            try:
                evidence=self.evidence()
                live=self.snapshot(rates)
                if self.journal(live)!=receipt:
                    raise ValueError('Native recovery receipt changed')
                self.ops.checked_route(p.route)
                self.guard()
                if self.ops.read_recovery(self.path)!=receipt:
                    raise ValueError('Native recovery receipt changed')
                p.verify(evidence,rates,p.clock())
                return
            except EvidenceFreshnessExpired:
                if attempt==2:
                    raise

    def cancel_expired(self,intent):
        """Cancel only an undispatched transaction with exact live ownership.

        The sequence of an accepted request remains consumed. No old
        authorization or controller proposal may be reused.
        """
        p=self.policy
        if (p.closed or self.dispatch_attempted or p.pending!=intent or
                (intent is not None and intent.previous!=p.rates) or
                (self.prepare_attempted and self.prepared is None)):
            raise ValueError('Expired transaction dispatch unresolved')
        edges=getattr(self.reader,'commit_edges',None)
        if edges is not None:
            edges.cancelled=True
        live=self.snapshot(p.rates)
        receipt=self.journal(live)
        if self.prepared is not None:
            if (self.prepared[0]!=intent or receipt!=self.prepared[1] or
                    self.before_prepare is None):
                raise ValueError('Expired transaction receipt changed')
            settled=self.before_prepare
        else:
            settled=receipt
        expected_marker=None
        if self.gain.probe is not None:
            original=self.gain.probe[0]
            expected_marker=dict(direction=DIRECTIONS.index(original.direction),
                before=[v/1000 for v in original.previous],
                after=[v/1000 for v in original.desired])
            if original.desired!=p.rates:
                raise ValueError('Expired transaction gain changed')
        if (settled['allowed']!=[list(live[1])] or
                settled.get('unconfirmed_increase')!=expected_marker):
            raise ValueError('Expired transaction settlement mismatch')
        self.fresh_receipt(p.rates,receipt)
        if self.prepared is not None:
            self.ops.atomic_json(self.path,settled)
            if self.ops.read_recovery(self.path)!=settled:
                raise ValueError('Expired transaction cancellation not durable')
        p.pending=None
        self.prepared=self.authorized=self.before_prepare=None
        self.prepare_attempted=self.dispatch_attempted=False

    def complete(self,intent,*,refresh_freshness=False):
        p=self.policy
        if (self.prepared is None or self.prepared[0]!=intent or p.closed or
                p.pending is not None or p.rates!=intent.desired):
            raise ValueError('Native commit not verified')
        self.guard()
        _,j,rollback,baseline=self.prepared
        try:
            p.verify(self.last,intent.desired,p.clock())
        except EvidenceFreshnessExpired:
            if not refresh_freshness or not self.dispatch_attempted:
                raise
            self.fresh_receipt(intent.desired,j)
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery receipt changed')
        j=dict(j,allowed=[[v/1000 for v in intent.desired]])
        if rollback:
            j.pop('unconfirmed_increase',None)
        self.ops.atomic_json(self.path,j)
        if self.ops.read_recovery(self.path)!=j:
            raise ValueError('Native recovery commit verification failed')
        self.prepared=None
        self.authorized=self.before_prepare=None
        self.prepare_attempted=self.dispatch_attempted=False
        if baseline is not None:
            self.gain.begin(intent,baseline)
        else:
            self.gain.reset()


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


def inherited_supervisor(fd,parent_pid,path):
    """Verify a trusted parent's inherited flock; never acquire a new lease
    on behalf of an unrelated process. Caller retains fd for the whole session.
    """
    if (type(fd) is not int or fd<3 or type(parent_pid) is not int or
            parent_pid<=1 or os.getppid()!=parent_pid):
        raise ValueError('Supervisor parent unavailable')
    path=Path(path)
    def verify():
        if os.getppid()!=parent_pid:
            raise ValueError('Supervisor parent lost')
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or
                info.st_mode&0o022 or info.st_nlink!=1 or
                not os.path.samestat(info,path.lstat())):
            raise ValueError('Inherited supervisor lock changed')
        # An independent open must be excluded, and the inherited open
        # description must itself own the flock.
        with sqm.open_lock(path) as contender:
            try:
                fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise ValueError('Supervisor lock not held')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if os.getppid()!=parent_pid:
            raise ValueError('Supervisor parent lost')
    verify()
    os.set_inheritable(fd,False)
    return verify


def native_preflight():
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root backend required')
    install_guard.check()
    info=STATE.lstat()
    if info.st_uid!=0 or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('Unsafe native broker state')


def lifecycle_guard(*,expected_reload=None):
    sqm.require_no_reload(STATE,expected=expected_reload)
    sqm.require_setup_finalized(STATE)
    for name in ('upgrade-pending.json','install-resume.json','broker-pending.json'):
        if os.path.lexists(STATE/name):
            raise ValueError('Pending lifecycle transaction')
    if (sqm.BINDING is None or sqm.BINDING_PATH!=STATE/'binding.json' or
            sqm.binding_token(sqm.load_binding(STATE/'binding.json'))!=sqm.BINDING_TOKEN):
        raise ValueError('Explicit native broker binding required')


@contextmanager
def begin_backend(policy,reader,high,verify_lease,*,boot_epoch=None,before_journal=None):
    def guard():
        verify_lease()
        lifecycle_guard()
    backend=Backend(policy,reader,STATE/'recovery.json',guard,high=high)
    try:
        install_guard.check()
        guard()
        if os.path.lexists(backend.path):
            raise ValueError('Existing recovery journal')
        evidence=backend.evidence()
        policy.verify(evidence,policy.rates,policy.clock())
        live=backend.snapshot(policy.rates)
        sqm.checked_route(policy.route)
        guard()
        if before_journal is not None:
            # Explicit prepared-source trials may have been cancelled
            # while the final independent evidence was collected.
            before_journal()
            if os.path.lexists(backend.path):
                raise ValueError('Recovery journal appeared during preparation')
        if boot_epoch is None:
            sqm.begin_journal(backend.path,policy.route,live)
        else:
            if boot_epoch.get('source')!=reader.source:
                raise ValueError('Invalid boot epoch provenance')
            sqm.begin_journal(backend.path,policy.route,live,boot_epoch=boot_epoch)
        yield backend
    finally:
        policy.close()


@contextmanager
def open_backend(policy,reader,*,high):
    """Standalone test-session lease; not a long-running service."""
    native_preflight()
    paths=(STATE/'installer.lock',STATE/'management.lock',STATE/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with lease(paths) as verify_lease:
        with begin_backend(policy,reader,high,verify_lease) as backend:
            yield backend


@contextmanager
def supervised_lease(supervisor_fd,parent_pid,identity_check):
    """Keep writer and inherited supervisor leases across trusted epochs."""
    native_preflight()
    supervisor=inherited_supervisor(supervisor_fd,parent_pid,STATE/'supervisor.lock')
    with lease((Path(sqm.WRITER_LOCK),)) as writer:
        def verify():
            supervisor()
            writer()
            identity_check()
        verify()
        yield verify


@contextmanager
def supervised_backend(policy,reader,*,high,supervisor_fd,parent_pid,identity_check):
    """Single-epoch compatibility factory."""
    with supervised_lease(supervisor_fd,parent_pid,identity_check) as verify:
        with begin_backend(policy,reader,high,verify) as backend:
            yield backend

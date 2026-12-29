#!/usr/bin/env python3
"""Independent watchdog; retry only explicitly classified WAN interruptions."""
import argparse
import fcntl
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
import adaptive_sqm as sqm
from adaptive_sqm import private_dir, emit


ISOLATED_STOP_GRACE=30
ISOLATED_FAULT_GRACE=20


class AvailabilityWriter:
    """Batch only consecutive observed quorum minutes in this supervisor."""
    def __init__(self,state,scope):
        self.state,self.scope=state,scope
        self.last=None
        self.pending=[]
        self.clean_batches=0

    @staticmethod
    def batch_size(clean):
        # Only the sampled availability history can wait for 20 quorum
        # minutes, after four complete 15-minute batches. Other states
        # still force a boundary and are recorded immediately.
        if clean>=13:
            return sqm.AVAILABILITY_BATCH
        return 15 if clean>=9 else 10 if clean>=6 else 8 if clean>=3 else 5

    def flush(self):
        if self.pending:
            batch,self.pending=self.pending,[]
            self.last=None
            # A failed write, short flush or ignored clock reversal cannot
            # earn the longer batch. Never synthesize missing observations.
            prior=self.clean_batches
            self.clean_batches=0
            if sqm.availability_record(self.state,self.scope,batch[-1]*60,'Q',prior=tuple(batch[:-1])):
                self.last=batch[-1]
                if len(batch)==self.batch_size(prior):
                    self.clean_batches=min(13,prior+1)

    def boundary(self):
        try:
            self.flush()
        finally:
            self.clean_batches=0
            self.last=None

    def record(self,now,code):
        minute=int(now//60)
        if code=='Q' and self.last==minute-1:
            self.pending.append(minute)
            self.last=minute
            if len(self.pending)==self.batch_size(self.clean_batches):
                self.flush()
            return
        self.boundary()
        if sqm.availability_record(self.state,self.scope,now,code) and code=='Q':
            self.last=minute


class StatusPublisher:
    """Atomic liveness refreshes; durable identity/phase transitions and checkpoints.

    Status is not the transaction journal. Keep the existing fresh publication
    cadence and never change recovery, heartbeat or binding durability here.
    """
    PERIOD=300.
    VOLATILE=frozenset(('supervisor_io','updated_at','reconnect_wait','heartbeat_age_seconds'))

    def __init__(self,state,*,clock=time.monotonic):
        self.state=private_dir(state)
        self.clock=clock
        self.signature=None
        self.last_durable=-float('inf')

    def publish(self,row):
        signature=sqm.json.dumps({k:v for k,v in row.items() if k not in self.VOLATILE},
                                 sort_keys=True,separators=(',',':'),allow_nan=False)
        now=self.clock()
        durable=(row.get('phase') not in ('running','waiting_wan') or
                 signature!=self.signature or now-self.last_durable>=self.PERIOD)
        private_dir(self.state)
        path=self.state/'status.json'
        if durable:
            sqm.atomic_json(path,row)
            self.last_durable=now
        else:
            # Narrow supervisor-only refresh of an unchanged status identity.
            # The generic ephemeral publisher still excludes status.json.
            sqm._atomic_json(path,row,durable=False)
        self.signature=signature


def child_environment(supervisor_pid=None, heartbeat=None):
    """Never pass arbitrary inherited environment to privileged children."""
    env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin:/usr/local/bin','LC_ALL':'C'}
    if supervisor_pid is not None and heartbeat is not None:
        env.update(ADAPTIVE_SQM_SUPERVISED=str(supervisor_pid),
                   ADAPTIVE_SQM_HEARTBEAT=str(heartbeat))
    return env



def isolated_child_spec(args,binding,count,lock):
    """Explicit experimental supervisor handoff; legacy remains the default.

    Pass effective parsed settings and only the already-held supervisor fd.
    The reserved child validates the exact schema, identity and native lease.
    """
    if (not args.active or args.duration!=0 or
            Path(args.state_dir)!=Path('/var/db/adaptive_sqm') or
            not isinstance(binding,str) or not sqm.re.fullmatch(r'[0-9a-f]{64}',binding) or
            (count is not None and (type(count) is not int or not 1<=count<=86400))):
        raise ValueError('Isolated launch requires active service and explicit UUID binding')
    fd=lock.fileno()
    if fd<3:
        raise ValueError('Invalid supervisor lock descriptor')
    cfg=dict(schema=1,interface=args.resolved_interface,binding=binding,
        targets=list(args.probe_targets),floor_specs=[args.min_down,args.min_up],
        caps=[args.max_down,args.max_up],
        thresholds=list(sqm.profile_thresholds(args.profile,args.increase_rtt,
            args.decrease_rtt,args.severe_rtt)),count=count)
    data=sqm.json.dumps(cfg,separators=(',',':'),allow_nan=False)
    if len(data)>2048 or not data.isascii():
        raise ValueError('Invalid isolated launch configuration')
    entry=Path('/usr/local/opnsense/scripts/adaptive_sqm/contrib/experimental/supervised_entry.py')
    cmd=[sys.executable,'-I','-S','-B','-u',str(entry),str(fd),str(os.getpid()),data]
    return cmd,dict(pass_fds=(fd,),close_fds=True,cwd='/',env=child_environment(),
                    stdin=subprocess.DEVNULL)


def spawn_isolated_child(args,binding,count,lock,session):
    """Reserved launch helper; no fallback if the installed bundle is absent."""
    import stat
    if os.geteuid()!=0:
        raise ValueError('Isolated broker launch requires root')
    if type(session) is not str or not sqm.re.fullmatch(r'[0-9a-f]{64}',session):
        raise ValueError('Invalid isolated session identity')
    cmd,kwargs=isolated_child_spec(args,binding,count,lock)
    kwargs['env'].update(ADAPTIVE_SQM_ISOLATED_SESSION=session,
                        ADAPTIVE_SQM_ISOLATED_PROFILE=args.profile)
    entry=Path(cmd[5])
    for path in reversed(entry.parents):
        st=path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise ValueError('Unsafe isolated broker path')
    st=entry.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022 or st.st_nlink!=1:
        raise ValueError('Unsafe isolated broker entry')
    return subprocess.Popen(cmd,**kwargs)



def isolated_heartbeat(state,session,pid,seen=None):
    """Only count a private heartbeat from the selected broker session."""
    try:
        path=Path(state)/'heartbeat'
        before=path.lstat()
        # Metadata can reject old progress, never establish new progress.
        if seen is not None and before.st_mtime_ns<=seen:
            return None
        row=sqm.bounded_private_json(path,4096)
        if (type(row) is not dict or set(row)!={'schema','session','broker_pid'} or
                type(row['schema']) is not int or row['schema']!=1 or
                row['session']!=session or type(row['broker_pid']) is not int or
                row['broker_pid']!=pid):
            return None
        after=path.lstat()
        if (before.st_dev,before.st_ino,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_dev,after.st_ino,after.st_mtime_ns,after.st_ctime_ns):
            return None
        return after.st_mtime_ns
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        return None


def monitor_event(**fields):
    """Best-effort diagnostics; a broken log must not interrupt cleanup."""
    try:
        emit(**fields)
    except (OSError,ValueError):
        pass


def run_isolated_child(args,binding,count,lock,status,stopping,*,clock=time.monotonic,sleep=time.sleep,
                       allow_boot_review=False,stop_signal=lambda:None):
    """Explicit supervisor monitor, finite or continuous; no automatic fallback.

    Parent selects the exact child/session before it can start. No restart,
    fallback, journal deletion or recovery write from this monitor. Caller
    retains the supervisor lease and owns any subsequent guarded recovery.
    """
    import secrets
    if count is not None and (type(count) is not int or not 1<=count<=86400):
        raise ValueError('Invalid isolated monitor budget')
    if stopping():
        return 0
    state=Path(args.state_dir)
    journal=state/'recovery.json'
    if (journal.exists() or journal.is_symlink()) and not (allow_boot_review is True and count is None):
        raise ValueError('Unresolved journal before isolated launch')
    session=secrets.token_hex(32)
    child=spawn_isolated_child(args,binding,count,lock,session)
    fault=False
    requested_stop=False
    monitor_fault=None
    forced_kill=False
    received_signal=None
    seen=None
    started=last_progress=last_status=clock()
    next_heartbeat=stable_since=started
    def selected():
        status('running',worker_pid=child.pid,runtime='isolated',runtime_session=session)
    def terminate(grace=ISOLATED_FAULT_GRACE):
        nonlocal fault,forced_kill
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                fault=True
                forced_kill=True
    try:
        selected()
        while child.poll() is None:
            now=clock()
            # Poll stop/exit every 250 ms. Inspect the file once a second
            # while healthy, every turn near the unchanged watchdog deadline.
            stamp=None
            if now>=next_heartbeat or now-last_progress>=28:
                stamp=isolated_heartbeat(state,session,child.pid,seen)
                next_heartbeat=now+1
            if stamp is not None and (seen is None or stamp>seen):
                seen=stamp
                last_progress=now
            # Keep healthy status well inside the 30s freshness window.
            # Continue publishing every 10s when broker progress stalls.
            # After five healthy minutes allow 24s between ordinary
            # status writes. After fifteen healthy minutes leave 5s before
            # expiry instead of 6s. Only after 30 uninterrupted minutes
            # allow 26s (4s margin). No change to the
            # independent progress check, watchdog or terminal status.
            healthy=seen is not None and 0<=now-last_progress<16
            if not healthy:
                stable_since=now
            mature=healthy and count is None and now-stable_since>=120
            interval=20 if healthy else 10
            if mature:
                age=now-stable_since
                interval=26 if age>=1800 else 25 if age>=900 else 24 if age>=300 else 22
            if now-last_status>=interval:
                selected()
                last_status=now
            if stopping():
                requested_stop=True
                received_signal=stop_signal()
                if received_signal not in ('sigterm','sigint'):
                    received_signal=None
                monitor_event(event='supervisor_stop_requested',
                              reason=received_signal or 'stop_requested',
                              runtime_session=session,supervisor_pid=os.getpid())
                terminate(ISOLATED_STOP_GRACE)
                break
            if now-last_progress>30 or (count is not None and now-started>count*3+60):
                fault=True
                monitor_fault='watchdog_timeout' if now-last_progress>30 else 'finite_budget_timeout'
                terminate()
                break
            sleep(.25)
    finally:
        terminate()
    # A success exit cannot authorize disappearance of unresolved recovery.
    unresolved=journal.exists() or journal.is_symlink()
    fault=(fault or child.returncode!=0 or unresolved or
           (count is None and not requested_stop))
    phase='fault' if fault else 'stopped'
    reason=(monitor_fault or ('forced_kill' if forced_kill else None) or
            ('unresolved_recovery' if unresolved else None) or
            ('broker_exit_nonzero' if child.returncode!=0 else None) or
            ('unexpected_broker_exit' if count is None and not requested_stop else None) or
            (received_signal or 'stop_requested' if requested_stop else 'finite_completed'))
    terminal=dict(event='supervisor_finished',reason=reason,outcome=phase,
                  runtime_session=session,supervisor_pid=os.getpid(),
                  worker_status=child.returncode,stop_signal=received_signal,
                  requested_stop=requested_stop,fault=bool(fault))
    # Historical diagnostics only. This record never authorizes recovery,
    # startup or restart. Preserve it across subsequent service starts.
    from datetime import datetime, timezone
    try:
        sqm.atomic_json(state/'last-isolated-stop.json',
                        dict(terminal,schema=1,version=sqm.VERSION,
                             ts=datetime.now(timezone.utc).isoformat(timespec='seconds')))
    except (OSError,ValueError):
        monitor_event(event='supervisor_stop_record_error',reason='write_failed')
    status(phase,runtime='isolated',runtime_session=session,reason=reason)
    monitor_event(**terminal)
    return int(fault)


def validate_runtime(args):
    """Reject unsupported isolated settings before creating state or locks."""
    if args.runtime=='legacy':
        return
    import platform
    if (args.runtime!='isolated' or not args.active or args.duration!=0 or
            args.snapshot_interval!=1 or os.geteuid()!=0 or platform.system()!='FreeBSD' or
            Path(args.state_dir)!=Path('/var/db/adaptive_sqm') or
            Path(__file__).absolute()!=Path('/usr/local/opnsense/scripts/adaptive_sqm/supervise.py')):
        raise ValueError('Isolated runtime requires installed root active service, fixed state and one-second measurements')


def select_isolated(args,token,journal,*,allow_boot_review=False):
    """Check explicit selection without opening or modifying recovery state."""
    if args.runtime=='legacy':
        return False
    if (args.runtime!='isolated' or not isinstance(token,str) or
            not sqm.re.fullmatch(r'[0-9a-f]{64}',token) or
            ((journal.exists() or journal.is_symlink()) and allow_boot_review is not True)):
        raise ValueError('Isolated runtime requires verified UUID binding and clean recovery state')
    return True


def verified_setup_missing(requested):
    """Diagnostic only; no empty runtime alone can authorize creation."""
    if sqm.BINDING is not None:
        return False
    try:
        data=sqm.config_bytes()
        persistent=sqm.persistent_shaper(data)
        if any(persistent[k] for k in ('pipes','queues','rules')) or persistent['external_target_references']:
            return False
        live=sqm.collect_inventory(requested)
        return (live.get('state')=='setup_required' and live.get('empty_verified') is True
                and sqm.config_bytes()==data)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError):
        return False


def wait_for_shaper(args, stopping, progress=lambda: None):
    """Bounded read-only readiness check. Continuous service can retry it."""
    deadline = time.monotonic() + args.startup_timeout
    next_log = 0
    args.wait_reason='interface_discovery'
    while not stopping():
        progress()
        try:
            args.wait_reason='interface_discovery'
            # Pin the first verified WAN for this supervisor lifetime. On a
            # later outage, do not migrate a writer to a different WAN.
            iface = getattr(args, 'resolved_interface', None) or sqm.select_interface(args.interface)
            sqm.IFACE = iface
            args.wait_reason='shaper_readiness'
            initial = sqm.snapshot()
            args.wait_reason='route_readiness'
            sqm.route_identity()
            args.wait_reason='counter_readiness'
            sqm.parse_counters(sqm.run('/usr/bin/netstat', '-ibn', '-I', iface))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if isinstance(exc,sqm.RouteUnavailable): args.wait_reason=exc.reason
            now = time.monotonic()
            if now >= deadline:
                if args.wait_reason in ('interface_discovery','shaper_readiness') and verified_setup_missing(args.interface):
                    args.wait_reason='setup_required'
                    raise RuntimeError('Shaper/WAN readiness timeout: verified empty setup; configuration required') from exc
                raise RuntimeError('Shaper/WAN readiness timeout: ' + str(exc)) from exc
            if now >= next_log:
                emit(event='waiting_for_shaper', error=str(exc))
                next_log = now + 10
            time.sleep(min(2, max(0, deadline - now)))
        else:
            args.resolved_interface = iface
            emit(event='preflight_ready', interface=iface, ids=initial[0], limit_mbps=initial[1])
            return not stopping()
    return False


def wait_online(args, stopping, progress=lambda: None):
    """Two consecutive quorums on a stable route; never modify the shaper."""
    deadline = time.monotonic() + args.startup_timeout
    previous = None
    streak = 0
    args.wait_reason='probe_quorum_pending'
    with ThreadPoolExecutor(max_workers=3) as pool:
        while not stopping():
            progress()
            try:
                route = sqm.route_identity()
                replies = list(pool.map(sqm.ping, sqm.TARGETS))
                if sum(x is not None for x in replies)<2:
                    valid=False
                    args.wait_reason='probe_quorum_lost'
                else:
                    valid=sqm.route_identity()==route
                    args.wait_reason='probe_quorum_pending' if valid else 'route_changed'
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                route, valid = None, False
                args.wait_reason=getattr(exc,'reason','route_check_failed')
            streak = streak + 1 if valid and route == previous else int(valid)
            previous = route if valid else None
            if streak >= 2:
                return not stopping()
            if time.monotonic() >= deadline:
                raise RuntimeError('Internet probe quorum timeout')
            time.sleep(2)
    return False


def can_retry(code, fault, stopping, continuous, journal):
    return (continuous and not fault and not stopping and code == sqm.WAN_RETRY
            and (not (journal.exists() or journal.is_symlink()) or sqm.journal_suspended(journal)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--active', action='store_true', help='continuous writes; default observe')
    parser.add_argument('--runtime',choices=('legacy','isolated'),default='legacy',
                        help='explicit experimental isolated runtime; default legacy')
    parser.add_argument('--interface',default='auto')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm')
    parser.add_argument('--duration',type=int,default=0,help='observe seconds, or zero for continuous; active must be zero')
    parser.add_argument('--startup-timeout',type=int,default=120,help='seconds per WAN readiness attempt')
    parser.add_argument('--log-interval',type=int,default=10)
    sqm.add_profile_arguments(parser)
    sqm.add_measurement_arguments(parser)
    parser.add_argument('--min-down',type=sqm.parse_floor,default='auto')
    parser.add_argument('--min-up',type=sqm.parse_floor,default='auto')
    parser.add_argument('--max-down',type=float)
    parser.add_argument('--max-up',type=float)
    args=parser.parse_args()
    sqm.configure_targets(args.probe_targets)
    try:
        thresholds = sqm.profile_thresholds(args.profile, args.increase_rtt, args.decrease_rtt, args.severe_rtt)
    except ValueError as exc:
        parser.error(str(exc))
    if args.active and (os.geteuid()!=0 or args.duration!=0): parser.error('active requires root and duration zero')
    if not 1<=args.log_interval<=300: parser.error('log interval must be 1–300 seconds')
    if args.duration<0: parser.error('negative duration')
    if not 5<=args.startup_timeout<=600: parser.error('startup timeout must be 5–600 seconds')
    if not sqm.re.fullmatch(r'[A-Za-z0-9_]{1,15}',args.interface): parser.error('invalid interface name')
    try: validate_runtime(args)
    except ValueError as exc: parser.error(str(exc))
    state=private_dir(args.state_dir)
    with sqm.open_lock(state/'supervisor.lock') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pending=state/'upgrade-pending.json'
        if pending.exists() or pending.is_symlink():
            raise RuntimeError('Incomplete core upgrade; rerun installer')
        sqm.require_no_reload(state)
        token=sqm.configure_binding(state)
        if args.active:
            sqm.require_setup_finalized(state)
        heartbeat=state/'heartbeat'
        journal=state/'recovery.json'
        isolated=select_isolated(args,token,journal,allow_boot_review=True)
        script=Path(__file__).resolve().with_name('adaptive_sqm.py')
        common=[sys.executable,'-E','-s','-u',str(script),'--state-dir',str(state),'--binding-token',token,'--probe-targets',','.join(sqm.TARGETS),'--snapshot-interval',str(args.snapshot_interval)]
        cmd=common+['--log-interval',str(args.log_interval),'--persist','--duration',str(args.duration),'--min-down','auto' if args.min_down is None else str(args.min_down),'--min-up','auto' if args.min_up is None else str(args.min_up)]
        for flag,val in [('--max-down',args.max_down),('--max-up',args.max_up)]:
            if val is not None: cmd.extend([flag,str(val)])
        cmd.extend(['--profile',args.profile,'--increase-rtt',str(thresholds[0]),
                    '--decrease-rtt',str(thresholds[1]),'--severe-rtt',str(thresholds[2])])
        if args.active: cmd+=['--apply','--service']
        stopping=False
        received_stop_signal=None
        def stop(signum,_frame):
            nonlocal stopping,received_stop_signal
            if received_stop_signal is None:
                received_stop_signal={signal.SIGTERM:'sigterm',signal.SIGINT:'sigint'}.get(signum)
            stopping=True
        signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
        reconnects=sqm.QuorumEpisodes()
        last_wait_status=-float('inf')
        availability_minute=None
        scope=sqm.hashlib.sha256(sqm.json.dumps([args.interface,list(sqm.TARGETS),token]).encode()).hexdigest()
        availability=AvailabilityWriter(state,scope)
        status_writer=StatusPublisher(state)
        def status(phase, **fields):
            nonlocal availability_minute
            if isolated:
                fields.setdefault('runtime','isolated')
                usage=resource.getrusage(resource.RUSAGE_SELF)
                fields['supervisor_io']=[sum(sqm.WRITE_BYTES.values()),sqm.EMITTED_BYTES,
                                         usage.ru_inblock,usage.ru_oublock]
            if phase=='waiting_wan': fields['wait_reason']=getattr(args,'wait_reason','wan_unverified')
            status_writer.publish(dict(version=sqm.VERSION,mode='active' if args.active else 'observe',
                phase=phase,profile=args.profile,thresholds_ms=thresholds,probe_targets=sqm.TARGETS,snapshot_interval_seconds=args.snapshot_interval,
                binding_policy='uuid' if sqm.BINDING else 'legacy_names',
                requested_interface=args.interface,interface=getattr(args,'resolved_interface',None),
                severe_by_direction_ms=(thresholds[2]+10,thresholds[2]),
                supervisor_pid=os.getpid(),updated_at=time.time(),
                reconnect_wait=reconnects.summary(time.monotonic()),**fields))
            if phase!='running':
                try:
                    availability.boundary()
                except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
                    emit(event='availability_error',error=str(exc))
            if phase in ('running','waiting_wan'):
                now=time.time()
                minute=int(now//60)
                if minute!=availability_minute:
                    availability_minute=minute
                    try:
                        sample=sqm.load_metrics(state,now) if phase=='running' else None
                        code='W' if phase=='waiting_wan' else ('Q' if sample and sample.get('probe_quorum') is True else 'M' if sample and sample.get('probe_quorum') is False else '?')
                        availability.record(now,code)
                    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
                        emit(event='availability_error',error=str(exc))
        def wait_progress():
            nonlocal last_wait_status
            now=time.monotonic()
            if now-last_wait_status>=10:
                status('waiting_wan')
                last_wait_status=now
        def sleep_interruptible(seconds):
            end=time.monotonic()+seconds
            while not stopping and time.monotonic()<end:
                wait_progress()
                time.sleep(min(1,max(0,end-time.monotonic())))
        status('starting')
        continuous=args.duration==0
        if args.active and not isolated and (journal.exists() or journal.is_symlink()) and not sqm.journal_suspended(journal):
            status('fault',reason='unresolved recovery journal')
            raise RuntimeError('Unresolved recovery journal; run adaptive_sqm.py --recover')
        env=child_environment(os.getpid(),heartbeat)
        delay=5
        result_code=0
        while not stopping:
            args.wait_reason='interface_discovery'
            status('waiting_wan')
            try:
                if not wait_for_shaper(args,lambda: stopping,wait_progress) or not wait_online(args,lambda: stopping,wait_progress): break
            except RuntimeError as exc:
                if not continuous: raise
                emit(event='wan_wait_retry',error=str(exc),retry_seconds=delay)
                status('waiting_wan',reason=str(exc)); sleep_interruptible(delay); delay=min(60,delay*2); continue
            if reconnects.started is not None:
                reconnects.recovered(time.monotonic())
                emit(event='wan_readiness_restored',duration_seconds=reconnects.last)
            if isolated:
                # Never enter the legacy writer or reconnect path after an
                # isolated session, including launch failure.
                try:
                    return run_isolated_child(args,token,None,lock,status,lambda:stopping,
                                              allow_boot_review=True,stop_signal=lambda:received_stop_signal)
                except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
                    status('fault',reason='isolated_runtime_fault')
                    return 1
            heartbeat.touch(mode=0o600)
            child=subprocess.Popen(cmd+['--interface',args.resolved_interface],env=env)
            status('running',worker_pid=child.pid)
            emit(event='supervisor_started',version=sqm.VERSION,active=args.active,pid=child.pid)
            fault=False
            seen=heartbeat.stat().st_mtime_ns
            seen_at=time.monotonic()
            started=seen_at
            status_at=seen_at
            try:
                while child.poll() is None:
                    stamp=heartbeat.stat().st_mtime_ns
                    if stamp!=seen:
                        seen=stamp; seen_at=time.monotonic()
                    if time.monotonic()-status_at>=15:
                        status('running',worker_pid=child.pid,heartbeat_age_seconds=round(time.monotonic()-seen_at,1))
                        status_at=time.monotonic()
                    if stopping or time.monotonic()-seen_at>30:
                        fault=not stopping
                        if fault: emit(event='watchdog_timeout',pid=child.pid)
                        child.terminate()
                        try: child.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            child.kill(); child.wait(); fault=True
                        break
                    time.sleep(1)
            finally:
                if child.poll() is None:
                    child.terminate()
                    try: child.wait(timeout=20)
                    except subprocess.TimeoutExpired: child.kill(); child.wait(); fault=True
                heartbeat.unlink(missing_ok=True)
            retry=can_retry(child.returncode,fault,stopping,continuous,journal)
            if retry:
                reconnects.missing(time.monotonic())
                if time.monotonic()-started>60: delay=5
                emit(event='wan_reconnect_wait',retry_seconds=delay)
                args.wait_reason='wan_unverified'
                status('waiting_wan',reason='worker suspended for WAN interruption')
                sleep_interruptible(delay); delay=min(60,delay*2); continue
            # A cleanly suspended journal is retained if stopped offline. Other
            # journals require guarded recovery; unexpected faults never retry.
            if args.active and (journal.exists() or journal.is_symlink()) and not sqm.journal_suspended(journal):
                try:
                    recovery=subprocess.run(common+['--interface',args.resolved_interface,'--recover'],timeout=45,check=False,env=child_environment())
                    fault=fault or recovery.returncode!=0
                except subprocess.TimeoutExpired:
                    emit(event='watchdog_recovery_timeout'); fault=True
            result_code=1 if fault or (child.returncode!=0 and not (stopping and child.returncode==sqm.WAN_RETRY)) else 0
            emit(event='supervisor_finished',worker_status=child.returncode,fault=bool(result_code))
            break
        status('fault' if result_code else 'stopped')
        return result_code


if __name__=='__main__':
    try: sys.exit(main())
    except Exception as exc:
        emit(event='supervisor_fatal',error=str(exc)); sys.exit(1)

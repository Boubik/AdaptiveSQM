"""Trusted bounded supervisor-side session lifecycle (source-only).

The caller owns the native writer lease until this function returns. No
automatic restart, replay or fallback. Faults retain the existing recovery
journal for the established guarded recovery path, outside this session.
"""
from contextlib import ExitStack, nullcontext
import os

from broker_evidence import snapshot_fields, EvidenceFreshnessExpired
from native_backend import OperatingResumeDeferred
from broker_ipc import TransactionDeferred


def restore_clean(backend,initial,*,local_stop=False,closed_epoch=False):
    """Restore only an orderly, fully accounted session under the writer lease.

    The normal recovery implementation remains the sole restore writer.
    No untrusted worker reason, rate or acknowledgement authorizes recovery.
    """
    p=backend.policy
    if (type(closed_epoch) is not bool or (closed_epoch and not p.closed) or
            (p.closed and not closed_epoch) or backend.prepared is not None or p.pending is not None):
        raise ValueError('Unresolved transaction at clean stop')
    backend.guard()
    if local_stop:
        if backend.reader.sources()!=backend.reader.source:
            raise ValueError('Local stop configuration changed')
    else:
        evidence=backend.evidence()
        p.verify(evidence,p.rates,p.clock())
    live=backend.snapshot(p.rates)
    row=backend.journal(live)
    if (row['allowed']!=[list(live[1])] or
            row['initial']!=[v/1000 for v in initial]):
        raise ValueError('Clean stop recovery state changed')
    if closed_epoch and not local_stop and (backend.gain.probe is not None or
            'unconfirmed_increase' in row):
        raise ValueError('Counter fallback requires settled gain state')
    # An unconfirmed increase can be restored to the pinned session initial
    # rates, but is never accepted as a successful gain on shutdown.
    if not local_stop:
        backend.ops.checked_route(p.route)
        p.verify(evidence,p.rates,p.clock())
    backend.guard()
    if backend.ops.read_recovery(backend.path)!=row:
        raise ValueError('Clean stop journal changed')
    def recovery_guard():
        backend.guard()
        if (backend.reader.sources()!=backend.reader.source or
                (not local_stop and backend.reader.route()!=p.route)):
            raise ValueError('Recovery source or route changed')
    kwargs=dict(guard=recovery_guard,expected=row)
    if local_stop:
        kwargs['local_stop']=True
    restored=backend.ops.restore_journal(backend.path,**kwargs)
    backend.guard()
    _,rates=snapshot_fields(backend.snapshot(initial))
    if (restored is None or tuple(restored)!=tuple(v/1000 for v in initial) or
            rates!=initial or backend.path.exists() or backend.path.is_symlink()):
        raise ValueError('Clean stop restoration not verified')
    if not local_stop:
        backend.ops.checked_route(p.route)
    if closed_epoch and not local_stop:
        # Before a replacement epoch can create a new receipt, make the
        # old receipt's removal durable. A failure here is terminal, not
        # permission to recreate or replay the previous transaction.
        recovery_guard()
        fd=os.open(backend.path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        recovery_guard()
        if os.path.lexists(backend.path):
            raise ValueError('Counter fallback recovery receipt reappeared')


class StopDuringPause(Exception):
    """Requested termination at a no-write pause boundary."""


def run(cycle,*,count,stopping,wait,publish,progress,boundary=nullcontext):
    """Drive a bounded session with injected trusted scheduler and callbacks.

    wait() waits until the next sample, returning to this function before
    dispatch. stopping() is checked again after the wait and inside the
    dispatch guard. publish() receives only trusted projection. progress()
    updates a trusted watchdog, not a worker heartbeat.
    """
    if type(count) is not int or not 1<=count<=3600:
        raise ValueError('Invalid bounded session duration')
    initial=cycle.policy.rates
    steps=0
    commits=0
    gain_confirmations=0
    original_alive=cycle.alive
    def alive():
        if stopping():
            raise ValueError('Session stop requested before dispatch')
        original_alive()
    try:
        with boundary():
            cycle.start()
        cycle.alive=alive
        for _ in range(count):
            if stopping():
                break
            wait()
            if stopping():
                break
            with boundary():
                result=cycle.step()
            steps+=1
            commits+=int(result['committed'])
            gain_confirmations+=int(result['gain_confirmed'])
            publish(result)
            progress()
        # No worker receives any more requests. Close its IPC before
        # recovery; the independent writer lease remains held.
        cycle.client.close()
        with boundary():
            restore_clean(cycle.backend,initial)
        return dict(schema=1,ok=True,reason='stopped' if stopping() else 'budget',
                    samples=steps,commits=commits,gain_confirmations=gain_confirmations,
                    restored=True)
    finally:
        cycle.close()


def measurement_renewal_receipt(backend,initial):
    policy=backend.policy
    # Independent proof without a live worker or collector. The old
    # measurement context may already have been irreversibly closed.
    if (policy.closed or policy.pending is not None or backend.prepared is not None or
            backend.gain.probe is not None):
        raise ValueError('Measurement renewal requires settled state')
    backend.guard()
    evidence=backend.evidence()
    policy.verify(evidence,policy.rates,policy.clock())
    live=backend.snapshot(policy.rates)
    row=backend.journal(live)
    if (row['allowed']!=[list(live[1])] or 'unconfirmed_increase' in row or
            row['initial']!=[v/1000 for v in initial] or row.get('suspended',False) is not False):
        raise ValueError('Measurement renewal recovery unresolved')
    backend.guard()
    policy.verify(evidence,policy.rates,policy.clock())
    if backend.ops.read_recovery(backend.path)!=row:
        raise ValueError('Measurement renewal recovery changed')
    return row


def run_rotating(policy,backend,collector,worker,*,count,stopping,wait,publish,progress,
                 worker_budget=3600,rotate_at=3500,boundary=nullcontext,
                 resync_notice=None,quorum_wait=None,lifecycle_notice=None,
                 extended_quorum_wait=None, recover_worker_exit=False,
                 observation=nullcontext,config_wait=None,wan_wait=None,
                 local_shutdown=False,continuous_wan_wait=False,sample_boundary=None,
                 learned_ceiling=None,rotation_boundary=None,stop_boundary=None,
                 pause_boundary=None,accept_pause_generation=None,shorten_confirmed_rotation_hold=False,
                 measurement_epochs=None,recover_probe_transport=False,
                 recover_pending_quorum=False,pending_rollback_notice=None,
                 preserve_calibration=False,calibration_generation=None,
                 resume_target=None,resume_low=20.,resume_notice=None,
                 recover_controller_fault=False):
    """Experimental broker run with finite worker epochs; None means until stopped.

    worker(rates,holds,budget) is a trusted context-manager factory yielding
    (client,alive). No worker state deserialization, no replay of old samples
    or writes. The original journal and writer lease span every rotation.
    Opt-in trusted timing faults or quorum loss can replace a worker only
    at a settled boundary. Unknown faults and ambiguous worker exits stay terminal. An opt-in
    kernel-observed SIGKILL before dispatch may use the settled proof.
    """
    from regulation_cycle import Cycle,config_lock_busy,wan_route_missing,RouteRebindBoundary,StopBeforeDispatch
    from adaptive_sqm import RouteUnavailable
    from identity_system import IdentitySourceError
    from worker_runtime import WorkerExited,WorkerLaunchUnavailable
    from controller_client import ControllerSampleInterrupted
    from controller_bridge import CommittedAckLost
    controller_reasons=ControllerSampleInterrupted.REASONS+CommittedAckLost.REASONS
    from trusted_measurements import (LIGHT_REPRIMED,Collector,CounterTimingFault,ProbeQuorumFault,RouteEpochChanged,
                                      ProbeTransportBoundary)
    if ((count is not None and (type(count) is not int or not 1<=count<=86400)) or
            type(worker_budget) is not int or not 13<=worker_budget<=3600 or
            type(rotate_at) is not int or not 1<=rotate_at<=worker_budget-12):
        raise ValueError('Invalid rotation budget')
    if (type(shorten_confirmed_rotation_hold) is not bool or
            type(local_shutdown) is not bool or type(continuous_wan_wait) is not bool or
            (continuous_wan_wait and (count is not None or wan_wait is None))):
        raise ValueError('Invalid continuous lifecycle settings')
    initial=policy.rates
    if resume_target is not None and (count is not None or not local_shutdown or
            not callable(resume_target) or not callable(resume_notice) or type(resume_low) not in (int,float) or
            not 0<resume_low<=1000):
        raise ValueError('Operating resume requires a continuous trusted lifecycle')
    resume_pending=resume_target is not None and resume_target()!=initial
    resume_next_attempt=policy.clock()
    cycle=None
    steps=commits=gains=rotations=0
    resync_times=[]
    awaiting_sample=False
    quorum_enabled=resync_notice is not None and quorum_wait is not None
    if type(recover_worker_exit) is not bool or (recover_worker_exit and resync_notice is None):
        raise ValueError('Invalid worker exit recovery policy')
    if config_wait is not None and (resync_notice is None or not callable(config_wait)):
        raise ValueError('Config pause requires recovery callbacks')
    if wan_wait is not None and (resync_notice is None or not callable(wan_wait)):
        raise ValueError('WAN pause requires recovery callbacks')
    if extended_quorum_wait is not None and not quorum_enabled:
        raise ValueError('Extended quorum pause requires recovery callbacks')
    if sample_boundary is not None and not callable(sample_boundary):
        raise ValueError('Invalid sample boundary')
    if learned_ceiling is not None and not callable(learned_ceiling):
        raise ValueError('Invalid learned ceiling provider')
    if rotation_boundary is not None and not callable(rotation_boundary):
        raise ValueError('Invalid rotation boundary')
    if stop_boundary is not None and (not local_shutdown or not callable(stop_boundary)):
        raise ValueError('Invalid local stop boundary')
    if ((pause_boundary is None)!=(accept_pause_generation is None) or
            (pause_boundary is not None and (not continuous_wan_wait or
                not callable(pause_boundary) or not callable(accept_pause_generation)))):
        raise ValueError('Invalid paused generation policy')
    # Explicit bounded source renewal experiment. The context factory owns
    # every measurement epoch (including the first); wait accepts the
    # current Collector in this mode. No automatic fault/route recovery.
    if measurement_epochs is not None and (
            not callable(measurement_epochs) or collector is not None or
            count is None or count>100 or rotate_at>=count or worker_budget>100 or
            recover_worker_exit or local_shutdown or continuous_wan_wait or
            shorten_confirmed_rotation_hold or any(v is not None for v in
                (resync_notice,quorum_wait,extended_quorum_wait,config_wait,wan_wait,
                 sample_boundary,rotation_boundary,stop_boundary,pause_boundary,
                 accept_pause_generation,learned_ceiling))):
        raise ValueError('Invalid bounded measurement renewal trial')
    if type(recover_probe_transport) is not bool or (recover_probe_transport and measurement_epochs is None):
        raise ValueError('Probe transport recovery requires bounded measurement renewal')
    if (type(recover_pending_quorum) is not bool or
            (recover_pending_quorum and not quorum_enabled) or
            (pending_rollback_notice is not None and
             (not recover_pending_quorum or not callable(pending_rollback_notice)))):
        raise ValueError('Pending gain recovery requires explicit quorum pause')
    if (type(preserve_calibration) is not bool or
            (preserve_calibration and (measurement_epochs is not None or resync_notice is None)) or
            (calibration_generation is not None and
             (not preserve_calibration or pause_boundary is None or not callable(calibration_generation)))):
        raise ValueError('Invalid calibration preservation policy')
    if (type(recover_controller_fault) is not bool or
            (recover_controller_fault and (not recover_pending_quorum or measurement_epochs is not None))):
        raise ValueError('Controller recovery requires explicit pending quorum recovery')
    controller_attempts=0
    controller_healthy_since=None
    probe_recovered=False
    reload_times=[]
    deferred_generation=None

    def open_measurements(stack):
        fresh=stack.enter_context(measurement_epochs(policy.rates))
        if type(fresh) is not Collector:
            raise ValueError('Invalid fresh measurement collector')
        stack.callback(fresh.retire)
        if (fresh.retired or fresh.reader is not backend.reader or
                fresh.identity!=policy.identity or fresh.route!=policy.route or
                fresh.floors!=policy.floors or fresh.previous is not None or
                fresh.last_full is not None or fresh.was_idle or fresh.was_low_demand or
                any(fresh.baseline_hints) or any(len(b) for b in fresh.baseline) or
                fresh.recent or fresh.quality or fresh.compact_poll or
                fresh.lean_idle or fresh.lean_demand):
            raise ValueError('Measurement renewal requires a fresh strict collector')
        return fresh

    def prepare_measurements(stack,receipt,minimum):
        if measurement_renewal_receipt(backend,initial)!=receipt:
            raise ValueError('Measurement renewal recovery mismatch')
        fresh=open_measurements(stack)
        if measurement_renewal_receipt(backend,initial)!=receipt:
            raise ValueError('Measurement renewal recovery mismatch')
        if stopping():
            return fresh,None
        available,counters=fresh.quorum_check(policy.rates,minimum)
        if not available or measurement_renewal_receipt(backend,initial)!=receipt:
            raise ValueError('Measurement renewal requires fresh quorum and receipt')
        return fresh,counters

    def pause_guard():
        return pause_boundary() if pause_boundary is not None else boundary()

    def observe_generation(previous,stamp):
        # This is only a hint; never accept a stamp as ownership evidence.
        if previous is not None and stamp!=previous:
            record_generation()
            return True
        return False

    def record_generation():
        nonlocal reload_times
        now=policy.clock()
        reload_times=[t for t in reload_times if now-t<300.]
        if len(reload_times)>=6:
            raise ValueError('Excessive unchanged vendor generations')
        reload_times.append(now)

    def finish_pause_generation(stamp):
        if accept_pause_generation is not None:
            accept_pause_generation(stamp)

    def notice(event,**fields):
        if lifecycle_notice is not None:
            lifecycle_notice(event=event,**fields)

    def enter(stack,holds):
        client,alive=stack.enter_context(worker(list(policy.rates),holds,worker_budget))
        def checked():
            if stopping():
                raise StopBeforeDispatch('Session stop requested before dispatch')
            alive()
        return client,checked

    def controller_backoff():
        nonlocal controller_attempts,controller_healthy_since
        delays=(2.,5.,15.,30.,60.,120.,300.)
        delay=delays[min(controller_attempts,len(delays)-1)]
        controller_attempts+=1
        controller_healthy_since=None
        return delay

    def controller_pause(stack,reason):
        if (not recover_controller_fault or reason not in controller_reasons or
                not cycle.client.closed or policy.closed or backend.authorized is not None or
                backend.dispatch_check is not None):
            raise ValueError('Controller recovery state unresolved')
        now=policy.clock()
        pending_gain=backend.gain.probe is not None
        receipt=cycle.pause_receipt(initial,pending_gain=pending_gain)
        previous=collector.previous
        if previous is None or previous[2]!=policy.rates:
            raise ValueError('Controller recovery counter epoch unavailable')
        holds=cycle.rotation_holds()
        resync_notice('started',reason)
        stack.close()
        retain=(preserve_calibration and collector.calibrated_reference() and
                (pause_boundary is None or calibration_generation is not None))
        original_generation=calibration_generation() if retain and calibration_generation is not None else None
        if retain and calibration_generation is not None and original_generation is None:
            retain=False
        if retain:
            collector.reset_interval()
        else:
            collector.discard_calibration()
        if pending_gain:
            backend.gain.failed=True
            backend.gain.before.clear()
            backend.gain.after.clear()
        else:
            backend.gain.reset()
        return (receipt,previous[1],holds,now,pending_gain,retain,original_generation,
                reason,now+controller_backoff())

    def recover_quorum(stack,receipt,counters,holds,started,pending_gain=False,
                       retain_calibration=False,original_generation=None,
                       reason='probe_quorum_lost',spawn_after=None):
        """No worker or writes while waiting; release vendor lock between polls."""
        nonlocal commits
        consecutive=0
        generation=None
        deadline=started+60.
        attempts=0
        def invalidate_reference():
            nonlocal retain_calibration
            if retain_calibration:
                collector.discard_calibration()
                retain_calibration=False
        while extended_quorum_wait is not None or attempts<30:
            attempts+=1
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('Quorum pause interrupted by stop')
            if extended_quorum_wait is None:
                quorum_wait()
            else:
                # Bounded backoff; every round still verifies ownership and
                # reports genuine progress. No sleeping with a vendor lease.
                extended_quorum_wait(2. if policy.clock()-started<60. else 5.)
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('Quorum pause interrupted by stop')
            if extended_quorum_wait is None and policy.clock()>=deadline:
                break
            # Pending experiments cannot adopt a new vendor generation or
            # counter/route epoch. The ordinary settled pause may do so.
            with (boundary() if pending_gain else pause_guard()) as stamp:
                if calibration_generation is not None and stamp!=original_generation:
                    invalidate_reference()
                if observe_generation(generation,stamp):
                    if pending_gain:
                        raise ValueError('Quorum pause recovery generation changed')
                    invalidate_reference()
                    consecutive=0
                generation=stamp
                try:
                    if cycle.pause_receipt(initial,pending_gain=pending_gain)!=receipt:
                        raise ValueError('Quorum pause recovery journal changed')
                    available,fresh=collector.quorum_check(policy.rates,
                        None if continuous_wan_wait and not pending_gain else counters)
                    if cycle.pause_receipt(initial,pending_gain=pending_gain)!=receipt:
                        raise ValueError('Quorum pause recovery journal changed')
                    if any(a<b for a,b in zip(fresh,counters)):
                        invalidate_reference()
                        consecutive=0
                    counters=fresh
                except RouteEpochChanged as exc:
                    if pending_gain or not continuous_wan_wait:
                        raise
                    raise RouteRebindBoundary('Verified WAN epoch changed') from exc
                except RouteUnavailable as exc:
                    if pending_gain:
                        if (wan_wait is None or not wan_route_missing(exc) or
                                exc.reason=='probe_route_mismatch'):
                            raise
                        if cycle.pending_wan_receipt(initial)!=receipt:
                            raise ValueError('WAN pause recovery journal changed')
                    elif not continuous_wan_wait or not wan_route_missing(exc):
                        raise
                    invalidate_reference()
                    consecutive=0
                    progress()
                    continue
                if extended_quorum_wait is None and policy.clock()>=deadline:
                    break
                consecutive=consecutive+1 if available else 0
                if consecutive>=2:
                    if stopping():
                        raise StopDuringPause() if local_shutdown else ValueError('Quorum pause interrupted by stop')
                    if pending_gain:
                        try:
                            receipt,rollback=cycle.rollback_paused_gain(initial,receipt,stopping)
                        except TransactionDeferred:
                            # No dispatch; keep exact pending gain receipt.
                            # Re-enter quorum collection before a new rollback.
                            consecutive=0
                            progress()
                            continue
                        commits+=1
                        i=('down','up').index(rollback.direction)
                        notice('isolated_probe_rollback',reason=reason,outcome='completed',
                               direction=rollback.direction,before_mbps=rollback.previous[i]/1000,
                               after_mbps=rollback.desired[i]/1000,
                               limit_mbps=[v/1000 for v in rollback.desired])
                        if pending_rollback_notice is not None:
                            pending_rollback_notice(rollback)
                        holds=cycle.rotation_holds()
                        if reason in controller_reasons:
                            # The old endpoint is closed. Advance only the
                            # broker-side receipt mirror, never send an ACK.
                            cycle.client.rates=list(policy.rates)
                            pending_gain=False
                        if stopping():
                            raise StopDuringPause() if local_shutdown else ValueError('Quorum pause interrupted by stop')
                    # A completed pause is not permission to learn RTT under
                    # load. Keep only the existing idle reference when all
                    # original-epoch checks survived the interruption.
                    # Elapsed time alone is not evidence of a changed path.
                    if spawn_after is not None and policy.clock()<spawn_after:
                        progress()
                        continue
                    try:
                        client,alive=enter(stack,holds)
                    except WorkerLaunchUnavailable as exc:
                        if reason not in controller_reasons or extended_quorum_wait is None:
                            raise
                        # session() has already reaped any partially started
                        # child. Retry ONLY known transient launch problems.
                        stack.close()
                        delay=controller_backoff()
                        spawn_after=policy.clock()+delay
                        consecutive=0
                        notice('isolated_controller_retry',outcome='waiting',reason=exc.reason,
                               retry_seconds=delay)
                        progress()
                        continue
                    cycle.replace_worker(client,alive,receipt,holds,
                                         reset_measurements=not retain_calibration,minimum_counters=counters)
                    if preserve_calibration:
                        notice('isolated_calibration_recovery',reason=reason,
                               outcome='preserved' if retain_calibration else 'relearn')
                    if extended_quorum_wait is None and policy.clock()>=deadline:
                        raise ValueError('Quorum pause deadline exceeded')
                    if not pending_gain:
                        finish_pause_generation(stamp)
                    resync_notice('completed',reason)
                    progress()
                    return
                progress()
        raise ValueError('Quorum pause deadline exceeded')

    def recover_config(stack,receipt,counters,holds,started):
        # A finite no-write pause. Never hold the vendor boundary while
        # sleeping, and never authorize from the pre-pause receipt alone.
        consecutive=0
        generation=None
        for _ in range(30):
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('Config pause interrupted by stop')
            config_wait(2.)
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('Config pause interrupted by stop')
            if policy.clock()-started>=60.:
                break
            with pause_guard() as stamp:
                if observe_generation(generation,stamp):
                    consecutive=0
                generation=stamp
                try:
                    if cycle.pause_receipt(initial)!=receipt:
                        raise ValueError('Config pause journal changed')
                    available,fresh=collector.quorum_check(policy.rates,counters)
                    if cycle.pause_receipt(initial)!=receipt:
                        raise ValueError('Config pause journal changed')
                except IdentitySourceError as exc:
                    if not config_lock_busy(exc):
                        raise
                    consecutive=0
                    progress()
                    continue
                if not available:
                    raise ValueError('Config pause quorum unavailable')
                consecutive+=1
                # In continuous generation-aware recovery require two
                # fresh observations in one generation even for config wait.
                counters=fresh
                if pause_boundary is not None and consecutive<2:
                    progress()
                    continue
                if stopping() or policy.clock()-started>=60.:
                    break
                # Launch/replacement is outside the contention catch.
                client,alive=enter(stack,holds)
                cycle.replace_worker(client,alive,receipt,holds,
                    reset_measurements=True,minimum_counters=fresh)
                finish_pause_generation(stamp)
                resync_notice('completed','config_lock_busy')
                progress()
                return
        raise ValueError('Config pause deadline exceeded')

    def recover_wan(stack,receipt,counters,holds,started):
        # Resume the same route after two fresh quorums. A changed route
        # is handled by the outer verified WAN epoch renewal; not an attack.
        consecutive=0
        generation=None
        deadline=started+120.
        attempts=0
        while continuous_wan_wait or attempts<60:
            attempts+=1
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('WAN pause interrupted by stop')
            wan_wait(5. if continuous_wan_wait and policy.clock()-started>=60. else 2.)
            if stopping():
                raise StopDuringPause() if local_shutdown else ValueError('WAN pause interrupted by stop')
            if not continuous_wan_wait and policy.clock()>=deadline:
                break
            with pause_guard() as stamp:
                if observe_generation(generation,stamp):
                    consecutive=0
                generation=stamp
                try:
                    if cycle.pause_receipt(initial)!=receipt:
                        raise ValueError('WAN pause journal changed')
                    available,fresh=collector.quorum_check(policy.rates,
                        None if continuous_wan_wait else counters)
                    if cycle.pause_receipt(initial)!=receipt:
                        raise ValueError('WAN pause journal changed')
                    if any(a<b for a,b in zip(fresh,counters)):
                        consecutive=0
                    counters=fresh
                except RouteEpochChanged as exc:
                    raise RouteRebindBoundary('Verified WAN epoch changed') from exc
                except RouteUnavailable as exc:
                    if not wan_route_missing(exc):
                        raise
                    consecutive=0
                    progress()
                    continue
                consecutive=consecutive+1 if available else 0
                if stopping():
                    raise StopDuringPause() if local_shutdown else ValueError('WAN pause interrupted by stop')
                if not continuous_wan_wait and policy.clock()>=deadline:
                    break
                if consecutive>=2:
                    client,alive=enter(stack,holds)
                    cycle.replace_worker(client,alive,receipt,holds,
                        reset_measurements=True,minimum_counters=counters)
                    finish_pause_generation(stamp)
                    resync_notice('completed','wan_route_unavailable')
                    progress()
                    return
                progress()
        raise ValueError('WAN pause deadline exceeded')

    def settle_generation(stack,receipt,counters,holds,started):
        # The old worker is already reaped. Hold no vendor lease during
        # backoff. Preserve the rolling cap, including pause generations.
        prior=None
        for _ in range(66):
            if stopping():
                return False
            config_wait(5.)
            if stopping():
                return False
            now=policy.clock()
            if not 0<=now-started<330.:
                break
            progress()
            if now-reload_times[0]<300.:
                continue
            with pause_guard() as stamp:
                if stamp is None or cycle.pause_receipt(initial)!=receipt:
                    raise ValueError('Vendor pause evidence changed')
                available,counters=collector.quorum_check(policy.rates,counters)
                if not available or cycle.pause_receipt(initial)!=receipt:
                    raise ValueError('Vendor pause quorum or receipt changed')
                if stopping():
                    return False
                if stamp!=prior:
                    prior=stamp
                    continue
                if policy.clock()-started>=330.:
                    break
                record_generation()
                client,alive=enter(stack,holds)
                cycle.replace_worker(client,alive,receipt,holds,
                    reset_measurements=True,minimum_counters=counters)
                finish_pause_generation(stamp)
                resync_notice('completed','firewall_reload_pending')
                notice('isolated_worker_rotation',outcome='completed',
                       reason='vendor_generation_unchanged',
                       limit_mbps=[v/1000 for v in policy.rates])
                progress()
                return True
        raise ValueError('Excessive unchanged vendor generations')

    def reconcile_generation(stack):
        nonlocal rotations,deferred_generation
        # The trusted boundary classified a new vendor generation
        # with unchanged native identity/route/rates. Independently
        # prove the exact settled receipt before retaining the
        # epoch. No old measurement or worker state is reused.
        now=policy.clock()
        defer=(len(reload_times)>=6 and 0<=now-reload_times[0]<300. and
               count is None and local_shutdown and continuous_wan_wait and
               config_wait is not None and pause_boundary is not None and
               accept_pause_generation is not None and stop_boundary is not None)
        if not defer:
            record_generation()
        receipt=cycle.fresh_rotation_receipt()
        if receipt is None or cycle.pause_receipt(initial)!=receipt:
            raise ValueError('Vendor reconciliation requires settled state')
        previous=collector.previous
        if previous is None or previous[2]!=policy.rates:
            raise ValueError('Vendor reconciliation counter epoch unavailable')
        available,counters=collector.quorum_check(policy.rates,previous[1])
        if not available or cycle.pause_receipt(initial)!=receipt:
            raise ValueError('Vendor reconciliation evidence unavailable')
        holds=cycle.rotation_holds()
        notice('isolated_worker_rotation',outcome='started',
               reason='vendor_generation_unchanged')
        cycle.client.close()
        stack.close()
        if stopping():
            return False
        if defer:
            deferred_generation=(receipt,counters,holds,now)
            resync_notice('started','firewall_reload_pending')
            progress()
            return True
        client,alive=enter(stack,holds)
        # Fresh worker and transient measurement state, but a verified
        # unchanged route/source/counters allows the old idle RTT reference.
        retain=preserve_calibration and collector.calibrated_reference()
        if retain:
            collector.reset_interval()
        cycle.replace_worker(client,alive,receipt,holds,
            reset_measurements=not retain,minimum_counters=counters)
        rotations+=1
        notice('isolated_worker_rotation',outcome='completed',
               reason='vendor_generation_unchanged',
               limit_mbps=[v/1000 for v in policy.rates])
        progress()
        return True

    try:
        with ExitStack() as source_stack, ExitStack() as stack:
            if measurement_epochs is not None:
                with boundary():
                    if stopping():
                        raise ValueError('Measurement preparation interrupted')
                    initial_receipt=measurement_renewal_receipt(backend,initial)
                    collector,minimum=prepare_measurements(source_stack,initial_receipt,None)
                    if stopping():
                        raise ValueError('Measurement preparation interrupted')
            client,alive=enter(stack,(0.,0.))
            cycle=Cycle(client,policy,backend,collector,alive,observation=observation,
                        learned_ceiling=learned_ceiling)
            with boundary():
                if measurement_epochs is None:
                    cycle.start()
                else:
                    cycle.start(minimum_counters=minimum)
                    if cycle.fresh_rotation_receipt()!=initial_receipt:
                        raise ValueError('Measurement preparation changed during prime')
                notice('isolated_worker_ready',limit_mbps=[v/1000 for v in policy.rates])
            while count is None or steps<count:
                if stopping():
                    break
                if deferred_generation is not None:
                    # Both sample and planned rotation contexts have exited.
                    if not settle_generation(stack,*deferred_generation):
                        break
                    deferred_generation=None
                    rotations+=1
                    awaiting_sample=True
                    continue
                if cycle.client.sequence>=rotate_at:
                    with (rotation_boundary() if rotation_boundary is not None else boundary()) as changed:
                        if rotation_boundary is not None and changed is True:
                            if not reconcile_generation(stack):
                                break
                            continue
                        try:
                            receipt=cycle.rotation_receipt()
                        except EvidenceFreshnessExpired:
                            # No receipt or mutation occurred. Leave the old
                            # worker alive while there is reserve budget.
                            if cycle.client.sequence>=worker_budget-1:
                                raise
                            receipt=None
                        if receipt is not None:
                            previous=collector.previous
                            if previous is None or previous[2]!=policy.rates:
                                raise ValueError('Planned rotation counter epoch unavailable')
                            holds=cycle.rotation_holds(planned=shorten_confirmed_rotation_hold)
                            notice('isolated_worker_rotation',outcome='started',
                                   reason='sample_budget',valid_samples=cycle.client.sequence)
                            cycle.client.close()
                            # Reap the old process before starting the next.
                            stack.close()
                            if stopping():
                                break
                            minimum=previous[1]
                            if measurement_epochs is not None:
                                if measurement_renewal_receipt(backend,initial)!=receipt:
                                    raise ValueError('Measurement renewal recovery mismatch')
                                source_stack.close()
                                if stopping():
                                    break
                                collector,minimum=prepare_measurements(source_stack,receipt,minimum)
                                cycle.collector=collector
                                if stopping():
                                    break
                            client,alive=enter(stack,holds)
                            cycle.replace_worker(client,alive,receipt,holds,
                                minimum_counters=minimum,
                                planned_rotation=shorten_confirmed_rotation_hold)
                            if measurement_epochs is not None and cycle.fresh_rotation_receipt()!=receipt:
                                raise ValueError('Measurement renewal changed during prime')
                            rotations+=1
                            notice('isolated_worker_rotation',outcome='completed',
                                   reason='sample_budget',limit_mbps=[v/1000 for v in policy.rates])
                        elif cycle.client.sequence>=worker_budget-1:
                            raise ValueError('No safe worker rotation boundary')
                if measurement_epochs is None:
                    wait()
                else:
                    wait(collector)
                if stopping():
                    break
                pause=None
                config_pause=None
                wan_pause=None
                with (sample_boundary() if sample_boundary is not None else boundary()) as changed_generation:
                    if sample_boundary is not None and changed_generation is True:
                        if not reconcile_generation(stack):
                            break
                        continue
                    # Only a kernel-observed exit before any sample collection
                    # or IPC dispatch is eligible. Never catch exit from step(),
                    # ACK processing or startup/replacement verification.
                    if recover_worker_exit and not recover_controller_fault:
                        try:
                            cycle.alive()
                        except WorkerExited as exc:
                            if not exc.recoverable:
                                raise
                            now=policy.clock()
                            resync_times=[t for t in resync_times if now-t<300.]
                            if awaiting_sample or len(resync_times)>=3:
                                raise ValueError('Worker recovery budget exhausted') from exc
                            receipt=cycle.pause_receipt(initial)
                            holds=cycle.rotation_holds()
                            previous=collector.previous
                            if previous is None or previous[2]!=policy.rates:
                                raise ValueError('Worker recovery counter epoch unavailable')
                            # Verify fresh counters and quorum before replacing
                            # the child. No command replay or native write.
                            available,counters=collector.quorum_check(policy.rates,previous[1])
                            if not available or cycle.pause_receipt(initial)!=receipt:
                                raise ValueError('Worker recovery evidence unavailable')
                            if stopping():
                                raise ValueError('Session stop requested before dispatch')
                            resync_notice('started','worker_sigkill')
                            cycle.client.close()
                            stack.close()
                            if stopping():
                                raise ValueError('Session stop requested before dispatch')
                            client,alive=enter(stack,holds)
                            cycle.replace_worker(client,alive,receipt,holds,
                                reset_measurements=True,minimum_counters=counters)
                            resync_times.append(now)
                            awaiting_sample=True
                            rotations+=1
                            resync_notice('completed','worker_sigkill')
                            progress()
                            continue
                    try:
                        row=cycle.step(allow_timing_resync=resync_notice is not None,
                                       allow_quorum_pause=quorum_enabled,
                                       allow_config_pause=config_wait is not None,
                                       allow_wan_pause=wan_wait is not None,
                                       allow_orderly_stop=local_shutdown,
                                       **({'awaiting_operating_resume':True} if resume_pending else {}),
                                       **({'allow_probe_renewal':True} if recover_probe_transport else {}),
                                       **({'allow_controller_recovery':True} if recover_controller_fault else {}))
                    except ControllerSampleInterrupted as exc:
                        pause=controller_pause(stack,exc.reason)
                    except ProbeTransportBoundary as exc:
                        if not recover_probe_transport or probe_recovered or stopping() or policy.closed:
                            raise
                        # Local strict poll failed before IPC. No pending
                        # proposal, gain or durable write may cross this
                        # boundary. Reuse only the verified counter floor.
                        receipt=cycle.fresh_rotation_receipt()
                        if receipt is None or measurement_renewal_receipt(backend,initial)!=receipt:
                            raise ValueError('Probe renewal requires settled receipt') from exc
                        holds=cycle.rotation_holds()
                        probe_recovered=True
                        notice('isolated_worker_rotation',outcome='started',reason='probe_transport')
                        cycle.client.close()
                        stack.close()
                        source_stack.close()
                        if stopping():
                            raise ValueError('Probe renewal interrupted')
                        collector,minimum=prepare_measurements(source_stack,receipt,exc.counters)
                        cycle.collector=collector
                        if stopping():
                            raise ValueError('Probe renewal interrupted')
                        client,alive=enter(stack,holds)
                        cycle.replace_worker(client,alive,receipt,holds,minimum_counters=minimum)
                        if cycle.fresh_rotation_receipt()!=receipt:
                            raise ValueError('Probe renewal receipt changed during prime')
                        rotations+=1
                        notice('isolated_worker_rotation',outcome='completed',reason='probe_transport')
                        progress()
                        continue
                    except StopBeforeDispatch:
                        if not local_shutdown or not stopping() or policy.closed:
                            raise
                        break
                    except RouteUnavailable as exc:
                        if wan_wait is None or not wan_route_missing(exc):
                            raise
                        now=policy.clock()
                        resync_times=[t for t in resync_times if now-t<300.]
                        if not continuous_wan_wait and (awaiting_sample or len(resync_times)>=3):
                            raise ValueError('WAN pause budget exhausted') from exc
                        pending_gain=recover_pending_quorum and backend.gain.probe is not None
                        if pending_gain:
                            if exc.reason=='probe_route_mismatch':
                                raise
                            cycle.check()
                            receipt=cycle.pending_wan_receipt(initial)
                        else:
                            receipt=cycle.config_pause_candidate(initial,kind='WAN')
                        previous=collector.previous
                        if previous is None or previous[2]!=policy.rates:
                            raise ValueError('WAN pause counter epoch unavailable')
                        holds=cycle.rotation_holds()
                        resync_notice('started','wan_route_unavailable')
                        cycle.client.close()
                        stack.close()
                        collector.discard_calibration()
                        if pending_gain:
                            # Keep the original epoch and intent. Only the full
                            # quorum recovery path may undo the interrupted probe.
                            backend.gain.failed=True
                            backend.gain.before.clear()
                            backend.gain.after.clear()
                            pause=(receipt,previous[1],holds,now,True,False,None,'wan_route_unavailable')
                        else:
                            backend.gain.reset()
                            wan_pause=(receipt,previous[1],holds,now)
                        resync_times.append(now)
                    except IdentitySourceError as exc:
                        if config_wait is None or not config_lock_busy(exc):
                            raise
                        now=policy.clock()
                        resync_times=[t for t in resync_times if now-t<300.]
                        if awaiting_sample or len(resync_times)>=3:
                            raise ValueError('Config pause budget exhausted') from exc
                        receipt=cycle.config_pause_candidate(initial)
                        previous=collector.previous
                        if previous is None or previous[2]!=policy.rates:
                            raise ValueError('Config pause counter epoch unavailable')
                        holds=cycle.rotation_holds()
                        resync_notice('started','config_lock_busy')
                        cycle.client.close()
                        stack.close()
                        collector.discard_calibration()
                        backend.gain.reset()
                        config_pause=(receipt,previous[1],holds,now)
                        resync_times.append(now)
                    except ProbeQuorumFault as exc:
                        if not quorum_enabled:
                            raise
                        now=policy.clock()
                        resync_times=[t for t in resync_times if now-t<300.]
                        if not continuous_wan_wait and (awaiting_sample or len(resync_times)>=3):
                            raise ValueError('Quorum pause budget exhausted') from exc
                        cycle.check()
                        pending_gain=recover_pending_quorum and backend.gain.probe is not None
                        receipt=cycle.pause_receipt(initial,pending_gain=pending_gain)
                        holds=cycle.rotation_holds()
                        resync_notice('started','probe_quorum_lost')
                        cycle.check()
                        cycle.client.close()
                        stack.close()
                        # Pin the previously accepted generation before waiting.
                        # A continuous pause with no original generation proof
                        # cannot retain calibration, even if the pair matches.
                        retain_calibration=(preserve_calibration and
                            collector.calibrated_reference() and
                            (pause_boundary is None or calibration_generation is not None))
                        original_generation=(calibration_generation() if retain_calibration and
                                             calibration_generation is not None else None)
                        if retain_calibration and calibration_generation is not None and original_generation is None:
                            retain_calibration=False
                        if retain_calibration:
                            collector.reset_interval()
                        else:
                            collector.discard_calibration()
                        if pending_gain:
                            # Retain exact intent only; this interrupted gain
                            # must never be confirmed, even if quorum returns.
                            backend.gain.failed=True
                            backend.gain.before.clear()
                            backend.gain.after.clear()
                        else:
                            backend.gain.reset()
                        pause=(receipt,exc.counters,holds,now,pending_gain,
                               retain_calibration,original_generation)
                        resync_times.append(now)
                    except CounterTimingFault as exc:
                        if resync_notice is None:
                            raise
                        now=policy.clock()
                        resync_times=[t for t in resync_times if now-t<300.]
                        if awaiting_sample or len(resync_times)>=3:
                            raise ValueError('Measurement resync budget exhausted') from exc
                        # Prove exact settled journal, live rates, source, route,
                        # worker liveness and fresh quorum under the vendor lease.
                        receipt=cycle.fresh_rotation_receipt()
                        if receipt is None:
                            raise ValueError('Measurement resync requires settled state') from exc
                        holds=cycle.rotation_holds()
                        reason=('counter_interval_short' if exc.args==(
                            'Counter epoch changed or measurement gap: short_interval',)
                            else 'counter_interval_long')
                        resync_notice('started',reason)
                        cycle.check()
                        cycle.client.close()
                        stack.close()
                        if stopping():
                            break
                        retain_calibration=preserve_calibration and collector.calibrated_reference()
                        if retain_calibration:
                            collector.reset_interval()
                        client,alive=enter(stack,holds)
                        cycle.replace_worker(client,alive,receipt,holds,
                                             reset_measurements=not retain_calibration,
                                             minimum_counters=exc.counters)
                        if preserve_calibration:
                            notice('isolated_calibration_recovery',reason=reason,
                                   outcome='preserved' if retain_calibration else 'relearn')
                        resync_times.append(now)
                        awaiting_sample=True
                        rotations+=1
                        resync_notice('completed',reason)
                        progress()
                        continue
                    else:
                        if row is LIGHT_REPRIMED:
                            if count is not None or measurement_epochs is not None:
                                raise ValueError('Unexpected telemetry transition')
                            progress()
                            continue
                        awaiting_sample=False
                        steps+=1
                        commits+=int(row['committed'])
                        gains+=int(row['gain_confirmed'])
                        publish(row)
                        progress()
                        if cycle.controller_interruption is not None:
                            pause=controller_pause(stack,cycle.controller_interruption)
                        if pause is None and recover_controller_fault:
                            if controller_healthy_since is None:
                                controller_healthy_since=policy.clock()
                            elif policy.clock()-controller_healthy_since>=300.:
                                controller_attempts=0
                        if pause is None and resume_pending:
                            target=resume_target()
                            # A new real regulation write always wins over a
                            # remembered startup pair. Never override it.
                            if policy.sequence or target==initial:
                                resume_pending=False
                            elif (not stopping() and policy.clock()>=resume_next_attempt and
                                    row['full_observation'] is True and
                                    row['baseline_ready'] is True and row['probe_quality'] is True and
                                    tuple(row['observed_rates_kbit'])==policy.rates==initial and
                                    all(type(row.get(k)) in (int,float) and 0<=row[k]<=resume_low
                                        for k in ('raw_excess_ms','excess_ms'))):
                                try:
                                    receipt=cycle.rotation_receipt()
                                except EvidenceFreshnessExpired:
                                    resume_next_attempt=policy.clock()+30.
                                    notice('isolated_operating_resume',outcome='deferred',
                                           reason='evidence_freshness_expired',retry_seconds=30)
                                    continue
                                previous=collector.previous
                                if (receipt is None or cycle.pause_receipt(initial)!=receipt or
                                        previous is None or previous[2]!=initial):
                                    raise ValueError('Operating resume requires settled counter epoch')
                                # Do not let slow publication, I/O or worker
                                # teardown turn clean RTT into stale authority.
                                if not 0<=policy.clock()-previous[0]<=2.:
                                    resume_next_attempt=policy.clock()+30.
                                    continue
                                # No worker IPC or mixed-rate samples may
                                # cross this distinct startup transition.
                                cycle.client.close()
                                stack.close()
                                if stopping():
                                    break
                                target=resume_target()
                                resume_pending=target!=initial
                                resumed=initial
                                if resume_pending and 0<=policy.clock()-previous[0]<=2.:
                                    try:
                                        resumed=backend.resume_operating(initial,target,stopping=stopping)
                                    except OperatingResumeDeferred:
                                        # The backend proved no prepare was
                                        # attempted. Re-prime a fresh worker
                                        # at the unchanged rates, not a stale
                                        # proposal or old RTT authorization.
                                        resume_next_attempt=policy.clock()+30.
                                        notice('isolated_operating_resume',outcome='deferred',
                                               reason='evidence_freshness_expired',retry_seconds=30)
                                    else:
                                        resume_pending=False
                                else:
                                    resume_next_attempt=policy.clock()+30.
                                if resumed!=initial:
                                    commits+=sum(a!=b for a,b in zip(initial,resumed))
                                    if not stopping():
                                        resume_notice(initial,resumed)
                                    notice('isolated_operating_resume',outcome='completed' if resumed==target else 'interrupted',
                                           limit_mbps=[v/1000 for v in resumed])
                                if stopping():
                                    break
                                collector.reset_interval()
                                holds=(30.,0.) if resumed!=initial else (0.,0.)
                                client,alive=enter(stack,holds)
                                cycle=Cycle(client,policy,backend,collector,alive,
                                            observation=observation,learned_ceiling=learned_ceiling)
                                cycle.holds=holds
                                cycle.sequence=steps
                                cycle.start(minimum_counters=previous[1])
                                resumed_receipt=cycle.fresh_rotation_receipt()
                                if resumed_receipt is None or cycle.pause_receipt(initial)!=resumed_receipt:
                                    raise ValueError('Operating resume settlement changed')
                                rotations+=1
                                progress()
                try:
                    if wan_pause is not None:
                        recover_wan(stack,*wan_pause)
                        awaiting_sample=True
                        rotations+=1
                    if config_pause is not None:
                        recover_config(stack,*config_pause)
                        awaiting_sample=True
                        rotations+=1
                    if pause is not None:
                        recover_quorum(stack,*pause)
                        awaiting_sample=True
                        rotations+=1
                except StopDuringPause:
                    if not local_shutdown or not stopping():
                        raise
                    break
            cycle.client.close()
            stack.close()
            local_stop=local_shutdown and stopping()
            # Only an explicitly requested local stop can use the current
            # vendor generation. restore_clean independently verifies the
            # pinned source, native pair, exact receipt and original anchor.
            with (stop_boundary() if local_stop and stop_boundary is not None else boundary()):
                restore_clean(backend,initial,local_stop=local_stop)
                notice('restored',reason='isolated_clean_stop',limit_mbps=[v/1000 for v in initial])
            return dict(schema=1,ok=True,reason='stopped' if stopping() else 'budget',
                        samples=steps,commits=commits,gain_confirmations=gains,
                        rotations=rotations,restored=True,
                        **({'probe_transport_recovered':probe_recovered} if recover_probe_transport else {}))
    finally:
        if cycle is not None:
            cycle.close()
        else:
            policy.close()

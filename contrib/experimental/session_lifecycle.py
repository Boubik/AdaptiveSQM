"""Trusted bounded supervisor-side session lifecycle (source-only).

The caller owns the native writer lease until this function returns. No
automatic restart, replay or fallback. Faults retain the existing recovery
journal for the established guarded recovery path, outside this session.
"""
from contextlib import ExitStack, nullcontext

from broker_evidence import snapshot_fields


def restore_clean(backend,initial):
    """Restore only an orderly, fully accounted session under the writer lease.

    The normal recovery implementation remains the sole restore writer.
    No untrusted worker reason, rate or acknowledgement authorizes recovery.
    """
    p=backend.policy
    if p.closed or backend.prepared is not None or p.pending is not None:
        raise ValueError('Unresolved transaction at clean stop')
    backend.guard()
    evidence=backend.evidence()
    p.verify(evidence,p.rates,p.clock())
    live=backend.snapshot(p.rates)
    row=backend.journal(live)
    if (row['allowed']!=[list(live[1])] or
            row['initial']!=[v/1000 for v in initial]):
        raise ValueError('Clean stop recovery state changed')
    # An unconfirmed increase can be restored to the pinned session initial
    # rates, but is never accepted as a successful gain on shutdown.
    backend.ops.checked_route(p.route)
    backend.guard()
    p.verify(evidence,p.rates,p.clock())
    if backend.ops.read_recovery(backend.path)!=row:
        raise ValueError('Clean stop journal changed')
    def recovery_guard():
        backend.guard()
        if (backend.reader.sources()!=backend.reader.source or
                backend.reader.route()!=p.route):
            raise ValueError('Recovery source or route changed')
    restored=backend.ops.restore_journal(backend.path,guard=recovery_guard,expected=row)
    backend.guard()
    _,rates=snapshot_fields(backend.snapshot(initial))
    if (restored is None or tuple(restored)!=tuple(v/1000 for v in initial) or
            rates!=initial or backend.path.exists() or backend.path.is_symlink()):
        raise ValueError('Clean stop restoration not verified')
    backend.ops.checked_route(p.route)


def run(cycle,*,count,stopping,wait,publish,progress):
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
        cycle.start()
        cycle.alive=alive
        for _ in range(count):
            if stopping():
                break
            wait()
            if stopping():
                break
            result=cycle.step()
            steps+=1
            commits+=int(result['committed'])
            gain_confirmations+=int(result['gain_confirmed'])
            publish(result)
            progress()
        # No worker receives any more requests. Close its IPC before
        # recovery; the independent writer lease remains held.
        cycle.client.close()
        restore_clean(cycle.backend,initial)
        return dict(schema=1,ok=True,reason='stopped' if stopping() else 'budget',
                    samples=steps,commits=commits,gain_confirmations=gain_confirmations,
                    restored=True)
    finally:
        cycle.close()


def run_rotating(policy,backend,collector,worker,*,count,stopping,wait,publish,progress,
                 worker_budget=3600,rotate_at=3500,boundary=nullcontext):
    """Experimental broker run with finite worker epochs; None means until stopped.

    worker(rates,holds,budget) is a trusted context-manager factory yielding
    (client,alive). No worker state deserialization, no replay of old samples
    or writes. The original journal and writer lease span every rotation.
    A fault is terminal; no automatic recovery or replacement of a dead worker.
    """
    from regulation_cycle import Cycle
    if ((count is not None and (type(count) is not int or not 1<=count<=86400)) or
            type(worker_budget) is not int or not 13<=worker_budget<=3600 or
            type(rotate_at) is not int or not 1<=rotate_at<=worker_budget-12):
        raise ValueError('Invalid rotation budget')
    initial=policy.rates
    cycle=None
    steps=commits=gains=rotations=0

    def enter(stack,holds):
        client,alive=stack.enter_context(worker(list(policy.rates),holds,worker_budget))
        def checked():
            if stopping():
                raise ValueError('Session stop requested before dispatch')
            alive()
        return client,checked

    try:
        with ExitStack() as stack:
            client,alive=enter(stack,(0.,0.))
            cycle=Cycle(client,policy,backend,collector,alive)
            with boundary():
                cycle.start()
            while count is None or steps<count:
                if stopping():
                    break
                if cycle.client.sequence>=rotate_at:
                    with boundary():
                        receipt=cycle.rotation_receipt()
                        if receipt is not None:
                            holds=cycle.rotation_holds()
                            cycle.client.close()
                            # Reap the old process before starting the next.
                            stack.close()
                            if stopping():
                                break
                            client,alive=enter(stack,holds)
                            cycle.replace_worker(client,alive,receipt,holds)
                            rotations+=1
                        elif cycle.client.sequence>=worker_budget-1:
                            raise ValueError('No safe worker rotation boundary')
                wait()
                if stopping():
                    break
                with boundary():
                    row=cycle.step()
                    steps+=1
                    commits+=int(row['committed'])
                    gains+=int(row['gain_confirmed'])
                    publish(row)
                    progress()
            cycle.client.close()
            stack.close()
            with boundary():
                restore_clean(backend,initial)
            return dict(schema=1,ok=True,reason='stopped' if stopping() else 'budget',
                        samples=steps,commits=commits,gain_confirmations=gains,
                        rotations=rotations,restored=True)
    finally:
        if cycle is not None:
            cycle.close()
        else:
            policy.close()

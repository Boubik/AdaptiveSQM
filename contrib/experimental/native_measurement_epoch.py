"""Explicit laboratory ownership of a native counter/echo pair.

No service selector, automatic rebind, rate writes or persistent state.
The caller holds the lifecycle and independent vendor/route/shaper guard.
"""
from contextlib import contextmanager, ExitStack

from native_library import CounterEpochOwner, counter_epoch_owner
from native_echo import finite_echo_factory
from trusted_measurements import MeasurementSources


class EpochStack(ExitStack):
    """Do not reuse a library owner after uncertain source teardown."""
    def __init__(self,owner):
        super().__init__()
        self.owner=owner

    def __exit__(self,*exc):
        try:
            return super().__exit__(*exc)
        except BaseException:
            self.owner.retire()
            raise


@contextmanager
def measurement_epoch(owner,interface,names,local,observe_local,cli,guard):
    """Open fresh paired sources, sharing only the owner's counter library.

    One terminal failure invalidates both sources' public callbacks.
    A subsequent epoch requires explicit caller authorization and a
    newly pinned local address. No calibration or interval is inherited.
    """
    if (type(owner) is not CounterEpochOwner or
            not all(callable(v) for v in (observe_local,cli,guard))):
        raise ValueError('Invalid native measurement epoch')
    def check():
        owner.check()
        guard()
        owner.check()
    check()
    with EpochStack(owner) as stack:
        counter=stack.enter_context(owner.epoch(interface,cli,check))
        factory=finite_echo_factory(local,observe_local)
        echo=stack.enter_context(factory(interface,names,check))
        pair=None
        def invoke(read):
            try:
                pair.require_open()
                check()
                if counter.closed:
                    raise ValueError('Native counter epoch retired')
                value=read()
                check()
                pair.require_open()
                if counter.closed:
                    raise ValueError('Native counter epoch retired')
                return value
            except BaseException:
                pair.retire()
                counter.retire()
                raise
        def read_counter():
            return invoke(counter)
        def read_echo():
            return invoke(echo)
        def provenance():
            return invoke(lambda:counter.last_bracketed)
        pair=MeasurementSources(read_counter,read_echo,
                                counter_bracketed=provenance)
        try:
            check()
            yield pair
            if not pair.closed:
                check()
        finally:
            pair.retire()
            counter.retire()


def finite_pair_factory(source,expected_digest,observe_local):
    """Single-use adapter for the explicit finite rotating broker trial.

    Resolve the local IPv4 address under the supplied trusted guard.
    The same phase-aware guard remains bound throughout the experiment.
    No installed entry uses this factory.
    """
    if not callable(observe_local):
        raise ValueError('Invalid native pair address observer')
    used=False
    @contextmanager
    def open_pair(interface,names,cli,guard):
        nonlocal used
        if used:
            raise ValueError('Native pair factory already consumed')
        used=True
        guard()
        local=observe_local(interface)
        guard()
        with counter_epoch_owner(source,expected_digest,guard,max_epochs=1) as owner:
            with measurement_epoch(owner,interface,names,local,observe_local,cli,guard) as pair:
                yield pair
    return open_pair

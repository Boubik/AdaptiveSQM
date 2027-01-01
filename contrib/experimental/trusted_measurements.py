"""Root-side measurement collection; no worker input, writes or telemetry reads.

The caller supplies trusted native operations and pins the source/route/shaper
epoch. Counter intervals never intentionally cross an owned bandwidth write.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from bisect import bisect_left, insort
from copy import deepcopy
import hashlib
import errno
from dataclasses import dataclass
import math
import subprocess

from broker_evidence import fingerprint,snapshot_fields
from broker_policy import Evidence,integer,token,MAX_KBIT,CounterEpochFault,ProbeEpochFault,ProbeBufferFault


class MeasurementSources:
    """One owned source pair; no cross-source retry or writable operations.

    CLI failures retain their existing caller-level recovery semantics.
    A typed native source fault retires both adapters' access paths and
    discards collector calibration immediately. A retired pair cannot be
    used by a stale Collector or a surviving callback.
    """
    def __init__(self,counters,probes,*,verified_counters=None):
        if (not callable(counters) or not callable(probes) or
                (verified_counters is not None and not callable(verified_counters))):
            raise ValueError('Invalid trusted measurement sources')
        self._counters,self._probes=counters,probes
        self._verified_counters=verified_counters
        self.closed=False
        self._collector=None

    def require_open(self):
        if self.closed:
            raise ValueError('Measurement sources retired')

    def _invoke(self,source):
        self.require_open()
        try:
            return source()
        except (CounterEpochFault,ProbeEpochFault):
            # Neither half of a failed native epoch may be used again.
            # The owning context still closes actual transport resources.
            self.retire()
            raise

    def counters(self):
        return self._invoke(self._counters)

    def verified_counters(self):
        return self._invoke(self._counters if self._verified_counters is None else self._verified_counters)

    def probes(self):
        return self._invoke(self._probes)

    def collector(self,reader,identity,route,floors,**options):
        self.require_open()
        if self._collector is not None:
            raise ValueError('Measurement sources already bound')
        self._collector=Collector(reader,self.counters,self.probes,identity,route,floors,
            verified_counters=self.verified_counters if self._verified_counters is not None else None,**options)
        return self._collector

    def retire(self):
        if self.closed:
            return
        self.closed=True
        collector,self._collector=self._collector,None
        self._counters=self._probes=self._verified_counters=None
        if collector is not None:
            collector.retire()


@contextmanager
def owned_sources(counters,probes,*,verified_counters=None):
    sources=MeasurementSources(counters,probes,verified_counters=verified_counters)
    try:
        yield sources
    finally:
        sources.retire()


@contextmanager
def cli_sources(counters,targets,ping):
    # Freeze the exact trusted targets for this source epoch. No pool
    # is created by a native source pair.
    if (type(targets) is not tuple or len(targets)!=3 or
            any(type(v) is not str for v in targets) or len(set(targets))!=3 or
            not callable(counters) or not callable(ping)):
        raise ValueError('Invalid CLI measurement source')
    with ThreadPoolExecutor(max_workers=3) as pool:
        with owned_sources(counters,lambda:tuple(pool.map(ping,targets))) as sources:
            yield sources


class PinnedPersistent:
    """Reuse a parsed shaper projection only for freshly read, pinned bytes.

    No TTL, stat-only cache, or unverified XML. A mismatch or failed read
    permanently invalidates this instance. The trusted caller supplies the
    config digest from full identity verification.
    """
    def __init__(self,read_config,parse,expected_digest,limit):
        if not token(expected_digest) or type(limit) is not int or limit<=0:
            raise ValueError('Invalid trusted persistent projection')
        self.read_config,self.parse=read_config,parse
        self.expected_digest,self.limit=expected_digest,limit
        self.projection=None
        self.closed=False

    def read(self):
        if self.closed:
            raise ValueError('Persistent projection invalidated')
        try:
            data=self.read_config()
            if (type(data) is not bytes or not 0<len(data)<=self.limit or
                    hashlib.sha256(data).hexdigest()!=self.expected_digest):
                raise ValueError('Pinned configuration changed')
            if self.projection is None:
                self.projection=self.parse(data)
                if type(self.projection) is not dict:
                    raise ValueError('Invalid persistent projection')
            # Callers cannot mutate the cache and thereby change validation.
            return deepcopy(self.projection)
        except BaseException:
            self.closed=True
            self.projection=None
            raise


@dataclass(frozen=True)
class IdleObservation:
    """Local telemetry, deliberately NOT broker write Evidence."""
    identity: str
    route: str
    rates: tuple
    measured_at: float
    quorum: bool


@dataclass(frozen=True)
class LowDemandObservation:
    """Local sub-threshold traffic, never broker write evidence."""
    identity: str
    route: str
    rates: tuple
    measured_at: float
    quorum: bool


IDLE_RECHECK_SECONDS=30.
BASELINE_REFRESH_MIN_SECONDS=10.
BASELINE_REFRESH_DROP_MS=2.


@dataclass(frozen=True)
class Measurement:
    evidence: Evidence | IdleObservation | LowDemandObservation
    traffic: tuple
    raw: float | None
    delay: float | None
    ready: bool
    quality: bool
    replies: tuple | None = None

    def frame(self,sequence,origin):
        return dict(schema=1,kind='sample',sequence=sequence,
                    at=self.evidence.measured_at-origin,
                    rates=list(self.evidence.rates),traffic=list(self.traffic),
                    raw=self.raw,delay=self.delay,ready=self.ready,
                    quality=self.quality,quorum=self.evidence.quorum)


class CounterTimingFault(ValueError):
    """Trusted timing discontinuity with a nonregressing local endpoint.

    Counters are only a minimum for the next prime, not a traffic sample.
    """
    def __init__(self,message,counters):
        if (type(counters) is not tuple or len(counters)!=2 or
                not all(integer(v,0,2**64-1) for v in counters)):
            raise ValueError('Invalid timing fault counters')
        super().__init__(message)
        self.counters=counters


class ProbeTransportBoundary(ProbeEpochFault):
    """Strict local poll, verified counter endpoint, transient buffer fault."""
    def __init__(self,counters):
        if (type(counters) is not tuple or len(counters)!=2 or
                not all(integer(v,0,2**64-1) for v in counters)):
            raise ValueError('Invalid probe fault counters')
        super().__init__('echo_transport')
        self.counters=counters


class RouteEpochChanged(ValueError):
    """A valid new route fingerprint, not a malformed or unavailable route."""


class ProbeQuorumFault(ValueError):
    """Only a validated, bracketed local probe set can signal this fault."""
    def __init__(self,counters):
        super().__init__('Measurement quorum unavailable')
        self.counters=counters


class BaselineWindow:
    """Bounded FIFO plus sorted values; exactly the previous 20th percentile.

    All mutations are local to the trusted collector. Preserve duplicates
    and eviction order without re-sorting hundreds of RTTs every sample.
    """
    def __init__(self,maxlen=600):
        if type(maxlen) is not int or not 1<=maxlen<=600:
            raise ValueError('Invalid baseline window size')
        self.maxlen=maxlen
        self._values=deque()
        self._ordered=[]
        self._percentile=None

    def __len__(self):
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def append(self,value):
        if type(value) not in (int,float) or not 0<=value<=60000 or not math.isfinite(value):
            raise ValueError('Invalid baseline RTT')
        if len(self._values)==self.maxlen:
            old=self._values.popleft()
            self._ordered.pop(bisect_left(self._ordered,old))
        self._values.append(value)
        insort(self._ordered,value)
        self._percentile=None

    def extend(self,values):
        for value in values:
            self.append(value)

    def clear(self):
        self._values.clear()
        self._ordered.clear()
        self._percentile=None

    def percentile(self):
        if self._percentile is None:
            self._percentile=self._ordered[int(.2*(len(self._ordered)-1))]
        return self._percentile


def valid_reply(value):
    # The closed range also rejects infinities and NaN.
    return value is None or (type(value) in (int,float) and 0<=value<=60000)


def median_three(a,b,c):
    # Finite RTTs only. Three comparisons without allocating a sorted copy.
    if a>b:
        a,b=b,a
    return b if c>=b else (a if c<a else c)


# Private sentinel for a discarded native-to-CLI transition, never a worker frame.
LIGHT_REPRIMED=object()


class Collector:
    """Bracket each counter/RTT acquisition with fixed source and native state.

    Baseline is learned locally from idle traffic, never from worker telemetry.
    The extra snapshots are conservative and must be benchmarked before use.
    Quorum loss never produces a measurement or authorizes a write.
    """
    def __init__(self,reader,counters,probes,identity,route,floors,*,compact_poll=False,
                 lean_idle=False,lean_demand=False,verified_counters=None):
        if (not token(identity) or not token(route) or type(floors) is not tuple or
                len(floors)!=2 or not all(integer(v,1,MAX_KBIT) for v in floors)):
            raise ValueError('Invalid trusted measurement epoch')
        if (type(compact_poll) is not bool or type(lean_idle) is not bool or
                type(lean_demand) is not bool or (lean_demand and not lean_idle)):
            raise ValueError('Invalid measurement route policy')
        self.periodic_cli=False
        self.compact_poll=compact_poll
        self.lean_idle=lean_idle
        self.lean_demand=lean_demand
        self.transition_end=None
        self.route_transition=None
        self.last_full=None
        self.was_idle=False
        self.was_low_demand=False
        self.baseline_hints=[0,0,0]
        if verified_counters is not None and not callable(verified_counters):
            raise ValueError('Invalid verified counter source')
        self.verified_counters=verified_counters
        self.reader,self.counters,self.probes=reader,counters,probes
        self.identity,self.route,self.floors=identity,route,floors
        self._limits_key=None
        self._verified_identity=None
        self.clock=reader.clock
        self.previous=None
        self.retired=False
        self.baseline=[BaselineWindow() for _ in range(3)]
        self.reference_updates=0
        self.on_reference_discard=None
        self.recent=deque(maxlen=3)
        self.quality=deque(maxlen=5)
        self.native_light=None
        self.recovery=None
        self.native_tail=False

    def require_open(self):
        if self.retired:
            raise ValueError('Measurement epoch retired')

    def retire(self):
        """Permanently discard calibration before changing measurement sources."""
        if not self.retired:
            self.discard_calibration(notify=False)
            self.retired=True
        self.counters=self.probes=self.verified_counters=None

    def reset_interval(self):
        """Drop all interval/quality history, not the trusted idle RTT reference.

        Only the lifecycle may retain a baseline across a discontinuity,
        after independently proving the same measurement epoch. No cached
        sample, counter delta, gain evidence or worker state is retained.
        """
        self.require_open()
        self.previous=None
        self.native_tail=False
        self.transition_end=None
        self.route_transition=None
        self.last_full=None
        self.was_idle=False
        self.was_low_demand=False
        self.baseline_hints=[0,0,0]
        self.recent.clear()
        self.quality.clear()

    def discard_calibration(self,*,notify=True):
        """Do not use any pre-discontinuity sample or RTT calibration."""
        # Normal retirement clears RAM but does not invalidate a checkpoint.
        self.reset_interval()
        for baseline in self.baseline:
            baseline.clear()
        self.reference_updates=0
        if notify and self.on_reference_discard is not None:
            self.on_reference_discard()

    def restore_reference(self,windows):
        """Install validated idle samples only into an unused local collector."""
        self.require_open()
        if (self.previous is not None or any(self.baseline) or self.reference_updates or
                type(windows) is not list or len(windows)!=3 or
                any(type(v) is not list or len(v)>600 for v in windows) or
                sum(len(v)>=15 for v in windows)<2):
            raise ValueError('Invalid cached idle reference')
        restored=[BaselineWindow() for _ in range(3)]
        for target,values in zip(restored,windows):
            target.extend(values)
        self.reset_interval()
        self.baseline=restored

    def calibrated_reference(self):
        self.require_open()
        return sum(len(b)>=15 for b in self.baseline)>=2

    def state(self,rates):
        # Strict standalone observation, also used by recovery/prime.
        self.require_open()
        return self._state(rates,route_before=True,route_after=True)

    def _state(self,rates,*,route_before,route_after,load_adapter=None,renew_streak=0,paired_exit=False):
        self.require_open()
        r=self.reader
        if r.sources()!=r.source:
            raise ValueError('Measurement source or route changed')
        if route_before:
            self.check_route()
        if renew_streak:
            live=load_adapter.measurement_snapshot(r,rates,renew_streak=renew_streak,paired_exit=paired_exit)
        else:
            live=r.snapshot() if load_adapter is None else load_adapter.measurement_snapshot(r,rates)
        if load_adapter is not None and live is None:
            return False
        signature,observed=snapshot_fields(live)
        # Recompute the snapshot signature on every read. Only skip the
        # outer JSON encoding and digest for the exact same three tokens.
        key=(r.source,signature,self.identity)
        if observed!=rates or (key!=self._verified_identity and fingerprint([r.source,signature])!=self.identity):
            raise ValueError('Measurement shaper epoch changed')
        if route_after:
            self.check_route()
        if r.sources()!=r.source:
            raise ValueError('Measurement source or route changed during snapshot')
        self._verified_identity=key

    def check_route(self):
        self.require_open()
        observed=self.reader.route()
        if not token(observed):
            raise ValueError('Invalid route evidence')
        if observed!=self.route:
            raise RouteEpochChanged('Verified route fingerprint changed')

    def read_counters(self,*,verify=False):
        self.require_open()
        if type(verify) is not bool:
            raise ValueError('Invalid counter verification policy')
        values=(self.verified_counters if verify and self.verified_counters is not None else self.counters)()
        if (type(values) is not tuple or len(values)!=2 or
                not integer(values[0],0,2**64-1) or not integer(values[1],0,2**64-1)):
            raise ValueError('Invalid interface counters')
        return values

    def probe_replies(self):
        self.require_open()
        replies=self.probes()
        if (type(replies) is not tuple or len(replies)!=3 or
                not valid_reply(replies[0]) or not valid_reply(replies[1]) or not valid_reply(replies[2])):
            raise ValueError('Invalid trusted probe replies')
        return replies

    def quorum_check(self,rates,previous_counters):
        """Read-only recovery observation; no sample or policy evidence."""
        self.require_open()
        start=self.clock()
        self.state(rates)
        counters=self.read_counters(verify=True)
        # A caller in an explicitly no-write WAN pause may start a new
        # counter epoch. Never use these counters as a throughput sample.
        if previous_counters is not None and any(a<b for a,b in zip(counters,previous_counters)):
            raise ValueError('Counter regressed during quorum pause')
        replies=self.probe_replies()
        self.state(rates)
        if not 0<=self.clock()-start<=2:
            raise ValueError('Measurement collection deadline exceeded')
        return sum(v is not None for v in replies)>=2,counters

    def prime(self,rates,*,minimum_counters=None,after_commit=False):
        """Start a new rate interval after commit; retain RTT calibration."""
        self.require_open()
        # Include any synchronous CLI/native renewal in the two-second deadline.
        start=self.clock()
        adapter=self.prime_adapter(self) if after_commit and minimum_counters is not None else None
        prior_full=self.last_full
        if self.native_tail:
            self.recent.clear()
            self.quality.clear()
        self.previous=None
        self.native_tail=False
        self.transition_end=None
        self.route_transition=None
        self.last_full=None
        self.was_idle=False
        self.was_low_demand=False
        self.baseline_hints=[0,0,0]
        # No change to authorization or write readback. Only after a
        # settled commit, start a new measured counter epoch. Both outer
        # route checks remain. Pair the CLI shaper inventory with
        # new kernel reads and the netstat endpoint with two direct reads.
        if adapter is None:
            self.state(rates)
            counters=self.read_counters(verify=True)
        else:
            adapter.load_streak=0
            adapter.last_load_end=None
            # A settled paired commit just verified the complete CLI route.
            # Re-read native IPv4/peer/index and all paths before the full
            # shaper inventory. Retain the independent exit CLI triplet.
            direct=getattr(self,'compact_commit',False) is True
            if direct and (adapter is not self.native_light or not adapter.load_route(False)):
                raise ValueError('Post-commit opening route mismatch')
            if (self._state(rates,route_before=not direct,route_after=False,
                            load_adapter=adapter,renew_streak=1) is False or
                    not adapter.load_route(False)):
                raise ValueError('Post-commit entry mismatch')
            counters=adapter.periodic_reference(minimum_counters)
            if counters is None:
                raise ValueError('Post-commit counter mismatch')
        if minimum_counters is not None:
            if (type(minimum_counters) is not tuple or len(minimum_counters)!=2 or
                    not all(integer(v,0,2**64-1) for v in minimum_counters)):
                raise ValueError('Invalid counter prime minimum')
            if any(a<b for a,b in zip(counters,minimum_counters)):
                raise ValueError('Counter regressed during reprime')
        at=self.clock()
        if adapter is None:
            self.state(rates)
        elif (adapter is not self.native_light or not adapter.load_route(False) or
              self._state(rates,route_before=False,route_after=True,load_adapter=adapter,
                          renew_streak=1,paired_exit=True) is False):
            raise ValueError('Post-commit exit mismatch')
        end=self.clock()
        if not 0<=at-start<=end-start<=2:
            raise ValueError('Counter prime deadline exceeded')
        if adapter is not None:
            # Keep the original deadline. A pending gain always forces
            # independent CLI exit checks and cannot become telemetry.
            self.last_full=prior_full  # A write never postpones the periodic full poll.
            self.operation_stats['paired_primes']+=1
        self.previous=(at,counters,rates)
        self.paired_entry=(self.previous,adapter,at,0,False) if adapter is not None else None
        self.native_tail=False

    def transition_ready(self):
        adapter=self.native_light
        return (self.native_tail and self.compact_poll and adapter is not None and
                adapter.load_enabled is True and not adapter.closed and
                adapter.validate is False and adapter.echo is not None)

    def reject_load(self,rates,old):
        # No worker dispatch or gain history for an incomplete native bracket.
        self.reset_interval()
        self.prime(rates,minimum_counters=old)
        return LIGHT_REPRIMED

    def poll(self,rates,*,force_full=False,previous_bracketed=True):
        self.require_open()
        if type(previous_bracketed) is not bool or (not previous_bracketed and
                (self.verified_counters is None or force_full)):
            raise ValueError('Invalid counter transition policy')
        if self.previous is None:
            raise ValueError('Measurement counter epoch not primed')
        start=self.clock()
        # One use only, including after any error. This timestamp can
        # select fresh route brackets, never a single snapshot or delta.
        transition_end,self.transition_end=self.transition_end,None
        route_transition,self.route_transition=self.route_transition,None
        renew_gain=direct_gain=paired_gain=False
        cascade=getattr(self,"paired_return",False) is True
        paired,self.paired_entry=getattr(self,'paired_entry',None),None
        old_at,old,rates_before=self.previous
        if self.recovery is not None and self.recovery.tick(rates,old,
                not force_full and not self.native_tail and rates==rates_before and previous_bracketed):
            return LIGHT_REPRIMED
        # Only already calibrated, settled, low-load intervals are eligible.
        # The tentative read is never used as an authoritative busy sample.
        refresh=(self.lean_demand and self.was_idle and self.last_full is not None and
                 start-self.last_full>=BASELINE_REFRESH_MIN_SECONDS and
                 2 in self.baseline_hints)
        light=(self.lean_idle and not force_full and not refresh and
               (self.was_idle or self.was_low_demand) and
               self.last_full is not None and 0<=start-self.last_full<IDLE_RECHECK_SECONDS and
               rates==rates_before)
        native=self.native_light if light else None
        if native is not None and native.closed:
            native=None
        if native is not None:
            counters=native.read(old)
            if counters is None:
                # A failed optional read cannot authorize a telemetry interval.
                light=False
        if light:
            try:
                if native is None:
                    counters=self.read_counters()
            except (CounterEpochFault,ProbeEpochFault):
                # The owned native pair is already retired. Do not mask
                # terminal provenance with a second Collector observation.
                raise
            except (ValueError,OSError,subprocess.SubprocessError):
                # Only the original strict observation can classify an actual
                # missing WAN/route transition. Do not mask counter errors.
                self.state(rates)
                raise
            at=self.clock()
            gap=at-old_at
            light=.5<=gap<=2.5 and counters[0]>=old[0] and counters[1]>=old[1]
            if light:
                tentative=((counters[0]-old[0])*8/1e6/gap,(counters[1]-old[1])*8/1e6/gap)
                tentative_idle=self.idle_traffic(tentative,rates)
                light=(tentative_idle or
                       (self.lean_demand and self.low_demand_traffic(tentative,rates)))
            if not light and (counters[0]<old[0] or counters[1]<old[1]):
                self.state(rates)
                self.previous=None
                raise ValueError('Counter epoch changed or measurement gap: counter_regressed')
        # In the lean runtime a settled, already calibrated active sample
        # needs one current native snapshot, not two. The writer lease and
        # vendor shared lock span this read-only cycle. Full transaction,
        # pending gain and periodic idle validation stay strict. Calibration
        # still needs two snapshots and independent CLI counters and echo.
        single=(self.lean_idle and not force_full and not light and not self.was_idle and
                not self.was_low_demand and
                ((len(self.baseline[0])>=15)+(len(self.baseline[1])>=15)+(len(self.baseline[2])>=15))>=2 and
                self.last_full is not None and 0<=start-self.last_full<IDLE_RECHECK_SECONDS)
        load=(single and not self.native_tail and self.native_light is not None and
              not self.native_light.closed and self.native_light.load_enabled is True)
        # A long window includes both endpoints of the previous periodic
        # poll. At one-second cadence its 30-read budget can expire one
        # sample before the next poll. Bring the full poll forward instead
        # of doing back-to-back CLI reads. Never delay a mandatory poll.
        align=(load and self.compact_poll and start-self.last_full>=IDLE_RECHECK_SECONDS-1
               and self.native_light.load_streak>=24 and self.native_light.sparse is True
               and self.native_light.window is not None and self.native_light.window.long_window
               and self.native_light.window.left==0)
        # Bring the periodic pair forward when the independent rule
        # budget runs out just before a sustained full check. No extra
        # lifetime or reads are granted to the last reference.
        if (load and self.compact_poll and start-self.last_full>=IDLE_RECHECK_SECONDS-3 and
                self.native_light.load_streak>=16 and self.native_light.sparse is True and
                self.native_light.window is not None and self.native_light.window.left==0 and
                self.native_light.renewable_shaper() and not self.native_light.force_parity and
                (self.recovery is None or self.recovery.stage is None)):
            align=True
        # Expiry of the first extended reference can precede the
        # scheduled pair by one or two cycles. Pair at expiry rather
        # than paying for that CLI triplet and then another one.
        if (load and not align and self.periodic_cli is True and self.compact_poll and
                self.verified_counters is None and previous_bracketed and
                start-self.last_full>=IDLE_RECHECK_SECONDS-3 and
                self.native_light.load_streak>=22 and self.native_light.sparse is True and
                self.native_light.native_address and not self.native_light.force_parity and
                self.native_light.window is not None and not self.native_light.window.long_window and
                self.native_light.window.checked_at is not None and
                start-self.native_light.window.checked_at>=20 and
                self.native_light.route_matches>=3 and self.native_light.renewable_shaper() and
                (self.recovery is None or self.recovery.stage is None)):
            align=True
        # A slightly slow clock cadence can place a mandatory indexed
        # counter check one tick before the full pair. Bring the entire
        # pair forward instead. Never extend the ten-second endpoint.
        if (load and not align and self.periodic_cli is True and self.compact_poll and
                self.verified_counters is None and start-self.last_full>=IDLE_RECHECK_SECONDS-2 and
                self.native_light.load_streak>=60 and self.native_light.native_address and
                self.native_light.bounded_routes() is True and self.native_light.window.long_window and
                self.native_light.reference_at is not None and
                9.5<=start-self.native_light.reference_at<10 and
                self.native_light.renewable_shaper() and previous_bracketed):
            # A slow fused poll with enough spare reads is already covered
            # by the final half-second of the paired counter budget. Let
            # begin_load enforce its own deadlines and read fresh evidence.
            a=self.native_light
            route_age=None if a.route_reference is None else start-a.route_reference
            covered=(route_age is not None and 28<=route_age<30 and
                     a.window.paired_credit==1 and a.window.left>=2 and
                     a.since_reference<=6 and a.entry_count<29 and
                     rates==rates_before and a.last_load_end is not None and
                     0<=start-a.last_load_end<=2.5)
            align=((route_age is not None and route_age>=30) or
                   (start-self.last_full>=IDLE_RECHECK_SECONDS-1.25 and not covered))
        if align:
            single=load=False
        # Keep both snapshots. An already anchored fast reader can bracket
        # them with new kernel lookups. Prime, forced polls and writes stay CLI.
        adapter=self.native_light
        follow=(transition_end is not None and not force_full and previous_bracketed and not self.native_tail
            and self.last_full is None and 0<=start-transition_end<=start-old_at<=2.5
            and adapter is not None and not adapter.closed and adapter.load_enabled is True
            and not adapter.force_parity and adapter.anchored_shaper())
        # A mixed poll can exhaust shaper credit while its WAN is still
        # verified. Permit two fresh native route reads only on the next
        # poll. Neither shaper snapshot nor any counter is carried across.
        route_only=(route_transition is not None and not follow and previous_bracketed
            and self.last_full is None and not self.native_tail and adapter is not None
            and route_transition[0] is adapter and 0<=start-route_transition[1]<=start-old_at<=2.5
            and not adapter.closed and adapter.native_address and adapter.ip is not None
            and adapter.local==adapter.ip and adapter.echo is not None and not adapter.validate
            and adapter.bounded_routes() is True and adapter.route_reference is not None
            and 0<=start-adapter.route_reference<20)
        native_boundary=(self.compact_poll and not light and not single and not force_full
            and adapter is not None and not adapter.closed and adapter.sparse is True
            and adapter.load_enabled is True and adapter.address_anchor is not None
            and adapter.route_reference is not None and rates==rates_before
            and (self.last_full is not None or follow or route_only))
        # Only the final idle calibration samples of a new fast session.
        # Pair each compulsory CLI entry with a fresh native read. Never
        # borrow an endpoint from a previous calibration interval.
        calibrating=(not native_boundary and not light and not single and
            self.periodic_cli is True and self.compact_poll and not force_full and
            self.verified_counters is None and previous_bracketed and not self.native_tail and
            self.last_full is not None and rates==rates_before and adapter is not None and
            not adapter.closed and adapter.sparse is True and adapter.rounds==0 and
            adapter.load_enabled is True and adapter.native_address and not adapter.force_parity and
            adapter.window is not None and adapter.window.shaper is not None and
            not adapter.window.primed and adapter.window.left==0 and adapter.route_matches==0 and
            adapter.route_reference is None and adapter.address_at is None and
            0<=start-self.last_full<=2.5 and
            (adapter.recovery is None or adapter.recovery.stage is None) and
            len(self.quality)==5 and not any(self.quality) and
            all(5<=len(window)<15 for window in self.baseline))
        # A periodic two-snapshot check interrupts the fast path even
        # under continuous demand. Carry only the streak count, never an
        # observation or an expiry. Restore after a complete healthy poll.
        carry=0
        if load and rates!=rates_before:
            adapter.load_streak=0
        if adapter is not None and not load:
            if (native_boundary and self.last_full is not None and not self.native_tail and not self.was_idle and
                    not self.was_low_demand and previous_bracketed and
                    (align or start-self.last_full>=IDLE_RECHECK_SECONDS) and
                    not adapter.force_parity and adapter.last_load_end is not None and
                    0<=start-adapter.last_load_end<=2.5):
                # Slower samples may hit the mandatory 30 s boundary
                # before sixteen exits. Carry only the successful count
                # through a fresh paired poll on a fully qualified WAN.
                if (adapter.load_streak>=16 or
                        (11<=adapter.load_streak<16 and self.periodic_cli is True and
                         self.verified_counters is None and adapter.native_address and
                         adapter.bounded_routes() is True and adapter.renewable_shaper() and
                         adapter.echo is not None and adapter.ip is not None and
                         adapter.local==adapter.ip)):
                    carry=adapter.load_streak
            adapter.load_streak=0
        renew=0
        rearm=False
        fresh=mixed_follow=final_pair=False
        # A tentative quiet counter may have completed an indexed CLI
        # sandwich just as traffic rose. Consume its pending WAN check
        # here, before BOTH fresh transition boundaries. Never promote
        # the tentative counters to a full sample or forward its RTT.
        if (native_boundary and self.native_tail and native is adapter and
                previous_bracketed and counters is not None and adapter.validate is True and
                adapter.counter.last_bracketed is True and adapter.echo is not None and
                adapter.native_address and adapter.bounded_routes() is True and
                adapter.local==adapter.ip and .5<=gap<=2.5):
            if not adapter.complete_transition_check():
                return self.reject_load(rates,old)
        mixed_exit=native_boundary and self.transition_ready()
        prior_reference=adapter.window.checked_at if mixed_exit and adapter.window is not None else None
        if not light:
            # Re-read counters inside the route/source bracket on load.
            if single:
                if self.reader.sources()!=self.reader.source:
                    raise ValueError('Measurement source changed before observation')
                if not load:
                    self.check_route()
            elif self.compact_poll:
                # Bounded forced observations after a paired commit. Every
                # sample retains its independent CLI exit. Every third sample
                # requires a CLI counter and probes as well.
                paired_gain=(force_full and paired is not None and paired[0] is self.previous
                    and adapter is not None and paired[1] is adapter and previous_bracketed
                    and getattr(self,'paired_gain',False) is True and rates==rates_before
                    and .5<=start-old_at<=2 and not self.native_tail and not adapter.closed
                    and not adapter.force_parity and not adapter.validate and adapter.native_address
                    and adapter.bounded_routes() is True and adapter.anchored_shaper()
                    and adapter.window.left>=2 and 0<=start-adapter.window.checked_at<(8 if cascade else 3)
                    and (not cascade or (paired[3]<6 and 0<=start-paired[2]<7))
                    and adapter.route_reference is not None and 0<=start-adapter.route_reference<18
                    and adapter.route_matches>=3 and adapter.echo is not None and adapter.ip is not None
                    and adapter.local==adapter.ip and adapter.recovery is not None and adapter.recovery.stage is None)
                if paired_gain and not adapter.load_route(False):
                    raise ValueError('Post-prime WAN entry changed')
                if calibrating:
                    if self.reader.sources()!=self.reader.source:
                        raise ValueError('Measurement source changed during calibration')
                    if not adapter.load_route(True):
                        return self.reject_load(rates,old)
                if native_boundary:
                    if self.reader.sources()!=self.reader.source:
                        raise ValueError('Measurement source changed before observation')
                    if not adapter.boundary_route(True,prior=carry):
                        return self.reject_load(rates,old)
                # This mixed interval is discarded before controller dispatch.
                # Still require fresh entry and exit, with bounded CLI parity.
                # A cold window must start with an independent CLI triplet.
                # Pair it with native parity on this discarded interval only.
                prime_pair=(mixed_exit and previous_bracketed and not adapter.force_parity
                    and adapter.window is not None and adapter.window.shaper is not None
                    and not adapter.window.primed and adapter.window.anchor is None
                    and adapter.window.left==0 and (adapter.recovery is None or adapter.recovery.stage is None))
                fast_entry=mixed_exit and (prime_pair or adapter.anchored_shaper() or adapter.renewable_shaper())
                # On a discarded boundary bring a nearly expired mixed
                # reference forward. Only a fresh paired comparison can
                # qualify the next poll. No previous read credit survives.
                if (fast_entry and not prime_pair and previous_bracketed and
                        adapter.bounded_routes() is True and adapter.window.mixed_matches==3 and
                        not adapter.window.long_window and adapter.window.checked_at is not None and
                        10<=(age:=(checked_now:=adapter.window.clock())-adapter.window.checked_at)<25 and
                        (age>=20.5 or (age>=18.5 and adapter.fresh_burst_route(checked_now) is not True)
                         or adapter.window.left<=5 or
                         (age>=13.5 and adapter.route_reference is not None and
                          adapter.route_reference<adapter.window.checked_at) or
                         (age>=14 and adapter.window.left==6) or not adapter.anchored_shaper())):
                    adapter.window.left=0
                # At the third mixed comparison the next interval can
                # otherwise need a strict entry and a separate CLI renewal.
                # Front-load both on the discarded edge. Never carry age,
                # credit, counters or RTT over from the old reference.
                if (fast_entry and not prime_pair and previous_bracketed and
                        adapter.bounded_routes() is True and adapter.window.mixed_matches==2 and
                        not adapter.window.long_window and adapter.window.checked_at is not None and
                        9.5<=adapter.window.clock()-adapter.window.checked_at<20 and
                        adapter.route_reference is not None and 0<=start-adapter.route_reference<20 and
                        adapter.echo is not None and adapter.local==adapter.ip):
                    adapter.window.left=0
                # Only the immediate successor of two checked native reads
                # may reuse a new or twice-matched mixed CLI reference.
                # Both boundaries still require fresh kernel observations.
                if follow and native_boundary:
                    fresh=adapter.fresh_transition_reference(transition_end)
                    mixed_follow=not fresh and adapter.mixed_transition_reference(transition_end)
                    fast_entry=fresh or mixed_follow
                # A single quiet full observation can be followed by an
                # immediate spike. Keep both live boundaries and the strict
                # endpoint. Never reuse this tier for telemetry tails or
                # periodic, forced, cold or recovering observations.
                if (native_boundary and native is adapter and not self.native_tail and
                        previous_bracketed and not refresh and not adapter.force_parity and
                        adapter.validate is False and
                        adapter.native_address and adapter.bounded_routes() is True and
                        adapter.window.mixed_matches>=2 and counters is not None and .5<=gap<=2.5):
                    w=adapter.window
                    # At the third mixed comparison the CLI entry would
                    # otherwise be independent of the next native renewal.
                    # Discard remaining credit and require fresh CLI parity.
                    if (w.mixed_matches==2 and not w.long_window and
                            w.checked_at is not None and 10<=start-w.checked_at<20 and
                            adapter.renewable_shaper() and adapter.echo is not None and
                            adapter.local==adapter.ip and adapter.route_reference is not None and
                            0<=start-adapter.route_reference<10 and
                            (adapter.recovery is None or adapter.recovery.stage is None)):
                        w.left=0
                        fast_entry=True
                    elif w.mixed_matches==3 and w.left>=2 and adapter.anchored_shaper():
                        fast_entry=True
                    # A one-poll dip can spend the final two existing
                    # reads. Keep the 25s mixed deadline, and require a
                    # strict exit if either clock runs past this short tier.
                    elif (w.left==2 and w.anchor is not None and adapter.ip is not None and
                          adapter.burst_window(start) is True and
                          w.checked_at is not None and 15<=start-w.checked_at<17
                          and adapter.entry_count<18 and adapter.route_reference is not None
                          and 0<=start-adapter.route_reference<18
                          and adapter.echo is not None and adapter.local==adapter.ip):
                        final_pair=fast_entry=True
                    # Short budget or stale anchor after a one-poll dip.
                    # Pair an independent CLI triplet with the new entry.
                    elif (adapter.renewable_shaper() and
                          adapter.burst_window(start) is True and
                          adapter.echo is not None and adapter.local==adapter.ip and
                          (adapter.recovery is None or adapter.recovery.stage is None)):
                        # Retire remaining credit. observe() must establish
                        # parity before either edge can use the new epoch.
                        w.left=0
                        fast_entry=True
                # A discarded transition may consume the last shaper read.
                # On its immediate successor pair a compulsory CLI triplet
                # with fresh kernel reads. No old credit or RTT survives.
                if (route_only and native_boundary and self.periodic_cli is True and
                        self.verified_counters is None and adapter.window.mixed_matches in (1,2) and
                        not adapter.window.long_window and adapter.renewable_shaper() and
                        adapter.bounded_routes() is True):
                    adapter.window.left=0
                    rearm=fast_entry=True
                # Combine the mandatory periodic CLI entry and native parity
                # only after uninterrupted verified load. No extra entry on
                # prime, mixed telemetry, forced checks or quarantined paths.
                renew=carry if carry and not mixed_exit and adapter.renewable_shaper() else 0
                # Zero remaining observations mandates a fresh paired entry.
                if calibrating:
                    fast_entry=True
                if self._state(rates,route_before=not (native_boundary or calibrating or paired_gain),route_after=False,
                               load_adapter=adapter if fast_entry or renew or paired_gain else None,
                               renew_streak=renew) is False:
                    return self.reject_load(rates,old)
            else:
                self.state(rates)
            # Only a new indexed CLI comparison on the third observation
            # can open a second pair. Never extend the original parity age.
            renew_gain=(paired_gain and cascade and paired[3]==2 and
                        self.periodic_cli is True and self.verified_counters is None and
                        adapter.counter.index==adapter.route_index and
                        all(len(b)>=15 for b in self.baseline))
            direct_gain=(paired_gain and cascade and
                         (paired[3]<2 or (paired[3] in (3,4) and paired[4])) and
                         adapter.counter.index==adapter.route_index and
                         adapter.counter.last_parity_at is not None and
                         0<=start-adapter.counter.last_parity_at<3 and
                         all(len(b)>=15 for b in self.baseline))
            if renew_gain:
                counters=adapter.periodic_reference(old)
                if counters is None:
                    raise ValueError('Forced counter parity changed')
            elif direct_gain:
                # Spend a new indexed read against the paired high-water
                # mark. The endpoint still enforces count and time parity.
                counters=adapter.read(old)
                if counters is None or adapter.counter.index!=adapter.route_index:
                    raise ValueError('Forced counter epoch changed')
                if adapter.counter.last_bracketed:
                    if not adapter.load_route(True):
                        raise ValueError('Forced counter route parity changed')
                    adapter.validate=False
            elif load:
                counters=self.native_light.begin_load(old,start)
                if counters is None:
                    return self.reject_load(rates,old)
            # A one-poll dip still needs an independent CLI counter.
            # Bracket that new endpoint with native reads to avoid a
            # second comparison at the next load entry. Never use the
            # tentative light counter as the busy endpoint.
            elif (self.periodic_cli is True and self.verified_counters is None and
                    ((renew>=11 and adapter.window.long_window) or
                     (native_boundary and native is adapter and fast_entry and not self.native_tail
                      and previous_bracketed and not refresh and counters is not None
                      and .5<=gap<=2.5 and adapter.window.mixed_matches==3
                      and (adapter.anchored_shaper() or (final_pair and adapter.window.left==1))
                      and adapter.echo is not None and adapter.ip is not None
                      and adapter.local==adapter.ip and adapter.counter.last_parity_at is not None
                      and 3<=start-adapter.counter.last_parity_at<10) or
                     (follow and native_boundary and fast_entry and previous_bracketed and
                      adapter.window is not None and (adapter.window.mixed_matches==3 or
                      (adapter.window.mixed_matches in (1,2) and fresh and
                       adapter.counter.last_parity_at is not None and
                       3<=start-adapter.counter.last_parity_at<=12)) and
                      adapter.anchored_shaper() and adapter.echo is not None and
                      adapter.local==adapter.ip)) and
                    adapter.bounded_routes() is True and adapter.native_address and
                    adapter.validate is False):
                # Even the first eligible mixed epoch has four successful
                # route comparisons. Pair its mandatory CLI counter with native reads
                # when the last parity is at least three seconds old on
                # a fresh follow-up. No earlier counter is reused.
                # Same CLI endpoint as the continuous CLI source, now also
                # bracketed by native counters on the selected interface.
                counters=adapter.periodic_reference(old)
                if counters is None:
                    return self.reject_load(rates,old)
            else:
                counters=self.read_counters(verify=True)
            at=self.clock()
        gap=at-old_at
        # Keep the exact fail-closed bounds; distinguish the trusted cause.
        reason=None
        if rates!=rates_before:
            reason='rate_epoch'
        elif (counters[0]<old[0] or counters[1]<old[1]):
            # Never mask a reset with an accompanying timing fault.
            reason='counter_regressed'
        elif not math.isfinite(gap) or gap<0:
            reason='invalid_interval'
        elif gap<.5:
            reason='short_interval'
        elif gap>2.5:
            reason='long_interval'
        if reason is not None:
            self.previous=None
            message='Counter epoch changed or measurement gap: '+reason
            # Only finite nonnegative timing faults with nonregressing
            # counters are candidates for a trusted session resynchronization.
            if reason in ('short_interval','long_interval') and gap<=8:
                raise CounterTimingFault(message,counters)
            raise ValueError(message)
        traffic=tentative if light else ((counters[0]-old[0])*8/1e6/gap,(counters[1]-old[1])*8/1e6/gap)
        if not (0<=traffic[0]<=100000 and 0<=traffic[1]<=100000):
            raise ValueError('Invalid measured traffic')
        try:
            if (direct_gain and not self.idle_traffic(traffic,rates)
                    and not self.low_demand_traffic(traffic,rates) and not adapter.validate):
                # Fresh matched replies for busy measurement only. Never
                # update idle calibration or satisfy the writer's quorum.
                replies=adapter.probe()
                if replies is None:
                    # Complete the strict exit then take the quorum pause.
                    # Never replay a partial transport round via ping.
                    replies=(None,None,None)
                if type(replies) is not tuple or len(replies)!=3 or not all(map(valid_reply,replies)):
                    raise ValueError('Invalid forced probe replies')
            elif load:
                replies=self.native_light.probe()
                if replies is None:
                    return self.reject_load(rates,old)
            elif not light and self.transition_ready():
                replies=self.native_light.transition_probe()
                if replies is None:
                    return self.reject_load(rates,old)
            elif light and native is not None:
                replies=native.probe()
                if replies is None:
                    # No duplicate ICMP round. Re-prime from strict CLI under
                    # the original route, identity, live rates and lease.
                    self.reset_interval()
                    self.prime(rates,minimum_counters=old)
                    return LIGHT_REPRIMED
            else:
                replies=self.probe_replies()
        except ProbeEpochFault as exc:
            # Only actual OS buffer exhaustion from a retired owned
            # strict source pair is eligible, never generic echo failures,
            # malformed data, route faults or telemetry-only endpoints.
            if (self.retired and not (self.lean_idle or self.lean_demand or self.compact_poll) and
                    type(exc) is ProbeBufferFault and isinstance(exc.__cause__,OSError) and
                    exc.__cause__.errno==errno.ENOBUFS):
                raise ProbeTransportBoundary(counters) from exc
            raise
        missing=(replies[0] is None) | ((replies[1] is None)<<1) | ((replies[2] is None)<<2)
        quorum=missing.bit_count()<=1
        if light:
            # No full shaper or route scan. Source changes still fail closed.
            # Missing quorum requires the original native route/ownership check.
            if not quorum:
                self.state(rates)
            elif self.reader.sources()!=self.reader.source:
                raise ValueError('Measurement source changed during idle observation')
        elif load:
            if not quorum:
                self.native_light.load_streak=0
            if self._state(rates,route_before=False,route_after=False,load_adapter=self.native_light) is False:
                return self.reject_load(rates,old)
            if not self.native_light.finish_load():
                return self.reject_load(rates,old)
            if not quorum:
                self.native_light.load_streak=0
            if self.reader.sources()!=self.reader.source:
                raise ValueError('Measurement source changed after native observation')
        elif single or self.compact_poll:
            # Keep the independent entry. On a healthy exit read
            # rules, queues and schedulers again via the checked window.
            # If ICMP waited past the eligible burst deadline,
            # insist on a strict exit for the reused mixed reference.
            fast_exit=native_boundary and (not route_only or rearm) and quorum and (adapter.anchored_shaper() or
                (not mixed_follow and adapter.renewable_shaper()))
            if final_pair:
                w=adapter.window
                fast_exit=(fast_exit and w.left==1 and adapter.burst_window(end_at:=w.clock()) is True
                           and start<=end_at and end_at-w.checked_at<18 and
                           0<=end_at-adapter.route_reference<19)
            if calibrating:
                fast_exit=missing==0 and adapter.anchored_shaper()
            if self._state(rates,route_before=False,route_after=not (native_boundary or (calibrating and fast_exit)),
                           load_adapter=adapter if fast_exit else None,
                           renew_streak=renew if fast_exit else 0,paired_exit=True) is False:
                return self.reject_load(rates,old)
            if calibrating:
                if fast_exit and not adapter.load_route(False):
                    return self.reject_load(rates,old)
                # CLI baseline samples confer no sparse measurement credit.
                adapter.end_calibration_pair()
                if self.reader.sources()!=self.reader.source:
                    raise ValueError('Measurement source changed after calibration')
            if native_boundary:
                if not adapter.boundary_route(False):
                    return self.reject_load(rates,old)
                if mixed_exit and adapter.stats is not None and 'transition_exits' in adapter.stats:
                    adapter.stats['transition_exits']+=1
                if self.reader.sources()!=self.reader.source:
                    raise ValueError('Measurement source changed after transition')
        else:
            self.state(rates)
        end=self.clock()
        if not 0<=at-start<=end-start<=2:
            raise ValueError('Measurement collection deadline exceeded')
        if not quorum:
            self.previous=None
            self.recent.clear()
            self.quality.clear()
            raise ProbeQuorumFault(counters)
        if not light and self.native_tail:
            # Drop mixed deltas and RTT history before controller dispatch.
            # The full endpoint has already passed independent state checks.
            self.reset_interval()
            self.previous=(at,counters,rates)
            if mixed_exit and previous_bracketed and adapter.bounded_routes() is True:
                self.route_transition=(adapter,end)
            # Only a discarded mixed interval with two verified native
            # shaper reads may qualify. Distinguish an unchanged prior
            # reference from a CLI check acquired inside this bracket.
            if (mixed_exit and fast_entry and fast_exit and adapter.window is not None and previous_bracketed
                    and not adapter.force_parity and adapter.anchored_shaper()):
                self.transition_end=end
                adapter.transition_epoch=prior_reference
                adapter.transition_reference=(adapter.window.checked_at
                    if adapter.window.checked_at!=prior_reference else None)
            return LIGHT_REPRIMED
        self.native_tail=light and native is not None
        if not light and not previous_bracketed:
            # Stopped paired-counter trial only. The previous telemetry point
            # lacked independent CLI parity. Keep the newly verified endpoint
            # but never emit a mixed interval or learn from its RTT.
            self.reset_interval()
            self.previous=(at,counters,rates)
            return None
        release=getattr(self,'poll_release',None)
        released=(release is not None and release[0] is self.previous and 0<=start-release[1]<=.25)
        before=release[1] if released else start
        self.previous=(at,counters,rates)
        if self.compact_poll and not force_full and quorum and 0<=at-before<=.4:
            # Never advance a counter by more than 280 ms. Actual elapsed
            # time remains authoritative, including when demand changes.
            cap=.20 if getattr(self,'paired_commit',False) is True else .15
            if getattr(self,"compact_commit",False) is True:
                cap=.28 if released and not missing and getattr(self,"paired_gain",False) is True else .24
            self.acquisition_lead=(self.previous,min(cap,at-before))
        self.quality.append(missing)
        missed_targets=0
        for mask in self.quality:
            missed_targets|=mask
        quality=len(self.quality)==5 and missed_targets.bit_count()<=1
        # Conservative idle threshold (five percent of current rate, capped by
        # ten percent of floor); no cache restoration in this initial runtime.
        idle=tentative_idle if light else self.idle_traffic(traffic,rates)
        if idle and not light and not load:
            updated=False
            for baseline,v in zip(self.baseline,replies):
                if v is not None and (len(baseline)<5 or v<=self.base(baseline)+15):
                    baseline.append(v)
                    updated=True
            if updated:
                self.reference_updates+=1
        # Native echo timing has a distinct acquisition cost. Only CLI
        # hints may accelerate refresh of the CLI calibration.
        # Light samples can request a stricter subsequent observation,
        # never mutate a baseline themselves. Require two consecutive
        # hints for the same target and at least ten seconds since the
        # last full bracket; higher RTT does not accelerate refresh.
        if self.lean_demand and idle and light and native is None:
            for i,(baseline,v) in enumerate(zip(self.baseline,replies)):
                hint=(v is not None and (len(baseline)<15 or
                       v<=self.base(baseline)-BASELINE_REFRESH_DROP_MS))
                self.baseline_hints[i]=min(2,self.baseline_hints[i]+1) if hint else 0
        else:
            self.baseline_hints=[0,0,0]
        first,second,third=self.baseline
        ready=((replies[0] is not None and len(first)>=15)+
               (replies[1] is not None and len(second)>=15)+
               (replies[2] is not None and len(third)>=15))>=2
        deltas=[max(0.,v-self.base(b)) for b,v in zip(self.baseline,replies)
                if v is not None and len(b)>=(15 if ready else 5)]
        raw=(median_three(*deltas) if len(deltas)==3 else min(deltas)) if len(deltas)>=2 else None
        if raw is None:
            self.recent.clear()
        else:
            self.recent.append(raw)
        delay=median_three(*self.recent) if len(self.recent)==3 else None
        self.was_idle=idle and ready
        self.was_low_demand=(self.lean_demand and ready and not idle and
                             (light or self.low_demand_traffic(traffic,rates)))
        if not light and not single:
            self.last_full=end
            if (carry and ready and quality and not idle and not self.was_low_demand and
                    not adapter.closed and adapter.sparse and not adapter.force_parity):
                adapter.load_streak=carry
                adapter.last_load_end=end
        if (paired_gain and cascade and ready and not missing and not idle and not self.was_low_demand
                and paired[3]<5 and adapter is self.native_light and not adapter.closed):
            second_pair=renew_gain or (paired[3]==3 and direct_gain)
            self.paired_entry=(self.previous,adapter,paired[2],paired[3]+1,second_pair)
        kind=(IdleObservation if idle else LowDemandObservation) if light else Evidence
        return Measurement(kind(self.identity,self.route,rates,at,True),
                           traffic,raw,delay,ready,quality,replies)

    def _traffic_limits(self,rates):
        # Cache only arithmetic for the current rate and floor pair. Always
        # compare the actual sample again, including during independent checks.
        down,up=rates
        key=(down,up,self.floors)
        if key!=self._limits_key:
            self._idle_limits=tuple(min(.05*r,.10*f)/1000 for r,f in zip((down,up),self.floors))
            # 10% margin below minimum reduction demand, same rounding order.
            self._low_limits=tuple(.90*max(.05*r,min(.60*r,.50*f))/1000
                                   for r,f in zip((down,up),self.floors))
            self._limits_key=key

    def idle_traffic(self,traffic,rates):
        self._traffic_limits(rates)
        down,up=traffic
        return 0<=down<self._idle_limits[0] and 0<=up<self._idle_limits[1]

    def low_demand_traffic(self,traffic,rates):
        self._traffic_limits(rates)
        down,up=traffic
        return 0<=down<self._low_limits[0] and 0<=up<self._low_limits[1]

    def verify_low_demand(self,sample,rates,now):
        self.require_open()
        e=sample.evidence
        if (not self.lean_idle or not self.lean_demand or type(e) is not LowDemandObservation or
                e.identity!=self.identity or e.route!=self.route or e.rates!=rates or
                e.quorum is not True or type(sample.traffic) is not tuple or len(sample.traffic)!=2 or
                not 0<=now-e.measured_at<=2 or not self.low_demand_traffic(sample.traffic,rates) or
                self.idle_traffic(sample.traffic,rates)):
            raise ValueError('Invalid low-demand-only observation')

    def verify_idle(self,sample,rates,now):
        self.require_open()
        e=sample.evidence
        if (not self.lean_idle or type(e) is not IdleObservation or e.identity!=self.identity or
                e.route!=self.route or e.rates!=rates or e.quorum is not True or
                type(sample.traffic) is not tuple or len(sample.traffic)!=2 or
                not 0<=now-e.measured_at<=2 or not self.idle_traffic(sample.traffic,rates)):
            raise ValueError('Invalid idle-only observation')

    @staticmethod
    def base(values):
        if isinstance(values,BaselineWindow):
            return values.percentile()
        ordered=sorted(values)
        return ordered[int(.2*(len(ordered)-1))]

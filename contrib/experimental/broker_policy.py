"""Experimental broker protocol. No OS commands, native writes or service entry point.

All evidence is supplied by the trusted broker, never decoded from the worker.
Authorization is necessary but not sufficient for a native rate write.
"""
from dataclasses import dataclass
import json
import math
import re
import time

MAX_FRAME = 512
MAX_KBIT = 2_000_000
TOKEN = re.compile(r'[0-9a-f]{64}\Z')
DIRECTIONS = ('down', 'up')


class EvidenceFreshnessExpired(ValueError):
    """Coherent trusted evidence exceeded the age limit; not a write authorization."""


class CounterEpochFault(ValueError):
    """Trusted counter adapter fault; no raw native data in the reason."""
    REASONS=('native_read','native_schema','native_epoch','cli_before','cli_after','cli_parity')

    def __init__(self,reason):
        if reason not in self.REASONS:
            raise ValueError('Invalid counter failure category')
        self.reason=reason
        super().__init__(reason)


class ProbeEpochFault(ValueError):
    """Terminal trusted probe source fault, not ordinary missing replies."""
    REASONS=('echo_setup','echo_transport','echo_result','echo_scope')
    def __init__(self,reason):
        if reason not in self.REASONS:
            raise ValueError('Invalid probe failure category')
        self.reason=reason
        super().__init__(reason)


class ProbeBufferFault(ProbeEpochFault):
    """Only native echo send/receive buffer exhaustion; never a wire field."""
    def __init__(self):
        super().__init__('echo_transport')


def integer(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def observable_rate_kbit(rate):
    # Independent broker guard. Do not import the unprivileged controller.
    return integer(rate,1,MAX_KBIT) and (rate<1000000 or rate%1000==0)


def token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate broker field')
        result[key] = value
    return result


def decode(frame):
    if not isinstance(frame, bytes) or not 1 <= len(frame) <= MAX_FRAME:
        raise ValueError('Invalid broker frame size')
    row = json.loads(frame.decode('ascii'), object_pairs_hook=unique)
    if (not isinstance(row, dict) or
            set(row) != {'schema', 'session', 'sequence', 'operation', 'direction', 'rate_kbit'} or
            type(row['schema']) is not int or row['schema'] != 1 or
            not token(row['session']) or not integer(row['sequence'], 1, 2**31-1) or
            row['operation'] != 'set_rate' or row['direction'] not in DIRECTIONS or
            not integer(row['rate_kbit'], 1, MAX_KBIT)):
        raise ValueError('Invalid broker request')
    return row


@dataclass(frozen=True)
class Evidence:
    # Created by privileged code from fresh native checks. No worker decoder.
    identity: str
    route: str
    rates: tuple
    measured_at: float
    quorum: bool


@dataclass(frozen=True)
class Intent:
    direction: str
    previous: tuple
    desired: tuple


class Policy:
    """Single-session, fail-closed experimental authorization state machine.

    Prototype uses conservative ceilings, not yet a drop-in controller policy.
    Commit only after durable journal, native mutation and verification.
    """
    def __init__(self, session, identity, route, rates, floors, caps, active=False,
                 clock=time.monotonic):
        if not all(token(v) for v in (session, identity, route)) or type(active) is not bool:
            raise ValueError('Invalid trusted broker session')
        for pair in (rates, floors, caps):
            if type(pair) is not tuple or len(pair) != 2 or not all(integer(v, 1, MAX_KBIT) for v in pair):
                raise ValueError('Invalid trusted rate bounds')
        if not all(lo <= v <= hi for v, lo, hi in zip(rates, floors, caps)):
            raise ValueError('Trusted rates outside bounds')
        self.session, self.identity, self.route = session, identity, route
        self.rates, self.floors, self.caps = rates, floors, caps
        self.active, self.clock = active, clock
        self.sequence = 0
        self.last_request = -math.inf
        self.last_write = -math.inf
        self.pending = None
        self.closed = False

    def close(self):
        self.closed = True
        # Keep pending intent as evidence; caller must recover independently.

    def verify(self, evidence, rates, now):
        if (not isinstance(evidence, Evidence) or evidence.identity != self.identity or
                evidence.route != self.route or type(evidence.rates) is not tuple or
                len(evidence.rates) != 2 or not all(integer(v,1,MAX_KBIT) for v in evidence.rates) or
                evidence.rates != rates or evidence.quorum is not True or
                type(evidence.measured_at) not in (int, float) or
                not math.isfinite(evidence.measured_at) or not math.isfinite(now) or
                not 0 <= now-evidence.measured_at < math.inf):
            raise ValueError('Unverified broker evidence')
        if now-evidence.measured_at>2:
            raise EvidenceFreshnessExpired('Unverified broker evidence')

    def precheck(self, frame):
        """Reject malformed, unauthorized or flooding requests before native I/O."""
        if self.closed:
            raise ValueError('Broker session closed')
        try:
            now = self.clock()
            if not math.isfinite(now) or now-self.last_request < .25:
                raise ValueError('Broker request rate exceeded')
            if self.pending is not None or not self.active:
                raise ValueError('Broker write unavailable')
            row = decode(frame)
            if row['session'] != self.session or row['sequence'] != self.sequence+1:
                raise ValueError('Stale broker request')
            i = DIRECTIONS.index(row['direction'])
            rate, old = row['rate_kbit'], self.rates[i]
            if not self.floors[i] <= rate <= self.caps[i] or rate == old or not observable_rate_kbit(rate):
                raise ValueError('Broker rate outside approved bounds')
            if now-self.last_write < 1:
                raise ValueError('Broker write cooldown')
            # Provisional outer safety envelope, not controller tuning.
            delta = rate-old
            if delta > min(5000,max(1,old*3//100)) or -delta > max(1,old*15//100):
                raise ValueError('Broker step exceeds approved envelope')
            return row
        except (ValueError, TypeError, RecursionError, OverflowError):
            self.close()
            raise

    def authorize(self, frame, evidence, *, defer_freshness=False):
        row = self.precheck(frame)
        try:
            now = self.clock()
            self.verify(evidence, self.rates, now)
            self.last_request = now
            desired = list(self.rates)
            desired[DIRECTIONS.index(row['direction'])] = row['rate_kbit']
            self.pending = Intent(row['direction'], self.rates, tuple(desired))
            self.sequence = row['sequence']
            return self.pending
        except EvidenceFreshnessExpired:
            if not defer_freshness:
                self.close()
            raise
        except (ValueError, TypeError, RecursionError, OverflowError):
            self.close()
            raise

    def commit(self, evidence, *, defer_freshness=False):
        if self.closed or self.pending is None:
            raise ValueError('No authorized broker write')
        try:
            now = self.clock()
            self.verify(evidence, self.pending.desired, now)
        except EvidenceFreshnessExpired:
            if not defer_freshness:
                self.close()
            raise
        except (ValueError, TypeError, OverflowError):
            self.close()
            raise
        self.rates = self.pending.desired
        self.pending = None
        self.last_write = now

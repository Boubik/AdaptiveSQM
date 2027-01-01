"""Experimental read-only broker evidence adapter, never a kernel writer.

The trusted caller supplies a source fingerprint reader and existing native
snapshot/route/probe operations. Do not use worker telemetry as evidence.
"""
import hashlib
import json
import math
import time

from broker_policy import Evidence, EvidenceFreshnessExpired, MAX_KBIT, token, observable_rate_kbit


_encode_identity=json.JSONEncoder(sort_keys=True,separators=(',', ':'),allow_nan=False).encode


def fingerprint(value):
    return hashlib.sha256(_encode_identity(value).encode('ascii')).hexdigest()


def snapshot_fields(live):
    if type(live) is not tuple or len(live) != 3:
        raise ValueError('Invalid trusted snapshot')
    ids, rates, signatures = live
    if (type(ids) is not tuple or len(ids) != 2 or
            type(ids[0]) is not int or type(ids[1]) is not int or ids[0]==ids[1] or
            not 1 <= ids[0] <= 65535 or not 1 <= ids[1] <= 65535 or
            type(rates) is not tuple or len(rates) != 2 or
            type(signatures) is not tuple or len(signatures) != 2):
        raise ValueError('Invalid trusted snapshot shape')
    result = []
    for rate in rates:
        if type(rate) not in (int, float) or not math.isfinite(rate) or not .001 <= rate <= MAX_KBIT/1000:
            raise ValueError('Invalid observed rate')
        kbit = round(rate*1000)
        if abs(rate*1000-kbit) > 1e-6 or not observable_rate_kbit(kbit):
            raise ValueError('Observed rate has unsupported resolution')
        result.append(kbit)
    return fingerprint([ids, signatures]), tuple(result)


class RouteObservationChanged(ValueError):
    """Two valid route fingerprints differed in a read-only observation."""


class Reader:
    """Collect route-bracketed, source-pinned, independently verified evidence.

    There is deliberately no write method. The two native snapshots and
    source fingerprints must agree; overlapping samples with an existing
    active writer may fail closed. The caller must serialize future writes
    with lifecycle locks, which this read-only adapter does not acquire.
    """
    def __init__(self, sources, snapshot, route, verify_online, clock=time.monotonic):
        self.sources = sources
        self.snapshot = snapshot
        self.route = route
        self.verify_online = verify_online
        self.clock = clock
        self.source = sources()
        if not token(self.source):
            raise ValueError('Invalid trusted source fingerprint')

    def collect(self):
        started = self.clock()
        if not math.isfinite(started) or self.sources() != self.source:
            raise ValueError('Trusted configuration changed')
        edges=getattr(self,'commit_edges',None)
        route = self.route() if edges is None else edges.begin()
        if not token(route):
            raise ValueError('Invalid route evidence')
        before = snapshot_fields(self.snapshot() if edges is None else edges.opening_snapshot())
        # The trusted verifier raises on missing quorum/changed route.
        # No client-supplied readiness flags are consulted.
        self.verify_online(route)
        live = self.snapshot() if edges is None else edges.exit_snapshot()
        after = snapshot_fields(live)
        if before != after:
            raise ValueError('Shaper changed during evidence collection')
        observed_route=self.route()
        if self.sources()!=self.source:
            raise ValueError('Route or source changed during evidence collection')
        if observed_route!=route:
            if token(observed_route):
                raise RouteObservationChanged('Route or source changed during evidence collection')
            raise ValueError('Invalid route evidence')
        elapsed = self.clock()-started
        if not math.isfinite(elapsed) or elapsed<0:
            raise ValueError('Evidence collection exceeded freshness window')
        if elapsed>2:
            raise EvidenceFreshnessExpired('Evidence collection exceeded freshness window')
        if edges is not None:
            edges.finish(live)
        return Evidence(fingerprint([self.source, before[0]]), route, before[1], started, True)

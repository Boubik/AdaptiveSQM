"""Offline passive TCP handshake RTT experiment, not an installed service.

Input is normalized metadata from a hypothetical trusted WAN observation
point. No packet capture, payload, sockets, filesystem, native calls, or
broker imports. Never interpret these aggregates as write evidence.
"""
from collections import OrderedDict, deque
import math
import statistics

MAX_PENDING=512
MAX_SAMPLES=256
TTL_SECONDS=5.
WINDOW_SECONDS=10.
MAX_RTT_MS=2000.
UINT32=2**32-1


def finite_time(value):
    return type(value) in (int,float) and 0<=value<=2**53 and math.isfinite(value)


class HandshakeRTT:
    """Match outgoing payload-free SYN to incoming SYN+ACK on one WAN.

    flow is a caller-normalized opaque 16-byte key shared by both packet
    directions (not a user-provided string). Sequence and ACK numbers are
    normalized unsigned 32-bit values. Capturer must reject fragments,
    inconsistent direction/epoch, SYN data and unsupported flags first.
    Duplicate SYNs invalidate the candidate until expiry. Never store
    payload or expose flow keys, sequence numbers or individual RTTs.
    """
    def __init__(self,*,capacity=MAX_PENDING):
        if type(capacity) is not int or not 1<=capacity<=MAX_PENDING:
            raise ValueError('Invalid passive capacity')
        self.capacity=capacity
        self._pending=OrderedDict()
        self._samples=deque(maxlen=MAX_SAMPLES)
        self._last=None
        self._blocked_until=0.

    def reset(self):
        """Explicit observation discontinuity: discard all old state."""
        self._pending.clear()
        self._samples.clear()
        self._last=None
        self._blocked_until=0.

    def _advance(self,at):
        if not finite_time(at):
            raise ValueError('Invalid passive observation time')
        if self._last is not None and at<self._last:
            self.reset()
            raise ValueError('Passive observation clock regressed')
        self._last=at
        while self._pending:
            first=next(iter(self._pending.values()))[0]
            if at-first<=TTL_SECONDS:
                break
            self._pending.popitem(last=False)
        while self._samples and at-self._samples[0][0]>WINDOW_SECONDS:
            self._samples.popleft()

    def observe(self,at,flow,kind,number):
        """Consume normalized packet metadata, returning no individual RTT.

        kind='syn' for outbound pure SYN and number=sequence;
        kind='syn_ack' for inbound pure SYN+ACK and number=ACK.
        """
        if (type(flow) is not bytes or len(flow)!=16 or
                type(kind) is not str or kind not in ('syn','syn_ack') or
                type(number) is not int or not 0<=number<=UINT32):
            raise ValueError('Invalid passive packet metadata')
        self._advance(at)
        if at<self._blocked_until:
            return
        if kind=='syn':
            previous=self._pending.get(flow)
            if previous is not None:
                # Preserve original insertion/expiry, do not restart timer.
                self._pending[flow]=(previous[0],None)
            elif len(self._pending)>=self.capacity:
                # Saturation makes association incomplete. Drop the entire
                # observation window and suspend matching for one TTL.
                self._pending.clear()
                self._samples.clear()
                self._blocked_until=at+TTL_SECONDS
            else:
                self._pending[flow]=(at,(number+1)&UINT32)
            return
        pending=self._pending.get(flow)
        if pending is None or pending[1] is None or number!=pending[1]:
            return
        # Keep a tombstone through the original TTL so repeated SYNs and
        # duplicate responses cannot create a second sample for this key.
        self._pending[flow]=(pending[0],None)
        elapsed=(at-pending[0])*1000
        if 0<elapsed<=MAX_RTT_MS:
            self._samples.append((at,elapsed))

    def discontinuity(self,at):
        """Discard associations on capture drops, epoch changes or filter loss."""
        self._advance(at)
        self._pending.clear()
        self._samples.clear()
        self._blocked_until=at+TTL_SECONDS

    def freshness(self,at):
        """Separate advisory metadata; never treat an old aggregate as fresh."""
        self._advance(at)
        return self.project_freshness(at)

    def project_freshness(self,at):
        """Nonmutating projection past a committed capture watermark.

        Do not advance packet ordering to the report time. Expired samples
        cannot provide a fresh passive signal even if the watermark lags.
        """
        if not finite_time(at) or (self._last is not None and at<self._last):
            raise ValueError('Invalid passive freshness time')
        times=[t for t,_ in self._samples if 0<=at-t<=WINDOW_SECONDS]
        return dict(recent_samples=sum(at-t<=2. for t in times),
                    latest_age_seconds=at-times[-1] if times else None,
                    saturated=at<self._blocked_until)

    def project_recent(self,at):
        """Two-second RTT aggregate at report time, without advancing ordering."""
        if not finite_time(at) or (self._last is not None and at<self._last):
            raise ValueError('Invalid passive projection time')
        values=sorted(v for t,v in self._samples if 0<=at-t<=2.)
        n=len(values)
        return dict(samples=n,median_ms=round(statistics.median(values),3) if n else None,
                    p90_ms=round(values[math.ceil(.9*n)-1],3) if n else None)

    def summary(self,at):
        self._advance(at)
        values=sorted(v for _,v in self._samples)
        n=len(values)
        return dict(schema=1,source='passive_tcp_handshake',samples=n,
            median_ms=round(statistics.median(values),3) if n else None,
            p90_ms=round(values[math.ceil(.9*n)-1],3) if n else None,
            saturated=at<self._blocked_until)

"""Offline boundary for a future trusted native packet reader.

No BPF, libpcap, raw socket, clock, file or broker access. Accept only
normalized raw IPv4 header-only records supplied by a trusted lab adapter.
Never publish endpoints, packet bytes, per-flow observations or Evidence.
"""
from passive_ipv4 import IPv4Handshake, MAX_HEADER_BYTES
from passive_rtt import HandshakeRTT, finite_time

MAX_BATCH=128
MAX_BATCH_AGE=1.
MAX_DROP_COUNT=2**64-1


def epoch_valid(epoch):
    return type(epoch) is bytes and len(epoch)==16


def drop_valid(value):
    return type(value) is int and 0<=value<=MAX_DROP_COUNT


class CaptureBatch:
    def __init__(self,local,salt,epoch):
        if not epoch_valid(epoch):
            raise ValueError('Invalid capture epoch')
        self._epoch=epoch
        self._parser=IPv4Handshake(local,salt)
        self._tracker=HandshakeRTT()
        self._last=None
        self._drops=None

    def _invalidate(self,now,reason):
        self._tracker.reset()
        self._tracker.discontinuity(now)
        self._last=now
        self._drops=None
        return self._result(now,False,reason,0)

    def invalidate(self,now,reason):
        """Trusted capture owner rejects an incomplete observation epoch."""
        return self._invalidate(now,reason)

    def project_freshness(self,now):
        return self._tracker.project_freshness(now)

    def project_recent(self,now):
        return self._tracker.project_recent(now)

    def _result(self,now,ok,reason,accepted):
        return dict(schema=1,ok=ok,reason=reason,accepted_headers=accepted,
                    rtt=self._tracker.summary(now),freshness=self._tracker.freshness(now))

    def consume(self,*,now,epoch,drop_count,records):
        """One bounded atomic observation batch, with cumulative capture drops.

        Each record is (monotonic timestamp, trusted in/out direction,
        raw IPv4 bytes). Reader must pin one interface/address and report
        kernel drop counter even when records is empty. Any discontinuity
        invalidates previous samples and discards the entire current batch.
        New epoch requires a new instance with a freshly provisioned salt.
        """
        if not finite_time(now):
            self._tracker.reset()
            self._last=self._drops=None
            raise ValueError('Invalid capture clock')
        if self._last is not None and now<self._last:
            return self._invalidate(now,'clock_regressed')
        if not epoch_valid(epoch) or epoch!=self._epoch:
            return self._invalidate(now,'epoch_changed')
        if not drop_valid(drop_count):
            return self._invalidate(now,'invalid_drop_counter')
        if self._drops is None:
            # A first nonzero cumulative drop count proves an incomplete
            # start; reanchor but quarantine the existing backlog.
            if drop_count:
                result=self._invalidate(now,'capture_drops')
                self._drops=drop_count
                return result
        elif drop_count!=self._drops:
            reason='capture_drops' if drop_count>self._drops else 'drop_counter_reset'
            result=self._invalidate(now,reason)
            self._drops=drop_count
            return result
        if type(records) not in (list,tuple) or len(records)>MAX_BATCH:
            return self._invalidate(now,'batch_budget')
        # Validate whole batch before matching any packet; malformed input
        # must not leave partially accepted associations. Strict timestamp
        # ordering spans calls, including an empty observation at now.
        previous=self._last
        normalized=[]
        for record in records:
            if type(record) is not tuple or len(record)!=3:
                return self._invalidate(now,'invalid_record')
            at,direction,packet=record
            if (not finite_time(at) or not 0<=now-at<=MAX_BATCH_AGE or
                    previous is not None and at<previous or
                    type(direction) is not str or direction not in ('in','out') or
                    type(packet) is not bytes or not 40<=len(packet)<=MAX_HEADER_BYTES):
                return self._invalidate(now,'invalid_record')
            previous=at
            value=self._parser.normalize(packet,direction)
            if value is None:
                # Adapter promises a header-only, filtered stream. A false
                # positive from the native filter must not become valid RTT.
                return self._invalidate(now,'filter_mismatch')
            normalized.append((at,value))
        self._last=now
        self._drops=drop_count
        for at,value in normalized:
            self._tracker.observe(at,*value)
        result=self._result(now,True,'observed',len(normalized))
        if result['freshness']['saturated']:
            result.update(ok=False,reason='quarantine_or_saturation')
        return result

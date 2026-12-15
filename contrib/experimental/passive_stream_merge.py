"""Offline merge boundary for two trusted directional capture readers.

Watermark is the monotonic instant before a bounded drain of both streams.
The adapter must independently establish that all records up to that
instant were drained and that the WAN identity stayed unchanged. This
module cannot prove that kernel/driver contract. No capture or authority.
"""
from passive_capture_batch import CaptureBatch, MAX_BATCH, epoch_valid
from passive_ipv4 import MAX_HEADER_BYTES

MAX_NS=2**63-1
MAX_AGE_NS=1000000000
MAX_DROP=2**32-1
MAX_PENDING=MAX_BATCH


def ns(v):
    return type(v) is int and 0<=v<=MAX_NS


def drop(v):
    return type(v) is int and 0<=v<=MAX_DROP


class StreamMerge:
    """Publish only complete records up to a proven shared watermark.

    Preserve integer nanoseconds through merging; conversion to seconds
    happens only at the existing bounded aggregate boundary. A capture
    error permanently invalidates this instance; a trusted adapter must
    close/reopen both descriptors and provision a new epoch before reuse.
    """
    def __init__(self,local,salt,epoch):
        self._batch=CaptureBatch(local,salt,epoch)
        self._epoch=epoch
        self._watermark=None
        self._last_now=None
        self._pending=[]
        self._drops=None
        self.closed=False

    def _fail(self,now,reason):
        self.closed=True
        self._pending.clear()
        at=now if ns(now) else self._last_now or 0
        row=self._batch._invalidate(at/1e9,reason)
        return dict(row,closed=True,watermark_age_seconds=None)

    def consume(self,*,now_ns,watermark_ns,epoch,inbound,outbound,
                drops,drained):
        """Each directional stream contains (kernel monotonic ns, header).

        A trusted reader asserts both streams drained to EAGAIN after the
        watermark. Buffered records newer than the watermark are retained
        for the next call. Late records at or before a published watermark
        are faults, not silently reassigned to a newer sample.
        """
        if self.closed:
            raise ValueError('Capture merge epoch closed')
        if (not ns(now_ns) or not ns(watermark_ns) or
                not 0<=now_ns-watermark_ns<=MAX_AGE_NS or
                (self._last_now is not None and now_ns<self._last_now) or
                (self._watermark is not None and watermark_ns<=self._watermark)):
            return self._fail(now_ns,'watermark_invalid')
        if not epoch_valid(epoch) or epoch!=self._epoch:
            return self._fail(now_ns,'epoch_changed')
        if (type(drained) is not tuple or len(drained)!=2 or
                any(v is not True for v in drained)):
            return self._fail(now_ns,'drain_incomplete')
        if (type(drops) is not tuple or len(drops)!=2 or not all(drop(v) for v in drops)):
            return self._fail(now_ns,'invalid_drop_counter')
        if (self._drops is None and any(drops)) or (self._drops is not None and drops!=self._drops):
            return self._fail(now_ns,'capture_drop_or_reset')
        records=list(self._pending)
        for direction,stream in (('in',inbound),('out',outbound)):
            if type(stream) not in (list,tuple) or len(stream)>MAX_BATCH:
                return self._fail(now_ns,'stream_budget')
            previous=None
            for record in stream:
                if type(record) is not tuple or len(record)!=2:
                    return self._fail(now_ns,'invalid_stream_record')
                at,packet=record
                if (not ns(at) or not 0<=now_ns-at<=MAX_AGE_NS or
                        (previous is not None and at<previous) or
                        (self._watermark is not None and at<=self._watermark) or
                        type(packet) is not bytes or not 40<=len(packet)<=MAX_HEADER_BYTES):
                    return self._fail(now_ns,'late_or_invalid_record')
                previous=at
                records.append((at,direction,packet))
        if len(records)>MAX_PENDING or any(now_ns-at>MAX_AGE_NS for at,_,_ in records):
            return self._fail(now_ns,'merge_budget_or_age')
        # Equal timestamps across directions do not establish temporal order.
        # Refuse this rare ambiguity instead of inventing a zero RTT pairing.
        records.sort(key=lambda row:row[0])
        if any(a[0]==b[0] and a[1]!=b[1] for a,b in zip(records,records[1:])):
            return self._fail(now_ns,'ambiguous_timestamp')
        ready=[(at/1e9,d,p) for at,d,p in records if at<=watermark_ns]
        pending=[row for row in records if row[0]>watermark_ns]
        row=self._batch.consume(now=watermark_ns/1e9,epoch=epoch,
                                drop_count=sum(drops),records=ready)
        if not row['ok']:
            return self._fail(now_ns,row['reason'])
        self._pending=pending
        self._watermark=watermark_ns
        self._last_now=now_ns
        self._drops=drops
        # Report freshness at actual observation time, not the earlier
        # watermark; do not advance tracker clock beyond committed records.
        age=(now_ns-watermark_ns)/1e9
        # Conservative bound for recency: the exact count at actual time
        # is available from the existing estimator without mutating it.
        times=[t for t,_ in self._batch._tracker._samples]
        fresh=row['freshness']
        fresh['recent_samples']=sum(now_ns/1e9-t<=2. for t in times)
        if fresh['latest_age_seconds'] is not None:
            fresh['latest_age_seconds']+=age
        return dict(row,closed=False,watermark_age_seconds=age)

"""Trusted client of the experimental controller channel.

No privileged writer is supplied here. A caller must independently
authorize, journal, execute and verify a write before acknowledging it.
"""
import errno

import broker_ipc
import controller_channel as channel


# Only known transport failures may retire a worker at a trusted boundary.
# Invalid frames, inconsistent rates/sequences or invalid proposals remain fatal.
RESOURCE_ERRNOS=frozenset((errno.ENOMEM,errno.ENOBUFS,errno.EAGAIN))
TRANSPORT_ERRNOS=RESOURCE_ERRNOS|frozenset((errno.EPIPE,errno.ECONNRESET,
    errno.ECONNABORTED,errno.ENOTCONN,errno.ETIMEDOUT))

def transport_reason(exc):
    if isinstance(exc,TimeoutError):
        return 'timeout'
    if isinstance(exc,EOFError):
        return 'eof'
    if isinstance(exc,OSError) and exc.errno in TRANSPORT_ERRNOS:
        return 'io'
    return None


class ControllerSampleInterrupted(ValueError):
    """No proposal was accepted and no native transaction was dispatched."""
    REASONS=('controller_sample_gap','controller_sample_timeout',
        'controller_sample_eof','controller_sample_io','controller_worker_sigkill','controller_transaction_expired')
    def __init__(self,reason):
        if reason not in self.REASONS:
            raise ValueError('Unknown controller interruption')
        super().__init__(reason)
        self.reason=reason


class Client:
    def __init__(self,sock,rates,floors,caps):
        if not all(channel.pair(v) for v in (rates,floors,caps)) or not all(
                lo<=v<=hi for lo,v,hi in zip(floors,rates,caps)):
            raise ValueError('Invalid controller client bounds')
        self.sock=sock
        self.rates=list(rates)
        self.floors=list(floors)
        self.caps=list(caps)
        self.sequence=0
        self.last_at=-1
        self.pending=None
        self.closed=False
        self.missing=0
        self.recovery=0

    def close(self):
        if self.closed:
            return
        self.closed=True
        sock,self.sock=self.sock,None
        sock.close()

    def exchange(self,row):
        if self.closed:
            raise ValueError('Controller client closed')
        broker_ipc.send_frame(self.sock,channel.encode(row),timeout=1)
        return channel.decode(broker_ipc.read_frame(self.sock,timeout=1))

    def step(self,row):
        if self.closed:
            raise ValueError('Controller client closed')
        try:
            if self.pending is not None:
                raise ValueError('Pending proposal unresolved')
            channel.sample(row,self.sequence+1)
            if 'learned_ceiling' in row:
                channel.learned_ceiling(row['learned_ceiling'],self.floors,self.caps)
            if row['rates']!=self.rates or row['at']<=self.last_at:
                raise ValueError('Measurement epoch changed')
            if self.sequence and row['at']-self.last_at>5:
                # The local counter interval can be fresh after a slow
                # write/reprime even though the old worker's clock has a gap.
                raise ControllerSampleInterrupted('controller_sample_gap')
            if not row['quorum']:
                self.missing+=1
                self.recovery=0
                if self.missing>=5:
                    raise ValueError('Quorum lost')
            elif self.missing:
                self.recovery+=1
                if self.recovery>=2:
                    self.missing=self.recovery=0
            try:
                response=self.exchange(row)
            except (OSError,EOFError) as exc:
                reason=transport_reason(exc)
                if reason is None:
                    raise
                raise ControllerSampleInterrupted('controller_sample_'+reason) from exc
            decision=channel.proposal(response,row['sequence'],self.rates,self.floors,self.caps)
            if self.missing and decision is not None:
                raise ValueError('Proposal without recovered quorum')
            self.sequence=row['sequence']
            self.last_at=row['at']
            self.pending=decision
            return response
        except Exception:
            self.close()
            raise

    def acknowledge_verified(self,rates):
        """Call only after independent verification and durable completion."""
        if self.closed:
            raise ValueError('Controller client closed')
        try:
            if self.pending is None or not channel.pair(rates):
                raise ValueError('No pending proposal')
            desired=list(self.rates)
            desired[self.pending[0]]=self.pending[1]
            if desired!=rates:
                raise ValueError('Observed rates differ from proposal')
            response=self.exchange(dict(schema=1,kind='applied',sequence=self.sequence,rates=rates))
            channel.header(response,'acknowledged',self.sequence,('state',))
            if (type(response['state']) is not str or len(response['state'])!=64 or
                    any(v not in '0123456789abcdef' for v in response['state'])):
                raise ValueError('Invalid acknowledgement digest')
            self.rates=desired
            self.pending=None
            return response
        except Exception:
            self.close()
            raise

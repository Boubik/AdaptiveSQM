"""Experimental trusted bridge from isolated proposals to broker transactions.

No native backend is installed here. The caller must supply trusted evidence,
the exclusive native writer lock, a durable session recovery journal and a
verified backend. Acknowledgement loss never authorizes replay.
"""
import json
import broker_ipc
from controller_client import transport_reason


class CommittedAckLost(ValueError):
    """Broker transaction completed; its worker acknowledgement was lost."""
    REASONS=('controller_ack_timeout','controller_ack_eof','controller_ack_io')
    def __init__(self,intent,reason):
        if reason not in self.REASONS:
            raise ValueError('Unknown controller acknowledgement interruption')
        super().__init__(reason)
        self.intent,self.reason=intent,reason


def commit_pending(client,policy,backend,live_check=None,*,allow_ack_recovery=False):
    ack_loss=None
    try:
        if (client.closed or policy.closed or client.pending is None or
                tuple(client.rates)!=policy.rates or
                tuple(client.floors)!=policy.floors or tuple(client.caps)!=policy.caps):
            raise ValueError('Controller and broker session mismatch')
        i,rate,_=client.pending
        # Never forward a worker-provided command, identity or rule number.
        frame=json.dumps(dict(schema=1,session=policy.session,sequence=policy.sequence+1,
            operation='set_rate',direction=('down','up')[i],rate_kbit=rate),
            separators=(',',':'),allow_nan=False).encode('ascii')
        intent=broker_ipc.execute(policy,backend,frame,live_check=live_check,
            **({'recover_freshness':True} if allow_ack_recovery else {}))
        # The completed, verified broker transaction is the only source of
        # an applied acknowledgement. Failure here closes both sides; a
        # production supervisor must reconcile from trusted durable state.
        try:
            return client.acknowledge_verified(list(intent.desired))
        except (OSError,EOFError) as exc:
            reason=transport_reason(exc)
            if not allow_ack_recovery or reason is None or not client.closed:
                raise
            # This exception can be constructed only after execute returned.
            # The write itself MUST NOT be retried or acknowledged again.
            ack_loss=CommittedAckLost(intent,'controller_ack_'+reason)
            ack_loss.__cause__=exc
    except broker_ipc.TransactionDeferred:
        client.close()
        raise
    except BaseException:
        policy.close()
        client.close()
        raise
    raise ack_loss

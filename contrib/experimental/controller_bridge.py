"""Experimental trusted bridge from isolated proposals to broker transactions.

No native backend is installed here. The caller must supply trusted evidence,
the exclusive native writer lock, a durable session recovery journal and a
verified backend. Acknowledgement loss never authorizes replay.
"""
import json
import broker_ipc


def commit_pending(client,policy,backend,live_check=None):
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
        intent=broker_ipc.execute(policy,backend,frame,live_check=live_check)
        # The completed, verified broker transaction is the only source of
        # an applied acknowledgement. Failure here closes both sides; a
        # production supervisor must reconcile from trusted durable state.
        return client.acknowledge_verified(list(intent.desired))
    except BaseException:
        policy.close()
        client.close()
        raise

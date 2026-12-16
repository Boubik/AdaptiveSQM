"""Trusted client of the experimental controller channel.

No privileged writer is supplied here. A caller must independently
authorize, journal, execute and verify a write before acknowledging it.
"""
import broker_ipc
import controller_channel as channel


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
        self.closed=True
        self.sock.close()

    def exchange(self,row):
        broker_ipc.send_frame(self.sock,channel.encode(row),timeout=1)
        return channel.decode(broker_ipc.read_frame(self.sock,timeout=1,max_size=512))

    def step(self,row):
        if self.closed:
            raise ValueError('Controller client closed')
        try:
            if self.pending is not None:
                raise ValueError('Pending proposal unresolved')
            channel.sample(row,self.sequence+1)
            if 'learned_ceiling' in row:
                channel.learned_ceiling(row['learned_ceiling'],self.floors,self.caps)
            if row['rates']!=self.rates or row['at']<=self.last_at or (
                    self.sequence and row['at']-self.last_at>5):
                raise ValueError('Measurement epoch changed')
            if not row['quorum']:
                self.missing+=1
                self.recovery=0
                if self.missing>=5:
                    raise ValueError('Quorum lost')
            elif self.missing:
                self.recovery+=1
                if self.recovery>=2:
                    self.missing=self.recovery=0
            response=self.exchange(row)
            decision=channel.proposal(response,row['sequence'],self.rates,self.floors,self.caps)
            if self.missing and decision is not None:
                raise ValueError('Proposal without recovered quorum')
            if decision is not None:
                i,rate,reason=decision
                old=self.rates[i]
                # Refuse a compromised worker's out-of-envelope proposal
                # before handing it to the independent transaction broker.
                if reason.startswith('increase_'):
                    if (not row.get('increase_allowed',[True,True])[i] or
                            row.get('gain_state','idle')!='idle' or
                            rate-old>min(5000,max(1,old*3//100)) or
                            channel.observable_step(old,rate,True)!=rate):
                        raise ValueError('Unqualified increase proposal')
                elif reason.startswith('decrease_'):
                    if (old-rate>max(1,old*15//100) or
                            channel.observable_step(old,rate,False)!=rate):
                        raise ValueError('Out-of-envelope decrease proposal')
                elif row.get('gain_state')=='idle':
                    raise ValueError('Rollback without trusted gain epoch')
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

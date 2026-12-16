"""Experimental bidirectional controller channel, without native I/O.

The trusted parent supplies measurements and confirms only verified writes.
The sandbox cannot mark its own proposals applied. A failed or ambiguous
acknowledgement terminates the session rather than replaying a mutation.
"""
import hashlib
import json
import math
if 'observable_step' not in globals():
    from sqm_controller import observable_step

MAX_SEQUENCE = 2**31-1
MAX_RATE = 2_000_000
NAMES = ('down','up')
REASONS = frozenset(
    ['increase_'+d for d in NAMES] +
    ['decrease_'+d+'_'+k for d in NAMES for k in
     ('severe','repeated_spikes','sustained','chronic','chronic_long')] +
    ['rollback_probe_'+k for k in
     ('missing_rtt','congestion','unstable_probe_replies','no_confirmed_gain',
      'load_ended','insufficient_or_unstable_gain','trusted_evidence_lost')])


def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError('Duplicate channel field')
        result[k]=v
    return result


def reject_constant(_value):
    raise ValueError('Non-finite channel number')


def finite_float(value):
    result=float(value)
    if not math.isfinite(result):
        raise ValueError('Non-finite channel number')
    return result


def decode(data):
    if type(data) is not bytes or not 1<=len(data)<=512:
        raise ValueError('Invalid channel frame')
    return json.loads(data.decode('ascii'),object_pairs_hook=unique,
                      parse_constant=reject_constant,parse_float=finite_float)


def encode(row):
    data=json.dumps(row,separators=(',',':'),allow_nan=False).encode('ascii')
    if not 1<=len(data)<=512:
        raise ValueError('Invalid channel frame')
    return data


def integer(v,lo,hi):
    return type(v) is int and lo<=v<=hi


def number(v,lo,hi):
    return type(v) in (int,float) and lo<=v<=hi and math.isfinite(v)


def pair(v):
    return type(v) is list and len(v)==2 and all(integer(x,1,MAX_RATE) for x in v)


def header(row,kind,sequence,fields):
    if (type(row) is not dict or set(row)!=set(fields)|{'schema','kind','sequence'} or
            type(row['schema']) is not int or row['schema']!=1 or row['kind']!=kind or
            not integer(row['sequence'],1,MAX_SEQUENCE) or row['sequence']!=sequence):
        raise ValueError('Invalid channel message')


def learned_ceiling(value,floors=None,caps=None):
    if (type(value) is not list or len(value)!=2 or any(v is not None and
            (not integer(v,1,MAX_RATE) or (v>=1000000 and v%1000!=0))
            for v in value)):
        raise ValueError('Invalid learned ceiling')
    if floors is not None and any(v is not None and not lo<=v<=hi
            for v,lo,hi in zip(value,floors,caps)):
        raise ValueError('Learned ceiling outside session bounds')
    return value


def sample(row,sequence):
    fields=('at','rates','traffic','delay','raw','ready','quality','quorum')
    if type(row) is dict and 'increase_allowed' in row:
        fields+=('increase_allowed',)
    if type(row) is dict and 'gain_state' in row:
        fields+=('gain_state',)
    if type(row) is dict and 'learned_ceiling' in row:
        fields+=('learned_ceiling',)
    header(row,'sample',sequence,fields)
    if 'learned_ceiling' in row:
        learned_ceiling(row['learned_ceiling'])
    if 'gain_state' in row and (type(row['gain_state']) is not str or
            row['gain_state'] not in ('idle','hold','wait','confirm','rollback','no_gain')):
        raise ValueError('Invalid trusted gain state')
    # Legacy source-only replay fixtures omit this field. The trusted native
    # cycle always supplies it; it is a hint, never write authorization.
    if 'increase_allowed' in row and (type(row['increase_allowed']) is not list or
            len(row['increase_allowed'])!=2 or
            not all(type(v) is bool for v in row['increase_allowed'])):
        raise ValueError('Invalid trusted increase eligibility')
    if (not number(row['at'],0,10**9) or not pair(row['rates']) or
            type(row['traffic']) is not list or len(row['traffic'])!=2 or
            not all(number(v,0,100000) for v in row['traffic']) or
            not all(type(row[k]) is bool for k in ('ready','quality','quorum')) or
            any(row[k] is not None and not number(row[k],0,60000) for k in ('delay','raw')) or
            (row['delay'] is not None and row['raw'] is None)):
        raise ValueError('Invalid measurement')
    if not row['quorum'] and (row['ready'] or row['quality'] or row['raw'] is not None):
        raise ValueError('Invalid missing quorum sample')
    return row


def proposal(row,sequence,rates,floors,caps):
    header(row,'proposal',sequence,('decision','state'))
    if (type(row['state']) is not str or len(row['state'])!=64 or
            any(x not in '0123456789abcdef' for x in row['state'])):
        raise ValueError('Invalid controller state digest')
    d=row['decision']
    if d is None:
        return None
    if (type(d) is not list or len(d)!=3 or not integer(d[0],0,1) or
            not integer(d[1],floors[d[0]],caps[d[0]]) or d[1]==rates[d[0]] or
            type(d[2]) is not str or d[2] not in REASONS):
        raise ValueError('Invalid controller proposal')
    if d[2].startswith('increase_'):
        valid=d[1]>rates[d[0]] and d[2]=='increase_'+NAMES[d[0]]
    elif d[2].startswith('decrease_'):
        valid=d[1]<rates[d[0]] and d[2].startswith('decrease_'+NAMES[d[0]]+'_')
    else:
        valid=d[1]<rates[d[0]]
    if not valid:
        raise ValueError('Inconsistent controller proposal')
    return tuple(d)


def digest(ctl):
    # Bounded histories and explicit controller state; never authorization.
    data=json.dumps([ctl.metrics,ctl.last_result,ctl.feedback_result,ctl.probe,
        ctl.feedback,ctl.retry_delay,ctl.increase_scale,ctl.blocked_until,
        ctl.adaptive_retry,ctl.retry_episode,ctl.retry_rearms,
        ctl.down_until,ctl.no_response,ctl.learned_hint,ctl.increase_ready_samples,list(ctl.hist),list(ctl.telemetry),
        [list(w) for w in ctl.capacity],ctl.capacity_evidence.pending,
        [list(w) for w in ctl.capacity_evidence.blocks]],
        sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(data.encode('ascii')).hexdigest()


class Engine:
    """Pure worker state machine. The parent alone owns write authority."""
    def __init__(self,ctl,rates,floors,caps,*,holds=(0.,0.)):
        if not all(pair(v) for v in (rates,floors,caps)) or not all(
                lo<=v<=hi for lo,v,hi in zip(floors,rates,caps)):
            raise ValueError('Invalid controller session bounds')
        if (type(holds) not in (tuple,list) or len(holds)!=2 or
                not all(number(v,0,10**9) for v in holds) or holds[0]<holds[1]):
            raise ValueError('Invalid controller rotation holds')
        self.ctl=ctl
        self.holds=tuple(holds)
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

    def step(self,row):
        if self.closed:
            raise ValueError('Controller session closed')
        try:
            if self.pending is not None:
                raise ValueError('Verified acknowledgement required')
            sample(row,self.sequence+1)
            if row['rates']!=self.rates or row['at']<=self.last_at:
                raise ValueError('Changed rates or nonmonotonic sample')
            # Unknown long measurement gaps require a new trusted session.
            if self.sequence and row['at']-self.last_at>5:
                raise ValueError('Controller measurement gap')
            if 'learned_ceiling' in row:
                ceiling=learned_ceiling(row['learned_ceiling'],self.floors,self.caps)
                # The parent may revoke an expired/invalidated launch hint.
                # It cannot inject a new hint or revive one discarded by the
                # local controller after congestion or a failed experiment.
                for i,current in enumerate(self.ctl.learned_hint):
                    if current is not None and (ceiling[i] is None or
                            round(current*1000)>ceiling[i]):
                        self.ctl.learned_hint[i]=None
            self.sequence+=1
            self.last_at=row['at']
            d=None
            if not row['quorum']:
                self.missing+=1
                self.recovery=0
                self.ctl.hist.clear()
                self.ctl.increase_ready_samples=0
                self.ctl.retry_episode=None
                self.ctl.feedback=None
                self.ctl.capacity_evidence.interrupt()
                if self.missing>=5:
                    raise ValueError('Controller quorum lost')
            else:
                if self.missing:
                    self.recovery+=1
                    if self.recovery>=2:
                        self.missing=self.recovery=0
                if not self.missing:
                    # A controller feedback update may shorten its own timers;
                    # reapply trusted rotation bounds before every decision.
                    self.ctl.blocked_until=[max(v,self.holds[0]) for v in self.ctl.blocked_until]
                    self.ctl.down_until=[max(v,self.holds[1]) for v in self.ctl.down_until]
                    gain_state=row.get('gain_state')
                    if gain_state is not None and (gain_state!='idle')!=(self.ctl.probe is not None):
                        raise ValueError('Controller gain epoch mismatch')
                    d=self.ctl.step(row['at'],tuple(v/1000 for v in self.rates),
                        tuple(row['traffic']),row['delay'],row['ready'],
                        row['raw'],row['quality'],trusted_gain=gain_state,
                        trusted_hint_ceiling='learned_ceiling' in row,retry_floor=self.holds[0])
            # Do not propose an increase the independent trusted history
            # has already ruled out. Never suppress a decrease or rollback.
            if (d is not None and d[2].startswith('increase_') and
                    not row.get('increase_allowed',[True,True])[d[0]]):
                d=None
            # The shared legacy controller rounds normal rates to 100 Kbit/s.
            # At some starting rates this rounds beyond the broker's exact
            # integer safety envelope (e.g. 155000 -> 159700 > 159650).
            # Bound honest worker proposals before publishing them; the
            # independent broker continues to reject out-of-envelope requests.
            # Feed the actual bounded rate into applied() on verified ACK.
            if d is not None:
                i,new,reason=d
                old=self.rates[i]
                rate=round(new*1000)
                if reason.startswith('increase_'):
                    rate=min(rate,old+min(5000,max(1,old*3//100)))
                elif reason.startswith('decrease_'):
                    rate=max(rate,old-max(1,old*15//100))
                if reason.startswith(('increase_','decrease_')):
                    rate=observable_step(old,rate,reason.startswith('increase_'))
                d=None if rate==old else (i,rate/1000,reason)
            decision=None if d is None else [d[0],round(d[1]*1000),d[2]]
            response=dict(schema=1,kind='proposal',sequence=self.sequence,
                          decision=decision,state=digest(self.ctl))
            proposal(response,self.sequence,self.rates,self.floors,self.caps)
            if d is not None:
                self.pending=(tuple(decision),d,row['at'])
            return response
        except Exception:
            self.close()
            raise

    def acknowledge(self,row):
        if self.closed:
            raise ValueError('Controller session closed')
        try:
            header(row,'applied',self.sequence,('rates',))
            if self.pending is None or not pair(row['rates']):
                raise ValueError('No matching pending proposal')
            decision,original,at=self.pending
            desired=list(self.rates)
            desired[decision[0]]=decision[1]
            if desired!=row['rates']:
                raise ValueError('Unverified applied rate')
            self.ctl.applied(at,tuple(v/1000 for v in self.rates),original)
            self.rates=desired
            self.pending=None
            return dict(schema=1,kind='acknowledged',sequence=self.sequence,
                        state=digest(self.ctl))
        except Exception:
            self.close()
            raise

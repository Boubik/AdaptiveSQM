"""Independent, conservative upward-probe evidence for the trusted broker.

Only trusted local measurement code may feed this object. No worker messages
or outcome strings are accepted. It is not a physical capacity estimator.
"""
from collections import deque
import math
import statistics

from broker_policy import DIRECTIONS, Intent


class InsufficientGainEvidence(ValueError):
    """A valid observation window is not yet sufficient for an increase."""


class GainGuard:
    def __init__(self,policy,high):
        if type(high) not in (int,float) or not math.isfinite(high) or not 1<=high<=1000:
            raise ValueError('Invalid trusted gain threshold')
        self.policy=policy
        self.high=high
        self.before=deque(maxlen=32)
        self.after=deque(maxlen=12)
        self.last=-math.inf
        self.probe=None
        self.failed=False

    def reset(self):
        self.before.clear()
        self.after.clear()
        self.probe=None
        self.failed=False
        # Retain last timestamp across transactions to reject sample replay.

    def observe(self,evidence,traffic,raw,delay,ready,quality):
        p=self.policy
        if p.closed or p.pending is not None:
            raise ValueError('Gain observation outside verified epoch')
        p.verify(evidence,p.rates,p.clock())
        t=evidence.measured_at
        if (t<=self.last or type(traffic) not in (tuple,list) or len(traffic)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=100000 for v in traffic) or
                any(v is not None and (type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=60000)
                    for v in (raw,delay)) or type(ready) is not bool or type(quality) is not bool):
            raise ValueError('Invalid trusted gain observation')
        gap=t-self.last
        self.last=t
        clean=ready and quality and raw is not None and delay is not None and max(raw,delay)<self.high
        if self.probe is None:
            if gap>2.5 or not clean:
                self.before.clear()
            if clean:
                self.before.append((t,evidence.rates,tuple(traffic)))
            return
        intent,start,baseline=self.probe
        i=DIRECTIONS.index(intent.direction)
        old=intent.previous[i]/1000
        other=intent.desired[1-i]/1000
        elapsed=t-start
        if (not clean or gap>2.5 or elapsed>8 or evidence.rates!=intent.desired or
                traffic[i]<.85*old or traffic[1-i]>=.60*other):
            self.failed=True
        if not self.failed and elapsed>=.9:
            self.after.append((t,traffic[i]))

    def baseline(self,intent):
        if self.probe is not None or not isinstance(intent,Intent):
            raise ValueError('Gain probe already pending')
        return self._baseline(intent.direction,intent.previous,self.policy.clock())

    def eligible(self):
        """Advisory gate for honest proposals; prepare still validates afresh."""
        if self.policy.closed or self.policy.pending is not None:
            raise ValueError('Gain eligibility outside verified epoch')
        if self.probe is not None:
            return [False,False]
        # Reserve time for IPC and native rechecks. Never extend the broker's
        # freshness limits to make an honest proposal pass.
        now=self.policy.clock()+.5
        result=[]
        for direction in DIRECTIONS:
            try:
                self._baseline(direction,self.policy.rates,now)
            except InsufficientGainEvidence:
                result.append(False)
            else:
                result.append(True)
        return result

    def _baseline(self,direction,previous,now):
        i=DIRECTIONS.index(direction)
        old=previous[i]/1000
        other=previous[1-i]/1000
        threshold=(.90,.85)[i]*old
        # Select anchors independently of the unprivileged controller.
        # All intermediate measurements remain subject to the clean and
        # exact-epoch checks; fast samples cannot crowd out elapsed time.
        rows=list(self.before)
        anchors=[]
        for row in reversed(rows):
            if not anchors or anchors[-1][0]-row[0]>=.75:
                anchors.append(row)
                if len(anchors)==5:
                    break
        if len(anchors)!=5:
            raise InsufficientGainEvidence('Insufficient trusted pre-increase evidence')
        anchors.reverse()
        rows=[r for r in rows if r[0]>=anchors[0][0]]
        if (not 0<=now-rows[-1][0]<=2 or now-rows[0][0]>5.5 or
                rows[-1][2][i]<threshold or rows[-1][2][1-i]>=.60*other or
                any(r[1]!=previous for r in rows)):
            raise InsufficientGainEvidence('Insufficient trusted pre-increase evidence')
        def demanded(r):
            return r[2][i]>=threshold and r[2][1-i]<.60*other
        loaded=[r[2][i] for r in anchors if demanded(r)]
        if len(loaded)<4 or 5*sum(demanded(r) for r in rows)<4*len(rows):
            raise InsufficientGainEvidence('Insufficient trusted increase demand')
        return statistics.median(loaded)

    def begin(self,intent,baseline):
        self.reset()
        self.probe=(intent,self.policy.clock(),baseline)
        self.last=max(self.last,self.probe[1])

    def probe_state(self):
        """Trusted observation only; does not authorize any journal mutation."""
        if self.policy.closed or self.policy.pending is not None:
            raise ValueError('Gain state outside verified epoch')
        if self.probe is None:
            return 'idle'
        intent,start,_=self.probe
        # A valid counter sample can arrive before the broker's minimum
        # interval between writes. Keep measuring, never request a write.
        if self.policy.clock()-self.policy.last_write<1:
            return 'hold'
        # Reserve half a second before the absolute confirmation deadline.
        if self.failed:
            return 'rollback'
        if self.policy.clock()-start>=7.5:
            # Clean but insufficient throughput gain: preserve exponential
            # no-gain backoff, rather than retrying a saturated link every 30s.
            return 'no_gain'
        return 'confirm' if self.confirmed(intent) else 'wait'

    def confirmed(self,intent):
        if self.failed or self.probe is None or self.probe[0]!=intent:
            return False
        _,start,baseline=self.probe
        now=self.policy.clock()
        if (not 3<=now-start<=8 or not 0<=now-self.last<=2 or len(self.after)<3 or
                self.after[-1][0]-self.after[0][0]<2):
            return False
        i=DIRECTIONS.index(intent.direction)
        old=intent.previous[i]/1000
        delta=(intent.desired[i]-intent.previous[i])/1000
        needed=max(min((.5,.20)[i],max(.001,.005*old)),delta*.40)
        samples=[v for _,v in self.after]
        return (self.after[-1][0]-start>=3 and statistics.median(samples)-baseline>=needed and
                sum(v>=baseline+needed for v in samples)>=math.ceil(2*len(samples)/3))

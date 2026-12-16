"""Offline counterfactual probe planning, not a live scheduler.

No network I/O, clocks, broker imports, permissions or cached Evidence.
Inputs are trusted synthetic fixtures or independently validated offline
observations. Current controller/quorum/write behavior is unchanged.
"""
from collections import Counter
import math

MAX_ROWS=86400
IDLE_MAX_AGE=5.
LOW_DEMAND_MAX_AGE=3.
MIN_PASSIVE_SAMPLES=3
MAX_PASSIVE_AGE=1.
FLAGS=('ready','pending','transition','strict','passive_comparable','passive_warning')


def number(v,lo,hi):
    return type(v) in (int,float) and lo<=v<=hi and math.isfinite(v)


def freshness(row):
    if (type(row) is not dict or set(row)!={'recent_samples','latest_age_seconds','saturated'} or
            type(row['recent_samples']) is not int or not 0<=row['recent_samples']<=256 or
            type(row['saturated']) is not bool or
            (row['latest_age_seconds'] is not None and
             not number(row['latest_age_seconds'],0,10)) or
            (row['recent_samples']>0 and (row['latest_age_seconds'] is None or row['latest_age_seconds']>2)) or
            (row['recent_samples']==0 and row['latest_age_seconds'] is not None and row['latest_age_seconds']<=2)):
        raise ValueError('Invalid passive freshness')
    return (not row['saturated'] and row['recent_samples']>=MIN_PASSIVE_SAMPLES and
            row['latest_age_seconds'] is not None and row['latest_age_seconds']<=MAX_PASSIVE_AGE)


def cadence(idle_seconds,low_seconds):
    if (not number(idle_seconds,1,IDLE_MAX_AGE) or
            not number(low_seconds,1,LOW_DEMAND_MAX_AGE) or low_seconds>idle_seconds):
        raise ValueError('Invalid research probe cadence')


def plan(*,mode,ready,pending,transition,strict,passive_comparable,passive_warning,
         passive,active_age,active_quorum,idle_seconds=IDLE_MAX_AGE,
         low_seconds=LOW_DEMAND_MAX_AGE,deadline_margin=0.):
    """Choose a probe for an offline trace; no result implies write permission.

    Require a current active observation whenever the controller may act.
    Quiet idle can wait five seconds; low demand can wait three only when
    a separately validated passive path has fresh coverage. Absolute TCP
    RTT is never substituted for target-specific ICMP excess RTT.
    """
    if (type(mode) is not str or mode not in ('idle','low_demand','loaded') or
            any(type(x) is not bool for x in (ready,pending,transition,strict,
                passive_comparable,passive_warning,active_quorum)) or
            (active_age is not None and not number(active_age,0,2**53))):
        raise ValueError('Invalid shadow probe context')
    cadence(idle_seconds,low_seconds)
    if not number(deadline_margin,0,2.5):
        raise ValueError('Invalid research deadline margin')
    fresh=freshness(passive)
    if strict or pending or transition or not ready:
        return 'strict'
    if active_age is None or not active_quorum:
        return 'no_active_quorum'
    if mode=='loaded':
        return 'loaded'
    if passive['saturated'] or passive_warning:
        return 'passive_uncertain'
    if mode=='idle':
        return ('idle_periodic' if active_age>=idle_seconds else
                'idle_deadline_margin' if active_age+deadline_margin>idle_seconds else 'skip_idle')
    if not passive_comparable or not fresh:
        return 'passive_insufficient'
    return ('low_periodic' if active_age>=low_seconds else
            'low_deadline_margin' if active_age+deadline_margin>low_seconds else 'skip_low')


class CadenceTracker:
    """Advisory scheduling state; never a source of measurement evidence.

    One pending active cycle at a time. Explicit completion records only
    whether that cycle had quorum, not RTT or a reusable reply set. A skip
    has no pending completion, so cannot be supplied a fabricated result.
    Caller must reset at every source/route/vendor measurement boundary.
    """
    def __init__(self,*,idle_seconds=IDLE_MAX_AGE,low_seconds=LOW_DEMAND_MAX_AGE,
                 cautious=False,high_ms=30.,deadline_margin=0.):
        cadence(idle_seconds,low_seconds)
        if (type(cautious) is not bool or not number(high_ms,1,1000) or
                not number(deadline_margin,0,2.5)):
            raise ValueError('Invalid cautious cadence policy')
        self.cautious,self.high_ms=cautious,high_ms
        self.deadline_margin=deadline_margin
        self.clean_rounds=0
        self.previous_mode=None
        self.pending_qualifies=False
        self.idle_seconds,self.low_seconds=idle_seconds,low_seconds
        self.previous=None
        self.last_active=None
        self.quorum=False
        self.pending=None

    def reset(self):
        # Keep the monotonic high-water mark. Otherwise a late completion
        # could match a recycled timestamp after resetting the same tracker.
        self.last_active=None
        self.quorum=False
        self.pending=None
        self.clean_rounds=0
        self.previous_mode=None
        self.pending_qualifies=False

    def begin(self,at,*,mode,passive,**fields):
        if (self.pending is not None or not number(at,0,2**53) or
                (self.previous is not None and at<=self.previous) or set(fields)!=set(FLAGS)):
            raise ValueError('Invalid cadence cycle')
        # Gaps invalidate prior scheduling context. Require a new probe
        # even if the old result had quorum.
        gap=self.previous is not None and at-self.previous>2.5
        reason=plan(mode=mode,passive=passive,
            active_age=None if self.last_active is None or gap else at-self.last_active,
            active_quorum=self.quorum and not gap,
            idle_seconds=self.idle_seconds,low_seconds=self.low_seconds,
            deadline_margin=self.deadline_margin,
            **dict(fields,strict=True) if gap else fields)
        # For cautious scheduling, do not carry qualification from an
        # old demand mode, an unresolved write or invalid passive context.
        # The planner remains offline; no cached replies are returned.
        if self.cautious:
            changed=self.previous_mode is not None and mode!=self.previous_mode
            eligible=(mode in ('idle','low_demand') and fields['ready'] and
                      not fields['pending'] and not fields['strict'] and not fields['transition'] and not gap and
                      not fields['passive_warning'] and
                      not passive['saturated'] and (mode=='idle' or
                      (fields['passive_comparable'] and freshness(passive))))
            if changed or not eligible or fields['transition'] or fields['strict']:
                self.clean_rounds=0
            if changed and reason.startswith('skip_'):
                reason='demand_transition'
            self.pending_qualifies=eligible
            self.previous_mode=mode
        self.previous=at
        if gap:
            self.last_active=None
            self.quorum=False
            self.clean_rounds=0
        if self.cautious and reason.startswith('skip_') and self.clean_rounds<2:
            reason='active_requalification'
        if not reason.startswith('skip_'):
            self.pending=at
        return reason

    def complete(self,at,replies,*,excess_ms=None):
        if (self.pending is None or not number(at,0,2**53) or at!=self.pending or
                type(replies) is not int or not 0<=replies<=3 or
                (excess_ms is not None and (replies<2 or not number(excess_ms,0,60000)))):
            raise ValueError('No matching active cadence cycle')
        self.last_active=at
        self.quorum=replies>=2
        self.clean_rounds=(min(2,self.clean_rounds+1) if replies==3 and
                           excess_ms is not None and excess_ms<self.high_ms and
                           (not self.cautious or self.pending_qualifies) else 0)
        self.pending=None
        self.pending_qualifies=False


class PairedChanges:
    """Descriptive change agreement on disjoint, independently paired windows.

    Absolute TCP RTT may be biased by destination selection. Compare changes
    instead, without assuming shared paths or learning a production baseline.
    Missing references break the comparison chain. No raw series is exported.
    """
    def __init__(self):
        self.previous=None
        self.last_end=None
        self.pairs=self.overlapping=self.gaps=self.changes=0
        self.active_rise=self.passive_rise=self.both_rise=0
        self.active_only_rise=self.passive_only_rise=0
        self.errors=[]

    def observe(self,start,end,active=None,passive=None):
        if (not number(start,0,2**53) or not number(end,start,2**53) or
                end-start>.5 or (self.last_end is not None and start<self.last_end) or
                (active is None)!=(passive is None) or
                (active is not None and (not number(active,0,60000) or not number(passive,0,2000)))):
            raise ValueError('Invalid paired change observation')
        if active is not None and self.pairs>=60:
            raise ValueError('Paired change budget exceeded')
        self.last_end=end
        if active is None:
            self.gaps+=1
            self.previous=None
            return
        self.pairs+=1
        if self.previous is not None:
            old_end,old_active,old_passive=self.previous
            if start-old_end<2.:
                self.overlapping+=1
                return
            if start-old_end<=8.:
                a,p=active-old_active,passive-old_passive
                self.changes+=1
                self.errors.append(abs(a-p))
                ar,pr=a>=10.,p>=10.
                self.active_rise+=int(ar)
                self.passive_rise+=int(pr)
                self.both_rise+=int(ar and pr)
                self.active_only_rise+=int(ar and not pr)
                self.passive_only_rise+=int(pr and not ar)
            else:
                self.gaps+=1
        self.previous=(end,active,passive)

    def report(self):
        from statistics import median
        return dict(pairs=self.pairs,overlapping_pairs=self.overlapping,
                    discontinuities=self.gaps,disjoint_changes=self.changes,
                    active_rises=self.active_rise,passive_rises=self.passive_rise,
                    both_rises=self.both_rise,active_only_rises=self.active_only_rise,
                    passive_only_rises=self.passive_only_rise,
                    median_absolute_change_difference_ms=round(median(self.errors),3)
                        if self.errors else None)


class Episodes:
    """Bounded aggregate detection timing, never interpolate unobserved rows."""
    def __init__(self):
        self.start=None
        self.detected=False
        self.count=self.seen=self.missed=self.incomplete=self.gaps=0
        self.max_delay=None

    def finish(self,*,incomplete=False,gap=False):
        if self.start is None:
            return
        if not self.detected:
            if gap:
                self.gaps+=1
            elif incomplete:
                self.incomplete+=1
            else:
                self.missed+=1
        self.start=None
        self.detected=False

    def observe(self,at,bad,probed):
        if not bad:
            self.finish()
            return
        if self.start is None:
            self.start=at
            self.count+=1
        if probed and not self.detected:
            self.detected=True
            self.seen+=1
            delay=at-self.start
            self.max_delay=delay if self.max_delay is None else max(self.max_delay,delay)

    def report(self):
        return dict(episodes=self.count,detected=self.seen,
                    missed_completed=self.missed,incomplete_undetected=self.incomplete,
                    gap_interrupted_undetected=self.gaps,max_detection_delay_seconds=self.max_delay)


def compare(rows,*,high_ms=30.,idle_seconds=IDLE_MAX_AGE,low_seconds=LOW_DEMAND_MAX_AGE,
            cautious=False,deadline_margin=0.):
    """Compare proposed cadence with an always-probe reference trace.

    Every row contains actual/reference active replies for evaluation.
    Only planned probes update shadow quorum/time. Skipped rows never
    contribute cached replies or pretend a current active check occurred.
    Counts of skipped bad reference rows expose blind spots, not proof
    of equivalent control or WAN outage detection.
    """
    if not number(high_ms,1,1000):
        raise ValueError('Invalid excess RTT threshold')
    cadence(idle_seconds,low_seconds)
    previous=last_active=None
    tracker=CadenceTracker(idle_seconds=idle_seconds,low_seconds=low_seconds,
                           cautious=cautious,high_ms=high_ms,deadline_margin=deadline_margin)
    outages=Episodes()
    congestion=Episodes()
    max_active_gap=0.
    totals=Counter()
    reasons=Counter()
    for row in rows:
        totals['samples']+=1
        if totals['samples']>MAX_ROWS:
            raise ValueError('Shadow trace too long')
        if (type(row) is not dict or set(row)!=set(FLAGS)|{
                'at','mode','passive','reference_replies','reference_excess_ms'} or
                not number(row['at'],0,2**53) or
                (previous is not None and row['at']<=previous) or
                type(row['reference_replies']) is not int or not 0<=row['reference_replies']<=3 or
                (row['reference_excess_ms'] is not None and
                    not number(row['reference_excess_ms'],0,60000)) or
                (row['reference_replies']<2 and row['reference_excess_ms'] is not None)):
            raise ValueError('Invalid shadow reference row')
        at=row['at']
        fields={k:row[k] for k in FLAGS}
        if previous is not None and at-previous>2.5:
            fields['strict']=True
            outages.finish(gap=True)
            congestion.finish(gap=True)
        reason=tracker.begin(at,mode=row['mode'],passive=row['passive'],**fields)
        previous=at
        reasons[reason]+=1
        missing=row['reference_replies']<2
        high=(row['reference_excess_ms'] is not None and row['reference_excess_ms']>=high_ms)
        probed=not reason.startswith('skip_')
        outages.observe(at,missing,probed)
        # An unavailable reference RTT is not evidence of a recovered RTT.
        if row['reference_excess_ms'] is None:
            congestion.finish(gap=True)
        else:
            congestion.observe(at,high,probed)
        if last_active is not None:
            max_active_gap=max(max_active_gap,at-last_active)
        if not probed:
            totals['skipped']+=1
            totals['skipped_reference_quorum_loss']+=int(missing)
            totals['skipped_reference_high_rtt']+=int(high)
            totals['skipped_reference_unknown_rtt']+=int(row['reference_excess_ms'] is None)
        else:
            totals['active_cycles']+=1
            last_active=at
            tracker.complete(at,row['reference_replies'],excess_ms=row['reference_excess_ms'])
    if not totals['samples']:
        raise ValueError('Empty shadow trace')
    outages.finish(incomplete=True)
    congestion.finish(incomplete=True)
    return dict(schema=1,**{k:totals[k] for k in ('samples','active_cycles','skipped',
        'skipped_reference_quorum_loss','skipped_reference_high_rtt','skipped_reference_unknown_rtt')},
        reference_ping_invocations=3*totals['samples'],
        shadow_ping_invocations=3*totals['active_cycles'],
        saved_ping_invocations=3*totals['skipped'],
        reasons=dict(sorted(reasons.items())),
        cadence_seconds=dict(idle=idle_seconds,low_demand=low_seconds),
        cautious_requalification=cautious,deadline_margin_seconds=deadline_margin,
        max_observed_active_gap_seconds=max_active_gap,
        reference_episodes=dict(quorum_loss=outages.report(),high_rtt=congestion.report()),
        note='Offline counterfactual only; reference RTT and quorum at skipped rows are not available to a live scheduler.')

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


def plan(*,mode,ready,pending,transition,strict,passive_comparable,passive_warning,
         passive,active_age,active_quorum):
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
        return 'idle_periodic' if active_age>=IDLE_MAX_AGE else 'skip_idle'
    if not passive_comparable or not fresh:
        return 'passive_insufficient'
    return 'low_periodic' if active_age>=LOW_DEMAND_MAX_AGE else 'skip_low'


def compare(rows,*,high_ms=30.):
    """Compare proposed cadence with an always-probe reference trace.

    Every row contains actual/reference active replies for evaluation.
    Only planned probes update shadow quorum/time. Skipped rows never
    contribute cached replies or pretend a current active check occurred.
    Counts of skipped bad reference rows expose blind spots, not proof
    of equivalent control or WAN outage detection.
    """
    if not number(high_ms,1,1000):
        raise ValueError('Invalid excess RTT threshold')
    previous=last_active=None
    quorum=False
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
        reason=plan(mode=row['mode'],passive=row['passive'],
                    active_age=None if last_active is None else at-last_active,
                    active_quorum=quorum,**fields)
        previous=at
        reasons[reason]+=1
        missing=row['reference_replies']<2
        high=(row['reference_excess_ms'] is not None and row['reference_excess_ms']>=high_ms)
        if reason.startswith('skip_'):
            totals['skipped']+=1
            totals['skipped_reference_quorum_loss']+=int(missing)
            totals['skipped_reference_high_rtt']+=int(high)
            totals['skipped_reference_unknown_rtt']+=int(row['reference_excess_ms'] is None)
        else:
            totals['active_cycles']+=1
            last_active=at
            quorum=not missing
    if not totals['samples']:
        raise ValueError('Empty shadow trace')
    return dict(schema=1,**{k:totals[k] for k in ('samples','active_cycles','skipped',
        'skipped_reference_quorum_loss','skipped_reference_high_rtt','skipped_reference_unknown_rtt')},
        reference_ping_invocations=3*totals['samples'],
        shadow_ping_invocations=3*totals['active_cycles'],
        saved_ping_invocations=3*totals['skipped'],
        reasons=dict(sorted(reasons.items())),
        note='Offline counterfactual only; reference RTT and quorum at skipped rows are not available to a live scheduler.')

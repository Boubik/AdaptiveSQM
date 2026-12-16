#!/usr/bin/env python3
"""Deterministic synthetic probe cadence comparison, no capture or network I/O."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
from hybrid_probe_shadow import compare,MAX_ROWS


def workload(samples):
    """Idle, browsing, long transfer, mixed warning, outage and recovery.

    Passive comparability is a synthetic assumption, not native validation.
    Every reference row remains independent of the shadow planner.
    """
    if type(samples) is not int or not 1<=samples<=MAX_ROWS:
        raise ValueError('Invalid shadow sample budget')
    for i in range(samples):
        phase=i%120
        mode='idle' if phase<30 or phase>=100 else 'low_demand' if phase<60 or 85<=phase<100 else 'loaded'
        fresh=30<=phase<55
        warning=phase==45
        replies=0 if 102<=phase<109 else 3
        excess=None if replies==0 else 60. if 70<=phase<75 or phase==45 else 1.
        yield dict(at=float(i),mode=mode,ready=i>=15,pending=76<=phase<80,
            transition=phase in (0,30,60,85,100),strict=phase%30==0,
            passive_comparable=fresh,passive_warning=warning,
            passive=dict(recent_samples=4 if fresh else 0,
                         latest_age_seconds=.2 if fresh else None,saturated=False),
            reference_replies=replies,reference_excess_ms=excess)


def fault_matrix(*,idle_seconds,low_seconds,cautious,deadline_margin=0.):
    """Sweep short faults over every phase of a quiet five-second period.

    The reference is synthetic and never available on a skipped cycle.
    Each case has clean prehistory and recovery. Low-demand passive coverage
    is deliberately optimistic; an active-only fault may not appear in TCP.
    """
    from collections import Counter
    result=[]
    for mode in ('idle','low_demand'):
        for fault in ('quorum_loss','high_rtt'):
            for duration in range(1,6):
                counts=Counter()
                worst=None
                for offset in range(5):
                    start=15+offset
                    rows=[]
                    for i in range(32):
                        bad=start<=i<start+duration
                        missing=bad and fault=='quorum_loss'
                        rows.append(dict(at=float(i),mode=mode,ready=True,pending=False,
                            transition=i==0,strict=False,passive_comparable=mode=='low_demand',
                            passive_warning=False,passive=dict(recent_samples=4 if mode=='low_demand' else 0,
                                latest_age_seconds=.2 if mode=='low_demand' else None,saturated=False),
                            reference_replies=0 if missing else 3,
                            reference_excess_ms=None if missing else 60. if bad else 1.))
                    report=compare(rows,idle_seconds=idle_seconds,low_seconds=low_seconds,cautious=cautious,
                                   deadline_margin=deadline_margin)
                    event=report['reference_episodes'][fault]
                    if event['episodes']!=1 or event['incomplete_undetected'] or event['gap_interrupted_undetected']:
                        raise ValueError('Invalid completed fault fixture')
                    counts['detected']+=event['detected']
                    counts['missed']+=event['missed_completed']
                    counts['saved_ping_invocations']+=report['saved_ping_invocations']
                    delay=event['max_detection_delay_seconds']
                    if delay is not None:
                        worst=delay if worst is None else max(worst,delay)
                result.append(dict(mode=mode,fault=fault,duration_seconds=duration,cases=5,
                    detected=counts['detected'],missed=counts['missed'],
                    saved_ping_invocations=counts['saved_ping_invocations'],
                    max_detection_delay_seconds=worst))
    return dict(cadence_seconds=dict(idle=idle_seconds,low_demand=low_seconds),
                cautious_requalification=cautious,deadline_margin_seconds=deadline_margin,
                cases=sum(r['cases'] for r in result),groups=result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=3600)
    parser.add_argument('--compare-cadence',action='store_true',
                        help='Compare identical synthetic traces at 1/1, 2/2, 3/2 and 5/3 seconds')
    parser.add_argument('--fault-matrix',action='store_true',help='Sweep synthetic short faults at all phase offsets')
    parser.add_argument('--cautious',action='store_true',help='Require two clean full active rounds before skipping')
    parser.add_argument('--deadline-margin',type=float,default=0.,
                        help='Anticipate a bounded next scheduling interval in seconds (0–2.5)')
    args=parser.parse_args()
    if args.fault_matrix:
        result=dict(schema=1,production_authorization=False,variants=[
            fault_matrix(idle_seconds=idle,low_seconds=low,cautious=args.cautious,
                         deadline_margin=args.deadline_margin)
            for idle,low in ((1,1),(2,2),(3,2),(5,3))],
            note='Synthetic completed fault episodes; misses are expected research findings, not production authorization.')
    elif args.compare_cadence:
        result=dict(schema=1,variants=[
            compare(workload(args.samples),idle_seconds=idle,low_seconds=low,cautious=args.cautious,
                    deadline_margin=args.deadline_margin)
            for idle,low in ((1,1),(2,2),(3,2),(5,3))])
    else:
        result=compare(workload(args.samples),cautious=args.cautious,deadline_margin=args.deadline_margin)
    print(json.dumps(result,sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()

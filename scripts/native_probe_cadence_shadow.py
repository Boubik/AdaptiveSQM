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


def fault_matrix(*,idle_seconds,low_seconds,cautious,phase_offsets=5):
    """Sweep short faults over every phase of a quiet five-second period.

    The reference is synthetic and never available on a skipped cycle.
    Each case has clean prehistory and recovery. Low-demand passive coverage
    is deliberately optimistic; an active-only fault may not appear in TCP.
    """
    from collections import Counter
    if type(phase_offsets) is not int or phase_offsets not in (5,30):
        raise ValueError('Invalid fault matrix phase budget')
    result=[]
    for mode in ('idle','low_demand'):
        for fault in ('quorum_loss','high_rtt'):
            for duration in range(1,6):
                counts=Counter()
                worst=None
                for offset in range(phase_offsets):
                    start=15+offset
                    rows=[]
                    for i in range(27+phase_offsets):
                        bad=start<=i<start+duration
                        missing=bad and fault=='quorum_loss'
                        rows.append(dict(at=float(i),mode=mode,ready=True,pending=False,
                            transition=i==0,strict=False,passive_comparable=mode=='low_demand',
                            passive_warning=False,passive=dict(recent_samples=4 if mode=='low_demand' else 0,
                                latest_age_seconds=.2 if mode=='low_demand' else None,saturated=False),
                            reference_replies=0 if missing else 3,
                            reference_excess_ms=None if missing else 60. if bad else 1.))
                    report=compare(rows,idle_seconds=idle_seconds,low_seconds=low_seconds,cautious=cautious)
                    event=report['reference_episodes'][fault]
                    if event['episodes']!=1 or event['incomplete_undetected'] or event['gap_interrupted_undetected']:
                        raise ValueError('Invalid completed fault fixture')
                    counts['detected']+=event['detected']
                    counts['missed']+=event['missed_completed']
                    counts['saved_ping_invocations']+=report['saved_ping_invocations']
                    delay=event['max_detection_delay_seconds']
                    if delay is not None:
                        worst=delay if worst is None else max(worst,delay)
                result.append(dict(mode=mode,fault=fault,duration_seconds=duration,cases=phase_offsets,
                    detected=counts['detected'],missed=counts['missed'],
                    saved_ping_invocations=counts['saved_ping_invocations'],
                    max_detection_delay_seconds=worst))
    return dict(cadence_seconds=dict(idle=idle_seconds,low_demand=low_seconds),
                cautious_requalification=cautious,cases=sum(r['cases'] for r in result),groups=result)


def balanced_matrix(*,summary_only=False):
    """Equal phase representation for 1, 2, 3 and 5 second cadences.

    The 30 offset sweep is a common multiple of the candidate periods.
    Every mode/fault/duration gets the same number of completed cases.
    Report both policies on exactly the same synthetic traces. Never
    extrapolate missed-episode frequency to a real WAN.
    """
    if type(summary_only) is not bool:
        raise ValueError('Invalid matrix projection')
    variants=[]
    offsets=30
    for cautious in (False,True):
        for idle,low in ((1,1),(2,2),(3,2),(5,3)):
            matrix=fault_matrix(idle_seconds=idle,low_seconds=low,cautious=cautious,
                                phase_offsets=offsets)
            groups=matrix['groups']
            cases=matrix['cases']
            detected=sum(r['detected'] for r in groups)
            missed=sum(r['missed'] for r in groups)
            saved=sum(r['saved_ping_invocations'] for r in groups)
            reference=cases*(27+offsets)*3
            delays=[r['max_detection_delay_seconds'] for r in groups
                    if r['max_detection_delay_seconds'] is not None]
            matrix['summary']=dict(detected=detected,missed=missed,
                missed_one_second=sum(r['missed'] for r in groups if r['duration_seconds']==1),
                max_detection_delay_seconds=max(delays) if delays else None,
                reference_ping_invocations=reference,
                saved_ping_invocations=saved,
                saved_ping_percent=round(100*saved/reference,2))
            if detected+missed!=cases or not 0<=saved<=reference:
                raise ValueError('Invalid balanced fault accounting')
            if summary_only:
                del matrix['groups']
            variants.append(matrix)
    return dict(schema=1,production_authorization=False,phase_offsets=offsets,
                cases_per_variant=600,variants=variants,
                note='Balanced synthetic cases, not real outage probabilities or production authorization.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=3600)
    parser.add_argument('--compare-cadence',action='store_true',
                        help='Compare identical synthetic traces at 1/1, 2/2, 3/2 and 5/3 seconds')
    parser.add_argument('--fault-matrix',action='store_true',help='Sweep synthetic short faults at five phase offsets')
    parser.add_argument('--balanced-fault-matrix',action='store_true',
                        help='Compare both policies on 30 phase offsets per fault group')
    parser.add_argument('--summary',action='store_true',help='omit per-group detail from balanced matrix')
    parser.add_argument('--cautious',action='store_true',help='Require two clean full active rounds before skipping')
    args=parser.parse_args()
    if args.summary and not args.balanced_fault_matrix:
        parser.error('Summary requires the balanced fault matrix')
    if args.balanced_fault_matrix:
        if args.fault_matrix or args.compare_cadence or args.cautious:
            parser.error('Balanced fault matrix already includes all variants and both policies')
        result=balanced_matrix(summary_only=args.summary)
    elif args.fault_matrix:
        result=dict(schema=1,production_authorization=False,variants=[
            fault_matrix(idle_seconds=idle,low_seconds=low,cautious=args.cautious)
            for idle,low in ((1,1),(2,2),(3,2),(5,3))],
            note='Synthetic completed fault episodes; misses are expected research findings, not production authorization.')
    elif args.compare_cadence:
        result=dict(schema=1,variants=[
            compare(workload(args.samples),idle_seconds=idle,low_seconds=low,cautious=args.cautious)
            for idle,low in ((1,1),(2,2),(3,2),(5,3))])
    else:
        result=compare(workload(args.samples),cautious=args.cautious)
    print(json.dumps(result,sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()

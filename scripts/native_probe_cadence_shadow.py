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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=3600)
    parser.add_argument('--compare-cadence',action='store_true',
                        help='Compare identical synthetic traces at 1/1, 2/2, 3/2 and 5/3 seconds')
    args=parser.parse_args()
    if args.compare_cadence:
        result=dict(schema=1,variants=[
            compare(workload(args.samples),idle_seconds=idle,low_seconds=low)
            for idle,low in ((1,1),(2,2),(3,2),(5,3))])
    else:
        result=compare(workload(args.samples))
    print(json.dumps(result,sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()

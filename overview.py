#!/usr/bin/env python3
"""Fixed read-only configd entry point; never accepts request parameters."""
import json
import math
import sys
from pathlib import Path
import adaptive_sqm as sqm

STATE = Path('/var/db/adaptive_sqm')

def number(value):
    return value if type(value) in (int,float) and math.isfinite(value) else None

def pair(value):
    if not isinstance(value,(list,tuple)) or len(value)!=2:
        return [None,None]
    return [number(x) for x in value]

def project(row):
    """Do not export internal PIDs, IP addresses, config, journal or raw logs."""
    return dict(updated_at=number(row.get('updated_at')),
                limit_mbps=pair(row.get('limit_mbps')),
                traffic_mbps=pair(row.get('traffic_mbps')),
                excess_rtt_ms=number(row.get('excess_rtt_ms')),
                baseline_ready=row.get('baseline_ready') is True,
                probe_quorum=row.get('probe_quorum') is True,
                probe_replies=number(row.get('probe_replies')),
                snapshot_interval_seconds=number(row.get('snapshot_interval_seconds')),
                profile=row.get('profile') if isinstance(row.get('profile'),str) and row['profile'] in sqm.PROFILES else None,
                mode=row.get('mode') if row.get('mode') in ('apply_service','observe') else None)

def overview(state=STATE):
    sample=sqm.load_metrics(state)
    result=dict(schema=1,version=sqm.VERSION,available=sample is not None,
                sample=project(sample) if sample is not None else None,
                history_available=True,history=[])
    try:
        result['history']=[project(row) for row in sqm.read_history(state,120)]
    except (OSError,ValueError,TypeError,KeyError):
        result['history_available']=False
    return result

def main():
    if len(sys.argv)!=1:
        return 2
    print(json.dumps(overview(),allow_nan=False,separators=(',',':')))
    return 0

if __name__=='__main__':
    sys.exit(main())

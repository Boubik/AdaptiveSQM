"""Offline exact parity and CPU experiment for publication probe statistics."""
import hashlib
import json
from pathlib import Path
from random import Random
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
from isolated_telemetry import PublicationProbeWindow


def trace():
    rng=Random(61215)
    rows=[]
    for i in range(3500):
        # Duplicates, stable targets, rotating non-response, complete
        # misses and changes in delay; no actual ICMP traffic.
        rows.append(tuple(None if (i%97==0 or rng.randrange(14)==0) else
                          rng.choice((0.,8.125,10.,10.,12.5,40.,60000.))
                          for _ in range(3)))
    return rows


def run_mode(rows,incremental):
    window=PublicationProbeWindow() if incremental else sqm.ProbeTelemetry()
    digest=hashlib.sha256()
    started=time.process_time()
    for row in rows:
        window.add(row if incremental else dict(zip(sqm.TARGETS,row)))
        summary=window.summary()
        digest.update(json.dumps(summary,sort_keys=True,separators=(',',':'),
                                 allow_nan=False).encode('ascii'))
    return dict(samples=len(rows),digest=digest.hexdigest(),
                cpu_seconds=round(time.process_time()-started,6),last=summary)


def run():
    rows=trace()
    reference=run_mode(rows,False)
    incremental=run_mode(rows,True)
    return dict(schema=1,match=reference['digest']==incremental['digest'],
                reference=reference,incremental=incremental,
                note='Synthetic publication-only CPU includes output hashing; not physical WAN or broker CPU.')


if __name__=='__main__':
    result=run()
    print(json.dumps(result,sort_keys=True,allow_nan=False))
    raise SystemExit(0 if result['match'] else 2)

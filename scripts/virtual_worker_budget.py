"""Offline controller-only cost/parity experiment; no privileged I/O."""
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
from sqm_controller import Controller
from controller_channel import Engine

INITIAL=[200000,41000]
FLOORS=[40000,8000]
CAPS=[300000,60000]
SAMPLES=3500


def run_mode(diagnostics):
    ctl=Controller((40.,8.),(300.,60.),diagnostic_history=diagnostics)
    ctl.learned_hint=[220.,45.]
    engine=Engine(ctl,INITIAL,FLOORS,CAPS)
    digest=hashlib.sha256()
    decisions=0
    start=time.process_time()
    for i in range(1,SAMPLES+1):
        down,up=(v/1000 for v in engine.rates)
        phase=(i-1)//250%7
        traffic=((.2,.1),(down*.98,.1),(.2,up*.96),(down*.85,up*.90),
                 (down*.90,.2),(.2,up*.92),(.2,.1))[phase]
        delay=(.2,2.,3.,45.,80.,65.,.2)[phase]
        quorum=not (i%173 in (0,1))
        message=dict(schema=1,kind='sample',sequence=i,at=float(i),rates=list(engine.rates),
            traffic=list(traffic),delay=delay if quorum else None,raw=delay if quorum else None,
            ready=quorum and i>15,quality=quorum,quorum=quorum)
        proposal=engine.step(message)
        decision=proposal['decision']
        if decision is not None:
            decisions+=1
            rates=list(engine.rates)
            rates[decision[0]]=decision[1]
            engine.acknowledge(dict(schema=1,kind='applied',sequence=i,rates=rates))
        # Compare actual control state, not diagnostic histories or their
        # intentionally different state hashes. No timing in parity digest.
        row=[decision,engine.rates,ctl.reason,ctl.probe,ctl.feedback,ctl.last_result,
             ctl.feedback_result,ctl.retry_delay,ctl.increase_scale,ctl.blocked_until,
             ctl.down_until,ctl.no_response,ctl.learned_hint,list(ctl.hist)]
        digest.update(json.dumps(row,separators=(',',':'),allow_nan=False).encode('ascii'))
    return dict(samples=SAMPLES,decisions=decisions,control_digest=digest.hexdigest(),
        cpu_seconds=round(time.process_time()-start,6),diagnostic_rows=len(ctl.telemetry)+
        sum(map(len,ctl.capacity))+sum(map(len,ctl.capacity_evidence.blocks)),
        final_rates_kbit=list(engine.rates))


def run():
    full,lean=run_mode(True),run_mode(False)
    return dict(schema=1,match=full['control_digest']==lean['control_digest'],
        full=full,lean=lean,note='Synthetic controller-only CPU includes parity hashing; not broker/native CPU or target performance.')


if __name__=='__main__':
    row=run()
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    raise SystemExit(0 if row['match'] else 2)

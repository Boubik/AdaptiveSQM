#!/usr/bin/env python3
"""Portable, deterministic controller reference vectors. No network or state I/O.

For offline regression and future language differential testing, not a
broker protocol or a live shaper proposal. All rates/traffic in kbit/s,
all times and excess RTT in integer milliseconds/microseconds respectively.
"""
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
from sqm_controller import Controller,observable_rate_kbit
from controller_replay import cases


def traces():
    for name,rows in cases():
        yield name,(40000,8000),(300000,60000),(200000,41000),[
            (i*1000,tuple(round(v*1000) for v in row[:2]),
             *(None if v is None else round(v*1000) for v in row[2:4]),
             *row[4:]) for i,row in enumerate(rows,1)]
    # Non-default link rates, time gaps and exact threshold boundaries.
    for name,floors,caps,initial,traffic in (
            ('slow_link',(100,50),(2000,500),(500,200),(490,5)),
            ('gigabit_link',(200000,80000),(2000000,1500000),(1000000,100000),(980000,1000))):
        yield name,floors,caps,initial,[
            (i*1000,traffic,500,500,True,True) for i in range(1,17)]
    yield 'jitter_and_gap',(40000,8000),(300000,60000),(200000,41000),[
        (at,(195000,1000),500,500,True,True)
        for at in (1000,2200,3200,4400,5400,9000,10200,11400,12600,13800,15000)]
    yield 'threshold_boundaries',(40000,8000),(300000,60000),(200000,41000),[
        (i*1000,(195000,1000),delay,delay,True,True)
        for i,delay in enumerate((19999,20000,20001,29999,30000,30001,
                                  49999,50000,50001,50000,50000,50000),1)]

    normal=(40000,8000),(300000,60000),(200000,41000)
    for name in ('quality_recovery','baseline_recovery','filtered_spike_recovery'):
        yield name,*normal,[
            (i*1000,(195000,1000),35000 if name=='filtered_spike_recovery' and i==5 else 500,
             500,not(name=='baseline_recovery' and i<=8),
             not(name=='quality_recovery' and i==5)) for i in range(1,17)]
    yield 'fast_samples',*normal,[
        (i*250,(195000,1000),500,500,True,True) for i in range(1,25)]
    yield 'load_disappears',*normal,[
        (i*1000,(195000,1000) if i<=5 else (100,100),500,500,True,True)
        for i in range(1,17)]
    yield 'capacity_cliff',*normal,[
        (i*1000,(60000,1000),90000,90000,True,True)
        for i in range(1,21)]
    yield 'short_spike',*normal,[
        (i*1000,(1000,39000),90000 if i==4 else 500,90000 if i==4 else 500,True,True)
        for i in range(1,9)]

    yield 'exact_integer_step',(31000,6000),(2000000,2000000),(155000,30000),[
        (i*1000,(154000,1000),500,500,True,True) for i in range(1,17)]
    yield 'filtered_caution',*normal,[
        (i*1000,(195000,1000),25000 if i==2 else 500,500,True,True) for i in range(1,17)]


def corpus():
    source=(ROOT/'sqm_controller.py').read_bytes()
    output=[]
    for name,floors,caps,initial,trace in traces():
        ctl=Controller(tuple(v/1000 for v in floors),tuple(v/1000 for v in caps))
        rates=initial
        steps=[]
        for at,traffic,delay,raw,ready,quality in trace:
            inputs=dict(at_ms=at,rates_kbit=list(rates),traffic_kbit=list(traffic),
                        delay_us=delay,raw_us=raw,baseline_ready=ready,probe_quality=quality)
            current=tuple(v/1000 for v in rates)
            decision=ctl.step(at/1000,current,tuple(v/1000 for v in traffic),
                              None if delay is None else delay/1000,ready,
                              None if raw is None else raw/1000,quality)
            proposed=None
            if decision is not None:
                direction,new,reason=decision
                rate=round(new*1000)
                if (type(direction) is not int or direction not in (0,1) or
                        not observable_rate_kbit(rate) or not floors[direction]<=rate<=caps[direction] or
                        rate==rates[direction] or abs(new*1000-rate)>1e-6):
                    raise ValueError('Invalid reference decision')
                proposed=dict(direction=direction,rate_kbit=rate,reason=reason)
                ctl.applied(at/1000,current,decision)
                rates=tuple(rate if i==direction else value for i,value in enumerate(rates))
            steps.append(dict(input=inputs,expected=dict(proposal=proposed,reason=ctl.reason,
                                                         next_rates_kbit=list(rates))))
        output.append(dict(name=name,floors_kbit=list(floors),caps_kbit=list(caps),
                           initial_rates_kbit=list(initial),thresholds_us=[20000,30000,50000],
                           steps=steps))
    return dict(schema=1,production_authorization=False,controller_sha256=hashlib.sha256(source).hexdigest(),
                semantics='pure_controller_virtual_apply',cases=output)


def encode():
    return json.dumps(corpus(),sort_keys=True,separators=(',',':'),allow_nan=False)


if __name__=='__main__':
    print(encode())

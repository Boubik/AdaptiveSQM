#!/usr/bin/env python3
"""Deterministic, no-native-I/O long-run regression for the isolated broker.

The clock, traffic, RTTs, kernel state and worker transport are virtual.
Recovery journals use real temporary files. This is not a capacity benchmark,
FreeBSD acceptance test, or prediction of physical link behaviour.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
import json
import tempfile
from unittest.mock import patch

from virtual_regulation_fixture import Virtual, LocalClient, sqm
import session_lifecycle

INITIAL=(155000,30000)
FLOORS=(31000,6000)
CAPS=(200000,41000)


def require(condition,message):
    if not condition:
        raise ValueError(message)


def workload(index,rates):
    """Repeat idle, clean demand, congestion, mixed traffic and no-gain phases."""
    phase=index%900
    down,up=rates
    if phase<90:
        return (.4,.2),(10.,12.,14.)
    if phase<210:
        return (min(down*.98,190.),.5),(10.,12.,14.)
    if phase<300:
        return (min(down*.96,145.),.5),(95.,97.,99.)
    if phase<390:
        return (.5,min(up*.98,39.)),(10.,12.,14.)
    if phase<480:
        return (.5,min(up*.94,25.)),(85.,87.,89.)
    if phase<570:
        return (down*.85,up*.85),(45.,47.,49.)
    if phase<660:
        return (.4,.2),(10.,12.,14.)
    if phase<750:
        return (min(down*.98,155.),.5),(10.,12.,14.)
    return (.4,.2),(10.,12.,14.)


def run(samples=12000,*,inject_recovery=True,lean=False,mixed_light=False):
    if (type(samples) is not int or not 1<=samples<=86400 or
            any(type(v) is not bool for v in (inject_recovery,lean,mixed_light))):
        raise ValueError('Invalid virtual soak budget')
    with tempfile.TemporaryDirectory(prefix='sqm-soak-') as directory:
        v=Virtual(directory,INITIAL,FLOORS,CAPS)
        v.collector.compact_poll=True
        v.collector.lean_idle=lean
        v.collector.lean_demand=lean
        operations=Counter()
        def counted(name,operation):
            def call(*args,**kwargs):
                operations[name]+=1
                return operation(*args,**kwargs)
            return call
        v.reader.snapshot=counted('reader_snapshots',v.reader.snapshot)
        v.reader.route=counted('reader_routes',v.reader.route)
        v.backend.ops.snapshot=counted('backend_snapshots',v.backend.ops.snapshot)
        events=Counter()
        totals=Counter()
        starts=0
        previous=None
        active=[]
        last_write_count=0
        injected=set()
        sample_index=0
        # An accidental native command is a test failure, even in a fixture.
        @contextmanager
        def worker(rates,holds,budget):
            nonlocal starts
            require(not active,'Overlapping virtual workers')
            client=LocalClient(rates,holds,floors=FLOORS,caps=CAPS)
            starts+=1
            active.append(client)
            def alive():
                require(not client.closed and client.sequence<budget,'Worker budget exhausted')
            try:
                yield client,alive
            finally:
                client.close()
                active.remove(client)

        def wait():
            nonlocal sample_index
            sample_index+=1
            traffic,rtt=workload(sample_index,v.live[1])
            # Faults are injected only in idle phases, outside a probe.
            # A timing gap and a quorum loss are far apart in each repeat.
            phase=sample_index%900
            if mixed_light and 570<=phase<660:
                traffic=(6.,1.2)
            if inject_recovery and phase in (40,680):
                require(v.backend.gain.probe is None,'Fault fixture overlaps pending gain')
                injected.add(sample_index)
                if phase==40:
                    v.advance(traffic,rtt)
                    v.now+=3.
                    return
                rtt=(None,None,14.)
            v.advance(traffic,rtt)

        def quorum_wait(seconds=2.):
            v.now+=seconds
            v.rtts=(10.,12.,14.)

        def notice(outcome,reason):
            events[reason+':'+outcome]+=1

        def lifecycle(event,**fields):
            events[event+':'+str(fields.get('outcome',''))]+=1

        def publish(row):
            nonlocal previous,last_write_count
            totals['samples']+=1
            kind=('full' if row.get('full_observation',True) else
                  'low_demand' if row.get('low_demand_observation',False) else 'idle')
            totals[kind]+=1
            require(kind=='full' or not (row['committed'] or row['gain_confirmed']),
                    'Telemetry-only sample authorized mutation')
            before=tuple(row['observed_rates_kbit'])
            after=tuple(row['verified_rates_kbit'])
            require(row['sequence']==totals['samples'],'Noncontiguous published samples')
            require(previous is None or before==previous,'Discontinuous published rates')
            require(after==v.policy.rates==tuple(round(x*1000) for x in v.live[1]),
                    'Unverified native rate published')
            require(all(lo<=r<=hi for lo,r,hi in zip(FLOORS,after,CAPS)),'Out-of-bounds rates')
            changed=[i for i in range(2) if before[i]!=after[i]]
            require(len(changed)==int(row['committed']),'Unexpected mutation')
            require(len(v.writes)-last_write_count==int(row['committed']),'Unaccounted write')
            journal=v.journal()
            require(journal['initial']==[155.,30.] and journal['allowed']==[
                [x/1000 for x in after]],'Unsettled journal at publication')
            marker=journal.get('unconfirmed_increase')
            if marker is not None:
                require(v.backend.gain.probe is not None,'Journal probe without independent state')
            if changed:
                i=changed[0]
                delta=after[i]-before[i]
                require(-max(1,before[i]*15//100)<=delta<=min(5000,max(1,before[i]*3//100)),
                        'Mutation outside step envelope')
                totals['increases' if delta>0 else 'decreases']+=1
                if delta>0:
                    require(marker is not None,'Increase missing recovery marker')
            if row['gain_confirmed'] or row['verified_rollback']:
                require(marker is None and v.backend.gain.probe is None,'Unresolved gain outcome')
            totals['gains']+=int(row['gain_confirmed'])
            totals['rollbacks']+=int(row['verified_rollback'])
            last_write_count=len(v.writes)
            previous=after

        with patch.object(sqm,'run',side_effect=ValueError('Unexpected native command in virtual soak')):
            result=session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
                count=samples,stopping=lambda:False,wait=wait,publish=publish,progress=lambda:None,
                resync_notice=notice,quorum_wait=quorum_wait,lifecycle_notice=lifecycle)
        require(result['samples']==samples==totals['samples'],'Incomplete soak')
        require(result['commits']==totals['increases']+totals['decreases'],'Commit count mismatch')
        require(result['gain_confirmations']==totals['gains'],'Gain count mismatch')
        require(starts==result['rotations']+1 and not active,'Worker lifecycle mismatch')
        require(not v.path.exists() and v.live[1]==(155.,30.) and v.policy.closed,
                'Clean restoration failed')
        return dict(result,virtual_elapsed_seconds=v.now,worker_starts=starts,
                    fault_injections=len(injected),increases=totals['increases'],
                    decreases=totals['decreases'],rollbacks=totals['rollbacks'],
                    events=dict(sorted(events.items())),
                    measurement_mode='lean' if lean else 'strict_compact',
                    observations={k:totals[k] for k in ('full','idle','low_demand')},
                    virtual_operations={k:operations[k] for k in
                        ('reader_snapshots','reader_routes','backend_snapshots')})


def compare(samples=3600,*,inject_recovery=True):
    """Same phase schedule and seed, independently regulated virtual links.

    Demand in saturated phases follows each run's current limits; therefore
    this is not an identical packet trace or a physical performance result.
    Never claim equivalent outcomes just because operation counts decrease.
    """
    strict=run(samples,inject_recovery=inject_recovery,mixed_light=True)
    lean=run(samples,inject_recovery=inject_recovery,lean=True,mixed_light=True)
    delta={k:strict['virtual_operations'][k]-lean['virtual_operations'][k]
           for k in strict['virtual_operations']}
    return dict(schema=1,strict=strict,lean=lean,operations_saved=delta,
                note='Virtual operation counts, not CPU or native commands; traffic phases are rate-relative.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=12000)
    parser.add_argument('--no-recovery-injections',action='store_true')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--lean',action='store_true')
    modes.add_argument('--compare-measurement',action='store_true')
    args=parser.parse_args()
    if args.compare_measurement:
        result=compare(args.samples,inject_recovery=not args.no_recovery_injections)
    else:
        result=run(args.samples,inject_recovery=not args.no_recovery_injections,lean=args.lean)
    print(json.dumps(result,sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()

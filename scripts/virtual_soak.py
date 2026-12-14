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


def run(samples=12000,*,inject_recovery=True):
    if type(samples) is not int or not 1<=samples<=86400 or type(inject_recovery) is not bool:
        raise ValueError('Invalid virtual soak budget')
    with tempfile.TemporaryDirectory(prefix='sqm-soak-') as directory:
        v=Virtual(directory,INITIAL,FLOORS,CAPS)
        v.collector.compact_poll=True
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
                    events=dict(sorted(events.items())))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=12000)
    parser.add_argument('--no-recovery-injections',action='store_true')
    args=parser.parse_args()
    print(json.dumps(run(args.samples,inject_recovery=not args.no_recovery_injections),
                     sort_keys=True,allow_nan=False))


if __name__=='__main__':
    main()

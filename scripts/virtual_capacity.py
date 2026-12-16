"""Deterministic capacity-transition fixture, not a physical line model."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual, LocalClient, sqm
from supervised_runtime import Config
from session_lifecycle import restore_clean


def run(down_cap,*,diagnostic_history=True):
    initial=(200000,30000)
    config=Config('pppoe0','a'*64,sqm.DEFAULT_TARGETS,(None,None),
                  (down_cap,41.),(20.,30.,50.),None).validate()
    floors,caps=config.bounds(initial)
    with tempfile.TemporaryDirectory() as tmp:
        v=Virtual(tmp,initial,floors,caps)
        client=LocalClient(initial,floors=floors,caps=caps,diagnostic_history=diagnostic_history)
        cycle=v.cycle(client,lambda:None)
        phase_rates={}
        phase_metrics={}
        gains=0
        rollbacks=0
        with patch.object(sqm,'run',side_effect=ValueError('Native I/O prohibited')):
            try:
                cycle.start()
                # Idle calibration, sustained load, capacity upgrade, drop,
                # and sustained load after the physical link recovers.
                for i in range(1,3201):
                    capacity=200. if i<=400 else 260. if i<=1500 else 130. if i<=2000 else 260.
                    phase=400 if i<=400 else 1500 if i<=1500 else 2000 if i<=2000 else 3200
                    start={400:1,1500:401,2000:1501,3200:2001}[phase]
                    target=min(capacity,caps[0]/1000)
                    metrics=phase_metrics.setdefault(phase,dict(samples=0,loaded_samples=0,
                        above_capacity_samples=0,high_delay_samples=0,writes=0,gains=0,rollbacks=0,
                        first_settled_near_target_sample=None,near_target_samples=0,
                        delivered_mbps_sum=0.))
                    rate=v.live[1][0]
                    before_writes=len(v.writes)
                    traffic=(.4,.2) if i<=30 else (min(capacity,rate)*.98,.5)
                    excess=80. if i>30 and rate>capacity*1.02 else 0.
                    v.advance(traffic,(10.+excess,12.+excess,14.+excess))
                    row=cycle.step()
                    gains+=int(row['gain_confirmed'])
                    rollbacks+=int(row['verified_rollback'])
                    if i in (400,1500,2000,3200):
                        phase_rates[i]=v.live[1][0]
                    if not all(lo<=r<=hi for lo,r,hi in zip(floors,v.policy.rates,caps)):
                        raise ValueError('Rate escaped configured bounds')
                    journal=v.journal()
                    if journal['allowed']!=[list(v.live[1])]:
                        raise ValueError('Unsettled recovery journal')
                    metrics['samples']+=1
                    metrics['writes']+=len(v.writes)-before_writes
                    metrics['gains']+=int(row['gain_confirmed'])
                    metrics['rollbacks']+=int(row['verified_rollback'])
                    if i>30:
                        metrics['loaded_samples']+=1
                        metrics['above_capacity_samples']+=int(rate>capacity*1.02)
                        metrics['high_delay_samples']+=int(excess>=30.)
                        metrics['delivered_mbps_sum']+=traffic[0]
                        # Never count an in-flight upward probe as settled.
                        settled='unconfirmed_increase' not in journal
                        near=.90*target<=v.live[1][0]<=1.02*target
                        if settled and near:
                            metrics['near_target_samples']+=1
                            if metrics['first_settled_near_target_sample'] is None:
                                metrics['first_settled_near_target_sample']=i-start+1
                client.close()
                restore_clean(v.backend,initial)
                if v.path.exists() or v.live[1]!=(200.,30.):
                    raise ValueError('Clean recovery failed')
            finally:
                cycle.close()
        for metrics in phase_metrics.values():
            total=metrics.pop('delivered_mbps_sum')
            n=metrics['loaded_samples']
            metrics['mean_delivered_mbps']=round(total/n,3) if n else None
        return dict(cap_kbit=caps[0],phase_rates=phase_rates,phase_metrics=phase_metrics,
                    gains=gains,rollbacks=rollbacks,restored=True)

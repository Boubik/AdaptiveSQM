"""Deterministic capacity-transition fixture, not a physical line model."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from virtual_regulation_fixture import Virtual, LocalClient, sqm
from supervised_runtime import Config
from session_lifecycle import restore_clean


def run(down_cap,*,diagnostic_history=True,upload=False):
    initial=(200000,30000)
    config=Config('pppoe0','a'*64,sqm.DEFAULT_TARGETS,(None,None),
                  (down_cap,41.),(20.,30.,50.),None).validate()
    floors,caps=config.bounds(initial)
    with tempfile.TemporaryDirectory() as tmp:
        v=Virtual(tmp,initial,floors,caps)
        client=LocalClient(initial,floors=floors,caps=caps,diagnostic_history=diagnostic_history)
        cycle=v.cycle(client,lambda:None)
        phase_rates={}
        gains=0
        rollbacks=0
        with patch.object(sqm,'run',side_effect=ValueError('Native I/O prohibited')):
            try:
                cycle.start()
                # Idle calibration, sustained load, capacity upgrade, drop,
                # and sustained load after the physical link recovers.
                for i in range(1,3201):
                    capacity=200. if i<=400 else 260. if i<=1500 else 130. if i<=2000 else 260.
                    rate=v.live[1][int(upload)]
                    if upload:
                        capacity=40. if i<=1500 else 23. if i<=2000 else 40.
                    traffic=(.4,.2) if i<=30 else (min(capacity,rate)*.98,.5)
                    if upload and i>30:
                        traffic=(.5,min(capacity,rate))
                    excess=80. if i>30 and rate>capacity*1.02 else 0.
                    v.advance(traffic,(10.+excess,12.+excess,14.+excess))
                    row=cycle.step()
                    gains+=int(row['gain_confirmed'])
                    rollbacks+=int(row['verified_rollback'])
                    if i in (400,1500,2000,3200):
                        phase_rates[i]=v.live[1][int(upload)]
                    if not all(lo<=r<=hi for lo,r,hi in zip(floors,v.policy.rates,caps)):
                        raise ValueError('Rate escaped configured bounds')
                    if v.journal()['allowed']!=[list(v.live[1])]:
                        raise ValueError('Unsettled recovery journal')
                client.close()
                restore_clean(v.backend,initial)
                if v.path.exists() or v.live[1]!=(200.,30.):
                    raise ValueError('Clean recovery failed')
            finally:
                cycle.close()
        return dict(cap_kbit=caps[int(upload)],phase_rates=phase_rates,
                    gains=gains,rollbacks=rollbacks,restored=True)

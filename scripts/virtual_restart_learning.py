"""End-to-end virtual restart comparison, no live shaper or network operations."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from virtual_regulation_fixture import Virtual,LocalClient,sqm
from supervised_runtime import LearnedRates
from session_lifecycle import restore_clean

INITIAL=(155000,30000)
FLOORS=(31000,6000)
CAPS=(189300,41000)
TARGET=CAPS[0]
UPLOAD_CAPS=(CAPS[0],35500)
WALL=100000.


def session(directory,*,route,wall,learn,capacity=None,idle_only=False,direction=0):
    if type(direction) is not int or direction not in (0,1):
        raise ValueError('Invalid restart fixture direction')
    caps=CAPS if direction==0 else UPLOAD_CAPS
    target=caps[direction]
    if capacity is None:
        capacity=target/1000
    v=Virtual(directory,INITIAL,FLOORS,caps,route=route)
    path=Path(directory)/'learned-rates.json'
    memory=LearnedRates(path,v.policy,clock=lambda:wall+v.now,scope=v.reader.source) if learn else None
    hints=memory.hints() if memory else (None,None)
    client=LocalClient(INITIAL,floors=FLOORS,caps=caps,learned=hints)
    cycle=v.cycle(client,lambda:None,learned_ceiling=memory.hints if memory else None)
    gains=0
    reached=None
    initial=v.journal()['initial']
    try:
        cycle.start()
        for i in range(1,(301 if direction==0 else 751) if not idle_only else 31):
            rate=v.live[1][direction]
            idle=i<=16 or idle_only
            traffic=(.4,.2) if idle else (min(capacity,rate)*.98,.5) if direction==0 else (.5,min(capacity,rate)*.98)
            excess=80. if not idle and rate>capacity*1.02 else 0.
            v.advance(traffic,(10.+excess,12.+excess,14.+excess))
            row=cycle.step()
            if memory:
                memory.observe(row)
            gains+=int(row['gain_confirmed'])
            receipt=v.journal()
            if receipt['initial']!=initial or receipt['allowed']!=[list(v.live[1])]:
                raise ValueError('Restart fixture changed recovery anchor')
            if idle and v.writes:
                raise ValueError('Stored advice authorized an idle write')
            if v.policy.rates[1-direction]!=INITIAL[1-direction]:
                raise ValueError('Restart fixture changed unloaded direction')
            if v.policy.rates[direction]==target and row['gain_confirmed']:
                reached=i
                break
        last=v.policy.rates
        writes=list(v.writes)
        client.close()
        restore_clean(v.backend,INITIAL)
        if v.path.exists() or v.live[1]!=tuple(x/1000 for x in INITIAL):
            raise ValueError('Restart fixture failed clean recovery')
        return dict(hints_kbit=list(hints),target_confirmed_at_sample=reached,
                    samples=i,gains=gains,last_rates_kbit=list(last),writes=len(writes),
                    increases=sum(index==direction and rate>INITIAL[direction]/1000 for index,rate in writes),
                    restored=True)
    finally:
        cycle.close()


def run(direction=0):
    with tempfile.TemporaryDirectory() as tmp,patch.object(sqm,'run',
            side_effect=ValueError('Native I/O prohibited')):
        root=Path(tmp)
        dirs={name:root/name for name in ('seed','cold','warm','idle','reduced','expired')}
        for d in dirs.values():
            d.mkdir(mode=0o700)
        seed=session(dirs['seed'],route='b'*64,wall=WALL,learn=True,direction=direction)
        if seed['target_confirmed_at_sample'] is None:
            raise ValueError('Seed capacity not confirmed')
        data=(dirs['seed']/'learned-rates.json').read_bytes()
        for name in ('warm','idle','reduced','expired'):
            p=dirs[name]/'learned-rates.json'
            p.write_bytes(data)
            p.chmod(0o600)
        args=dict(route='d'*64,wall=WALL+600,direction=direction)
        cold=session(dirs['cold'],learn=False,**args)
        warm=session(dirs['warm'],learn=True,**args)
        idle=session(dirs['idle'],learn=True,idle_only=True,**args)
        reduced=session(dirs['reduced'],learn=True,capacity=130. if direction==0 else 24.,**args)
        expired=session(dirs['expired'],learn=True,idle_only=True,
            **dict(args,wall=WALL+4*3600))
        return dict(schema=1,direction=('down','up')[direction],seed=seed,cold=cold,warm=warm,
                    idle=idle,reduced=reduced,expired=expired,
                    note='Virtual one-second samples and synthetic rate-relative demand; no native CPU or physical throughput claim.')


if __name__=='__main__':
    print(json.dumps(dict(run(),upload=run(1)),sort_keys=True,allow_nan=False))

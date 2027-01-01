"""Simulate one real commit and consecutive forced observations. Synthetic I/O only."""
import json
import statistics
import subprocess
from virtual_beta9_cost import transaction
from virtual_beta7_cost import bracket
from virtual_beta13_cost import cpu


def commit(enabled,age=5,inject=None,*,dispatch=False):
    def config(f):
        f.collector.paired_return=enabled
        f.collector.dispatch_pair=dispatch
        a=f.adapter
        a.address_at=9
        a.address_count=0
        # The synthetic kernel rate follows only a successful virtual write.
        f.pipe=False
        f.on_pipe=lambda:setattr(f,'pipe',True)
        raw=a.window.shaper.shaper.collect
        def read(*args,**kwargs):
            rates,queues,fq=raw(*args,**kwargs)
            if f.pipe:
                rates=(195000000,rates[1])
            return rates,queues,fq
        a.window.shaper.shaper.collect=read
        if inject:
            inject(f)
    return transaction(age,compact=True,refresh=True,fault=config)


def burst(enabled,polls=3,inject=None):
    return bracket(True,True,compact=True,adaptive=True,paired_gain=True,
                   cascade=enabled,polls=polls,inject=inject)[0]


if __name__=='__main__':
    from collections import Counter
    rows=[commit(b)['calls']+Counter(burst(b)) for b in (False,True)]
    times=[[],[]]
    for _ in range(3):
        for i in (0,1,1,0):
            start=cpu()
            for _ in range(sum(rows[i].values())):
                subprocess.run(['/usr/bin/true'],check=True)
            times[i].append(1000*(cpu()-start))
    for i,calls in enumerate(rows):
        print(json.dumps(dict(paired_return=bool(i),calls=calls,total=sum(calls.values()),
                              launch_ms=round(statistics.median(times[i]),3))))

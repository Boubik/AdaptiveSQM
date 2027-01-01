"""Measure launch overhead only. No shaper, live network, or router CPU model."""
import json
import statistics
import subprocess
from virtual_beta13_cost import bracket,cpu


def compare():
    for enabled in (False,True):
        calls,paired,traffic=bracket(True,True,compact=True,adaptive=True,paired_gain=enabled)
        if paired!=1 or traffic!=(165.,23.):
            raise ValueError('Different counter bracket')
        yield calls


if __name__=='__main__':
    rows=list(compare())
    samples=[[],[]]
    for _ in range(5):
        for i in (0,1,1,0):
            start=cpu()
            for _ in range(sum(rows[i].values())):
                subprocess.run(['/usr/bin/true'],check=True)
            samples[i].append(1000*(cpu()-start))
    for i,calls in enumerate(rows):
        print(json.dumps(dict(paired_gain=bool(i),commands=calls,
              median_launch_cpu_ms=round(statistics.median(samples[i]),3))))

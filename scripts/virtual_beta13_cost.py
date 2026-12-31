"""Model process launch cost after a write. No system networking or shaping."""
import json
import resource
import statistics
import subprocess
from virtual_beta7_cost import bracket


def cpu():
    rows=[resource.getrusage(k) for k in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN)]
    return sum(r.ru_utime+r.ru_stime for r in rows)


def compare():
    results={False:[],True:[]}
    for _ in range(5):
        for enabled in (False,True,True,False):
            start=cpu()
            calls,paired,traffic=bracket(True,compact=True,adaptive=enabled,
                fault=lambda a,l:setattr(a.window,'left',0))
            if traffic!=(165.,23.) or paired!=int(enabled):
                raise ValueError('Different counter sample')
            for _ in range(sum(calls.values())):
                subprocess.run(['/usr/bin/true'],check=True)
            results[enabled].append((cpu()-start)*1000)
    for enabled,values in results.items():
        print(json.dumps(dict(adaptive_prime=enabled,samples=len(values),
              median_cpu_ms=round(statistics.median(values),3))))


if __name__=='__main__':
    compare()

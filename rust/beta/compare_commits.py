"""Run an identical synthetic commit against the verified Beta 8/9, 9/10 or 10/11 trees."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

import manage


def compare(spawn, repeat, candidate=11):
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        old,new=candidate-1,candidate
        loaders={8:lambda work:manage.load_eighth(work,True),9:manage.load_ninth,
                 10:manage.load_tenth,11:manage.load_eleventh}
        trees={version:loaders[version](root) for version in (old,new)}
        if new==11:
            budgets=[(5,(54,51)),(22,(58,54)),(32,(96,54))]
        elif new==10:
            budgets=[(5,(57,54)),(22,(64,58)),(32,(96,96))]
        else:
            budgets=[(5,(75,57)),(22,(78,64)),(32,(96,96))]
        fixture='scripts/virtual_beta9_cost.py'
        # Use the same signed harness with each tree's own broker and fixtures.
        program='__file__='+repr(fixture)+'\n'+(trees[new]/fixture).read_text()
        for age,expected in budgets:
            results={old:[],new:[]}
            for iteration in range(repeat):
                for version in ((old,new,new,old) if iteration%2==0 else (new,old,old,new)):
                    rows=json.loads(subprocess.check_output(
                        [*manage.PYTHON,'-c',program,str(age),'yes' if spawn else 'no'],
                        cwd=trees[version],timeout=120))
                    manage.require(len(rows)==5,'Unexpected run length')
                    results[version].extend(rows)
            for version,rows in results.items():
                calls=rows[0]['calls']
                manage.require(all(row['calls']==calls and row['total']==expected[version-old]
                                   for row in rows),'Unexpected command budget')
                cpu=[row['cpu_ms'] for row in rows]
                print(json.dumps(dict(version=version,age=age,calls=calls,commands=sum(calls.values()),
                    spawn_true=spawn,samples=len(cpu),median_cpu_ms=round(statistics.median(cpu),3),
                    quartiles_ms=[round(x,3) for x in statistics.quantiles(cpu)])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spawn',action='store_true',help='Start /usr/bin/true per simulated command')
    parser.add_argument('--repeat',type=int,choices=range(1,6),default=1)
    parser.add_argument('--candidate',type=int,choices=(9,10,11),default=11)
    args=parser.parse_args()
    compare(args.spawn,args.repeat,args.candidate)

"""Run identical synthetic command traces on both verified packages, alternating order."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

import manage


PROGRAM = """
import sys
sys.path.insert(0,'scripts')
import virtual_beta15_cost as sim
from collections import Counter
import json
import subprocess
import statistics
spawn=sys.argv[1]=='spawn'
rows=[]
focus=sys.argv[2]=='six'
if focus:
    sim.commit(True,5,dispatch=True)
    sim.burst(True,6)
for age in ((5,) if focus else (5,22,32)):
    for n in ((6,) if focus else (1,3,4,6)):
        # Exclude setup and subprocess emulation from broker-only CPU.
        # Each iteration gets a new temporary journal and synthetic kernel.
        separate=[sim.commit(True,age,dispatch=True)['cpu_ms'] for _ in range(5)] if focus else []
        before=sim.cpu()
        commit=sim.commit(True,age,dispatch=True)
        calls=commit['calls']+Counter(sim.burst(True,n))
        elapsed=sim.cpu()-before
        if spawn:
            for _ in range(sum(calls.values())):
                subprocess.run(['/usr/bin/true'],check=True)
        total_cpu=sim.cpu()-before
        rows.append(dict(age=age,polls=n,calls=dict(calls),total=sum(calls.values()),
                         commit_ms=statistics.median(separate+[commit["cpu_ms"]]),
                         fixture_cpu_ms=round(elapsed*1000,3),model_ms=round(total_cpu*1000,3)))
print(json.dumps(rows))
"""


def compare(spawn=False,focus=False):
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        trees={15:manage.load_fifteenth(root),16:manage.load_sixteenth(root)}
        # Copy only the signed synthetic harness. Runtime modules, the
        # broker and policy are loaded from their own version in isolation.
        for n in (6,7,9,15):
            relative=f'scripts/virtual_beta{n}_cost.py'
            (trees[15]/relative).write_bytes((trees[16]/relative).read_bytes())
        runs={15:[],16:[]}
        cases=1 if focus else 12
        order=(15,16,16,15,16,15,15,16)
        for v in order*(4 if focus else 1):
            rows=json.loads(subprocess.check_output([*manage.PYTHON,'-c',PROGRAM,'spawn' if spawn else 'plain',
                                                     'six' if focus else 'all'],
                            cwd=trees[v],timeout=120))
            manage.require(len(rows)==cases,'Incomplete run')
            runs[v].append(rows)
        for i in range(cases):
            old,new=[runs[v][0][i] for v in (15,16)]
            manage.require(old['age']==new['age'] and old['polls']==new['polls']
                           and (new['total']<old['total'] if old['age']==5 else new['calls']==old['calls']),'Unexpected comparison')
            for v in (15,16):
                row=runs[v][0][i]
                manage.require(all(r[i]['calls']==row['calls'] for r in runs[v]),'Unstable counts')
                print(json.dumps(dict(version=v,repeats=len(runs[v]),age=row['age'],polls=row['polls'],total=row['total'],
                    calls=row['calls'],median_commit_cpu_ms=statistics.median(
                        r[i]['commit_ms'] for r in runs[v]),median_fixture_plus_launch_ms=statistics.median(
                        r[i]['model_ms'] for r in runs[v]) if spawn else None,
                    median_fixture_cpu_ms=statistics.median(
                        r[i]['fixture_cpu_ms'] for r in runs[v]))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spawn',action='store_true',help='Model each CLI call with /usr/bin/true')
    parser.add_argument('--six',action='store_true',
                        help='Warm up each process and repeat the six-sample case 16 times per version')
    args=parser.parse_args()
    compare(args.spawn,args.six)

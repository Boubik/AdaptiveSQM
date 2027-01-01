"""Measure binding validation and telemetry packing on synthetic data only."""
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

import manage

PROGRAM = """
import sys, time, json
sys.path.insert(0,'scripts')
import virtual_beta9_cost as sim
sqm=sim.sqm
def measure(f):
    ref=f.adapter.window.reference
    persistent=sqm.read_persistent
    baseline=sqm._revalidate_measurement(ref,persistent)
    stats=dict.fromkeys(sqm._NATIVE_LAYOUTS[-1],1)
    expected={'native_v1':[len(sqm._NATIVE_LAYOUTS)-1]+[1]*len(stats)}
    def binding():
        return sqm._revalidate_measurement(ref,persistent)
    def telemetry():
        return sqm.pack_native_light(stats)
    def bench(func,n,expected):
        assert func()==expected
        start=time.thread_time_ns()
        for _ in range(n):
            result=func()
        elapsed=time.thread_time_ns()-start
        assert result==expected
        return elapsed/n/1000
    return [bench(binding,2000,baseline),bench(telemetry,25000,expected)]
print(json.dumps(sim.transaction(compact=True,refresh=True,exercise=measure)))
"""


def main():
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        trees={15:manage.load_fifteenth(root),16:manage.load_sixteenth(root)}
        fixture='scripts/virtual_beta9_cost.py'
        manage.require((trees[15]/fixture).read_bytes()==(trees[16]/fixture).read_bytes(),'Fixture mismatch')
        runs={15:[],16:[]}
        for v in (15,16,16,15,16,15,15,16):
            runs[v].append(json.loads(subprocess.check_output(
                [*manage.PYTHON,'-c',PROGRAM],cwd=trees[v],timeout=60)))
        for v,rows in runs.items():
            binding,telemetry=map(statistics.median,zip(*rows))
            print(json.dumps(dict(version=v,binding_us=binding,telemetry_us=telemetry)))


if __name__=='__main__':
    main()

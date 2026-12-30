"""Run from either checkout. Synthetic IPFW listings and a stub ABI, no kernel calls."""
import ctypes
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time
import timeit

root=Path.cwd()
sys.path[:0]=[str(root),str(root/'tests'),str(root/'contrib/experimental')]
from test_inventory import RULES, QUEUES, SCHED
from test_native_rules import LIVE, ROWS
import adaptive_sqm as sqm
from native_counter_source import RuleReader


def bench(fn,n):
    value=fn()
    runs=timeit.repeat(fn,number=n,repeat=7,timer=time.process_time)
    if value!=fn():
        raise ValueError('Unstable output')
    return dict(cpu_us=round(statistics.median(runs)*1e6/n,3),
                result=hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()[:16])


class Stub:
    @staticmethod
    def asqm_rule_abi():
        return 2

    @staticmethod
    def asqm_read_rules(*args):
        raise AssertionError('Unexpected full inventory')

    @staticmethod
    def asqm_read_selected_pair(buf,capacity,count,pair,scratch,size):
        buf[:]=ROWS[0]+ROWS[1]
        ctypes.cast(count,ctypes.POINTER(ctypes.c_uint32))[0]=2
        return 0


def main():
    reader=RuleReader(Stub())
    results={'selected_pair_stub':bench(lambda:reader.collect(LIVE,'pppoe0'),30000)}
    for rows,n in ((0,1000),(64,400),(1024,40)):
        flows=' 0 ip  0.0.0.0/0  0.0.0.0/0       2    104    0    0   0\n'*rows
        listing=SCHED.replace('10001:',flows+'10001:')+flows
        def read():
            return sqm.inventory_from_text(RULES,QUEUES,listing,'auto',('igc0',)*3)
        if not read()['ready']:
            raise ValueError('Bad synthetic inventory')
        results[str(rows)]=bench(read,n)
    print(json.dumps(results,sort_keys=True))


if __name__=='__main__':
    main()

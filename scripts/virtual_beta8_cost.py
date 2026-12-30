"""Offline comparison of an identical broker transaction and synthetic wake delays."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests')]
import virtual_beta6_cost as commit
import virtual_beta7_cost as sim
from test_beta6_evidence import Proof
import adaptive_sqm as sqm


def transaction(age,details=True,matches=4,drift=False,spawn=False):
    f=Proof()
    setup=f.setUp
    def configure():
        setup()
        f.adapter.route_reference=10-age
        f.adapter.route_matches=matches
        fields=sqm.OPERATION_FIELDS+(sqm.DETAIL_FIELDS if details else ())
        f.collector.renew_proofs=details
        f.collector.operation_stats=dict.fromkeys(fields,0)
    f.setUp=configure
    with patch.object(commit,'Proof',return_value=f):
        result=commit.transaction(True,spawn=spawn,drift=drift)
    return result,f.collector.operation_stats


def cadence(compensate):
    wait=sim.runtime.wait_next
    def delayed(c,stop,clock,sleep):
        def wake(delta):
            # One 40 ms scheduler delay at the final sleep of each interval.
            sleep(delta)
            if delta<.099:
                sleep(.04)
        wait(c,stop,clock,wake)
        if not compensate:
            c.poll_release=(c.previous,clock())
    with patch.object(sim.runtime,'wait_next',delayed):
        return sim.cadence(True)


if __name__=='__main__':
    for age in (5,22,32):
        for details in (False,True):
            (calls,_),stats=transaction(age,details)
            print(json.dumps(dict(age=age,renewal_enabled=details,calls=calls,
                total=sum(calls.values()),verified=stats['proof_verified'],cli=stats['proof_cli'])))
    print('samples/min',cadence(False),cadence(True))

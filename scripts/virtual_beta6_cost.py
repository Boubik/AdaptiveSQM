"""One real broker transaction against synthetic command output and a private journal."""
from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from test_beta6_evidence import Proof, sqm, light, broker_evidence, runtime
sys.path.insert(0,str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual, RATES
import broker_ipc
import native_backend
from broker_policy import Policy


def cpu():
    totals=[resource.getrusage(role) for role in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN)]
    return sum(row.ru_utime+row.ru_stime for row in totals)


def transaction(fast,spawn=False,drift=False):
    fixture=Proof()
    try:
        fixture.setUp()
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/'recovery.json'
            reader=broker_evidence.Reader(lambda:'a'*64,sqm.snapshot,sqm.route_identity,sqm.verify_online)
            first=reader.collect()
            policy=Policy('c'*64,first.identity,first.route,first.rates,
                          (40000,8000),(300000,60000),active=True)
            sqm.begin_journal(path,first.route,sqm.snapshot())
            backend=native_backend.Backend(policy,reader,path,lambda:None)
            frame=json.dumps(dict(schema=1,session='c'*64,sequence=1,operation='set_rate',
                                  direction='down',rate_kbit=195000)).encode()
            fixture.calls.clear()
            writes=[]
            run=sqm.run
            def command(program,*args,**kwargs):
                if spawn:
                    subprocess.run(['/usr/bin/true'],check=True)
                if program=='/sbin/ipfw' and args[0]=='pipe':
                    fixture.calls.append('ipfw')
                    if hasattr(fixture,'on_pipe'): fixture.on_pipe()
                    writes.append(args)
                    return ''
                result=run(program,*args,**kwargs)
                if writes and args[0]=='sched':
                    return result.replace('200.000 Mbit/s','195.000 Mbit/s')
                return result
            if drift:
                fixture.adapter.routes.collect_set.side_effect=[fixture.paths]*3+[()]
            with patch.object(sqm,'run',command):
                start=cpu()
                try:
                    with light.commit_checks(reader,fixture.collector) if fast else nullcontext():
                        broker_ipc.execute(policy,backend,frame,recover_freshness=True)
                except sqm.WANInterrupted:
                    if drift and not writes and path.exists() and policy.closed:
                        return None
                    raise
                elapsed=cpu()-start
            if (drift or writes!=[('pipe','10000','config','bw','195000Kbit/s')] or
                    sqm.read_recovery(path)['allowed']!=[[195.,41.]] or policy.rates!=(195000,41000)):
                raise AssertionError('Unexpected commit or receipt')
            return Counter(fixture.calls),elapsed
    finally:
        fixture.doCleanups()


def cadence(credit,delay=.12):
    """120 polls. Model pre-counter work, charge traffic by real virtual elapsed time."""
    with tempfile.TemporaryDirectory() as work:
        v=Virtual(work)
        c=v.collector
        c.compact_poll=True
        c.prime(RATES)
        def advance(delta):
            v.now+=delta
        def counters():
            advance(delay)
            return round(v.now*20000000),round(v.now*1000000)
        c.counters=counters
        for i in range(120):
            if not credit:
                c.acquisition_lead=None
            runtime.wait_next(c,lambda:False,c.clock,advance)
            sample=c.poll(RATES)
            if abs(sample.traffic[0]-160)>.001:
                raise AssertionError('Counter interval drift')
        return round(7200/v.now,3)


def compare(rounds=1,spawn=False):
    transaction(True,drift=True)
    results=[[],[]]
    counts=[None,None]
    for i in range(rounds):
        for fast in (i%2,1-i%2):
            calls,seconds=transaction(fast,spawn)
            if counts[fast] is not None and counts[fast]!=calls:
                raise AssertionError('Unstable call count')
            counts[fast]=calls
            results[fast].append(seconds)
    if counts[0]!=counts[1]+Counter(route=18,ifconfig=3):
        raise AssertionError(counts)
    rates=[cadence(False),cadence(True)]
    if not (53<rates[0]<54 and 59<rates[1]<=60 and cadence(True,.41)==cadence(False,.41)):
        raise AssertionError('Unexpected scheduler compensation')
    report=dict(counts=counts,total=[sum(c.values()) for c in counts],rounds=rounds,
                samples_per_minute_at_120ms=rates)
    if spawn:
        report['linux_true_median_ms']=[round(statistics.median(r)*1000,3) for r in results]
    return report


if __name__=='__main__':
    if sys.argv[1:]==['--spawn']:
        print(json.dumps(compare(12,True)))
    elif not sys.argv[1:]:
        print(json.dumps(compare()))
    else:
        raise SystemExit('Use no options or --spawn for a Linux /usr/bin/true cost proxy')

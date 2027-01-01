"""One real broker commit with synthetic UUID bindings, CLI listings and kernel reads."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

# Running with -I in a verified Beta tree also permits paired archive comparisons.
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests')]
import virtual_beta6_cost as c
from test_beta6_evidence import Proof,light,sqm
from test_selection import CUSTOM,SELECTED
from test_setup import config
from test_inventory import QUEUES,SCHED
import native_counter_source as native


def transaction(age=5,paired=True,spawn=False,fault=None,compact=False,refresh=False,exercise=None):
    f=Proof()
    setup=f.setUp
    def configure():
        setup()
        a=f.adapter
        a.route_reference=10-age
        f.collector.renew_proofs=True
        f.collector.paired_commit=paired
        f.collector.compact_commit=compact
        f.collector.refresh_commit=refresh
        fields=sqm.OPERATION_FIELDS+sqm.DETAIL_FIELDS+getattr(sqm,'COMMIT_FIELDS',())
        f.collector.operation_stats=dict.fromkeys(fields,0)
        rules=CUSTOM.replace('igc0','pppoe0')
        data=sqm.persistent_shaper(config())
        inventory=sqm.inventory_from_text(rules,QUEUES,SCHED,'auto',('pppoe0',)*3,SELECTED)
        binding=sqm.binding_from_plan(sqm.setup_plan(data,inventory,SELECTED))
        raw=sqm.run
        def run(program,*args,**kw):
            value=raw(program,*args,**kw)
            return rules if program=='/sbin/ipfw' and args[0]=='list' else value
        def persistent():
            return data
        original=c.broker_evidence.Reader.__init__
        def initialize(reader,*args,**kw):
            original(reader,*args,**kw)
            reader.measurement_persistent=persistent
            reader.commit_snapshot=reader.snapshot
        for context in (patch.multiple(sqm,run=run,BINDING=binding,
                BINDING_TOKEN=sqm.binding_token(binding),read_persistent=persistent),
                patch.object(c.broker_evidence.Reader,'__init__',initialize)):
            context.start()
            f.addCleanup(context.stop)
        live=sqm.snapshot()
        reader=object.__new__(light.RuleReader)
        batch=object.__new__(light.BatchReader)
        reader.inventory=(batch,None)
        reader.collect=lambda *_:((60001,0,1,1,10010),(60002,0,1,1,10011))
        batch.collect=lambda *args,**kw:((200000000,41000000),native.queue_parameters(live),native.fq_parameters(live))
        a.window=light.RuleWindow(reader,'pppoe0',None,a.counter.clock)
        a.window.observe(persistent)
        if fault:
            fault(f)
    f.setUp=configure
    if exercise is not None:
        try:
            f.setUp()
            return exercise(f)
        finally:
            f.doCleanups()
    with patch.object(c,'Proof',return_value=f):
        calls,cpu=c.transaction(True,spawn=spawn)
    return dict(calls=calls,total=sum(calls.values()),cpu_ms=round(cpu*1000,3),
                stats=f.collector.operation_stats)


if __name__=='__main__':
    if len(sys.argv)>1:
        print(json.dumps([transaction(int(sys.argv[1]),spawn=sys.argv[2]=='yes',compact=True,refresh=True) for _ in range(6)][1:]))
    else:
        for age in (5,22,32):
            for flag in (False,True):
                print(json.dumps(transaction(age,flag)))

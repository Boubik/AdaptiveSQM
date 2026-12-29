"""Measure large XML projection and native scratch allocation without live state."""
import ctypes
import json
from pathlib import Path
import statistics
import sys
import time
import tracemalloc
import timeit
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests'),str(ROOT/'contrib/experimental')]
from test_setup import config,Q1,P1,Q2,P2
from test_native_combined import QUEUE_ROW,ROW,LIVE
from test_native_fq import LIVE as FQ_LIVE
import native_counter_source as native
import adaptive_sqm as sqm


def duplicate_models():
    """Measure projection only, after parsing the complete XML document."""
    raw=b'<opnsense><OPNsense>'+b'<TrafficShaper/>'*30000+b'</OPNsense></opnsense>'
    root=sqm._parse_shaper_config(raw)
    def reject():
        try:
            sqm._persistent_shaper_tree(root)
        except ValueError as exc:
            if str(exc)=='Cannot verify a unique persistent TrafficShaper model':
                return
            raise
        raise ValueError('Ambiguous model was accepted')
    reject()
    tracemalloc.start()
    try:
        reject()
        peak=tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    cost=statistics.median(timeit.repeat(reject,number=30,repeat=5,timer=time.process_time))
    return dict(models=30000,projection_peak_bytes=peak,cpu_us=round(cost*1e6/30,3))


def measure():
    lib=Mock()
    lib.asqm_batch_abi.return_value=2
    def read(down,up,dq,uq,rates,params,fq,scratch,size):
        if len(scratch)!=size or size!=1048576 or scratch[0] or scratch[-1]:
            raise ValueError('Invalid scratch mapping')
        rates[:]=[155000000,30000000]
        params[:]=QUEUE_ROW*2
        fq[:]=ROW*2
        return 0
    lib.asqm_read_batch=read
    reader=native.BatchReader(lib)
    tracemalloc.start()
    first=reader.collect((10,20),(100,200))
    _,peak=tracemalloc.get_traced_memory()
    tracemalloc.stop()
    if first!=reader.collect((10,20),(100,200)):
        raise ValueError('Unstable batch')
    result=dict(mode='offline',batch_python_peak_bytes=peak,duplicate_models=duplicate_models(),
                note='Python allocation peaks exclude mapped pages and kernel memory. Synthetic inputs only.')
    # Time both the static selection and independent CLI grammar check.
    # This fixture has many unrelated rules and only two shaping actions.
    from test_native_rules import DOWN,UP
    text='500 allow ip from any to any\n'*5000+DOWN+'\n'+UP
    def select():
        shaping=sqm._shaping_lines(text)
        if native._cli_rule_lines(shaping)!=((100,1,1000),(200,1,2000)):
            raise ValueError('Lost selected rules')
    runs=timeit.repeat(select,number=30,repeat=5,timer=time.process_time)
    result['selected_cli_us']=round(statistics.median(runs)*1e6/30,3)
    # Include the complete inventory and native grammar pass. No binding
    # authority, file reads or kernel calls in this selection-only fixture.
    from test_inventory import RULES,QUEUES,SCHED
    lines='500 allow ip from any to any // unrelated line\n'*5000+RULES
    def parity_input():
        shaping=[]
        inventory,verified=sqm._inventory_and_snapshot(lines,QUEUES,SCHED,'igc0',
            ('igc0',)*len(sqm.TARGETS),_capture=shaping)
        selected=sqm._shaping_lines('\n'.join(shaping))
        if selected!=RULES.splitlines() or len(native._cli_rule_lines(selected))!=2:
            raise ValueError('Changed native parity input')
    runs=timeit.repeat(parity_input,number=5,repeat=5,timer=time.process_time)
    result['inventory_and_parity_lines_us']=round(statistics.median(runs)*200000,3)
    def hot_read():
        reader.collect((10,20),(100,200),_pair_only=True)
    hot_read()
    tracemalloc.start()
    for _ in range(5000):
        hot_read()
    retained,peak=tracemalloc.get_traced_memory()
    tracemalloc.stop()
    runs=timeit.repeat(hot_read,number=20000,repeat=7,timer=time.process_time)
    result['warm_dummynet']=dict(cpu_us=round(statistics.median(runs)*50,3),
                                 retained_bytes=retained,peak_bytes=peak)
    guard=native.ShaperGuard(reader,None)
    guard.check(LIVE,True)
    runs=timeit.repeat(lambda:guard.check(LIVE,False),number=10000,repeat=7,timer=time.process_time)
    result['verified_dummynet_us']=round(statistics.median(runs)*100,3)
    # Exercise exact CLI parsing and warm pair decoding independently.
    # No socket or kernel wait is included in these CPU observations.
    def fq_read(a,b,out):
        out[:]=ROW*2
        return 0
    lib.asqm_fq_abi.return_value=1
    lib.asqm_read_fq=fq_read
    adapter=native.FqReader(lib)
    for name,fn in [('fq_cli',lambda:native.fq_parameters(FQ_LIVE)),
                    ('fq_fixture',lambda:adapter.collect((10,20)))]:
        if fn()!=(ROW,ROW):
            raise ValueError('Invalid FQ fixture')
        runs=timeit.repeat(fn,number=5000,repeat=7,timer=time.process_time)
        result[name+'_us']=round(statistics.median(runs)*200,3)
    for key,text in [('blob','a'*1200000),('list','non-reference,'*85000),('indent',' '*100000+Q1)]:
        data=config(extra=f'<plugin>{text}, {Q1}, {P1}</plugin>')
        def check():
            if sqm.persistent_shaper(data)['external_target_references']!=sorted([P1,Q1]):
                raise ValueError('Lost external reference')
        check()
        tracemalloc.start()
        check()
        _,peak=tracemalloc.get_traced_memory()
        tracemalloc.stop()
        runs=[]
        for _ in range(9):
            start=time.process_time_ns()
            check()
            runs.append(time.process_time_ns()-start)
        result[key]=dict(bytes=len(data),python_peak_bytes=peak,
                         cpu_us=round(statistics.median(runs)/1000,3))
    # Isolate the post-parse external reference scan from XML parsing.
    # This one field has many hyphens but cannot contain a UUID list.
    root=sqm._parse_shaper_config(config(extra='<plugin>-----BEGIN-----'+'abc-'*300000+'</plugin>'))
    def single_field():
        if sqm._persistent_shaper_tree(root)['external_target_references']:
            raise ValueError('Unexpected external reference')
    result['single_field_projection_us']=round(statistics.median(
        timeit.repeat(single_field,number=30,repeat=5,timer=time.process_time))*1e6/30,2)
    # Repeated references must not hide a distinct target late in the list.
    for name,ids in [('early',[P1,Q1,P2,Q2]+[P1]*20000),
                     ('indented',[P1,Q1,P2]+['\n    '+P1]*20000+[Q2]),
                     ('spaced',[P1,Q1,P2]+[' '+P1]*20000+[Q2]),
                     ('late',[P1,Q1,P2]+[P1]*20000+[Q2])]:
        data=config(extra='<plugin>'+','.join(ids)+'</plugin>')
        def project():
            if sqm.persistent_shaper(data)['external_target_references']!=sorted([P1,P2,Q1,Q2]):
                raise ValueError('Lost duplicate-list target')
        result['references_'+name+'_us']=round(statistics.median(
            timeit.repeat(project,number=1,repeat=5,timer=time.process_time))*1e6,2)
    return result


if __name__=='__main__':
    print(json.dumps(measure(),sort_keys=True))

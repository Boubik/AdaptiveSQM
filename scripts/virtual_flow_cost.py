"""Offline cost fixtures. No firewall, appliance config or network access."""
import ctypes as c
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import timeit
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests'),str(ROOT/'contrib/experimental')]
from test_native_topology import record,dump,group,fs
from test_native_combined import IFACE,LIVE,RULE_ROWS,DOWN,UP,native
from test_lifecycle import receipt,DISABLED,EMPTY
import native_light as light
from virtual_native_load import replay


def median_us(fn,count):
    runs=timeit.repeat(fn,number=count,repeat=7,timer=time.process_time)
    return round(statistics.median(runs)*1e6/count,3)


def selection_cost():
    """Warm snapshot validation only. The virtual reader never runs CLI commands."""
    from virtual_regulation_fixture import Virtual,RATES
    with tempfile.TemporaryDirectory() as tmp:
        collector=Virtual(tmp).collector
        def read():
            collector._state(RATES,route_before=False,route_after=False)
        read()
        return median_us(read,3000)


def decode_cost(*,pressure=False):
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'fixture.so'
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
            '-DASQM_TOPOLOGY_FIXTURE','-I',str(ROOT/'tests/fixtures'),
            str(ROOT/'contrib/experimental/native_topology_api.c'),'-o',str(path)],
            check=True,timeout=30)
        fn=c.CDLL(str(path)).fixture_topology
        fn.argtypes=[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t,
                     c.POINTER(c.c_uint32),c.POINTER(c.c_uint32),c.POINTER(c.c_uint64)]
        result={}
        if pressure:
            # Mirror the two selected queues in each inventory. Keep
            # counts uneven to put the second header off the batch edge.
            flow=record(8,bytes(8))
            rates=(c.c_uint64*2)()
            ids=(c.c_uint32*2)(10,20)
            children_ids=(c.c_uint32*2)(100,200)
            for down,up in ((32,32),(128,128),(2048,2048),(8192,8192),(30000,30000),
                            (32767,1),(1,32767),(29999,30001),(31,33),(23,3),(3,23),
                            (63,65),(120,136),(248,264),(4095,4097)):
                left,right=[flow]*down,[flow]*up
                sch=dump(3,group(10,100)+left+group(20,200,30000000)+right)
                queues=dump(2,[fs(100,10)]+left+[fs(200,20)]+right)
                args=(sch,len(sch),queues,len(queues),ids,children_ids,rates)
                if fn(*args)!=0 or list(rates)!=[155000000,30000000]:
                    raise ValueError('Dense topology decoded incorrectly')
                result[f'{down}/{up}']=dict(records=2*(down+up),
                    cpu_us=median_us(lambda:fn(*args),1200))
                # Wrong last length must leave both output words intact.
                rates[:]=[101,202]
                bad=queues[:-len(flow)]+record(8,bytes(7))+bytes(1)
                if fn(sch,len(sch),bad,len(bad),ids,children_ids,rates)==0 or list(rates)!=[101,202]:
                    raise ValueError('Partial topology publication')
                # A malformed header just before the second scheduler
                # must not be hidden by valid records following it.
                boundary=dump(3,group(10,100)+left[:-1]+[record(8,bytes(7))+bytes(1)]+
                              group(20,200,30000000)+right)
                if fn(boundary,len(boundary),queues,len(queues),ids,children_ids,rates)==0 or list(rates)!=[101,202]:
                    raise ValueError('Missed scheduler boundary corruption')
            return result
        for size in (0,1,2,3,4,7,12,31,32,33,2048,8192,30000):
            run=[record(8,bytes(8))]*size
            sch=dump(3,group(10,100)+run+group(20,200,30000000)+run)
            queues=dump(2,[fs(100,10)]+run+[fs(200,20)]+run)
            out=(c.c_uint64*2)()
            args=(sch,len(sch),queues,len(queues),(c.c_uint32*2)(10,20),(c.c_uint32*2)(100,200),out)
            if fn(*args)!=0 or list(out)!=[155000000,30000000]:
                raise ValueError('Topology fixture rejected')
            result[str(size*4)]=median_us(lambda:fn(*args),3000)
        from test_native_topology import children
        others=group(30,300)[:2]+[children(*range(300,4396))]
        sch=dump(3,group(10,100)+others+group(20,200,30000000))
        queues=dump(2,[fs(100,10),fs(200,20)])
        args=(sch,len(sch),queues,len(queues),*args[4:])
        if fn(*args)!=0 or list(out)!=[155000000,30000000]:
            raise ValueError('Unrelated child inventory rejected')
        result['other_children_4096']=median_us(lambda:fn(*args),1000)
        return result


def references(mixed=False,spacing=1):
    rules,shaper,fq=Mock(),Mock(),Mock()
    rules.inventory=(shaper,fq)
    rules.collect.return_value=RULE_ROWS
    data=native(0,0)
    shaper.collect.return_value=(data['rates'],data['queues'])
    fq.collect.return_value=data['fq']
    stats=dict(state='active',rounds=1,reads=2,checks=1,fallbacks=0,
        load_rounds=0,route_sets=0,light_route_sets=0,light_cli_sets=0,address_reads=0,
        address_references=0,fused_reads=0,rule_reads=0,rule_checks=0,load_references=0,
        rule_wall_us=0,counter_wall_us=0,shaper_fast_reads=0,transition_exits=0,
        transition_rounds=0,echo_sent=3,echo_matched=3,long_rule_checks=0)
    window=light.RuleWindow(rules,IFACE,stats,lambda:t)
    listings=(LIVE,DOWN+chr(10)+UP,({},LIVE))
    with patch.object(light.sqm,'BINDING',{}),patch.object(light.sqm,'IFACE',IFACE),patch.object(
            light.sqm,'_measurement_reference',return_value=listings) as ref,patch.object(
            light.sqm,'_revalidate_measurement',return_value=LIVE):
        count=300 if mixed else 3500
        for t in range(0,count*spacing,spacing):
            if window.observe(None,sustained=not mixed and t>=10,extended=not mixed and t>=16,
                              continuous=not mixed and t>=60)!=LIVE:
                raise ValueError('Unexpected observation')
            if light.sqm.project_native_light(dict(native_light=stats)) is None:
                raise ValueError('Live projection rejected warm inventory')
        if (rules.collect.call_count!=count or shaper.collect.call_count!=count or
                (spacing==1 and ref.call_count!=(16 if mixed else 119))):
            raise ValueError('Changed sustained reference budget')
        return dict(native_checks=count,continuous_checks=stats["long_rule_checks"],cli_triplets=ref.call_count)


def availability_cost():
    """Model the bytes submitted to atomic_json without touching appliance files."""
    import supervise
    sqm=light.sqm
    results={}
    scope='a'*64
    for mode in ('minute','batch'):
        doc=dict(schema=1,first_minute=0,scope=scope,slots='Q'*10080)
        totals=dict(replacements=0,json_bytes=0)
        def save(path,row):
            nonlocal doc
            doc=row
            totals['replacements']+=1
            totals['json_bytes']+=len(json.dumps(row,separators=(',',':')).encode())
        with patch.object(sqm,'availability_document',lambda state:doc),patch.object(sqm,'atomic_json',save):
            writer=supervise.AvailabilityWriter('.',scope)
            for minute in range(10080,11520):
                if mode=='minute':
                    sqm.availability_record('.',scope,minute*60,'Q')
                else:
                    writer.record(minute*60,'Q')
            writer.flush()
        if doc['slots']!='Q'*10080 or doc['first_minute']!=1440:
            raise ValueError('Availability coverage changed')
        results[mode]=totals
    if results['batch']['replacements']>80 or results['batch']['json_bytes']>816000:
        raise ValueError('Steady availability write budget changed')
    return results


def periodic(count=650,pulse=0,*,mixed=False,fault=None,strict_calibration=False,step_ms=1000):
    """Count all CLI snapshots in the real collector with simulated listings."""
    def install(adapter,link,live):
        rules=Mock(inventory=None)
        rules.collect.return_value=RULE_ROWS
        adapter.window=light.RuleWindow(rules,IFACE,adapter.stats,lambda:link.now)
        adapter.window.shaper=Mock()
        if fault=='calibration_shaper':
            adapter.window.shaper.check.side_effect=[None,ValueError('calibration exit drift')]
        if fault in ('calibration_wan','calibration_reload'):
            def change_after_entry(live,reference):
                if reference:
                    link.addresses.collect.return_value=(8,link.addresses.collect.return_value[1])
                    if fault=='calibration_reload':
                        rules.collect.return_value=()
            adapter.window.shaper.check.side_effect=change_after_entry
        if fault=='cold_shaper':
            adapter.window.shaper.check.side_effect=ValueError('cold topology mismatch')
        if fault=='follow_shaper':
            eligible=adapter.fresh_transition_reference
            def inject(end):
                ok=eligible(end)
                if ok and link.now>100:
                    adapter.window.shaper.check.side_effect=ValueError('follow-up topology drift')
                    return True
                return ok
            adapter.fresh_transition_reference=inject
        if fault in ('mixed_entry','mixed_exit','burst_entry','burst_exit','late_entry','late_exit','extended_entry','extended_exit'):
            eligible=adapter.mixed_transition_reference
            def inject_mixed(end):
                ok=eligible(end)
                age=link.now-adapter.window.checked_at if ok else 0
                if ok and (age>=20 if fault.startswith('extended_') else
                           age>=15 if fault.startswith('late_') else
                           age>=10 if fault.startswith('burst_') else True):
                    drift=ValueError('mixed topology drift')
                    adapter.window.shaper.check.side_effect=([None,drift] if fault.endswith('_exit') else drift)
                return ok
            adapter.mixed_transition_reference=inject_mixed
        if fault in ('cross_gateway','cross_shaper','cross_index'):
            complete=adapter.complete_transition_check
            def inject_cross():
                if fault=='cross_gateway':
                    link.routes.collect_set.side_effect=lambda hosts:((IFACE,'192.0.2.3',7),)*3
                elif fault=='cross_index':
                    link.addresses.collect.return_value=(8,link.addresses.collect.return_value[1])
                else:
                    adapter.window.shaper.check.side_effect=[None,ValueError('exit drift')]
                return complete()
            adapter.complete_transition_check=inject_cross
        if fault in ('follow_index','follow_exit','second_index','second_exit','first_index','first_exit'):
            endpoint=adapter.periodic_reference
            def change_endpoint(old):
                if (adapter.window.mixed_matches==1 if fault.startswith('first_') else
                        adapter.window.mixed_matches==2 if fault.startswith('second_')
                        else link.now>=120 and not adapter.window.long_window):
                    if fault.endswith('_index'):
                        link.index=8
                    else:
                        link.addresses.collect.return_value=(8,link.addresses.collect.return_value[1])
                return endpoint(old)
            adapter.periodic_reference=change_endpoint
        if fault=='periodic_index':
            endpoint=adapter.periodic_reference
            def change_index(old):
                if step_ms==1000 or link.now>=150:
                    link.index=8
                return endpoint(old)
            adapter.periodic_reference=change_index
        original=adapter.measurement_snapshot
        def snapshot(reader,rates,**kw):
            if (fault in ('rearm_entry','rearm_exit') and link.now==81 and
                    adapter.window.left==0 and adapter.window.mixed_matches==1):
                drift=ValueError('transition topology drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='rearm_exit' else drift)
            nonlocal renewals
            if (fault in ('last_entry','last_exit','last_index') and link.now%5==0
                    and adapter.window.left==2 and adapter.window.mixed_matches==3
                    and 15<=link.now-adapter.window.checked_at<17 and not kw.get('paired_exit')):
                if fault=='last_index':
                    link.index=8
                else:
                    drift=ValueError('last pair drift')
                    adapter.window.shaper.check.side_effect=([None,drift] if fault=='last_exit' else drift)
            if (fault in ('mature_entry','mature_exit') and adapter.window.left==0 and
                    adapter.window.mixed_matches==3 and adapter.window.checked_at is not None and
                    18.5<=link.now-adapter.window.checked_at<19.5 and not kw.get('paired_exit')):
                drift=ValueError('mature transition drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='mature_exit' else drift)
            if (fault in ('edge_entry','edge_exit') and adapter.window.left==0 and
                    adapter.window.mixed_matches==2 and adapter.window.checked_at is not None and
                    9.5<=link.now-adapter.window.checked_at<20 and not kw.get('paired_exit')):
                drift=ValueError('mixed edge drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='edge_exit' else drift)
            if (fault in ('third_entry','third_exit') and adapter.window.left==0 and
                    adapter.window.mixed_matches==2 and link.now%5==0 and not kw.get('paired_exit')):
                drift=ValueError('third parity drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='third_exit' else drift)
            if (fault in ('dip_pair_entry','dip_pair_exit') and link.now>120 and
                    link.now%5==0 and adapter.window.left==0 and
                    adapter.window.mixed_matches==3 and not kw.get('paired_exit')):
                drift=ValueError('renewal drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='dip_pair_exit' else drift)
            if (fault in ('warm_entry','warm_exit','warm_index') and
                    15<=(kw.get('renew_streak') or 0)<22 and not kw.get('paired_exit')):
                if fault=='warm_index':
                    link.index=8
                else:
                    drift=ValueError('warm reference mismatch')
                    adapter.window.shaper.check.side_effect=([None,drift] if fault=='warm_exit' else drift)
            if (fault in ('early_entry','early_exit') and link.now<75 and
                    22<=(kw.get('renew_streak') or 0)<30 and not kw.get('paired_exit')):
                drift=ValueError('first paired boundary drift')
                adapter.window.shaper.check.side_effect=([None,drift] if fault=='early_exit' else drift)
            if (fault in ('slow_entry','slow_exit','slow_index') and
                    11<=(kw.get('renew_streak') or 0)<16 and not kw.get('paired_exit')):
                if fault=='slow_index':
                    link.index=8
                else:
                    drift=ValueError('slow load drift')
                    adapter.window.shaper.check.side_effect=([None,drift] if fault=='slow_exit' else drift)
            if fault=='dip_shaper' and link.now>120 and link.now%5==0:
                adapter.window.shaper.check.side_effect=ValueError('dip topology drift')
            if kw.get('renew_streak') and not kw.get('paired_exit'):
                renewals+=1
            return original(reader,rates,**kw)
        adapter.measurement_snapshot=snapshot
        ref.return_value=(live,DOWN+chr(10)+UP,({},live))
        verify.return_value=live
    renewals=0
    with patch.object(light.sqm,'BINDING',{}), patch.object(light,'parity'), patch.object(
            light.sqm,'_measurement_reference') as ref,patch.object(
            light.sqm,'_revalidate_measurement') as verify:
        row=replay(fault,count=count,sparse=True,mixed=mixed,pulse=pulse,window_fixture=install,
                   strict_calibration=strict_calibration,step_ms=step_ms)
    # A strict route_identity also requests one interface listing.
    return dict(modeled_netstat=row['strict_counter_reads']+row['netstat_calls'],
                modeled_ifconfig=row['strict_routes']+row['address_references'],
                adapter_ifconfig=row['address_references'],adapter_netstat=row['netstat_calls'],
                max_counter_gap=row['max_counter_gap'],route_commands=row['strict_routes']*3+row['simulated_cli_route_calls'],
                route_observations=row['strict_routes']+row['route_sets'],
                max_cli_gap=row['max_cli_route_gap'],
                frames=row['controller_frames'],fallbacks=row['fallbacks'],discarded=row['discarded'],
                strict=row['snapshots'],paired=renewals,cli_triplets=row['snapshots']+ref.call_count,
                observations=row['snapshots']+row['rule_reads'],references=ref.call_count)


def warm_cost(step_ms=1100,pulse=0):
    """Subtract a deterministic startup prefix from the same replay."""
    before=periodic(170,pulse=pulse,step_ms=step_ms)
    end=periodic(650,pulse=pulse,step_ms=step_ms)
    return {k:end[k]-before[k] for k in ('frames','discarded','observations','route_observations',
            'cli_triplets','modeled_netstat','modeled_ifconfig','route_commands','fallbacks')}


def load_matrix():
    """Cold start plus sustained demand at fixed, independently replayed cadences."""
    rows=[]
    for step in (1000,1050,1100,1200,1250,1300,1350,1400,1500,1600,1700,1750,1800,1900,2000):
        r=periodic(450,step_ms=step)
        if (r['frames']!=449 or r['discarded']!=1 or r['fallbacks'] or
                r['max_cli_gap']>30+step/1000+.001 or r['max_counter_gap']>13):
            raise ValueError(f'Load coverage changed at {step} ms')
        rows.append(dict(step_ms=step,**r))
    totals={k:sum(r[k] for r in rows) for k in
            ('frames','cli_triplets','modeled_netstat','modeled_ifconfig','route_commands')}
    if (totals['cli_triplets']>666 or totals['modeled_netstat']>1257 or
            totals['route_commands']>2103 or totals['modeled_ifconfig']>689 or
            next(r for r in rows if r['step_ms']==1200)['max_cli_gap']>30.001 or rows[0]['modeled_netstat']>65):
        raise ValueError('Load command budget changed')
    return dict(mode='offline',cycles_per_case=450,cases=rows,totals=totals)


def edge_matrix():
    """Deterministic counts only, one fresh adapter per traffic pattern."""
    patterns=[(1000,p) for p in (0,5,6,7,9,10,11,12,13,14,15,16,19,23,29,30,31,34,40,52,60,90,100)]
    patterns.extend((ms,0) for ms in (1050,1100,1200,1500,1700,2000))
    keys=('cli_triplets','route_commands','observations','route_observations','frames','fallbacks','modeled_netstat','modeled_ifconfig')
    rows=[]
    # RC26 gaps between CLI calls include time spent in other modes.
    # These are replay regressions, never runtime freshness permissions.
    gaps=(30.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0, 28.0, 30.0, 30.0, 30.0, 30.0, 29.0, 30.0, 31.0, 30.0, 31.0, 38.0, 30.0, 31.0, 31.0, 30.45, 30.8, 30.0, 30.0, 30.6, 30.0)
    for (step,pulse),gap in zip(patterns,gaps,strict=True):
        r=periodic(450,pulse=pulse,step_ms=step)
        if (r['fallbacks'] or r['frames']+r['discarded']!=450 or r['max_cli_gap']>gap+1e-6):
            raise ValueError('Edge coverage changed')
        rows.append(dict(step_ms=step,pulse=pulse,max_cli_gap=round(r["max_cli_gap"],3),**{k:r[k] for k in keys}))
    totals={k:sum(r[k] for r in rows) for k in keys}
    by_step={ms:{k:sum(r[k] for r in rows if r['step_ms']==ms) for k in keys}
             for ms in sorted({r['step_ms'] for r in rows})}
    # Keep one-second traffic visible independently of slow-load gains.
    # A lower call count cannot compensate for lost controller frames.
    if (totals['frames']!=12436 or totals['route_observations']!=13326 or
            totals['modeled_ifconfig']>1202 or totals['route_commands']>3672 or totals['modeled_netstat']>2891 or totals['cli_triplets']>1239 or
            by_step[1000]['route_commands']>2838 or by_step[1000]['modeled_netstat']>2458):
        raise ValueError('Route or counter replay budget changed')
    return dict(mode='offline',cycles_per_case=450,cases=rows,
                totals=totals,by_step_ms=by_step)


if __name__=='__main__':
    if sys.argv[1:]==['--pressure']:
        print(json.dumps(dict(mode='offline',flows_per_inventory=decode_cost(pressure=True),
            note='Synthetic C layout, median process CPU including ctypes. No kernel or socket I/O.')))
        sys.exit(0)
    if sys.argv[1:]==['--load-matrix']:
        print(json.dumps(load_matrix()))
        sys.exit(0)
    if sys.argv[1:]==['--edge-matrix']:
        print(json.dumps(edge_matrix()))
        sys.exit(0)
    mixed=replay(count=1000,sparse=True,mixed=True)
    if (mixed['controller_frames']!=971 or mixed['route_sets']!=738 or mixed['fallbacks'] or
            mixed['max_cli_route_gap']>30 or not 0<mixed['simulated_cli_route_calls']<=120 or
            not 0<mixed['address_references']<45 or mixed['netstat_calls']>129 or mixed['strict_routes']!=92):
        raise ValueError('Mixed route coverage changed')
    boundary=periodic()
    if (boundary['frames']!=649 or boundary['fallbacks'] or boundary['observations']!=674 or
            boundary['paired']!=20 or boundary['cli_triplets']!=44 or boundary['modeled_ifconfig']!=47):
        raise ValueError('Periodic reference coverage changed')
    strict_start=periodic(strict_calibration=True)
    if any(strict_start[k]!=boundary[k] for k in ('frames','observations','route_observations',
            'fallbacks','discarded','modeled_netstat','max_cli_gap','max_counter_gap')):
        raise ValueError('Calibration coverage changed')
    staged=receipt()
    xml=DISABLED.replace(b'</opnsense>',b'<other>'+b'a'*1200000+b'</other></opnsense>')
    route=replay(count=3500,sparse=True)
    if (route['max_cli_route_gap']>30 or route['simulated_cli_route_calls']>375 or
            not 0<route['netstat_calls']<525 or route['max_counter_gap']>10 or
            route['controller_frames']!=3499 or route['fallbacks']):
        raise ValueError('Changed sustained route coverage')
    print(json.dumps(dict(mode='offline',selection_us=selection_cost(),topology_us_by_flow_count=decode_cost(),
        activation_preview_us=median_us(lambda:light.sqm.activation_preview(staged,xml,EMPTY),3),
        simulated_route_commands=route['simulated_cli_route_calls'],ipfw=references(),
        mixed_ipfw=references(mixed=True),sparse_ipfw=references(True,3),periodic_ipfw=boundary,
        quiet_forty=periodic(550,pulse=40),quiet_twenty=periodic(550,pulse=20),
        seven_step_cost=periodic(650,pulse=7),twenty_step_cost=periodic(650,pulse=20),
        first_pair=periodic(260,step_ms=1100),
        warm_seven=warm_cost(1000,7),warm_load=warm_cost(),slow_load=periodic(450,step_ms=2000),warm_bursts=warm_cost(1000,6),
        warm_delayed=warm_cost(1200),warm_address=warm_cost(1050),
        strict_calibration=strict_start,dip_cost=periodic(450,pulse=5),
        crossing_cost=periodic(600,pulse=12),
        irregular_cost=periodic(1000,pulse=(11,16,12,17,20,13)),
        burst_cost=periodic(550,pulse=11),late_burst_cost=periodic(750,pulse=15),transition_cost=periodic(1000,mixed=True),availability_day=availability_cost(),
        mixed_route={k:mixed[k] for k in ('simulated_cli_route_calls','max_cli_route_gap',
                     'address_references','netstat_calls','strict_routes','controller_frames','route_sets','fallbacks')},
        max_route_gap_seconds=route['max_cli_route_gap'],netstat_calls=route['netstat_calls'],
        max_counter_gap_seconds=route['max_counter_gap'],
        native_route_sets=route['route_sets'],frames=route['controller_frames'],
        note='Separate synthetic cases. CPU includes Python call overhead. No kernel I/O.')))

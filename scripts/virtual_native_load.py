"""Simulate sustained utilization, route drift after echo and loss of probe quorum."""
from contextlib import nullcontext
import errno
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch, Mock

from virtual_regulation_fixture import Virtual, LocalClient
from virtual_native_pair import Link, Replies, TARGETS, LOCAL
from trusted_measurements import LIGHT_REPRIMED
import native_echo
import native_light as light


def replay(fault=None,count=3500,*,burst_period=0,pulse=0,mixed=False,reference=False,all_cli_checks=False,sparse=False,exit_fixture=False,recover=False,window_fixture=None,strict_calibration=False,step_ms=1000,reopen_errors=(),permission=False,adaptive=False):
    cfg=SimpleNamespace(interface='pppoe0',targets=tuple('.'.join(map(str,v)) for v in TARGETS))
    class FusedLink(Link):
        fused=0
        regression_at=None
        def collect(self,interface):
            # A strict CLI tick can bypass this reader entirely. Inject
            # exactly once at the first actual native read after the target.
            row=super().collect(interface)
            if fault=='regression' and self.regression_at is None and self.now>=count//2:
                self.regression_at=self.now
                row['counters']=[0,0]
            return row

        def collect_link(self,interface):
            self.fused+=1
            return self.collect(interface),(self.index,light.cli_addresses(observation))
    link=FusedLink()
    link.local=LOCAL
    wire=Replies()
    rounds=native_echo.EchoRounds
    observation='inet 192.0.2.10 --> 192.0.2.1 netmask 0xffffffff'
    link.addresses=Mock(spec=light.AddressReader)
    link.addresses.collect.return_value=(7,light.cli_addresses(observation))
    link.routes=Mock(spec=light.RouteReader)
    stats=dict(rounds=0,reads=0,checks=0,fallbacks=0,echo_sent=0,echo_matched=0)
    failures=iter(reopen_errors)
    def open_echo(*args):
        if fault=='transport' and stats['fallbacks']:
            error=next(failures,None)
            if error is not None:
                raise OSError(error,'synthetic reopen failure')
        return nullcontext(wire)
    def lookup(host):
        # A telemetry cycle can omit the post-probe lookup. Inject the
        # drift on the next actual exit, never on a pre-probe entry.
        if fault=='gateway' and not stats['fallbacks'] and link.now>=count//2 and wire.now>link.now:
            return cfg.interface,'192.0.2.2',7
        return cfg.interface,'192.0.2.1',7
    link.routes.collect_set.side_effect=lambda hosts:tuple(lookup(h) for h in hosts)
    counter_ticks=[]
    route_ticks=[]
    def cli_reference(*args):
        if args[0]=='/usr/bin/netstat':
            counter_ticks.append(link.now)
        if args[0]=='/sbin/route' and (not route_ticks or route_ticks[-1]!=link.now):
            route_ticks.append(link.now)
        return 'interface: pppoe0\ngateway: 192.0.2.1\n'
    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',cfg.targets), \
            patch.object(light.sqm,'run',side_effect=cli_reference) as cli, \
            patch.object(light.sqm,'parse_counter_link',side_effect=lambda *_:(7,link.values)), \
            patch.object(light.sqm,'wan_interface_observation',return_value=observation) as ifconfig, \
            patch.object(light,'notice'), \
            patch.object(light,'freebsd_echo_transport',side_effect=open_echo), \
            patch.object(light,'EchoRounds',side_effect=lambda *a:rounds(*a,clock=lambda:wire.now)):
        v=Virtual(tmp,route=light.sqm.route_from_observation(observation))
        cli.reset_mock()
        route_ticks.clear()
        counter_ticks.clear()
        c=v.collector
        c.adaptive_prime=adaptive
        c.periodic_cli=True
        c.counters=Mock(wraps=c.counters)
        c.lean_idle=c.lean_demand=c.compact_poll=True
        adapter=light.Light(link,cfg,v.route,stats)
        adapter.counter.clock=lambda:link.now
        # Isolate counter cadence from rule parsing (covered by compiled fixtures).
        adapter.sparse=sparse
        if sparse:
            # Match the complete adapter schema for recovery projection.
            # This replay has no rule reader and must report zero rule reads.
            stats.update(route_entries=0,route_exits=0,route_entry_checks=0,transition_exits=0,
                         rule_reads=0,rule_checks=0,load_references=0,rule_wall_us=0,
                         counter_wall_us=0,shaper_fast_reads=0,route_cpu_us=0,
                         shaper_cpu_us=0,echo_cpu_us=0)
        c.native_light=adapter
        if recover:
            def replacement():
                fresh=light.Light(link,cfg,v.route,stats)
                fresh.counter.clock=lambda:link.now
                fresh.sparse=sparse
                return fresh
            manager=light.Recovery(c,replacement,stats,clock=lambda:link.now)
            adapter=c.native_light
        if reference:
            c.transition_ready=lambda:False
        c.probes=Mock(wraps=c.probes)
        c.reader.route=Mock(wraps=c.reader.route)
        c.reader.snapshot=Mock(wraps=c.reader.snapshot)
        # Exercise collector dispatch independently from compiled topology fixtures.
        if exit_fixture:
            adapter.anchored_shaper=lambda:True
            adapter.measurement_snapshot=Mock(side_effect=lambda reader,rates:reader.snapshot())
        if window_fixture is not None:
            c.reader.measurement_persistent=lambda:None
            window_fixture(adapter,link,v.live)
        client=LocalClient()
        cycle=v.cycle(client,lambda:None)
        discarded=0
        try:
            cycle.start()
            for n in range(1,count+1):
                # Short spikes can divert a reference read into strict polling
                # before the adapter consumes its pending WAN validation.
                quiet=(burst_period and n<=120 and n%burst_period!=1)
                if pulse and n>30:
                    if isinstance(pulse,tuple):
                        phase=n%sum(pulse)
                        for width in pulse:
                            if phase<width:
                                break
                            phase-=width
                        quiet=phase>=4
                    else:
                        quiet=n%pulse>=4
                traffic=(.5,.5) if n<=30 or quiet or (mixed and n%100<65) else (160.,25.)
                v.advance(tuple(speed*step_ms/1000 for speed in traffic))
                v.now=n*step_ms/1000
                link.values=v.counts
                link.now=wire.now=v.now
                if fault=='third_index' and adapter.route_matches==3 and adapter.load_streak==25:
                    link.index=8
                if fault=='index' and n==count//2:
                    link.index=8
                if fault=='transport' and n==count//2:
                    adapter.echo=Mock(side_effect=OSError(errno.EPERM,'denied') if permission else OSError('synthetic socket loss'))
                if fault=='quorum' and n==count//2:
                    wire.receive=lambda timeout:None
                if all_cli_checks:
                    adapter.light_reference_at=None
                # A/B run with the same traffic and strict calibration.
                if strict_calibration:
                    c.periodic_cli=c.calibrated_reference()
                if (fault=='slow_gateway' and adapter.load_streak>=60 and
                        adapter.route_reference is not None and 28<=link.now-adapter.route_reference<30):
                    link.routes.collect_set.side_effect=lambda hosts:((cfg.interface,'192.0.2.3',7),)*3
                if (fault in ('route_only_entry','route_only_exit') and
                        c.route_transition is not None and
                        (c.transition_end is None or not adapter.anchored_shaper())):
                    original_boundary=adapter.boundary_route
                    def change_gateway(entry,**kw):
                        if entry==(fault=='route_only_entry'):
                            link.routes.collect_set.side_effect=lambda hosts:((cfg.interface,'192.0.2.3',7),)*3
                        return original_boundary(entry,**kw)
                    adapter.boundary_route=change_gateway
                previous=client.sequence
                row=cycle.step()
                if row is LIGHT_REPRIMED:
                    if previous!=client.sequence:
                        raise ValueError('Dispatched rejected observation')
                    discarded+=1
            escalated=(fault=='transport' and bool(reopen_errors) and
                       (len(reopen_errors)>1 or reopen_errors[0] not in (errno.EINTR,errno.EAGAIN)))
            if (stats['address_references']!=ifconfig.call_count or
                    link.fused<stats['load_rounds'] or
                    (not fault and stats['address_reads']!=link.addresses.collect.call_count+link.fused) or
                    stats['echo_sent']!=wire.sent or
                    (fault=='quorum' and stats['echo_matched']>=wire.sent) or
                    (stats['load_rounds']!=0 if fault in ('cold_shaper','calibration_wan','calibration_reload','calibration_shaper') else not stats['load_rounds']) or
                    (not recover and stats['fallbacks']!=int(bool(fault))) or
                    adapter.closed!=(escalated or (bool(fault) and fault!='transport')) or client.sequence+discarded!=count or v.writes or
                    stats['route_sets']<2*stats['load_rounds']):
                raise ValueError('Load replay invariant failed')
            if fault=='regression':
                if link.regression_at is None or not stats['fallbacks']:
                    raise ValueError('Counter regression was not exercised')
                stats['regression_at']=link.regression_at
            if fault=='transport' and recover:
                details=[call.kwargs for call in light.notice.call_args_list
                         if call.args[:2]==('fallback','transport')]
                if (len(details)!=1 or details[0].get('transport_kind')!=('permission' if permission else 'socket') or
                        details[0].get('transport_phase') not in ('transition','probe')):
                    raise ValueError('Missing bounded transport diagnosis')
            if recover and light.sqm.project_native_light(dict(native_light=stats)) is None:
                raise ValueError('Recovery accounting rejected')
            if exit_fixture:
                stats['adapter_snapshots']=adapter.measurement_snapshot.call_count
            return dict(stats,strict_counter_reads=c.counters.call_count,netstat_calls=sum(a.args[0]=="/usr/bin/netstat" for a in cli.call_args_list),fused_attempts=link.fused,cli_ping_calls=3*c.probes.call_count,strict_routes=c.reader.route.call_count,
                snapshots=c.reader.snapshot.call_count,cycles=count,discarded=discarded,controller_frames=client.sequence,
                max_counter_gap=max((b-a for a,b in zip(counter_ticks,counter_ticks[1:]+[v.now])),default=0),
                max_cli_route_gap=max((b-a for a,b in zip(route_ticks,route_ticks[1:]+[v.now])),default=0),
                simulated_cli_route_calls=sum(a.args[0]=='/sbin/route' for a in cli.call_args_list),
                simulated_echo_requests=wire.sent)
        finally:
            if recover:
                manager.close()
            else:
                adapter.close()
            cycle.close()


def compare_transitions(count=1000):
    before=replay(count=count,mixed=True,reference=True)
    after=replay(count=count,mixed=True)
    for k in ('controller_frames','discarded','load_rounds','route_sets','strict_routes','snapshots','checks','fallbacks'):
        if before[k]!=after[k]:
            raise ValueError('Changed measurement coverage')
    saved=before['cli_ping_calls']-after['cli_ping_calls']
    if (saved<=0 or saved!=3*after['transition_rounds'] or
            saved!=after['echo_sent']-before['echo_sent']):
        raise ValueError('Invalid probe replacement')
    return dict(cycles=count,cli_ping_before=before['cli_ping_calls'],cli_ping_after=after['cli_ping_calls'],
                transitions=after['transition_rounds'],strict_routes=after['strict_routes'],
                snapshots=after['snapshots'],controller_frames=after['controller_frames'])


def compare_light_routes(count=1000):
    before=replay(count=count,mixed=True,all_cli_checks=True)
    after=replay(count=count,mixed=True)
    for k in ('controller_frames','discarded','load_rounds','route_sets','strict_routes','snapshots',
              'checks','fallbacks','light_route_sets','echo_sent','echo_matched','cli_ping_calls'):
        if before[k]!=after[k]:
            raise ValueError('Light route coverage changed')
    commands=before['simulated_cli_route_calls']-after['simulated_cli_route_calls']
    if (commands<=0 or before['light_cli_sets']!=after['light_route_sets'] or
            commands!=3*(after['light_route_sets']-after['light_cli_sets'])):
        raise ValueError('Light route accounting mismatch')
    return dict(cycles=count,light_route_sets=after['light_route_sets'],cli_sets=after['light_cli_sets'],
                saved_commands=commands,strict_routes=after['strict_routes'],snapshots=after['snapshots'])


def compare_exits(count=1000):
    before=replay(count=count,mixed=True)
    after=replay(count=count,mixed=True,sparse=True)
    for k in ('controller_frames','discarded','load_rounds','echo_sent','fallbacks','snapshots'):
        if before[k]!=after[k]:
            raise ValueError('Transition changed coverage')
    saved=before['strict_routes']-after['strict_routes']
    if saved<=0 or saved!=after['route_sets']-before['route_sets']:
        raise ValueError('Missing transition route replacement')
    net=3*saved+before['simulated_cli_route_calls']-after['simulated_cli_route_calls']
    if net<=0 or saved!=after['route_entries']+after['route_exits']:
        raise ValueError('No net CLI saving')
    return dict(cycles=count,frames=after['controller_frames'],saved_route_commands=net,
                entries=after['route_entries'],exits=after['route_exits'],cli_rechecks=after['route_entry_checks'])


def compare_shaper_exits(count=1000):
    row=replay(count=count,mixed=True,sparse=True,exit_fixture=True)
    exits=row['adapter_snapshots']-row['load_rounds']-row['transition_exits']
    if exits<=0 or exits!=row['route_exits'] or row['fallbacks']:
        raise ValueError('Fast shaper dispatch mismatch')
    return dict(cycles=count,eligible_exits=exits,frames=row['controller_frames'])


def compare_cadence(count=400):
    base=replay(count=count)
    fast=replay(count=count,sparse=True)
    if base['strict_routes']+base['route_sets']!=fast['strict_routes']+fast['route_sets']:
        raise ValueError('Route boundary coverage changed')
    for k in ('controller_frames','load_rounds','discarded','echo_sent','fallbacks','snapshots'):
        if base[k]!=fast[k]:
            raise ValueError('Changed measurement coverage')
    if not 0<fast['netstat_calls']<base['netstat_calls']:
        raise ValueError('No command saving')
    return dict(cycles=count,reference_calls=base['netstat_calls'],fast_calls=fast['netstat_calls'],
                frames=fast['controller_frames'])


if __name__=='__main__':
    print(json.dumps(dict(mode='offline',bursts=replay(count=300,sparse=True,burst_period=7),recovery={fault:replay(fault,400,recover=True) for fault in ('gateway','index','quorum','transport')},shaper=compare_shaper_exits(),exits=compare_exits(),cadence=compare_cadence(),light_routes=compare_light_routes(),mixed=compare_transitions(),normal=replay(),**{k:replay(k,400)
                     for k in ('index','gateway','quorum')}),sort_keys=True))

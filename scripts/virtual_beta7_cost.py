#!/usr/bin/env python3
"""Offline post-write bracket and next poll. No writes, subprocesses or sockets."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests'),str(ROOT/'scripts'),str(ROOT/'contrib/experimental')]
from virtual_regulation_fixture import Virtual,RATES
from virtual_native_pair import Link,TARGETS,LOCAL
from test_native_combined import IFACE,DOWN,UP,RULE_ROWS
import native_light as light
import adaptive_sqm as sqm
import supervised_runtime as runtime


def bracket(fast,forced=False,fault=None,compact=False,adaptive=False,paired_gain=False,*,cascade=False,polls=1,inject=None):
    cfg=SimpleNamespace(interface='pppoe0',targets=tuple('.'.join(map(str,v)) for v in TARGETS))
    observation='inet 192.0.2.10 --> 192.0.2.1 netmask 0xffffffff'
    link=Link()
    link.local=LOCAL
    link.addresses=Mock(spec=light.AddressReader)
    link.addresses.collect.return_value=(7,light.cli_addresses(observation))
    link.routes=Mock(spec=light.RouteReader)
    link.routes.collect_set.return_value=(('pppoe0','192.0.2.1',7),)*3
    with tempfile.TemporaryDirectory() as tmp,patch.multiple(sqm,IFACE=cfg.interface,
            TARGETS=cfg.targets,BINDING={}),patch.object(sqm,'run',
            return_value='interface: pppoe0\ngateway: 192.0.2.1\n') as cli,patch.object(
            sqm,'parse_counter_link',side_effect=lambda *_:(7,link.values)),patch.object(
            sqm,'wan_interface_observation',return_value=observation) as ifconfig,patch.object(
            light,'parity'),patch.object(sqm,'_measurement_reference') as ref,patch.object(
            sqm,'_revalidate_measurement') as verify:
        v=Virtual(tmp,route=sqm.route_from_observation(observation))
        c=v.collector
        c.periodic_cli=c.compact_poll=c.lean_idle=c.lean_demand=True
        c.reader.measurement_persistent=lambda:None
        for obj,key in [(c.reader,'snapshot'),(c.reader,'route'),(c,'counters'),(c,'probes')]:
            setattr(obj,key,Mock(wraps=getattr(obj,key)))
        a=light.Light(link,cfg,v.route,stats=None)
        c.native_light=a
        a.counter.clock=lambda:link.now
        a.sparse=True
        a.recovery=Mock(stage=None,until=None)
        a.log=Mock()
        a.echo=Mock(return_value=(10.,12.,14.))
        a.ip=a.local=LOCAL
        a.validate=False
        a.rounds=42
        rules=Mock(inventory=None)
        rules.collect.return_value=RULE_ROWS
        a.window=light.RuleWindow(rules,IFACE,None,lambda:link.now)
        a.window.shaper=Mock()
        verify.return_value=v.live
        link.values=v.counts=(10000,5000)
        for n in range(4):
            link.now=v.now=n+1.
            if not a.load_route(True):
                raise AssertionError('warmup')
        previous=(v.live[0],(201.,40.),v.live[2])
        ref.return_value=(previous,DOWN+"\n"+UP,({},previous))
        a.window.observe(c.reader.measurement_persistent)
        ref.return_value=(v.live,DOWN+"\n"+UP,({},v.live))
        c.last_full=v.now-1
        for b in c.baseline:
            for _ in range(16):
                b.append(10.)
        c.prime_adapter=light.prime_adapter
        c.compact_commit=compact
        c.adaptive_prime=adaptive
        c.paired_gain=paired_gain
        c.paired_return=cascade
        c.operation_stats=dict.fromkeys(sqm.OPERATION_FIELDS,0)
        c.operation_stats['proof_calls']=1
        for m in (cli,ifconfig,ref):
            m.reset_mock()
        if fault:
            fault(a,link)
        c.prime(RATES,minimum_counters=(1,1),after_commit=fast)
        if fast and c.operation_stats["paired_primes"] and c.last_full!=v.now-1:
            raise AssertionError("Full poll deadline postponed")
        for i in range(polls):
            v.advance((165,23))
            link.values=v.counts
            link.now=v.now
            if inject:
                inject(i,a,link,c,v)
            sample=c.poll(RATES,force_full=forced)
            if sample.traffic!=(165.,23.) or sample.replies!=(10.,12.,14.):
                raise AssertionError('Changed observed sample')
        commands=dict(ipfw=3*(c.reader.snapshot.call_count+ref.call_count),
            route=3*c.reader.route.call_count,netstat=c.counters.call_count,
            ping=3*c.probes.call_count,ifconfig=c.reader.route.call_count+ifconfig.call_count)
        for call in cli.call_args_list:
            commands[Path(call.args[0]).name]+=1
        return commands,c.operation_stats['paired_primes'],sample.traffic


def cadence(fast):
    with tempfile.TemporaryDirectory() as work:
        v=Virtual(work)
        c=v.collector
        c.compact_poll=True
        c.operation_stats={} if fast else None
        c.prime(RATES)
        def advance(delta):
            v.now+=delta
        def counters():
            advance(.02)
            return round(v.now*20000000),round(v.now*1000000)
        c.counters=counters
        for _ in range(120):
            runtime.wait_next(c,lambda:False,c.clock,advance)
            advance(.10)
            sample=c.poll(RATES)
            if abs(sample.traffic[0]-160)>.001:
                raise AssertionError('Counter interval drift')
        return round(7200/v.now,3)


if __name__=='__main__':
    for fast in (False,True):
        print(fast,cadence(fast),bracket(fast),bracket(fast,True))

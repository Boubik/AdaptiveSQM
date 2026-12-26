"""Offline continuous collector, native codecs and controller with no network access."""
from contextlib import nullcontext
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from virtual_regulation_fixture import Virtual,LocalClient
from virtual_native_pair import Link,Replies,TARGETS
from trusted_measurements import LIGHT_REPRIMED
import native_echo
import native_light


def replay(fault=False):
    cfg=SimpleNamespace(interface='pppoe0',targets=tuple('.'.join(map(str,v)) for v in TARGETS))
    link=Link()
    link.local=bytes([192,0,2,10])
    wire=Replies()
    rounds=native_echo.EchoRounds
    with tempfile.TemporaryDirectory() as tmp, \
            patch.object(native_light.sqm,'IFACE',cfg.interface), \
            patch.object(native_light.sqm,'run',return_value='fixture'), \
            patch.object(native_light.sqm,'parse_counter_link',side_effect=lambda *_:(7,link.values)), \
            patch.object(native_light.sqm,'wan_interface_observation',return_value='inet 192.0.2.10') as addr, \
            patch.object(native_light.sqm,'route_from_observation',return_value='b'*64), \
            patch.object(native_light,'notice'), \
            patch.object(native_light,'freebsd_echo_transport',return_value=nullcontext(wire)), \
            patch.object(native_light,'EchoRounds',side_effect=lambda *a:rounds(*a,clock=lambda:wire.now)):
        v=Virtual(tmp)
        c=v.collector
        c.lean_idle=c.lean_demand=c.compact_poll=True
        stats=dict(rounds=0,reads=0,checks=0,fallbacks=0)
        adapter=native_light.Light(link,cfg,v.route,stats)
        adapter.counter.clock=lambda:link.now
        c.native_light=adapter
        client=LocalClient()
        cycle=v.cycle(client,lambda:None)
        full=discarded=light=0
        try:
            cycle.start()
            for n in range(1,3501):
                v.advance((30.,2.) if n%100>=90 else (.5,.5))
                link.values=v.counts
                link.now=wire.now=n
                if fault and n==1750:
                    link.index=8
                row=cycle.step()
                if row is LIGHT_REPRIMED:
                    discarded+=1
                elif row['full_observation']:
                    full+=1
                else:
                    light+=1
            if (stats['rounds']!=adapter.rounds or stats['fallbacks']!=int(fault) or
                    not 0<addr.call_count<=stats['checks']<adapter.rounds or not full or not discarded or not adapter.rounds or adapter.closed!=fault or
                    client.sequence!=full+light or v.writes or wire.sent!=3*adapter.rounds):
                raise ValueError('Replay invariant failed')
            return dict(address_cli_checks=addr.call_count,rounds=3500,strict=full,telemetry=light,discarded=discarded,
                native_rounds=adapter.rounds,simulated_echo_requests=wire.sent,
                parity_checks=adapter.counter.parity_checks,cli_fallback=adapter.closed,
                controller_frames=client.sequence)
        finally:
            adapter.close()
            cycle.close()


if __name__=='__main__':
    print(json.dumps(dict(mode='offline',normal=replay(),index_change=replay(True)),sort_keys=True))

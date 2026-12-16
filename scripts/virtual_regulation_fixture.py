"""Disposable end-to-end fixture. All counters, RTT and kernel rates are virtual.

Actual session journal files are written in a temporary directory supplied by
the fixture caller. This module cannot invoke ipfw or native shaper commands.
"""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import controller_channel
import controller_client
import native_backend
import regulation_cycle
import trusted_measurements

RATES=(200000,40000)
FLOORS=(40000,8000)
CAPS=(300000,60000)
THRESHOLDS=(20.,30.,50.)
SOURCE='a'*64
ROUTE='b'*64


class Virtual:
    def __init__(self,directory,rates=RATES,floors=FLOORS,caps=CAPS,*,route=ROUTE):
        self.now=0.
        self.route=route
        self.source=SOURCE
        self.live=((10,20),tuple(v/1000 for v in rates),(('virtual-down',),('virtual-up',)))
        self.counts=(0,0)
        self.rtts=(10.,12.,14.)
        self.writes=[]
        self.reader=broker_evidence.Reader(lambda:self.source,self.snapshot,
                    lambda:self.route,self.online,clock=lambda:self.now)
        evidence=self.reader.collect()
        self.policy=broker_policy.Policy('c'*64,evidence.identity,route,rates,
                                         floors,caps,active=True,clock=lambda:self.now)
        self.path=Path(directory)/'recovery.json'
        sqm.begin_journal(self.path,route,self.live)
        # Deliberately no native command function in this namespace.
        ops=SimpleNamespace(snapshot=self.snapshot,write_rate=self.write,
            checked_route=self.checked_route,normalized=sqm.normalized,
            restore_journal=self.restore,
            read_recovery=sqm.read_recovery,atomic_json=sqm.atomic_json,
            BINDING_TOKEN=sqm.BINDING_TOKEN,TARGETS=sqm.TARGETS,
            DEFAULT_TARGETS=sqm.DEFAULT_TARGETS)
        self.backend=native_backend.Backend(self.policy,self.reader,self.path,lambda:None,ops=ops)
        self.collector=trusted_measurements.Collector(self.reader,lambda:self.counts,
                            lambda:self.rtts,evidence.identity,route,floors)

    def snapshot(self):
        return self.live

    def checked_route(self,route):
        if route!=self.route:
            raise ValueError('Virtual route changed')

    def online(self,route):
        self.checked_route(route)
        if sum(v is not None for v in self.rtts)<2:
            raise ValueError('Virtual quorum lost')

    def write(self,live,i,rate):
        if live!=self.live:
            raise ValueError('Virtual stale native snapshot')
        self.writes.append((i,rate))
        rates=list(live[1])
        rates[i]=rate
        self.live=(live[0],tuple(rates),live[2])
        return self.live

    def restore(self,path,**kwargs):
        # Execute the actual recovery implementation, but replace every
        # native operation with this fixture's in-memory equivalents.
        with patch.object(sqm,'snapshot',self.snapshot), \
                patch.object(sqm,'route_identity',lambda:self.route), \
                patch.object(sqm,'verify_online',self.online), \
                patch.object(sqm,'checked_route',self.checked_route), \
                patch.object(sqm,'write_rate',self.write):
            return sqm.restore_journal(path,**kwargs)

    def advance(self,traffic,rtts=(10.,12.,14.)):
        self.now+=1
        self.counts=tuple(v+round(t*1e6/8) for v,t in zip(self.counts,traffic))
        self.rtts=rtts

    def cycle(self,client,alive,**kwargs):
        return regulation_cycle.Cycle(client,self.policy,self.backend,self.collector,alive,**kwargs)

    def journal(self):
        return sqm.read_recovery(self.path)


class LocalClient(controller_client.Client):
    """In-process transport for unit tests; same client/worker protocol."""
    def __init__(self,rates=RATES,holds=(0.,0.),*,floors=FLOORS,caps=CAPS,learned=(None,None),diagnostic_history=True,adaptive_retry=False):
        class Socket:
            def close(self):
                pass
        super().__init__(Socket(),list(rates),list(floors),list(caps))
        ctl=sqm.Controller(tuple(v/1000 for v in floors),tuple(v/1000 for v in caps),*THRESHOLDS,
                           diagnostic_history=diagnostic_history,adaptive_retry=adaptive_retry)
        ctl.learned_hint=[v/1000 if v is not None else None for v in learned]
        ctl.blocked_until=[holds[0]]*2
        ctl.down_until=[holds[1]]*2
        self.engine=controller_channel.Engine(ctl,list(rates),list(floors),list(caps),holds=holds)

    def exchange(self,row):
        return self.engine.step(row) if row['kind']=='sample' else self.engine.acknowledge(row)


def trace(virtual,client,alive,outcome):
    cycle=virtual.cycle(client,alive)
    cycle.start()
    confirmed=0
    ready=False
    for i in range(1,33):
        traffic=(.5,.5) if i<=16 else (195.,1.)
        rtts=(10.,12.,14.)
        if i>16 and outcome=='decrease':
            rtts=(100.,102.,104.)
        elif virtual.live[1][0]>200 and outcome=='gain':
            traffic=(202.,1.)
        virtual.advance(traffic,rtts)
        result=cycle.step()
        ready=ready or result['baseline_ready']
        confirmed+=int(result['gain_confirmed'])
        if result['verified_rates_kbit']!=list(virtual.policy.rates):
            raise ValueError('Unverified fixture rate projection')
    j=virtual.journal()
    if outcome=='gain':
        ok=(ready and confirmed==1 and virtual.writes==[(0,205.)] and
            j['allowed']==[[205.,40.]] and 'unconfirmed_increase' not in j)
    elif outcome=='rollback':
        ok=(ready and confirmed==0 and virtual.writes==[(0,205.),(0,200.)] and
            j['allowed']==[[200.,40.]] and 'unconfirmed_increase' not in j)
    elif outcome=='decrease':
        ok=(ready and confirmed==0 and bool(virtual.writes) and
            all(i==0 and r<200. for i,r in virtual.writes) and
            j['allowed']==[list(virtual.live[1])] and 'unconfirmed_increase' not in j)
    else:
        raise ValueError('Unknown fixture outcome')
    return dict(match=ok,samples=32,virtual_writes=len(virtual.writes),
                independently_confirmed_gains=confirmed)

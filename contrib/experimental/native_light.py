"""Opt-in broker-only telemetry. No worker descriptors, proposals or shaper writes."""
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
import re
import subprocess

import adaptive_sqm as sqm
from native_counter_source import CounterReader, ReferenceEndpoint
from native_echo import EchoRounds, EchoSource, freebsd_echo_transport
from native_library import counter_library, digest

ERRORS=(ValueError,OSError,RuntimeError,TypeError,OverflowError,subprocess.SubprocessError)


def requested(state,config,source):
    if config.count is not None or not re.fullmatch('[a-f0-9]{64}',config.binding):
        return False
    try:
        row=sqm.bounded_private_json(state/'native-light.json',512)
    except FileNotFoundError:
        return False
    return (type(row) is dict and type(row.get('schema')) is int and
            row==dict(schema=1,version=sqm.VERSION,binding=config.binding,mode='light',source=digest(source)))


def notice(outcome,reason,**counts):
    try:
        sqm.emit(event='isolated_native_light',outcome=outcome,reason=reason,**counts)
    except (OSError,ValueError):
        pass


@contextmanager
def prepare(source,config,state,guard):
    """Compile the verified bundle asset once under the broker lease before journaling."""
    with ExitStack() as stack:
        reader=None
        if source is not None:
            try:
                if requested(state,config,source):
                    library=stack.enter_context(counter_library(source,digest(source),guard,continuous=True))
                    reader=CounterReader(library)
            except ERRORS:
                # A guard failure must still be observed by the lifecycle.
                guard()
                notice('fallback','setup')
        yield reader


class Reference:
    def __init__(self,interface):
        self.interface=interface
        self.index=None

    def __call__(self):
        index,values=sqm.parse_counter_link(
            sqm.run('/usr/bin/netstat','-ibn','-I',self.interface),self.interface)
        if self.index is not None and index!=self.index:
            raise ValueError('Reference index changed')
        self.index=index
        return values

    def check(self,index):
        if self.index!=index:
            raise ValueError('Native index changed')


class Light:
    """One route epoch. Any native failure retires both adapters until restart/rebind."""
    def __init__(self,reader,config,route):
        self.interface=config.interface
        self.route=route
        self.targets=tuple(IPv4Address(v).packed for v in config.targets)
        self.counter=ReferenceEndpoint(reader,self.interface,Reference(self.interface),
            parity_interval=10,max_parity_seconds=10)
        self.stack=ExitStack()
        self.closed=False
        self.local=self.echo=None
        self.rounds=0

    def close(self):
        if not self.closed:
            self.closed=True
            self.counter.retire()
            if self.echo is not None:
                self.echo.retire()
            self.stack.close()

    def disable(self,reason):
        if not self.closed:
            self.close()
            notice('fallback',reason,rounds=self.rounds)

    def read(self,minimum):
        if self.closed:
            return None
        try:
            values=self.counter.read()
            if any(a<b for a,b in zip(values,minimum)):
                raise ValueError('Counter below verified endpoint')
            return values
        except ERRORS:
            self.disable('counter')
            return None

    def probe(self):
        if self.closed:
            return None
        try:
            if sqm.IFACE!=self.interface:
                raise ValueError('Interface changed')
            observation=sqm.wan_interface_observation()
            rows=re.findall(r'(?m)^\s*inet\s+(\S+)',observation)
            if len(rows)!=1:
                raise ValueError('Ambiguous source')
            local=IPv4Address(rows[0]).packed
            # Full CLI polls bracket each light run. Revalidate routing at
            # setup and every counter parity boundary, local IP every round.
            if self.echo is None or self.counter.last_bracketed:
                if sqm.route_from_observation(observation)!=self.route:
                    raise ValueError('Route changed')
            if self.echo is None:
                self.local=local
                transport=self.stack.enter_context(freebsd_echo_transport(local,self.targets))
                self.echo=EchoSource(EchoRounds(local,self.targets),transport)
            if local!=self.local:
                raise ValueError('Local address changed')
            replies=self.echo()
            if sum(v is not None for v in replies)<2:
                self.disable('quorum')
                return None
            self.rounds+=1
            if self.rounds==1 or self.rounds%3500==0:
                notice('active','telemetry',rounds=self.rounds,direct_reads=self.counter.direct_reads,
                       parity_checks=self.counter.parity_checks)
            return replies
        except ERRORS:
            self.disable('echo')
            return None

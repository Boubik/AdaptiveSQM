"""Opt-in broker-only telemetry. No worker descriptors, proposals or shaper writes."""
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
import re
import subprocess

import adaptive_sqm as sqm
from native_counter_source import WanReader, ReferenceEndpoint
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
def prepare(source,config,state,guard,stats=None):
    """Compile the verified bundle asset once under the broker lease before journaling."""
    with ExitStack() as stack:
        reader=None
        if source is not None:
            try:
                if requested(state,config,source):
                    library=stack.enter_context(counter_library(source,digest(source),guard,continuous=True))
                    reader=WanReader(library)
            except ERRORS+(AttributeError,):
                # A guard failure must still be observed by the lifecycle.
                guard()
                if stats is not None:
                    stats.update(state='setup',fallbacks=stats['fallbacks']+1)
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
    def __init__(self,reader,config,route,stats=None,*,log=None):
        self.log=notice if log is None else log
        self.interface=config.interface
        self.route=route
        self.targets=tuple(IPv4Address(v).packed for v in config.targets)
        self.reader=reader
        self.stats=stats
        if stats is not None:
            stats['state']='waiting'
        self.ip=None
        self.validate=True
        self.counter=ReferenceEndpoint(self,self.interface,Reference(self.interface),
            parity_interval=10,max_parity_seconds=10)
        self.stack=ExitStack()
        self.closed=False
        self.local=self.echo=None
        self.rounds=0

    def collect(self,interface):
        row=self.reader.collect(interface)
        ip=self.reader.local
        if (type(ip) is not bytes or len(ip)!=4 or ip[0] in (0,127) or ip[0]>=224
                or (self.ip is not None and ip!=self.ip)):
            raise ValueError('WAN source drift')
        self.ip=ip
        if self.stats is not None:
            self.stats['reads']+=1
        return row

    def close(self):
        if not self.closed:
            self.closed=True
            self.counter.retire()
            self.reader=None
            if self.stats is not None and self.stats['state'] in ('active','waiting'):
                self.stats['state']='waiting'
            if self.echo is not None:
                self.echo.retire()
            self.stack.close()

    def disable(self,reason):
        if not self.closed:
            self.close()
            if self.stats is not None:
                self.stats.update(state=reason,fallbacks=self.stats['fallbacks']+1)
            self.log('fallback',reason,rounds=self.rounds)

    def read(self,minimum):
        if self.closed:
            return None
        try:
            values=self.counter.read()
            if self.counter.last_bracketed:
                self.validate=True
                if self.stats is not None:
                    self.stats['checks']+=1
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
            local=self.ip
            if local is None:
                raise ValueError('Missing source')
            if self.validate:
                observation=sqm.wan_interface_observation()
                rows=re.findall(r'(?m)^\s*inet\s+(\S+)',observation)
                if (len(rows)!=1 or IPv4Address(rows[0]).packed!=local or
                        sqm.route_from_observation(observation)!=self.route):
                    self.disable('wan')
                    return None
                self.validate=False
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
            if self.stats is not None:
                self.stats.update(state='active',rounds=self.stats['rounds']+1)
            if self.rounds==1 or self.rounds%3500==0:
                self.log('active','telemetry',rounds=self.rounds,direct_reads=self.counter.direct_reads,
                       parity_checks=self.counter.parity_checks)
            return replies
        except ERRORS:
            self.disable('echo')
            return None

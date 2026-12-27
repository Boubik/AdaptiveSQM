"""Opt-in broker-only WAN observations. No worker descriptors, proposals or shaper writes."""
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
import re
import time
import hashlib
from native_counter_source import RuleReader, cli_rules, parity, ShaperReader, FqReader, ShaperGuard
import json
import subprocess

import adaptive_sqm as sqm
from native_counter_source import AddressReader, cli_addresses, WanReader, ReferenceEndpoint, RouteReader
from native_echo import EchoRounds, EchoSource, freebsd_echo_transport
from native_library import counter_library, digest

ERRORS=(ValueError,OSError,RuntimeError,TypeError,OverflowError,subprocess.SubprocessError)


def combined_source(source,route_source):
    return source+b'\n#define ASQM_ROUTE_MS 75\n'+route_source


def shaper_digest(parts):
    return digest(''.join(digest(part) for part in parts).encode('ascii'))


def requested(state,config,source,route_source=None,rule_source=None):
    if config.count is not None or not re.fullmatch('[a-f0-9]{64}',config.binding):
        return False
    try:
        row=sqm.bounded_private_json(state/'native-light.json',512)
    except FileNotFoundError:
        return False
    if type(row) is not dict or type(row.get('schema')) is not int:
        return False
    expected=dict(schema=1,version=sqm.VERSION,binding=config.binding,mode='light',source=digest(source))
    if row==expected:
        return 'light'
    if type(route_source) is bytes and row==dict(expected,mode='load',route=digest(route_source)):
        return 'load'
    if (type(route_source) is bytes and type(rule_source) is tuple and len(rule_source)==3 and
            all(type(v) is bytes for v in rule_source) and
            row==dict(expected,mode='fast',route=digest(route_source),rules=shaper_digest(rule_source))):
        return 'fast'
    return False


def notice(outcome,reason,**counts):
    try:
        sqm.emit(event='isolated_native_light',outcome=outcome,reason=reason,**counts)
    except (OSError,ValueError):
        pass


@contextmanager
def prepare(source,config,state,guard,stats=None,route_source=None,rule_source=None):
    """Compile the verified bundle asset once under the broker lease before journaling."""
    with ExitStack() as stack:
        reader=None
        if source is not None:
            try:
                mode=requested(state,config,source,route_source,rule_source)
                if mode:
                    rules=None
                    if mode=='fast':
                        libs=[stack.enter_context(counter_library(part,digest(part),guard,continuous=True))
                              for part in rule_source]
                        rules=RuleReader(libs[0])
                        rules.inventory=(ShaperReader(libs[1]),FqReader(libs[2]))
                        mode='load'
                    if mode=='load':
                        source=combined_source(source,route_source)
                    library=stack.enter_context(counter_library(source,digest(source),guard,continuous=True))
                    routes=RouteReader(library) if mode=='load' else None
                    addresses=AddressReader(library) if mode=='load' else None
                    reader=WanReader(library)
                    reader.rules=rules
                    reader.addresses=addresses
                    reader.routes=routes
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


class RuleWindow:
    """One epoch. Only substitute a verified, exclusive two-rule inventory."""
    def __init__(self,reader,interface,stats,clock=time.monotonic):
        self.reader,self.interface,self.stats,self.clock=reader,interface,stats,clock
        self.anchor=None
        inventory=getattr(reader,'inventory',None)
        self.shaper=ShaperGuard(*inventory) if type(inventory) is tuple else None
        self.reference=None
        self.left=0
        self.until=0.

    def observe(self,persistent):
        now=self.clock()
        check=not self.left or not 0<self.until-now<=10
        if sqm.IFACE!=self.interface or sqm.BINDING is None:
            raise ValueError('IPFW scope changed')
        if check:
            if self.shaper is None:
                live,text=sqm.snapshot_with_rules(persistent_reader=persistent)
            else:
                live,text,reference=sqm._measurement_reference(persistent)
            refs=cli_rules(text)
            if len(refs)!=2 or len(sqm._shaping_lines(text))!=2:
                raise ValueError('Additional shaping rules')
        else:
            live,refs,_,text=self.anchor
        rows=self.reader.collect(live,self.interface)
        if len(rows)!=2:
            raise ValueError('Ambiguous native inventory')
        parity(rows,refs,refs,live)
        if self.anchor and (rows!=self.anchor[2] or refs!=self.anchor[1] or live[2]!=self.anchor[0][2]):
            raise ValueError('Rule epoch changed')
        if self.shaper is not None:
            self.shaper.check(live,check)
            if check:
                self.reference=reference
        if check:
            # Store only selected CLI lines. No unrelated firewall text.
            self.anchor=(live,refs,rows,'\n'.join(sqm._shaping_lines(text)))
            self.left,self.until=9,now+10
        else:
            if self.shaper is None:
                queues=sqm.run('/sbin/ipfw','queue','show')
                sched=sqm.run('/sbin/ipfw','sched','show')
                live=sqm._verify_snapshot_text(text,queues,sched,None,persistent)
            else:
                live=sqm._revalidate_measurement(self.reference,persistent)
                if live!=self.anchor[0]:
                    raise ValueError('Binding changed during measurement')
            self.left-=1
        if self.stats is not None:
            self.stats['rule_reads']+=1
            self.stats['rule_checks']+=int(check)
            if self.shaper is not None:
                self.stats['shaper_fast_reads']+=int(not check)
        return live


class Light:
    """One route epoch. Any native failure retires both adapters until restart/rebind."""
    def __init__(self,reader,config,route,stats=None,*,log=None):
        self.log=notice if log is None else log
        self.interface=config.interface
        self.route=route
        self.targets=tuple(IPv4Address(v).packed for v in config.targets)
        self.reader=reader
        self.routes=getattr(reader,'routes',None)
        self.load_enabled=isinstance(self.routes,RouteReader)
        self.hosts=tuple(config.targets)
        self.route_index=None
        self.address_reader=getattr(reader,'addresses',None)
        self.native_address=isinstance(self.address_reader,AddressReader)
        self.address_anchor=None
        self.path_key=None
        self.route_reference=None
        self.parsed_address=None
        self.entry_count=0
        self.fuse_next=None
        rules=getattr(reader,'rules',None)
        self.window=RuleWindow(rules,self.interface,stats) if isinstance(rules,RuleReader) and self.native_address else None
        self.sparse=bool(self.window)
        self.reference_at=None
        if self.window and self.window.shaper is not None and stats is not None:
            stats.setdefault('shaper_fast_reads',0)
            stats.setdefault('transition_exits',0)
            for k in ('route_entries','route_entry_checks','route_exits','route_cpu_us','shaper_cpu_us','echo_cpu_us'):
                stats.setdefault(k,0)
        if self.window and stats is not None:
            for field in ('rule_reads','rule_checks','load_references','rule_wall_us','counter_wall_us'):
                stats.setdefault(field,0)
        if self.native_address and stats is not None:
            stats.setdefault('fused_reads',0)
            stats.setdefault('address_reads',0)
            stats.setdefault('address_references',0)
        self.load_count=0
        self.load_at=None
        self.light_reference_at=None
        self.light_since_reference=0
        self.stats=stats
        if self.load_enabled and stats is not None:
            stats.setdefault('load_rounds',0)
            stats.setdefault('route_sets',0)
            stats.setdefault('light_route_sets',0)
            stats.setdefault('light_cli_sets',0)
            if 'echo_sent' in stats:
                stats.setdefault('transition_rounds',0)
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

    def address_observation(self,verify,link=None):
        # Pin the complete CLI spelling only after exact binary parity.
        # Every reuse requires a fresh index, local, mask, peer and broadcast.
        if not self.native_address:
            return sqm.wan_interface_observation()
        index,rows=self.address_reader.collect(self.interface) if link is None else link
        if len(rows)!=1 or (self.route_index is not None and index!=self.route_index):
            raise ValueError('Address index or multiplicity changed')
        if self.address_anchor is not None and (index,rows)!=self.address_anchor[:2]:
            raise ValueError('Native address drift')
        self.route_index=index
        reference=verify or self.address_anchor is None
        if reference:
            observation=sqm.wan_interface_observation()
            if cli_addresses(observation)!=rows:
                raise ValueError('Address parity failed')
            self.address_anchor=(index,rows,observation)
        if self.stats is not None:
            self.stats['address_reads']+=1
            self.stats['address_references']+=int(reference)
        return self.address_anchor[2]

    def cpu_start(self):
        return time.thread_time_ns() if self.stats is not None and 'route_cpu_us' in self.stats else None

    def account_cpu(self,key,start):
        if start is not None:
            self.stats[key]+=(time.thread_time_ns()-start)//1000

    def measured_echo(self):
        start=self.cpu_start()
        try:
            return self.echo()
        finally:
            self.account_cpu('echo_cpu_us',start)

    def route_due(self):
        now=self.counter.clock()
        return (self.route_reference is None or self.entry_count>=9 or
                not 0<=now-self.route_reference<10)

    def boundary_route(self,entry):
        # Only non-forced, compact, read-only polls. Bound both elapsed
        # time and observation count between independent CLI comparisons.
        verify=entry and self.route_due()
        if not self.load_route(verify):
            return False
        if entry:
            self.entry_count+=1
        if self.stats is not None and 'route_entries' in self.stats:
            self.stats['route_entries' if entry else 'route_exits']+=1
            self.stats['route_entry_checks']+=int(verify)
        return True

    def load_route(self,verify=False,*,telemetry=False,link=None):
        start=self.cpu_start()
        try:
            return self._load_route(verify,telemetry=telemetry,link=link)
        finally:
            self.account_cpu('route_cpu_us',start)

    def _load_route(self,verify=False,*,telemetry=False,link=None):
        """Check all three target paths against the original complete CLI identity."""
        if self.closed or not self.load_enabled:
            return False
        try:
            if sqm.IFACE!=self.interface or tuple(sqm.TARGETS)!=self.hosts:
                raise ValueError('WAN scope changed')
            observation=self.address_observation(verify,link)
            # Reuse parsing only. address_observation above still compares
            # every fresh native row, including index, mask and PPP peer.
            if self.parsed_address is None or observation!=self.parsed_address[0]:
                addresses=tuple(re.findall(r'(?m)^\s*inet\s+([^\n]+)',observation))
                if len(addresses)!=1 or not addresses[0].split():
                    raise ValueError('WAN address unavailable')
                ip=IPv4Address(addresses[0].split()[0]).packed
                self.parsed_address=(observation,addresses,ip)
            else:
                _,addresses,ip=self.parsed_address
            if self.ip is not None and self.ip!=ip:
                raise ValueError('WAN address changed')
            self.ip=ip
            paths=[]
            observed=self.routes.collect_set(self.hosts)
            if type(observed) is not tuple or len(observed)!=3:
                raise ValueError('Incomplete route set')
            for host,(name,gateway,index) in zip(self.hosts,observed):
                if name!=self.interface or (self.route_index is not None and index!=self.route_index):
                    raise ValueError('WAN path changed')
                self.route_index=index
                paths.append((host,gateway))
            key=(self.interface,tuple(addresses),tuple(paths),self.route)
            if self.path_key!=key:
                fingerprint=hashlib.sha256(json.dumps([self.interface,addresses,paths]).encode()).hexdigest()
                if fingerprint!=self.route:
                    raise ValueError('Route parity failed')
                self.path_key=key
            if verify:
                if sqm.route_from_observation(observation)!=self.route:
                    raise ValueError('Route parity failed')
                self.route_reference=self.counter.clock()
                self.entry_count=0
            if telemetry and self.counter.index!=self.route_index:
                raise ValueError('Telemetry path index changed')
            if self.stats is not None:
                if telemetry:
                    self.stats['light_route_sets']+=1
                    self.stats['light_cli_sets']+=int(verify)
                else:
                    self.stats['route_sets']+=1
            return True
        except ERRORS:
            self.disable('wan')
            return False

    def verify_light_path(self):
        # Only telemetry from a bracketed counter read reaches this path.
        # Always query every destination. Only the CLI cross-check is spaced.
        now=self.counter.last_read_at
        if not self.counter.last_bracketed or now is None:
            self.disable('wan')
            return False
        reference=(self.light_reference_at is None or self.light_since_reference>=2 or
                   now-self.light_reference_at>=30)
        if not self.load_route(reference,telemetry=True):
            return False
        if reference:
            self.light_reference_at=now
            self.light_since_reference=0
        else:
            self.light_since_reference+=1
        return True

    def begin_load(self,minimum,now):
        verify=(self.load_at is None or now-self.load_at>=10 or self.load_count>=10)
        # A recent CLI comparison of the same paths in another mode
        # can cover this entry. Counter cadence remains independent.
        shared=self.sparse and self.native_address
        route_check=self.route_due() if shared else verify
        # On reference rounds CLI follows route verification and the
        # upper guard is a new read. Fast intermediate rounds use the
        # fused counter directly, with both route boundaries still required.
        if self.native_address and callable(getattr(type(self.reader),'collect_link',None)):
            self.fuse_next=route_check
        elif not self.load_route(route_check):
            return None
        try:
            start=time.monotonic_ns() if self.window else 0
            reference=(not self.sparse or verify or self.load_count%4==0 or
                       self.reference_at is None or now-self.reference_at>=4)
            values=self.read(minimum,verify=reference)
            if values is not None and self.counter.last_bracketed:
                self.reference_at=now
            if self.window and self.stats is not None:
                self.stats['counter_wall_us']+=(time.monotonic_ns()-start)//1000
                self.stats['load_references']+=int(values is not None and self.counter.last_bracketed)
        finally:
            self.fuse_next=None
        if values is None:
            return None
        if self.counter.index!=self.route_index:
            self.disable('wan')
            return None
        if shared and not route_check:
            self.entry_count+=1
        if verify:
            self.load_at=now
            self.load_count=0
        self.validate=False
        return values

    def anchored_shaper(self):
        # Only a complete, still current topology reference is eligible.
        w=self.window
        return (w is not None and w.shaper is not None and w.anchor is not None
                and w.left>0 and 0<w.until-w.clock()<=10)

    def measurement_snapshot(self,reader,rates=None):
        if not self.window:
            return reader.snapshot()
        start=time.monotonic_ns()
        cpu=self.cpu_start()
        try:
            if rates is not None and self.window.anchor is not None:
                if tuple(round(v*1000) for v in self.window.anchor[0][1])!=rates:
                    self.window.left=0
            return self.window.observe(reader.measurement_persistent)
        except ERRORS+(AttributeError,KeyError,IndexError):
            self.disable('wan')
            return None
        finally:
            if self.stats is not None:
                self.account_cpu('shaper_cpu_us',cpu)
                self.stats['rule_wall_us']+=(time.monotonic_ns()-start)//1000

    def finish_load(self):
        if not self.load_route():
            return False
        self.load_count+=1
        if self.stats is not None:
            self.stats['load_rounds']+=1
        return True

    def collect(self,interface):
        fused=self.fuse_next is not None
        if fused:
            verify,self.fuse_next=self.fuse_next,None
            row,link=self.reader.collect_link(interface)
            if (self.counter.index is not None and row['ifindex']!=self.counter.index):
                raise ValueError('Counter interface index changed')
            if not self.load_route(verify,link=link):
                raise ValueError('Fused route mismatch')
        else:
            row=self.reader.collect(interface)
        ip=self.reader.local
        if (type(ip) is not bytes or len(ip)!=4 or ip[0] in (0,127) or ip[0]>=224
                or (self.ip is not None and ip!=self.ip)):
            raise ValueError('WAN source drift')
        self.ip=ip
        if self.stats is not None:
            self.stats['reads']+=1
            if fused:
                self.stats['fused_reads']+=1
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

    def read(self,minimum,*,verify=False):
        if self.closed:
            return None
        try:
            values=self.counter.read(verify=verify)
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

    def transition_probe(self):
        # Quorum only. The caller still checks both route boundaries
        # and discards this entire interval, including RTT and gain history.
        if (self.closed or not self.load_enabled or self.validate or self.echo is None or
                self.local!=self.ip or sqm.IFACE!=self.interface or tuple(sqm.TARGETS)!=self.hosts):
            self.disable('wan')
            return None
        try:
            replies=self.measured_echo()
        except ERRORS:
            self.disable('echo')
            return None
        if sum(v is not None for v in replies)<2:
            self.disable('quorum')
        elif self.stats is not None and 'transition_rounds' in self.stats:
            self.stats['transition_rounds']+=1
        return replies

    def probe(self):
        if self.closed:
            return None
        try:
            if sqm.IFACE!=self.interface:
                raise ValueError('Interface changed')
            local=self.ip
            if local is None:
                raise ValueError('Missing source')
            if self.validate and self.load_enabled:
                if not self.verify_light_path():
                    return None
                self.validate=False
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
                rounds=EchoRounds(local,self.targets)
                if self.stats is not None and 'echo_sent' in self.stats:
                    rounds.accounting=self.stats
                self.echo=EchoSource(rounds,transport)
            if local!=self.local:
                raise ValueError('Local address changed')
            replies=self.measured_echo()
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

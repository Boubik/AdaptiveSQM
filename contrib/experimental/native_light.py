"""Opt-in broker-only WAN observations. No worker descriptors, proposals or shaper writes."""
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
import re
import errno
from broker_policy import ProbeBufferFault, EvidenceFreshnessExpired
import time
import hashlib
from native_counter_source import RuleReader, _cli_rule_lines, parity, BatchReader, batch_source, ShaperGuard
import json
import subprocess

import adaptive_sqm as sqm
from native_counter_source import EchoCodec, AddressReader, cli_addresses, WanReader, ReferenceEndpoint, RouteReader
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


def transport_kind(exc):
    # EchoSource wraps socket errors. Only return bounded public categories.
    for _ in range(3):
        if isinstance(exc,ProbeBufferFault):
            return 'buffer'
        if isinstance(exc,TimeoutError):
            return 'timeout'
        if isinstance(exc,OSError):
            if exc.errno==errno.ENOBUFS:
                return 'buffer'
            if exc.errno in (errno.ENETDOWN,errno.ENETUNREACH,errno.EHOSTUNREACH,errno.EADDRNOTAVAIL):
                return 'network'
            if exc.errno in (errno.EAGAIN,errno.EWOULDBLOCK):
                return 'busy'
            if exc.errno==errno.EINTR:
                return 'interrupted'
            if exc.errno==errno.EBADF:
                return 'descriptor'
            if exc.errno in (errno.ECONNRESET,errno.ECONNREFUSED):
                return 'peer'
            if exc.errno in (errno.EACCES,errno.EPERM):
                return 'permission'
            if exc.errno==errno.EMSGSIZE:
                return 'size'
            if exc.errno in (errno.EMFILE,errno.ENFILE,errno.ENOMEM):
                return 'resources'
            if exc.errno in (errno.ENOTSOCK,errno.ENOTCONN):
                return 'endpoint'
            if exc.errno==errno.EIO:
                return 'io'
            return 'socket'
        if isinstance(exc,ValueError) and exc.args and type(exc.args[0]) is str and exc.args[0] in (
                'Echo round timing violation','Echo send deadline or clock violation',
                'Echo send completion deadline or clock violation','Echo clock regressed',
                'Echo receive clock regressed','Invalid echo receive deadline'):
            return 'timing'
        if exc.__cause__ is None:
            break
        exc=exc.__cause__
    return 'validation'


def permission_detail(exc):
    for _ in range(3):
        if isinstance(exc,OSError) and exc.errno in (errno.EACCES,errno.EPERM):
            sent=getattr(exc,'echo_sent',None)
            return dict(denial='eperm' if exc.errno==errno.EPERM else 'eacces',
                        progress=('unknown' if type(sent) is not int or not 0<=sent<=3
                                  else 'send' if sent<3 else 'after_send'))
        exc=getattr(exc,'__cause__',None)
    return {}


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
                              for part in (rule_source[0],batch_source(*rule_source[1:]))]
                        rules=RuleReader(libs[0])
                        rules.inventory=(BatchReader(libs[1]),None)
                        mode='load'
                    if mode=='load':
                        source=combined_source(source,route_source)
                    library=stack.enter_context(counter_library(source,digest(source),guard,continuous=True))
                    routes=RouteReader(library) if mode=='load' else None
                    addresses=AddressReader(library) if mode=='load' else None
                    codec=EchoCodec(library) if routes is not None else None
                    reader=WanReader(library)
                    reader.echo_codec=codec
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
        self.paired_credit=0
        self.long_window=False
        self.primed=False
        self.mixed_matches=0
        self.until=0.
        self.checked_at=None

    def observe(self,persistent,*,sustained=False,extended=False,continuous=False,force_reference=False):
        now=self.clock()
        # Extend only a primed full native pair during continuous load.
        # Keep the original timestamp and count cap across mode changes.
        age=now-self.checked_at if self.checked_at is not None else -1
        # Only consecutive mixed references earn extra time. Never
        # transfer the 30-read continuous budget to mixed observations.
        # Sparse mixed reads may earn time, never additional reads.
        bound=(10,15,20,25)[self.mixed_matches]
        if sustained and self.shaper is not None and self.primed:
            bound=20 if extended and self.reference is not None else 15
        # No retroactive extension. Retire a long budget on any downgrade,
        # even if a burst consumed 20 reads before ten seconds elapsed.
        eligible=sustained and bound==20 and continuous
        if self.long_window:
            if eligible:
                bound=30
            else:
                self.left=max(0,self.left-10-self.paired_credit)
                self.paired_credit=0
                self.long_window=False
        check=force_reference or not self.left or not 0<=age<bound
        if sqm.IFACE!=self.interface or sqm.BINDING is None:
            raise ValueError('IPFW scope changed')
        if check:
            if self.shaper is None:
                live,text=sqm.snapshot_with_rules(persistent_reader=persistent)
            else:
                live,text,reference=sqm._measurement_reference(persistent)
            shaping=sqm._shaping_lines(text)
            refs=_cli_rule_lines(shaping)
            if len(refs)!=2 or len(shaping)!=2:
                raise ValueError('Additional shaping rules')
        else:
            live,refs,_,text=self.anchor
        rows=self.reader.collect(live,self.interface)
        if len(rows)!=2:
            raise ValueError('Ambiguous native inventory')
        # On intermediate reads the native decoder still validates both
        # rules. Exact row equality below pins the full validated reference.
        if check:
            parity(rows,refs,refs,live)
        if self.anchor and (rows!=self.anchor[2] or refs!=self.anchor[1] or live[2]!=self.anchor[0][2]):
            raise ValueError('Rule epoch changed')
        if self.shaper is not None:
            self.shaper.check(live,check)
            if check:
                self.reference=reference
        if check:
            # Store only selected CLI lines. No unrelated firewall text.
            self.anchor=(live,refs,rows,'\n'.join(shaping))
            # After a second matching native + CLI reference allow burst
            # reads. The count cap is independent of the time limit.
            self.left=19 if self.shaper is not None and self.reference is not None and self.primed else 9
            self.long_window=eligible
            # A compulsory paired CLI entry has just independently checked
            # this sample. Allow up to 30 subsequent native observations
            # strictly inside the same 30s epoch. Never carry credit forward.
            self.paired_credit=int(eligible and force_reference is True)
            if eligible:
                self.left+=10+self.paired_credit
            if not sustained and self.primed and self.shaper is not None and self.reference is not None:
                self.mixed_matches=min(3,self.mixed_matches+1) if age>=0 else 0
            else:
                self.mixed_matches=0
            self.primed=True
            self.checked_at=now
            self.until=now+10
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
            if check and self.long_window:
                self.stats['long_rule_checks']=self.stats.get('long_rule_checks',0)+1
            if self.shaper is not None:
                self.stats['shaper_fast_reads']+=int(not check)
        return live


class Recovery:
    """One collector lifetime. Never revive retired endpoints or reload code."""
    def __init__(self,collector,factory,stats,clock=time.monotonic):
        self.collector,self.factory,self.stats,self.clock=collector,factory,stats,clock
        self.until=None
        self.delay=30
        self.echo_retried=False
        self.stable=None
        self.stage=None
        self.index=None
        self.stats.setdefault('retry_cause',0)
        self.stats.setdefault('cli_echo_rounds',0)
        self.stats.setdefault('retry_attempts',0)
        self.stats.setdefault('recoveries',0)
        self.stats.update(retry_seconds=0,shaper_cli=0,echo_cli=0)
        self.install(factory())
        collector.recovery=self

    def install(self,adapter):
        self.collector.native_light=adapter
        adapter.recovery=self

    def close(self):
        self.collector.recovery=None
        self.collector.native_light.close()

    def failed(self,adapter,stage,*,retry_kind=None,early=False):
        if self.index is None:
            self.index=adapter.counter.index or adapter.route_index
        causes=('wan','index','address','scope','route_lookup','route_identity','route_cli',
                'transition','bracket','shaper','native_epoch','native_read','cli_parity',
                'transport','quorum','echo','counter','combined')
        self.stats['retry_cause']=causes.index(stage)+1 if stage in causes else 0
        self.stage=stage
        self.stable=None
        # Only the first denied established probe after a stable period.
        # Repeated denials keep exponential backoff. Never replay a packet.
        delay=5 if early and self.delay==30 and stage=='transport' else self.delay
        self.until=self.clock()+delay
        self.stats.update(retry_seconds=delay,shaper_cli=int(stage=='shaper'),echo_cli=int(stage=='transport'))
        if retry_kind is None:
            adapter.log('scheduled',stage,seconds=delay)
        else:
            adapter.log('scheduled',stage,seconds=delay,transport_phase='open',transport_kind=retry_kind)
        self.delay=min(900,2*self.delay)

    def recovered(self,adapter):
        self.stats['recoveries']+=1
        self.stats.update(retry_seconds=0,shaper_cli=0,echo_cli=0)
        adapter.log('recovered',self.stage,rounds=adapter.rounds)
        self.until=self.stage=None
        self.stable=self.clock()

    def tick(self,rates,old,eligible):
        now=self.clock()
        if self.until is None:
            if self.stable is not None and now-self.stable>=300:
                self.delay=30
                self.stable=None
            return False
        self.stats['retry_seconds']=max(0,min(900,int(self.until-now+.999)))
        if not eligible or now<self.until:
            return False
        c=self.collector
        self.stats['retry_attempts']+=1
        if self.stage=='transport':
            # Next eligible native round opens fresh sockets after route parity.
            c.native_light.validate=True
            c.native_light.force_parity=True
            c.native_light.light_reference_at=None
            c.native_light.light_verified=0
            c.native_light.route_matches=0
            self.until=None
            return False
        if self.stage=='shaper':
            # Only re-enter with a new mandatory CLI reference. Defer
            # success until the full rule and topology comparison passes.
            a=c.native_light
            a.window=RuleWindow(a.reader.rules,a.interface,self.stats)
            self.until=None
            return False
        c.state(rates)
        candidate=self.factory()
        candidate.recovery=self
        try:
            values=candidate.read(old,verify=True)
            if values is not None and self.index is not None and candidate.counter.index!=self.index:
                candidate.disable('counter','index')
            if not candidate.closed:
                candidate.probe()
            # No trial RTT, counters or decision reaches the worker.
            c.reject_load(rates,values if values is not None and not candidate.closed else old)
            if not candidate.closed and candidate.rounds:
                self.install(candidate)
                self.recovered(candidate)
                candidate=None
        finally:
            if candidate is not None:
                candidate.close()
        return True


def _native_edge(collector,adapter,interface,hosts,index,rows,addresses,expected):
    start=adapter.cpu_start()
    try:
        if (adapter.closed or collector.native_light is not adapter or
                interface!=sqm.IFACE or hosts!=tuple(sqm.TARGETS) or
                adapter.address_reader.collect(interface)!=(index,rows)):
            raise sqm.WANInterrupted('WAN address or interface changed','route_changed')
        paths=adapter.routes.collect_set(hosts)
        if (type(paths) is not tuple or len(paths)!=3 or any(name!=interface or idx!=index for name,_,idx in paths)):
            raise ValueError('Probe route changed')
        routes=[(h,gateway) for h,(_,gateway,_) in zip(hosts,paths)]
        digest=hashlib.sha256(json.dumps([interface,addresses,routes]).encode()).hexdigest()
        if digest!=expected:
            raise sqm.WANInterrupted('Probe route fingerprint changed','route_changed')
    finally:
        adapter.account_cpu('route_cpu_us',start)


class CommitEdges:
    """One serialized broker commit. No scope at startup, stop or WAN recovery."""
    def __init__(self,reader,collector):
        self.reader=reader
        self.collector=collector
        self.adapter=collector.native_light
        self.stats=collector.operation_stats
        self.live=self.observation=None
        self.cancelled=False
        self.compact=getattr(collector,'compact_commit',False) is True
        self.prepared_anchor=None

        self.refresh=self.compact and getattr(collector,'refresh_commit',False) is True
        self.counted=False
        self.local=None
        self.first=True
        self.expected_rates=None
        self.paired_return=(self.refresh and getattr(collector,'paired_return',False) is True)
        self.returned=None

    def warm(self):
        a=self.adapter
        return (self.paired_return and not self.cancelled and
                self.collector.native_light is a and self.reader.route is sqm.route_identity and
                _proof_gate(a,False) is None and a.route_matches==4 and
                a.address_at is not None and 0<=a.counter.clock()-a.address_at<18 and
                a.address_count<55 and a.bounded_routes() is True)

    dispatching=False
    opening=None

    def paired_dispatch(self):
        return (self.dispatching and getattr(self.collector,'dispatch_pair',False) is True
                and self.warm() and self.local is None
                and self.reader.snapshot is getattr(self.reader,'commit_snapshot',None))

    def exit_snapshot(self):
        # Only the middle proof, between durable prepare and write_rate.
        # The authorization, writer (both sides), and final receipt retain
        # independent CLI listings. Reserve reads for dispatch and receipt.
        opening,self.opening=self.opening,None
        if (opening is not None and self.paired_dispatch() and
                self.adapter.window.left>=3 and self.observation is not None):
            fresh=self._compare(opening)
            if fresh is not None:
                return fresh
        return self.reader.snapshot()

    def returned_route(self,live,expected):
        if not self.warm():
            return False
        self.check_paths(expected)
        self.returned=live
        return True

    def check_paths(self,expected):
        a=self.adapter
        if a.route!=expected:
            raise sqm.WANInterrupted('Unexpected return path','route_changed')
        observation=a.address_observation(False)
        rows=cli_addresses(observation)
        addresses=re.findall(r'(?m)^\s*inet\s+([^\n]+)',observation)
        _native_edge(self.collector,a,a.interface,a.hosts,a.route_index,rows,addresses,expected)

    def scope(self):
        a=self.adapter
        return (a.route_reference,a.route_matches,a.route_index,a.route,a.address_anchor,
                a.path_key,a.interface,a.hosts,a.window,a.routes,a.address_reader)

    def gate(self):
        gate=_proof_gate(self.adapter,True)
        if self.local is None:
            return gate
        started,scope=self.local
        if (self.cancelled or self.collector.native_light is not self.adapter or
                gate not in ('renew','expired') or self.scope()!=scope):
            raise sqm.WANInterrupted('Commit scope changed','route_changed')
        if not 0<=self.adapter.counter.clock()-started<=2:
            raise EvidenceFreshnessExpired('Local route comparison expired')
        return None

    def begin(self):
        # The exit still obtains the complete independent CLI route triplet.
        # Only the entry may use a fresh native set and one CLI address read.
        self.live=self.observation=self.opening=None
        a=self.adapter
        if (self.cancelled or self.collector.native_light is not a or
                self.reader.route is not sqm.route_identity):
            return self.reader.route()
        # Do not impose the previous comparison deadline on a new
        # receipt. Start over with full CLI evidence after expiry.
        if self.local is not None and a.counter.clock()-self.local[0]>2:
            self.local=None
            self.refresh=False
        gate=self.gate()
        # A stale measurement can never authorize a native entry. Pair a
        # complete new CLI triplet with the native entry in this commit only.
        rebuild=self.refresh and gate in ('renew','expired')
        if rebuild:
            stamp=(a.counter.clock(),self.scope())
        elif gate not in ((None,'renew') if self.compact else (None,)):
            return self.reader.route()
        observation=a.address_observation(False) if self.warm() else sqm.wan_interface_observation()
        try:
            rows=cli_addresses(observation)
            if len(rows)!=1 or (a.route_index,rows)!=a.address_anchor[:2]:
                raise ValueError('Entry address changed')
            _native_edge(self.collector,a,a.interface,a.hosts,a.route_index,rows,
                         re.findall(r'(?m)^\s*inet\s+([^\n]+)',observation),a.route)
            if rebuild:
                if sqm.route_from_observation(observation)!=a.route:
                    raise ValueError('Entry CLI route changed')
                self.local=stamp
                self.gate()
        except EvidenceFreshnessExpired:
            raise
        except ERRORS as exc:
            a.disable('wan','route_lookup')
            raise sqm.WANInterrupted('Commit entry changed','route_changed') from exc
        self.observation=observation
        self.stats['entry_native']+=1
        return a.route

    def opening_snapshot(self):
        # The read following a previous, successful supplemental check
        # can use this path. Spend a separate kernel read and preserve a
        # read for the final supplemental comparison. The full CLI exit
        # snapshot, independent write brackets and receipt remain mandatory.
        anchor,self.prepared_anchor=self.prepared_anchor,None
        result,self.returned=self.returned,None
        if result is not None and self.warm() and self.observation is not None:
            checked=self._compare(result,returned=True)
            return self.reader.snapshot() if checked is None else checked
        # For the first opening only, spend a fourth read if available.
        # The window supplies expectations only. Read rules, queues, FQ,
        # rates and persistent binding again and retain the full CLI exit.
        if self.first and self.refresh and self.observation is not None:
            w=self.adapter.window
            if type(w) is RuleWindow and w.left>=4 and w.anchor is not None:
                # A verified write can precede the next rule reference.
                # Select full CLI evidence BEFORE reading the kernel if the
                # reference belongs to a different broker rate epoch. Never
                # catch or retry a mismatch from a native read.
                from broker_evidence import snapshot_fields
                if snapshot_fields(w.anchor[0])[1]==self.expected_rates:
                    anchor=w.anchor[0]
        self.first=False
        if (anchor is None or self.observation is None or self.cancelled or
                self.reader.snapshot is not getattr(self.reader,"commit_snapshot",None) or
                type(self.adapter.window) is not RuleWindow or self.adapter.window.left<2):
            return self.reader.snapshot()
        fresh=self._compare(anchor)
        if self.dispatching:
            self.opening=fresh
        return self.reader.snapshot() if fresh is None else fresh

    def finish(self,live):
        # Called only after both independent snapshots, quorum, exit routes,
        # source checks and evidence deadline. The comparison is single use.
        self.live=live
        self.observation=None

    def supplemental(self):
        live,self.live=self.live,None
        checked=self._compare(live)
        if checked is not None and self.compact and not self.cancelled:
            self.prepared_anchor=checked
        return checked

    def _compare(self,live,*,returned=False):
        a=self.adapter
        persistent=getattr(self.reader,'measurement_persistent',None)
        if (live is None or self.collector.native_light is not a or
                self.gate() is not None or not callable(persistent) or
                sqm.BINDING is None or type(a.window) is not RuleWindow):
            return None
        w=a.window
        if (not w.primed or w.left<=0 or w.checked_at is None or
                not 0<=w.clock()-w.checked_at<9.5 or w.reference is None or
                w.anchor is None or w.interface!=sqm.IFACE or
                type(w.reader) is not RuleReader or type(w.shaper) is not ShaperGuard or
                type(w.shaper.shaper) is not BatchReader or w.shaper.fq is not None or
                w.shaper.anchor is None):
            return None
        # The stored reference only establishes static binding. After a
        # write the rate pair must come from the writer's verified result
        # AND a new kernel read. Never rewrite the measurement anchor.
        prior=w.anchor[0]
        if (prior[0]!=live[0] or prior[2]!=live[2] or (not returned and prior!=live)):
            return None
        # Spend a read, never extend the measurement epoch. Neither cached
        # topology nor telemetry alone can pass this supplemental check.
        w.left-=1
        start=a.cpu_start()
        try:
            rows=w.reader.collect(live,w.interface)
            if len(rows)!=2 or rows!=w.anchor[2]:
                raise ValueError('Commit rule inventory changed')
            parity(rows,w.anchor[1],w.anchor[1],live)
            w.shaper.check(live,False)
            checked=sqm._revalidate_measurement(w.reference,persistent)
            if checked!=prior or self.collector.native_light is not a or a.window is not w:
                raise ValueError('Commit shaper or scope changed')
            # A natural deadline crossing cancels the undispatched intent
            # through the existing fresh receipt path. Never retry a write.
            gate=self.gate()
            age=w.clock()-w.checked_at
            if not age>=0 or gate not in (None,'renew','expired'):
                raise ValueError('Commit clock or adapter changed')
            if age>=10 or gate is not None:
                raise EvidenceFreshnessExpired('Commit comparison expired')
            self.stats['extra_native']+=1
            return live
        finally:
            a.account_cpu('shaper_cpu_us',start)


@contextmanager
def gain_checks(reader,collector):
    # Confirmation gets its own fresh evidence, never the write's scope.
    if (getattr(collector,'paired_commit',False) is not True or
            not CommitEdges(reader,collector).warm()):
        yield
        return
    with commit_checks(reader,collector):
        yield


@contextmanager
def commit_checks(reader,collector):
    strict=reader.verify_online
    if strict is not sqm.verify_online:
        raise ValueError('Unexpected broker verifier')
    if type(collector.native_light) is Light:
        collector.native_light.proof_stamp=None
    edges=None
    if getattr(collector,'paired_commit',False) is True:
        if getattr(reader,'commit_edges',None) is not None:
            raise ValueError('Nested commit')
        edges=CommitEdges(reader,collector)
        reader.commit_edges=edges
    try:
        reader.verify_online=lambda expected:verify_inner_quorum(collector,expected,edges)
        yield
    finally:
        reader.verify_online=strict
        if edges is not None:
            del reader.commit_edges


def verify_inner_quorum(collector,expected,edges=None):
    stats=getattr(collector,'operation_stats',None)
    if stats is not None:
        stats['proof_calls']+=1
    return _inner_quorum(collector,expected,stats,edges)


def _renewed(a):
    # A comparison inside this commit may qualify its next two checks
    # and final counter bracket only. Keep the sampling timeline intact.
    stamp=getattr(a,'proof_stamp',None)
    return (stamp is not None and 0<=a.counter.clock()-stamp[0]<=2 and
            stamp[1:]==(a.route_reference,a.route_matches,a.route_index,a.route,a.address_anchor))


def _proof_gate(a,renewable):
    if type(a) is not Light or a.closed:
        return 'inactive'
    if a.force_parity or (a.recovery is not None and a.recovery.stage is not None):
        return 'recovery'
    if (not a.sparse or not a.native_address or not a.load_enabled or
            a.window is None or a.window.shaper is None or
            type(a.address_reader) is not AddressReader or type(a.routes) is not RouteReader):
        return 'adapter'
    if a.path_key is None or a.address_anchor is None or a.route_index is None:
        return 'anchor'
    if a.route_reference is None or a.route_matches<2:
        return 'warming'
    age=a.counter.clock()-a.route_reference
    if not 0<=age:
        return 'clock'
    if a.route_matches>=3 and age<20:
        return None
    if renewable and age<30 and _renewed(a):
        return None
    if renewable and age<30:
        return 'renew'
    return 'warming' if a.route_matches<3 else 'expired'


def _inner_quorum(collector,expected,stats,edges):
    """Inside a fresh route bracket with independent reads and a CLI route exit.

    Never use a previous observation as evidence. Require a fresh CLI IPv4
    listing and two complete native path sets. A failed inner check cannot
    retry the same authorization on another source.
    """
    adapter=collector.native_light
    detail=stats is not None and 'proof_renewed' in stats
    local=edges is not None and edges.local is not None and not edges.cancelled
    gate=edges.gate() if local else _proof_gate(adapter,getattr(collector,'renew_proofs',False) is True)
    if gate not in (None,'renew'):
        if stats is not None:
            stats['proof_cli']+=1
            if detail:
                stats['cli_'+gate]+=1
        return sqm.verify_online(expected)

    interface,hosts,index=adapter.interface,adapter.hosts,adapter.route_index
    if (interface!=sqm.IFACE or hosts!=tuple(sqm.TARGETS) or expected!=adapter.route or
            len(hosts)!=3 or len(set(hosts))!=3):
        raise sqm.WANInterrupted('WAN scope changed','route_changed')
    try:
        # For a paired entry both native address reads below independently
        # recheck the exact IPv4 bytes, mask, peer and index around probes.
        observation=(edges.observation if edges is not None and edges.adapter is adapter
                     and edges.observation is not None and gate is None
                     else sqm.wan_interface_observation())
        rows=cli_addresses(observation)
        if len(rows)!=1 or (index,rows)!=adapter.address_anchor[:2]:
            raise sqm.WANInterrupted('WAN address changed','route_changed')
        addresses=re.findall(r'(?m)^\s*inet\s+([^\n]+)',observation)
        _native_edge(collector,adapter,interface,hosts,index,rows,addresses,expected)
        # One new CLI triplet plus the two independent native edges.
        # This is an extra comparison, never a longer validity window.
        if gate=='renew':
            reference=adapter.counter.clock()
            if sqm.route_from_observation(observation)!=expected:
                raise sqm.WANInterrupted('CLI parity changed','route_changed')
        # Release probe threads before spawning further CLI checks.
        with sqm.ThreadPoolExecutor(max_workers=3) as pool:
            replies=list(pool.map(sqm.ping,hosts))
        _native_edge(collector,adapter,interface,hosts,index,rows,addresses,expected)
    except ERRORS as exc:
        # The next independent observation must first rebuild parity.
        adapter.disable('wan','route_lookup')
        if isinstance(exc,sqm.WANInterrupted):
            raise
        raise sqm.WANInterrupted('Inner WAN verification failed',getattr(exc,'reason','route_check_failed')) from exc
    if sum(v is not None for v in replies)<2:
        raise sqm.WANInterrupted('Probe quorum missing during recovery','probe_quorum_lost')

    if local:
        edges.gate()
        if detail and not edges.counted:
            stats['proof_renewed']+=1
            edges.counted=True
    if gate=='renew':
        if (not 0<=adapter.counter.clock()-reference<=2 or
                adapter.address_anchor[:2]!=(index,rows) or adapter.route_index!=index or
                adapter.route!=expected or adapter.force_parity or
                (adapter.recovery is not None and adapter.recovery.stage is not None)):
            raise sqm.WANInterrupted('Parity renewal interrupted','route_changed')
        adapter.proof_stamp=(reference,adapter.route_reference,adapter.route_matches,
                             index,expected,adapter.address_anchor)
        if detail:
            stats['proof_renewed']+=1
    if stats is not None:
        stats['proof_verified']+=1


def prime_adapter(c):
    # This hook is installed on the continuous CLI counter broker only.
    a=c.native_light
    if (type(a) is Light and not a.closed and a.sparse and a.load_enabled and
            a.native_address and not a.force_parity and not a.validate and
            a.route_reference is not None and a.route_matches>=2 and
            a.window is not None and a.window.shaper is not None and a.window.anchor is not None and
            a.window.reference is not None and a.route==c.route and
            a.echo is not None and a.ip is not None and a.local==a.ip and
            a.recovery is not None and a.recovery.stage is None and
            c.periodic_cli is True and c.verified_counters is None and
            c.compact_poll and c.lean_idle and not c.native_tail):
        age=a.counter.clock()-a.route_reference
        if ((a.route_matches>=3 and 0<=age<18) or (0<=age<30 and _renewed(a))) and a.anchored_shaper():
            return a
        # A complete fresh CLI/native entry can rebuild an exhausted read
        # budget. Both the shaper reference and route must be renewed.
        if (getattr(c,'adaptive_prime',False) is True and c.compact_commit is True
                and a.route_matches>=3 and 0<=age<30 and a.address_anchor is not None
                and a.path_key is not None and type(a.window) is RuleWindow):
            if not a.load_route(True):
                raise ValueError('Post-commit WAN renewal failed')
            return a


class Light:
    """One route epoch. A replacement always starts with fresh anchors."""
    def __init__(self,reader,config,route,stats=None,*,log=None):
        self.recovery=None
        self.force_parity=False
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
        self.transition_reference=None
        self.transition_epoch=None
        self.address_at=None
        self.address_count=0
        self.path_key=None
        self.route_reference=None
        self.route_matches=0
        self.load_streak=0
        self.last_load_end=None
        self.parsed_address=None
        self.entry_count=0
        self.fuse_next=None
        rules=getattr(reader,'rules',None)
        self.window=RuleWindow(rules,self.interface,stats) if isinstance(rules,RuleReader) and self.native_address else None
        self.sparse=bool(self.window)
        self.reference_at=None
        self.since_reference=0
        if self.window and self.window.shaper is not None and stats is not None:
            stats.setdefault('shaper_fast_reads',0)
            stats.setdefault('long_rule_checks',0)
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
        self.light_verified=0
        self.stats=stats
        if self.load_enabled and stats is not None:
            stats.setdefault('load_rounds',0)
            stats.setdefault('route_sets',0)
            stats.setdefault('light_route_sets',0)
            stats.setdefault('light_cli_sets',0)
            if 'echo_sent' in stats:
                stats.setdefault('transition_rounds',0)
                if type(getattr(reader,'echo_codec',None)) is EchoCodec:
                    stats.setdefault('echo_c_rounds',0)
                    stats.setdefault('echo_io_rounds',0)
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
        if self.address_anchor is not None and (
                index!=self.address_anchor[0] or rows!=self.address_anchor[1]):
            raise ValueError('Native address drift')
        self.route_index=index
        reference=verify or self.address_anchor is None or self.address_at is None
        # A warm sparse adapter can share an early CLI address comparison.
        # Every route comparison still runs all three CLI route lookups.
        # Count both ends of a bracket, never advance time on reuse.
        now=self.counter.clock()
        warm=(self.sparse and self.route_matches==4 and not self.force_parity and
              self.address_at is not None and self.address_anchor is not None and
              (self.recovery is None or self.recovery.stage is None))
        if warm:
            age=now-self.address_at
            reference=not 0<=age<30 or self.address_count>=59
        elif (verify and self.sparse and self.route_matches in (2,3) and not self.force_parity and
              self.address_at is not None and self.address_anchor is not None and
              self.window is not None and self.window.primed is True and
              self.window.reference is not None and self.window.shaper is not None and
              (self.recovery is None or self.recovery.stage is None) and
              self.route_reference is not None and self.address_at<=self.route_reference<=now and
              0<=now-self.address_at<(20 if self.route_matches==3 else 13) and
              self.address_count<(29 if self.route_matches==3 else 12)):
            # An early third or fourth comparison may use the pinned spelling after
            # fresh binary equality. Do not refresh address age or count.
            reference=False
        self.address_count=min(60,self.address_count+1)
        if reference:
            observation=sqm.wan_interface_observation()
            if cli_addresses(observation)!=rows:
                raise ValueError('Address parity failed')
            self.address_anchor=(index,rows,observation)
            self.address_at=now
            self.address_count=0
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

    def route_due(self,*,sustained=False,prior=0,loading=False):
        now=self.counter.clock()
        streak=prior or self.load_streak
        limit=(20 if streak>=16 else 15) if sustained else 10
        # Only an exact, twice verified WAN can warm the mixed tier.
        # The deadline and count both refer to the last actual CLI set.
        # Keep the verified mixed tier through short load bursts.
        if ((not sustained or self.route_matches==4) and self.sparse and
                self.native_address and not self.force_parity):
            if self.route_matches==4:
                limit=30 if self.bounded_routes() is True else 27
            elif self.route_matches==3:
                limit=20
            elif self.route_matches==2:
                limit=15
        if sustained and streak>=60:
            limit=30
        if self.route_reference is None or self.entry_count>=limit-1:
            return True
        age=now-self.route_reference
        # At a lightly used load entry align the third verified route
        # epoch with the warm telemetry horizon. Keep the count cap,
        # full boundary checks and all three native lookups unchanged.
        if (loading and not sustained and limit==20 and 20<=age<21 and
                self.entry_count<10 and self.window is not None and
                self.window.primed is True and self.window.mixed_matches>=2 and
                self.window.left>=14 and self.window.shaper is not None and
                self.window.reference is not None and
                (self.recovery is None or self.recovery.stage is None)):
            return False
        return not 0<=age<limit

    def boundary_route(self,entry,*,prior=0):
        # Only non-forced, compact, read-only polls. Bound both elapsed
        # time and observation count between independent CLI comparisons.
        self.load_streak=0
        verify=entry and self.route_due(sustained=prior>=16,prior=prior)
        # Align near-expiry route parity with a compulsory long-window
        # entry. Only move a real comparison earlier, never renew by age.
        if (entry and not verify and prior>=60 and self.route_reference is not None
                and self.native_address and self.bounded_routes() is True and self.window.long_window
                and 28.75<=self.counter.clock()-self.route_reference<30):
            verify=True
        # Move the fourth CLI comparison forward to the mandatory full
        # entry. Only actual successful parity can qualify the new epoch.
        if (entry and not verify and prior>=16 and self.route_matches==3
                and self.native_address and self.sparse and not self.force_parity
                and self.window is not None and self.window.primed is True
                and self.window.reference is not None and self.window.shaper is not None
                and (self.recovery is None or self.recovery.stage is None)):
            verify=True
        if not self.load_route(verify):
            return False
        # Only after four matches, count entries since the independent
        # comparison. Keep cold and standard cadences unchanged.
        if entry and not (verify and self.route_matches==4 and self.bounded_routes() is True):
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
        stage="scope"
        try:
            if sqm.IFACE!=self.interface or tuple(sqm.TARGETS)!=self.hosts:
                raise ValueError('WAN scope changed')
            stage="address"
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
            stage="route_lookup"
            observed=self.routes.collect_set(self.hosts)
            if type(observed) is not tuple or len(observed)!=3:
                raise ValueError('Incomplete route set')
            stage="route_identity"
            # Real RouteReader reuses an immutable tuple only after a fresh
            # batch and interface resolution. Mock/custom readers must parse.
            previous=self.path_key
            # Repeated lookups on a stable WAN normally return the same
            # immutable route tuple. Skip building a new key on a hit.
            if (type(self.routes) is not RouteReader or previous is None or
                    previous[5] is not observed or previous[4]!=self.route_index or
                    previous[3]!=self.route or previous[2]!=addresses or
                    previous[1]!=self.hosts or previous[0]!=self.interface):
                paths=[]
                for host,(name,gateway,index) in zip(self.hosts,observed):
                    if name!=self.interface or (self.route_index is not None and index!=self.route_index):
                        raise ValueError('WAN path changed')
                    self.route_index=index
                    paths.append((host,gateway))
                fingerprint=hashlib.sha256(json.dumps([self.interface,addresses,paths]).encode()).hexdigest()
                if fingerprint!=self.route:
                    raise ValueError('Route parity failed')
                self.path_key=(self.interface,self.hosts,addresses,self.route,self.route_index,observed)
            if verify:
                stage="route_cli"
                if sqm.route_from_observation(observation)!=self.route:
                    raise ValueError('Route parity failed')
                # One physical CLI triplet must not earn two references.
                # Anchor telemetry to its earlier bracket, even if the
                # three subprocesses took measurable time.
                self.route_reference=self.counter.last_read_at if telemetry else self.counter.clock()
                self.route_matches=min(4,self.route_matches+1)
                self.entry_count=0
            stage='index'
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
            self.disable('wan',stage)
            return False

    def bounded_routes(self):
        return (self.sparse and self.route_matches==4 and self.window is not None and
                self.window.primed is True and self.window.shaper is not None and
                self.window.reference is not None and not self.force_parity and
                (self.recovery is None or self.recovery.stage is None))

    def verify_light_path(self):
        self.load_streak=0
        # Only telemetry from a bracketed counter read reaches this path.
        # Always query every destination. Only the CLI cross-check is spaced.
        now=self.counter.last_read_at
        if not self.counter.last_bracketed or now is None:
            self.disable('wan','bracket')
            return False
        # Space only redundant CLI comparisons after two verified sets.
        # Every target still gets a fresh native lookup, including exits.
        limit=4 if self.sparse and self.native_address and self.light_verified>=2 else 2
        # Leave room for the next bracket when mixing load and telemetry.
        # The elapsed time is always measured from real CLI evidence.
        warm=self.sparse and self.native_address and self.route_matches in (3,4)
        horizon=(21 if self.route_matches==4 else 22) if warm else 30
        bounded=warm and self.bounded_routes() is True
        if bounded:
            horizon=27
            # Align a quiet, half-consumed mixed window with its next
            # hard deadline. The next read already forces
            # route parity at 30 s. Avoid an early CLI set only on a
            # mature, lightly used path. Never slide the evidence time.
            if (self.light_verified>=2 and self.light_since_reference<4 and
                    self.window.mixed_matches==3 and self.entry_count<8 and 2<=self.window.left<=10 and
                    self.route_reference is not None and self.route_reference==self.light_reference_at and
                    0<=now-self.route_reference<30):
                horizon=30
        reference=(self.light_reference_at is None or self.light_since_reference>=limit or
                   not 0<=now-self.light_reference_at<horizon)
        # A newer independent load/transition CLI comparison can cover
        # one due light check. Keep its original time; no sliding expiry.
        shared=False
        if (reference and self.sparse and self.native_address and
                self.light_reference_at is not None and self.route_reference is not None and
                self.light_reference_at<self.route_reference<=now):
            share_budget=(20 if self.route_matches==4 else 15) if warm else 10
            if bounded and self.light_verified>=2:
                share_budget=25
                # A mature window can use the 27 s mixed horizon. Keep
                # the original timestamp and all native destination checks.
                if (self.window.mixed_matches==3 and self.window.left>=4 and
                        self.entry_count<12 and self.window.checked_at is not None and
                        self.window.checked_at<=self.route_reference):
                    share_budget=27
            shared=now-self.route_reference<share_budget and self.entry_count<share_budget-1
        if not self.load_route(reference and not shared,telemetry=True):
            return False
        # A completed indexed sandwich with verified WAN identity is
        # independent counter evidence even when traffic rose mid-poll.
        # Preserve its original monotonic start. The endpoint still limits
        # both direct read count and elapsed time across mode switches.
        if bounded and self.counter.last_parity_at is not None:
            self.reference_at=self.counter.last_parity_at
            self.since_reference=0
        if reference:
            self.light_verified=min(2,self.light_verified+1)
            self.light_reference_at=self.route_reference if shared else now
            if shared and self.stats is not None:
                self.stats['light_shared_sets']=self.stats.get('light_shared_sets',0)+1
            self.light_since_reference=0
        else:
            self.light_since_reference+=1
        return True

    def complete_transition_check(self):
        if not self.verify_light_path():
            return False
        self.validate=False
        return True

    def end_calibration_pair(self):
        # Keep pinned identity, never transfer calibration read budgets.
        w=self.window
        w.left=w.mixed_matches=0
        w.primed=False
        w.anchor=w.reference=w.checked_at=None
        w.until=0.
        self.route_matches=0
        self.route_reference=self.address_at=None

    def periodic_reference(self,minimum):
        values=self.read(minimum,verify=True)
        if values is None:
            return None
        if (not self.counter.last_bracketed or self.counter.index!=self.route_index or
                self.counter.last_parity_at is None):
            self.disable('wan','index')
            return None
        self.reference_at=self.counter.last_parity_at
        self.since_reference=0
        self.validate=False
        return values

    def begin_load(self,minimum,now):
        verify=(self.load_at is None or now-self.load_at>=10 or self.load_count>=10)
        # A recent CLI comparison of the same paths in another mode
        # can cover this entry. Counter cadence remains independent.
        shared=self.sparse and self.native_address
        if (not shared or self.force_parity or self.last_load_end is None or
                not 0<=now-self.last_load_end<=2.5):
            self.load_streak=0
        route_check=self.force_parity or (self.route_due(sustained=self.load_streak>=10,loading=True) if shared else verify)
        # On reference rounds CLI follows route verification and the
        # upper guard is a new read. Fast intermediate rounds use the
        # fused counter directly, with both route boundaries still required.
        if self.native_address and callable(getattr(type(self.reader),'collect_link',None)):
            self.fuse_next=route_check
        elif not self.load_route(route_check):
            return None
        try:
            start=time.monotonic_ns() if self.window else 0
            # Gradually reduce netstat calls only after consecutive, fused
            # load observations with a live route reference. Independent
            # ReferenceEndpoint limits and forced parity remain authoritative.
            # load_count restarts on short verification boundaries. Use
            # consecutive successful exits for the longest tier only.
            continuous=self.load_streak>=60
            # A primed path with four CLI matches may span one more
            # counter read. Never defer a forced or unshared reference.
            bounded=shared and self.bounded_routes() is True
            budget=5 if bounded else 4
            if shared and not route_check and self.route_reference is not None:
                age=now-self.route_reference
                # A warm fused WAN with repeated route matches can retain
                # nine-second spacing through a whole stable load burst.
                # Never override the endpoint's independent ten-second cap.
                warm=(self.route_matches==4 and self.load_streak>=20 and
                      self.fuse_next is False and self.window is not None and
                      self.window.primed is True and self.window.shaper is not None and
                      (self.recovery is None or self.recovery.stage is None))
                # Only a still-primed long rule window can align reference
                # spacing with the new paired cadence. Route renewal always
                # wins, and the counter endpoint enforces its own deadline.
                aligned=(warm and self.load_streak>=26 and self.window.long_window is True
                         and bounded)
                if warm and 0<=age<(30 if aligned else 27):
                    budget=9.5 if continuous and age<(27 if aligned else 14) and self.window.left>3 else 9
                    if aligned and self.window.left>0 and self.window.paired_credit==1:
                        # Keep the last half-second only near 1 Hz or in
                        # the final two seconds before route renewal.
                        # Never skip a due route or indexed comparison.
                        budget=10 if self.since_reference>=8 or age>=28 else 9.5
                elif continuous and 0<=age<15:
                    budget=9  # leave headroom before the endpoint deadline
                elif continuous and 0<=age<25:
                    budget=8
                elif (self.route_matches==4 and self.load_count>=2 and
                      self.load_streak>=3 and 0<=age<27 and bounded):
                    # Three completed exits and two load reads. Leave the final
                    # three seconds for a fresh independent reference.
                    # With a fused entry and two remaining rule reads
                    # the short burst can use the existing eight-second
                    # tier from the start. Never borrow a future exit.
                    paired_entry=self.fuse_next is False and self.window.left>=2
                    budget=8 if paired_entry or age>=18 else 7
                    # Keep two complete rule pairs and a second of counter headroom.
                    if paired_entry and self.window.left>=4 and age<18:
                        budget=9
                elif self.route_matches==4 and self.load_count>=2 and 0<=age<18:
                    budget=6
                # During the third verified route interval the six-second
                # tier may straddle a load_count reset. Require a live
                # fused entry and the normal independent endpoint checks.
                elif (self.route_matches==3 and self.load_streak>=16 and 0<=age<15 and
                      self.fuse_next is False and self.window is not None and
                      self.window.primed and self.window.shaper is not None and
                      self.window.reference is not None and self.window.left>=1 and
                      (self.recovery is None or self.recovery.stage is None)):
                    budget=6
                elif self.load_count>=3 and 0<=age<10:
                    budget=6
            reference=(not self.sparse or (verify and not shared) or self.since_reference>=budget-1 or
                       self.reference_at is None or not 0<=now-self.reference_at<budget)
            values=self.read(minimum,verify=reference)
            if values is not None and self.counter.last_bracketed:
                self.reference_at=now
                self.since_reference=0
            elif values is not None:
                self.since_reference+=1
            if self.window and self.stats is not None:
                self.stats['counter_wall_us']+=(time.monotonic_ns()-start)//1000
                self.stats['load_references']+=int(values is not None and self.counter.last_bracketed)
        finally:
            self.fuse_next=None
        if values is None:
            return None
        if self.counter.index!=self.route_index:
            self.disable('wan','index')
            return None
        if shared and not route_check:
            self.entry_count+=1
        if verify:
            self.load_at=now
            self.load_count=0
        self.validate=False
        return values

    def renewable_shaper(self):
        # Renew on a discarded mixed entry or a healthy exit after strict entry.
        # observe() takes a fresh CLI triplet on expiry or exhausted budget.
        w=self.window
        return (w is not None and w.shaper is not None and w.anchor is not None
                and w.reference is not None and w.primed and w.until-10<=w.clock())

    def fresh_transition_reference(self,end):
        w=self.window
        return (self.transition_reference is not None and not self.force_parity and
                self.sparse and w is not None and w.reference is not None and
                w.primed and w.left>=2 and w.checked_at==self.transition_reference and
                (self.recovery is None or self.recovery.stage is None) and
                w.checked_at<=end<=w.clock()<=w.checked_at+2.5)

    def burst_window(self,now):
        # Only a fully verified mixed window can share a second burst
        # beyond ten seconds. Never reset its time or read budget.
        w=self.window
        return (w is not None and w.mixed_matches==3 and self.native_address
                and self.bounded_routes() is True and not w.long_window
                and self.route_reference is not None and 0<=now-self.route_reference<30)

    def fresh_burst_route(self,now):
        return (self.window.left>=6 and self.entry_count<18 and
                self.route_reference is not None and
                self.window.checked_at<=self.route_reference<=now and
                now-self.route_reference<10)

    def late_burst(self,now):
        # Caller already checked burst_window. Past 15 seconds require
        # actual CLI route evidence no older than the topology and leave
        # five seconds to the hard 25s deadline by default. Allow
        # two extra seconds only with spare reads and a newer route.
        w=self.window
        return (w.left>=4 and w.checked_at<=self.route_reference<=now and
                self.entry_count<20 and 0<=now-w.checked_at<22 and
                (now-w.checked_at<20 or self.fresh_burst_route(now) is True))

    def mixed_transition_reference(self,end):
        # A second burst can occur inside a verified mixed window.
        # Require two mixed CLI matches, the same saved epoch and both
        # discarded native boundaries. Do not refresh any age or read limit.
        w=self.window
        return (w is not None and self.sparse and not self.force_parity and
                self.transition_reference is None and self.transition_epoch is not None and
                w.checked_at==self.transition_epoch and w.mixed_matches>=2 and
                w.primed and w.left>=2 and w.shaper is not None and
                w.reference is not None and w.anchor is not None and
                (self.recovery is None or self.recovery.stage is None) and
                w.checked_at<=end<=(now:=w.clock()) and
                (now-w.checked_at<=9.5 or
                 (self.burst_window(now) is True and
                  (now-w.checked_at<=14.5 or
                   (now-w.checked_at<=21.5 and self.late_burst(now) is True and
                    (now-w.checked_at<=19.5 or self.fresh_burst_route(now) is True))))))

    def anchored_shaper(self):
        # Only a complete, still current topology reference is eligible.
        w=self.window
        return (w is not None and w.shaper is not None and w.anchor is not None
                and w.left>0 and w.checked_at is not None and
                0<=(now:=w.clock())-w.checked_at<22 and
                (now-w.checked_at<10 or (self.burst_window(now) is True and
                 (now-w.checked_at<15 or self.late_burst(now) is True))))

    def measurement_snapshot(self,reader,rates=None,*,renew_streak=0,paired_exit=False):
        if not self.window:
            return reader.snapshot()
        start=time.monotonic_ns()
        cpu=self.cpu_start()
        try:
            if rates is not None and self.window.anchor is not None:
                if tuple(round(v*1000) for v in self.window.anchor[0][1])!=rates:
                    self.window.left=0
            # A scheduled full entry must always read the independent CLI
            # triplet. Pair it with a new native read to renew the window.
            # Do not restore the adapter streak until the poll succeeds.
            streak=renew_streak or self.load_streak
            # A scheduled CLI renewal can start the long tier earlier
            # after uninterrupted load. Never grant reads to an old epoch.
            # At 11 exits the fourth comparison must already have
            # succeeded. Only the scheduled pair may start this tier.
            continuous=streak>=60 or (streak>=11 and self.native_address and
                    (renew_streak or self.window.long_window) and self.bounded_routes() is True)
            extended=self.sparse and self.native_address and (streak>=16 or continuous)
            live=self.window.observe(reader.measurement_persistent,sustained=streak>=10,
                                     extended=extended,
                                     continuous=continuous,force_reference=bool(renew_streak) and not paired_exit)
            if self.recovery is not None and self.recovery.stage=='shaper':
                self.sparse=True
                self.recovery.recovered(self)
            return live
        except ERRORS+(AttributeError,KeyError,IndexError):
            if isinstance(self.recovery,Recovery) and self.recovery.stage=='transport':
                self.disable('wan','combined')
            elif isinstance(self.recovery,Recovery):
                self.window=None
                self.sparse=False
                self.stats['fallbacks']+=1
                self.log('fallback','shaper',rounds=self.rounds)
                self.recovery.failed(self,'shaper')
            else:
                self.disable('wan')
            return None
        finally:
            if self.stats is not None:
                self.account_cpu('shaper_cpu_us',cpu)
                self.stats['rule_wall_us']+=(time.monotonic_ns()-start)//1000

    def finish_load(self):
        if not self.load_route():
            return False
        self.last_load_end=self.counter.clock()
        self.load_streak=min(60,self.load_streak+1)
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
            self.release_echo()

    def release_echo(self):
        # Drop ownership first. Close every socket even if retirement fails.
        echo,self.echo=self.echo,None
        stack,self.stack=self.stack,ExitStack()
        try:
            if echo is not None:
                echo.retire()
        finally:
            stack.close()

    def disable(self,reason,stage=None):
        if not self.closed:
            self.close()
            if self.stats is not None:
                self.stats.update(state=reason,fallbacks=self.stats['fallbacks']+1)
            self.log('fallback',stage or reason,rounds=self.rounds)
            if self.recovery is not None:
                self.recovery.failed(self,stage or reason)

    def read(self,minimum,*,verify=False):
        if self.closed:
            return None
        try:
            # A tentative reference may have been diverted to strict CLI
            # by a traffic spike before probe() consumed validate. Pair
            # outstanding WAN validation with THIS endpoint, never reuse
            # the abandoned bracket or bypass verify_light_path().
            pending=self.load_enabled and self.validate
            # A quiet counter interval must not overrun the CLI route budget.
            # Bring parity forward, with the same fresh bracket as any other
            # light validation. Never reuse a previous counter endpoint.
            if (not verify and not pending and self.fuse_next is None and
                    self.route_reference is not None and self.bounded_routes() and
                    not 0<=self.counter.clock()-self.route_reference<30):
                verify=True
            values=self.counter.read(verify=verify or self.force_parity or pending)
            if self.force_parity:
                self.address_at=None
            self.force_parity=False
            if self.counter.last_bracketed:
                self.validate=True
                if self.stats is not None:
                    self.stats['checks']+=1
            # Require both directions. zip silently accepted short rows.
            down,up=values
            floor_down,floor_up=minimum
            if down<floor_down or up<floor_up:
                raise ValueError('Counter below verified endpoint')
            return values
        except ERRORS:
            stage=getattr(self.counter,'failure',None)
            self.disable('counter',stage if stage in ('native_epoch','native_read','cli_parity') else 'counter')
            return None

    def transport_failure(self,exc,phase):
        manager=self.recovery
        if manager is None or manager.collector.native_light is not self or self.closed:
            self.disable('echo')
            return
        kind=transport_kind(exc)
        if manager.stage is not None:
            # One transient reopen failure can stay in the same CLI echo
            # episode. Never retry a failed validation, loss of quorum or
            # partial probe here. Force new route parity again at expiry.
            if (manager.stage=='transport' and manager.until is None and
                    not manager.echo_retried and phase=='open' and self.echo is None and isinstance(exc,OSError) and
                    kind in ('busy','interrupted')):
                self.release_echo()
                manager.echo_retried=True
                manager.failed(self,'transport',retry_kind=kind)
                return
            self.disable('echo')
            return
        self.release_echo()
        manager.echo_retried=False
        self.stats['fallbacks']+=1
        detail=permission_detail(exc) if kind=='permission' else {}
        self.log('fallback','transport',rounds=self.rounds,transport_phase=phase,transport_kind=kind,**detail)
        if (kind=='permission' and phase=='probe' and self.rounds>0 and
                getattr(manager.collector,'adaptive_prime',False) is True):
            manager.failed(self,'transport',early=True)
        else:
            manager.failed(self,'transport')

    def transition_probe(self):
        # Quorum only. The caller still checks both route boundaries
        # and discards this entire interval, including RTT and gain history.
        if (self.closed or not self.load_enabled or self.validate or self.echo is None or
                self.local!=self.ip or sqm.IFACE!=self.interface or tuple(sqm.TARGETS)!=self.hosts):
            self.disable('wan','transition')
            return None
        try:
            replies=self.measured_echo()
        except ERRORS as exc:
            self.transport_failure(exc,'transition')
            return None
        if sum(v is not None for v in replies)<2:
            self.disable('quorum')
        elif self.stats is not None and 'transition_rounds' in self.stats:
            self.stats['transition_rounds']+=1
        return replies

    def probe(self):
        if self.closed:
            return None
        delegated=False
        opening=False
        try:
            if sqm.IFACE!=self.interface:
                self.disable('wan','scope')
                return None
            local=self.ip
            if local is None:
                self.disable('wan','address')
                return None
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
            delegated=(self.recovery is not None and self.recovery.stage=='transport'
                       and self.recovery.until is not None)
            if delegated:
                # The failed round was already dropped. Use one fresh CLI
                # round on subsequent cycles only, under the same brackets.
                replies=self.recovery.collector.probe_replies()
                if sum(v is not None for v in replies)<2:
                    self.disable('quorum')
                    return None
                self.stats['cli_echo_rounds']+=1
            elif self.echo is None:
                opening=True
                self.local=local
                transport=self.stack.enter_context(freebsd_echo_transport(local,self.targets))
                rounds=EchoRounds(local,self.targets)
                codec=getattr(self.reader,'echo_codec',None)
                if type(codec) is EchoCodec:
                    rounds.codec=codec
                if self.stats is not None and 'echo_sent' in self.stats:
                    rounds.accounting=self.stats
                self.echo=EchoSource(rounds,transport)
            if not delegated:
                if local!=self.local:
                    self.disable('wan','address')
                    return None
                opening=True
                replies=self.measured_echo()
            if sum(v is not None for v in replies)<2:
                self.disable('quorum')
                return None
            if not delegated and self.recovery is not None and self.recovery.stage=='transport':
                self.recovery.recovered(self)
            self.rounds+=1
            if self.stats is not None:
                self.stats.update(state='active',rounds=self.stats['rounds']+1)
            if self.rounds==1 or self.rounds%3500==0:
                self.log('active','telemetry',rounds=self.rounds,direct_reads=self.counter.direct_reads,
                       parity_checks=self.counter.parity_checks)
            return replies
        except ERRORS as exc:
            if delegated:
                raise
            if not opening:
                self.disable('wan','address')
                return None
            self.transport_failure(exc,'open' if self.echo is None else 'probe')
            return None

"""Trusted native counter adapter; no compilation, file loading or service entry point.

Only a caller-pinned, preloaded library is accepted. No fallback or write authority.
"""
import ctypes
import mmap
import threading
import socket
import ipaddress
import math
import time
import re
import subprocess
from broker_policy import CounterEpochFault


def integer(v,lo,hi):
    return type(v) is int and lo<=v<=hi


def pair(v):
    return (type(v) in (list,tuple) and len(v)==2 and
            integer(v[0],0,2**64-1) and integer(v[1],0,2**64-1))


def counter_shape(row):
    # Both direct reads and verification sandwiches use this fixed shape.
    return (type(row) is dict and len(row)==3 and 'schema' in row and
            'ifindex' in row and 'counters' in row)


def _counter_cells(interface):
    if type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
        raise ValueError('Invalid native interface')
    index,rx,tx=ctypes.c_uint32(),ctypes.c_uint64(),ctypes.c_uint64()
    args=(interface.encode('ascii'),ctypes.byref(index),ctypes.byref(rx),ctypes.byref(tx))
    return index,rx,tx,args


class CounterReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_counter_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Counter ABI mismatch')
        self.read=library.asqm_read_counters
        self.read.argtypes=[ctypes.c_char_p,ctypes.POINTER(ctypes.c_uint32),
                            ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_uint64)]
        self.read.restype=ctypes.c_int
        self._scratch=threading.local()

    def collect(self,interface):
        return self._collect(interface,self.read)

    def _collect(self,interface,read,*extra):
        # Retain one validated immutable name and output cells per thread.
        # A previous observation is never evidence for a new read.
        buf=getattr(self._scratch,'cells',None)
        if buf is None or buf[0] is not interface:
            index,rx,tx,args=_counter_cells(interface)
            buf=self._scratch.cells=(interface,index,rx,tx,args)
        _,index,rx,tx,args=buf
        index.value=rx.value=tx.value=0
        if read(*(args+extra))!=0 or index.value==0:
            raise ValueError('Native counter observation failed')
        return dict(schema=1,ifindex=index.value,counters=[rx.value,tx.value])


class WanReader(CounterReader):
    """Same-snapshot local address and counters. One broker, one caller."""
    def __init__(self,library):
        super().__init__(library)
        self.wan=library.asqm_read_wan
        self.wan.argtypes=self.read.argtypes+[ctypes.POINTER(ctypes.c_uint8)]
        self.wan.restype=ctypes.c_int
        self.link=library.asqm_read_link
        self.link.argtypes=self.wan.argtypes
        self.link.restype=ctypes.c_int
        self.local=None

    def collect_link(self,interface):
        self.local=None
        scratch=self._scratch
        # Cache only ABI arguments. Poison all outputs before every kernel call.
        cells=getattr(scratch,'link_cells',None)
        if cells is None or cells[0] is not interface:
            index,rx,tx,args=_counter_cells(interface)
            buf=(ctypes.c_uint8*WIDTH)()
            cells=scratch.link_cells=(interface,index,rx,tx,args+(buf,),memoryview(buf).cast('B'))
            scratch.last_link=None
        _,index,rx,tx,args,view=cells
        index.value=rx.value=tx.value=0
        view[:]=_LINK_POISON
        if self.link(*args)!=0 or not index.value:
            raise ValueError('Native counter observation failed')
        current=index.value
        row={'schema':1,'ifindex':current,'counters':[rx.value,tx.value]}
        last=scratch.last_link
        if last is not None and last[0][0]==current and last[0][1][0].startswith(view):
            self.local=last[1]
            return row,last[0]
        raw=bytes(view)
        link=(current,checked_rows((raw,)))
        self.local=raw[:4]
        scratch.last_link=(link,self.local)
        return row,link

    def collect(self,interface):
        self.local=None
        ip=(ctypes.c_uint8*4)()
        row=self._collect(interface,self.wan,ip)
        self.local=bytes(ip)
        return row


class PinnedCounter:
    """One trusted counter epoch, never silently substitute a different source.

    Caller independently pins WAN and shaper ownership. Explicit CLI
    brackets prove parity at selected boundaries; intermediate reads
    still reject index changes, resets and malformed native results.
    """
    def __init__(self,reader,interface,cli,*,parity_interval=None,max_parity_seconds=None,
                 clock=time.monotonic,expected_index=None,minimum_counters=None):
        if (type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface)
                or not callable(cli) or
                (parity_interval is not None and not integer(parity_interval,1,60)) or
                (max_parity_seconds is not None and (type(max_parity_seconds) not in (int,float) or
                    not 1<=max_parity_seconds<=60)) or not callable(clock) or
                ((expected_index is None)!=(minimum_counters is None)) or
                (expected_index is not None and (not integer(expected_index,1,2**32-1) or
                    type(minimum_counters) is not tuple or not pair(minimum_counters)))):
            raise ValueError('Invalid counter scope')
        self.reader,self.interface,self.cli=reader,interface,cli
        self.index=self.previous=None
        self.expected_index=expected_index
        self.minimum=minimum_counters
        self.closed=False
        self.native_reads=self.parity_checks=0
        self.failure=None
        self.parity_interval=parity_interval
        self.max_parity_seconds=max_parity_seconds
        self.clock=clock
        self.last_parity_at=self.last_read_at=None
        self.last_parity_read=None
        self.last_bracketed=False

    def read(self,*,verify=False):
        if self.closed or type(verify) is not bool:
            raise ValueError('Counter epoch closed or invalid policy')
        self.last_bracketed=False
        try:
            stage='native_epoch'
            started=self.clock() if self.max_parity_seconds is not None else None
            if self.max_parity_seconds is not None and (type(started) not in (int,float) or
                    not math.isfinite(started) or started<0 or
                    (self.last_read_at is not None and started<self.last_read_at)):
                raise ValueError('Native counter clock changed')
            verify=(verify or self.index is None or
                    (started is not None and (self.last_parity_at is None or
                        started-self.last_parity_at>=self.max_parity_seconds)) or
                    (self.parity_interval is not None and (self.last_parity_read is None or
                        self.native_reads-self.last_parity_read>=self.parity_interval)))
            stage='cli_before' if verify else 'native_read'
            first=self.cli() if verify else None
            if verify and (type(first) is not tuple or not pair(first) or
                    (self.minimum is not None and any(a<b for a,b in zip(first,self.minimum)))):
                raise ValueError('CLI counter epoch changed')
            stage='native_read'
            row=self.reader.collect(self.interface)
            stage='native_schema'
            if (not counter_shape(row) or
                    type(row['schema']) is not int or row['schema']!=1 or
                    not integer(row['ifindex'],1,2**32-1) or
                    type(row['counters']) is not list or not pair(row['counters'])):
                raise ValueError('Invalid native counters')
            current=tuple(row['counters'])
            if ((self.index is not None and row['ifindex']!=self.index) or
                    (self.expected_index is not None and row['ifindex']!=self.expected_index) or
                    self.minimum is not None and any(a<b for a,b in zip(current,self.minimum))):
                stage='native_epoch'
                raise ValueError('Native counter epoch changed')
            if verify:
                stage='cli_parity'
                if any(v<lo for lo,v in zip(first,current)):
                    raise ValueError('Native counters disagree with CLI bracket')
                stage='cli_after'
                last=self.cli()
                stage='cli_parity'
                if (type(first) is not tuple or type(last) is not tuple or
                        not pair(first) or not pair(last) or
                        not all(lo<=v<=hi for lo,v,hi in zip(first,current,last))):
                    raise ValueError('Native counters disagree with CLI bracket')
            if started is not None:
                stage='native_epoch'
                ended=self.clock()
                if (type(ended) not in (int,float) or not math.isfinite(ended) or ended<started or
                        ended-(started if verify else self.last_parity_at)>=self.max_parity_seconds):
                    raise ValueError('Native counter parity deadline exceeded')
                self.last_read_at=ended
                if verify:
                    self.last_parity_at=started
            if verify:
                self.parity_checks+=1
                # A successful forced bracket renews the count budget too.
                # Index is zero-based; never extend the independent time
                # deadline or the maximum gap between verified endpoints.
                self.last_parity_read=self.native_reads
            self.last_bracketed=verify
            self.index=row['ifindex']
            self.previous=current
            # A trailing independent CLI read is newer than the native read.
            # Preserve its high-water mark across subsequent native-only reads.
            self.minimum=last if verify else current
            self.native_reads+=1
            return current
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,AttributeError,
                OverflowError,RecursionError,subprocess.SubprocessError) as exc:
            self.retire()
            self.failure=stage
            raise CounterEpochFault(stage) from exc
        except BaseException:
            self.retire()
            raise

    def retire(self):
        self.closed=True
        self.last_bracketed=False
        # Retain bounded diagnostic counts only; a stale adapter must not
        # retain its loaded reader or CLI callback after epoch teardown.
        self.reader=self.cli=None

    def __call__(self):
        return self.read()



class ReferenceEndpoint(PinnedCounter):
    """Stopped trial only. Return the independent CLI endpoint on strict reads.

    Sandwich one indexed CLI read between two direct reads. Keep the
    trailing native high-water mark even though the endpoint is earlier.
    Native-only telemetry cannot be used to prime a full interval.
    """
    def __init__(self,reader,interface,cli,*,parity_interval=5,max_parity_seconds=10,
                 clock=time.monotonic,expected_index=None,minimum_counters=None):
        if (parity_interval is None or max_parity_seconds is None or
                not callable(getattr(cli,'check',None))):
            raise ValueError('Missing reference guard')
        super().__init__(reader,interface,cli,parity_interval=parity_interval,
            max_parity_seconds=max_parity_seconds,clock=clock,
            expected_index=expected_index,minimum_counters=minimum_counters)
        self.direct_reads=0

    def _direct(self,index,minimum):
        row=self.reader.collect(self.interface)
        if (not counter_shape(row) or
                type(row['schema']) is not int or row['schema']!=1 or
                not integer(row['ifindex'],1,2**32-1) or
                type(row['counters']) is not list or not pair(row['counters']) or
                (index is not None and row['ifindex']!=index)):
            raise ValueError('Invalid native counter identity')
        values=tuple(row['counters'])
        if minimum is not None and (values[0]<minimum[0] or values[1]<minimum[1]):
            raise ValueError('Counter regression')
        self.direct_reads+=1
        return row['ifindex'],values

    def _time(self,minimum):
        now=self.clock()
        if type(now) not in (int,float) or not math.isfinite(now) or now<minimum:
            raise ValueError('Counter clock changed')
        return now

    def read(self,*,verify=False):
        if self.closed or type(verify) is not bool:
            raise ValueError('Counter epoch closed or invalid policy')
        self.last_bracketed=False
        stage='native_epoch'
        try:
            start=self._time(self.last_read_at or 0)
            strict=(verify or self.index is None or
                    self.native_reads-self.last_parity_read>=self.parity_interval or
                    start-self.last_parity_at>=self.max_parity_seconds)
            stage='native_read'
            index,low=self._direct(self.index or self.expected_index,self.minimum)
            result=high=low
            if strict:
                stage='cli_parity'
                result=self.cli()
                self.cli.check(index)
                if (type(result) is not tuple or not pair(result) or
                        result[0]<low[0] or result[1]<low[1]):
                    raise ValueError('Invalid reference endpoint')
                stage='native_read'
                _,high=self._direct(index,result)
            stage='native_epoch'
            end=self._time(start)
            if end-(start if strict else self.last_parity_at)>=self.max_parity_seconds:
                raise ValueError('Counter parity deadline exceeded')
            if strict:
                self.parity_checks+=1
                self.last_parity_at=start
                self.last_parity_read=self.native_reads
            self.last_bracketed=strict
            self.index,self.minimum,self.previous=index,high,result
            self.last_read_at=end
            self.native_reads+=1
            return result
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,AttributeError,
                OverflowError,RecursionError,subprocess.SubprocessError) as exc:
            self.failure=stage
            self.retire()
            raise CounterEpochFault(stage) from exc
        except BaseException:
            self.retire()
            raise


# Reuse ctypes types only. Each concurrent call owns its descriptors and result.
_EchoFds=ctypes.c_int*3
_EchoResult=ctypes.c_int64*6


class EchoCodec:
    """One bounded foreign call per round on the pinned load library."""
    def __init__(self,library):
        self.encode=library.asqm_echo_triplet_v1
        self.encode.argtypes=[ctypes.c_char_p,ctypes.c_size_t,ctypes.c_uint16,
                              ctypes.c_void_p,ctypes.c_size_t]
        self.encode.restype=ctypes.c_int
        self._descriptor_vector=None
        self.run=library.asqm_echo_run_v1
        self.run.argtypes=[ctypes.POINTER(ctypes.c_int),ctypes.c_char_p,ctypes.c_char_p,
                           ctypes.c_uint16,ctypes.c_int64,ctypes.POINTER(ctypes.c_int64)]
        self.run.restype=ctypes.c_int
        # Reject a mismatched pinned build before opening probe sockets.
        from native_echo import checksum,echo_request
        seed=bytes(range(170))
        raw=self.triplet(seed,65535).raw
        for i in range(3):
            req=echo_request(1,65535,seed[2+i*56:58+i*56])
            reply=raw[192+i*64:256+i*64]
            if (raw[i*64:64+i*64]!=req or reply[:2]!=bytes(2) or
                    reply[4:]!=req[4:] or checksum(reply)!=0):
                raise ValueError('Native echo self-check failed')

    def exchange(self,fds,scope,seed,sequence,start,cursor):
        if (type(fds) is not tuple or len(fds)!=3 or
                not integer(fds[0],0,2147483647) or not integer(fds[1],0,2147483647) or
                not integer(fds[2],0,2147483647) or
                type(scope) is not bytes or len(scope)!=16 or
                type(seed) is not bytes or len(seed)!=170 or
                not integer(sequence,0,65535) or not integer(start,0,2**63-1) or
                not integer(cursor,0,2)):
            raise ValueError('Invalid native echo round')
        # The pinned ABI initializes sends, matches and all three RTT slots.
        out=_EchoResult()
        out[2]=cursor
        # Cache only the immutable input representation. The caller
        # obtains all three current filenos every round. A local tuple
        # pins this vector across concurrent calls and descriptor changes.
        cached=self._descriptor_vector
        if cached is None or cached[0]!=fds:
            cached=self._descriptor_vector=(fds,_EchoFds(*fds))
        code=self.run(cached[1],scope,seed,sequence,start,out)
        return code,out

    def triplet(self,seed,sequence):
        if type(seed) is not bytes or len(seed)!=170 or not integer(sequence,0,65535):
            raise ValueError('Invalid native echo parameters')
        output=ctypes.create_string_buffer(384)
        if self.encode(seed,170,sequence,output,384)!=0:
            raise ValueError('Native echo codec failed')
        return output


class RouteReader:
    def __init__(self,library,ifname=socket.if_indextoname):
        self.library=library
        self.ifname=ifname
        abi=library.asqm_route_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Route ABI mismatch')
        self.lookup=library.asqm_route_lookup
        self.lookup.argtypes=[ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(ctypes.c_uint32),
                             ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(ctypes.c_uint8)]
        self.lookup.restype=ctypes.c_int
        self._route_local=threading.local()
        self.batch=library.asqm_route_batch
        self.batch.argtypes=self.lookup.argtypes
        self.batch.restype=ctypes.c_int

    def collect(self,target):
        if type(target) is not str:
            raise ValueError('Invalid route target')
        address=ipaddress.IPv4Address(target)
        if str(address)!=target:
            raise ValueError('Invalid route target')
        buf=(ctypes.c_uint8*4).from_buffer_copy(address.packed)
        index=ctypes.c_uint32()
        has=ctypes.c_uint8()
        gw=(ctypes.c_uint8*4)()
        if self.lookup(buf,ctypes.byref(index),ctypes.byref(has),gw)!=0 or not index.value:
            raise ValueError('Native route lookup failed')
        if has.value not in (0,1) or (not has.value and any(gw)):
            raise ValueError('Invalid native gateway evidence')
        name=self.ifname(index.value)
        if type(name) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',name):
            raise ValueError('Invalid native interface name')
        return name,str(ipaddress.IPv4Address(bytes(gw))) if has.value else '',index.value

    def collect_set(self,targets):
        # ctypes releases the GIL. Each calling thread owns one bounded
        # input/output set and its last fully validated immutable rendering.
        state=self._route_local
        if targets is None or targets is not getattr(state,'targets',None):
            if (type(targets) is not tuple or len(targets)!=3 or
                    any(type(v) is not str for v in targets) or len(set(targets))!=3):
                raise ValueError('Invalid route set')
            addresses=tuple(ipaddress.IPv4Address(t) for t in targets)
            if tuple(map(str,addresses))!=targets:
                raise ValueError('Noncanonical route set')
            index=ctypes.c_uint32()
            output=(ctypes.c_uint8*15)()
            state.buffers=((ctypes.c_uint8*12).from_buffer_copy(b''.join(v.packed for v in addresses)),
                           index,ctypes.byref(index),(ctypes.c_uint8*3).from_buffer(output),
                           (ctypes.c_uint8*12).from_buffer(output,3),memoryview(output).cast('B'))
            state.previous=None
            state.targets=targets
        buf,index,pointer,flags,gateways,view=state.buffers
        index.value=0
        view[:]=b'\xff'*3+b'\x00'*12
        status=self.batch(buf,pointer,flags,gateways)
        ifindex=index.value
        if status!=0 or not ifindex:
            raise ValueError('Native route batch failed')
        name=self.ifname(ifindex)
        if type(name) is not str:
            raise ValueError('Invalid batch interface')
        previous=state.previous
        if (previous is not None and previous[0]==ifindex and
                previous[1]==name and previous[2]==view):
            return previous[3]
        if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',name):
            raise ValueError('Invalid batch interface')
        rows=[]
        for i,flag in enumerate(flags):
            raw=bytes(gateways[4*i:4*i+4])
            if flag not in (0,1) or (not flag and any(raw)):
                raise ValueError('Invalid batch gateway')
            rows.append((name,str(ipaddress.IPv4Address(raw)) if flag else '',ifindex))
        decoded=tuple(rows)
        state.previous=(ifindex,name,bytes(view),decoded)
        return decoded


CAPACITY=64
WIDTH=17


def ipv4(text):
    value=ipaddress.IPv4Address(text)
    if str(value)!=text:
        raise ValueError('Noncanonical IPv4 address')
    return value.packed


def cli_addresses(output):
    rows=[]
    # Deliberately refuse additional attributes (e.g. CARP vhid) rather
    # than silently lose semantics from the current route fingerprint.
    for line in re.findall(r'(?m)^\s*inet\s+([^\n]+)',output):
        match=re.fullmatch(r'([0-9.]+)(?:\s+-->\s+([0-9.]+))?\s+netmask\s+(0x[0-9a-fA-F]{1,8})(?:\s+broadcast\s+([0-9.]+))?',line.strip())
        if not match:
            raise ValueError('Unsupported CLI IPv4 address representation')
        addr,peer,mask,broadcast=match.groups()
        if peer and broadcast:
            raise ValueError('Ambiguous interface address')
        rows.append(ipv4(addr)+int(mask,16).to_bytes(4,'big')+
                    (ipv4(peer) if peer else bytes(4))+
                    (ipv4(broadcast) if broadcast else bytes(4))+
                    bytes([1 if peer else 2 if broadcast else 0]))
    return checked_rows(rows)


def checked_rows(rows):
    if not 1<=len(rows)<=CAPACITY or (len(rows)>1 and len(set(rows))!=len(rows)):
        raise ValueError('Missing or duplicate IPv4 addresses')
    for row in rows:
        if (len(row)!=WIDTH or row[16] not in (0,1,2) or
                (row[16]!=1 and any(row[8:12])) or
                (row[16]!=2 and any(row[12:16])) or
                (row[16]==2 and not any(row[12:16]))):
            raise ValueError('Invalid IPv4 address evidence')
    return tuple(rows) if len(rows)==1 else tuple(sorted(rows))


# Invalid discriminator in every unused row, even after a short native fill.
_LINK_POISON=b"\xff"*WIDTH
_ADDRESS_POISON=b'\xff'*(CAPACITY*WIDTH)


class AddressReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_address_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('Address ABI mismatch')
        self.read=library.asqm_read_addresses
        self.read.argtypes=[ctypes.c_char_p,ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint8),ctypes.c_uint32]
        self.read.restype=ctypes.c_int

        self._scratch=threading.local()

    def collect(self,interface):
        # ctypes releases the GIL. Each thread owns one bounded workspace.
        local=self._scratch
        if type(interface) is not str:
            raise ValueError('Invalid native interface')
        if interface!=getattr(local,'interface',None):
            if not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
                raise ValueError('Invalid native interface')
            buf=(ctypes.c_uint8*(CAPACITY*WIDTH))()
            index,count=ctypes.c_uint32(),ctypes.c_uint32()
            local.args=(interface.encode('ascii'),ctypes.byref(index),ctypes.byref(count),buf,CAPACITY)
            view=memoryview(buf).cast('B')
            local.work=index,count,view,view[:WIDTH]
            local.last=None
            local.interface=interface
        index,count,view,first=local.work
        index.value=count.value=0
        view[:]=_ADDRESS_POISON
        if (self.read(*local.args)!=0 or not index.value or not 1<=count.value<=CAPACITY):
            raise ValueError('Native IPv4 observation failed')
        if count.value==1:
            # Always query the kernel. Reuse only the immutable representation
            # of identical, previously validated bytes and interface index.
            last=local.last
            if last is not None and index.value==last[0] and last[1][0].startswith(first):
                return last
            local.last=index.value,checked_rows((bytes(first),))
            return local.last
        local.last=None
        data=bytes(view[:count.value*WIDTH])
        return index.value,checked_rows([data[i*WIDTH:(i+1)*WIDTH] for i in range(count.value)])


# IPFW static rule inventory, shared by stopped parity and the broker.
CAPACITY_RULES=4096
RULE_WIDTH=5


def cli_rules(text):
    return _cli_rule_lines(text.splitlines())


def _cli_rule_lines(lines):
    rows=[]
    for line in lines:
        # Both supported and forbidden shaping actions contain a
        # literal keyword. Preserve the same comment and grammar checks.
        if 'queue' not in line and 'pipe' not in line:
            continue
        body=line.split('//',1)[0].strip()
        if not body:
            continue
        match=re.match(r'^(\d{1,10})\s+(queue|pipe)\s+(\d{1,5})(?:\s|$)',body)
        if match:
            number,kind,target=match.groups()
            number,target=int(number),int(target)
            if not 0<=number<=65535 or not 1<=target<=65534:
                raise ValueError('Invalid CLI shaping reference')
            rows.append((number,1 if kind=='queue' else 2,target))
        elif re.search(r'\b(?:pipe|queue)\b',body):
            raise ValueError('Unsupported CLI shaping reference')
    return tuple(rows)


class ExpectedRule(ctypes.Structure):
    _fields_=[('number',ctypes.c_uint32),('queue',ctypes.c_uint32),('pipe',ctypes.c_uint32),
              ('name',ctypes.c_char*16),('comment',ctypes.c_char*84)]


def selected_rules(live,iface):
    if type(iface) is not str or not re.fullmatch('[A-Za-z0-9_]{1,15}',iface) or len(live[2])!=2:
        raise ValueError('Invalid selected interface')
    if (len(live[0])!=2 or any(type(v) is not int or not 1<=v<=65534 for v in live[0])
            or live[0][0]==live[0][1]):
        raise ValueError('Invalid pipe pair')
    pair=(ExpectedRule*2)()
    for i,direction in enumerate(('in','out')):
        sig=live[2][i]
        m=re.fullmatch(r'(\d+)\s+queue\s+(\d+)\s+ip from any to any '+direction+
            r' via '+re.escape(iface)+r'\s+//\s*([ -~]{1,83})',sig[2])
        if not m or not 1<=int(m[1])<65535 or not 1<=int(m[2])<65535 or int(m[2])!=int(sig[1]):
            raise ValueError('Unsupported selected rule form')
        pair[i]=ExpectedRule(int(m[1]),int(m[2]),live[0][i],iface.encode('ascii'),m[3].encode('ascii'))
    if pair[0].queue==pair[1].queue:
        raise ValueError('Duplicate selected queue')
    return pair


class RuleReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_rule_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=2:
            raise ValueError('Rule ABI mismatch')
        # Private demand-paged mapping. The decoder clears kernel output
        # on return. No live rule data or descriptor crosses observations.
        size=4*1024*1024
        self.scratch=(ctypes.c_ubyte*size).from_buffer(
            mmap.mmap(-1,size,flags=mmap.MAP_PRIVATE|mmap.MAP_ANON))
        self.read=library.asqm_read_rules
        self.read.argtypes=[ctypes.POINTER(ctypes.c_uint32),ctypes.c_uint32,
                            ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_ubyte),ctypes.c_size_t]
        self.read.restype=ctypes.c_int
        # Single caller. Only the validated prefix is copied into tuples.
        self.checked=None
        self.expected=None
        self.buffer=None
        self.decoded_pair=None
        self.pair_buffer=(ctypes.c_uint32*(2*RULE_WIDTH))()
        self.pair_view=memoryview(self.pair_buffer).cast('B')
        self.poison=b'\xff'*len(self.pair_view)
        self.pair_count=ctypes.c_uint32()

    def collect(self,live=None,iface=None):
        if live is None:
            count=ctypes.c_uint32()
            if self.buffer is None:
                self.buffer=(ctypes.c_uint32*(CAPACITY_RULES*RULE_WIDTH))()
            buf=self.buffer
            code=self.read(buf,CAPACITY_RULES,ctypes.byref(count),self.scratch,len(self.scratch))
        else:
            if self.checked is None:
                checked=self.library.asqm_read_selected_pair
                checked.argtypes=self.read.argtypes[:3]+[ctypes.POINTER(ExpectedRule)]+self.read.argtypes[3:]
                checked.restype=ctypes.c_int
                self.checked=checked
            # Reuse only the input template, never a kernel result. A new
            # immutable signature object always goes through full parsing.
            ids,_,sigs=live
            cached=self.expected
            if (cached is not None and ids is cached[0] and sigs is cached[1]
                    and type(iface) is str and iface==cached[2]):
                args=cached[3]
            else:
                pair=selected_rules(live,iface)
                cacheable=(type(ids) is tuple and type(sigs) is tuple and
                    all(type(s) is tuple and type(s[1]) is str and type(s[2]) is str for s in sigs))
                args=(self.pair_buffer,2,ctypes.byref(self.pair_count),pair,self.scratch,len(self.scratch))
                self.expected=(ids,sigs,iface,args) if cacheable else None
            buf=self.pair_buffer
            # Single caller. Every field has an invalid all-ones value.
            count=self.pair_count
            count.value=0
            self.pair_view[:]=self.poison
            code=self.checked(*args)
        if code!=0 or count.value>CAPACITY_RULES or (live is not None and count.value!=2):
            raise ValueError('Native rule inventory refused')
        if live is not None:
            # Always execute the complete kernel read and selected-rule checks.
            # Only reuse immutable Python tuples for identical validated bytes.
            if self.decoded_pair is not None and self.decoded_pair[0].startswith(self.pair_view):
                return self.decoded_pair[1]
        rows=tuple(tuple(buf[i*RULE_WIDTH:(i+1)*RULE_WIDTH]) for i in range(count.value))
        if any(not (0<=n<=65535 and 0<=s<32 and e in (0,1) and
                    k in (1,2) and 1<=t<=65534) for n,s,e,k,t in rows):
            raise ValueError('Invalid native rule reference')
        if live is not None:
            self.decoded_pair=(bytes(buf),rows)
        return rows


def parity(rows,first,last,live):
    active=tuple((n,k,t) for n,s,e,k,t in rows if e)
    if first!=last or not active or active!=first:
        raise ValueError('Native rule reference parity failed')
    for sid,signature in zip(live[0],live[2]):
        q=int(signature[1])
        expected=cli_rules(signature[2])
        if len(expected)!=1 or expected[0][1:]!=(1,q):
            raise ValueError('Invalid selected CLI rule')
        matches=tuple((n,k,t) for n,s,e,k,t in rows
                      if (k,t) in ((1,q),(2,sid)))
        if matches!=expected or not any(e and (n,k,t)==expected[0] for n,s,e,k,t in rows):
            raise ValueError('Selected shaping reference not exclusive')
    return rows


def selected_queues(live):
    ids,rates,signatures=live
    queues=tuple(int(v[1]) for v in signatures)
    if not valid_pair(ids) or not valid_pair(queues):
        raise ValueError('Invalid selected topology')
    return queues


def valid_pair(pair):
    return (type(pair) is tuple and len(pair)==2 and
            type(pair[0]) is int and type(pair[1]) is int and pair[0]!=pair[1] and
            1<=pair[0]<=65535 and 1<=pair[1]<=65535)


BOUNDS=((1,5000000),(1,100000000),(0,1),(1,9000),(1,20480),(1,65536))


def fq_checked(row):
    if len(row)!=6 or any(type(v) is not int or not lo<=v<=hi
                           for v,(lo,hi) in zip(row,BOUNDS)):
        raise ValueError('Invalid FQ-CoDel parameters')
    return tuple(row)


_FQ_TIME=re.compile(r'([0-9]{1,9})(?:\.([0-9]{1,6}))?(us|ms|fs)')
_FQ_SCALE={'us':1,'ms':1000,'fs':1000000}
_FQ_TEXT=re.compile(r'target (\S+) interval (\S+) quantum ([0-9]{1,5}) limit ([0-9]{1,5}) flows ([0-9]{1,5}) (ECN|NoECN)')


def micros(value):
    match=_FQ_TIME.fullmatch(value)
    if not match:
        raise ValueError('Unsupported FQ-CoDel time representation')
    # Target ipfw us_to_time() prints the literal suffix "fs" for seconds.
    scale=_FQ_SCALE[match[3]]
    whole=int(match[1])*scale
    fraction=match[2]
    if not fraction:
        return whole
    extra,rem=divmod(int(fraction)*scale,10**len(fraction))
    if rem:
        raise ValueError('Nonintegral FQ-CoDel time')
    return whole+extra


def fq_parameters(live):
    rows=[]
    for signature in live[2]:
        # snapshot_from_text captures the text after the FQ_CODEL prefix.
        if len(rows)==1 and signature[0]==live[2][0][0]:
            rows.append(rows[0])
            continue
        match=_FQ_TEXT.fullmatch(signature[0])
        if not match:
            raise ValueError('Unsupported FQ-CoDel CLI parameters')
        rows.append(fq_checked((micros(match[1]),micros(match[2]),int(match[6]=='ECN'),
                             int(match[3]),int(match[4]),int(match[5]))))
    if len(rows)!=2:
        raise ValueError('Missing selected FQ-CoDel parameters')
    return tuple(rows)


def _fq_pair(words):
    # Only for the two private uint64 ctypes buffers. Equality compares
    # every parameter including ECN. Share only immutable validated rows.
    left,right=words[:6],words[6:]
    first=fq_checked(left)
    return first,first if right==left else fq_checked(right)


_FQ_POISON=b'\xff'*(12*8)


class FqReader:
    def __init__(self,library):
        self.library=library
        abi=library.asqm_fq_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=1:
            raise ValueError('FQ-CoDel ABI mismatch')
        self.local=threading.local()
        self.read=library.asqm_read_fq
        self.read.argtypes=[ctypes.c_uint32,ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint64)]
        self.read.restype=ctypes.c_int

    def collect(self,ids):
        if not valid_pair(ids):
            raise ValueError('Invalid selected schedulers')
        # Reuse only private storage. Recheck IDs and query both schedulers
        # on every call, even when both sets of parameters are identical.
        local=self.local
        if not hasattr(local,'out'):
            local.out=(ctypes.c_uint64*12)()
            local.view=memoryview(local.out).cast("B")
            local.last=None
        out=local.out
        # A short successful ABI fill cannot inherit a prior parameter.
        local.view[:]=_FQ_POISON
        try:
            if self.read(ids[0],ids[1],out)!=0:
                raise ValueError('Native FQ-CoDel read refused')
            last=local.last
            if last is not None and last[0].startswith(local.view):
                return last[1]
            rows=_fq_pair(out)
            local.last=(bytes(local.view),rows)
            return rows
        except (ValueError,OSError):
            local.last=None
            raise


def queue_parameters(live):
    result=[]
    for sid,sig in zip(live[0],live[2]):
        match=re.fullmatch(r'q(\d+)\s+(\d+)\s+(sl\.|B|KB)\s+<dynamic> flows \((\d+) buckets\) sched (\d+) weight (-?\d+) lmax (-?\d+) pri (-?\d+) droptail',sig[3])
        if not match:
            raise ValueError('Unsupported queue representation')
        q,size,unit,buckets,s,weight,lmax,pri=match.groups()
        if int(q)!=int(sig[1]) or int(s)!=sid:
            raise ValueError('Queue signature changed')
        result.append((int(size)*(1024 if unit=='KB' else 1),int(unit!='sl.'),
                       int(buckets),int(weight),int(lmax),int(pri)))
    if len(result)!=2:
        raise ValueError('Missing queue parameters')
    return tuple(result)


def queue_checked(row):
    if (len(row)!=7 or any(type(v) is not int for v in row) or
            not 1<=row[0]<=2**31-1 or row[1] not in (0,1) or
            not 0<=row[2]<2**32 or any(not -1<=v<=2**31-1 for v in row[3:6]) or
            not 0<=row[6]<=14 or row[6]&~14 or bool(row[6]&8)!=bool(row[1])):
        raise ValueError('Invalid native queue parameters')
    return tuple(row)


def batch_source(topology,fq):
    return b'#define ASQM_BATCH 1\n'+fq+b'\n'+topology


# Invalid as either signed or unsigned in every output position.
_BATCH_POISON=b'\x80'*(28*8)


class ShaperReader:
    """One scheduler dump and one queue dump, with no partial publication."""
    batch=False
    def __init__(self,library):
        self.library=library
        abi=library.asqm_batch_abi if self.batch else library.asqm_shaper_abi
        abi.argtypes=[]
        abi.restype=ctypes.c_uint32
        if abi()!=(2 if self.batch else 1):
            raise ValueError('Combined shaper ABI mismatch')
        self.read=library.asqm_read_batch if self.batch else library.asqm_read_shaper
        self.read.argtypes=[ctypes.c_uint32]*4+[
            ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_int64)]
        if self.batch:
            self.local=threading.local()
            self.read.argtypes=self.read.argtypes+[ctypes.POINTER(ctypes.c_uint64),
                                                   ctypes.POINTER(ctypes.c_ubyte),ctypes.c_size_t]
        self.read.restype=ctypes.c_int

    def collect(self,ids,queues,*,_pair_only=False):
        # Only object identity can prove these exact immutable tuples
        # of built-in ints passed validation before. Equal floats, bools
        # and subclasses must still be rejected before any kernel call.
        call=getattr(self.local,'call',None) if self.batch else None
        same=call is not None and call[0] is ids and call[1] is queues
        if not same and (not valid_pair(ids) or not valid_pair(queues)):
            raise ValueError('Invalid selected shaper')
        if self.batch:
            if not same and (call is None or call[0]!=ids or call[1]!=queues):
                # ctypes releases the GIL during kernel reads. Never share scratch.
                scratch=getattr(self.local,'scratch',None)
                if scratch is None:
                    size=1<<20
                    # Anonymous zero pages, resident only as the kernel fills
                    # the dump. Keep the mapping alive through the ctypes view.
                    scratch=(ctypes.c_ubyte*size).from_buffer(
                        mmap.mmap(-1,size,flags=mmap.MAP_PRIVATE|mmap.MAP_ANON))
                    # Three disjoint native outputs. Include both live
                    # rates in the comparison without boxing them on hits.
                    block=(ctypes.c_uint64*28)()
                    self.local.outputs=((ctypes.c_uint64*2).from_buffer(block,26*8),
                                        (ctypes.c_int64*14).from_buffer(block),
                                        ((ctypes.c_uint64*12).from_buffer(block,14*8),scratch,len(scratch)),
                                        memoryview(block).cast("B"))
                    self.local.decoded=None
                    self.local.scratch=scratch
                rates,parameters,extra,block=self.local.outputs
                call=self.local.call=(ids,queues,(*ids,*queues,rates,parameters,*extra),self.local.outputs)
            rates,parameters,extra,block=call[3]
            # No native word may survive a partial fill, even on success.
            block[:]=_BATCH_POISON
            try:
                result=self.read(*call[2])
            except OSError:
                self.local.__dict__.clear()
                raise
            if result!=0:
                # Retire this thread's mapping and projections on failed I/O.
                self.local.__dict__.clear()
        else:
            rates=(ctypes.c_uint64*2)()
            parameters=(ctypes.c_int64*14)()
            result=self.read(*ids,*queues,rates,parameters)
        if result!=0:
            raise ValueError('Combined shaper observation refused')
        # Only a successful four-query batch can hit this cache. All
        # 28 words must match a previously validated immutable projection.
        if self.batch:
            previous=self.local.decoded
            if previous is not None and previous[0].startswith(block):
                pair=previous[3]
                if _pair_only:
                    return pair
                return dict(schema=1,ids=list(ids),bps=list(pair[0]),bandwidth_bits=32),pair[1],pair[2]
        down,up=rates[0],rates[1]
        if not 0<down<2**32 or not 0<up<2**32:
            raise ValueError('Combined shaper observation refused')
        if self.batch:
            # Compare disjoint fields after a fresh successful batch.
            # A rate change needs no new queue or FQ objects.
            if previous is not None and previous[0].startswith(block[:14*8]):
                queues=previous[1]
            else:
                left,right=parameters[:7],parameters[7:]
                first=queue_checked(left)
                queues=(first,first if left==right else queue_checked(right))
            if previous is not None and previous[0].startswith(block[14*8:26*8],14*8):
                fq=previous[2]
            else:
                fq=_fq_pair(extra[0])
            pair=((down,up),queues,fq)
            self.local.decoded=(bytes(block),queues,fq,pair)
            if _pair_only:
                return pair
            return dict(schema=1,ids=list(ids),bps=[down,up],bandwidth_bits=32),queues,fq
        result=(dict(schema=1,ids=list(ids),bps=list(rates),bandwidth_bits=32),
                (queue_checked(parameters[:7]),queue_checked(parameters[7:])))
        return result


class BatchReader(ShaperReader):
    batch=True


class ShaperGuard:
    """Compare complete selected native parameters to a verified CLI epoch."""
    def __init__(self,shaper,fq):
        self.shaper,self.fq=shaper,fq
        self.anchor=None
        self.selected_pair=None
        self.rate_key=None

    def check(self,live,reference):
        if type(self.shaper) is BatchReader and self.fq is None:
            # collect validates both pairs before entering C. Only the public
            # shadow interface needs a JSON-shaped copy of each result.
            signatures=live[2]
            # Intermediate reads carry the identical immutable CLI tuple.
            # Only reuse queue IDs derived from an accepted batch. A new
            # tuple must pass the full shape check before any kernel query.
            if self.selected_pair is not None and signatures is self.anchor[1]:
                selected=self.selected_pair
            else:
                if (type(signatures) is not tuple or len(signatures)!=2 or
                        any(type(sig) is not tuple or len(sig) not in (4,5) or
                            not all(type(v) is str for v in sig) for sig in signatures)):
                    raise ValueError('Invalid selected topology')
                selected=(int(signatures[0][1]),int(signatures[1][1]))
            observed,queues,fq=self.shaper.collect(live[0],selected,_pair_only=True)
        else:
            result=self.shaper.collect(live[0],selected_queues(live))
            if self.fq is None:
                rates,queues,fq=result
            else:
                rates,queues=result
                fq=self.fq.collect(live[0])
            observed=tuple(rates['bps'])
        # Only cache conversion of the exact immutable CLI rate tuple.
        # The new native bps pair must compare equal on every invocation.
        cached=self.rate_key
        cli_rates=live[1]
        if cached is not None and cached[0] is cli_rates:
            expected=cached[1]
        else:
            down,up=cli_rates
            expected=(round(down*1000000),round(up*1000000))
        if observed!=expected:
            raise ValueError('Native bandwidth differs from verified rate')
        # No tuple allocation for identical immutable projections.
        # The kernel calls and bandwidth comparison always precede this.
        anchor=self.anchor
        if (anchor is not None and not reference and type(self.shaper) is BatchReader
                and self.fq is None and live[0]==anchor[0] and live[2] is anchor[1]
                and queues is anchor[2] and fq is anchor[3]):
            return
        key=(live[0],live[2],queues,fq)
        if self.anchor is not None and key!=self.anchor:
            raise ValueError('Native scheduler or queue drift')
        if reference:
            # The batch anchor contains immutable tuples of exact strings
            # and checked integers. Identical CLI text has the same parse.
            # Both rates and all native fields were checked again above.
            batch=type(self.shaper) is BatchReader and self.fq is None
            if self.anchor is None or not batch:
                if fq!=fq_parameters(live) or tuple(v[:6] for v in queues)!=queue_parameters(live):
                    raise ValueError('Native shaper parity failed')
            self.anchor=key
            if batch:
                self.selected_pair=selected
                if type(cli_rates) is tuple and all(type(v) in (float,int) for v in cli_rates):
                    self.rate_key=(cli_rates,expected)
        elif self.anchor is None:
            raise ValueError('Missing shaper reference')

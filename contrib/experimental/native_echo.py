"""IPv4 ICMP backend for bounded trials and opt-in broker light telemetry.

No subprocesses, worker interfaces or packet injection beyond one fixed
echo request per configured target per explicitly requested round.
FreeBSD raw sockets remain privileged: never hand these to a worker.
"""
from contextlib import contextmanager, ExitStack
from ipaddress import IPv4Address
from broker_policy import ProbeEpochFault,ProbeBufferFault
import hmac
import errno
import math
import os
import platform
import secrets
import select
import socket
import subprocess
import struct
import time

PAYLOAD_BYTES=56
ECHO_BYTES=8+PAYLOAD_BYTES
DEADLINE=.85
MAX_READS=96


def address(value):
    if type(value) is not bytes or len(value)!=4 or value[0] in (0,127) or value[0]>=224:
        raise ValueError('Invalid IPv4 echo address')
    return value


def scope(local,targets):
    address(local)
    if (type(targets) is not tuple or len(targets)!=3 or
            any(address(v)==local for v in targets) or len(set(targets))!=3):
        raise ValueError('Invalid echo target scope')


def u16(value):
    return type(value) is int and 0<=value<=65535


_TRIPLET=struct.Struct('!64s64s64s64s64s64s')
_WORDS=struct.Struct('!16I')
_IPV4=struct.Struct('!2xH2xH4x4s4s')
_REPLY=struct.Struct('!HHHH56s')
_CHALLENGES=struct.Struct('!H56s56s56s')
_REQUEST=struct.Struct('!BBHHH56s')
_PAYLOAD_WORDS=struct.Struct('!14I')


def checksum(data):
    if len(data)%2:
        data+=b'\0'
    total=sum(_WORDS.unpack(data) if len(data)==64 else struct.unpack('!%dH'%(len(data)//2),data))
    return _fold(total)


def _fold(total):
    # Folding the high half of each 32-bit pair into the low half
    # after addition is equivalent to summing network-order 16-bit words.
    while total>>16:
        total=(total&65535)+(total>>16)
    return (~total)&65535


def echo_request(identifier,sequence,payload):
    if not u16(identifier) or not u16(sequence) or type(payload) is not bytes or len(payload)!=PAYLOAD_BYTES:
        raise ValueError('Invalid echo request')
    # Add the network-order type/code and identity words directly.
    # This avoids packing a second, temporary zero-checksum packet.
    value=_fold(0x0800+identifier+sequence+sum(_PAYLOAD_WORDS.unpack(payload)))
    return _REQUEST.pack(8,0,value,identifier,sequence,payload)


def echo_reply(packet,local,target,identifier,sequence,payload,expected=None):
    """Validate FreeBSD raw IPv4 datagram framing and exact echo identity."""
    if (type(packet) is not bytes or not 20+ECHO_BYTES<=len(packet)<=60+ECHO_BYTES or
            packet[0]>>4!=4 or packet[9]!=1):
        return False
    ihl=(packet[0]&15)*4
    length,fragment,source,destination=_IPV4.unpack_from(packet)
    if (not 20<=ihl<=60 or ihl+ECHO_BYTES!=len(packet) or length!=len(packet) or
            fragment&0xbfff or source!=target or destination!=local):
        return False
    if expected is not None:
        if hmac.compare_digest(packet[ihl:],expected):
            return True
        # A checksum of zero may also arrive as negative zero. Let the
        # independent full verifier decide only that exceptional case.
        if expected[2:4]!=b'\x00\x00' or packet[ihl+2:ihl+4]!=b'\xff\xff':
            return False
    kind,_,ident,seq,challenge=_REPLY.unpack_from(packet,ihl)
    if kind or ident!=identifier or seq!=sequence or not hmac.compare_digest(challenge,payload):
        return False
    return _fold(sum(_WORDS.unpack_from(packet,ihl)))==0


def tick(clock):
    value=clock()
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=2**53:
        raise ValueError('Invalid echo clock')
    return value


class EchoRounds:
    """Trusted synchronous round state; no result or nonce reused across calls."""
    def __init__(self,local,targets,*,clock=time.monotonic,random_bytes=None):
        scope(local,targets)
        self.local,self.targets=local,targets
        self.wire_scope=local+b''.join(targets)
        self.clock,self.random_bytes=clock,random_bytes
        self.sequence=0
        self.closed=False
        self.last_end=None
        self.accounting=None
        self.codec=None

    def _exchange(self,transport,entropy,start):
        transport.require_open()
        transport.pending.clear()
        # Fetch all descriptors anew. Never keep fd numbers across rounds.
        x,y,z=transport.sockets
        code,out=self.codec.exchange((x.fileno(),y.fileno(),z.fileno()),
                                     self.wire_scope,entropy,self.sequence,start,transport.next_read)
        sent,matched,cursor,a,b,c=out
        if (type(code) is not int or type(sent) is not int or type(matched) is not int or
                type(cursor) is not int or type(a) is not int or type(b) is not int or
                type(c) is not int or not (0<=matched<=sent<=3 and 0<=cursor<3)):
            raise ValueError('Invalid echo accounting')
        stats=self.accounting
        if stats is not None:
            stats['echo_sent']+=sent
            stats['echo_matched']+=matched
        if code==errno.ENOBUFS:
            raise ProbeBufferFault()
        if code:
            error=OSError(code,'Native echo exchange failed')
            # Only aggregate progress, never packet data or a target.
            error.echo_sent=sent
            raise error
        end=tick(self.clock)
        # A saturated receive budget can suppress all timings even when
        # partial matches were counted. Never publish a partial mismatch.
        valid=(a!=-1)+(b!=-1)+(c!=-1)
        if (end<self.last_start or sent!=3 or not -1<=a<850000000 or
                not -1<=b<850000000 or not -1<=c<850000000 or
                (valid and valid!=matched)):
            raise ValueError('Invalid native echo response')
        transport.next_read=cursor
        self.last_end=end
        if stats is not None:
            for key in ('echo_c_rounds','echo_io_rounds'):
                stats[key]=stats.get(key,0)+1
        return (None if a==-1 else a/1000000,
                None if b==-1 else b/1000000,
                None if c==-1 else c/1000000)

    def collect(self,transport):
        if self.closed:
            raise ValueError('Echo rounds invalidated')
        try:
            native=(type(transport) is ConnectedEchoTransport and self.codec is not None
                    and self.random_bytes is None and self.clock is time.monotonic)
            start_ns=time.monotonic_ns() if native else None
            start=start_ns/1e9 if native else tick(self.clock)
            if self.last_end is not None and (start<self.last_end or start-self.last_start<.5):
                raise ValueError('Echo round timing violation')
            self.last_start=start
            self.sequence=(self.sequence+1)&65535
            # One OS draw, disjoint identifier and three independent challenges.
            entropy=None
            if self.random_bytes is None:
                size=2+3*PAYLOAD_BYTES
                entropy=secrets.token_bytes(size)
                if type(entropy) is not bytes or len(entropy)!=size:
                    raise ValueError('Invalid echo randomness')
                if native:
                    return self._exchange(transport,entropy,start_ns)
                identifier,a,b,c=_CHALLENGES.unpack(entropy)
                payloads=(a,b,c)
            else:
                identifier_bytes=self.random_bytes(2)
                if type(identifier_bytes) is not bytes or len(identifier_bytes)!=2:
                    raise ValueError('Invalid echo randomness')
                identifier=int.from_bytes(identifier_bytes,'big')
                payloads=tuple(self.random_bytes(PAYLOAD_BYTES) for _ in range(3))
                a,b,c=payloads
            if a==b or a==c or b==c:
                raise ValueError('Duplicate echo challenges')
            expected=None
            if self.codec is not None and entropy is not None:
                expected=_TRIPLET.unpack(self.codec.triplet(entropy,self.sequence))
                requests=expected[:3]
            else:
                requests=(echo_request(identifier,self.sequence,a),
                          echo_request(identifier,self.sequence,b),
                          echo_request(identifier,self.sequence,c))
            sent=[]
            previous=start
            for i,request in enumerate(requests):
                at=tick(self.clock)
                if not previous<=at or at-start>=DEADLINE:
                    raise ValueError('Echo send deadline or clock violation')
                try:
                    transport.send(i,request)
                    if self.accounting is not None:
                        self.accounting['echo_sent']+=1
                except OSError as exc:
                    if exc.errno==errno.ENOBUFS:
                        raise ProbeBufferFault() from exc
                    raise
                after=tick(self.clock)
                if after<at or after-start>=DEADLINE:
                    raise ValueError('Echo send completion deadline or clock violation')
                sent.append(at)
                previous=after
            replies=[None,None,None]
            outstanding=3
            for _ in range(MAX_READS):
                now=tick(self.clock)
                if now<previous:
                    raise ValueError('Echo clock regressed')
                previous=now
                remaining=DEADLINE-(now-start)
                if remaining<=0 or not outstanding:
                    break
                try:
                    received=transport.receive(remaining)
                except OSError as exc:
                    if exc.errno==errno.ENOBUFS:
                        raise ProbeBufferFault() from exc
                    raise
                at=tick(self.clock)
                if at<now:
                    raise ValueError('Echo clock regressed')
                previous=at
                if received is None or at-start>=DEADLINE:
                    break
                if (type(received) is not tuple or len(received)!=2 or
                        type(received[0]) is not int or not 0<=received[0]<3):
                    raise ValueError('Invalid echo transport record')
                i,packet=received
                if replies[i] is None and echo_reply(packet,self.local,self.targets[i],
                        identifier,self.sequence,payloads[i],None if expected is None else expected[i+3]):
                    replies[i]=(at-sent[i])*1000
                    if self.accounting is not None:
                        self.accounting['echo_matched']+=1
                    outstanding-=1
            else:
                # A flooded socket must not provide partially credible quorum.
                if outstanding:
                    replies=[None,None,None]
            end=tick(self.clock)
            if end<previous:
                raise ValueError('Echo clock regressed')
            if self.accounting is not None and expected is not None:
                self.accounting['echo_c_rounds']=self.accounting.get('echo_c_rounds',0)+1
            self.last_end=end
            return tuple(replies)
        except BaseException:
            self.closed=True
            raise


class EchoSource:
    """Explicitly owned synchronous probe source for a single measurement epoch.

    The caller owns the transport lifetime and independent WAN guard.
    No socket is opened here, and no failed round falls back to CLI.
    Missing replies are normal observations; malformed results or transport
    faults permanently retire the source.
    """
    def __init__(self,rounds,transport):
        if not callable(getattr(rounds,'collect',None)):
            raise ValueError('Invalid native echo source')
        self.rounds,self.transport=rounds,transport
        self.closed=False
        self.completed=0
        self.failure=None

    def retire(self):
        self.closed=True
        self.rounds=self.transport=None

    def __call__(self):
        if self.closed:
            raise ValueError('Native echo source retired')
        stage='echo_transport'
        try:
            result=self.rounds.collect(self.transport)
            stage='echo_result'
            if (type(result) is not tuple or len(result)!=3 or
                    any(v is not None and (type(v) not in (int,float) or
                        not 0<=v<DEADLINE*1000) for v in result)):
                raise ValueError('Invalid native echo result')
            self.completed+=1
            return result
        except ProbeBufferFault:
            self.failure=stage
            self.retire()
            raise
        except (OSError,ValueError,RuntimeError,TypeError,OverflowError,AttributeError) as exc:
            self.failure=stage
            self.retire()
            raise ProbeEpochFault(stage) from exc
        except BaseException:
            self.retire()
            raise


class ConnectedEchoTransport:
    """Adapter for three private nonblocking, connected IPv4 ICMP sockets."""
    def __init__(self,sockets):
        if type(sockets) is not tuple or len(sockets)!=3 or len(set(sockets))!=3:
            raise ValueError('Invalid echo sockets')
        self.sockets=sockets
        self.next_read=0
        self.pending=[]
        self.closed=False

    def retire(self):
        # The context owns and closes the actual descriptors; stale
        # transport references must never invoke them again.
        self.closed=True
        self.sockets=()
        self.pending.clear()

    def require_open(self):
        if self.closed:
            raise ValueError('Echo transport retired')

    def send(self,index,data):
        self.require_open()
        if type(index) is not int or not 0<=index<3 or type(data) is not bytes or len(data)!=ECHO_BYTES:
            raise ValueError('Invalid echo transport request')
        self.pending.clear()
        if self.sockets[index].send(data)!=len(data):
            raise ValueError('Incomplete echo request')

    def receive(self,timeout):
        self.require_open()
        if type(timeout) not in (float,int) or not 0<timeout<=DEADLINE:
            raise ValueError('Invalid echo receive deadline')
        started=tick(time.monotonic)
        previous=started
        # A readiness notification can race with a nonblocking read. Do
        # not prematurely mark all targets absent on the first empty
        # notification. Recheck within the original deadline, with a
        # fixed retry budget even if a descriptor repeatedly reports ready.
        for _ in range(4):
            now=tick(time.monotonic)
            if now<previous:
                raise ValueError('Echo receive clock regressed')
            previous=now
            remaining=timeout-(now-started)
            if remaining<=0:
                return None
            # Reuse readiness only within this burst. Reads remain nonblocking.
            if not self.pending:
                ready,_,_=select.select(self.sockets,(),(),remaining)
                if not ready:
                    return None
                for offset in range(3):
                    i=(self.next_read+offset)%3
                    if self.sockets[i] in ready:
                        self.pending.append(i)
            while self.pending:
                i=self.pending.pop(0)
                sock=self.sockets[i]
                self.next_read=(i+1)%3
                try:
                    return i,sock.recv(256)
                except BlockingIOError:
                    continue
        return None


@contextmanager
def freebsd_echo_transport(local,targets):
    """Private descriptor creation by the broker or the stopped test harness.

    The caller owns route checks, descriptor lifetime and privileges.
    Only telemetry may use the bounded light route cadence. Connected raw sockets are not
    a security sandbox and must not be passed to the isolated controller.
    """
    scope(local,targets)
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Requires FreeBSD root')
    with ExitStack() as stack:
        sockets=[]
        for target in targets:
            sock=stack.enter_context(socket.socket(socket.AF_INET,socket.SOCK_RAW,socket.IPPROTO_ICMP))
            sock.set_inheritable(False)
            sock.bind((socket.inet_ntoa(local),0))
            sock.connect((socket.inet_ntoa(target),0))
            sock.setblocking(False)
            sockets.append(sock)
        transport=ConnectedEchoTransport(tuple(sockets))
        try:
            yield transport
        finally:
            transport.retire()


def finite_echo_factory(local_address,observe_local):
    """Explicit source-only factory, never called by the installed entry.

    Pin the selected local IPv4 address and configured target tuple. The
    broker owns independent route, shaper and lifecycle checks; this
    factory never changes routing, passes sockets to a worker or falls back.
    """
    address(local_address)
    if not callable(observe_local):
        raise ValueError('Invalid echo source observer')

    @contextmanager
    def open_epoch(interface,names,guard):
        if (type(interface) is not str or type(names) is not tuple or len(names)!=3
                or any(type(v) is not str for v in names) or not callable(guard)):
            raise ValueError('Invalid echo epoch scope')
        targets=tuple(IPv4Address(v).packed for v in names)
        scope(local_address,targets)
        def check():
            try:
                observed=observe_local(interface)
                if type(observed) is not bytes or observed!=local_address:
                    raise ValueError('Echo local address changed')
            except (OSError,ValueError,RuntimeError,TypeError,AttributeError,subprocess.SubprocessError) as exc:
                raise ProbeEpochFault('echo_scope') from exc
        guard()
        check()
        with ExitStack() as stack:
            try:
                transport=stack.enter_context(freebsd_echo_transport(local_address,targets))
                source=EchoSource(EchoRounds(local_address,targets),transport)
            except (OSError,ValueError,RuntimeError,TypeError,AttributeError) as exc:
                raise ProbeEpochFault('echo_setup') from exc
            def probe():
                if source.closed:
                    raise ValueError('Native echo source retired')
                try:
                    check()
                    result=source()
                    check()
                    return result
                except BaseException:
                    source.retire()
                    raise
            try:
                check()
                guard()
                yield probe
            finally:
                source.retire()
    return open_epoch

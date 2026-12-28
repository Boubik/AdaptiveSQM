"""Offline triplet and route rendering costs. No privileges or sockets."""
import ctypes
import subprocess
import tempfile
import json
from pathlib import Path
import statistics
import sys
import time
import timeit
import tracemalloc
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests'),str(ROOT/'contrib/experimental')]
from test_native_echo import LOCAL,TARGETS,echo,response
from native_counter_source import RouteReader, EchoCodec


class Loop:
    """Precompute replies independently from timed request construction."""
    def __init__(self):
        self.now=0
        self.payload=bytes(range(170))
        self.identifier=int.from_bytes(self.payload[:2],'big')
        self.rows=[]
        for seq in range(1,257):
            triplet=[]
            for i,target in enumerate(TARGETS):
                request=echo.echo_request(self.identifier,seq,self.payload[2+56*i:58+56*i])
                triplet.append((request,response(request,target)))
            self.rows.append(triplet)
        self.rounds=echo.EchoRounds(LOCAL,TARGETS,clock=lambda:self.now)

    def send(self,i,data):
        if self.rows[self.rounds.sequence-1][i][0]!=data:
            raise ValueError('Request changed')

    def receive(self,timeout):
        self.pending-=1
        self.now+=.002
        return self.pending,self.rows[self.rounds.sequence-1][self.pending][1]

    def run(self):
        if self.rounds.sequence==256:
            self.rounds.sequence=0
        self.now+=1
        self.pending=3
        replies=self.rounds.collect(self)
        if None in replies or self.pending:
            raise ValueError('Missing reply')


def measure(call):
    call()
    times=timeit.repeat(call,repeat=7,number=3000,timer=time.process_time)
    tracemalloc.start()
    try:
        for _ in range(1000):
            call()
        current,peak=tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return dict(median_us=round(statistics.median(times)*1e6/3000,3),
                traced_end_bytes=current,traced_peak_bytes=peak)


def fixture_codec(directory):
    lib=Path(directory)/'echo.so'
    subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
        '-D_POSIX_C_SOURCE=200809L',str(ROOT/'contrib/experimental/native_echo_api.c'),'-o',str(lib)],check=True,timeout=30)
    return EchoCodec(ctypes.CDLL(str(lib)))


def transport_cost(directory):
    # Exercise the real C loop with synthetic descriptors and kernel calls.
    lib=Path(directory)/'echo_io.so'
    subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
        '-D_POSIX_C_SOURCE=200809L',str(ROOT/'tests/fixtures/echo_io.c'),'-o',str(lib)],check=True,timeout=30)
    api=ctypes.CDLL(str(lib))
    codec=EchoCodec(api)
    class Descriptor:
        def __init__(self,index):
            self.index=index
        def fileno(self):
            return self.index
    transport=echo.ConnectedEchoTransport(tuple(Descriptor(i) for i in range(10,13)))
    rounds=echo.EchoRounds(LOCAL,TARGETS)
    rounds.codec=codec
    def run():
        api.fixture_reset(0)
        rounds.last_end=None
        if None in rounds.collect(transport):
            raise ValueError('Incomplete simulated exchange')
    with patch.object(echo.time,'monotonic_ns',lambda:0):
        return measure(run)


if __name__=='__main__':
    loop=Loop()
    def entropy(n):
        if n!=170:
            raise ValueError('Expected one triplet draw')
        return loop.payload
    with patch.object(echo.secrets,'token_bytes',entropy):
        triplet=measure(loop.run)
        with tempfile.TemporaryDirectory() as tmp:
            loop.rounds.codec=fixture_codec(tmp)
            native=measure(loop.run)
            exchange=transport_cost(tmp)
    library=Mock()
    library.asqm_route_abi.return_value=1
    def batch(buf,index,flags,gateways):
        index._obj.value=7
        flags[:]=b'\1'*3
        gateways[:]=b'\xc0\0\2\1'*3
        return 0
    library.asqm_route_batch=batch
    reader=RouteReader(library,lambda index:'pppoe0')
    targets=('1.1.1.1','8.8.8.8','9.9.9.9')
    def route():
        if reader.collect_set(targets)!=(('pppoe0','192.0.2.1',7),)*3:
            raise ValueError('Route fixture changed')
    print(json.dumps(dict(mode='offline',icmp=triplet,icmp_c=native,icmp_c_io_fixture=exchange,route=measure(route),
        scope='Synthetic round CPU and Python allocations. Excludes real entropy, sockets, kernel, NSS and RSS.')))

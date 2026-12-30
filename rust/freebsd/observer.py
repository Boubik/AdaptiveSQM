"""Private offline observer. Only synthetic CounterReader.collect() rows enter."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import selectors
import struct
import subprocess
import sys
import time

BINARY = Path(__file__).resolve().parent / 'target/release/asqm-observer'
REQUEST = struct.Struct('!4sQIQIQQII')
RESPONSE = struct.Struct('!4sQIIQQ')
HEADER = struct.Struct('!H')
U64 = (1 << 64) - 1
# Run in a separate interpreter before exec, avoiding threaded preexec_fn.
BOOT = """
import os, resource, sys
for kind, bound in [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0),
                    (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_CPU, 5),
                    (resource.RLIMIT_AS, 256*1024*1024)]:
    limit = min([bound]+[v for v in resource.getrlimit(kind)
                         if v != resource.RLIM_INFINITY])
    resource.setrlimit(kind, (limit, limit))
os.execve(sys.argv[1], [sys.argv[1], '--offline-fixtures'], {})
"""


def launch():
    if (0 in (*os.getresuid(), *os.getresgid(), *os.getgroups()) or
            len(set(os.getresuid())) != 1 or len(set(os.getresgid())) != 1):
        raise PermissionError('unprivileged development identity required')
    return subprocess.Popen(
        [sys.executable, '-I', '-S', '-c', BOOT, str(BINARY)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={}, cwd='/', close_fds=True, bufsize=0, start_new_session=True)


def uint(value, lo=0, hi=U64):
    return type(value) is int and lo <= value <= hi


def project(row, at_us, rates):
    if (type(row) is not dict or set(row) != {'schema', 'ifindex', 'counters'}
            or not uint(row['schema'], 1, 1) or not uint(row['ifindex'], 1, 2**32-1)
            or not uint(at_us) or type(row['counters']) is not list
            or len(row['counters']) != 2 or not all(uint(v) for v in row['counters'])
            or type(rates) not in (tuple, list) or len(rates) != 2
            or not all(uint(v, 1, 2000000) and (v < 1000000 or v % 1000 == 0)
                       for v in rates)):
        raise ValueError('invalid synthetic counter observation')
    return at_us, row['ifindex'], tuple(row['counters']), tuple(rates)


def exchange(proc, payload, deadline):
    """One absolute budget across write, length and response body."""
    if len(payload) != REQUEST.size:
        raise ValueError('invalid request length')
    with selectors.DefaultSelector() as selector:
        def ready():
            left = deadline - time.monotonic()
            if left <= 0 or not selector.select(left) or time.monotonic() >= deadline:
                raise TimeoutError('observation deadline')

        def read(n):
            data = bytearray()
            while len(data) < n:
                ready()
                part = os.read(proc.stdout.fileno(), n-len(data))
                if not part:
                    raise EOFError('observer disconnected')
                data.extend(part)
            return bytes(data)

        selector.register(proc.stdin, selectors.EVENT_WRITE)
        ready()
        packet = HEADER.pack(len(payload)) + payload
        if os.write(proc.stdin.fileno(), packet) != len(packet):
            raise OSError('incomplete observation request')
        selector.unregister(proc.stdin)
        selector.register(proc.stdout, selectors.EVENT_READ)
        if HEADER.unpack(read(2))[0] != RESPONSE.size:
            raise ValueError('invalid observation length')
        result = RESPONSE.unpack(read(RESPONSE.size))
        if selector.select(0):
            raise ValueError("unsolicited observation or closed pipe")
        if time.monotonic() >= deadline:
            raise TimeoutError('late observation')
        return result


class Observer:
    def __init__(self):
        self.session = secrets.randbelow(U64)+1
        self.seq = 0
        self.last = None
        self.proc = launch()
        try:
            for stream in (self.proc.stdin, self.proc.stdout):
                os.set_blocking(stream.fileno(), False)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.proc is None:
            return
        proc, self.proc = self.proc, None
        proc.stdin.close()
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)

    def observe(self, row, at_us, rates):
        if self.proc is None:
            raise ValueError('observer closed')
        try:
            current = project(row, at_us, rates)
            at, index, counters, pair = current
            seq = self.seq+1
            if seq > 3600:
                raise ValueError('session exhausted')
            span, delta = 0, (0, 0)
            if self.last is not None:
                old_at, old_index, old, old_pair = self.last
                span = at-old_at
                delta = tuple(v-before for v, before in zip(counters, old))
                if (index != old_index or pair != old_pair or not 500000 <= span <= 2500000
                        or any(d < 0 or 8*d > span*100000 for d in delta)):
                    raise ValueError('invalid observation interval')
            payload = REQUEST.pack(b'SQB1', self.session, seq, at, index, *counters, *pair)
            reply = exchange(self.proc, payload, time.monotonic()+1)
            if reply != (b'SQD1', self.session, seq, span, *delta):
                raise ValueError('inconsistent observation')
            self.seq, self.last = seq, current
            # Return only locally derived Mbit/s. No peer-controlled commands.
            return tuple(8*d/span for d in delta) if span else None
        except BaseException:
            self.close()
            raise


@contextmanager
def observer():
    child = Observer()
    try:
        yield child
    finally:
        child.close()

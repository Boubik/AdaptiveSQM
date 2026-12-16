"""Experimental private broker framing and transaction ordering.

No native backend is included. The caller must supply independently trusted
evidence, durable journal and verified writer operations. Never expose this
as a filesystem or network listener.
"""
import math
import socket
import struct
import time

from broker_policy import MAX_FRAME, Policy


def _deadline(timeout):
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 5:
        raise ValueError('Invalid IPC timeout')
    return time.monotonic() + timeout


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Broker frame deadline')
    return remaining


def _read_exact(sock, length, deadline):
    data = bytearray()
    while len(data) < length:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(length-len(data))
        if not chunk:
            raise EOFError('Incomplete broker frame')
        data.extend(chunk)
    return bytes(data)


def read_frame(sock, timeout=2, *, max_size=MAX_FRAME):
    """Absolute deadline across header and payload, even for trickle input."""
    if type(max_size) is not int or not 1<=max_size<=MAX_FRAME:
        raise ValueError('Invalid broker frame budget')
    deadline = _deadline(timeout)
    size, = struct.unpack('!H', _read_exact(sock, 2, deadline))
    if not 1 <= size <= max_size:
        raise ValueError('Invalid broker frame length')
    return _read_exact(sock, size, deadline)


def send_frame(sock, frame, timeout=2):
    if type(frame) is not bytes or not 1 <= len(frame) <= MAX_FRAME:
        raise ValueError('Invalid broker frame length')
    deadline = _deadline(timeout)
    sock.settimeout(_remaining(deadline))
    sock.sendall(struct.pack('!H', len(frame)) + frame)


def execute(policy, backend, frame, live_check=None):
    """Trusted transaction path, shared by IPC and the controller bridge."""
    try:
        policy.precheck(frame)
        if live_check is not None:
            live_check()
        evidence = backend.evidence()
        intent = policy.authorize(frame, evidence)
        if live_check is not None:
            live_check()
        backend.prepare(intent)
        # A slow durable prepare must not turn fresh authorization into a
        # stale write. This rechecks age, not the native state itself; the
        # real backend still needs its own writer lock and binding checks.
        if policy.closed or policy.pending != intent:
            raise ValueError('Broker authorization lost before write')
        policy.verify(evidence, intent.previous, policy.clock())
        if live_check is not None:
            live_check()
        if policy.closed or policy.pending != intent:
            raise ValueError('Broker authorization lost before dispatch')
        policy.verify(evidence, intent.previous, policy.clock())
        backend.write(intent)
        verified = backend.evidence()
        policy.commit(verified)
        backend.complete(intent)
        return intent
    except BaseException:
        policy.close()
        raise


class Session:
    """Single-owner experimental transaction coordinator.

    Backend methods are trusted local code, not RPC operations. There is no
    automatic recovery here: uncertainty retains the trusted journal and
    closes the session. A production backend must enforce locks, ownership
    and crash consistency independently, including when prepare fails.
    """
    def __init__(self, sock, policy, backend):
        if not isinstance(policy, Policy):
            raise ValueError('Missing broker policy')
        self.sock, self.policy, self.backend = sock, policy, backend

    def close(self):
        self.policy.close()
        self.sock.close()

    def step(self, timeout=2):
        if self.policy.closed:
            raise ValueError('Broker session closed')
        try:
            frame = read_frame(self.sock, timeout)
            # Parse/authenticate before privileged evidence collection to
            # avoid allowing malformed or replayed requests to trigger work.
            intent = execute(self.policy, self.backend, frame)
            send_frame(self.sock, b'{"schema":1,"status":"committed"}', timeout)
            return intent
        except BaseException:
            self.close()
            raise

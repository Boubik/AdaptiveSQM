"""Experimental private broker framing and transaction ordering.

No native backend is included. The caller must supply independently trusted
evidence, durable journal and verified writer operations. Never expose this
as a filesystem or network listener.
"""
import math
import socket
import struct
import time

from broker_policy import MAX_FRAME, Policy, EvidenceFreshnessExpired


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
    payload = _read_exact(sock, size, deadline)
    # A successful final recv can return after the deadline on a busy host.
    _remaining(deadline)
    return payload


def send_frame(sock, frame, timeout=2):
    if type(frame) is not bytes or not 1 <= len(frame) <= MAX_FRAME:
        raise ValueError('Invalid broker frame length')
    deadline = _deadline(timeout)
    sock.settimeout(_remaining(deadline))
    sock.sendall(struct.pack('!H', len(frame)) + frame)


class TransactionDeferred(ValueError):
    """Trusted native coordinator proved that no dispatch occurred."""


def execute(policy, backend, frame, live_check=None, *, recover_freshness=False):
    """Never replay a write. Only opt-in native recovery can reconcile expiry."""
    intent=None
    deferred=False
    stage="authorization"
    try:
        try:
            policy.precheck(frame)
            if live_check is not None:
                live_check()
            evidence = backend.evidence()
            intent = policy.authorize(frame, evidence,
                **({'defer_freshness':True} if recover_freshness else {}))
            if live_check is not None:
                live_check()
            stage="prepare"
            backend.prepare(intent)
            stage="pre_dispatch"
            if policy.closed or policy.pending != intent:
                raise ValueError('Broker authorization lost before write')
            policy.verify(evidence, intent.previous, policy.clock())
            if live_check is not None:
                live_check()
            backend.write(intent)
        except EvidenceFreshnessExpired:
            if not recover_freshness or backend.dispatch_attempted:
                raise
            # Backend alone can prove that the native dispatch was never
            # attempted and reconcile the exact prepared receipt.
            stage="cancel"
            backend.cancel_expired(intent)
            deferred=True
            raise TransactionDeferred('Transaction evidence expired before dispatch')
        stage="readback"
        if recover_freshness:
            # Write returned successfully. Retry only fresh read-only proof,
            # never native dispatch, controller IPC or journal mutation.
            for attempt in range(3):
                try:
                    verified=backend.evidence()
                    policy.commit(verified,defer_freshness=True)
                    break
                except EvidenceFreshnessExpired:
                    if attempt==2:
                        raise
            stage="settlement"
            backend.complete(intent,refresh_freshness=True)
        else:
            verified = backend.evidence()
            policy.commit(verified)
            stage="settlement"
            backend.complete(intent)
        return intent
    except TransactionDeferred:
        if not deferred:
            policy.close()
        raise
    except BaseException as exc:
        # Fixed stage only; no worker data or arbitrary exception message.
        if stage=='pre_dispatch' and recover_freshness and backend.dispatch_attempted:
            stage='dispatch'
        exc.transaction_stage=stage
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

"""Experimental single-write durable receipt, not a session rollback journal.

A trusted local caller supplies identity/route and fresh native evidence.
This module never invokes a command or changes the shaper. A pending receipt
blocks new transactions; classification never authorizes automatic replay.
"""
import fcntl
import json
import math
import os
import stat
import time

from broker_policy import DIRECTIONS, MAX_KBIT, Evidence, Intent, integer, token, unique

RECEIPT = 'broker-pending.json'
LOCK = 'broker-journal.lock'
LIMIT = 4096


def pair(value):
    return type(value) in (list, tuple) and len(value) == 2 and all(
        integer(v, 1, MAX_KBIT) for v in value)


def validate(row):
    if (not isinstance(row, dict) or set(row) != {
            'schema', 'session', 'sequence', 'identity', 'route',
            'direction', 'previous', 'desired', 'floors', 'caps'} or
            type(row['schema']) is not int or row['schema'] != 1 or
            not integer(row['sequence'], 1, 2**31-1) or
            not all(token(row[k]) for k in ('session', 'identity', 'route')) or
            row['direction'] not in DIRECTIONS or
            not all(pair(row[k]) for k in ('previous', 'desired', 'floors', 'caps'))):
        raise ValueError('Invalid broker receipt')
    i = DIRECTIONS.index(row['direction'])
    if (row['previous'][i] == row['desired'][i] or
            row['previous'][1-i] != row['desired'][1-i] or
            not all(lo <= old <= hi and lo <= new <= hi for old, new, lo, hi in
                    zip(row['previous'], row['desired'], row['floors'], row['caps']))):
        raise ValueError('Invalid broker receipt rates')
    return row


def receipt(policy, intent):
    if (policy.closed or not policy.active or not isinstance(intent, Intent) or
            policy.pending != intent or policy.rates != intent.previous):
        raise ValueError('No authorized pending intent')
    return validate(dict(schema=1, session=policy.session, sequence=policy.sequence,
                         identity=policy.identity, route=policy.route,
                         direction=intent.direction, previous=list(intent.previous),
                         desired=list(intent.desired), floors=list(policy.floors),
                         caps=list(policy.caps)))


def classify(row, evidence, now=None):
    """Only identify a known observed state; never clear or replay a write."""
    validate(row)
    now = time.monotonic() if now is None else now
    if (not isinstance(evidence, Evidence) or
            evidence.identity != row['identity'] or evidence.route != row['route'] or
            evidence.quorum is not True or not pair(evidence.rates) or
            type(evidence.measured_at) not in (int,float) or
            not math.isfinite(evidence.measured_at) or not 0 <= now-evidence.measured_at <= 2):
        return 'unverified'
    if tuple(evidence.rates) == tuple(row['previous']):
        return 'before'
    if tuple(evidence.rates) == tuple(row['desired']):
        return 'after'
    return 'external_or_partial'


class Journal:
    """Exclusive descriptor-relative receipt store in a private trusted directory.

    Caller must separately hold the real service writer lock. The directory
    must be established by trusted code, under a protected ancestor. Tests
    use disposable directories; no default installed path is provided.
    """
    def __init__(self, directory):
        self.directory = directory
        self.fd = None
        self.lock = None

    def __enter__(self):
        self.fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(self.fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError('Unsafe broker journal directory')
            self.lock = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW |
                                os.O_NONBLOCK, 0o600, dir_fd=self.fd)
            self._check(self.lock)
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    @staticmethod
    def _check(fd):
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or
                info.st_size > LIMIT):
            raise ValueError('Unsafe broker journal file')

    def load(self):
        try:
            fd = os.open(RECEIPT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=self.fd)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            self._check(stream.fileno())
            data = stream.read(LIMIT+1)
        if not 1 <= len(data) <= LIMIT:
            raise ValueError('Invalid broker journal size')
        return validate(json.loads(data.decode('ascii'), object_pairs_hook=unique))

    def prepare(self, policy, intent):
        row = receipt(policy, intent)
        data = json.dumps(row, sort_keys=True, separators=(',', ':')).encode('ascii')
        if len(data) > LIMIT:
            raise ValueError('Oversized broker receipt')
        # Never overwrite another receipt, including invalid/partial files.
        # A crash during creation leaves a blocker, not an authorized write.
        fd = os.open(RECEIPT, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW, 0o600, dir_fd=self.fd)
        with os.fdopen(fd, 'wb') as stream:
            self._check(stream.fileno())
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(self.fd)
        if self.load() != row:
            raise ValueError('Broker journal verification failed')
        return row

    def complete(self, expected, evidence, now=None):
        # Only the exact intended write, independently observed, can clear
        # the receipt in the live transaction. No worker-supplied evidence.
        if self.load() != validate(expected) or classify(expected, evidence, now) != 'after':
            raise ValueError('Broker receipt completion refused')
        os.unlink(RECEIPT, dir_fd=self.fd)
        os.fsync(self.fd)

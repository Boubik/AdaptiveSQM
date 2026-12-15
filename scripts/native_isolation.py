#!/usr/bin/env python3
"""Disposable native privilege-drop test; no service account or firewall changes."""
import argparse
import json
import math
import os
import pwd
import platform
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'contrib/experimental'))
import broker_ipc
import broker_journal
import broker_policy


# This code runs as the selected unprivileged account, not as root.
# Use isolated Python, no user imports, and a single inherited IPC descriptor.
CHILD = r'''
import json, os, resource, socket, struct, sys
uid, gid, fd, capsicum, sentinel_fd, sentinel_dev, sentinel_ino = map(int, sys.argv[1:])
def denied(call):
    try:
        call()
    except PermissionError:
        return True
    except OSError:
        return False
    return False
def open_file(path, flags):
    f = os.open(path, flags | os.O_NONBLOCK | os.O_NOFOLLOW)
    os.close(f)
report = {
    "uid_dropped": os.getresuid() == (uid, uid, uid),
    "gid_dropped": os.getresgid() == (gid, gid, gid),
    "no_extra_groups": set(os.getgroups()) <= {gid},
    "root_uid_denied": denied(lambda: os.setuid(0)),
    "root_gid_denied": denied(lambda: os.setgid(0)),
    "trusted_state_read_denied": denied(lambda: open_file("trusted", os.O_RDONLY)),
    "trusted_state_write_denied": denied(lambda: open_file("trusted", os.O_WRONLY)),
    "trusted_directory_write_denied": denied(lambda: os.mkdir("unexpected")),
}
# Permission observations only; do not read the config or connect to configd.
observations = {
    "config_xml_read_access": os.access("/conf/config.xml", os.R_OK),
    "configd_socket_write_access": os.access("/var/run/configd.socket", os.W_OK),
    "installed_code_write_access": os.access("/usr/local/opnsense/scripts/adaptive_sqm", os.W_OK),
}
try:
    sentinel = os.fstat(sentinel_fd)
except OSError:
    report["unpassed_descriptor_closed"] = True
else:
    report["unpassed_descriptor_closed"] = (sentinel.st_dev, sentinel.st_ino) != (sentinel_dev, sentinel_ino)
# Limit only this disposable non-root process, not the shared fixture
# account or the running service. Never raise an inherited lower limit.
def restrict(kind, ceiling):
    soft, hard = resource.getrlimit(kind)
    values = [ceiling] + [v for v in (soft, hard) if v != resource.RLIM_INFINITY]
    limit = min(values)
    resource.setrlimit(kind, (limit, limit))
    return resource.getrlimit(kind) == (limit, limit)

report["core_dumps_disabled"] = restrict(resource.RLIMIT_CORE, 0)
report["regular_file_growth_disabled"] = restrict(resource.RLIMIT_FSIZE, 0)
report["cpu_limit_set"] = restrict(resource.RLIMIT_CPU, 5)
report["address_space_limit_set"] = restrict(resource.RLIMIT_AS, 512*1024*1024)
report["descriptor_limit_set"] = restrict(resource.RLIMIT_NOFILE, 64)
try:
    resource.setrlimit(resource.RLIMIT_CORE, (1, 1))
except (OSError, ValueError):
    report["hard_limit_raise_denied"] = resource.getrlimit(resource.RLIMIT_CORE) == (0, 0)
else:
    report["hard_limit_raise_denied"] = False
s = socket.socket(fileno=fd)
s.settimeout(2)
if capsicum:
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    mode = ctypes.c_uint()
    # Preload the library and Python modules before entering capability mode.
    open_file("public", os.O_RDONLY)
    # Demonstrate access to a harmless world-accessible test socket before
    # entering the sandbox. Never connect to the actual configd socket.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as baseline:
        baseline.settimeout(1)
        baseline.connect("fixture.sock")
    candidate = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    candidate.settimeout(1)
    entered = libc.cap_enter() == 0
    report["capsicum_entered"] = entered and libc.cap_getmode(ctypes.byref(mode)) == 0 and mode.value == 1
    try:
        open_file("public", os.O_RDONLY)
    except OSError:
        report["capsicum_global_open_denied"] = entered
    else:
        report["capsicum_global_open_denied"] = False
    try:
        candidate.connect("fixture.sock")
    except OSError:
        report["capsicum_new_unix_connection_denied"] = entered
    else:
        report["capsicum_new_unix_connection_denied"] = False
    finally:
        candidate.close()
def exact(length):
    data = bytearray()
    while len(data) < length:
        chunk = s.recv(length - len(data))
        if not chunk:
            raise EOFError("fixture disconnected")
        data.extend(chunk)
    return bytes(data)
report["private_ipc"] = exact(8) == b"probe-v1"
# Exercise actual broker framing and policy on synthetic data only.
request = json.dumps(dict(schema=1, session="a"*64, sequence=1,
                          operation="set_rate", direction="down", rate_kbit=195000),
                     separators=(",", ":")).encode("ascii")
s.sendall(struct.pack("!H", len(request)) + request)
size, = struct.unpack("!H", exact(2))
report["broker_ipc_roundtrip"] = (1 <= size <= 512 and
    json.loads(exact(size)) == {"schema": 1, "status": "committed"})
s.sendall(json.dumps({"checks": report, "observations": observations}, separators=(",", ":")).encode("ascii"))
s.close()
'''

EXPECTED = {
    "uid_dropped", "gid_dropped", "no_extra_groups", "root_uid_denied",
    "root_gid_denied", "trusted_state_read_denied", "trusted_state_write_denied",
    "trusted_directory_write_denied", "private_ipc", "unpassed_descriptor_closed", "broker_ipc_roundtrip",
    "core_dumps_disabled", "regular_file_growth_disabled", "cpu_limit_set",
    "address_space_limit_set", "descriptor_limit_set", "hard_limit_raise_denied",
}


def probe(uid, gid, capsicum=False):
    if os.geteuid() != 0 or type(uid) is not int or type(gid) is not int or uid <= 0 or gid <= 0:
        raise ValueError("Root and a non-root fixture identity required")
    # The directory is root-owned and cannot be changed by the child.
    # Nothing in the real AdaptiveSQM state directory is opened or modified.
    with tempfile.TemporaryDirectory(prefix="adaptivesqm-isolation-") as tmp:
        root = Path(tmp)
        root.chmod(0o755)
        path = root / "trusted"
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        public = root / "public"
        fd = os.open(public, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.close(fd)
        public.chmod(0o644)
        (root / "journal").mkdir(mode=0o700)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        with listener:
            listener.bind(str(root / "fixture.sock"))
            (root / "fixture.sock").chmod(0o666)
            listener.listen(4)
            return run_fixture(root, path, uid, gid, capsicum, listener)


def run_fixture(root, path, uid, gid, capsicum, listener):
    # Deliberately inheritable sentinel, excluded from pass_fds. No
    # real confidential file descriptor is opened for this fixture.
    sentinel = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.set_inheritable(sentinel, True)
        info = os.fstat(sentinel)
        return exchange(root, path, uid, gid, capsicum, listener, sentinel, info)
    finally:
        os.close(sentinel)


class FixtureBackend:
    """Synthetic rates and disposable durable receipt; never calls native code."""
    def __init__(self, directory):
        self.rates = (200000, 40000)
        self.pending = None
        self.completed = False
        self.directory = directory
        self.policy = None
        self.receipt = None
        self.reopened = False

    def evidence(self):
        return broker_policy.Evidence("b"*64, "c"*64, self.rates, time.monotonic(), True)

    def prepare(self, intent):
        if self.pending is not None or intent.previous != self.rates:
            raise ValueError("Invalid fixture intent")
        with broker_journal.Journal(self.directory) as journal:
            self.receipt = journal.prepare(self.policy, intent)
        self.pending = intent

    def write(self, intent):
        with broker_journal.Journal(self.directory) as journal:
            if self.pending != intent or journal.load() != self.receipt:
                raise ValueError("Fixture journal missing")
            self.reopened = True
        self.rates = intent.desired

    def complete(self, intent):
        if self.pending != intent or self.rates != intent.desired:
            raise ValueError("Fixture verification missing")
        with broker_journal.Journal(self.directory) as journal:
            journal.complete(self.receipt, self.evidence())
            if journal.load() is not None:
                raise ValueError("Fixture receipt retained")
        self.pending = None
        self.completed = True


def read_fixture_report(sock, *, clock=time.monotonic, timeout=3.):
    """Bound complete untrusted report, including EOF, to a single deadline."""
    deadline=clock()+timeout
    data=bytearray()
    while True:
        remaining=deadline-clock()
        if remaining<=0:
            raise TimeoutError("Fixture report deadline")
        sock.settimeout(remaining)
        chunk=sock.recv(2049-len(data))
        if not chunk:
            break
        data.extend(chunk)
        if len(data)>2048:
            raise ValueError("Oversized fixture response")
    # This fixture intentionally imports only the independent broker
    # modules. Direct script execution does not put the repository root
    # (and thus sqm_controller) on sys.path.
    def reject_constant(_value):
        raise ValueError('Nonfinite fixture constant')
    def finite_float(value):
        parsed=float(value)
        if not math.isfinite(parsed):
            raise ValueError('Nonfinite fixture number')
        return parsed
    return json.loads(data.decode('ascii'),object_pairs_hook=broker_policy.unique,
                      parse_constant=reject_constant,parse_float=finite_float)


def exchange(root, path, uid, gid, capsicum, listener, sentinel, info):
    parent, child = socket.socketpair()
    with parent, child:
        parent.settimeout(3)
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", CHILD, str(uid), str(gid), str(child.fileno()), str(int(capsicum)),
             str(sentinel), str(info.st_dev), str(info.st_ino)],
            cwd=str(root), env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            user=uid, group=gid, extra_groups=[], umask=0o077,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, pass_fds=(child.fileno(),))
        child.close()
        try:
            parent.sendall(b"probe-v1")
            backend = FixtureBackend(root / "journal")
            policy = broker_policy.Policy("a"*64, "b"*64, "c"*64,
                backend.rates, (40000, 8000), (300000, 60000), active=True)
            backend.policy = policy
            broker_ipc.Session(parent, policy, backend).step(timeout=3)
            row = read_fixture_report(parent)
            if proc.wait(timeout=3):
                raise ValueError("Fixture child failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
    expected = EXPECTED | ({"capsicum_entered", "capsicum_global_open_denied", "capsicum_new_unix_connection_denied"} if capsicum else set())
    observation_names = {"config_xml_read_access", "configd_socket_write_access", "installed_code_write_access"}
    if (not isinstance(row, dict) or set(row) != {"checks", "observations"} or
            not isinstance(row["checks"], dict) or set(row["checks"]) != expected or
            not isinstance(row["observations"], dict) or set(row["observations"]) != observation_names or
            not all(type(v) is bool for v in (*row["checks"].values(), *row["observations"].values()))):
        raise ValueError("Unexpected fixture response")
    result = row["checks"]
    result["synthetic_broker_committed"] = (backend.completed and backend.pending is None and
        backend.rates == (195000, 40000) and policy.rates == backend.rates)
    result["durable_broker_receipt_reopened"] = backend.reopened and backend.completed
    # Verify the fixture was not changed, independently of the child report.
    info = path.lstat()
    result["trusted_fixture_unchanged"] = (
        stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_size == 0
        and stat.S_IMODE(info.st_mode) == 0o600
        and set(p.name for p in root.iterdir()) == {"trusted", "public", "fixture.sock", "journal"})
    if capsicum:
        # Independently count actual successful connections: baseline
        # must be the only one, not merely a child-reported denial.
        listener.setblocking(False)
        count = 0
        while count < 3:
            try:
                conn, _ = listener.accept()
            except BlockingIOError:
                break
            conn.close()
            count += 1
        result["only_baseline_connection_observed"] = count == 1
    with broker_journal.Journal(root / "journal") as journal:
        result["durable_broker_receipt_cleared"] = journal.load() is None
    return {"schema": 1, "ok": all(result.values()), "checks": result,
            "observations": row["observations"],
            "note": "Temporary fixture and synthetic broker only; no native writes or configd connection."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-user", required=True,
                        help="Existing non-root test account; no account is created or modified")
    args = parser.parse_args()
    try:
        user = pwd.getpwnam(args.fixture_user)
        if user.pw_shell not in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false"):
            raise ValueError("Fixture requires a non-login account")
        result = probe(user.pw_uid, user.pw_gid, capsicum=platform.system() == "FreeBSD")
    except (OSError, ValueError, KeyError, EOFError, subprocess.SubprocessError):
        print(json.dumps({"schema": 1, "ok": False, "error": "fixture_unavailable"}))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

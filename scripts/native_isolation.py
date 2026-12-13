#!/usr/bin/env python3
"""Disposable native privilege-drop test; no service account or firewall changes."""
import argparse
import json
import os
import pwd
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


# This code runs as the selected unprivileged account, not as root.
# Use isolated Python, no user imports, and a single inherited IPC descriptor.
CHILD = r'''
import json, os, socket, sys
uid, gid, fd = map(int, sys.argv[1:])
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
s = socket.socket(fileno=fd)
s.settimeout(2)
report["private_ipc"] = s.recv(32) == b"probe-v1"
s.sendall(json.dumps(report, separators=(",", ":")).encode("ascii"))
s.close()
'''

EXPECTED = {
    "uid_dropped", "gid_dropped", "no_extra_groups", "root_uid_denied",
    "root_gid_denied", "trusted_state_read_denied", "trusted_state_write_denied",
    "trusted_directory_write_denied", "private_ipc",
}


def probe(uid, gid):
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
        parent, child = socket.socketpair()
        with parent, child:
            parent.settimeout(3)
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", CHILD, str(uid), str(gid), str(child.fileno())],
                cwd=tmp, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                user=uid, group=gid, extra_groups=[], umask=0o077,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, pass_fds=(child.fileno(),))
            child.close()
            try:
                parent.sendall(b"probe-v1")
                data = bytearray()
                while True:
                    chunk = parent.recv(1025 - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > 1024:
                        raise ValueError("Oversized fixture response")
                if proc.wait(timeout=3):
                    raise ValueError("Fixture child failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)
        result = json.loads(data)
        if not isinstance(result, dict) or set(result) != EXPECTED or not all(type(v) is bool for v in result.values()):
            raise ValueError("Unexpected fixture response")
        # Verify the fixture was not changed, independently of the child report.
        info = path.lstat()
        result["trusted_fixture_unchanged"] = (
            stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_size == 0
            and stat.S_IMODE(info.st_mode) == 0o600
            and set(p.name for p in root.iterdir()) == {"trusted"})
        return {"schema": 1, "ok": all(result.values()), "checks": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-user", required=True,
                        help="Existing non-root test account; no account is created or modified")
    args = parser.parse_args()
    try:
        user = pwd.getpwnam(args.fixture_user)
        if user.pw_shell not in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false"):
            raise ValueError("Fixture requires a non-login account")
        result = probe(user.pw_uid, user.pw_gid)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        print(json.dumps({"schema": 1, "ok": False, "error": "fixture_unavailable"}))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

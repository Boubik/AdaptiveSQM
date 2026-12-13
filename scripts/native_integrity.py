#!/usr/bin/env python3
"""Operator-only read-only FreeBSD firewall integrity evidence; never installed as an API."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import select
import stat
import time
import subprocess
import sys
import xml.etree.ElementTree as ET

SCHEMA = 1
MAX_BYTES = 16 * 1024 * 1024
COMMANDS = {
    "pf_rules": ("/sbin/pfctl", "-sr"),
    "pf_anchor_rules": ("/sbin/pfctl", "-a", "*", "-sr"),
    "pf_nat": ("/sbin/pfctl", "-sn"),
    "pf_anchor_nat": ("/sbin/pfctl", "-a", "*", "-sn"),
    "routes_ipv4": ("/usr/bin/netstat", "-rn", "-f", "inet"),
    "routes_ipv6": ("/usr/bin/netstat", "-rn", "-f", "inet6"),
    "listeners": ("/usr/bin/sockstat", "-46l"),
}
CONFIG = Path("/conf/config.xml")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def bounded_read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("unsafe or oversized audit input")
        data = stream.read(MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("audit input changed during read")
    if len(data) > MAX_BYTES:
        raise ValueError("input exceeds audit limit")
    return data


def config_fingerprints(data):
    if len(data)>MAX_BYTES or b"\x00" in data or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b",data,re.I):
        raise ValueError("unexpected XML declaration")
    root = ET.fromstring(data)
    if root.tag != "opnsense":
        raise ValueError("unexpected configuration root")
    result = {"config/full": digest(data)}
    sections = {}
    for node in root:
        if node.tag == "OPNsense":
            for child in node:
                sections.setdefault("config/OPNsense/" + child.tag, []).append(child)
            # Preserve attributes, text, and any empty container independently.
            container = ET.Element(node.tag, node.attrib)
            container.text = node.text
            container.tail = node.tail
            sections.setdefault("config/OPNsense/@container", []).append(container)
        else:
            sections.setdefault("config/" + node.tag, []).append(node)
    for key, nodes in sections.items():
        wrapper = ET.Element("section")
        wrapper.extend(nodes)
        result[key] = digest(ET.canonicalize(
            ET.tostring(wrapper, encoding="unicode")).encode("utf-8"))
    return result


def listener_format_summary(data):
    """Only structural counts; no names, addresses, IDs or raw rows."""
    lines = data.decode("utf-8", errors="strict").splitlines()
    header = ["USER", "COMMAND", "PID", "FD", "PROTO", "LOCAL", "ADDRESS", "FOREIGN", "ADDRESS"]
    result = dict(header_matches=bool(lines and lines[0].split() == header),
                  seven_fields=0, other_field_count=0, unknown_owner=0,
                  numeric_pid_fd=0, other_ownership=0)
    for line in lines[1:]:
        fields = line.split()
        if not fields:
            continue
        if len(fields) != 7:
            result["other_field_count"] += 1
            continue
        result["seven_fields"] += 1
        if fields[:4] == ["??"] * 4:
            result["unknown_owner"] += 1
        elif fields[2].isascii() and fields[2].isdigit() and fields[3].isascii() and fields[3].isdigit():
            result["numeric_pid_fd"] += 1
        else:
            result["other_ownership"] += 1
    return result


def listener_fingerprint(data):
    # FreeBSD sockstat: USER COMMAND PID FD PROTO LOCAL ADDRESS FOREIGN ADDRESS.
    # PID/FD change after restart. Preserve duplicates, ownership, protocol and endpoint.
    lines = data.decode("utf-8", errors="strict").splitlines()
    if not lines or lines[0].split() != ["USER", "COMMAND", "PID", "FD", "PROTO", "LOCAL", "ADDRESS", "FOREIGN", "ADDRESS"]:
        raise ValueError("unexpected sockstat header")
    records = []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 7:
            raise ValueError("unexpected sockstat record")
        # FreeBSD explicitly reports sockets without a matching file
        # descriptor using four unknown ownership columns. Retain such
        # records in the fingerprint, including their endpoints.
        unknown_owner = fields[:4] == ["??"] * 4
        known_owner = (fields[0] != "??" and fields[1] != "??" and
                       fields[2].isascii() and fields[2].isdigit() and
                       fields[3].isascii() and fields[3].isdigit())
        if not (known_owner or unknown_owner):
            raise ValueError("unexpected sockstat ownership fields")
        records.append(" ".join(fields[:2] + fields[4:]))
    return digest("\n".join(sorted(records)).encode("utf-8"))


def bounded_command(args, limit=MAX_BYTES, timeout=15):
    """Bound stdout while reading, not after an unbounded capture."""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,
                          env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin", "LC_ALL": "C"}) as proc:
        try:
            chunks = bytearray()
            fd = proc.stdout.fileno()
            os.set_blocking(fd, False)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    chunk = os.read(fd, min(65536, limit + 1 - len(chunks)))
                except BlockingIOError:
                    continue
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > limit:
                    raise ValueError("native audit output exceeds limit")
            if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise ValueError("native audit command failed")
            return bytes(chunks)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def run_command(args):
    if args not in COMMANDS.values():
        raise ValueError("unknown native audit command")
    return bounded_command(args)


class AuditCheckError(ValueError):
    def __init__(self, section):
        self.section = section
        super().__init__("native audit check failed")


def failure_kind(exc):
    if isinstance(exc, FileNotFoundError):
        return "missing_file_or_command"
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(exc, ET.ParseError):
        return "invalid_xml"
    if isinstance(exc, UnicodeError):
        return "invalid_encoding"
    if isinstance(exc, OSError):
        return "os_error"
    if isinstance(exc, RecursionError):
        return "nesting_limit"
    return "invalid_or_unsupported_output"


def diagnose(read_config=None, run=None):
    """Return fixed check names and error categories only, never hashes or data."""
    read_config = read_config or (lambda: bounded_read(CONFIG))
    run = run or run_command
    checks = {}
    values = {}
    listener_format = None
    before = None
    errors = (OSError, ValueError, ET.ParseError, subprocess.SubprocessError, RecursionError)
    try:
        before = read_config()
        checks["config_read"] = "ok"
    except errors as exc:
        checks["config_read"] = failure_kind(exc)
    if before is not None:
        try:
            values.update(config_fingerprints(before))
            checks["config_parse"] = "ok"
        except errors as exc:
            checks["config_parse"] = failure_kind(exc)
    else:
        checks["config_parse"] = "not_checked"
    for key, command in COMMANDS.items():
        try:
            data = run(command)
            if len(data) > MAX_BYTES:
                raise ValueError("oversized output")
            checks[key + "_command"] = "ok"
        except errors as exc:
            checks[key + "_command"] = failure_kind(exc)
            if key == "listeners":
                checks["listeners_parse"] = "not_checked"
            continue
        if key == "listeners":
            try:
                values[key] = listener_fingerprint(data)
                checks["listeners_parse"] = "ok"
            except errors as exc:
                checks["listeners_parse"] = failure_kind(exc)
                try:
                    listener_format = listener_format_summary(data)
                except UnicodeError:
                    pass
        else:
            values[key] = digest(data)
    try:
        checks["config_stable"] = ("not_checked" if before is None else
                                  "ok" if read_config() == before else "changed")
    except errors as exc:
        checks["config_stable"] = failure_kind(exc)
    if all(v == "ok" for v in checks.values()):
        try:
            validate({"schema": SCHEMA, "fingerprints": values})
            checks["snapshot_schema"] = "ok"
        except errors as exc:
            checks["snapshot_schema"] = failure_kind(exc)
    else:
        checks["snapshot_schema"] = "not_checked"
    result = {"schema": SCHEMA, "ok": all(v == "ok" for v in checks.values()),
              "checks": checks}
    if listener_format is not None:
        result["listener_format"] = listener_format
    return result


def collect(read_config=None, run=None):
    read_config = read_config or (lambda: bounded_read(CONFIG))
    run = run or run_command
    before = read_config()
    values = config_fingerprints(before)
    for key, command in COMMANDS.items():
        try:
            data = run(command)
            if len(data) > MAX_BYTES:
                raise ValueError("native audit output exceeds limit")
            values[key] = listener_fingerprint(data) if key == "listeners" else digest(data)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise AuditCheckError(key) from exc
    if read_config() != before:
        raise ValueError("configuration changed during capture; retry while quiescent")
    return {"schema": SCHEMA, "fingerprints": values}


def load_snapshot(path):
    def unique(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError("duplicate snapshot field")
            output[key] = value
        return output
    return validate(json.loads(bounded_read(path), object_pairs_hook=unique))


def validate(snapshot):
    if (not isinstance(snapshot, dict) or set(snapshot) != {"schema", "fingerprints"}
            or type(snapshot["schema"]) is not int or snapshot["schema"] != SCHEMA):
        raise ValueError("invalid snapshot schema")
    values = snapshot["fingerprints"]
    if (not isinstance(values, dict) or not set(COMMANDS).issubset(values)
            or "config/full" not in values or len(values) > 2048):
        raise ValueError("incomplete snapshot")
    for key, value in values.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,200}", key)
                or (key not in COMMANDS and not key.startswith("config/"))
                or not isinstance(value, str) or not DIGEST.fullmatch(value)):
            raise ValueError("invalid snapshot field")
    return snapshot


def compare(before, after):
    left = validate(before)["fingerprints"]
    right = validate(after)["fingerprints"]
    return {"added": sorted(right.keys() - left.keys()),
            "removed": sorted(left.keys() - right.keys()),
            "changed": sorted(key for key in left.keys() & right.keys()
                              if left[key] != right[key])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("snapshot")
    sub.add_parser("diagnose", help="report sanitized per-check status without fingerprints")
    diff = sub.add_parser("compare")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        if args.action in ("snapshot", "diagnose"):
            if platform.system() != "FreeBSD" or os.geteuid() != 0:
                raise ValueError("native audit requires root on FreeBSD")
            if args.action == "diagnose":
                report = diagnose()
                print(json.dumps(report, sort_keys=True, indent=2))
                return 0 if report["ok"] else 2
            print(json.dumps(validate(collect()), sort_keys=True, indent=2))
            return 0
        changes = compare(load_snapshot(args.before), load_snapshot(args.after))
        print(json.dumps(changes, sort_keys=True, indent=2))
        return 1 if any(changes.values()) else 0
    except AuditCheckError as exc:
        print("Integrity audit failed in fixed section: " + exc.section, file=sys.stderr)
        return 2
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError, RecursionError):
        print("Integrity audit failed; no successful result. Inspect locally.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

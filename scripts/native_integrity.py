#!/usr/bin/env python3
"""Operator-only read-only FreeBSD firewall integrity evidence; never installed as an API."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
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
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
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


def listener_fingerprint(data):
    # FreeBSD sockstat: USER COMMAND PID FD PROTO LOCAL ADDRESS FOREIGN ADDRESS.
    # PID/FD change after restart. Preserve duplicates, ownership, protocol and endpoint.
    lines = data.decode("utf-8", errors="strict").splitlines()
    if not lines or lines[0].split()[:6] != ["USER", "COMMAND", "PID", "FD", "PROTO", "LOCAL"]:
        raise ValueError("unexpected sockstat header")
    records = []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 7 or not fields[2].isdigit() or not fields[3].isdigit():
            raise ValueError("unexpected sockstat record")
        records.append(" ".join(fields[:2] + fields[4:]))
    return digest("\n".join(sorted(records)).encode("utf-8"))


def run_command(args):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=15, check=False,
                            env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin", "LC_ALL": "C"})
    if result.returncode or len(result.stdout) > MAX_BYTES:
        raise ValueError("native audit command failed or exceeded limit")
    return result.stdout


def collect(read_config=None, run=None):
    read_config = read_config or (lambda: bounded_read(CONFIG))
    run = run or run_command
    before = read_config()
    values = config_fingerprints(before)
    for key, command in COMMANDS.items():
        data = run(command)
        values[key] = listener_fingerprint(data) if key == "listeners" else digest(data)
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
    diff = sub.add_parser("compare")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "snapshot":
            if platform.system() != "FreeBSD" or os.geteuid() != 0:
                raise ValueError("snapshot requires root on FreeBSD")
            print(json.dumps(validate(collect()), sort_keys=True, indent=2))
            return 0
        changes = compare(load_snapshot(args.before), load_snapshot(args.after))
        print(json.dumps(changes, sort_keys=True, indent=2))
        return 1 if any(changes.values()) else 0
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError, RecursionError):
        print("Integrity audit failed; no successful result. Inspect locally.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

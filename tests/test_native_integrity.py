import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "native_integrity", Path(__file__).resolve().parents[1] / "scripts/native_integrity.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

CONFIG = b"<opnsense><filter><rule>allow</rule></filter><nat/><OPNsense><TrafficShaper><pipe>1</pipe></TrafficShaper></OPNsense></opnsense>"
HEADER = b"USER COMMAND PID FD PROTO LOCAL ADDRESS FOREIGN ADDRESS\n"
LISTEN = HEADER + b"root nginx 42 3 tcp4 127.0.0.1:443 *:*\n"


def capture(config=CONFIG, listener=LISTEN, override=None):
    def run(args):
        if args == audit.COMMANDS["listeners"]:
            return listener
        if override and args == audit.COMMANDS[override]:
            return b"changed"
        return b"native fixture"
    return audit.collect(lambda: config, run)


class NativeIntegrityTests(unittest.TestCase):
    def test_no_change(self):
        self.assertEqual(audit.compare(capture(), capture()),
                         {"added": [], "removed": [], "changed": []})

    def test_shaper_change_is_separate(self):
        changes = audit.compare(capture(), capture(CONFIG.replace(b"pipe>1", b"pipe>2")))
        self.assertEqual(changes["changed"], ["config/OPNsense/TrafficShaper", "config/full"])

    def test_unrelated_config_and_live_policy(self):
        changes = audit.compare(capture(), capture(CONFIG.replace(b"allow", b"deny"),
                                                   override="pf_anchor_rules"))
        self.assertEqual(changes["changed"],
                         ["config/filter", "config/full", "pf_anchor_rules"])

    def test_listener_restarts_and_new_ports(self):
        self.assertEqual(audit.compare(capture(), capture(listener=LISTEN.replace(b"42 3", b"99 9")))["changed"], [])
        self.assertEqual(audit.compare(capture(), capture(listener=LISTEN.replace(b":443", b":444")))["changed"], ["listeners"])
        self.assertEqual(audit.compare(capture(), capture(listener=LISTEN + LISTEN.splitlines()[1] + b"\n"))["changed"], ["listeners"])

    def test_listener_unknown_format_refused(self):
        with self.assertRaises(ValueError):
            capture(listener=b"not a native listing")
        with self.assertRaises(ValueError):
            capture(listener=HEADER + b"root nginx missing\n")

    def test_config_change_during_capture_refused(self):
        values = iter([CONFIG, CONFIG + b"\n"])
        with self.assertRaises(ValueError):
            audit.collect(lambda: next(values), lambda args: LISTEN)

    def test_unexpected_xml_refused(self):
        for data in (b"<wrong/>", b"<!DOCTYPE opnsense><opnsense/>", "<!DOCTYPE opnsense><opnsense/>".encode("utf-16")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                audit.config_fingerprints(data)

    def test_missing_digest_and_duplicate_fields_refused(self):
        snapshot = capture()
        del snapshot["fingerprints"]["pf_nat"]
        with self.assertRaises(ValueError):
            audit.compare(snapshot, capture())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            path.write_text('{"schema":1,"schema":1,"fingerprints":{}}')
            with self.assertRaises(ValueError):
                audit.load_snapshot(path)

    def test_no_raw_addresses_or_config_values(self):
        import json
        serialized = json.dumps(capture())
        for secret in ("127.0.0.1", "allow", "nginx"):
            self.assertNotIn(secret, serialized)


if __name__ == "__main__":
    unittest.main()

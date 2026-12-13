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

    def test_unowned_native_sockets_are_preserved(self):
        unowned = b"?? ?? ?? ?? udp4 *:123 *:*\n"
        before = capture(listener=LISTEN + unowned)
        self.assertEqual(audit.compare(before, capture(listener=LISTEN + unowned))["changed"], [])
        self.assertEqual(audit.compare(before, capture(listener=LISTEN))["changed"], ["listeners"])
        self.assertEqual(audit.compare(before, capture(listener=LISTEN + unowned.replace(b":123", b":124")))["changed"], ["listeners"])
        self.assertEqual(audit.compare(before, capture(listener=LISTEN + unowned * 2))["changed"], ["listeners"])

    def test_partial_unknown_ownership_and_unknown_header_refused(self):
        for data in (HEADER + b"root nginx ?? 3 tcp4 127.0.0.1:443 *:*\n",
                     HEADER + b"?? ?? ?? 3 udp4 *:123 *:*\n",
                     LISTEN.replace(b"FOREIGN ADDRESS", b"OTHER ADDRESS")):
            with self.assertRaises(ValueError):
                audit.listener_fingerprint(data)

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

    def test_bounded_command_success_oversize_failure_and_timeout(self):
        import subprocess
        import sys
        self.assertEqual(audit.bounded_command((sys.executable,'-c','print("ok")'),limit=16),b'ok\n')
        with self.assertRaisesRegex(ValueError,'exceeds limit'):
            audit.bounded_command((sys.executable,'-c','import sys; sys.stdout.write("x"*1000000)'),limit=1024)
        with self.assertRaisesRegex(ValueError,'command failed'):
            audit.bounded_command((sys.executable,'-c','raise SystemExit(1)'))
        with self.assertRaises(subprocess.TimeoutExpired):
            audit.bounded_command((sys.executable,'-c','import time; time.sleep(5)'),timeout=.1)

    def test_snapshot_input_rejects_symlink_fifo_and_oversize(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/'snapshot.json'
            path.write_bytes(b'{}')
            link=root/'link'
            link.symlink_to(path)
            with self.assertRaises(OSError):
                audit.bounded_read(link)
            fifo=root/'fifo'
            os.mkfifo(fifo)
            with self.assertRaises(ValueError):
                audit.bounded_read(fifo)
            with path.open('wb') as out:
                out.truncate(audit.MAX_BYTES+1)
            with self.assertRaises(ValueError):
                audit.bounded_read(path)

    def test_unknown_command_and_failed_section_are_sanitized(self):
        with self.assertRaisesRegex(ValueError,'unknown'):
            audit.run_command(('/bin/sh','-c','echo unexpected'))
        def run(args):
            if args==audit.COMMANDS['pf_nat']:
                raise ValueError('private raw output')
            return LISTEN
        with self.assertRaises(audit.AuditCheckError) as caught:
            audit.collect(lambda: CONFIG,run)
        self.assertEqual(caught.exception.section,'pf_nat')
        self.assertNotIn('private',str(caught.exception))

    def test_diagnose_reports_all_checks_without_data(self):
        import json
        def run(args):
            if args==audit.COMMANDS['listeners']:
                return LISTEN
            return b'private fixture'
        row=audit.diagnose(lambda:CONFIG,run)
        self.assertTrue(row['ok'])
        self.assertTrue(all(v=='ok' for v in row['checks'].values()))
        self.assertNotIn('private',json.dumps(row))
        self.assertNotIn('fingerprints',row)

    def test_diagnose_distinguishes_command_parse_and_config_errors(self):
        import json
        def run(args):
            if args==audit.COMMANDS['pf_nat']:
                raise FileNotFoundError('private path')
            if args==audit.COMMANDS['listeners']:
                return b'private unsupported output'
            return b'fixture'
        row=audit.diagnose(lambda:b'<invalid',run)
        self.assertFalse(row['ok'])
        self.assertEqual(row['checks']['config_parse'],'invalid_xml')
        self.assertEqual(row['checks']['pf_nat_command'],'missing_file_or_command')
        self.assertEqual(row['checks']['listeners_command'],'ok')
        self.assertEqual(row['checks']['listeners_parse'],'invalid_or_unsupported_output')
        self.assertEqual(row['checks']['snapshot_schema'],'not_checked')
        self.assertNotIn('private',json.dumps(row))

    def test_listener_failure_summary_contains_only_counts(self):
        import json
        data=LISTEN+b'?? ?? ?? ?? udp4 *:123 *:*\nprivate malformed\n'
        def run(args):
            return data if args==audit.COMMANDS['listeners'] else b'fixture'
        row=audit.diagnose(lambda:CONFIG,run)
        self.assertFalse(row['ok'])
        self.assertEqual(row['listener_format'],dict(header_matches=True,seven_fields=2,other_field_count=1,unknown_owner=1,numeric_pid_fd=1,other_ownership=0))
        for secret in ('private','127.0.0.1','nginx',':123'):
            self.assertNotIn(secret,json.dumps(row))

    def test_diagnose_reports_changed_config(self):
        values=iter([CONFIG,CONFIG+b' '])
        row=audit.diagnose(lambda:next(values),lambda args:LISTEN)
        self.assertEqual(row['checks']['config_stable'],'changed')
        self.assertFalse(row['ok'])

    def test_no_raw_addresses_or_config_values(self):
        import json
        serialized = json.dumps(capture())
        for secret in ("127.0.0.1", "allow", "nginx"):
            self.assertNotIn(secret, serialized)


if __name__ == "__main__":
    unittest.main()

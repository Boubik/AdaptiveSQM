"""Offline rc command selection; do not execute real rc.subr or daemon."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class RcShutdownTests(unittest.TestCase):
    def test_faststop_uses_verified_normal_stop_without_enabling_boot(self):
        script=(ROOT/'contrib/freebsd/adaptive_sqm').read_text()
        self.assertEqual(script.count('. /etc/rc.subr'),1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            fixture=root/'rc.subr'
            fixture.write_text("""load_rc_config() { adaptive_sqm_enable=NO; }
check_pidfile() { if [ "$FIXTURE_RUNNING" = yes ]; then echo 101; fi; }
run_rc_command() { printf '%s:%s\\n' "$1" "$adaptive_sqm_configured_enable"; }
""")
            runner=root/'rc'
            runner.write_text(script.replace('. /etc/rc.subr','. "$ASQM_RC_FIXTURE"'))
            for command,running,expected in (
                    ('faststop','yes','onestop:NO\\n'),
                    ('faststop','no',''),
                    ('start','yes','start:NO\\n'),
                    ('onestart','no','onestart:NO\\n')):
                with self.subTest(command=command,running=running):
                    result=subprocess.run(['/bin/sh',str(runner),command],
                        env={'PATH':'/usr/bin:/bin','ASQM_RC_FIXTURE':str(fixture),
                             'FIXTURE_RUNNING':running},
                        capture_output=True,text=True,timeout=5,check=True)
                    self.assertEqual(result.stdout,expected)

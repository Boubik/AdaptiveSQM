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
                    ('faststop','yes','onestop:NO\n'),
                    ('faststop','no',''),
                    ('start','yes','start:NO\n'),
                    ('onestart','no','onestart:NO\n')):
                with self.subTest(command=command,running=running):
                    result=subprocess.run(['/bin/sh',str(runner),command],
                        env={'PATH':'/usr/bin:/bin','ASQM_RC_FIXTURE':str(fixture),
                             'FIXTURE_RUNNING':running},
                        capture_output=True,text=True,timeout=5,check=True)
                    self.assertEqual(result.stdout,expected)

    def test_pending_settings_promoted_before_loading_rc_boot_flags(self):
        script=(ROOT/'contrib/freebsd/adaptive_sqm').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            receipt=root/'pending-settings.json'
            receipt.touch()
            fixture=root/'rc.subr'
            fixture.write_text("""load_rc_config() { echo loaded; adaptive_sqm_enable=YES; }
check_pidfile() { :; }
run_rc_command() { printf '%s:%s\\n' "$1" "$adaptive_sqm_configured_enable"; }
""")
            runner=root/'rc'
            runner.write_text(script.replace('. /etc/rc.subr','. "$ASQM_RC_FIXTURE"')
                .replace('/var/db/adaptive_sqm/pending-settings.json',str(receipt))
                .replace('/usr/local/bin/python3 -E -s -B /usr/local/opnsense/scripts/adaptive_sqm/management.py promote-pending',
                         'echo promoted; (exit "$FIXTURE_PROMOTION")'))
            for code in (0,3,2):
                with self.subTest(code=code):
                    result=subprocess.run(['/bin/sh',str(runner),'onestart'],
                        env={'PATH':'/usr/bin:/bin','ASQM_RC_FIXTURE':str(fixture),
                             'FIXTURE_PROMOTION':str(code)},
                        capture_output=True,text=True,timeout=5)
                    self.assertEqual(result.returncode,1 if code==2 else 0)
                    self.assertEqual(result.stdout,'promoted\\n' if code==2 else 'promoted\\nloaded\\nonestart:YES\\n')
                    if code==3:
                        self.assertIn('deferred',result.stderr)

    def test_gui_uses_explicit_hidden_override_and_fixed_select_width(self):
        view=(ROOT/'contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/settings.volt').read_text()
        self.assertIn('.asqm-rate-policy-text[hidden]',view)
        self.assertIn('display: none !important',view)
        self.assertIn('data-width="12em"',view)
        self.assertNotIn('data-width="auto"',view)
        self.assertIn('aria-expanded="false"',view)
        self.assertIn('.prop("hidden",expanded)',view)
        self.assertIn('if(!canSave()){return;}',view)

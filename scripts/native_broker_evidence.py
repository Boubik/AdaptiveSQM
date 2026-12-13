#!/usr/bin/env python3
"""Operator-only native evidence test; no native writes, service changes or IPC listener."""
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'contrib/experimental'))
import adaptive_sqm as sqm
import broker_evidence
import management as mg
import upgrade
from native_integrity import bounded_read

STATE = Path('/var/db/adaptive_sqm')


def probe():
    checks = {}
    stage = 'trusted_state'
    try:
        info = STATE.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or
                stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError('Unsafe state directory')
        sqm.require_no_reload(STATE)
        for name in ('upgrade-pending.json', 'install-resume.json'):
            path = STATE / name
            if path.exists() or path.is_symlink():
                raise ValueError('Pending installer transaction')
        sqm.require_setup_finalized(STATE)
        checks[stage] = True
        stage = 'local_settings'
        rc = mg.read_rc()
        values = mg.service_settings(rc)
        if mg.custom_rc_options(rc):
            raise ValueError('Custom options need review')
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        binding = sqm.configure_binding(STATE)
        checks[stage] = True
        stage = 'source_fingerprint'

        def sources():
            hashes = upgrade.resume_config(Path('/'))
            if hashes[upgrade.RC] != mg.revision(rc):
                raise ValueError('Local rc fragment changed')
            xml = bounded_read(Path('/conf/config.xml'))
            mg.config_root(xml)
            if sqm.binding_token(sqm.load_binding(STATE / 'binding.json')) != binding:
                raise ValueError('Saved binding changed')
            return broker_evidence.fingerprint([hashes, mg.revision(xml), binding])

        source = sources()
        checks[stage] = True
        stage = 'interface'
        sqm.IFACE = sqm.select_interface(values['interface'])
        if sources() != source:
            raise ValueError('Source changed during interface selection')
        checks[stage] = True
        stage = 'native_evidence'
        reader = broker_evidence.Reader(sources, sqm.snapshot, sqm.route_identity, sqm.verify_online)
        if reader.source != source:
            raise ValueError('Source changed before evidence collection')
        evidence = reader.collect()
        checks[stage] = evidence.quorum is True
        stage = 'rate_bounds'
        rates = tuple(v/1000 for v in evidence.rates)
        floors = sqm.resolve_floors(tuple(sqm.parse_floor(values['min_'+d]) for d in sqm.NAMES), rates)
        caps = tuple(sqm.parse_floor(values['max_'+d]) if values['max_'+d] else sqm.TECH_MAX
                     for d in sqm.NAMES)
        checks[stage] = all(lo <= v <= hi for lo, v, hi in zip(floors, rates, caps))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError,
            RecursionError, OverflowError, subprocess.SubprocessError):
        checks[stage] = False
    return {'schema': 1, 'ok': len(checks) == 6 and all(checks.values()), 'checks': checks,
            'note': 'Read-only evidence from local rc fragment and live shaper; not effective rc settings or write authorization.'}


def main():
    if platform.system() != 'FreeBSD' or os.geteuid() != 0 or len(sys.argv) != 1:
        print(json.dumps({'schema': 1, 'ok': False, 'error': 'native_root_fixture_required'}))
        return 2
    report = probe()
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())

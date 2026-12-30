"""Read-only checks for the unpacked Beta artifact. No install or service control."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import stat
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
BASE = Path('/usr/local/opnsense/scripts/adaptive_sqm')
STATE = Path('/var/db/adaptive_sqm')


def check_tree(root, owner):
    for directory in (root, *root.parents):
        st = directory.lstat()
        if st.st_uid != owner or not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o022:
            raise ValueError('unsafe lab tree ancestor')
    for path in root.rglob('*'):
        st = path.lstat()
        if (st.st_uid != owner or st.st_mode & 0o7022 or
                not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
            raise ValueError('unsafe lab file')
    return verify_hashes(root)


def verify_hashes(root):
    remaining = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
    remaining.remove('BETA.SHA256')
    for line in (root/'BETA.SHA256').read_text().splitlines():
        digest, rel = line.split('  ', 1)
        if rel not in remaining:
            raise ValueError('missing or duplicate Beta file')
        remaining.remove(rel)
        if (Path(rel).is_absolute() or '..' in Path(rel).parts or
                hashlib.sha256((root/rel).read_bytes()).hexdigest() != digest):
            raise ValueError('changed Beta archive')
    if remaining:
        raise ValueError('untracked files in Beta tree')
    info = json.loads((root/'BETA.json').read_text())
    if (info['schema'] != 1 or info['target'] != 'FreeBSD-15.1-amd64' or
            not re.fullmatch('[0-9a-f]{40}', info['revision']) or
            hashlib.sha256((root/'contrib/experimental/asqm-worker').read_bytes()).hexdigest()
            != info['worker_sha256']):
        raise ValueError('wrong Beta artifact')
    return info


def fresh():
    for path in (BASE, STATE, Path('/etc/rc.conf.d/adaptive_sqm'),
                 Path('/usr/local/etc/rc.conf.d/adaptive_sqm'),
                 Path('/usr/local/etc/newsyslog.conf.d/adaptive_sqm.conf'),
                 Path('/var/log/adaptive_sqm'),
                 Path('/usr/local/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM'),
                 Path('/usr/local/opnsense/mvc/app/models/OPNsense/AdaptiveSQM'),
                 Path('/usr/local/opnsense/mvc/app/views/OPNsense/AdaptiveSQM'),
                 Path('/usr/local/etc/rc.d/adaptive_sqm'), Path('/var/run/adaptive_sqm.pid'),
                 Path('/usr/local/opnsense/service/conf/actions.d/actions_adaptivesqm.conf')):
        if os.path.lexists(path):
            raise ValueError('existing AdaptiveSQM installation or state, use a fresh lab')


def compare_stream(rows, settings, session):
    import adaptive_sqm as sqm
    import controller_channel as channel
    import native_controller_shadow as shadow

    if settings['active'] != 'NO' or settings['snapshot_interval'] != '1':
        raise ValueError('one-second observation mode required')
    thresholds = sqm.profile_thresholds(settings['profile'])
    pending = False
    previous = first = None
    discarded = compared = resets = 0
    with ExitStack() as stack:
        for i, sample in enumerate(rows, 1):
            if first is None:
                first = sample
            if (sample['mode'] != 'observe' or sample['profile'] != settings['profile'] or
                    shadow.signature(first) != shadow.signature(sample)):
                raise ValueError('changed observation source')
            env = shadow.project(sample, i, first, previous)
            row = env['sample']
            if env['reset'] or pending:
                stack.close()
                values = row['rates']
                rates = [round(v*1000) for v in values]
                floors = [round(v*1000) for v in sqm.resolve_floors(
                    tuple(sqm.parse_floor(settings['min_'+d]) for d in sqm.NAMES), values)]
                caps = [round(1000*(sqm.parse_floor(settings['max_'+d]) or sqm.TECH_MAX))
                        if settings['max_'+d] else 2000000 for d in sqm.NAMES]
                ctl = sqm.Controller(tuple(v/1000 for v in floors), tuple(v/1000 for v in caps),
                                     *thresholds, diagnostic_history=False)
                reference = channel.Engine(ctl, rates, floors, caps)
                client, alive = stack.enter_context(session(rates, floors, caps, thresholds))
                resets += 1
            frame = dict(row, kind='sample', sequence=reference.sequence+1, at=env['at'],
                         rates=rates, quorum=True)
            alive()
            expected = reference.step(frame)
            actual = client.step(frame)
            if actual['decision'] != expected['decision']:
                raise ValueError(f'proposal mismatch at sample {i}')
            pending = actual['decision'] is not None
            discarded += pending
            compared += 1
            previous = sample
    return dict(compared=compared, discarded=discarded, sessions=resets, acknowledgements=0)


def shadow_run():
    import adaptive_sqm as sqm
    import management as mg
    import worker_runtime as runtime
    account = pwd.getpwnam('nobody')
    if account.pw_uid <= 0 or account.pw_gid <= 0 or account.pw_shell not in ('/usr/sbin/nologin', '/bin/false'):
        raise ValueError('Invalid fixture account')
    rc = mg.read_rc()
    if mg.parse_rc(rc).get('adaptive_sqm_runtime','legacy') != 'legacy':
        raise ValueError('start observation mode first')
    def rows():
        end = time.monotonic()+80
        last = None
        for _ in range(60):
            while True:
                sample = sqm.load_metrics(STATE)
                if (time.monotonic() >= end or sample is None or rc != mg.read_rc()
                        or not 0 <= time.time()-sample['updated_at'] <= 2.5):
                    raise ValueError('missing or stale telemetry')
                if last is None or sample['updated_at'] != last:
                    break
                time.sleep(.15)
            last = sample['updated_at']
            yield sample
    def session(*args):
        return runtime.session(account.pw_uid, account.pw_gid, 61, *args)
    return compare_stream(rows(), mg.settings(rc), session)


def main(action):
    if (not sys.flags.isolated or not sys.flags.no_site or os.geteuid() != 0
            or not sys.platform.startswith('freebsd')
            or platform.machine() != 'amd64' or not platform.release().startswith('15.1-RELEASE')):
        raise ValueError('requires isolated root Python on FreeBSD 15.1 amd64')
    info = check_tree(ROOT, 0)
    if action == 'fresh':
        fresh()
        if not Path('/usr/local/sbin/opnsense-version').is_file():
            raise ValueError('OPNsense lab required')
    elif action in ('installed','shadow'):
        sys.path[:0] = [str(ROOT),str(ROOT/'scripts'),str(ROOT/'contrib/experimental')]
        import supervised_entry as entry
        import upgrade
        if upgrade.plan():
            raise ValueError('installed core differs from candidate')
        import worker_runtime as runtime
        for path in reversed(entry.ENTRY.parents):
            entry.protected(path, True)
        sources = entry.pinned_sources(BASE)
        if entry.BETA_SHA256 != info['worker_sha256']:
            raise ValueError('installed worker differs from candidate')
        for path, data in sources.values():
            if (ROOT/path.relative_to(BASE)).read_bytes() != data:
                raise ValueError('installed bundle differs from candidate')
        runtime.PINNED_RUST = (sources['asqm-worker'][0], entry.BETA_SHA256)
        if action == 'shadow':
            info['shadow'] = shadow_run()
    elif action != 'verify':
        raise ValueError('unknown lab operation')
    print(json.dumps(dict(info, ok=True, check=action),sort_keys=True))


if __name__ == '__main__':
    main(sys.argv[1])

"""Private, ephemeral checkout of two immutable kits. Never control the daemon."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = 'd3d4738ccdf7e092c1e83c23dd0d35a2c2c888232b360f8be9d237a99bfdd77b'
SECOND = '8e7b68eb10ac6c7cb7c23fdf8e55a036e75e84f76103e3aa093a6b6f67e214af'
REV = 'ff89168eaa17c132df93a2245480cc78e49ba2bc'
PYTHON = [sys.executable, '-I', '-S', '-B']


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unpack(folder, name, digest, prefix):
    raw = (HERE/'download'/name).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, 'Wrong SHA256 for '+name)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as archive:
        for member in archive:
            parts = member.name.split('/')
            require(parts[0] == prefix and all(p not in ('', '.', '..') for p in parts)
                    and (member.isdir() or member.isfile()), 'Invalid archive entry')
            path = folder/member.name
            if member.isdir():
                path.mkdir(mode=0o700)
            else:
                with archive.extractfile(member) as src, path.open('xb') as dst:
                    dst.write(src.read())
                path.chmod(0o755 if member.mode & 0o111 else 0o644)
    return folder/prefix


class Manager:
    def __init__(self, kit, second, root=Path('/')):
        self.s = kit
        self.root = root
        self.tree = second
        self.second = kit.u.candidate_core(second)
        require(json.loads((second/'BETA.json').read_bytes())['revision'] == REV
                and self.second[kit.WORKER] == kit.cores()[1][kit.WORKER],
                'Wrong Beta 2 build')

    def inspect(self):
        s, root = self.s, self.root
        row = s.read_backup(root)
        old, first = s.plans(root, row)
        now = s.current(root, old)
        if now[s.LIGHT] != old[s.LIGHT] and now[s.LIGHT] is not None:
            s.verified_policy(root, now[s.LIGHT])
            first[s.LIGHT] = now[s.LIGHT]
        second = {**first, **self.second}
        meta = json.loads(first[s.u.INSTALL_METADATA][0])
        meta['source_commit'] = REV
        second[s.u.INSTALL_METADATA] = (json.dumps(meta,sort_keys=True).encode()+b'\n',0o600)
        pending = s.u.existing(root/s.MARKER)
        require(pending in (None, s.marker(row)), 'Unrelated upgrade transaction')
        for key, value in now.items():
            require(value in (old[key], first[key], second[key]), 'Unexpected drift: '+key)
        if pending is None:
            require(now in (old, first, second), 'Mixed installation without receipt')
        return row, pending, now, old, first, second

    def status(self):
        s = self.s
        _, pending, now, old, first, _ = self.inspect()
        require(pending is None, 'Interrupted switch. Review stopped rollback.')
        rev = s.RC40 if now == old else s.REV if now == first else REV
        if rev != s.RC40:
            s.entry.pinned_sources(self.root/s.u.BASE, os.geteuid())
        return dict(installed=rev, channel={s.RC40:'RC40',s.REV:'Beta 1',REV:'Beta 2'}[rev],
                    candidate=REV, rc40_backup_verified=True,
                    autostart=s.mg.service_settings(now[s.u.RC][0])['enable'])

    def change(self, action, lease, proof):
        s, root = self.s, self.root
        row, pending, now, old, first, second = self.inspect()
        s.guard(root, lease, pending)
        if action == 'rollback':
            target = old
        else:
            require(action == 'apply' and pending is None and now in (first,second),
                    'Expected a complete migrated Beta')
            target = second
        if pending is None and now == target:
            return
        if action == 'apply':
            proof()
        s.guard(root, lease, pending)
        s.match(root, now)
        require(s.read_backup(root) == row, 'Changed backup')
        s.plans(root, row)
        if pending is None:
            s.u.save(root/s.MARKER, s.marker(row))
        try:
            s.replace(root, now, target, lease, row)
        except Exception:
            # Never guess after a crash or overwrite an unrelated file.
            if action == 'apply' and s.u.existing(root/s.MARKER) == s.marker(row):
                partial = s.current(root, now)
                require(all(v in (now[k], target[k]) for k,v in partial.items()),
                        'Unexpected drift during recovery')
                s.replace(root, partial, now, lease, row)
            raise


def live(action, manager):
    s = manager.s
    require(os.geteuid() == 0 and platform.system() == 'FreeBSD' and platform.machine() == 'amd64'
            and platform.release().startswith('15.1-RELEASE') and
            Path('/usr/local/sbin/opnsense-version').is_file(), 'Requires OPNsense FreeBSD 15.1 amd64')
    s.native_backend.native_preflight()
    if action == 'migrate':
        return s.run('apply')
    if action in ('apply','rollback'):
        with s.acceptance.stopped_lease() as lease:
            if action == 'rollback':
                manager.change(action, lease, None)
            else:
                with s.launch_identity.authorized_identity() as (_,_,verify):
                    def proof():
                        verify()
                        before = s.acceptance.stopped_observation(lease)
                        require(before['ok'] and s.u.sqm.BINDING is not None and
                                s.acceptance.stopped_observation(lease) == before, 'Unstable native shaper')
                        verify()
                    manager.change(action, lease, proof)
            return dict(manager.status(), service_started=False)
    if not os.path.lexists(manager.root/s.BACKUP):
        require(action in ('check','status','verify'), 'No migration backup')
        return s.run('check')
    info = manager.status()
    rev = info['installed']
    if action in ('check','status','verify'):
        health = {} if rev == s.RC40 else s.u.sqm.runtime_health(manager.root/s.STATE)
        return dict(info, ready=health.get('ready'), phase=health.get('phase'), read_only=True)
    require(rev != s.RC40, 'Requires installed Beta')
    if action == 'fast':
        tree = manager.tree if rev == REV else s.BETA
        script = tree/'scripts/native_light_policy.py'
        subprocess.run([*PYTHON, '-c',
                        'import runpy,sys; sys.argv.pop(0); sys.path.insert(0,"scripts"); '
                        'runpy.run_path(sys.argv[0],run_name="__main__")',
                        script,'--enable-fast'], cwd=tree,check=True)
        return
    if action == 'monitor':
        sys.path[:0] = [str(HERE), str(ROOT/'scripts')]
        import monitor
        import native_trial_report
        return dict(monitor.measure(native_trial_report, rev), installed=rev)
    flags = ['--brief'] if action == 'report' else ['--watch-hours','1','--watch-progress']
    subprocess.run([*PYTHON, ROOT/'scripts/native_trial_report.py','--expect-commit',rev,*flags],check=True)


def main(action):
    require(action in ('check','status','verify','monitor','report','watch','selftest','test',
                       'apply','rollback','migrate','fast'), 'Use sh beta.sh help')
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.asqm-') as name:
        work = Path(name)
        kit = unpack(work, 'ASQM-switch.tar.gz', KIT, 'ASQM-switch')
        second = unpack(work, 'Beta2.tar.gz', SECOND, 'AdaptiveSQM-Beta')
        if action in ('test','selftest'):
            subprocess.run([*PYTHON, HERE/'test_manage.py', kit, second],check=True)
            if action == 'test':
                subprocess.run(['/bin/sh',second/'rust/beta/smoke.sh'],check=True)
            return dict(offline=True)
        sys.path.insert(0,str(kit))
        import switch
        return live(action, Manager(switch, second))


if __name__ == '__main__':
    try:
        require(len(sys.argv)==2, 'Use sh beta.sh help')
        result = main(sys.argv[1])
        if result is not None:
            print(json.dumps(result,allow_nan=False))
            sys.exit(0 if result.get('check','passed') == 'passed' else 2)
    except Exception as exc:
        print('STOP:',type(exc).__name__,str(exc),file=sys.stderr)
        sys.exit(1)

"""Private, ephemeral checkout of immutable kits. Never control the daemon."""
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
PREVIOUS = '8e7b68eb10ac6c7cb7c23fdf8e55a036e75e84f76103e3aa093a6b6f67e214af'
PREVIOUS_REV = 'ff89168eaa17c132df93a2245480cc78e49ba2bc'
SECOND = 'b99a6b700e8b9fc8b3d7e66f73c674abb130bea4d2a5300ad6b54049dcdc0b91'
REV = '37fff80ab94ca616124908b5b12178a69a655809'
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


def web_plan(s, tree, original=False):
    """Use the exact original manifest format, including unchanged MVC and configd files."""
    u = s.u
    files, hashes = {}, {}
    for rel in u.ui.LEGACY:
        src = tree/'contrib/opnsense'/rel
        if original:
            src = s.BETA/'contrib/opnsense'/rel
            if rel.endswith('/index.volt'):
                src = tree/'rust/beta/rc40-index.volt'
        data = src.read_bytes()
        hashes[rel] = u.ui.digest(data)
        files[u.UI_BASE+'/'+rel] = (data,0o644)
    files[u.UI_MANIFEST] = ((json.dumps(hashes,sort_keys=True)+'\n').encode(),0o600)
    return files


class Manager:
    def __init__(self, kit, second, previous, root=Path('/')):
        self.s = kit
        self.root = root
        self.tree = second
        self.previous = previous
        self.prior = kit.u.candidate_core(previous)
        self.second = kit.u.candidate_core(second)
        self.original_ui = web_plan(kit,second,True)
        self.web = web_plan(kit,second)
        require(json.loads((previous/'BETA.json').read_bytes())['revision'] == PREVIOUS_REV,
                'Wrong prior build')
        require(json.loads((second/'BETA.json').read_bytes())['revision'] == REV
                and self.second[kit.WORKER] == kit.cores()[1][kit.WORKER],
                'Wrong Beta 2 build')

    def check_web(self):
        u = self.s.u
        for key in (*self.web, u.UI_ACTIVATION):
            u.check_destination(self.root,key)
        require(not os.path.lexists(self.root/u.UI_ACTIVATION), 'Pending UI activation')
        return any(os.path.lexists(self.root/key) for key in self.web)

    def inspect(self):
        s, root = self.s, self.root
        row = s.read_backup(root)
        old, first = s.plans(root, row)
        with_web = self.check_web()
        if with_web:
            old.update(self.original_ui)
            first.update(self.original_ui)
        now = s.current(root, old)
        if now[s.LIGHT] != old[s.LIGHT] and now[s.LIGHT] is not None:
            s.verified_policy(root, now[s.LIGHT])
            first[s.LIGHT] = now[s.LIGHT]
        def candidate(core, revision):
            result = {**first, **core}
            meta = json.loads(first[s.u.INSTALL_METADATA][0])
            meta['source_commit'] = revision
            result[s.u.INSTALL_METADATA] = (json.dumps(meta,sort_keys=True).encode()+b'\n',0o600)
            return result
        prior = candidate(self.prior,PREVIOUS_REV)
        second = candidate(self.second,REV)
        if with_web:
            second.update(self.web)
        pending = s.u.existing(root/s.MARKER)
        require(pending in (None, s.marker(row)), 'Unrelated upgrade transaction')
        for key, value in now.items():
            require(value in (old[key], first[key], prior[key], second[key]), 'Unexpected drift: '+key)
        if pending is None:
            require(now in (old, first, prior, second), 'Mixed installation without receipt')
        return row, pending, now, old, first, prior, second

    def status(self):
        s = self.s
        _, pending, now, old, first, prior, _ = self.inspect()
        require(pending is None, 'Interrupted switch. Review stopped rollback.')
        rev = s.RC40 if now == old else s.REV if now == first else PREVIOUS_REV if now == prior else REV
        if rev != s.RC40:
            s.entry.pinned_sources(self.root/s.u.BASE, os.geteuid())
        return dict(installed=rev, channel={s.RC40:'RC40',s.REV:'Beta 1',PREVIOUS_REV:'Beta 2',REV:'Beta 2 Web'}[rev],
                    web=('Beta 2' if rev==REV else 'RC40') if s.u.UI_MANIFEST in now else 'absent',
                    candidate=REV, rc40_backup_verified=True,
                    autostart=s.mg.service_settings(now[s.u.RC][0])['enable'])

    def change(self, action, lease, proof):
        s, root = self.s, self.root
        row, pending, now, old, first, prior, second = self.inspect()
        s.guard(root, lease, pending)
        if action == 'rollback':
            target = old
        else:
            require(action == 'apply' and pending is None and now in (first,prior,second),
                    'Expected a complete migrated Beta')
            target = second
        if pending is None and now == target:
            return
        if action == 'apply':
            proof()
        s.guard(root, lease, pending)
        require(self.check_web() == (s.u.UI_MANIFEST in now), 'Web installation changed')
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
        tree = {REV:manager.tree, PREVIOUS_REV:manager.previous, s.REV:s.BETA}[rev]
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
        (work/'prior').mkdir(mode=0o700)
        previous = unpack(work/'prior', 'Beta2.tar.gz', PREVIOUS, 'AdaptiveSQM-Beta')
        second = unpack(work, 'Beta2-web.tar.gz', SECOND, 'AdaptiveSQM-Beta')
        if action in ('test','selftest'):
            subprocess.run([*PYTHON, HERE/'test_manage.py', kit, second, previous],check=True)
            if action == 'test':
                subprocess.run(['/bin/sh',second/'rust/beta/smoke.sh'],check=True)
            return dict(offline=True)
        sys.path.insert(0,str(kit))
        import switch
        return live(action, Manager(switch, second, previous))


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

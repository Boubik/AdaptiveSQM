"""Private, ephemeral checkout of immutable kits. Never control the daemon."""
import hashlib
import importlib.util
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
WEB = 'b99a6b700e8b9fc8b3d7e66f73c674abb130bea4d2a5300ad6b54049dcdc0b91'
WEB_REV = '37fff80ab94ca616124908b5b12178a69a655809'
SECOND = '1e44b878e332ddff875c15c9498317897007bb43031bdf089589a97913528b64'
REV = '95bf6df2bd5d2733a94ae4534889a48b333dd865'
VIEWS = 'mvc/app/views/OPNsense/AdaptiveSQM/'
TABLE_INDEX = '8d39f9e063cb2e271def9070c6aead7c3950770aa348d1e063926ed4b282ea7b'
CARDS_INDEX = '2141bbbd558e3a4286ffb6d49d66f4e9321f3be4a0bab085777b7618db509352'
PLUGIN = {
    VIEWS+'index.volt': (ROOT/'contrib/opnsense'/VIEWS/'index.volt',
                         '7319a1c1952fef5629e4b861249aa4cddf0b0069146f62a65b89b2165ad52d50'),
    VIEWS+'settings.volt': (HERE/'settings.volt',
                            '690e176f989614d5f8895c8620e175f395f2559721a4cb567c9e384524777b09'),
}
PYTHON = [sys.executable, '-I', '-S', '-B']


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_restore(path, files):
    """Rehearse file recovery in a private scratch tree, never the running system."""
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch, tarfile.open(path,'r:gz') as archive:
        for key,(data,mode) in files.items():
            entry = archive.next()
            require(entry is not None and entry.name==key and entry.isfile()
                    and not Path(key).is_absolute() and '..' not in Path(key).parts
                    and entry.mode==mode and entry.size==len(data), 'Invalid backup member')
            restored = Path(scratch)/key
            restored.parent.mkdir(parents=True,exist_ok=True)
            with restored.open('xb') as out:
                out.write(archive.extractfile(entry).read())
                os.fchmod(out.fileno(),mode)
            require(restored.read_bytes()==data and restored.stat().st_mode & 0o7777==mode,
                    'Backup mismatch '+key)
        require(archive.next() is None, 'Extra backup member')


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


def web_plan(s, tree, original=False, *, plugin=False):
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
        if plugin and rel in PLUGIN:
            path, digest = PLUGIN[rel]
            data = path.read_bytes()
            require(u.ui.digest(data)==digest, 'Changed plugin template '+rel)
        hashes[rel] = u.ui.digest(data)
        files[u.UI_BASE+'/'+rel] = (data,0o644)
    files[u.UI_MANIFEST] = ((json.dumps(hashes,sort_keys=True)+'\n').encode(),0o600)
    return files


class Manager:
    def __init__(self, kit, second, previous, web_tree, root=Path('/')):
        self.s = kit
        self.root = root
        self.tree = second
        self.previous = previous
        self.web_tree = web_tree
        self.web_core = kit.u.candidate_core(web_tree)
        self.web_views = web_plan(kit,web_tree)
        require(json.loads((web_tree/'BETA.json').read_bytes())['revision'] == WEB_REV,
                'Wrong web build')
        spec = importlib.util.spec_from_file_location('beta_editor',second/'management.py')
        self.editor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.editor)
        require(self.editor.BETA_SERVICE and self.editor.BETA_REVISION == REV,'Wrong editor')
        self.prior = kit.u.candidate_core(previous)
        self.second = kit.u.candidate_core(second)
        self.original_ui = web_plan(kit,second,True)
        self.editor_views = web_plan(kit,second)
        self.web = web_plan(kit,second,plugin=True)
        # Both older Overviews use the same Settings, core and receipt format.
        hashes = json.loads(self.web[kit.u.UI_MANIFEST][0])
        self.previous_manifests = {}
        for digest in (TABLE_INDEX, CARDS_INDEX):
            hashes[VIEWS+'index.volt'] = digest
            self.previous_manifests[digest] = ((json.dumps(hashes,sort_keys=True)+'\n').encode(),0o600)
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
        previous_web = candidate(self.web_core,WEB_REV)
        second = candidate(self.second,REV)
        if with_web:
            previous_web.update(self.web_views)
            second.update(self.web)
        pending = s.u.existing(root/s.MARKER)
        require(pending in (None, s.marker(row)), 'Unrelated upgrade transaction')
        rc, key = s.u.RC, s.u.INSTALL_METADATA
        meta = json.loads(second[key][0])
        anchor = s.sha(s.backup_value(row)[0])
        edit = dict(backup=anchor,generation=0,accepted=[s.sha(first[rc][0])])
        if now[key] and now[key] not in (old[key],first[key],prior[key],previous_web[key]):
            require(len(now[key][0])<=4096,'Invalid editor metadata')
            edit = json.loads(now[key][0])['editor']
            require(isinstance(edit,dict) and set(edit)=={'backup','generation','accepted'}
                    and edit['backup']==anchor and type(edit['generation']) is int
                    and 0<=edit['generation']<2**53 and type(edit['accepted']) is list
                    and len(edit['accepted']) in (1,2) and all(
                        type(v) is str and len(v)==64 and all(c in '0123456789abcdef' for c in v)
                        for v in edit['accepted']), 'Invalid editor receipt')
            # During rollback the original RC may have been restored just before
            # power loss. Only the exact original bytes and our receipt allow this.
            if pending is None or now[rc]!=old[rc]:
                data,_,_ = self.editor.editor_context(root/s.STATE,root/rc,root/key)
                if data != first[rc][0]:
                    # The pinned editor writes in JSON request order. settings()
                    # returns DEFAULTS order instead. Recover only the field order
                    # from the receipt-verified file, keeping all other bytes
                    # anchored to the migrated RC and validating the full form.
                    values = self.editor.settings(data)
                    names = (name.removeprefix(self.editor.PREFIX)
                             for name in self.editor.parse_rc(data))
                    ordered = {name:values[name] for name in names if name in values}
                    require(ordered==values,'Unexpected RC changes')
                    rendered = self.editor.render(first[rc][0],ordered,stable=True)
                    require(data==rendered,'Unexpected RC changes')
                second[rc] = (data,first[rc][1])
        second[key] = (self.editor.editor_bytes(dict(meta,editor=edit)),0o600)
        legacy = {**second, **self.editor_views} if with_web else second
        choices = (old,first,prior,previous_web,second,legacy)
        if with_web:
            index = s.u.UI_BASE+'/'+VIEWS+'index.volt'
            installed = now[index]
            digest = s.sha(installed[0]) if installed and installed[1]==0o644 else None
            # A cut between template and manifest writes leaves the old
            # manifest alone. Only a verified pending receipt allows this.
            for expected, manifest in self.previous_manifests.items():
                if digest==expected or pending is not None:
                    prior_ui = dict(second)
                    prior_ui[s.u.UI_MANIFEST] = manifest
                    if digest==expected:
                        prior_ui[index] = installed
                    choices += (prior_ui,)
        for name, value in now.items():
            require(any(value==plan[name] for plan in choices),'Unexpected drift: '+name)
        if pending is None:
            require(now in choices, 'Mixed installation without receipt')
        return row, pending, now, old, first, prior, previous_web, second

    def status(self):
        s = self.s
        _, pending, now, old, first, prior, previous_web, _ = self.inspect()
        require(pending is None, 'Interrupted switch. Review stopped rollback.')
        builds = ((old,s.RC40,'RC40'), (first,s.REV,'Beta 1'), (prior,PREVIOUS_REV,'Beta 2'),
                  (previous_web,WEB_REV,'Beta 2 Web'))
        rev, channel = next(((rev, label) for plan,rev,label in builds if now==plan),
                            (REV,'Beta 2 Editor'))
        if rev != s.RC40:
            s.entry.pinned_sources(self.root/s.u.BASE, os.geteuid())
        web = {REV:'Editor', WEB_REV:'Beta 2'}.get(rev,'RC40') if s.u.UI_MANIFEST in now else 'absent'
        overview = None
        if rev == REV and now.get(s.u.UI_MANIFEST)==self.web[s.u.UI_MANIFEST]:
            web = 'OPNsense'
            overview = 'cards-v2'
        elif rev == REV and now.get(s.u.UI_MANIFEST)==self.previous_manifests[CARDS_INDEX]:
            web = 'OPNsense'
            overview = 'cards'
        elif rev == REV and now.get(s.u.UI_MANIFEST)==self.previous_manifests[TABLE_INDEX]:
            web = 'OPNsense tables'
        cfg = s.mg.service_settings(now[s.u.RC][0])
        edit = json.loads(now[s.u.INSTALL_METADATA][0])['editor'] if rev==REV else None
        return dict(installed=rev, channel=channel, web=web,
                    overview=overview, profile=cfg['profile'],
                    settings_pending=bool(edit and len(edit['accepted'])==2),
                    settings_generation=edit['generation'] if edit else None,
                    candidate=REV, rc40_backup_verified=True, autostart=cfg['enable'])

    def backup(self, lease):
        """Export the verified installed files and OPNsense configuration outside Git."""
        s, root = self.s, self.root
        s.guard(root, lease, None)
        status = self.status()
        rev = status['installed']
        require(rev in (s.REV, REV) and not status['settings_pending'],
                'Expected settled Beta 1 or Beta 2 Editor')
        number = 1 if rev == s.REV else 2
        row, pending, now, _, first, *_ = self.inspect()
        require(pending is None and (now==first if number==1 else
                now[s.u.INSTALL_METADATA] and
                len(json.loads(now[s.u.INSTALL_METADATA][0])['editor']['accepted'])==1),
                'Incomplete Beta installation')
        now.update(s.current(root, s.PINS))
        now[s.BACKUP] = s.backup_value(row)
        xml = 'conf/config.xml'
        config = s.u.sqm.config_bytes(root/xml)
        files = {k:v for k,v in now.items() if v is not None}
        files[xml] = (config, 0o600)
        folder = Path(tempfile.mkdtemp(prefix=f'ASQM-Beta{number}-',dir=root/'root'))
        target = folder/f'beta{number}.tar.gz'
        tmp = folder/'backup.partial'
        with tmp.open('xb') as out:
            os.fchmod(out.fileno(),0o600)
            with tarfile.open(fileobj=out,mode='w:gz') as archive:
                for key,(data,mode) in files.items():
                    info = tarfile.TarInfo(key)
                    info.size,info.mode = len(data),mode
                    archive.addfile(info,io.BytesIO(data))
            out.flush()
            os.fsync(out.fileno())
        verify_restore(tmp, files)
        s.guard(root,lease,None)
        s.match(root,now)
        require(self.check_web()==(s.u.UI_MANIFEST in now) and
                config==s.u.sqm.config_bytes(root/xml),'Changed during backup')
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        with (folder/'SHA256').open('x') as out:
            out.write(digest+'  '+target.name+'\n')
            out.flush()
            os.fsync(out.fileno())
        tmp.rename(target)
        return dict(backup=str(target),sha256=digest,files=len(files),verified=True)

    def change(self, action, lease, proof):
        s, root = self.s, self.root
        row, pending, now, old, first, prior, previous_web, second = self.inspect()
        s.guard(root, lease, pending)
        if action == 'rollback':
            target = old
        else:
            require(action == 'apply' and pending is None and now != old,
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
        # The editor receipt must outlive the edited RC during rollback.
        now[s.u.INSTALL_METADATA] = now.pop(s.u.INSTALL_METADATA)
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
    if action == 'backup':
        with s.acceptance.stopped_lease() as lease:
            return manager.backup(lease)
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
        tree = {REV:manager.tree, WEB_REV:manager.web_tree, PREVIOUS_REV:manager.previous, s.REV:s.BETA}[rev]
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
                       'apply','rollback','migrate','fast','backup'), 'Use sh beta.sh help')
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.asqm-') as name:
        work = Path(name)
        kit = unpack(work, 'ASQM-switch.tar.gz', KIT, 'ASQM-switch')
        (work/'prior').mkdir(mode=0o700)
        previous = unpack(work/'prior', 'Beta2.tar.gz', PREVIOUS, 'AdaptiveSQM-Beta')
        (work/'web').mkdir(mode=0o700)
        web_tree = unpack(work/'web','Beta2-web.tar.gz', WEB, 'AdaptiveSQM-Beta')
        second = unpack(work, 'Beta2-editor.tar.gz', SECOND, 'AdaptiveSQM-Beta')
        if action in ('test','selftest'):
            subprocess.run([*PYTHON, HERE/'test_manage.py', kit, second, previous, web_tree],check=True)
            if action == 'test':
                subprocess.run(['/bin/sh',second/'rust/beta/smoke.sh'],check=True)
            return dict(offline=True)
        sys.path.insert(0,str(kit))
        import switch
        return live(action, Manager(switch, second, previous, web_tree))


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

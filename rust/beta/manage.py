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
import stat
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
THIRD = '547143ad49b25fb0b39645dfb424c876e309276963ce1b8e84b82d2af6c9edc8'
THIRD_REV = '32877c34a7d8370f5848f1a165f98fae05e0ec1b'
FIFTH = 'ed8b366dcc871f8b941c48c94f19a3851dc60c3ab7668416d7a670ad6315ef6b'
FIFTH_REV = '26971265c46955c434f400011dd894f63792c337'
SIXTEENTH = 'd99af057a4366bad1d730cbf4bcb70be793624712ee08de161a474b0d83c5198'
SIXTEENTH_REV = '459371d2b833ad4bde2dda7ca9ab073ae9d61068'
SIXTEENTH_PEM = '18bc1f4a84500a2e8651ca904f33d42522a41cd1a7b1c35d388142b9000910b5'
FIFTEENTH = 'e2d3ef6c330fc33da3dab89a4ede1c99cd9881b10c5d07707a1e6b59b74056ae'
FIFTEENTH_REV = '21d64b30e76fe6422530a91bb5a19d446be319be'
FIFTEENTH_PEM = 'd6dd7fb2486ac987f7e3af32cbe7b76241fc6a34dcccafad2e2d8b63f647ac84'
FOURTEENTH = '8940936847ba129f33ba67e0e52b1a61c8d3579a58c72aaa6352abb1953b186d'
FOURTEENTH_REV = 'ae6508ed5c29d8d473c6c9c251288e0fc9edbb6b'
FOURTEENTH_PEM = 'a254c09fad2a0b18eab64090f7f6058bd1a8d51071c2b1383e77fb33fd51d665'
THIRTEENTH = 'f088bd2d38593822e1f736bda449a99e9b9d54c50f99cc755db9a5a0cddebf6a'
THIRTEENTH_REV = 'c7c756cdaf55c582a066a17c5fcda097d1fde726'
THIRTEENTH_PEM = '4b7ec72d7de0c22995c15f2114e71f0946dcc09cd08035c354011eaf1d208c1f'
TWELFTH = '1f9f6fd1a30e4276fdc2fc5979dcbd409ae87649b6150bddcaa7ca5dde0394a6'
TWELFTH_REV = 'f7e668bc8b926b2ca2a310ebc1eb172976022c2f'
TWELFTH_PEM = '5a6c33c76614163ad458c99a35d92badf94bf34b7a8ad4f8ab6bd90987ec66ee'
ELEVENTH = '65b4e6482514f2f2c8a3b3f2af45e2f3edb1f2fa78c10c492ad92d8919ecfbf4'
ELEVENTH_REV = 'a30bde07888cc074758e151162623686e5e276a9'
ELEVENTH_PEM = 'cf7a57905e39136cbad2a73aa82954fe17395319015d64a8005caf69cbaafe04'
TENTH = '48aac0af4221c0c6c28840024427784e29b3ed82af4ec67464e4eeecd60a7b94'
TENTH_REV = 'e6406d058bee7e81fbfbcc592976f2a490b20968'
TENTH_PEM = 'd06ef66f3aa9c5c099b6fdae4a40c8e3fed39f0f88310b21af56ee82b3edacf8'
NINTH = '1fdb6f83ffe238a81d9809b2b29e1b198c5da6b4bc76e3b88ecd82f83d3ac52b'
NINTH_REV = '9639ea7d9c300c03d48e4bfa622c035e4c7f76fe'
NINTH_PEM = 'fcf722bc45db0b2ff23d17ff12598326b3b34f83ff7fd5b0811a8173c74be55e'
EIGHTH = '408a475142bb75d34b693feadda18d3a9f86987b2948f05da29f48cd84a2cee1'
EIGHTH_REV = 'a491f7c808f0f5519968d1de9c12c58f583ee231'
EIGHTH_PEM = 'd4b790a18244094e6edf863b3d9e2b585489b88bde400587d15a25d202686968'
SEVENTH = '913981590c5c2397ca5973bff25f4791800fa721f9073bad4430ff4e80e9fc32'
SEVENTH_REV = 'f7d0b71694db928b00f77e7797105ad5351a947b'
SEVENTH_PEM = '6aade0d42de8d0360bcf1ec5e4a79200a7fa9af21cf3127068b5de1a6117fcba'
SIXTH = '2b087cb63f0deef375afb9f26ed094f122cb873f7204649f653f14a53ac4e31b'
SIXTH_REV = '985e5bdce79c78669daee002021bcef6ee338352'
SIXTH_PEM = '5b21e87d6378a2d4ba0cf70d9ff9657684b967b8589556cb869cfacb460e8129'
FIFTH_PEM = '9240e0b5bb51f65e33680cfed8f2702ca0ff05336c0ca2bdd1b705324f6339ad'
FOURTH = '343dd6602955461f18f1d9f1a3b02fcf8ea731902dc4013ff1716123f38df170'
FOURTH_REV = '2afa9859f589965999fef6dbdc058affde691e18'
FOURTH_PEM = '48cbb0ebecc068ee53430c46990e84b99ce2a2c83978df13517483468914078a'
LAB_PEM_SHA256 = '2aac02c14da6e0dfa5ff9bcdfecd05a0081ee557c6e5bc5581fa8667041a5920'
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


def backup_hash(path):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,
                'Unsafe backup archive')
        digest = hashlib.sha256()
        for block in iter(lambda:stream.read(1<<20),b''):
            digest.update(block)
        require(os.path.samestat(info,path.lstat()),'Backup replaced during verification')
        return digest.hexdigest()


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


def load_third(work, verify_signature):
    archive = 'AdaptiveSQM-Beta3-lab.tar.gz'
    if verify_signature:
        folder = HERE/'download'
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta3-lab.sig',
                        folder/'Beta3-lab.pem',LAB_PEM_SHA256],check=True,stdout=subprocess.DEVNULL)
    folder = work/'third'
    folder.mkdir(mode=0o700)
    return unpack(folder,archive,THIRD,'AdaptiveSQM-Beta')


def load_fourth(work, verify_signature):
    archive = 'AdaptiveSQM-Beta4-lab.tar.gz'
    if verify_signature:
        folder = HERE/'download'
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta4-lab.sig',
                        folder/'Beta4-lab.pem',FOURTH_PEM],check=True,stdout=subprocess.DEVNULL)
    folder = work/'fourth'
    folder.mkdir(mode=0o700)
    return unpack(folder,archive,FOURTH,'AdaptiveSQM-Beta')


def load_fifth(work, verify_signature):
    archive = 'AdaptiveSQM-Beta5-lab.tar.gz'
    if verify_signature:
        folder = HERE/'download'
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta5-lab.sig',
                        folder/'Beta5-lab.pem',FIFTH_PEM],check=True,stdout=subprocess.DEVNULL)
    folder = work/'fifth'
    folder.mkdir(mode=0o700)
    return unpack(folder,archive,FIFTH,'AdaptiveSQM-Beta')


def transition_marker(s, second, third, *, fourth=False, fifth=False, sixth=False, seventh=False, eighth=False, ninth=False, tenth=False, eleventh=False, twelfth=False, thirteenth=False, fourteenth=False, fifteenth=False):
    # Bind every path, mode, configuration generation and original RC40 anchor.
    def fingerprint(plan):
        return s.sha(s.encode({k:[s.u.digest(v),v[1] if v else None] for k,v in plan.items()}))
    if fifteenth:
        return s.encode(dict(operation='asqm-beta14-beta15',fourteenth=fingerprint(second),
                             fifteenth=fingerprint(third))),0o600
    if fourteenth:
        return s.encode(dict(operation='asqm-beta13-beta14',thirteenth=fingerprint(second),
                             fourteenth=fingerprint(third))),0o600
    if thirteenth:
        return s.encode(dict(operation='asqm-beta12-beta13',twelfth=fingerprint(second),
                             thirteenth=fingerprint(third))),0o600
    if twelfth:
        return s.encode(dict(operation='asqm-beta11-beta12',eleventh=fingerprint(second),
                             twelfth=fingerprint(third))),0o600
    if eleventh:
        return s.encode(dict(operation='asqm-beta10-beta11',tenth=fingerprint(second),
                             eleventh=fingerprint(third))),0o600
    if tenth:
        return s.encode(dict(operation='asqm-beta9-beta10',ninth=fingerprint(second),
                             tenth=fingerprint(third))),0o600
    if ninth:
        return s.encode(dict(operation='asqm-beta8-beta9',eighth=fingerprint(second),
                             ninth=fingerprint(third))),0o600
    if eighth:
        return s.encode(dict(operation='asqm-beta7-beta8',seventh=fingerprint(second),
                             eighth=fingerprint(third))),0o600
    if seventh:
        return s.encode(dict(operation='asqm-beta6-beta7',sixth=fingerprint(second),
                             seventh=fingerprint(third))),0o600
    if sixth:
        return s.encode(dict(operation='asqm-beta5-beta6',fifth=fingerprint(second),
                             sixth=fingerprint(third))),0o600
    if fifth:
        return s.encode(dict(operation='asqm-beta4-beta5',fourth=fingerprint(second),
                             fifth=fingerprint(third))),0o600
    if fourth:
        return s.encode(dict(operation='asqm-beta3-beta4',third=fingerprint(second),
                             fourth=fingerprint(third))),0o600
    return s.encode(dict(operation='asqm-beta2-beta3',second=fingerprint(second),
                         third=fingerprint(third))),0o600


class Manager:
    def __init__(self, kit, second, previous, web_tree, root=Path('/'), *, third=None, fourth=None, fifth=None, sixth=None, seventh=None, eighth=None, ninth=None, tenth=None, eleventh=None, twelfth=None, thirteenth=None, fourteenth=None, fifteenth=None):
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

        self.third = third
        if third is not None:
            self.third_core = kit.u.candidate_core(third)
            self.third_web = web_plan(kit,third)
            info = json.loads((third/'BETA.json').read_bytes())
            require(info['revision']==THIRD_REV and info['target']=='FreeBSD-15.1-amd64'
                    and self.third_core[kit.WORKER]==self.second[kit.WORKER]
                    and self.third_core.keys()==self.second.keys(), 'Wrong Beta 3 build')
            base = kit.u.BASE+'/'
            core_changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                            base+'overview.py',base+'management.py',
                            base+'contrib/experimental/regulation_cycle.py',
                            base+'contrib/experimental/session_lifecycle.py'}
            require({k for k,v in self.third_core.items() if self.second[k]!=v}==core_changes,
                    'Unexpected Beta 3 core changes')
            allowed = {kit.u.UI_MANIFEST, *(kit.u.UI_BASE+'/'+VIEWS+n+'.volt' for n in ('index','settings'))}
            require(all(k in allowed or v==self.web[k] for k,v in self.third_web.items()),
                    'Unexpected API, ACL or configd change')
            spec = importlib.util.spec_from_file_location('third_editor',third/'management.py')
            self.third_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.third_editor)
            require(self.third_editor.BETA_SERVICE and self.third_editor.BETA_REVISION==THIRD_REV,
                    'Wrong Beta 3 editor')

        self.fourth = fourth
        if fourth is not None:
            require(third is not None,'Missing Beta 3 rollback kit')
            self.fourth_core = kit.u.candidate_core(fourth)
            self.fourth_web = web_plan(kit,fourth)
            info = json.loads((fourth/'BETA.json').read_bytes())
            require(info['revision']==FOURTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 4 lab' and self.fourth_core.keys()==self.third_core.keys()
                    and self.fourth_web.keys()==self.third_web.keys(), 'Wrong Beta 4 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',base+'adaptive_sqm.py',
                       base+'contrib/experimental/native_counter_source.py'}
            require({k for k,v in self.fourth_core.items() if self.third_core[k]!=v}==changes
                    and {k for k,v in self.fourth_web.items() if self.third_web[k]!=v}==allowed,
                    'Unexpected Beta 4 core or web changes')
            spec = importlib.util.spec_from_file_location('fourth_editor',fourth/'management.py')
            self.fourth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.fourth_editor)
            require(self.fourth_editor.BETA_SERVICE and self.fourth_editor.BETA_REVISION==FOURTH_REV,
                    'Wrong Beta 4 editor')

        self.fifth = fifth
        if fifth is not None:
            require(fourth is not None,'Missing Beta 4 rollback kit')
            self.fifth_core = kit.u.candidate_core(fifth)
            self.fifth_web = web_plan(kit,fifth)
            info = json.loads((fifth/'BETA.json').read_bytes())
            require(info['revision']==FIFTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 5 lab' and self.fifth_core.keys()==self.fourth_core.keys()
                    and self.fifth_web.keys()==self.fourth_web.keys(), 'Wrong Beta 5 build')
            allowed = allowed | {kit.u.UI_BASE+'/'+VIEWS+'logs.volt'}
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',base+'adaptive_sqm.py',
                       base+'contrib/experimental/native_counter_source.py'}
            require({k for k,v in self.fifth_core.items() if self.fourth_core[k]!=v}==changes
                    and {k for k,v in self.fifth_web.items() if self.fourth_web[k]!=v}==allowed,
                    'Unexpected Beta 5 core or web changes')
            spec = importlib.util.spec_from_file_location('fifth_editor',fifth/'management.py')
            self.fifth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.fifth_editor)
            require(self.fifth_editor.BETA_SERVICE and self.fifth_editor.BETA_REVISION==FIFTH_REV,
                    'Wrong Beta 5 editor')

        self.sixth = sixth
        if sixth is not None:
            require(fifth is not None,'Missing Beta 5 rollback kit')
            self.sixth_core = kit.u.candidate_core(sixth)
            self.sixth_web = web_plan(kit,sixth)
            info = json.loads((sixth/'BETA.json').read_bytes())
            require(info['revision']==SIXTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 6 lab' and self.sixth_core.keys()==self.fifth_core.keys()
                    and self.sixth_web.keys()==self.fifth_web.keys(), 'Wrong Beta 6 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light','regulation_cycle','supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.sixth_core.items() if self.fifth_core[k]!=v}==changes
                    and {k for k,v in self.sixth_web.items() if self.fifth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 6 core or web changes')
            spec = importlib.util.spec_from_file_location('sixth_editor',sixth/'management.py')
            self.sixth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.sixth_editor)
            require(self.sixth_editor.BETA_SERVICE and self.sixth_editor.BETA_REVISION==SIXTH_REV,
                    'Wrong Beta 6 editor')

        self.seventh = seventh
        if seventh is not None:
            require(sixth is not None,'Missing Beta 6 rollback kit')
            self.seventh_core = kit.u.candidate_core(seventh)
            self.seventh_web = web_plan(kit,seventh)
            info = json.loads((seventh/'BETA.json').read_bytes())
            require(info['revision']==SEVENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 7 lab' and self.seventh_core.keys()==self.sixth_core.keys()
                    and self.seventh_web.keys()==self.sixth_web.keys(), 'Wrong Beta 7 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'adaptive_sqm.py',base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light','regulation_cycle','supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.seventh_core.items() if self.sixth_core[k]!=v}==changes
                    and {k for k,v in self.seventh_web.items() if self.sixth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 7 core or web changes')
            spec = importlib.util.spec_from_file_location('seventh_editor',seventh/'management.py')
            self.seventh_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.seventh_editor)
            require(self.seventh_editor.BETA_SERVICE and self.seventh_editor.BETA_REVISION==SEVENTH_REV,
                    'Wrong Beta 7 editor')

        self.eighth = eighth
        if eighth is not None:
            require(seventh is not None,'Missing Beta 7 rollback kit')
            self.eighth_core = kit.u.candidate_core(eighth)
            self.eighth_web = web_plan(kit,eighth)
            info = json.loads((eighth/'BETA.json').read_bytes())
            require(info['revision']==EIGHTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 8 lab' and self.eighth_core.keys()==self.seventh_core.keys()
                    and self.eighth_web.keys()==self.seventh_web.keys(), 'Wrong Beta 8 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'adaptive_sqm.py',base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light','isolated_telemetry','supervised_runtime'))}
            require({k for k,v in self.eighth_core.items() if self.seventh_core[k]!=v}==changes
                    and {k for k,v in self.eighth_web.items() if self.seventh_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 8 core or web changes')
            spec = importlib.util.spec_from_file_location('eighth_editor',eighth/'management.py')
            self.eighth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.eighth_editor)
            require(self.eighth_editor.BETA_SERVICE and self.eighth_editor.BETA_REVISION==EIGHTH_REV,
                    'Wrong Beta 8 editor')

        self.ninth = ninth
        if ninth is not None:
            require(eighth is not None,'Missing Beta 8 rollback kit')
            self.ninth_core = kit.u.candidate_core(ninth)
            self.ninth_web = web_plan(kit,ninth)
            info = json.loads((ninth/'BETA.json').read_bytes())
            require(info['revision']==NINTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 9 lab' and self.ninth_core.keys()==self.eighth_core.keys()
                    and self.ninth_web.keys()==self.eighth_web.keys(), 'Wrong Beta 9 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'adaptive_sqm.py',base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('broker_evidence','native_backend','native_light','regulation_cycle',
                          'supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.ninth_core.items() if self.eighth_core[k]!=v}==changes
                    and {k for k,v in self.ninth_web.items() if self.eighth_web[k]!=v}
                    ==allowed,'Unexpected Beta 9 core or web changes')
            spec = importlib.util.spec_from_file_location('ninth_editor',ninth/'management.py')
            self.ninth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.ninth_editor)
            require(self.ninth_editor.BETA_SERVICE and self.ninth_editor.BETA_REVISION==NINTH_REV,
                    'Wrong Beta 9 editor')

        self.tenth = tenth
        if tenth is not None:
            require(ninth is not None,'Missing Beta 9 rollback kit')
            self.tenth_core = kit.u.candidate_core(tenth)
            self.tenth_web = web_plan(kit,tenth)
            info = json.loads((tenth/'BETA.json').read_bytes())
            require(info['revision']==TENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 10 lab' and self.tenth_core.keys()==self.ninth_core.keys()
                    and self.tenth_web.keys()==self.ninth_web.keys(), 'Wrong Beta 10 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('broker_evidence','native_backend','native_light',
                          'supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.tenth_core.items() if self.ninth_core[k]!=v}==changes
                    and {k for k,v in self.tenth_web.items() if self.ninth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 10 core or web changes')
            spec = importlib.util.spec_from_file_location('tenth_editor',tenth/'management.py')
            self.tenth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.tenth_editor)
            require(self.tenth_editor.BETA_SERVICE and self.tenth_editor.BETA_REVISION==TENTH_REV,
                    'Wrong Beta 10 editor')

        self.eleventh = eleventh
        if eleventh is not None:
            require(tenth is not None,'Missing Beta 10 rollback kit')
            self.eleventh_core = kit.u.candidate_core(eleventh)
            self.eleventh_web = web_plan(kit,eleventh)
            info = json.loads((eleventh/'BETA.json').read_bytes())
            require(info['revision']==ELEVENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 11 lab' and self.eleventh_core.keys()==self.tenth_core.keys()
                    and self.eleventh_web.keys()==self.tenth_web.keys(), 'Wrong Beta 11 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light',
                          'supervised_runtime'))}
            require({k for k,v in self.eleventh_core.items() if self.tenth_core[k]!=v}==changes
                    and {k for k,v in self.eleventh_web.items() if self.tenth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 11 core or web changes')
            spec = importlib.util.spec_from_file_location('eleventh_editor',eleventh/'management.py')
            self.eleventh_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.eleventh_editor)
            require(self.eleventh_editor.BETA_SERVICE and self.eleventh_editor.BETA_REVISION==ELEVENTH_REV,
                    'Wrong Beta 11 editor')

        self.twelfth = twelfth
        if twelfth is not None:
            require(eleventh is not None,'Missing Beta 11 rollback kit')
            self.twelfth_core = kit.u.candidate_core(twelfth)
            self.twelfth_web = web_plan(kit,twelfth)
            info = json.loads((twelfth/'BETA.json').read_bytes())
            require(info['revision']==TWELFTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 12 lab' and self.twelfth_core.keys()==self.eleventh_core.keys()
                    and self.twelfth_web.keys()==self.eleventh_web.keys(), 'Wrong Beta 12 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light',
                          'native_backend'))}
            require({k for k,v in self.twelfth_core.items() if self.eleventh_core[k]!=v}==changes
                    and {k for k,v in self.twelfth_web.items() if self.eleventh_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 12 core or web changes')
            spec = importlib.util.spec_from_file_location('twelfth_editor',twelfth/'management.py')
            self.twelfth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.twelfth_editor)
            require(self.twelfth_editor.BETA_SERVICE and self.twelfth_editor.BETA_REVISION==TWELFTH_REV,
                    'Wrong Beta 12 editor')

        self.thirteenth = thirteenth
        if thirteenth is not None:
            require(twelfth is not None,'Missing Beta 12 rollback kit')
            self.thirteenth_core = kit.u.candidate_core(thirteenth)
            self.thirteenth_web = web_plan(kit,thirteenth)
            info = json.loads((thirteenth/'BETA.json').read_bytes())
            require(info['revision']==THIRTEENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 13 lab' and self.thirteenth_core.keys()==self.twelfth_core.keys()
                    and self.thirteenth_web.keys()==self.twelfth_web.keys(), 'Wrong Beta 13 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_light',
                          'native_echo','supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.thirteenth_core.items() if self.twelfth_core[k]!=v}==changes
                    and {k for k,v in self.thirteenth_web.items() if self.twelfth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 13 core or web changes')
            spec = importlib.util.spec_from_file_location('thirteenth_editor',thirteenth/'management.py')
            self.thirteenth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.thirteenth_editor)
            require(self.thirteenth_editor.BETA_SERVICE and self.thirteenth_editor.BETA_REVISION==THIRTEENTH_REV,
                    'Wrong Beta 13 editor')

        self.fourteenth = fourteenth
        if fourteenth is not None:
            require(thirteenth is not None,'Missing Beta 13 rollback kit')
            self.fourteenth_core = kit.u.candidate_core(fourteenth)
            self.fourteenth_web = web_plan(kit,fourteenth)
            info = json.loads((fourteenth/'BETA.json').read_bytes())
            require(info['revision']==FOURTEENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 14 lab' and self.fourteenth_core.keys()==self.thirteenth_core.keys()
                    and self.fourteenth_web.keys()==self.thirteenth_web.keys(), 'Wrong Beta 14 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_backend','supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.fourteenth_core.items() if self.thirteenth_core[k]!=v}==changes
                    and {k for k,v in self.fourteenth_web.items() if self.thirteenth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 14 core or web changes')
            spec = importlib.util.spec_from_file_location('fourteenth_editor',fourteenth/'management.py')
            self.fourteenth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.fourteenth_editor)
            require(self.fourteenth_editor.BETA_SERVICE and self.fourteenth_editor.BETA_REVISION==FOURTEENTH_REV,
                    'Wrong Beta 14 editor')

        self.fifteenth = fifteenth
        if fifteenth is not None:
            require(fourteenth is not None,'Missing Beta 14 rollback kit')
            self.fifteenth_core = kit.u.candidate_core(fifteenth)
            self.fifteenth_web = web_plan(kit,fifteenth)
            info = json.loads((fifteenth/'BETA.json').read_bytes())
            require(info['revision']==FIFTEENTH_REV and info['target']=='FreeBSD-15.1-amd64'
                    and info['channel']=='Beta 15 lab' and self.fifteenth_core.keys()==self.fourteenth_core.keys()
                    and self.fifteenth_web.keys()==self.fourteenth_web.keys(), 'Wrong Beta 15 build')
            changes = {'usr/local/etc/rc.d/adaptive_sqm',kit.u.BUNDLE_MANIFEST,
                       base+'overview.py',base+'management.py',
                       *(base+'contrib/experimental/'+name+'.py' for name in
                         ('native_backend','native_light','regulation_cycle','supervised_runtime','trusted_measurements'))}
            require({k for k,v in self.fifteenth_core.items() if self.fourteenth_core[k]!=v}==changes
                    and {k for k,v in self.fifteenth_web.items() if self.fourteenth_web[k]!=v}
                    ==allowed-{kit.u.UI_BASE+'/'+VIEWS+'logs.volt'},'Unexpected Beta 15 core or web changes')
            spec = importlib.util.spec_from_file_location('fifteenth_editor',fifteenth/'management.py')
            self.fifteenth_editor = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.fifteenth_editor)
            require(self.fifteenth_editor.BETA_SERVICE and self.fifteenth_editor.BETA_REVISION==FIFTEENTH_REV,
                    'Wrong Beta 15 editor')

    def seventh_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = SEVENTH_REV
        result = {**second, **self.seventh_core, u.INSTALL_METADATA:(self.seventh_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.seventh_web)
        return result

    def fifteenth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = FIFTEENTH_REV
        result = {**second, **self.fifteenth_core, u.INSTALL_METADATA:(self.fifteenth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.fifteenth_web)
        return result

    def fourteenth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = FOURTEENTH_REV
        result = {**second, **self.fourteenth_core, u.INSTALL_METADATA:(self.fourteenth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.fourteenth_web)
        return result

    def thirteenth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = THIRTEENTH_REV
        result = {**second, **self.thirteenth_core, u.INSTALL_METADATA:(self.thirteenth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.thirteenth_web)
        return result

    def twelfth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = TWELFTH_REV
        result = {**second, **self.twelfth_core, u.INSTALL_METADATA:(self.twelfth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.twelfth_web)
        return result

    def eleventh_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = ELEVENTH_REV
        result = {**second, **self.eleventh_core, u.INSTALL_METADATA:(self.eleventh_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.eleventh_web)
        return result

    def tenth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = TENTH_REV
        result = {**second, **self.tenth_core, u.INSTALL_METADATA:(self.tenth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.tenth_web)
        return result

    def ninth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = NINTH_REV
        result = {**second, **self.ninth_core, u.INSTALL_METADATA:(self.ninth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.ninth_web)
        return result

    def eighth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = EIGHTH_REV
        result = {**second, **self.eighth_core, u.INSTALL_METADATA:(self.eighth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.eighth_web)
        return result

    def sixth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = SIXTH_REV
        result = {**second, **self.sixth_core, u.INSTALL_METADATA:(self.sixth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.sixth_web)
        return result

    def fifth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = FIFTH_REV
        result = {**second, **self.fifth_core, u.INSTALL_METADATA:(self.fifth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.fifth_web)
        return result

    def fourth_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = FOURTH_REV
        result = {**second, **self.fourth_core, u.INSTALL_METADATA:(self.fourth_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.fourth_web)
        return result

    def third_plan(self, second):
        u = self.s.u
        meta = json.loads(second[u.INSTALL_METADATA][0])
        meta['source_commit'] = THIRD_REV
        result = {**second, **self.third_core, u.INSTALL_METADATA:(self.third_editor.editor_bytes(meta),0o600)}
        if u.UI_MANIFEST in second:
            result.update(self.third_web)
        return result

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
        switching = pending not in (None, s.marker(row))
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
            if pending is None or switching or now[rc]!=old[rc]:
                is_third = json.loads(now[key][0])['source_commit']==THIRD_REV
                require(not is_third or self.third is not None,'Beta 3 detected. Use beta2 before apply or RC40 rollback.')
                editor = self.third_editor if is_third else self.editor
                if json.loads(now[key][0])['source_commit']==FOURTH_REV:
                    require(self.fourth is not None,'Beta 4 detected. Use back3 first.')
                    editor = self.fourth_editor
                if json.loads(now[key][0])['source_commit']==FIFTH_REV:
                    require(self.fifth is not None,'Beta 5 detected. Use back4 first.')
                    editor = self.fifth_editor
                if json.loads(now[key][0])['source_commit']==FIFTEENTH_REV:
                    require(self.fifteenth is not None,'Beta 15 detected. Use back14 first.')
                    editor = self.fifteenth_editor
                if json.loads(now[key][0])['source_commit']==FOURTEENTH_REV:
                    require(self.fourteenth is not None,'Beta 14 detected. Use back13 first.')
                    editor = self.fourteenth_editor
                if json.loads(now[key][0])['source_commit']==THIRTEENTH_REV:
                    require(self.thirteenth is not None,'Beta 13 detected. Use back12 first.')
                    editor = self.thirteenth_editor
                if json.loads(now[key][0])['source_commit']==TWELFTH_REV:
                    require(self.twelfth is not None,'Beta 12 detected. Use back11 first.')
                    editor = self.twelfth_editor
                if json.loads(now[key][0])['source_commit']==ELEVENTH_REV:
                    require(self.eleventh is not None,'Beta 11 detected. Use back10 first.')
                    editor = self.eleventh_editor
                if json.loads(now[key][0])['source_commit']==TENTH_REV:
                    require(self.tenth is not None,'Beta 10 detected. Use back9 first.')
                    editor = self.tenth_editor
                if json.loads(now[key][0])['source_commit']==NINTH_REV:
                    require(self.ninth is not None,'Beta 9 detected. Use back8 first.')
                    editor = self.ninth_editor
                if json.loads(now[key][0])['source_commit']==EIGHTH_REV:
                    require(self.eighth is not None,'Beta 8 detected. Use back7 first.')
                    editor = self.eighth_editor
                if json.loads(now[key][0])['source_commit']==SEVENTH_REV:
                    require(self.seventh is not None,'Beta 7 detected. Use back6 first.')
                    editor = self.seventh_editor
                if json.loads(now[key][0])['source_commit']==SIXTH_REV:
                    require(self.sixth is not None,'Beta 6 detected. Use back5 first.')
                    editor = self.sixth_editor
                data,_,_ = editor.editor_context(root/s.STATE,root/rc,root/key)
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
        if self.fifteenth is not None and (pending is None or switching):
            pair = (self.fourteenth_plan(second),self.fifteenth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,fifteenth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 15 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),self.ninth_plan(second),self.tenth_plan(second),self.eleventh_plan(second),self.twelfth_plan(second),self.thirteenth_plan(second),*pair)
        elif self.fourteenth is not None and (pending is None or switching):
            pair = (self.thirteenth_plan(second),self.fourteenth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,fourteenth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 14 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),self.ninth_plan(second),self.tenth_plan(second),self.eleventh_plan(second),self.twelfth_plan(second),*pair)
        elif self.thirteenth is not None and (pending is None or switching):
            pair = (self.twelfth_plan(second),self.thirteenth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,thirteenth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 13 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),self.ninth_plan(second),self.tenth_plan(second),self.eleventh_plan(second),*pair)
        elif self.twelfth is not None and (pending is None or switching):
            pair = (self.eleventh_plan(second),self.twelfth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,twelfth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 12 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),self.ninth_plan(second),self.tenth_plan(second),*pair)
        elif self.eleventh is not None and (pending is None or switching):
            pair = (self.tenth_plan(second),self.eleventh_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,eleventh=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 11 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),self.ninth_plan(second),*pair)
        elif self.tenth is not None and (pending is None or switching):
            pair = (self.ninth_plan(second),self.tenth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,tenth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 10 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),self.eighth_plan(second),*pair)
        elif self.ninth is not None and (pending is None or switching):
            pair = (self.eighth_plan(second),self.ninth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,ninth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 9 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),self.seventh_plan(second),*pair)
        elif self.eighth is not None and (pending is None or switching):
            pair = (self.seventh_plan(second),self.eighth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,eighth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 8 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),self.sixth_plan(second),*pair)
        elif self.seventh is not None and (pending is None or switching):
            pair = (self.sixth_plan(second),self.seventh_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,seventh=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 7 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),self.fifth_plan(second),*pair)
        elif self.sixth is not None and (pending is None or switching):
            pair = (self.fifth_plan(second),self.sixth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,sixth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 6 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),self.fourth_plan(second),*pair)
        elif self.fifth is not None and (pending is None or switching):
            pair = (self.fourth_plan(second),self.fifth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,fifth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 5 transaction')
                choices = pair
            else:
                choices += (self.third_plan(second),*pair)
        elif self.fourth is not None and (pending is None or switching):
            pair = (self.third_plan(second),self.fourth_plan(second))
            if switching:
                require(pending==transition_marker(s,*pair,fourth=True) and len(edit['accepted'])==1,
                        'Unrelated Beta 4 transaction')
                choices = pair
            else:
                choices += pair
        elif switching:
            require(self.third is not None and pending==transition_marker(s,second,self.third_plan(second))
                    and len(edit['accepted'])==1,'Unrelated upgrade transaction')
            choices = (*choices[4:],self.third_plan(second))
        elif self.third is not None and pending is None:
            choices += (self.third_plan(second),)
        for name, value in now.items():
            require(any(value==plan[name] for plan in choices),'Unexpected drift: '+name)
        if pending is None:
            require(now in choices, 'Mixed installation without receipt')
        return row, pending, now, old, first, prior, previous_web, second

    def status(self):
        s = self.s
        _, pending, now, old, first, prior, previous_web, _ = self.inspect()
        require(pending is None, 'Interrupted switch. Check plan15, plan14, plan13, plan12, plan11, plan10, plan9, plan8, plan7, plan6, plan5, plan4 or plan3 before recovery.')
        builds = ((old,s.RC40,'RC40'), (first,s.REV,'Beta 1'), (prior,PREVIOUS_REV,'Beta 2'),
                  (previous_web,WEB_REV,'Beta 2 Web'))
        rev, channel = next(((rev, label) for plan,rev,label in builds if now==plan),
                            (REV,'Beta 2 Editor'))
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==THIRD_REV:
            rev, channel = THIRD_REV, 'Beta 3 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==FOURTH_REV:
            rev, channel = FOURTH_REV, 'Beta 4 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==FIFTH_REV:
            rev, channel = FIFTH_REV, 'Beta 5 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==SIXTH_REV:
            rev, channel = SIXTH_REV, 'Beta 6 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==FIFTEENTH_REV:
            rev, channel = FIFTEENTH_REV, 'Beta 15 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==FOURTEENTH_REV:
            rev, channel = FOURTEENTH_REV, 'Beta 14 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==THIRTEENTH_REV:
            rev, channel = THIRTEENTH_REV, 'Beta 13 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==TWELFTH_REV:
            rev, channel = TWELFTH_REV, 'Beta 12 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==ELEVENTH_REV:
            rev, channel = ELEVENTH_REV, 'Beta 11 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==TENTH_REV:
            rev, channel = TENTH_REV, 'Beta 10 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==NINTH_REV:
            rev, channel = NINTH_REV, 'Beta 9 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==EIGHTH_REV:
            rev, channel = EIGHTH_REV, 'Beta 8 lab'
        if rev==REV and json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==SEVENTH_REV:
            rev, channel = SEVENTH_REV, 'Beta 7 lab'
        if rev != s.RC40:
            s.entry.pinned_sources(self.root/s.u.BASE, os.geteuid())
        web = {FIFTEENTH_REV:'OPNsense', FOURTEENTH_REV:'OPNsense', THIRTEENTH_REV:'OPNsense', TWELFTH_REV:'OPNsense', ELEVENTH_REV:'OPNsense', TENTH_REV:'OPNsense', NINTH_REV:'OPNsense', EIGHTH_REV:'OPNsense', SEVENTH_REV:'OPNsense', SIXTH_REV:'OPNsense', FIFTH_REV:'OPNsense', FOURTH_REV:'OPNsense', THIRD_REV:'OPNsense', REV:'Editor', WEB_REV:'Beta 2'}.get(rev,'RC40') if s.u.UI_MANIFEST in now else 'absent'
        overview = 'cards-v2' if rev==THIRD_REV and web!='absent' else None
        if rev==FOURTH_REV and web!='absent':
            overview = 'cards-v3'
        if rev==FIFTH_REV and web!='absent':
            overview = 'cards-v4'
        if rev==SIXTH_REV and web!='absent':
            overview = 'cards-v5'
        if rev==FIFTEENTH_REV and web!='absent':
            overview = 'cards-v14'
        if rev==FOURTEENTH_REV and web!='absent':
            overview = 'cards-v13'
        if rev==THIRTEENTH_REV and web!='absent':
            overview = 'cards-v12'
        if rev==TWELFTH_REV and web!='absent':
            overview = 'cards-v11'
        if rev==ELEVENTH_REV and web!='absent':
            overview = 'cards-v10'
        if rev==TENTH_REV and web!='absent':
            overview = 'cards-v9'
        if rev==NINTH_REV and web!='absent':
            overview = 'cards-v8'
        if rev==EIGHTH_REV and web!='absent':
            overview = 'cards-v7'
        if rev==SEVENTH_REV and web!='absent':
            overview = 'cards-v6'
        if rev == REV and now.get(s.u.UI_MANIFEST)==self.web[s.u.UI_MANIFEST]:
            web = 'OPNsense'
            overview = 'cards-v2'
        elif rev == REV and now.get(s.u.UI_MANIFEST)==self.previous_manifests[CARDS_INDEX]:
            web = 'OPNsense'
            overview = 'cards'
        elif rev == REV and now.get(s.u.UI_MANIFEST)==self.previous_manifests[TABLE_INDEX]:
            web = 'OPNsense tables'
        cfg = s.mg.service_settings(now[s.u.RC][0])
        edit = json.loads(now[s.u.INSTALL_METADATA][0])['editor'] if rev in (REV,THIRD_REV,FOURTH_REV,FIFTH_REV,SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV) else None
        return dict(installed=rev, channel=channel, web=web,
                    overview=overview, profile=cfg['profile'],
                    settings_pending=bool(edit and len(edit['accepted'])==2),
                    settings_generation=edit['generation'] if edit else None,
                    candidate=rev if rev in (THIRD_REV,FOURTH_REV,FIFTH_REV,SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV) else REV, rc40_backup_verified=True, autostart=cfg['enable'])

    def backup(self, lease):
        """Export the verified installed files and OPNsense configuration outside Git."""
        s, root = self.s, self.root
        s.guard(root, lease, None)
        status = self.status()
        rev = status['installed']
        require(rev in (s.REV, REV, THIRD_REV, FOURTH_REV, FIFTH_REV, SIXTH_REV, SEVENTH_REV, EIGHTH_REV, NINTH_REV, TENTH_REV, ELEVENTH_REV, TWELFTH_REV, THIRTEENTH_REV, FOURTEENTH_REV, FIFTEENTH_REV) and not status['settings_pending'],
                'Expected settled Beta installation')
        number = {s.REV:1,REV:2,THIRD_REV:3,FOURTH_REV:4,FIFTH_REV:5,SIXTH_REV:6,SEVENTH_REV:7,EIGHTH_REV:8,NINTH_REV:9,TENTH_REV:10,ELEVENTH_REV:11,TWELFTH_REV:12,THIRTEENTH_REV:13,FOURTEENTH_REV:14,FIFTEENTH_REV:15}[rev]
        row, pending, now, _, first, *_ = self.inspect()
        require(pending is None and (now==first if number==1 else
                now[s.u.INSTALL_METADATA] and
                json.loads(now[s.u.INSTALL_METADATA][0])['source_commit']==rev and
                len(json.loads(now[s.u.INSTALL_METADATA][0])['editor']['accepted'])==1),
                'Incomplete Beta installation')
        now.update(s.current(root, s.PINS))
        now[s.BACKUP] = s.backup_value(row)
        xml = 'conf/config.xml'
        config = s.u.sqm.config_bytes(root/xml)
        files = {k:v for k,v in now.items() if v is not None}
        files[xml] = (config, 0o600)
        parent = (root/'root').lstat()
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.geteuid() and
                not parent.st_mode & 0o022,'Unsafe backup directory')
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
        digest = backup_hash(tmp)
        verify_restore(tmp, files)
        s.guard(root,lease,None)
        s.match(root,now)
        require(self.check_web()==(s.u.UI_MANIFEST in now) and
                config==s.u.sqm.config_bytes(root/xml),'Changed during backup')
        with (folder/'SHA256').open('x') as out:
            out.write(digest+'  '+target.name+'\n')
            out.flush()
            os.fsync(out.fileno())
        tmp.rename(target)
        s.u.sync_directory(folder)
        s.u.sync_directory(folder.parent)
        require(backup_hash(target)==digest,'Backup changed after verification')
        return dict(backup=str(target),sha256=digest,files=len(files),verified=True)

    def pair(self, second, fourth, fifth=False, sixth=False, seventh=False, eighth=False, ninth=False, tenth=False, eleventh=False, twelfth=False, thirteenth=False, fourteenth=False, fifteenth=False):
        if fifteenth:
            require(self.fifteenth is not None and not (fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth or thirteenth or fourteenth),'Missing or ambiguous Beta 15')
            return ((FOURTEENTH_REV,FIFTEENTH_REV),('back14','beta15'),
                    (self.fourteenth_plan(second),self.fifteenth_plan(second)))
        if fourteenth:
            require(self.fourteenth is not None and not (fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth or thirteenth),'Missing or ambiguous Beta 14')
            return ((THIRTEENTH_REV,FOURTEENTH_REV),('back13','beta14'),
                    (self.thirteenth_plan(second),self.fourteenth_plan(second)))
        if thirteenth:
            require(self.thirteenth is not None and not (fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth),'Missing or ambiguous Beta 13')
            return ((TWELFTH_REV,THIRTEENTH_REV),('back12','beta13'),
                    (self.twelfth_plan(second),self.thirteenth_plan(second)))
        if twelfth:
            require(self.twelfth is not None and not (fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh),'Missing or ambiguous Beta 12')
            return ((ELEVENTH_REV,TWELFTH_REV),('back11','beta12'),
                    (self.eleventh_plan(second),self.twelfth_plan(second)))
        if eleventh:
            require(self.eleventh is not None and not (fourth or fifth or sixth or seventh or eighth or ninth or tenth),'Missing or ambiguous Beta 11')
            return ((TENTH_REV,ELEVENTH_REV),('back10','beta11'),
                    (self.tenth_plan(second),self.eleventh_plan(second)))
        if tenth:
            require(self.tenth is not None and not (fourth or fifth or sixth or seventh or eighth or ninth),'Missing or ambiguous Beta 10')
            return ((NINTH_REV,TENTH_REV),('back9','beta10'),
                    (self.ninth_plan(second),self.tenth_plan(second)))
        if ninth:
            require(self.ninth is not None and not (fourth or fifth or sixth or seventh or eighth),'Missing or ambiguous Beta 9')
            return ((EIGHTH_REV,NINTH_REV),('back8','beta9'),
                    (self.eighth_plan(second),self.ninth_plan(second)))
        if eighth:
            require(self.eighth is not None and not (fourth or fifth or sixth or seventh),'Missing or ambiguous Beta 8')
            return ((SEVENTH_REV,EIGHTH_REV),('back7','beta8'),
                    (self.seventh_plan(second),self.eighth_plan(second)))
        if seventh:
            require(self.seventh is not None and not (fourth or fifth or sixth),'Missing or ambiguous Beta 7')
            return ((SIXTH_REV,SEVENTH_REV),('back6','beta7'),
                    (self.sixth_plan(second),self.seventh_plan(second)))
        if sixth:
            require(self.sixth is not None and not (fourth or fifth),'Missing or ambiguous Beta 6')
            return ((FIFTH_REV,SIXTH_REV),('back5','beta6'),
                    (self.fifth_plan(second),self.sixth_plan(second)))
        if fifth:
            require(self.fifth is not None and not fourth,'Missing or ambiguous Beta 5')
            return ((FOURTH_REV,FIFTH_REV),('back4','beta5'),
                    (self.fourth_plan(second),self.fifth_plan(second)))
        require(self.third is not None,'Missing Beta 3')
        if fourth:
            require(self.fourth is not None,'Missing Beta 4')
            return ((THIRD_REV,FOURTH_REV),('back3','beta4'),
                    (self.third_plan(second),self.fourth_plan(second)))
        return (REV,THIRD_REV),('beta2','beta3'),(second,self.third_plan(second))

    def preview(self, *, fourth=False, fifth=False, sixth=False, seventh=False, eighth=False, ninth=False, tenth=False, eleventh=False, twelfth=False, thirteenth=False, fourteenth=False, fifteenth=False):
        """Read only. No native observation, lock, backup, stop or service start."""
        s = self.s
        _, pending, now, _, _, _, _, second = self.inspect()
        versions,actions,plans = self.pair(second,fourth,fifth,sixth,seventh,eighth,ninth,tenth,eleventh,twelfth,thirteenth,fourteenth,fifteenth)
        if pending is not None:
            require(pending==transition_marker(s,*plans,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth,fifteenth=fifteenth),'Pending unrelated migration')
            return dict(read_only=True,interrupted=True,recovery=actions[0],service_started=False)
        status = self.status()
        require(status['installed'] in versions and not status['settings_pending'],
                'Expected settled editor pair')
        index = 1-versions.index(status['installed'])
        changed = sorted(k for k in now if now[k]!=plans[index][k])
        require(not set(changed).intersection((s.u.RC,s.LIGHT,s.WORKER)), 'Unexpected editor inventory')
        return dict(status,read_only=True,interrupted=False,requires_stopped_service=True,
                    target=versions[index],action=actions[index],
                    changed_files=changed,automatic_backup=True)

    def transition(self, action, lease, proof, *, identity=None):
        """A cut may only recover the older member of the exact recorded pair."""
        s, root = self.s, self.root
        row, pending, now, _, _, _, _, second = self.inspect()
        fifteenth = action in ('beta15','back14')
        fourteenth = action in ('beta14','back13')
        thirteenth = action in ('beta13','back12')
        twelfth = action in ('beta12','back11')
        eleventh = action in ('beta11','back10')
        tenth = action in ('beta10','back9')
        ninth = action in ('beta9','back8')
        eighth = action in ('beta8','back7')
        seventh = action in ('beta7','back6')
        sixth = action in ('beta6','back5')
        fifth = action in ('beta5','back4')
        fourth = action in ('beta4','back3')
        versions,actions,plans = self.pair(second,fourth,fifth,sixth,seventh,eighth,ninth,tenth,eleventh,twelfth,thirteenth,fourteenth,fifteenth)
        require(action in actions,'Unknown editor switch')
        receipt = transition_marker(s,*plans,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth,fifteenth=fifteenth)
        s.guard(root,lease,pending)
        require(pending is None or (pending==receipt and action==actions[0]),
                'Interrupted switch. Use '+actions[0]+' for editor recovery.')
        index = actions.index(action)
        target = plans[index]
        backup = {}
        if pending is None:
            status = self.status()
            require(status['installed'] in versions and not status['settings_pending'],
                    'Expected settled editor pair')
            if status['installed']==versions[index]:
                return {}
            proof()
            config = s.u.sqm.config_bytes(root/'conf/config.xml') if fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth or thirteenth or fourteenth or fifteenth else None
            backup = self.backup(lease)
            proof()
            if fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth or thirteenth or fourteenth or fifteenth:
                require(config==s.u.sqm.config_bytes(root/'conf/config.xml'),'Configuration changed during switch')
            require(backup_hash(Path(backup['backup']))==backup['sha256'],
                    'Backup changed before switch')
        def verify_inputs():
            if identity is not None:
                identity()
            if (fourth or fifth or sixth or seventh or eighth or ninth or tenth or eleventh or twelfth or thirteenth or fourteenth or fifteenth) and pending is None:
                require(config==s.u.sqm.config_bytes(root/'conf/config.xml') and
                        backup_hash(Path(backup['backup']))==backup['sha256'],
                        'Configuration or backup changed during switch')
        verify_inputs()
        self.validate_switch(row,now,lease,pending)
        if pending is None:
            s.u.save(root/s.MARKER,receipt)
        try:
            self.write_switch(row,now,target,lease,receipt,verify_inputs)
        except Exception:
            if pending is None and s.u.existing(root/s.MARKER)==receipt:
                partial = s.current(root,now)
                require(all(v in (now[k],target[k]) for k,v in partial.items()),
                        'Unexpected drift during editor recovery')
                self.write_switch(row,partial,now,lease,receipt)
            raise
        return backup

    def validate_switch(self,row,plan,lease,receipt):
        s, root = self.s, self.root
        s.guard(root,lease,receipt)
        require(self.check_web()==(s.u.UI_MANIFEST in plan) and s.read_backup(root)==row,
                'Web installation or migration backup changed')
        s.plans(root,row)
        s.match(root,plan)

    def write_switch(self,row,source,target,lease,receipt,identity=None):
        s, root = self.s, self.root
        # The rc file, worker, binding, identity and original RC40 backup never move.
        for key in sorted(source,key=lambda k:k==s.u.INSTALL_METADATA):
            if source[key]==target[key]:
                continue
            require(key not in (s.u.RC,s.LIGHT,s.WORKER) and target[key] is not None,
                    'Unexpected editor inventory')
            s.guard(root,lease,receipt,full=False)
            s.u.check_destination(root,key)
            require(s.u.existing(root/key)==source[key],'Changed during switch: '+key)
            s.u.save(root/key,target[key])
            require(s.u.existing(root/key)==target[key],'Readback failed: '+key)
        self.validate_switch(row,target,lease,receipt)
        s.entry.pinned_sources(root/s.u.BASE,os.geteuid())
        if identity is not None:
            identity()
        s.guard(root,lease,receipt)
        s.u.remove(root/s.MARKER)

    def change(self, action, lease, proof):
        s, root = self.s, self.root
        row, pending, now, old, first, prior, previous_web, second = self.inspect()
        s.guard(root, lease, pending)
        require(self.fifteenth is None or now!=self.fifteenth_plan(second),'Return to Beta 14 first with back14')
        require(self.fourteenth is None or now!=self.fourteenth_plan(second),'Return to Beta 13 first with back13')
        require(self.thirteenth is None or now!=self.thirteenth_plan(second),'Return to Beta 12 first with back12')
        require(self.twelfth is None or now!=self.twelfth_plan(second),'Return to Beta 11 first with back11')
        require(self.eleventh is None or now!=self.eleventh_plan(second),'Return to Beta 10 first with back10')
        require(self.tenth is None or now!=self.tenth_plan(second),'Return to Beta 9 first with back9')
        require(self.ninth is None or now!=self.ninth_plan(second),'Return to Beta 8 first with back8')
        require(self.eighth is None or now!=self.eighth_plan(second),'Return to Beta 7 first with back7')
        require(self.seventh is None or now!=self.seventh_plan(second),'Return to Beta 6 first with back6')
        require(self.sixth is None or now!=self.sixth_plan(second),'Return to Beta 5 first with back5')
        require(self.fifth is None or now!=self.fifth_plan(second),'Return to Beta 4 first with back4')
        require(self.fourth is None or now!=self.fourth_plan(second),'Return to Beta 3 first with back3')
        require(pending in (None,s.marker(row)) and
                (self.third is None or now!=self.third_plan(second)), 'Return to Beta 2 first with beta2')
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


def require_native(s):
    require(os.geteuid() == 0 and platform.system() == 'FreeBSD' and platform.machine() == 'amd64'
            and platform.release().startswith('15.1-RELEASE') and
            Path('/usr/local/sbin/opnsense-version').is_file(), 'Requires OPNsense FreeBSD 15.1 amd64')
    s.native_backend.native_preflight()


def signed_health(tree,state):
    # The migration kit predates later compact metrics layouts. Do not
    # mix its modules with the version that decodes the live status.
    code="""import json,sys
sys.path.insert(0,sys.argv[1])
import adaptive_sqm
print(json.dumps(adaptive_sqm.runtime_health(sys.argv[2])))"""
    return json.loads(subprocess.check_output([*PYTHON,'-c',code,tree,state],timeout=10))


def live(action, manager):
    s = manager.s
    require_native(s)
    if action in ('plan3','plan4','plan5','plan6','plan7','plan8','plan9','plan10','plan11','plan12','plan13','plan14','plan15'):
        return manager.preview(fourth=action=='plan4',fifth=action=='plan5',sixth=action=='plan6',seventh=action=='plan7',eighth=action=='plan8',ninth=action=='plan9',tenth=action=='plan10',eleventh=action=='plan11',twelfth=action=='plan12',thirteenth=action=='plan13',fourteenth=action=='plan14',fifteenth=action=='plan15')
    if action == 'backup':
        with s.acceptance.stopped_lease() as lease:
            return manager.backup(lease)
    if action == 'migrate':
        return s.run('apply')
    if action in ('apply','rollback','beta2','beta3','beta4','back3','beta5','back4','beta6','back5','beta7','back6','beta8','back7','beta9','back8','beta10','back9','beta11','back10','beta12','back11','beta13','back12','beta14','back13','beta15','back14'):
        with s.acceptance.stopped_lease() as lease:
            backup = {}
            if action == 'rollback':
                manager.change(action, lease, None)
            else:
                with s.launch_identity.authorized_identity() as (_,_,verify):
                    baseline = []
                    def proof():
                        verify()
                        before = s.acceptance.stopped_observation(lease)
                        require(before['ok'] and s.u.sqm.BINDING is not None and
                                s.acceptance.stopped_observation(lease) == before, 'Unstable native shaper')
                        if not baseline:
                            baseline.append(before)
                        require(before==baseline[0],'Shaper changed during backup')
                        verify()
                    if action in ('beta2','beta3','beta4','back3','beta5','back4','beta6','back5','beta7','back6','beta8','back7','beta9','back8','beta10','back9','beta11','back10','beta12','back11','beta13','back12','beta14','back13','beta15','back14'):
                        backup = manager.transition(action,lease,proof,identity=verify)
                    else:
                        manager.change(action, lease, proof)
            return dict(manager.status(), service_started=False, **backup)
    if not os.path.lexists(manager.root/s.BACKUP):
        require(action in ('check','status','verify'), 'No migration backup')
        return s.run('check')
    info = manager.status()
    rev = info['installed']
    if action in ('check','status','verify'):
        if rev==FIFTEENTH_REV:
            health=signed_health(manager.fifteenth,manager.root/s.STATE)
        elif rev==FOURTEENTH_REV:
            health=signed_health(manager.fourteenth,manager.root/s.STATE)
        elif rev==THIRTEENTH_REV:
            health=signed_health(manager.thirteenth,manager.root/s.STATE)
        elif rev==TWELFTH_REV:
            health=signed_health(manager.twelfth,manager.root/s.STATE)
        elif rev==ELEVENTH_REV:
            health=signed_health(manager.eleventh,manager.root/s.STATE)
        elif rev==TENTH_REV:
            health=signed_health(manager.tenth,manager.root/s.STATE)
        elif rev==NINTH_REV:
            health=signed_health(manager.ninth,manager.root/s.STATE)
        elif rev==EIGHTH_REV:
            health=signed_health(manager.eighth,manager.root/s.STATE)
        elif rev==SEVENTH_REV:
            health=signed_health(manager.seventh,manager.root/s.STATE)
        else:
            health = {} if rev == s.RC40 else s.u.sqm.runtime_health(manager.root/s.STATE)
        return dict(info, ready=health.get('ready'), phase=health.get('phase'),
                    health_state=health.get('state'),wait_reason=health.get('wait_reason'),read_only=True)
    require(rev != s.RC40, 'Requires installed Beta')
    if action == 'fast':
        tree = {FIFTEENTH_REV:manager.fifteenth,FOURTEENTH_REV:manager.fourteenth,THIRTEENTH_REV:manager.thirteenth,TWELFTH_REV:manager.twelfth,ELEVENTH_REV:manager.eleventh,TENTH_REV:manager.tenth,NINTH_REV:manager.ninth,EIGHTH_REV:manager.eighth,SEVENTH_REV:manager.seventh,SIXTH_REV:manager.sixth,FIFTH_REV:manager.fifth,FOURTH_REV:manager.fourth,THIRD_REV:manager.third,REV:manager.tree, WEB_REV:manager.web_tree, PREVIOUS_REV:manager.previous, s.REV:s.BETA}[rev]
        script = tree/'scripts/native_light_policy.py'
        subprocess.run([*PYTHON, '-c',
                        'import runpy,sys; sys.argv.pop(0); sys.path.insert(0,"scripts"); '
                        'runpy.run_path(sys.argv[0],run_name="__main__")',
                        script,'--enable-fast'], cwd=tree,check=True)
        return
    if action in ('monitor','check2','check3','check4','check5','check6','check7','check8','check9','check10','check11','check12','check13','check14','check15'):
        # switch keeps its private reference. Decode current telemetry using the checkout.
        sys.modules.pop("adaptive_sqm",None)
        sys.path[:0] = [str(HERE), str(ROOT/'scripts')]
        import monitor
        import native_trial_report
        if action!='monitor':
            return monitor.editor_check(native_trial_report,manager,{'check2':REV,'check3':THIRD_REV,'check4':FOURTH_REV,'check5':FIFTH_REV,'check6':SIXTH_REV,'check7':SEVENTH_REV,'check8':EIGHTH_REV,'check9':NINTH_REV,'check10':TENTH_REV,'check11':ELEVENTH_REV,'check12':TWELFTH_REV,'check13':THIRTEENTH_REV,'check14':FOURTEENTH_REV,'check15':FIFTEENTH_REV}[action])
        return dict(monitor.measure(native_trial_report, rev), installed=rev)
    flags = ['--brief'] if action == 'report' else ['--watch-hours','1','--watch-progress']
    subprocess.run([*PYTHON, ROOT/'scripts/native_trial_report.py','--expect-commit',rev,*flags],check=True)


TIMING = '''import json
from pathlib import Path
import sys
import time

if not sys.platform.startswith('freebsd') or not sys.flags.isolated or not sys.flags.no_site:
    raise SystemExit('FreeBSD -I -S only')
sys.path.insert(0,str(Path.cwd()/'rust/beta'))
import accept

runtime=accept.runtime
ready=runtime.ready
times=[]


def timed(parent,capsicum):
    start=time.monotonic_ns()
    try:
        ready(parent,capsicum)
    except Exception as exc:
        print(json.dumps(dict(launch=len(times)+1,error=type(exc).__name__,
                              elapsed_ms=(time.monotonic_ns()-start)/1e6)),flush=True)
        raise
    times.append(round((time.monotonic_ns()-start)/1e6,3))


runtime.ready=timed
accept.main()
print(json.dumps(dict(ready_ms=times,launches=len(times),max_ms=max(times))))
'''


def load_sixth(work, verify_signature):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta6-lab.tar.gz'
    if verify_signature:
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta6-lab.sig',
                        folder/'Beta6-lab.pem',SIXTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'sixth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,SIXTH,'AdaptiveSQM-Beta')


def load_seventh(work, verify_signature):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta7-lab.tar.gz'
    if verify_signature:
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta7-lab.sig',
                        folder/'Beta7-lab.pem',SEVENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'seventh'
    target.mkdir(mode=0o700)
    return unpack(target,archive,SEVENTH,'AdaptiveSQM-Beta')


def offline_seven(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,SEVENTH_REV,7,action=='test7')


def offline_six(tree,action):
    return offline_lab(tree,SIXTH_REV,6,action=='test6')


def offline_lab(tree,revision,number,smoke):
    folder=HERE/'download'
    info=json.loads((tree/'BETA.json').read_bytes())
    require(info['revision']==revision and info['channel']==f'Beta {number} lab','Wrong lab revision')
    # Run only the signed rc guard in a shell function with synthetic settings.
    # No rc.subr, machine configuration, daemon code or network access.
    rc=(tree/'contrib/freebsd/adaptive_sqm').read_text()
    guard=rc.index('    if [ "$adaptive_sqm_configured_enable"')
    fragment=rc[guard:rc.index('    fi',guard)+6]
    for enable,python,expected in [('YES','/usr/local/bin/python3',1),('NO','/other',1),
                                    ('','/usr/local/bin/python3',1),('NO','/usr/local/bin/python3',0)]:
        result=subprocess.run(['/bin/sh','-c','guard() {\n'+fragment+'\n}\nguard'],
            env={'adaptive_sqm_configured_enable':enable,'adaptive_sqm_python':python},
            stderr=subprocess.DEVNULL)
        require(result.returncode==expected,'Unexpected manual startup gate')
    if smoke:
        require(sys.platform.startswith('freebsd') and os.geteuid()==0,'FreeBSD lab only')
        subprocess.run(['/bin/sh',tree/'rust/beta/smoke.sh'],check=True)
        subprocess.run([*PYTHON,tree/'rust/beta/transaction.py','--rehearse',
                        folder/f'AdaptiveSQM-Beta{number-1}-lab.tar.gz'],check=True)
    return dict(offline=True,revision=revision,manual_start_guard=True,smoke=smoke)


def load_eighth(work,verify_signature):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta8-lab.tar.gz'
    if verify_signature:
        subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta8-lab.sig',
                        folder/'Beta8-lab.pem',EIGHTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'eighth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,EIGHTH,'AdaptiveSQM-Beta')


def offline_eight(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,EIGHTH_REV,8,action=='test8')


def load_ninth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta9-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta9-lab.sig',
                    folder/'Beta9-lab.pem',NINTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'ninth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,NINTH,'AdaptiveSQM-Beta')


def offline_nine(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,NINTH_REV,9,action=='test9')


def load_tenth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta10-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta10-lab.sig',
                    folder/'Beta10-lab.pem',TENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'tenth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,TENTH,'AdaptiveSQM-Beta')


def offline_ten(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,TENTH_REV,10,action=='test10')


def load_eleventh(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta11-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta11-lab.sig',
                    folder/'Beta11-lab.pem',ELEVENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'eleventh'
    target.mkdir(mode=0o700)
    return unpack(target,archive,ELEVENTH,'AdaptiveSQM-Beta')


def offline_eleven(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,ELEVENTH_REV,11,action=='test11')


def load_twelfth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta12-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta12-lab.sig',
                    folder/'Beta12-lab.pem',TWELFTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'twelfth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,TWELFTH,'AdaptiveSQM-Beta')


def offline_twelve(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta12","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,TWELFTH_REV,12,action=='test12')


def load_thirteenth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta13-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta13-lab.sig',
                    folder/'Beta13-lab.pem',THIRTEENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'thirteenth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,THIRTEENTH,'AdaptiveSQM-Beta')


def offline_thirteen(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta13","test_beta12","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,THIRTEENTH_REV,13,action=='test13')


def load_fourteenth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta14-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta14-lab.sig',
                    folder/'Beta14-lab.pem',FOURTEENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'fourteenth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,FOURTEENTH,'AdaptiveSQM-Beta')


def offline_fourteen(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta14","test_beta13","test_beta12","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,FOURTEENTH_REV,14,action=='test14')


def load_fifteenth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta15-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta15-lab.sig',
                    folder/'Beta15-lab.pem',FIFTEENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'fifteenth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,FIFTEENTH,'AdaptiveSQM-Beta')


def offline_fifteen(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta15","test_beta14_guards","test_beta14","test_beta13","test_beta12","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,FIFTEENTH_REV,15,action=='test15')


def load_sixteenth(work):
    folder=HERE/'download'
    archive='AdaptiveSQM-Beta16-lab.tar.gz'
    subprocess.run(['/bin/sh',HERE/'verify_lab.sh',folder/archive,folder/'Beta16-lab.sig',
                    folder/'Beta16-lab.pem',SIXTEENTH_PEM],check=True,stdout=subprocess.DEVNULL)
    target=work/'sixteenth'
    target.mkdir(mode=0o700)
    return unpack(target,archive,SIXTEENTH,'AdaptiveSQM-Beta')


def offline_sixteen(tree,action):
    subprocess.run([*PYTHON,'-c',
        'import sys,unittest; sys.path[:0]=["tests","."]; unittest.main(module=None,argv=["","test_beta16","test_beta15","test_beta14_guards","test_beta14","test_beta13","test_beta12","test_beta11","test_beta10","test_beta9","test_beta8","test_beta7"])'],
        cwd=tree,check=True)
    return offline_lab(tree,SIXTEENTH_REV,16,action=='test16')


def main(action):
    if action in ('test16','selftest16'):
        with tempfile.TemporaryDirectory(dir=ROOT,prefix='.asqm-') as name:
            print(json.dumps(offline_sixteen(load_sixteenth(Path(name)),action)))
        return
    require(action in ('check','status','verify','monitor','report','watch','selftest','test',
                       'apply','rollback','migrate','fast','backup','beta2','beta3','test3','selftest3','plan3','check2','check3',
                       'beta4','back3','test4','selftest4','plan4','check4','timing4',
                       'beta5','back4','test5','selftest5','plan5','check5','timing5',
                       'beta6','back5','plan6','check6','test6','selftest6','timing6',
                       'beta7','back6','plan7','check7','test7','selftest7',
                       'beta8','back7','plan8','check8','test8','selftest8',
                       'beta9','back8','plan9','check9','test9','selftest9',
                       'beta10','back9','plan10','check10','test10','selftest10',
                       'beta11','back10','plan11','check11','test11','selftest11',
                       'beta12','back11','plan12','check12','test12','selftest12',
                       'beta13','back12','plan13','check13','test13','selftest13',
                       'beta14','back13','plan14','check14','test14','selftest14',
                       'beta15','back14','plan15','check15','test15','selftest15'), 'Use sh beta.sh help')
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.asqm-') as name:
        work = Path(name)
        kit = unpack(work, 'ASQM-switch.tar.gz', KIT, 'ASQM-switch')
        (work/'prior').mkdir(mode=0o700)
        previous = unpack(work/'prior', 'Beta2.tar.gz', PREVIOUS, 'AdaptiveSQM-Beta')
        (work/'web').mkdir(mode=0o700)
        web_tree = unpack(work/'web','Beta2-web.tar.gz', WEB, 'AdaptiveSQM-Beta')
        second = unpack(work, 'Beta2-editor.tar.gz', SECOND, 'AdaptiveSQM-Beta')
        offline = action in ('test','selftest','test3','selftest3','test4','selftest4','test5','selftest5','test6','selftest6','test7','selftest7','test8','selftest8','test9','selftest9','test10','selftest10','test11','selftest11','test12','selftest12','test13','selftest13','test14','selftest14','test15','selftest15')
        fifteenth = None
        if action in ('beta15','back14','plan15','test15','selftest15','selftest','test'):
            fifteenth = load_fifteenth(work)
        fourteenth = None
        if fifteenth is not None or action in ('beta14','back13','plan14','test14','selftest14','selftest','test'):
            fourteenth = load_fourteenth(work)
        thirteenth = None
        if fourteenth is not None or action in ('beta13','back12','plan13','test13','selftest13','selftest','test'):
            thirteenth = load_thirteenth(work)
        twelfth = None
        if thirteenth is not None or action in ('beta12','back11','plan12','test12','selftest12','selftest','test'):
            twelfth = load_twelfth(work)
        eleventh = None
        if twelfth is not None or action in ('beta11','back10','plan11','test11','selftest11','selftest','test'):
            eleventh = load_eleventh(work)
        tenth = None
        if eleventh is not None or action in ('beta10','back9','plan10','test10','selftest10','selftest','test'):
            tenth = load_tenth(work)
        ninth = None
        if tenth is not None or action in ('beta9','back8','plan9','test9','selftest9','selftest','test'):
            ninth = load_ninth(work)
        eighth = None
        if ninth is not None or action in ('beta8','back7','plan8','test8','selftest8','selftest','test'):
            eighth = load_eighth(work,True)
        seventh = None
        if eighth is not None or action in ('beta7','back6','plan7','test7','selftest7','selftest','test'):
            seventh = load_seventh(work,action!='back6')
        sixth = None
        if seventh is not None or action in ('beta6','back5','plan6','test6','selftest6','timing6','selftest','test'):
            sixth = load_sixth(work,action!='back5')
        fifth = None
        if sixth is not None or action in ('beta5','back4','plan5','test5','selftest5','timing5','selftest','test'):
            # Recovery must still work if the detached signature of the
            # departing version is lost. Both archive digests remain mandatory.
            fifth = load_fifth(work,action!='back4')
        fourth = None
        if fifth is not None or action in ('beta4','back3','test4','selftest4','plan4','selftest','test','timing4'):
            fourth = load_fourth(work,action!='back3')
        if action in ('timing4','timing5','timing6'):
            # Run only the verified lab acceptance suite with virtual measurements.
            subprocess.run([*PYTHON,'-c',TIMING],cwd={'timing6':sixth,'timing5':fifth,'timing4':fourth}[action],check=True)
            return dict(offline=True)
        third = None
        if offline or fourth is not None or action in ('plan3','beta3','beta2'):
            third = load_third(work,action!='beta2')
        if offline:
            subprocess.run([*PYTHON, HERE/'test_manage.py', kit, second, previous, web_tree,third,action,*([fourth] if fourth else []),*([fifth] if fifth else []),*([sixth] if sixth else []),*([seventh] if seventh else []),*([eighth] if eighth else []),*([ninth] if ninth else []),*([tenth] if tenth else []),*([eleventh] if eleventh else []),*([twelfth] if twelfth else []),*([thirteenth] if thirteenth else []),*([fourteenth] if fourteenth else []),*([fifteenth] if fifteenth else [])],check=True)
            if action in ('test15','selftest15'):
                return offline_fifteen(fifteenth,action)
            if action in ('test14','selftest14'):
                return offline_fourteen(fourteenth,action)
            if action in ('test13','selftest13'):
                return offline_thirteen(thirteenth,action)
            if action in ('test12','selftest12'):
                return offline_twelve(twelfth,action)
            if action in ('test11','selftest11'):
                return offline_eleven(eleventh,action)
            if action in ('test10','selftest10'):
                return offline_ten(tenth,action)
            if action in ('test9','selftest9'):
                return offline_nine(ninth,action)
            if action in ('test8','selftest8'):
                return offline_eight(eighth,action)
            if action in ('test7','selftest7'):
                return offline_seven(seventh,action)
            if action in ('test6','selftest6'):
                return offline_six(sixth,action)
            if action == 'test':
                subprocess.run(['/bin/sh',second/'rust/beta/smoke.sh'],check=True)
            if action=='test3':
                subprocess.run(['/bin/sh',third/'rust/beta/smoke.sh'],check=True)
            if action=='test5':
                subprocess.run(['/bin/sh',fifth/'rust/beta/smoke.sh'],check=True)
            if action=='test4':
                subprocess.run(['/bin/sh',fourth/'rust/beta/smoke.sh'],check=True)
            return dict(offline=True)
        sys.path.insert(0,str(kit))
        import switch
        # A missing future candidate must not disable Beta 2 monitoring or RC40 rollback.
        if third is None and action in ('check','status','verify','monitor','report','watch','fast','backup','check2','check3','check4','check5','check6','check7','check8','check9','check10','check11','check12','check13','check14','check15'):
            require_native(switch)
            meta = switch.u.existing(Path('/')/switch.u.INSTALL_METADATA)
            revision = json.loads(meta[0]).get('source_commit') if meta else None
            if revision==FIFTEENTH_REV:
                fifteenth = load_fifteenth(work)
            if revision in (FOURTEENTH_REV,FIFTEENTH_REV):
                fourteenth = load_fourteenth(work)
            if revision in (THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                thirteenth = load_thirteenth(work)
            if revision in (TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                twelfth = load_twelfth(work)
            if revision in (ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                eleventh = load_eleventh(work)
            if revision in (TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                tenth = load_tenth(work)
            if revision in (NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                ninth = load_ninth(work)
            if revision in (EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                eighth = load_eighth(work,False)
            if revision in (SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                seventh = load_seventh(work,False)
            if revision in (SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                sixth = load_sixth(work,False)
            if revision in (FIFTH_REV,SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                fifth = load_fifth(work,False)
            if revision in (FOURTH_REV,FIFTH_REV,SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                fourth = load_fourth(work,False)
            if revision in (THIRD_REV,FOURTH_REV,FIFTH_REV,SIXTH_REV,SEVENTH_REV,EIGHTH_REV,NINTH_REV,TENTH_REV,ELEVENTH_REV,TWELFTH_REV,THIRTEENTH_REV,FOURTEENTH_REV,FIFTEENTH_REV):
                third = load_third(work,False)
        return live(action, Manager(switch, second, previous, web_tree, third=third, fourth=fourth, fifth=fifth, sixth=sixth, seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth,fifteenth=fifteenth))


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

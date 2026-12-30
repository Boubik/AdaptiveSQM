"""CI only. Compare the archived web deployment and rollback to Git objects."""
import hashlib
import io
import subprocess
import tarfile

from manage import HERE, ROOT, KIT, SECOND, REV, PLUGIN, require

RC40 = 'c98136405703e1143b73c82d2af09733ad257f20'
BASE = 'contrib/opnsense/'
VIEWS = BASE+'mvc/app/views/OPNsense/AdaptiveSQM/'


def git(rev, path):
    return subprocess.check_output(['git','show',rev+':'+path],cwd=ROOT)


def read(name, digest, prefix):
    raw = (HERE/'download'/name).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==digest,'Unexpected archive')
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        return {item.name[len(prefix):]:archive.extractfile(item).read()
                for item in archive if item.isfile() and item.name.startswith(prefix)}


def verify():
    first = read('ASQM-switch.tar.gz',KIT,'ASQM-switch/AdaptiveSQM-Beta/')
    web = read('Beta2-editor.tar.gz',SECOND,'AdaptiveSQM-Beta/')
    paths = set(subprocess.check_output(['git','ls-tree','-r','--name-only',RC40,BASE],
                                       cwd=ROOT,text=True).splitlines())
    for source in (first,web):
        require(paths=={p for p in source if p.startswith(BASE)},'Changed web inventory')
    require({BASE+k for k in PLUGIN}=={VIEWS+'index.volt',VIEWS+'settings.volt'},
            'Unexpected plugin inventory')
    for key,(path,digest) in PLUGIN.items():
        require(hashlib.sha256(path.read_bytes()).hexdigest()==digest,'Plugin mismatch '+key)
    for path in paths:
        original = web['rust/beta/rc40-index.volt'] if path==VIEWS+'index.volt' else first[path]
        require(original==git(RC40,path),'Rollback mismatch '+path)
        src = 'rust/beta/settings.volt' if path==VIEWS+'settings.volt' else path
        require(web[path]==git(REV,src),'Web build mismatch '+path)
        if path not in (VIEWS+'index.volt',VIEWS+'settings.volt'):
            require(original==web[path],'Requires separate activation review '+path)
    require(web['management.py']==git(REV,'management.py').replace(
        b'BETA_SERVICE = False',b'BETA_SERVICE = True').replace(
        b'BETA_REVISION = None',f'BETA_REVISION = "{REV}"'.encode()),'Management bridge mismatch')
    require(web['overview.py']==git(REV,'overview.py').replace(
        b'BETA_BUILD = None',f'BETA_BUILD = "{REV[:12]}"'.encode()),'Build marker mismatch')
    print(f'Verified {len(paths)} UI files in both directions and both Python entry points')


if __name__=='__main__':
    verify()

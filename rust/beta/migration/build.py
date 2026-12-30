"""Build the standalone SSH kit from the frozen lab package and RC40 Git tree."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RC = 'c98136405703e1143b73c82d2af09733ad257f20'
ARCHIVE = 'f3397f618fee66ceeccf1ac6437c644b262b60a8b245e771a401706275f92a96'
EXPORT = '''
import upgrade as u, json, pathlib, sys
dest=pathlib.Path(sys.argv[1])
for path, (data, mode) in u.candidate_core(u.SOURCE).items():
    target=dest/path
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(data)
    target.chmod(mode)
'''


def build(out):
    data = (HERE.parent/'download/AdaptiveSQM-Beta.tar.gz').read_bytes()
    if hashlib.sha256(data).hexdigest() != ARCHIVE:
        raise ValueError('Unexpected trial archive')
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)/'ASQM-switch'
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(root, filter='data')
        old = Path(work)/'source'
        src = subprocess.check_output(['git','archive',RC],cwd=REPO)
        with tarfile.open(fileobj=io.BytesIO(src)) as tar:
            tar.extractall(old, filter='data')
        subprocess.run([sys.executable,'-E','-s','-B','-c',EXPORT,str(root/'RC40')],cwd=old,check=True)
        for name in ('switch.py','test_switch.py','README.md','beta.sh'):
            (root/name).write_bytes((HERE/name).read_bytes())
        script=root/"switch.py"
        files={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
               for p in root.rglob("*") if p.is_file() and p!=script}
        digest=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
        script.write_text(script.read_text().replace("BUILD_DIGEST",digest))
        with out.open('xb') as raw, gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as zipped:
            with tarfile.open(fileobj=zipped,mode='w') as tar:
                for path in [root,*sorted(root.rglob('*'))]:
                    if path.is_symlink() or not (path.is_dir() or path.is_file()):
                        raise ValueError('Unsafe export')
                    info=tar.gettarinfo(str(path), str(path.relative_to(work)))
                    info.uid=info.gid=info.mtime=0
                    info.uname,info.gname='root','wheel'
                    info.mode=0o755 if path.is_dir() or info.mode & 0o111 else 0o644
                    if path.is_file():
                        with path.open('rb') as f:
                            tar.addfile(info,f)
                    else:
                        tar.addfile(info)
    print(hashlib.sha256(out.read_bytes()).hexdigest(), out.name)


if __name__=='__main__':
    build(Path(sys.argv[1]))

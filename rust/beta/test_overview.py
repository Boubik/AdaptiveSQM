"""Exercise the lab Overview with the same substitutions as package.py."""
from pathlib import Path
import subprocess
import tempfile

from package import ROOT, stage_thirteen
import manage

with tempfile.TemporaryDirectory() as directory:
    path=Path(directory)/'index.volt'
    path.write_bytes((ROOT/'contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/index.volt').read_bytes())
    stage_thirteen(path,(ROOT/'rust/beta/session-cost.js').read_text())
    views=manage.load_thirteenth(Path(directory))/'contrib/opnsense'/manage.VIEWS
    if path.read_bytes()!=(views/'index.volt').read_bytes():
        raise ValueError('Signed overview differs from checkout')
    subprocess.run(['node','tests/test_dashboard.js','',str(path),str(views/'logs.volt')],cwd=ROOT,check=True)

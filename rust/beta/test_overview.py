"""Exercise the lab Overview with the same substitutions as package.py."""
from pathlib import Path
import subprocess
import tempfile

from package import ROOT, stage_overview

with tempfile.TemporaryDirectory() as directory:
    path=Path(directory)/'index.volt'
    path.write_bytes((ROOT/'contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/index.volt').read_bytes())
    stage_overview(path,(ROOT/'rust/beta/session-cost.js').read_text())
    subprocess.run(['node','tests/test_dashboard.js','',str(path)],cwd=ROOT,check=True)

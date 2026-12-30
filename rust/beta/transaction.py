"""Test the staged installer plan in an isolated temporary root only."""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT),str(ROOT/'contrib/experimental')]
import upgrade
import supervised_entry as entry


def check():
    if not entry.BETA_SHA256 or entry.BETA_SHA256 != upgrade.install_guard.BETA_SHA256:
        raise ValueError('Run against the unpacked Beta artifact')
    with tempfile.TemporaryDirectory(prefix='asqm-stage-') as name:
        target = Path(name)
        for directory in upgrade.install_guard.DIRECTORIES:
            (target/directory.lstrip('/')).mkdir(parents=True, exist_ok=True)
        (target/upgrade.STATE).chmod(0o700)
        (target/'var/run').mkdir()
        base = target/upgrade.BASE
        metadata = dict(version=upgrade.sqm.VERSION)
        files = upgrade.apply(target, ROOT, '20260101-000000-1', with_ui=True, metadata=metadata)
        if not files or upgrade.plan(target, ROOT, True):
            raise ValueError('non-idempotent staged installation')
        sources = entry.pinned_sources(base, os.geteuid())
        path, data = sources['asqm-worker']
        path.write_bytes(data+b'changed')
        try:
            entry.pinned_sources(base, os.geteuid())
        except ValueError:
            pass
        else:
            raise ValueError('modified binary accepted')
        path.write_bytes(data)
        removed = upgrade.apply(target, ROOT, '20260101-000000-2', uninstall=True)
        if path.exists() or not removed or (target/upgrade.RC).exists():
            raise ValueError('unexpected staged removal result')
        print('Staged transaction passed:', len(files), 'files, tamper rejected,',
              len(removed), 'removed, version metadata retained')


if __name__ == '__main__':
    check()

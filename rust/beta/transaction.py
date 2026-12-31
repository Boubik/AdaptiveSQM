"""Test the staged installer plan in an isolated temporary root only."""
import hashlib
import io
import os
import tarfile
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT),str(ROOT/'contrib/experimental')]
import upgrade
import supervised_entry as entry


def rehearse(target, archive, metadata):
    """Only invoked inside check's disposable installation root."""
    raw=Path(archive).read_bytes()
    if hashlib.sha256(raw).hexdigest()!='65b4e6482514f2f2c8a3b3f2af45e2f3edb1f2fa78c10c492ad92d8919ecfbf4':
        raise ValueError('Expected pinned Beta 11 archive')
    with tempfile.TemporaryDirectory() as work:
        with tarfile.open(fileobj=io.BytesIO(raw)) as bundle:
            bundle.extractall(work,filter='data')
        previous=Path(work)/'AdaptiveSQM-Beta'
        mg=upgrade.mg
        values=dict(mg.DEFAULTS,active='YES',enable='NO')
        fragment=mg.render(b'adaptive_sqm_runtime="isolated"\n',values,stable=True)
        rc=target/upgrade.RC
        rc.write_bytes(fragment)
        rc.chmod(0o600)
        # Rehearse a future explicit opt-in in memory. Never install YES.
        opt_in=mg.render(fragment,dict(values,enable='YES'),stable=True)
        if (mg.settings(opt_in)!=dict(values,enable='YES') or
                mg.render(opt_in,values,stable=True)!=fragment):
            raise ValueError('Autostart preview changed unrelated settings')
        for index,source in enumerate((previous,ROOT,previous,ROOT),10):
            changed=upgrade.apply(target,source,'20260101-000000-'+str(index),
                                  with_ui=True,metadata=metadata)
            if (not changed or upgrade.plan(target,source,True) or
                    upgrade.existing(rc)!=(fragment,0o600)):
                raise ValueError('Unexpected staged upgrade or settings drift')
        rc.unlink()
        print('Staged 11 -> 12 -> 11 -> 12 passed, manual start preserved')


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
        if len(sys.argv)==3 and sys.argv[1]=='--rehearse':
            rehearse(target,sys.argv[2],metadata)
            files=upgrade.candidate_core(ROOT)
        else:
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

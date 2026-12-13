#!/usr/bin/env python3
"""Exercise FreeBSD account creation only in a freshly created alternate database."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import service_identity as identity

SYSTEM=('/etc/master.passwd','/etc/passwd','/etc/group','/etc/pwd.db','/etc/spwd.db')
UID=987
GID=988


def system_fingerprints():
    # Never print account data or hashes. Read-only comparison detects
    # unexpected changes to the real account databases during the fixture.
    return tuple(hashlib.sha256(Path(p).read_bytes()).digest() for p in SYSTEM)


def command(args):
    subprocess.run(args,check=True,timeout=10,stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                   env={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'},
                   close_fds=True)


def probe():
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root fixture required')
    before=system_fingerprints()
    checks={}
    stage='system_identity_preflight'
    try:
        state=identity.inspect_system()
        # An existing name is reported, not adopted or modified.
        checks[stage]=state in ('absent','conflict')
        with tempfile.TemporaryDirectory(prefix='adaptivesqm-account-') as tmp:
            root=Path(tmp)
            stage='alternate_database'
            seed=root/'seed'
            seed.write_text('root:*:0:0::0:0:Fixture:/root:/bin/sh\n')
            seed.chmod(0o600)
            (root/'group').write_text('wheel:*:0:root\n')
            command(('/usr/sbin/pwd_mkdb','-d',tmp,'-p',str(seed)))
            checks[stage]=True
            stage='alternate_account_creation'
            for args in identity.fixture_commands(root,UID,GID):
                command(args)
            checks[stage]=True
            stage='locked_dedicated_identity'
            users,groups=identity.parse_fixture((root/'master.passwd').read_text(),
                                                (root/'group').read_text())
            receipt=dict(schema=1,uid=UID,gid=GID)
            checks[stage]=identity.check(users,groups,receipt)=='owned'
            stage='unowned_identity_refused'
            checks[stage]=identity.check(users,groups)=='conflict'
            stage='collision_refused'
            checks[stage]=identity.check(users,groups,dict(receipt,uid=UID+1))=='conflict'
            stage='unrelated_fixture_identity_preserved'
            checks[stage]=(len(users)==2 and len(groups)==2 and
                ('root',0,0,'/bin/sh','/root','*','Fixture') in users and
                ('wheel',0,['root']) in groups)
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError):
        checks[stage]=False
    checks['real_account_databases_unchanged']=before==system_fingerprints()
    return dict(schema=1,ok=len(checks)==8 and all(checks.values()),checks=checks,
                note='Alternate synthetic password/group database only; no live account creation or adoption.')


if __name__=='__main__':
    try:
        result=probe()
    except (OSError,ValueError,RuntimeError):
        result=dict(schema=1,ok=False,error='fixture_unavailable')
    print(json.dumps(result,sort_keys=True,indent=2))
    sys.exit(0 if result['ok'] else 2)

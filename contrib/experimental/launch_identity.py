"""Authorize a dedicated worker identity without provisioning or adoption."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import platform

import identity_system
import service_identity
import install_guard

STATE=Path('/var/db/adaptive_sqm')


def owned_record(store,system,expected=None):
    row=store.load()
    users,groups,extra=system.records()
    if row is None or extra is None or service_identity.lifecycle(users,groups,row,extra)!='owned':
        raise ValueError('Dedicated worker identity not owned')
    system.verify_row(row)
    if store.load()!=row or (expected is not None and expected!=row):
        raise ValueError('Dedicated worker identity changed')
    return row


def verify_store(store,directory):
    """Reject replacement of the directory or ownership lock during a lease."""
    if (not os.path.samestat(os.fstat(store.fd),Path(directory).lstat()) or
            not os.path.samestat(os.fstat(store.lock),
                os.stat(service_identity.LOCK,dir_fd=store.fd,follow_symlinks=False))):
        raise ValueError('Dedicated identity lease changed')
    store._check(store.lock)


@contextmanager
def authorized_identity():
    """Hold the ownership lock throughout a bounded native worker session.

    No live account creation. The existing installer and supervisor guards
    are additional requirements; this cannot lock unrelated root account
    changes. Revalidate before launch and at privileged dispatch boundaries.
    """
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root identity required')
    install_guard.check()
    with service_identity.IdentityStore(STATE) as store:
        verify_store(store,STATE)
        system=identity_system.System()
        row=owned_record(store,system)
        def verify():
            verify_store(store,STATE)
            owned_record(store,system,row)
            verify_store(store,STATE)
            return hashlib.sha256(system.config).hexdigest()
        verify()
        yield row['uid'],row['gid'],verify

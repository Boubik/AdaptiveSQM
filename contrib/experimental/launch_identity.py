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
def authorized_identity(*,configuration_scope=None,scope_from_tree=False):
    """Hold and revalidate the dedicated identity and scoped source lease."""
    from copy import deepcopy
    if platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('Native root identity required')
    install_guard.check()
    with service_identity.IdentityStore(STATE) as store:
        verify_store(store,STATE)
        system=identity_system.System(configuration_scope=configuration_scope,
                                      scope_from_tree=scope_from_tree)
        row=owned_record(store,system)
        stable_digest=(system.scope if configuration_scope is not None
                       else hashlib.sha256(system.config).hexdigest())
        def verify():
            verify_store(store,STATE)
            owned_record(store,system,row)
            verify_store(store,STATE)
            return stable_digest
        def persistent():
            # Never return a projection until its exact source, reserved IDs,
            # local/NSS records and ownership receipt have been checked again.
            verify()
            if configuration_scope is None or system.projection is None:
                raise ValueError('Missing verified runtime projection')
            return deepcopy(system.projection)
        verify.persistent=persistent
        verify.observation=system.observation
        verify()
        yield row['uid'],row['gid'],verify

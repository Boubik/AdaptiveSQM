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
def authorized_identity(*,allow_revision_changes=False,allow_nginx_ban_changes=False,
                        revision_notice=lambda:None,ban_notice=lambda:None):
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
        system=identity_system.System(allow_revision_changes=allow_revision_changes,
                                      allow_nginx_ban_changes=allow_nginx_ban_changes)
        row=owned_record(store,system)
        stable_digest=hashlib.sha256(system.config).hexdigest()
        last_verified=system.config
        def verify():
            nonlocal last_verified
            verify_store(store,STATE)
            owned_record(store,system,row)
            verify_store(store,STATE)
            if system.config!=last_verified:
                last_verified=system.config
                if system.last_change=='nginx_bans':
                    ban_notice()
                elif system.last_change=='revision':
                    revision_notice()
                else:
                    raise ValueError('Unclassified configuration update')
            return stable_digest
        def matches_config(data):
            # A changed projection may only be reused after full account,
            # ownership and double-read verification by this same lease.
            if data!=last_verified:
                verify()
            return data==last_verified
        verify.matches_config=matches_config
        verify()
        yield row['uid'],row['gid'],verify

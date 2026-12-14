"""Stopped, reviewed migration coordinator; no installed activation.

Only cooperating lifecycle locks are claimed. Account creation cannot be
atomically rolled back with a binding file; preserve valid completed stages
and refuse ambiguous partial account ownership. Never start the service.
"""
from pathlib import Path
import hashlib
import re

import adaptive_sqm as sqm
import binding_migration as binding
import identity_ownership_audit as ownership
import identity_system
import launch_identity
import management as mg
import native_backend
import service_identity as identity
import upgrade


def stopped_guard(state,lease):
    lease()
    mg.stopped_clean(state)
    sqm.require_setup_finalized(state)
    for name in ('broker-pending.json',):
        if (state/name).exists() or (state/name).is_symlink():
            raise ValueError('Pending broker transaction')


def read_pair(state,requested,read_config,inventory,sources):
    """Review an existing explicit binding too, including finalized setup."""
    old=sqm.load_binding(state/'binding.json')
    if old is None:
        row=binding.plan(requested,read_config,inventory,sources,old)
        return dict(binding=row['binding'],interface=row['interface'],native=row['native'],
                    config_sha256=row['config_sha256'],source=row['source'],legacy=True)
    before=sources()
    data=read_config()
    selected=sqm.binding_rules(old)
    pair,iface,native=binding.mapping(sqm.setup_plan(sqm.persistent_shaper(data),
        inventory(requested,selected),selected))
    if pair!=old or read_config()!=data or sources()!=before or sqm.load_binding(state/'binding.json')!=old:
        raise ValueError('Existing binding changed')
    return dict(binding=pair,interface=iface,native=native,
                config_sha256=hashlib.sha256(data).hexdigest(),source=before,legacy=False)


def review_identity(store,system,audit):
    row=store.load()
    users,groups,extra=system.records()
    status=identity.lifecycle(users,groups,row,extra)
    system.validate_preview(row,users,groups,status)
    if status not in ('absent','planned_absent','owned','recoverable_complete'):
        raise ValueError('Identity requires manual review')
    if status in ('owned','recoverable_complete') and extra is None:
        raise ValueError('Missing supplementary group evidence')
    candidate=system.candidate
    if not identity.identifier(candidate):
        raise ValueError('Invalid reviewed numeric identity')
    if status in ('absent','planned_absent'):
        require_clear(audit(candidate,candidate))
    if store.load()!=row:
        raise ValueError('Identity receipt changed')
    return dict(status=status,uid=candidate,gid=candidate,
                receipt_digest=binding.digest(row))


def require_clear(row):
    if (type(row) is not dict or row.get('clear_in_scope') is not True or
            row.get('complete') is not True or row.get('scope')!='fixed_sensitive_roots' or
            row.get('authorization') is not False or
            row.get('acl_checked') is not False or
            any(type(row.get(k)) is not int or row[k]!=0
                for k in ('uid_matches','gid_matches','errors','other_devices','missing_roots'))):
        raise ValueError('Numeric ownership audit incomplete or conflict')


def review(store,system,read_pair,audit,guard):
    guard()
    pair=read_pair()
    account=review_identity(store,system,audit)
    if hashlib.sha256(system.config).hexdigest()!=pair['config_sha256']:
        raise ValueError('Configuration changed between pair and account review')
    guard()
    body=dict(schema=1,pair=pair,identity=account)
    return dict(body,confirmation_token=binding.digest(body))


def commit(store,system,read_pair,save_binding,audit,guard,token,*,scope_reviewed):
    """Complete only the reviewed migration. No automatic deletion on error.

    A failed account command can leave a verified binding and a planned
    ownership receipt. A new review is required; group-only remains blocked.
    scope_reviewed is an explicit administrator acknowledgement of the
    limited audit, not proof of global UID/GID or ACL clearance.
    """
    if (type(token) is not str or not re.fullmatch(r'[0-9a-f]{64}',token) or
            scope_reviewed is not True):
        raise ValueError('Explicit migration and ownership-scope review required')
    row=review(store,system,read_pair,audit,guard)
    if row['confirmation_token']!=token:
        raise ValueError('Reviewed migration changed')
    pair=row['pair']
    if pair['legacy']:
        guard()
        if read_pair()!=pair:
            raise ValueError('Binding changed before migration')
        save_binding(pair['binding'])
    expected=dict(pair,legacy=False)
    def account_guard():
        guard()
        if read_pair()!=expected:
            raise ValueError('Verified binding changed during migration')
    def allocation_review(ids):
        require_clear(audit(ids['uid'],ids['gid']))
    account_guard()
    owned=system.provision(store,expected=row['identity']['uid'],guard=account_guard,
                           allocation_review=allocation_review)
    account_guard()
    launch_identity.owned_record(store,system,owned)
    return dict(schema=1,ok=True,binding=sqm.binding_token(pair['binding']),
                uid=owned['uid'],gid=owned['gid'],activated=False)


def native_operation(token=None,*,scope_reviewed=False,bundle_check):
    """Stopped installed-bundle adapter; never activate or start service."""
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as lease:
        stopped_guard(state,lease)
        bundle_check()
        data=mg.read_rc()
        if mg.custom_rc_options(data):
            raise ValueError('Custom rc settings require review')
        values=mg.service_settings(data)
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        system=identity_system.System()
        def sources():
            hashes=upgrade.resume_config(Path('/'))
            if hashes[upgrade.RC]!=mg.revision(data):
                raise ValueError('RC changed')
            return hashes
        def config():
            system.records()
            return system.config
        def pair():
            return read_pair(state,values['interface'],config,sqm.collect_inventory,sources)
        with identity.IdentityStore(state) as store:
            def guard():
                stopped_guard(state,lease)
                bundle_check()
                launch_identity.verify_store(store,state)
                sources()
            def save(value):
                guard()
                path=state/'binding.json'
                if path.exists() or path.is_symlink():
                    raise ValueError('Binding already exists')
                sqm.atomic_json(path,value)
                if sqm.load_binding(path)!=value:
                    raise ValueError('Binding persistence failed')
            if token is None:
                # This stopped review acquires lock files; it is not the
                # read-only running-service diagnostic.
                return review(store,system,pair,ownership.audit,guard)
            return commit(store,system,pair,save,ownership.audit,guard,token,
                          scope_reviewed=scope_reviewed)

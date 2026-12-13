"""Source-only migration of a verified legacy pair to its existing UUIDs.

No shaper creation/reload, config.xml writes or service start. A preview is
advisory. The stopped commit adapter is not exposed through a live CLI.
"""
import hashlib
import json
import os
from pathlib import Path
import re

import adaptive_sqm as sqm
import management as mg
import native_backend
import upgrade


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),
                                      allow_nan=False).encode()).hexdigest()


def mapping(plan):
    if plan.get('ready') is not True:
        raise ValueError('Legacy or selected shaper not verified')
    binding=sqm.binding_from_plan(plan)
    live=[]
    for direction in sqm.NAMES:
        rows=[row for row in plan['bindings'] if row['direction']==direction]
        if len(rows)!=1:
            raise ValueError('Ambiguous migration direction')
        row=rows[0]
        ids=[row[k] for k in ('rule_number','queue_id','scheduler_id')]
        if any(type(v) is not int or not 0<v<=2**32-1 for v in ids):
            raise ValueError('Invalid migration native IDs')
        live.append(ids+[sqm.creation_rate(row['limit_mbps'])])
    interface=plan['interface']
    if type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface):
        raise ValueError('Invalid migration interface')
    return binding,interface,live


def plan(requested,read_config,inventory,source,old):
    """Require identical verified legacy and explicit UUID mappings.

    Callbacks are trusted native readers. Never select a different pair just
    because it looks compatible. Include full source fingerprint in token.
    """
    if old is not None:
        raise ValueError('Existing binding must not be replaced')
    before=source()
    data=read_config()
    persistent=sqm.persistent_shaper(data)
    legacy=mapping(sqm.setup_plan(persistent,inventory(requested,None)))
    binding,iface,live=legacy
    selected=sqm.binding_rules(binding)
    explicit=mapping(sqm.setup_plan(persistent,inventory(requested,selected),selected))
    if explicit!=legacy or read_config()!=data or source()!=before:
        raise ValueError('Migration configuration or live pair changed')
    body=dict(schema=1,binding=binding,interface=iface,native=live,
              config_sha256=hashlib.sha256(data).hexdigest(),source=before)
    return dict(body,confirmation_token=digest(body))


def pending(state):
    for name in ('recovery.json','upgrade-pending.json','install-resume.json',
                 'reload-pending.json','setup-receipt.json','broker-pending.json'):
        if os.path.lexists(Path(state)/name):
            raise ValueError('Pending lifecycle transaction blocks migration')


def native_plan(state,requested,read_config=sqm.config_bytes,
                inventory=sqm.collect_inventory,source=None):
    state=Path(state)
    if source is None:
        source=lambda:upgrade.resume_config(Path('/'))
    pending(state)
    old=sqm.load_binding(state/'binding.json')
    result=plan(requested,read_config,inventory,source,old)
    pending(state)
    if sqm.load_binding(state/'binding.json')!=old:
        raise ValueError('Binding changed during migration preview')
    return result


def commit(state,requested,token,*,lease_check,stopped,preview=native_plan):
    """Trusted stopped adapter under all lifecycle locks; not a CLI.

    Commit only the reviewed binding. No automatic restoration or replacement
    if a conflicting file appears. Caller must retain installer, management,
    supervisor and writer locks. A retained binding is safe on later failure:
    it is the same independently verified pair, not a changed shaper.
    """
    if type(token) is not str or not re.fullmatch(r'[0-9a-f]{64}',token):
        raise ValueError('Explicit migration confirmation required')
    state=Path(state)
    lease_check()
    stopped(state)
    pending(state)
    result=preview(state,requested)
    if result['confirmation_token']!=token:
        raise ValueError('Migration confirmation stale')
    lease_check()
    stopped(state)
    pending(state)
    path=state/'binding.json'
    if os.path.lexists(path):
        raise ValueError('Binding already exists')
    sqm.atomic_json(path,result['binding'])
    lease_check()
    if sqm.load_binding(path)!=result['binding']:
        raise ValueError('Migration binding verification failed')
    return sqm.binding_token(result['binding'])


def stopped_commit(requested,token):
    """Reserved native coordinator, deliberately not reachable from CLI."""
    native_backend.native_preflight()
    state=native_backend.STATE
    paths=(state/'installer.lock',state/'management.lock',state/'supervisor.lock',
           Path(sqm.WRITER_LOCK))
    with native_backend.lease(paths) as guard:
        return commit(state,requested,token,lease_check=guard,stopped=mg.stopped_clean)

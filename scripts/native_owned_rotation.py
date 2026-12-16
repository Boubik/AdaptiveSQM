#!/usr/bin/env python3
"""Real native source lifetime + real isolated workers; virtual regulation only.

Live network reads are side observations, never input to the virtual
controller or permission to write a real pipe. Requires stopped service.
"""
import argparse
from contextlib import ExitStack,contextmanager
import hashlib
import json
import os
import platform
import pwd
import subprocess
import tempfile
import time

from virtual_regulation_fixture import Virtual,FLOORS,CAPS,THRESHOLDS
import adaptive_sqm as sqm
import native_rc5_acceptance as acceptance
import native_api_shadow as shadow
import native_counter_shadow as counters
import native_echo_shadow as echo
import native_library
import native_measurement_epoch
import session_lifecycle
import trusted_measurements
import worker_runtime
from native_backend import FirewallEpoch


def exercise(directory,worker_factory,observe,*,boundary):
    """One owned virtual pair across three workers; observe real sources
    separately once while each worker is alive, plus caller's anchors.
    """
    v=Virtual(directory)
    starts=0
    exits=0
    seen=0
    current_alive=None
    rows=[]
    @contextmanager
    def worker(rates,holds,budget):
        nonlocal starts,exits,current_alive
        with worker_factory(rates,holds,budget) as (client,alive):
            starts+=1
            current_alive=alive
            try:
                yield client,alive
            finally:
                current_alive=None
                exits+=1

    def wait():
        nonlocal seen
        if seen!=starts:
            # This runs outside the lifecycle's sample/rotation boundary.
            # The observer takes its own exact-generation lease.
            if current_alive is None:
                raise ValueError('No live fixture worker')
            current_alive()
            observe()
            current_alive()
            seen=starts
        v.advance((.1,.1))

    with trusted_measurements.owned_sources(lambda:v.counts,lambda:v.rtts,
                                            counter_bracketed=lambda:True) as pair:
        v.collector=pair.collector(v.reader,v.policy.identity,v.policy.route,v.policy.floors,
                                   require_verified_intervals=True)
        result=session_lifecycle.run_rotating(v.policy,v.backend,v.collector,worker,
            count=45,stopping=lambda:False,wait=wait,publish=rows.append,
            progress=lambda:None,worker_budget=32,rotate_at=20,boundary=boundary)
        if (result['samples']!=45 or result['rotations']!=2 or starts!=3 or
                exits!=starts or seen!=starts or not result['restored'] or
                v.writes or v.path.exists() or not all(r['baseline_ready'] for r in rows[16:])):
            raise ValueError('Virtual rotation contract failed')
    if not pair.closed or not v.collector.retired:
        raise ValueError('Virtual source pair not retired')
    return dict(samples=45,workers=starts,rotations=2,virtual_writes=0,
                owned_worker_observations=seen)


def collect(user):
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires stopped FreeBSD lab')
        account=pwd.getpwnam(user)
        if (account.pw_uid<=0 or account.pw_gid<=0 or account.pw_shell not in
                ('/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false')):
            raise ValueError('Non-root fixture account required')
        stage='lease'
        with acceptance.stopped_lease() as lease,ExitStack() as stack:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if before.get('ok') is not True:
                raise ValueError('Unverified stopped state')
            iface,names=sqm.IFACE,tuple(sqm.TARGETS)
            route=sqm.route_identity()
            local=echo.local_address(sqm.wan_interface_observation())
            gate=FirewallEpoch()
            def local_address(interface):
                if sqm.IFACE!=interface or interface!=iface:
                    raise ValueError('Native interface changed')
                return echo.local_address(sqm.wan_interface_observation())
            def guard():
                lease()
                if (tuple(sqm.TARGETS)!=names or sqm.route_identity()!=route or
                        local_address(iface)!=local):
                    raise ValueError('Native observation scope changed')
            def cli():
                return sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface))
            stage='compile'
            data=shadow.read_source(counters.SOURCE)
            digest=hashlib.sha256(data).hexdigest()
            stage='setup'
            with gate.hold() as generation:
                guard()
                owner=stack.enter_context(native_library.counter_epoch_owner(data,digest,guard,max_epochs=1))
                pair=stack.enter_context(native_measurement_epoch.measurement_epoch(
                    owner,iface,names,local,local_address,cli,guard))
                counter=owner.active
                guard()
            @contextmanager
            def boundary():
                with gate.hold(generation):
                    guard()
                    yield
                    guard()
            observations=0
            started=time.monotonic()
            def observe():
                nonlocal observations
                if time.monotonic()-started>60:
                    raise ValueError('Native ownership fixture budget exceeded')
                with boundary():
                    pair.counters()
                    if pair.counter_bracketed() is not True:
                        raise ValueError('Native endpoint not bracketed')
                    replies=pair.probes()
                    echo.valid_replies(replies)
                    if sum(v is not None for v in replies)<2:
                        raise ValueError('Native probe quorum unavailable')
                    observations+=1
            def worker(rates,holds,budget):
                return worker_runtime.session(account.pw_uid,account.pw_gid,budget,
                    rates,list(FLOORS),list(CAPS),THRESHOLDS,holds=holds)
            observe()
            stage='rotation'
            with tempfile.TemporaryDirectory(prefix='asqm-owned-rotation-') as tmp:
                summary=exercise(tmp,worker,observe,boundary=boundary)
            stage='final_observation'
            observe()
            if (observations!=5 or counter.native_reads!=5 or counter.parity_checks!=5 or owner.epochs!=1):
                raise ValueError('Native ownership observations incomplete')
            summary.update(native_observations=observations,counter_parity_checks=counter.parity_checks)
            stage='cleanup'
            with boundary():
                stack.close()
                if not pair.closed or not counter.closed or not owner.closed or owner.active is not None:
                    raise ValueError('Native ownership resources not retired')
            stage='final_state'
            with boundary():
                if acceptance.stopped_observation(lease)!=before:
                    raise ValueError('Stopped state changed after cleanup')
        return dict(result,**summary,ok=True)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,EOFError,subprocess.SubprocessError):
        return dict(result,ok=False,failed_stage=stage,error='owned_rotation_refused')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture-user',required=True)
    args=parser.parse_args()
    row=collect(args.fixture_user)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

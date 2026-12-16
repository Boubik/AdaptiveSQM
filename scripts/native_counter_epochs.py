#!/usr/bin/env python3
"""Stopped-only native lifetime check; no writes, optional explicit ICMP."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import platform
import subprocess

import adaptive_sqm as sqm
import native_rc5_acceptance as acceptance
import native_api_shadow as shadow
import native_counter_shadow as counters
import native_library
import native_measurement_epoch
import native_echo_shadow as echo
from native_backend import FirewallEpoch


def collect(count=3,*,with_echo=False):
    if type(count) is not int or not 2<=count<=8 or type(with_echo) is not bool:
        raise ValueError('Invalid native epoch count')
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False)
    stage='platform'
    try:
        if platform.system()!='FreeBSD' or os.geteuid()!=0:
            raise ValueError('Requires stopped FreeBSD lab')
        stage='lease'
        with acceptance.stopped_lease() as lease,ExitStack() as stack:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if before.get('ok') is not True:
                raise ValueError('Unverified stopped state')
            iface=sqm.IFACE
            route=sqm.route_identity()
            live=sqm.snapshot()
            gate=FirewallEpoch()
            names=tuple(sqm.TARGETS) if with_echo else None
            def local_address(interface):
                if sqm.IFACE!=interface or interface!=iface:
                    raise ValueError('Native interface changed')
                return echo.local_address(sqm.wan_interface_observation())
            local=local_address(iface) if with_echo else None
            previous=None
            def guard():
                lease()
                if (sqm.IFACE!=iface or sqm.route_identity()!=route or
                        with_echo and (tuple(sqm.TARGETS)!=names or local_address(iface)!=local)):
                    raise ValueError('Native route changed')
            def cli():
                row=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface))
                if previous is not None and any(a<b for a,b in zip(row,previous)):
                    raise ValueError('Counter CLI continuity lost')
                return row
            stage='build'
            data=shadow.read_source(counters.SOURCE)
            with gate.hold() as generation:
                owner=stack.enter_context(native_library.counter_epoch_owner(data,
                    hashlib.sha256(data).hexdigest(),guard,max_epochs=count))
            index=None
            reads=0
            probe_rounds=0
            retired=0
            stage='epoch'
            for _ in range(count):
                with gate.hold(generation):
                    guard()
                    if sqm.snapshot()!=live:
                        raise ValueError('Shaper changed')
                    with ExitStack() as epoch_stack:
                        pair=None
                        if with_echo:
                            pair=epoch_stack.enter_context(native_measurement_epoch.measurement_epoch(
                                owner,iface,names,local,local_address,cli,guard))
                            source=owner.active
                            read=pair.counters
                        else:
                            source=epoch_stack.enter_context(owner.epoch(iface,cli,guard))
                            read=source
                        if source.index is not None or source.minimum is not None:
                            raise ValueError('Stale counter state')
                        for _ in range(2):
                            current=read()
                            if (source.last_bracketed is not True or
                                    (index is not None and source.index!=index) or
                                    (previous is not None and any(a<b for a,b in zip(current,previous)))):
                                raise ValueError('Counter continuity or parity lost')
                            index=source.index
                            previous=source.minimum
                            reads+=1
                        if with_echo:
                            replies=pair.probes()
                            echo.valid_replies(replies)
                            if sum(v is not None for v in replies)<2:
                                raise ValueError('Native echo quorum unavailable')
                            probe_rounds+=1
                        if source.native_reads!=2 or source.parity_checks!=2:
                            raise ValueError('Incomplete native epoch')
                    if (not source.closed or source.reader is not None or owner.active is not None or
                            pair is not None and not pair.closed):
                        raise ValueError('Native epoch not retired')
                    retired+=1
                    if sqm.snapshot()!=live:
                        raise ValueError('Shaper changed')
                    guard()
            stage='cleanup'
            if (owner.epochs!=count or reads!=2*count or retired!=count or
                    probe_rounds!=(count if with_echo else 0)):
                raise ValueError('Incomplete epoch check')
            stack.close()
            if not owner.closed or owner.library is not None:
                raise ValueError('Native owner not retired')
            stage='final_state'
            with gate.hold(generation):
                guard()
                if acceptance.stopped_observation(lease)!=before or sqm.snapshot()!=live:
                    raise ValueError('Stopped state changed')
        return dict(result,ok=True,epochs=count,retired_epochs=retired,
                    native_reads=reads,cli_parity_checks=reads,owner_build_contexts=1,
                    echo_enabled=with_echo,probe_rounds=probe_rounds,
                    note='Sequential read-only epochs on one unchanged WAN and vendor generation. No simulated or actual WAN rebind, write authorization or loader residency measurement.')
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError):
        return dict(result,error='native_counter_epochs_refused',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--epochs',type=int,default=3)
    parser.add_argument('--with-echo',action='store_true',help='Explicitly open fresh ICMP sockets in each epoch')
    args=parser.parse_args()
    if not 2<=args.epochs<=8:
        parser.error('Requires 2–8 epochs')
    row=collect(args.epochs,with_echo=args.with_echo)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

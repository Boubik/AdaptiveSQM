#!/usr/bin/env python3
"""Stopped-only selected Dummynet observation; no native rule inventory.

Full CLI snapshots still establish rule ownership and persistent binding at
both ends. The selected native projection is never a full snapshot or a
source of write authorization.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import platform
import subprocess
import time

import native_api_shadow as shadow
import native_rc5_acceptance as acceptance
import native_counter_shadow as counter
import native_combined_shadow as combined
import native_topology_shadow as topology
import native_queue_shadow as queue
import native_fq_shadow as fq
import adaptive_sqm as sqm
import native_library
from native_backend import FirewallEpoch


class PinnedShaper:
    """Fresh, selected rates/queue/FQ parameters; retire on any discrepancy."""
    def __init__(self,live,shaper,fq_reader):
        self.live=live
        self.ids=live[0]
        self.queues=topology.selected_queues(live)
        self.parameters=queue.cli_parameters(live)
        self.fq_parameters=fq.cli_parameters(live)
        self.shaper,self.fq_reader=shaper,fq_reader
        self.expected=None
        self.reads=0
        self.closed=False

    def retire(self):
        self.closed=True
        self.shaper=self.fq_reader=None

    def read(self,*,cli=None):
        if self.closed:
            raise ValueError('Native shaper retired')
        try:
            if (self.expected is None and cli is None) or (cli is not None and cli!=self.live):
                raise ValueError('Native shaper CLI anchor mismatch')
            # Read the selected pair around the FQ query. This detects a
            # change between the sequential dumps, not atomicity or ABA.
            rates,rows=self.shaper.collect(self.ids,self.queues)
            rows=tuple(queue.checked(v) for v in rows)
            params=tuple(fq.checked(v) for v in self.fq_reader.collect(self.ids))
            after,after_rows=self.shaper.collect(self.ids,self.queues)
            if rates!=after or rows!=tuple(queue.checked(v) for v in after_rows):
                raise ValueError('Native shaper changed during observation')
            parity=shadow.bandwidth(rates,self.ids,self.live[1])
            if (rates.get('schema')!=1 or type(rates.get('schema')) is not int or
                    rates['bandwidth_bits']!=32 or tuple(v[:6] for v in rows)!=self.parameters or
                    params!=self.fq_parameters):
                raise ValueError('Selected native shaper parity failed')
            key=(tuple(rates['bps']),rows,params)
            if self.expected is not None and key!=self.expected:
                raise ValueError('Pinned native shaper changed')
            self.expected=key
            self.reads+=1
            return parity
        except BaseException:
            self.retire()
            raise


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid selected shaper sample count')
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
            iface,targets=sqm.IFACE,tuple(sqm.TARGETS)
            route=sqm.route_identity()
            def guard():
                lease()
                if (sqm.IFACE!=iface or tuple(sqm.TARGETS)!=targets or
                        sqm.route_identity()!=route):
                    raise ValueError('Selected shaper route changed')
            gate=FirewallEpoch()
            readers=[]
            stage='compile'
            for kind,source,wrapper in (('topology',topology.SOURCE,combined.ShaperReader),
                                        ('fq',fq.SOURCE,fq.FqReader)):
                data=shadow.read_source(source)
                lib=stack.enter_context(native_library.shaper_library(kind,data,
                    hashlib.sha256(data).hexdigest(),guard))
                stage='load'
                readers.append(wrapper(lib))
                stage='compile'
            stage='setup'
            cli_times=[]
            with gate.hold() as generation:
                guard()
                start=time.monotonic()
                live=sqm.snapshot()
                cli_times.append((time.monotonic()-start)*1000)
                pinned=PinnedShaper(live,*readers)
                stack.callback(pinned.retire)
                parity=pinned.read(cli=live)
                guard()
            times=[]
            rounding=parity['maximum_rounding_bps']
            stage='observation'
            command_start=sqm.COMMAND_COUNTS.get('ipfw',0)
            for _ in range(count):
                with gate.hold(generation):
                    guard()
                    start=time.monotonic()
                    parity=pinned.read()
                    times.append((time.monotonic()-start)*1000)
                    rounding=max(rounding,parity['maximum_rounding_bps'])
                    guard()
            inner_commands=sqm.COMMAND_COUNTS.get('ipfw',0)-command_start
            if inner_commands!=0:
                raise ValueError('Unexpected CLI IPFW during native measurement')
            stage='final_state'
            with gate.hold(generation):
                guard()
                parity=pinned.read()
                rounding=max(rounding,parity['maximum_rounding_bps'])
                start=time.monotonic()
                last=sqm.snapshot()
                cli_times.append((time.monotonic()-start)*1000)
                if last!=live:
                    raise ValueError('Selected shaper CLI anchor changed')
                guard()
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped state changed')
            return dict(result,ok=True,samples=count,native=counter.timing(times),
                full_cli_snapshot=counter.timing(cli_times),
                shaper_native_reads=pinned.reads,shaper_cli_anchor_checks=2,
                shaper_inner_ipfw_commands=inner_commands,maximum_rounding_bps=rounding,
                dummynet_inventory_dumps_per_batch=4,subprocesses_per_native_read=0,
                note='Selected native rates, topology and FQ only; CLI anchors validate full rule ownership. Not an atomic snapshot, matched-load comparison or write authorization.')
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,
            OverflowError,RecursionError,subprocess.SubprocessError) as exc:
        result.update(error='selected_shaper_refused_or_incomplete',failed_stage=stage)
        if stage=='compile':
            result['failure_code']=shadow.compile_failure(exc)
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=5)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=20:
        parser.error('Requires root on FreeBSD, stopped service and 1–20 samples')
    row=collect(args.samples)
    print(json.dumps(row,sort_keys=True,allow_nan=False))
    return 0 if row['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

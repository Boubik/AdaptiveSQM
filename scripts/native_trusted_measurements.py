#!/usr/bin/env python3
"""Read-only native measurement test, with bounded extra WAN ICMP probes.

No service stop, account changes, worker activation, kernel writes or
persistent state changes. Live RC4 may change rates during this observation;
that correctly invalidates the pinned measurement epoch.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import time

import native_broker_evidence as native
import adaptive_sqm as sqm
import broker_evidence
import management as mg
import trusted_measurements
import upgrade
from native_integrity import bounded_read

STATE=native.STATE
COUNT=20


def collect():
    stage='trusted_state'
    result=dict(schema=1,ok=False,samples=0,baseline_ready_samples=0,
                probe_quality_samples=0,max_collection_ms=0.)
    try:
        info=STATE.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or stat.S_IMODE(info.st_mode)!=0o700:
            raise ValueError('Unsafe state')
        sqm.require_no_reload(STATE)
        sqm.require_setup_finalized(STATE)
        for name in ('upgrade-pending.json','install-resume.json'):
            if os.path.lexists(STATE/name):
                raise ValueError('Pending transaction')
        stage='local_settings'
        rc=mg.read_rc()
        values=mg.service_settings(rc)
        if mg.custom_rc_options(rc):
            raise ValueError('Custom rc options require review')
        sqm.configure_targets(sqm.probe_targets(values['probe_targets']))
        binding=sqm.configure_binding(STATE)

        def sources():
            hashes=upgrade.resume_config(Path('/'))
            if hashes[upgrade.RC]!=mg.revision(rc):
                raise ValueError('Local settings changed')
            xml=bounded_read(Path('/conf/config.xml'))
            mg.config_root(xml)
            if sqm.binding_token(sqm.load_binding(STATE/'binding.json'))!=binding:
                raise ValueError('Binding changed')
            return broker_evidence.fingerprint([hashes,mg.revision(xml),binding])

        stage='native_epoch'
        source=sources()
        sqm.IFACE=sqm.select_interface(values['interface'])
        reader=broker_evidence.Reader(sources,sqm.snapshot,sqm.route_identity,sqm.verify_online)
        if source!=reader.source:
            raise ValueError('Source changed')
        evidence=reader.collect()
        rates=tuple(v/1000 for v in evidence.rates)
        floors=sqm.resolve_floors(tuple(sqm.parse_floor(values['min_'+d]) for d in sqm.NAMES),rates)
        caps=tuple(sqm.parse_floor(values['max_'+d]) if values['max_'+d] else sqm.TECH_MAX
                   for d in sqm.NAMES)
        if not all(lo<=v<=hi for lo,v,hi in zip(floors,rates,caps)):
            raise ValueError('Rate bounds mismatch')
        stage='measurement_epoch'
        with ThreadPoolExecutor(max_workers=3) as pool:
            collector=trusted_measurements.Collector(reader,
                lambda:sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE)),
                lambda:tuple(pool.map(sqm.ping,sqm.TARGETS)),
                evidence.identity,evidence.route,tuple(round(v*1000) for v in floors))
            collector.prime(evidence.rates)
            next_at=time.monotonic()+1.
            for _ in range(COUNT):
                time.sleep(max(0,next_at-time.monotonic()))
                started=time.monotonic()
                sample=collector.poll(evidence.rates)
                elapsed=time.monotonic()-started
                result['samples']+=1
                result['baseline_ready_samples']+=int(sample.ready)
                result['probe_quality_samples']+=int(sample.quality)
                result['max_collection_ms']=max(result['max_collection_ms'],round(elapsed*1000,3))
                next_at+=1.
        result['ok']=result['samples']==COUNT
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        result['failed_stage']=stage
    result['note']='Read-only live observations, extra ICMP probes; not effective rc configuration, write authorization or full-cycle benchmark.'
    return result


def main():
    import sys
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or len(sys.argv)!=1:
        print(json.dumps(dict(schema=1,ok=False,error='native_root_fixture_required')))
        return 2
    report=collect()
    print(json.dumps(report,sort_keys=True,indent=2))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

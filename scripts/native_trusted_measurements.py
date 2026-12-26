#!/usr/bin/env python3
"""Read-only native measurement test, with bounded extra WAN ICMP probes.

No service stop, account changes, worker activation, kernel writes or
persistent state changes. Live RC4 may change rates during this observation;
that correctly invalidates the pinned measurement epoch.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import statistics
import subprocess
import time

import native_broker_evidence as native
import adaptive_sqm as sqm
import broker_evidence
import management as mg
import identity_system
import trusted_measurements
from hybrid_probe_shadow import compare
import upgrade
from native_integrity import bounded_read

STATE=native.STATE
COUNT=20


def timing(values):
    ordered=sorted(values)
    return dict(median_ms=round(statistics.median(ordered)*1000,3),
                max_ms=round(ordered[-1]*1000,3))


def projection_benchmark():
    """Compare fresh reads and full parsing vs verified digest reuse.

    No RTT probe, command, cache file or kernel write in this benchmark.
    The existing native model must validate; no raw XML leaves this function.
    """
    data=bounded_read(Path('/conf/config.xml'))
    digest=hashlib.sha256(data).hexdigest()
    read=lambda:bounded_read(Path('/conf/config.xml'))
    projection=trusted_measurements.PinnedPersistent(read,sqm.persistent_shaper,digest,sqm.CONFIG_LIMIT)
    expected=sqm.persistent_shaper(data)
    def full():
        raw=read()
        if hashlib.sha256(raw).hexdigest()!=digest:
            raise ValueError('Configuration changed during benchmark')
        return sqm.persistent_shaper(raw)
    if projection.read()!=expected:
        raise ValueError('Projection mismatch')
    old_wall,new_wall,old_cpu,new_cpu=[],[],[],[]
    start=time.monotonic()
    for _ in range(8):
        if time.monotonic()-start>10:
            raise ValueError('Projection benchmark budget exceeded')
        for operation,wall,cpu in ((full,old_wall,old_cpu),(projection.read,new_wall,new_cpu)):
            a,b=time.monotonic(),time.process_time()
            actual=operation()
            wall.append(time.monotonic()-a)
            cpu.append(time.process_time()-b)
            if actual!=expected:
                raise ValueError('Projection mismatch')
    return dict(samples_per_mode=8,full_parse_wall=timing(old_wall),
                pinned_projection_wall=timing(new_wall),full_parse_cpu=timing(old_cpu),
                pinned_projection_cpu=timing(new_cpu))


def identity_benchmark():
    """Measure full NSS/account verification; compare only XML parse reuse.

    No allocation, receipt mutation, or account creation. Never emit records.
    """
    cached=identity_system.System()
    reference=cached.records()
    config=cached.config
    old_wall,new_wall,old_cpu,new_cpu=[],[],[],[]
    started=time.monotonic()
    for _ in range(4):
        if time.monotonic()-started>10:
            raise ValueError('Identity benchmark budget exceeded')
        fresh=identity_system.System()
        for system,wall,cpu in ((fresh,old_wall,old_cpu),(cached,new_wall,new_cpu)):
            a,b=time.monotonic(),time.process_time()
            records=system.records()
            wall.append(time.monotonic()-a)
            cpu.append(time.process_time()-b)
            if system.config!=config or records!=reference:
                raise ValueError('Identity sources changed during benchmark')
    return dict(samples_per_mode=4,full_verification_wall=timing(old_wall),
                reused_xml_wall=timing(new_wall),full_verification_cpu=timing(old_cpu),
                reused_xml_cpu=timing(new_cpu))


def identity_observation_benchmark():
    """Compare two records() calls inside/outside one trusted read bracket.

    Same exact configuration bytes and account evidence in both modes;
    diagnostic-only scope uses full config digest, not relaxed ownership.
    """
    def scope(data):
        return hashlib.sha256(data).hexdigest(),{}
    strict=identity_system.System(configuration_scope=scope)
    lean=identity_system.System(configuration_scope=scope)
    reference=strict.records()
    expected=strict.config
    if lean.records()!=reference or lean.config!=expected:
        raise ValueError('Identity observation initial mismatch')
    times={mode:dict(wall=[],cpu=[]) for mode in ('strict','scoped')}
    started=time.monotonic()
    for i in range(4):
        for mode,system in ((('strict',strict),('scoped',lean)) if i%2==0 else
                            (('scoped',lean),('strict',strict))):
            if time.monotonic()-started>10:
                raise ValueError('Identity observation benchmark budget exceeded')
            a,b=time.monotonic(),time.process_time()
            with (system.observation() if mode=='scoped' else nullcontext()):
                for _ in range(2):
                    if system.records()!=reference or system.config!=expected:
                        raise ValueError('Identity observation mismatch')
            times[mode]['wall'].append(time.monotonic()-a)
            times[mode]['cpu'].append(time.process_time()-b)
    if time.monotonic()-started>10:
        raise ValueError('Identity observation benchmark budget exceeded')
    return dict(samples_per_mode=4,records_per_sample=2,
                **{mode:{key:timing(values) for key,values in metrics.items()}
                   for mode,metrics in times.items()})


def benchmark_only():
    row=dict(schema=1,ok=False,read_only=True)
    try:
        row['projection_benchmark']=projection_benchmark()
        row['identity_benchmark']=identity_benchmark()
        row['identity_observation_benchmark']=identity_observation_benchmark()
        row['ok']=True
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        row['error']='benchmark_refused_or_incomplete'
    row['note']='Read-only local file and account verification; no ICMP probes or kernel commands. CPU time excludes child processes.'
    return row


def cadence_reference_row(sample,previous):
    """Conservative offline schedule from an always-probe lean observation.

    A full bracket is always active. Readiness is lagged, not taken from
    the current reference reply. No passive comparability assumption and
    no gain pending because this measurement-only fixture cannot write.
    """
    kind=type(sample.evidence)
    mode=('idle' if kind is trusted_measurements.IdleObservation else
          'low_demand' if kind is trusted_measurements.LowDemandObservation else 'loaded')
    if (sample.replies is None or len(sample.replies)!=3 or
            any(v is not None and (type(v) not in (int,float) or not 0<=v<=60000)
                for v in sample.replies)):
        raise ValueError('Invalid cadence reference replies')
    return dict(at=sample.evidence.measured_at,mode=mode,
        ready=previous is not None and previous['observed_ready'],
        pending=False,transition=previous is None or previous['mode']!=mode,
        strict=mode=='loaded',passive_comparable=False,passive_warning=False,
        passive=dict(recent_samples=0,latest_age_seconds=None,saturated=False),
        reference_replies=sum(v is not None for v in sample.replies),
        reference_excess_ms=sample.raw)


def cadence_summary(rows):
    # The collector itself aborts on unavailable quorum; these reports
    # cover completed healthy cycles only, never measured outage behavior.
    return dict(reference_complete_cycles=len(rows),passive_comparability=False,
        variants=[compare(rows,idle_seconds=idle,low_seconds=low)
                  for idle,low in ((1,1),(2,2),(3,2),(5,3))],
        cautious_variants=[compare(rows,idle_seconds=idle,low_seconds=low,cautious=True)
                  for idle,low in ((1,1),(2,2),(3,2),(5,3))],
        note='Counterfactual on successful native reference cycles; always-probe collector still sent all pings. Full brackets active; no passive equivalence, outage coverage or control parity claimed.')


class CounterCoverage:
    """Offline accounting of both endpoints, never write eligibility."""
    def __init__(self,bracketed):
        if not callable(bracketed):
            raise ValueError('Invalid counter coverage source')
        self.bracketed=bracketed
        self.previous=None
        self.counts={kind:dict(both=0,previous_only=0,current_only=0,neither=0)
                     for kind in ('full','idle','low_demand')}

    def endpoint(self):
        value=self.bracketed()
        if type(value) is not bool:
            raise ValueError('Invalid counter bracket provenance')
        return value

    def prime(self):
        self.previous=self.endpoint()

    def observe(self,kind):
        if kind not in self.counts or self.previous is None:
            raise ValueError('Invalid counter coverage interval')
        current=self.endpoint()
        category=('both' if current else 'previous_only') if self.previous else (
            'current_only' if current else 'neither')
        self.counts[kind][category]+=1
        self.previous=current

    def report(self):
        return {kind:dict(counts) for kind,counts in self.counts.items()}


def collect(*,compact_poll=False,lean_poll=False,counter_source=None,probe_source=None,
            cycle_boundary=nullcontext,counter_bracketed=None,verified_counter_source=None,paired=False):
    if type(compact_poll) is not bool or type(lean_poll) is not bool or (lean_poll and not compact_poll):
        raise ValueError('Invalid native measurement profile')
    if ((counter_source is None)!=(probe_source is None) or
            (counter_source is not None and (not lean_poll or not callable(counter_source) or
                                             not callable(probe_source))) or not callable(cycle_boundary)):
        raise ValueError('Invalid experimental measurement sources')
    if counter_bracketed is not None and (counter_source is None or not callable(counter_bracketed)):
        raise ValueError('Invalid counter coverage policy')
    if verified_counter_source is not None and (counter_source is None or not callable(verified_counter_source)):
        raise ValueError('Invalid full counter bracket policy')
    if type(paired) is not bool or (paired and (counter_bracketed is None or verified_counter_source is None)):
        raise ValueError('Paired profile requires independent parity')
    coverage=CounterCoverage(counter_bracketed) if counter_bracketed is not None else None
    stage='trusted_state'
    result=dict(schema=1,ok=False,measurement_mode='lean' if lean_poll else 'compact' if compact_poll else 'strict',
                samples=0,baseline_ready_samples=0,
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
        if mg.diagnostic_rc_options(rc):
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
        stage='projection_benchmark'
        result['projection_benchmark']=projection_benchmark()
        result['identity_benchmark']=identity_benchmark()
        result['identity_observation_benchmark']=identity_observation_benchmark()
        stage='measurement_epoch'
        durations=[]
        cpu_start=time.process_time()
        def total_cpu():
            t=os.times()
            return t.user+t.system+t.children_user+t.children_system
        combined_start=total_cpu()
        wall_start=time.monotonic()
        command_start=dict(sqm.COMMAND_COUNTS)
        observations=dict(full=0,idle=0,low_demand=0)
        traffic_sum=[0.,0.]
        traffic_peak=[0.,0.]
        cadence_rows=[]
        previous_cadence=None
        sources=(trusted_measurements.owned_sources(counter_source,probe_source,
                    verified_counters=verified_counter_source)
            if counter_source is not None else trusted_measurements.cli_sources(
                lambda:sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE)),
                tuple(sqm.TARGETS),sqm.ping))
        with sources as measurements:
            collector=measurements.collector(reader,
                evidence.identity,evidence.route,tuple(round(v*1000) for v in floors),
                compact_poll=compact_poll,lean_idle=lean_poll,lean_demand=lean_poll)
            with cycle_boundary():
                collector.prime(evidence.rates)
                if coverage is not None:
                    coverage.prime()
            next_at=time.monotonic()+1.
            transitions=0
            if paired and not coverage.previous:
                raise ValueError('Unverified initial endpoint')
            while result['samples']<COUNT:
                time.sleep(max(0,next_at-time.monotonic()))
                started=time.monotonic()
                with cycle_boundary():
                    if paired:
                        sample=collector.poll(evidence.rates,previous_bracketed=coverage.previous)
                        if sample is None:
                            transitions+=1
                            if transitions>COUNT or coverage.previous:
                                raise ValueError('Invalid counter transition')
                            coverage.prime()
                            if not coverage.previous:
                                raise ValueError('Invalid counter transition')
                            previous_cadence=None
                            next_at+=1.
                            continue
                    else:
                        sample=collector.poll(evidence.rates)
                elapsed=time.monotonic()-started
                durations.append(elapsed)
                result['samples']+=1
                result['baseline_ready_samples']+=int(sample.ready)
                result['probe_quality_samples']+=int(sample.quality)
                kind=('idle' if isinstance(sample.evidence,trusted_measurements.IdleObservation) else
                      'low_demand' if isinstance(sample.evidence,trusted_measurements.LowDemandObservation) else 'full')
                observations[kind]+=1
                if coverage is not None:
                    coverage.observe(kind)
                    if paired and kind=='full' and coverage.counts['full']['both']!=observations['full']:
                        raise ValueError('Mixed full counter interval')
                if lean_poll:
                    reference=cadence_reference_row(sample,previous_cadence)
                    cadence_rows.append(reference)
                    previous_cadence=dict(mode=reference['mode'],observed_ready=sample.ready)
                for i,v in enumerate(sample.traffic):
                    traffic_sum[i]+=v
                    traffic_peak[i]=max(traffic_peak[i],v)
                result['max_collection_ms']=max(result['max_collection_ms'],round(elapsed*1000,3))
                next_at+=1.
            # End every profile with a fresh full bracket, especially if
            # the last row was telemetry-only. No stale pair passes a lab run.
            with cycle_boundary():
                collector.state(evidence.rates)
        if paired:
            result['counter_transitions_discarded']=transitions
            result['collection_attempts']=COUNT+transitions
        result['observations']=observations
        if coverage is not None:
            result['counter_endpoint_coverage']=coverage.report()
        if lean_poll:
            result['idle_cadence_shadow']=cadence_summary(cadence_rows)
        result['traffic_mean_mbps']=[round(v/COUNT,3) for v in traffic_sum]
        result['traffic_peak_mbps']=[round(v,3) for v in traffic_peak]
        result['collection_timing']=timing(durations)
        result['measurement_cpu_ms']=round((time.process_time()-cpu_start)*1000,3)
        result['measurement_combined_cpu_ms']=round((total_cpu()-combined_start)*1000,3)
        result['measurement_elapsed_seconds']=round(time.monotonic()-wall_start,3)
        result['measurement_commands']={name:count-command_start.get(name,0)
            for name,count in sqm.COMMAND_COUNTS.items() if count>command_start.get(name,0)}
        result['ok']=result['samples']==COUNT
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError):
        result['failed_stage']=stage
    result['note']='Read-only live observations, extra ICMP probes and isolated XML projection benchmark; not effective rc configuration, write authorization or full-cycle benchmark. Measurement CPU excludes child processes; combined CPU includes reaped children.'
    return result


def lab_cli_replacement(old,rates,*,counters,probes,boundary,guard,minimum_counters):
    """Explicit stopped-lab source boundary, never automatic live fallback.

    Caller holds the stopped lifecycle lease and proves vendor/route/receipt
    invariants using guard. Retire the old collector irreversibly; do not
    transfer counters, calibration or pending observations across sources.
    The independent counter lower bound is used only to reject regression,
    not for calculating a traffic interval. Failed setup retires both epochs.
    """
    if (type(old) is not trusted_measurements.Collector or old.retired or
            not all(callable(v) for v in (counters,probes,boundary,guard)) or
            type(minimum_counters) is not tuple or len(minimum_counters)!=2 or
            any(type(v) is not int or not 0<=v<=2**64-1 for v in minimum_counters)):
        raise ValueError('Invalid laboratory replacement request')
    # The caller cannot lower the last successfully observed counter
    # floor. An externally verified higher bound may tighten it.
    if old.previous is not None:
        minimum_counters=tuple(max(a,b) for a,b in zip(minimum_counters,old.previous[1]))
    old.retire()
    fresh=trusted_measurements.Collector(old.reader,counters,probes,old.identity,
        old.route,old.floors,compact_poll=old.compact_poll,lean_idle=old.lean_idle,
        lean_demand=old.lean_demand)
    try:
        with boundary():
            guard()
            fresh.prime(rates,minimum_counters=minimum_counters)
            guard()
        return fresh
    except BaseException:
        fresh.retire()
        raise


def check_cli_profile_scope(interface,names,route,local):
    from passive_scope_shadow import check_cli_scope
    return check_cli_scope(interface,names,route,local)


def native_profile(*,use_native,native_counters=None,native_echo=None,verify_full=False,paired=False,reference_endpoint=False,_pin=None):
    """Stopped-only guarded profile; compare CLI with native counter + echo.

    No production installation or write permission. Both profiles hold the
    same lifecycle and vendor guards; compile/load cost is outside the
    reported measurement interval. No mid-epoch fallback to CLI.
    """
    if type(use_native) is not bool:
        raise ValueError('Invalid native profile selection')
    if any(v is not None and type(v) is not bool for v in (native_counters,native_echo)):
        raise ValueError('Invalid native source selection')
    if use_native and (native_counters is not None or native_echo is not None):
        raise ValueError('Ambiguous native source selection')
    counter_native=use_native if native_counters is None else native_counters
    echo_native=use_native if native_echo is None else native_echo
    if type(verify_full) is not bool or (verify_full and (not counter_native or (echo_native and reference_endpoint is not True))):
        raise ValueError('Invalid full counter bracket profile')
    mode={ (False,False):'guarded_cli',(True,False):'guarded_counter',
        (False,True):'guarded_echo',(True,True):'guarded_native'}[counter_native,echo_native]
    if type(paired) is not bool or (paired and not verify_full):
        raise ValueError('Paired profile requires verified reads')
    if verify_full:
        mode='guarded_counter_paired' if paired else 'guarded_counter_full'
    if type(reference_endpoint) is not bool or (reference_endpoint and not paired):
        raise ValueError('Reference endpoints require paired verification')
    if reference_endpoint:
        mode='guarded_native_pair' if echo_native else 'guarded_counter_reference'
    from contextlib import ExitStack,contextmanager
    from ipaddress import IPv4Address
    import native_library
    import native_rc5_acceptance as acceptance
    import native_counter_shadow as counters
    import native_echo_shadow as echo
    import native_echo
    from broker_policy import ProbeEpochFault
    import native_api_shadow as shadow
    result=dict(schema=1,ok=False,production_authorization=False,native_backend_active=False,
                measurement_mode=mode)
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
            if _pin is not None:
                stage='comparison_scope'
                if not _pin:
                    _pin.append(before.copy())
                elif _pin!=[before]:
                    raise ValueError('Stopped comparison scope changed')
            iface=sqm.IFACE
            route=sqm.route_identity()
            names=tuple(sqm.TARGETS)
            local=echo.local_address(sqm.wan_interface_observation())
            targets=tuple(IPv4Address(v).packed for v in names)
            echo.scope(local,targets)
            gate=echo.FirewallEpoch()
            def guard():
                lease()
                check_cli_profile_scope(iface,names,route,local)
            def cli_counters():
                return sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',iface))
            reference=counters.LinkReference(iface) if counter_native else None
            native_reads=parity=echo_rounds=0
            replies_by_target=[0,0,0]
            counter_cost=[]
            probe_cost=[]
            stage='setup'
            # Pin the same vendor generation before compilation, loading
            # or descriptor creation. Never silently adopt a later stamp.
            with gate.hold() as generation:
                guard()
                if counter_native:
                    stage='compile'
                    data=shadow.read_source(counters.SOURCE)
                    library=stack.enter_context(native_library.counter_library(data,hashlib.sha256(data).hexdigest(),guard))
                    stage='load'
                    adapter=counters.ReferenceEndpoint if reference_endpoint else counters.PinnedCounter
                    pinned=adapter(counters.CounterReader(library),iface,reference,parity_interval=10,max_parity_seconds=10)
                    stack.callback(pinned.retire)
                if not echo_native:
                    pool=stack.enter_context(ThreadPoolExecutor(max_workers=3))
                stage='setup'
                if echo_native:
                    def observe_local(interface):
                        if sqm.IFACE!=interface:
                            raise ValueError('Echo interface changed')
                        return echo.local_address(sqm.wan_interface_observation())
                    factory=native_echo.finite_echo_factory(local,observe_local)
                    echo_probe=stack.enter_context(factory(iface,names,guard))
                guard()
            @contextmanager
            def boundary():
                with gate.hold(generation):
                    guard()
                    yield
                    guard()
            def counter(verify=False):
                started=counters.combined_cpu()
                if counter_native:
                    values=pinned.read(verify=verify)
                    reference.check(pinned.index)
                else:
                    values=cli_counters()
                counter_cost.append(counters.combined_cpu()-started)
                return values
            probe_failure=None
            def probe():
                nonlocal echo_rounds,probe_failure
                started=counters.combined_cpu()
                try:
                    values=echo_probe() if echo_native else tuple(pool.map(sqm.ping,names))
                except ProbeEpochFault as exc:
                    probe_failure=exc.reason
                    raise
                probe_cost.append(counters.combined_cpu()-started)
                echo.valid_replies(values)
                for i,value in enumerate(values):
                    replies_by_target[i]+=int(value is not None)
                echo_rounds+=1
                return values
            stage='measurement'
            measured=collect(compact_poll=True,lean_poll=True,counter_source=counter,
                             probe_source=probe,cycle_boundary=boundary,
                             counter_bracketed=(lambda:pinned.last_bracketed) if counter_native else None,
                             verified_counter_source=(lambda:counter(verify=True)) if verify_full else None,paired=paired)
            if measured.get('ok') is not True:
                refused=dict(result,failed_stage=stage,measurement_failure=measured.get('failed_stage'))
                if counter_native and pinned.failure is not None:
                    refused['counter_failure']=pinned.failure
                if probe_failure is not None:
                    refused['probe_failure']=probe_failure
                return refused
            stage='accounting'
            if (echo_rounds!=measured.get('collection_attempts',COUNT) or
                    len(probe_cost)!=echo_rounds or not counter_cost or
                    any(not 0<=value<60 for value in counter_cost+probe_cost)):
                raise ValueError('Measurement accounting incomplete')
            result['source_cost']=dict(counter_calls=len(counter_cost),probe_rounds=echo_rounds,
                replies_by_target=replies_by_target,counter_cpu_ms=round(sum(counter_cost)*1000,3),
                probe_cpu_ms=round(sum(probe_cost)*1000,3),
                counter_cpu_ms_per_sample=round(sum(counter_cost)*1000/COUNT,4),
                probe_cpu_ms_per_sample=round(sum(probe_cost)*1000/COUNT,4),
                note='Process and reaped child CPU inside source calls, including prime and discarded transitions. Excludes outer guards and final checks.')
            stage='final_state'
            with boundary():
                if counter_native:
                    counter(verify=True)
                    native_reads=pinned.direct_reads if reference_endpoint else pinned.native_reads
                    if reference.calls!=pinned.parity_checks*(1 if reference_endpoint else 2):
                        raise ValueError('Reference count mismatch')
                    parity=pinned.parity_checks
                if acceptance.stopped_observation(lease)!=before:
                    raise ValueError('Stopped state changed')
            result.update(measured,measurement_mode=mode,
                counter_cli_reads_including_final=reference.calls if counter_native else None,
                native_counter_reads_including_final=native_reads,counter_cli_parity_checks=parity,
                probe_rounds=echo_rounds,production_authorization=False,native_backend_active=False)
            result['note']='Stopped guarded laboratory profile; setup and final parity excluded from measurement CPU. Guard commands included during measurement. Sequential load may differ; no write authority or production activation.'
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,
            RecursionError,OverflowError,subprocess.SubprocessError) as exc:
        result['ok']=False
        result['failed_stage']=stage
        if stage=='lease':
            result.update(acceptance.lease_diagnostic(exc))
        if stage=='compile':
            result['failure_code']=shadow.compile_failure(exc)
        if isinstance(exc,counters.CounterEpochFault):
            result['counter_failure']=exc.reason
        if isinstance(exc,ProbeEpochFault):
            result['probe_failure']=exc.reason
    return result


def compare_profiles():
    """Sequential stopped CLI and paired profiles. Never expose the local pin."""
    result=dict(schema=1,ok=False,native_backend_active=False,production_authorization=False,
                measurement_mode='compare_pair',profiles=[])
    pin=[]
    for name,options in (('cli',dict(use_native=False)),
                         ('pair',dict(use_native=True,verify_full=True,paired=True,reference_endpoint=True))):
        row=native_profile(**options,_pin=pin)
        if row.get('ok') is not True:
            result['failed_profile']=name
            result['failure']={k:row[k] for k in ('failed_stage','failure_code','measurement_failure',
                'counter_failure','probe_failure','note') if k in row}
            return result
        result['profiles'].append({k:row[k] for k in ('measurement_mode','samples','observations',
            'collection_timing','measurement_commands','source_cost','measurement_combined_cpu_ms',
            'traffic_mean_mbps','traffic_peak_mbps','counter_endpoint_coverage',
            'counter_transitions_discarded','collection_attempts','counter_cli_reads_including_final',
            'native_counter_reads_including_final') if k in row})
    cli,pair=result['profiles']
    if (len(pin)!=1 or cli.get('samples')!=COUNT or pair.get('samples')!=COUNT or
            pair['counter_endpoint_coverage']['full']['both']!=pair['observations']['full']):
        result['failed_stage']='comparison_incomplete'
        return result
    result.update(ok=True,delta_ms_per_sample={
        field:round((pair['source_cost'][field]-cli['source_cost'][field])/COUNT,4)
        for field in ('counter_cpu_ms','probe_cpu_ms')},
        combined_delta_ms_per_sample=round((pair['measurement_combined_cpu_ms']-
            cli['measurement_combined_cpu_ms'])/COUNT,4),
        note='Pair minus CLI. Sequential traffic and calibration may differ. Includes discarded attempts. No service activation.')
    return result


def main():
    import sys
    if (platform.system()!='FreeBSD' or os.geteuid()!=0 or
            sys.argv[1:] not in ([],['--projection-only'],['--compact-poll'],['--lean-poll'],['--native-poll'],['--guarded-cli-poll'],['--native-counter-poll'],['--native-echo-poll'],['--native-counter-full-poll'],['--native-counter-paired-poll'],['--native-counter-reference-poll'],['--native-pair-poll'],['--compare-native-pair'])):
        print(json.dumps(dict(schema=1,ok=False,error='native_root_fixture_required')))
        return 2
    mode=sys.argv[1:]
    if mode==['--compare-native-pair']:
        report=compare_profiles()
    elif mode==['--native-pair-poll']:
        report=native_profile(use_native=True,verify_full=True,paired=True,reference_endpoint=True)
    elif mode==['--native-counter-reference-poll']:
        report=native_profile(use_native=False,native_counters=True,verify_full=True,paired=True,reference_endpoint=True)
    elif mode==['--native-counter-paired-poll']:
        report=native_profile(use_native=False,native_counters=True,verify_full=True,paired=True)
    elif mode==['--native-counter-full-poll']:
        report=native_profile(use_native=False,native_counters=True,verify_full=True)
    elif mode in (['--native-counter-poll'],['--native-echo-poll']):
        report=native_profile(use_native=False,native_counters=mode==['--native-counter-poll'],
                              native_echo=mode==['--native-echo-poll'])
    elif mode in (['--native-poll'],['--guarded-cli-poll']):
        report=native_profile(use_native=mode==['--native-poll'])
    else:
        report=benchmark_only() if mode==['--projection-only'] else collect(
            compact_poll=mode in (['--compact-poll'],['--lean-poll']),lean_poll=mode==['--lean-poll'])
    print(json.dumps(report,sort_keys=True,indent=2))
    return 0 if report['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())

"""Source-only native broker entry adapter for a future supervisor launch.

No CLI, no automatic activation, no account provisioning. Effective settings
are passed by the trusted supervisor, not reconstructed from GUI telemetry.
"""
from contextlib import ExitStack, contextmanager, nullcontext
import os
from dataclasses import dataclass,asdict
import json
import math
from pathlib import Path
import secrets
import subprocess
import time

import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import launch_identity
from identity_system import IdentitySourceError
import native_backend
import regulation_cycle
import session_lifecycle
import trusted_measurements
import worker_runtime
import upgrade

STATE=Path('/var/db/adaptive_sqm')


@dataclass(frozen=True)
class Config:
    interface: str
    binding: str
    targets: tuple
    floor_specs: tuple
    caps: tuple
    thresholds: tuple
    count: int | None

    def validate(self):
        if (type(self.interface) is not str or
                not sqm.re.fullmatch(r'[A-Za-z0-9_]{1,15}',self.interface) or self.interface=='auto' or
                not broker_policy.token(self.binding) or
                type(self.targets) is not tuple or len(self.targets)!=3 or
                any(type(v) is not str for v in self.targets) or
                tuple(sqm.probe_targets(','.join(self.targets)))!=self.targets or
                (self.count is not None and (type(self.count) is not int or not 1<=self.count<=86400))):
            raise ValueError('Invalid trusted supervisor configuration')
        for pair in (self.floor_specs,self.caps):
            if (type(pair) is not tuple or len(pair)!=2 or
                    any(v is not None and (type(v) not in (int,float) or
                        not math.isfinite(v) or not .001<=v<=sqm.TECH_MAX or
                        abs(v*1000-round(v*1000))>1e-6) for v in pair)):
                raise ValueError('Invalid trusted rate bounds')
        worker_runtime.settings([1000,1000],[1,1],[2000,2000],self.thresholds)
        return self

    def encode(self):
        self.validate()
        return json.dumps(dict(schema=1,**asdict(self)),separators=(',',':'),allow_nan=False)

    @classmethod
    def decode(cls,data):
        if type(data) is not str or not 1<=len(data)<=2048 or not data.isascii():
            raise ValueError('Invalid supervisor configuration frame')
        row=json.loads(data,object_pairs_hook=broker_policy.unique)
        fields={'schema','interface','binding','targets','floor_specs','caps','thresholds','count'}
        if (type(row) is not dict or set(row)!=fields or
                type(row['schema']) is not int or row['schema']!=1):
            raise ValueError('Invalid supervisor configuration fields')
        del row['schema']
        for key in ('targets','floor_specs','caps','thresholds'):
            if type(row[key]) is not list:
                raise ValueError('Invalid supervisor configuration array')
            row[key]=tuple(row[key])
        return cls(**row).validate()

    def bounds(self,rates):
        values=tuple(v/1000 for v in rates)
        floors=tuple(round(v*1000) for v in sqm.resolve_floors(self.floor_specs,values))
        caps=tuple(round((sqm.TECH_MAX if v is None else v)*1000) for v in self.caps)
        worker_runtime.settings(list(rates),list(floors),list(caps),self.thresholds)
        return floors,caps


def from_supervisor(args,binding,count):
    """Freeze the effective, already parsed supervisor arguments."""
    thresholds=sqm.profile_thresholds(args.profile,args.increase_rtt,args.decrease_rtt,args.severe_rtt)
    return Config(args.resolved_interface,binding,tuple(args.probe_targets),
                  (args.min_down,args.min_up),(args.max_down,args.max_up),
                  thresholds,count).validate()


def runtime_source_fingerprint(identity,own_rc,binding,config):
    """The same exact scope for runtime and stopped operating-rate review."""
    return broker_evidence.fingerprint([identity,own_rc,binding,config.interface,
        config.targets,config.floor_specs,config.caps,config.thresholds])


def wait_next(collector,stopping,clock=time.monotonic,sleep=time.sleep):
    """Schedule from the last counter acquisition, including after reprime."""
    if collector.previous is None:
        raise ValueError('Counter interval unavailable')
    # Compensate only for measured pre-counter work. Never chase missed
    # deadlines or transfer an estimate to a different counter epoch.
    lead=getattr(collector,'acquisition_lead',None)
    credit=0.
    paired=getattr(collector,'paired_commit',False) is True
    cap=.28 if getattr(collector,"paired_gain",False) is True else .24 if getattr(collector,"compact_commit",False) is True else (.20 if paired else .15)
    if (type(lead) is tuple and len(lead)==2 and lead[0] is collector.previous
            and type(lead[1]) in (int,float) and 0<=lead[1]<=cap):
        credit=lead[1]
    jitter=.12 if paired and getattr(collector,"refresh_commit",False) is True else (.10 if paired else .05)
    deadline=collector.previous[0]+1.-credit
    while not stopping():
        remaining=deadline-clock()
        if remaining<=0:
            if getattr(collector,'operation_stats',None) is not None:
                # Include bounded scheduler oversleep, never a missed cycle.
                released=clock()
                collector.poll_release=(collector.previous,deadline if 0<=released-deadline<=jitter else released)
            return
        sleep(min(.1,remaining))


def reset_observation(backend,config,initial):
    """Recognize only a settled, source-pinned reset to configured rates."""
    p=backend.policy
    if (p.pending is not None or backend.prepared is not None or
            backend.gain.probe is not None):
        raise ValueError('Reload intersects an unresolved write')
    backend.guard()
    evidence=backend.reader.collect()
    p.verify(evidence,evidence.rates,p.clock())
    live=backend.snapshot(evidence.rates)
    journal=backend.journal(live)
    fields={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
    if (set(journal)-fields-{'suspended','boot_epoch'} or not fields<=set(journal) or
            journal.get('suspended',False) is not False or
            journal['initial']!=[v/1000 for v in initial] or
            journal['allowed']!=[[v/1000 for v in p.rates]]):
        raise ValueError('Reload recovery receipt not settled')
    data=sqm.config_bytes()
    selected=sqm.binding_rules(sqm.BINDING)
    inventory=sqm.collect_inventory(config.interface,selected)
    configured=sqm.reload_evidence(data,inventory,sqm.BINDING,p.route)
    if (configured['binding_token']!=config.binding or
            tuple(sqm.creation_rate(v) for v in configured['rates_mbps'])!=evidence.rates or
            sqm.config_bytes()!=data or backend.reader.sources()!=backend.reader.source or
            backend.reader.route()!=p.route or backend.ops.read_recovery(backend.path)!=journal):
        raise ValueError('Reload configured pair or source changed')
    config.bounds(evidence.rates)
    backend.guard()
    return journal,configured,live


class BootRecoveryDeferred(ValueError):
    """Temporary loss of read-only readiness before the first archival write."""
    def __init__(self,reason):
        if reason not in ('wan_interface_missing','wan_no_ipv4','probe_route_mismatch',
                          'probe_quorum_lost','route_changed','evidence_freshness_expired'):
            raise ValueError('Unknown boot recovery deferral')
        super().__init__('Boot recovery readiness deferred')
        self.reason=reason


def startup_readiness_reason(exc):
    if isinstance(exc,broker_evidence.RouteObservationChanged):
        return 'route_changed'
    if isinstance(exc,broker_evidence.EvidenceFreshnessExpired):
        return 'evidence_freshness_expired'
    if isinstance(exc,(sqm.RouteUnavailable,sqm.WANInterrupted)) and exc.reason in (
            'wan_interface_missing','wan_no_ipv4','probe_route_mismatch','probe_quorum_lost','route_changed'):
        return exc.reason
    return None


@contextmanager
def startup_observation(gate,epoch,reader,*,stopping,progress,retry=False,
                        clock=time.monotonic,sleep=time.sleep,boot_review=None):
    """Retry only startup readiness and explicitly pre-archive boot deferrals.

    The body of this context, all ambiguous observations, and any failure
    after a durable archive attempt remain terminal.
    """
    started=clock()
    while not stopping():
        progress()
        with ExitStack() as stack:
            try:
                stamp=stack.enter_context(gate.hold(epoch,stopping=stopping)
                                          if gate else nullcontext())
            except FileNotFoundError as exc:
                if not retry or gate is None or exc.filename!=os.fspath(gate.path):
                    raise
            except ValueError as exc:
                if not retry or str(exc) not in ('Vendor reload lock busy','Stop requested before vendor lease'):
                    raise
                if str(exc)=='Stop requested before vendor lease' and not stopping():
                    raise
            else:
                try:
                    evidence=reader.collect()
                except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged,
                        broker_evidence.EvidenceFreshnessExpired) as exc:
                    if not retry or startup_readiness_reason(exc) is None:
                        raise
                else:
                    if stopping():
                        break
                    if boot_review is not None:
                        try:
                            evidence=boot_review(evidence)
                        except BootRecoveryDeferred:
                            if not retry:
                                raise
                        else:
                            yield stamp,evidence
                            return
                    else:
                        # Yield outside readiness catches: later mutations
                        # and controller startup errors cannot be replayed.
                        yield stamp,evidence
                        return
        delay=2. if clock()-started<60. else 5.
        deadline=clock()+delay
        while not stopping() and clock()<deadline:
            sleep(min(.25,max(0.,deadline-clock())))
    yield None,None


def kernel_boot_token():
    return sqm.kernel_boot_token()


def boot_recovery_candidate(journal,boot,reader,config,live,configured,*,reload_record=None):
    """Same-boot continuation also requires an exact interrupted archive."""
    if reload_record is not None:
        if (reload_record['journal']!=journal or journal['boot_epoch']['boot']!=boot or
                journal['route']!=configured['route'] or not broker_policy.token(configured['config_sha256']) or
                dict(reload_record['evidence'],config_sha256=configured['config_sha256'])!=configured):
            raise ValueError('Boot recovery observation changed')
    fields={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
    receipt=journal.get('boot_epoch')
    if (not broker_policy.token(boot) or not sqm.valid_boot_epoch(receipt) or
            (receipt['boot']==boot and reload_record is None) or receipt['source']!=reader.source or
            type(journal.get('schema')) is not int or journal['schema']!=1 or
            not fields<=set(journal) or set(journal)-fields-{'suspended','unconfirmed_increase','boot_epoch'} or
            not broker_policy.token(journal['route']) or
            journal.get('suspended',False) is not False or
            journal['binding_token']!=config.binding or
            tuple(journal['probe_targets'])!=config.targets):
        raise ValueError('Boot recovery provenance not verified')
    def pair(values):
        if type(values) is not list or len(values)!=2:
            raise ValueError('Boot recovery rate receipt invalid')
        return tuple(sqm.creation_rate(v) for v in values)
    initial=pair(journal['initial'])
    allowed=journal['allowed']
    if type(allowed) is not list or not 1<=len(allowed)<=2:
        raise ValueError('Boot recovery rate receipt invalid')
    permitted=[pair(v) for v in allowed]
    if len(permitted)==2 and sum(a!=b for a,b in zip(*permitted))!=1:
        raise ValueError('Boot recovery rate receipt invalid')
    if 'unconfirmed_increase' in journal:
        marker=journal['unconfirmed_increase']
        if (type(marker) is not dict or set(marker)!={'direction','before','after'} or
                type(marker['direction']) is not int or marker['direction'] not in (0,1)):
            raise ValueError('Boot recovery rate receipt invalid')
        i=marker['direction']
        before,after=pair(marker['before']),pair(marker['after'])
        if after[i]<=before[i] or after[1-i]!=before[1-i]:
            raise ValueError('Boot recovery rate receipt invalid')
    _,rates=broker_evidence.snapshot_fields(live)
    if (sqm.normalized((live[0],live[2]))!=journal['identity'] or rates!=initial or
            pair(configured['rates_mbps'])!=initial or
            configured['binding_token']!=config.binding or
            configured['interface']!=config.interface or
            tuple(configured['probe_targets'])!=config.targets or
            not broker_policy.token(configured['route'])):
        raise ValueError('Boot recovery configured pair not verified')
    config.bounds(initial)
    return initial


def retire_boot_recovery(state,reader,config,boot,guard,stopping,*,boot_check=kernel_boot_token,
                         expected_journal=None,allow_readiness_retry=False,progress=lambda:None):
    """Caller owns supervisor/writer/vendor leases. Never restore old rates."""
    path=state/'recovery.json'
    reload_record=(sqm.interrupted_reload(state,expected_journal,boot)
                   if expected_journal is not None else None)
    def read(*,pre_archive=False):
        guard()
        if stopping() or boot_check()!=boot or reader.sources()!=reader.source:
            raise ValueError('Boot recovery observation changed')
        journal=sqm.read_recovery(path)
        if expected_journal is not None and journal!=expected_journal:
            raise ValueError('Boot recovery observation changed')
        # Never treat a generic same-boot receipt as reboot evidence.
        if reload_record is not None and sqm.interrupted_reload(state,journal,boot)!=reload_record:
            raise ValueError('Boot recovery observation changed')
        receipt=journal.get('boot_epoch')
        if (not broker_policy.token(boot) or not sqm.valid_boot_epoch(receipt) or
                (receipt['boot']==boot and reload_record is None) or receipt['source']!=reader.source):
            raise ValueError('Boot recovery provenance not verified')
        try:
            evidence=reader.collect()
        except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged,
                broker_evidence.EvidenceFreshnessExpired) as exc:
            reason=startup_readiness_reason(exc)
            if pre_archive and allow_readiness_retry and reason is not None:
                raise BootRecoveryDeferred(reason) from exc
            raise
        live=reader.snapshot()
        signature,rates=broker_evidence.snapshot_fields(live)
        if (rates!=evidence.rates or evidence.identity!=broker_evidence.fingerprint(
                [reader.source,signature]) or evidence.quorum is not True):
            raise ValueError('Boot recovery observation changed')
        data=sqm.config_bytes()
        inventory=sqm.collect_inventory(config.interface,sqm.binding_rules(sqm.BINDING))
        configured=sqm.reload_evidence(data,inventory,sqm.BINDING,evidence.route)
        boot_recovery_candidate(journal,boot,reader,config,live,configured,reload_record=reload_record)
        if (configured['route']!=evidence.route or reader.snapshot()!=live or
                reader.route()!=evidence.route or reader.sources()!=reader.source or
                sqm.config_bytes()!=data or sqm.read_recovery(path)!=journal):
            raise ValueError('Boot recovery observation changed')
        guard()
        progress()
        return journal,configured,live
    first=read(pre_archive=True)
    if read(pre_archive=True)!=first:
        raise ValueError('Boot recovery observation changed')
    if reload_record is not None:
        # The durable archive already exists. Never overwrite it or an
        # unrelated boot archive. All three live reads must agree exactly.
        if read()!=first or sqm.interrupted_reload(state,first[0],boot)!=reload_record:
            raise ValueError('Boot recovery observation changed')
    else:
        archive=state/'last-boot-recovery.json'
        if os.path.lexists(archive):
            previous=sqm.bounded_private_json(archive,262144)
            if (type(previous) is not dict or set(previous)!={'schema','reason','journal','evidence'} or
                    type(previous['schema']) is not int or previous['schema']!=1 or
                    previous['reason']!='verified_new_boot_configured_pair'):
                raise ValueError('Unknown boot recovery archive')
        record=dict(schema=1,reason='verified_new_boot_configured_pair',
                    journal=first[0],evidence=first[1])
        sqm.atomic_json(archive,record)
        if sqm.bounded_private_json(archive,262144)!=record or read()!=first:
            raise ValueError('Boot recovery observation changed')
    if stopping():
        raise ValueError('Boot recovery observation changed')
    guard()
    path.unlink()
    sync_dir(state)
    sqm.emit(event='isolated_configured_reset' if reload_record is not None else 'isolated_boot_recovery',
             automatic=True,outcome='completed')
    signature,rates=broker_evidence.snapshot_fields(first[2])
    return broker_evidence.fingerprint([reader.source,signature]),first[1]['route'],rates



class BootStartupReview:
    """One startup admission; retain the exact old receipt across deferrals."""
    def __init__(self,state,reader,config,guard,stopping,progress,*,boot_check=kernel_boot_token):
        self.state,self.reader,self.config=Path(state),reader,config
        self.guard,self.stopping,self.progress=guard,stopping,progress
        self.boot_check=boot_check
        self.boot=self.receipt=self.wait_reason=None

    def __call__(self,evidence):
        current_boot=self.boot_check()
        if self.receipt is not None and current_boot!=self.boot:
            raise ValueError('Boot recovery observation changed')
        self.boot=current_boot
        journal_path=self.state/'recovery.json'
        if not os.path.lexists(journal_path):
            if self.receipt is not None:
                raise ValueError('Boot recovery observation changed')
            return evidence
        observed=sqm.read_recovery(journal_path)
        if self.receipt is None:
            self.receipt=observed
        elif self.receipt!=observed:
            raise ValueError('Boot recovery observation changed')
        try:
            recovered=retire_boot_recovery(self.state,self.reader,self.config,self.boot,
                self.guard,self.stopping,boot_check=self.boot_check,expected_journal=self.receipt,
                allow_readiness_retry=True,progress=self.progress)
        except BootRecoveryDeferred as exc:
            if self.wait_reason!=exc.reason:
                sqm.emit(event='isolated_boot_recovery_wait',reason=exc.reason,outcome='waiting')
                self.wait_reason=exc.reason
            raise
        # The archive has already been attempted. Never turn failure here
        # into a retry of the archival transaction.
        fresh=self.reader.collect()
        if (fresh.identity,fresh.route,fresh.rates)!=recovered:
            raise ValueError('Boot recovery observation changed')
        return fresh


def route_rebind_observation(backend,config,initial,*,allow_original_route=False,
                             allow_configured_reset=False):
    """Read-only new WAN epoch proof; never authorize old-route restoration.

    Old policy must be closed and completely settled, with no pending gain.
    Preserve the original recovery target even when the live pair is adapted.
    A caller holding a verified changed vendor generation may also prove
    that the entire pair has already reset to its original configured rates.
    This is an archival path only, never a new write permission.
    """
    if type(allow_configured_reset) is not bool:
        raise ValueError('Invalid configured reset policy')
    p=backend.policy
    if (not p.closed or p.pending is not None or backend.prepared is not None or
            backend.gain.probe is not None or
            not broker_policy.token(config.binding)):
        raise ValueError('WAN rebind requires settled policy')
    backend.guard()
    evidence=backend.reader.collect()
    reset=(allow_configured_reset and p.rates!=initial and evidence.rates==initial)
    if (evidence.identity!=p.identity or (evidence.route==p.route and not allow_original_route) or
            not broker_policy.token(evidence.route) or (evidence.rates!=p.rates and not reset) or
            evidence.quorum is not True or not 0<=p.clock()-evidence.measured_at<=2):
        raise ValueError('WAN rebind evidence mismatch')
    live=backend.snapshot(evidence.rates)
    journal=backend.journal(live)
    required={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
    if (not required<=set(journal) or set(journal)-required-{'suspended','boot_epoch'} or
            journal.get('suspended',False) is not False or
            journal['initial']!=[v/1000 for v in initial] or
            journal['allowed']!=[[v/1000 for v in p.rates]] or
            journal['binding_token']!=config.binding or
            tuple(journal['probe_targets'])!=config.targets):
        raise ValueError('WAN rebind receipt not settled')
    data=sqm.config_bytes()
    inventory=sqm.collect_inventory(config.interface,sqm.binding_rules(sqm.BINDING))
    configured=sqm.reload_evidence(data,inventory,sqm.BINDING,evidence.route,
        authorized_live_rates=tuple(v/1000 for v in evidence.rates))
    if (configured['binding_token']!=config.binding or
            configured['route']!=evidence.route or
            configured['interface']!=config.interface or
            configured['probe_targets']!=list(config.targets) or
            tuple(sqm.creation_rate(v) for v in configured['rates_mbps'])!=initial or
            sqm.config_bytes()!=data or backend.reader.sources()!=backend.reader.source or
            backend.ops.read_recovery(backend.path)!=journal):
        raise ValueError('WAN rebind configured pair or source changed')
    observed_route=backend.reader.route()
    if observed_route!=evidence.route:
        if broker_policy.token(observed_route):
            raise broker_evidence.RouteObservationChanged('WAN rebind route changed during observation')
        raise ValueError('Invalid route evidence')
    floors,caps=config.bounds(initial)
    if not all(lo<=v<=hi for lo,v,hi in zip(floors,p.rates,caps)):
        raise ValueError('WAN rebind settled pair outside original bounds')
    backend.guard()
    return journal,configured,live


class WanRenewalStopped(Exception):
    """Requested stop before any journal replacement or restoration."""


def same_rebind_scope(first,second):
    """Only route token may differ; never excuse changes to shaper or config."""
    return (first[0]==second[0] and first[2]==second[2] and
            dict(first[1],route=second[1]['route'])==second[1])


def settle_route_rebind(gate,epoch,backend,config,initial,*,stopping,progress,
                        clock=time.monotonic,sleep=time.sleep,continuous=False,
                        follow_generation=False):
    """Fresh stable route proof under a single verified vendor generation.

    In opt-in continuous recovery, a new generation restarts the quiet
    interval. Each observation still pins the same owned shaper and exact
    settled pair. Never authorize an unknown rate or an unresolved receipt.

    Continuous service waits without writes for ordinary network churn.
    A finite fixture retains the original 120-second/60-attempt budget.
    Once mutation begins, no error can restart this procedure.
    """
    if type(follow_generation) is not bool or (follow_generation and not continuous):
        raise ValueError('Invalid WAN generation recovery policy')
    started=clock()
    deadline=started+120.
    committing=False
    observed_generation=epoch
    generation_times=[]

    def generation(stamp):
        nonlocal observed_generation,generation_times
        if stamp!=observed_generation:
            now=clock()
            generation_times=[t for t in generation_times if now-t<300.]
            if len(generation_times)>=6:
                raise ValueError('Excessive firewall generations during WAN recovery')
            generation_times.append(now)
            observed_generation=stamp
    def check_time():
        if stopping():
            if continuous and not committing:
                raise WanRenewalStopped()
            raise ValueError('WAN rebind interrupted or expired')
        if (not continuous or committing) and clock()>=deadline:
            raise ValueError('WAN rebind interrupted or expired')

    def read():
        check_time()
        return route_rebind_observation(backend,config,initial,allow_original_route=continuous,
            allow_configured_reset=follow_generation and observed_generation!=epoch)

    def retryable(exc):
        if isinstance(exc,broker_evidence.RouteObservationChanged):
            return continuous
        return exc.reason in ('wan_interface_missing','wan_no_ipv4',
                              'probe_route_mismatch','probe_quorum_lost') or (
                              continuous and exc.reason=='route_changed')

    attempts=0
    while continuous or attempts<60:
        attempts+=1
        check_time()
        try:
            with gate.hold(None if follow_generation else epoch,stopping=stopping) as stamp:
                generation(stamp)
                first=read()
        except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged) as exc:
            if not retryable(exc):
                raise
            check_time()
            progress()
            interval=5. if continuous and clock()-started>=60. else 2.
            sleep(interval if continuous else min(interval,max(0.,deadline-clock())))
            continue
        quiet=clock()+15.
        while clock()<quiet:
            check_time()
            progress()
            sleep(min(1.,max(0.,quiet-clock())))
        check_time()
        with gate.hold(None if follow_generation else epoch,stopping=stopping) as confirmed:
            generation(confirmed)
            if confirmed!=stamp:
                # Do not bridge a quiet proof across a vendor reload.
                continue
            try:
                second=read()
            except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged) as exc:
                if not continuous or not retryable(exc):
                    raise
                continue
            if second!=first:
                if continuous and same_rebind_scope(first,second):
                    continue
                raise ValueError('WAN rebind evidence changed during quiet interval')
            committing=True
            if continuous:
                deadline=clock()+120.
            if broker_evidence.snapshot_fields(first[2])[1]==initial:
                # Exact original pair is already live, independently proved
                # against persistent config and unchanged settled receipt.
                # No restoration writes are needed (even if the old
                # broker's final adapted pair was different).
                archive_reset(backend,first,read,wan=True)
            else:
                restore_rebound_pair(backend,first,read,allow_original_route=continuous,
                    stopping=lambda:stopping() or clock()>=deadline)
            return (confirmed,first[1]['route']) if follow_generation else first[1]['route']
    raise ValueError('WAN rebind interrupted or expired')


def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class ReloadObservationChanged(ValueError):
    """Only the XML digest or a verified route changed before unlink."""


def compare_reload(first,current,message):
    if current==first:
        return
    if (type(current) is tuple and len(current)==3 and first[0]==current[0] and first[2]==current[2]
            and broker_policy.token(first[1].get('config_sha256'))
            and broker_policy.token(current[1].get('config_sha256'))
            and broker_policy.token(first[1].get('route')) and broker_policy.token(current[1].get('route'))
            and dict(first[1],config_sha256=current[1]['config_sha256'],route=current[1]['route'])==current[1]):
        raise ReloadObservationChanged(message)
    raise ValueError(message)


def archive_reset(backend,observation,read,*,wan=False,adapted=False):
    """Archive the old settled receipt durably, with no kernel writes."""
    journal,configured,_=observation
    compare_reload(observation,read(),'Reload evidence changed before archive')
    state=backend.path.parent
    # Bound automatic disk use: retain the most recent verified automatic
    # archive only. Administrator-created recovery-retired-* archives are
    # never touched. Never adopt or overwrite an unrecognized file.
    archive=state/('last-wan-adapted-recovery.json' if adapted else
                   'last-wan-recovery.json' if wan else 'last-reload-recovery.json')
    reason=('settled_adapted_after_wan_epoch_change' if adapted else
            'configured_initial_after_wan_epoch_change' if wan else
            'configured_reset_after_vendor_generation_change')
    if archive.exists() or archive.is_symlink():
        previous=sqm.bounded_private_json(archive,131072)
        if (type(previous) is not dict or
                set(previous)!={'schema','reason','automatic','evidence','retired_at','journal'} or
                previous['schema']!=1 or previous['automatic'] is not True or
                previous['reason']!=reason):
            raise ValueError('Unrecognized automatic reload archive')
    record=dict(schema=1,reason=reason,
                automatic=True,evidence=configured,retired_at=time.time(),journal=journal)
    sqm.atomic_json(archive,record)
    if sqm.bounded_private_json(archive,131072)!=record:
        raise ValueError('Reload archive verification failed')
    compare_reload(observation,read(),'Reload evidence changed after archive')
    backend.guard()
    if not adapted:
        backend.path.unlink()
        sync_dir(state)


def restore_rebound_pair(backend,observation,read,*,stopping,allow_original_route=False):
    """Durable route-only journal replacement, then guarded original-pair restore.

    Never remove an adapted receipt before its successor is durable. A crash
    before replacement leaves the old route receipt; after replacement the
    existing recovery writer can resume on the newly verified route.
    """
    journal,configured,live=observation
    p=backend.policy
    if (not p.closed or p.pending is not None or backend.prepared is not None or
            backend.gain.probe is not None or stopping() or
            (journal['route']==configured['route'] and not allow_original_route) or
            journal['allowed']!=[list(live[1])] or
            configured['rates_mbps']!=journal['initial'] or
            journal['initial']==list(live[1])):
        raise ValueError('WAN adapted recovery requires settled receipt')
    archive_reset(backend,observation,read,wan=True,adapted=True)
    # archive_reset has rechecked the complete observation. Retain original
    # identity, initial rates and allowed live pair; change only route token.
    replacement=dict(journal,route=configured['route'])
    if stopping() or read()!=observation:
        raise ValueError('WAN adapted recovery evidence changed before replacement')
    sqm.atomic_json(backend.path,replacement)
    if backend.ops.read_recovery(backend.path)!=replacement:
        raise ValueError('WAN adapted recovery journal verification failed')
    def guard():
        backend.guard()
        if (stopping() or backend.reader.sources()!=backend.reader.source or
                backend.reader.route()!=replacement['route'] or
                sqm.hashlib.sha256(sqm.config_bytes()).hexdigest()!=configured['config_sha256']):
            raise ValueError('WAN adapted recovery source or route changed')
    guard()
    restored=backend.ops.restore_journal(backend.path,guard=guard,expected=replacement)
    guard()
    initial=tuple(sqm.creation_rate(v) for v in journal['initial'])
    if (restored is None or tuple(sqm.creation_rate(v) for v in restored)!=initial or
            backend.path.exists() or backend.path.is_symlink()):
        raise ValueError('WAN adapted restoration not verified')
    backend.snapshot(initial)
    sync_dir(backend.path.parent)


def verify_unchanged_generation(backend,*,allow_wan_boundary=False):
    """Classify a vendor generation hint, without granting write authority.

    Only the existing settled native pair on the original route may keep
    its broker epoch. The caller still proves the original durable receipt
    and primes fresh counters/worker under the same vendor lease.
    """
    p=backend.policy
    if (p.closed or p.pending is not None or backend.prepared is not None or
            backend.gain.probe is not None):
        raise native_backend.ReloadBoundary('Vendor generation intersects unresolved state')
    try:
        evidence=backend.evidence()
    except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged) as exc:
        if allow_wan_boundary and (isinstance(exc,broker_evidence.RouteObservationChanged) or
                getattr(exc,'reason',None) in ('wan_interface_missing','wan_no_ipv4',
                    'probe_route_mismatch','probe_quorum_lost','route_changed')):
            # This is a transition hint only. The closed-epoch path must
            # establish fresh quorum, exact identity, rates and journal.
            raise regulation_cycle.RouteRebindBoundary('WAN unavailable at vendor boundary') from exc
        raise
    if evidence.rates!=p.rates:
        raise native_backend.ReloadBoundary('Vendor generation requires full reconciliation')
    if evidence.route!=p.route:
        if (allow_wan_boundary and isinstance(evidence,broker_policy.Evidence) and
                evidence.identity==p.identity and broker_policy.token(evidence.route) and
                evidence.quorum is True and type(evidence.measured_at) in (int,float) and
                math.isfinite(evidence.measured_at) and 0<=p.clock()-evidence.measured_at<=2):
            raise regulation_cycle.RouteRebindBoundary('WAN changed at vendor boundary')
        raise native_backend.ReloadBoundary('Vendor generation requires full reconciliation')
    p.verify(evidence,p.rates,p.clock())


def settle_reset(gate,old,backend,config,initial,*,stopping,progress,
                 clock=time.monotonic,sleep=time.sleep,follow_route=False,continuous=False):
    """Wait for a quiet generation; never hold the vendor lock while sleeping.

    Continuous production waits without writes across arbitrary-duration
    ordinary vendor/WAN churn. Finite fixtures keep the original deadline.
    Only entry contention and read-only route/quorum availability may retry;
    unknown ownership, receipt, rates, unsafe locks and archival errors fail.
    """
    if type(follow_route) is not bool or type(continuous) is not bool or (continuous and not follow_route):
        raise ValueError('Invalid reset route policy')
    started=clock()
    end=started+120.
    pinned_journal=None
    def active():
        return not stopping() and (continuous or clock()<end)
    def read():
        if not follow_route:
            return reset_observation(backend,config,initial)
        nonlocal pinned_journal
        observation=route_rebind_observation(backend,config,initial,
            allow_original_route=True,allow_configured_reset=True)
        if pinned_journal is None:
            pinned_journal=observation[0]
        elif observation[0]!=pinned_journal:
            raise ValueError('WAN rebind receipt not settled')
        if broker_evidence.snapshot_fields(observation[2])[1]!=initial:
            raise ValueError('Reload configured pair not restored')
        return observation
    def retryable(exc):
        return follow_route and (isinstance(exc,broker_evidence.RouteObservationChanged)
            or getattr(exc,'reason',None) in ('wan_interface_missing','wan_no_ipv4',
                'probe_route_mismatch','probe_quorum_lost','route_changed'))
    def lease(stack):
        # Catch entry errors only. A body or exit failure can follow a
        # durable archive/retirement and must never enter a retry path.
        try:
            return stack.enter_context(gate.hold(stopping=stopping))
        except FileNotFoundError as exc:
            if not continuous or exc.filename!=os.fspath(gate.path):
                raise
        except ValueError as exc:
            if not continuous or not (str(exc)=='Vendor reload lock busy' or
                    (stopping() and str(exc)=='Stop requested before vendor lease')):
                raise
        return None
    def observe():
        try:
            return read()
        except (sqm.RouteUnavailable,sqm.WANInterrupted,broker_evidence.RouteObservationChanged) as exc:
            if not retryable(exc):
                raise
            return None
        except IdentitySourceError as exc:
            if not continuous or not regulation_cycle.config_lock_busy(exc):
                raise
            return None
    def wait(seconds):
        deadline=clock()+seconds
        while active() and clock()<deadline:
            progress()
            sleep(min(1.,max(0.,deadline-clock())))
    while active():
        progress()
        with ExitStack() as stack:
            stamp=lease(stack)
            if stamp==old:
                raise ValueError('Missing vendor generation change')
            first=observe() if stamp is not None else None
        if first is None:
            wait(5. if continuous and clock()-started>=60. else 2.)
            continue
        wait(15.)
        if not active():
            break
        progress()
        with ExitStack() as stack:
            confirmed=lease(stack)
            if confirmed!=stamp:
                continue
            second=observe()
            if second is None:
                continue
            if second!=first and follow_route and same_rebind_scope(first,second):
                continue
            if not active():
                break
            # Retry only a verified route or XML digest mismatch before
            # unlink. Never catch general archive, lease, sync or I/O errors.
            try:
                compare_reload(first,second,'Reload evidence changed during quiet interval')
                archive_reset(backend,first,read)
            except ReloadObservationChanged as change:
                if not continuous or backend.ops.read_recovery(backend.path)!=first[0]:
                    raise
                backend.guard()
                sqm.emit(event='isolated_reload_recheck',reason={
                    'Reload evidence changed after archive':'after_archive',
                    'Reload evidence changed before archive':'before_archive'
                }.get(str(change),'quiet_interval'))
                continue
            rates=tuple(sqm.creation_rate(v) for v in first[1]['rates_mbps'])
            return (confirmed,first[1]['route'],rates) if follow_route else (confirmed,rates)
    if continuous and stopping():
        raise ValueError('Reload stopped with unreconciled receipt')
    raise ValueError('Reload did not settle or service stopping')


class CalibrationCheckpoint:
    """Bounded advisory idle RTT history, scoped to a verified local epoch.

    Never a rate, recovery receipt, counter interval or command authority.
    A cache is eligible only within the same boot, source, route and topology,
    with fresh native quorum and non-regressed counters. A verified vendor
    reload alone is not a new physical RTT reference. Time does not expire it.
    """
    PERIOD=1800.
    MIN_NEW_SAMPLES=15
    CHANGE_MS=1.
    LIMIT=65536

    @staticmethod
    def scope(boot,source,identity,route,stamp):
        if (not all(broker_policy.token(v) for v in (boot,source,identity,route)) or
                type(stamp) is not tuple or len(stamp)!=5 or
                any(type(v) is not int for v in stamp)):
            return None
        return broker_evidence.fingerprint(['idle-rtt-cli-v2',boot,source,identity,route])

    @staticmethod
    def legacy_scope(boot,source,identity,route,stamp):
        if CalibrationCheckpoint.scope(boot,source,identity,route,stamp) is None:
            return None
        return broker_evidence.fingerprint(['idle-rtt-cli-v1',boot,source,identity,route,stamp])

    @staticmethod
    def validated(row):
        if (type(row) is not dict or set(row)!={'schema','scope','counters','windows'} or
                type(row['schema']) is not int or row['schema']!=1 or
                not broker_policy.token(row['scope']) or
                type(row['counters']) is not list or len(row['counters'])!=2 or
                not all(broker_policy.integer(v,0,2**64-1) for v in row['counters']) or
                type(row['windows']) is not list or len(row['windows'])!=3 or
                any(type(w) is not list or len(w)>600 for w in row['windows']) or
                sum(len(w)>=15 for w in row['windows'])<2 or
                any(type(v) not in (int,float) or not 0<=v<=60000
                    for w in row['windows'] for v in w)):
            raise ValueError('Invalid idle calibration checkpoint')
        return row

    @staticmethod
    def reference(windows):
        return tuple(trusted_measurements.Collector.base(w) if len(w)>=15 else None
                     for w in windows)

    def __init__(self,path,scope,*,clock=time.monotonic):
        self.path,self.token,self.clock=Path(path),scope,clock
        self.writable=broker_policy.token(scope)
        self.persisted=False
        self.last_attempt=-math.inf
        self.last_updates=0
        self.last_reference=None

    def invalidate(self):
        # Rare true epoch discontinuity. Never discard normal retired
        # collectors' checkpoints, or silently reuse an invalidated reference.
        self.last_updates=0
        self.last_reference=None
        if self.persisted:
            try:
                self.path.unlink(missing_ok=True)
                fd=os.open(self.path.parent,os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                self.persisted=False
            except OSError:
                self.writable=False

    def restore(self,collector,rates,*,allow=True,legacy_scope=None):
        if not self.writable:
            return False
        try:
            row=self.validated(sqm.bounded_private_json(self.path,self.LIMIT))
        except FileNotFoundError:
            return False
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):
            self.writable=False
            return False
        self.persisted=True
        if not allow or row['scope'] not in (self.token,legacy_scope):
            self.invalidate()
            return False
        # Caller holds original writer/vendor leases and has verified
        # the configured initial pair. Recheck fresh local quorum/counters;
        # never use persisted counters to construct a traffic interval.
        available,counters=collector.quorum_check(rates,None)
        if any(a<b for a,b in zip(counters,row['counters'])):
            self.invalidate()
            return False
        if not available:
            return False
        collector.restore_reference(row['windows'])
        if row['scope']!=self.token:
            # One-time migration only after the exact legacy scope and fresh
            # local checks matched. No synthesized counters or RTT samples.
            try:
                sqm.atomic_json(self.path,dict(row,scope=self.token))
            except (OSError,ValueError,TypeError,OverflowError):
                self.writable=False
        self.last_reference=self.reference(row['windows'])
        self.last_attempt=self.clock()
        return True

    def observe(self,collector,*,same_generation=True):
        if not same_generation:
            self.invalidate()
            self.writable=False
            return False
        if not self.writable or collector.previous is None or not collector.calibrated_reference():
            return False
        now=self.clock()
        if (now-self.last_attempt<self.PERIOD or
                collector.reference_updates-self.last_updates<self.MIN_NEW_SAMPLES):
            return False
        self.last_attempt=now
        self.last_updates=collector.reference_updates
        reference=self.reference(collector.baseline)
        if self.last_reference is not None and not any(
                (a is None)!=(b is None) or
                (a is not None and b is not None and abs(a-b)>=self.CHANGE_MS)
                for a,b in zip(reference,self.last_reference)):
            return False
        row=dict(schema=1,scope=self.token,counters=list(collector.previous[1]),
                 windows=[list(w) for w in collector.baseline])
        try:
            self.validated(row)
            if len(json.dumps(row,separators=(',',':'),allow_nan=False).encode())>self.LIMIT:
                raise ValueError('Calibration checkpoint exceeds size bound')
            sqm.atomic_json(self.path,row)
        except (OSError,ValueError,TypeError,OverflowError):
            # Advisory storage is not allowed to interrupt regulation.
            self.writable=False
            return False
        self.persisted=True
        self.last_reference=reference
        return True


class LearnedRates:
    """Private advisory history, never recovery authority or a write intent.

    Only a trusted independently confirmed gain records a direction. Lower
    verified rates invalidate higher hints. Do not import historical GUI logs.
    """
    MAX_AGE=sqm.LEARNED_RATE_MAX_AGE
    CHANGED_EPOCH_MAX_AGE=sqm.LEARNED_RATE_CHANGED_EPOCH_MAX_AGE
    REFRESH_INTERVAL=300.

    def __init__(self,path,policy,*,clock=time.time,low=20.,scope=None,
                 checkpoint_period=0.,checkpoint_clock=time.monotonic,high=30.):
        if (type(checkpoint_period) not in (int,float) or
                not 0<=checkpoint_period<=3600 or not callable(checkpoint_clock)):
            raise ValueError('Invalid learned checkpoint cadence')
        self.path,self.policy,self.clock=Path(path),policy,clock
        self.checkpoint_period=checkpoint_period
        self.checkpoint_clock=checkpoint_clock
        self.last_checkpoint=-math.inf
        self.checkpoint_dirty=False
        self.entries=[None,None]
        # Latest independently confirmed step within this policy epoch.
        # Keep it separately from a higher persisted retracing target.
        self.last_confirmed=[None,None]
        self.pending=None
        self.pending_clean=False
        self.pending_adverse=False
        self.low,self.high=low,high
        self.loaded=[None,None]
        self.writable=True
        if scope is not None and not broker_policy.token(scope):
            raise ValueError('Invalid learned source scope')
        self.scope=scope
        self.provenance=[None,None]
        self.load_reason='missing'
        try:
            row=sqm.bounded_private_json(self.path,4096)
        except FileNotFoundError:
            return
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
            self.writable=False
            self.load_reason='unreadable'
            return
        basic={'schema','identity','route','entries'}
        modern={'schema','scope','entries'}
        extended=modern|{'last_confirmed'}
        if (type(row) is not dict or type(row.get('schema')) is not int or
                not ((row['schema']==1 and set(row)==basic and
                      broker_policy.token(row['identity']) and broker_policy.token(row['route'])) or
                     (row['schema']==2 and set(row)==modern and broker_policy.token(row['scope'])) or
                     (row['schema']==3 and set(row)==extended and broker_policy.token(row['scope']) and
                      type(row['last_confirmed']) is list and len(row['last_confirmed'])==2)) or
                type(row['entries']) is not list or len(row['entries'])!=2):
            self.writable=False
            self.load_reason='invalid_schema'
            return
        self.load_reason='expired_or_out_of_bounds'
        if row['schema']==1:
            # Legacy identity includes trusted source and native topology.
            # Never guess a stable scope from a mismatched legacy identity.
            if row['identity']!=policy.identity or (scope is None and row['route']!=policy.route):
                self.load_reason='scope_changed'
                return
        elif scope is None or row['scope']!=scope:
            self.load_reason='scope_changed'
            return
        for i,stored in enumerate(row['entries']):
            if type(stored) is not dict:
                continue
            if row['schema']==1:
                entry=stored
                provenance=(row['identity'],row['route'])
            else:
                if (set(stored)!={'rate_kbit','confirmed_at','identity','route'} or
                        not all(broker_policy.token(stored[k]) for k in ('identity','route'))):
                    continue
                entry={k:stored[k] for k in ('rate_kbit','confirmed_at')}
                provenance=(stored['identity'],stored['route'])
            self.provenance[i]=provenance
            if self.valid(i,entry):
                self.entries[i]=entry
            else:
                self.provenance[i]=None
        if row['schema']==3:
            for i,stored in enumerate(row['last_confirmed']):
                if (type(stored) is not dict or set(stored)!={'rate_kbit','confirmed_at','identity','route'} or
                        (stored['identity'],stored['route'])!=(policy.identity,policy.route)):
                    continue
                entry={k:stored[k] for k in ('rate_kbit','confirmed_at')}
                # A secondary record is never active advice on startup.
                # Accept it only with a valid primary target in the same
                # direction, and only as an exact current-epoch step.
                primary=self.entries[i]
                if (primary is not None and
                        broker_policy.integer(entry['rate_kbit'],policy.floors[i],policy.caps[i]) and
                        broker_policy.observable_rate_kbit(entry['rate_kbit']) and
                        entry['rate_kbit']<primary['rate_kbit'] and
                        type(entry['confirmed_at']) in (int,float) and
                        self.clock()-self.MAX_AGE<=entry['confirmed_at']<=self.clock()):
                    self.last_confirmed[i]=(entry,(policy.identity,policy.route))
        if any(e is not None for e in self.entries):
            self.load_reason='revalidated_advice' if any(
                e is not None and self.changed_epoch(i) for i,e in enumerate(self.entries)) else 'exact_epoch_advice'
            # The legacy identity was verified against this exact native
            # source. Upgrade its format without changing age/provenance.
            if row['schema']==1 and self.scope is not None:
                self.save()

    def changed_epoch(self,i):
        return self.provenance[i] is not None and self.provenance[i]!=(self.policy.identity,self.policy.route)

    def valid(self,i,entry):
        age=self.CHANGED_EPOCH_MAX_AGE if self.changed_epoch(i) else self.MAX_AGE
        now=self.clock()
        return (type(entry) is dict and set(entry)=={'rate_kbit','confirmed_at'} and
                broker_policy.integer(entry['rate_kbit'],self.policy.floors[i],self.policy.caps[i]) and
                broker_policy.observable_rate_kbit(entry['rate_kbit']) and
                type(entry['confirmed_at']) in (int,float) and
                now-age<=entry['confirmed_at']<=now)

    def hints(self):
        return tuple(e['rate_kbit'] if self.valid(i,e) else None
                     for i,e in enumerate(self.entries))

    def hint_reason(self,hints=None):
        hints=self.hints() if hints is None else hints
        valid=[i for i,v in enumerate(hints) if v is not None]
        if valid:
            return 'source_matched_advice' if any(self.changed_epoch(i) for i in valid) else 'exact_epoch_advice'
        if any(e is not None for e in self.entries) or self.load_reason in (
                'exact_epoch_advice','revalidated_advice'):
            return 'expired_or_invalidated'
        return self.load_reason

    def advice(self):
        hints=self.hints()
        return dict(target_kbit=list(hints),reason=self.hint_reason(hints),writable=self.writable)

    def save(self,*,urgent=False):
        self.checkpoint_dirty=True
        self.flush_due(urgent=urgent)

    def flush_due(self,*,urgent=False):
        """Batch positive advisory changes; revocations remain immediate."""
        if not self.writable or not self.checkpoint_dirty:
            return
        now=self.checkpoint_clock()
        if not urgent and now-self.last_checkpoint<self.checkpoint_period:
            return
        self.last_checkpoint=now
        try:
            if self.scope is None:
                row=dict(schema=1,identity=self.policy.identity,route=self.policy.route,entries=self.entries)
            else:
                # Do not renew the other direction across a reboot.
                entries=[dict(e,identity=self.provenance[i][0],route=self.provenance[i][1])
                         if e is not None and self.provenance[i] is not None else None
                         for i,e in enumerate(self.entries)]
                row=dict(schema=2,scope=self.scope,entries=entries)
                secondary=[dict(v[0],identity=v[1][0],route=v[1][1])
                    if v is not None and self.entries[i] is not None and
                    v[0]['rate_kbit']<self.entries[i]['rate_kbit'] else None
                    for i,v in enumerate(self.last_confirmed)]
                if any(v is not None for v in secondary):
                    row.update(schema=3,last_confirmed=secondary)
            sqm.atomic_json(self.path,row)
            self.checkpoint_dirty=False
        except (OSError,ValueError,TypeError,OverflowError):
            # Advisory persistence must never interrupt regulation.
            self.writable=False

    def clean_probe_sample(self,row):
        # Missing or light observations cannot establish that a failed
        # experiment was benign. All latency evidence is trusted local data.
        return (row.get('full_observation') is True and
                row.get('baseline_ready') is True and row.get('probe_quality') is True and
                all(type(row.get(k)) in (int,float) and 0<=row[k]<=self.low
                    for k in ('raw_excess_ms','excess_ms')))

    def adverse_probe_sample(self,row):
        # A missing/uncertain observation is not affirmative congestion.
        return (row.get('full_observation') is True and row.get('baseline_ready') is True and
                row.get('probe_quality') is True and
                any(type(row.get(k)) in (int,float) and self.high<=row[k]<=60000
                    for k in ('raw_excess_ms','excess_ms')))

    def benign_load_end(self,row,i,before,after):
        traffic=row.get('traffic_mbps')
        return (row.get('verified_rollback') is True and
                self.pending==(i,before[i]) and self.pending_clean and
                self.clean_probe_sample(row) and
                type(traffic) is list and len(traffic)==2 and
                all(type(v) in (int,float) and 0<=v<=100000 for v in traffic) and
                traffic[i]<.50*after[i]/1000)

    def decision(self,i,outcome,reason,prior,rate):
        """Fixed diagnostic event, not evidence or a persistent state field."""
        entry=self.entries[i]
        return dict(event='isolated_learned_decision',direction=('down','up')[i],
            outcome=outcome,reason=reason,
            prior_hint_mbps=prior['rate_kbit']/1000 if prior is not None else None,
            hint_mbps=entry['rate_kbit']/1000 if entry is not None else None,
            verified_rate_mbps=rate/1000,writable=self.writable)

    def observe(self,row):
        if self.pending is not None:
            self.pending_clean=self.pending_clean and self.clean_probe_sample(row)
            self.pending_adverse=self.pending_adverse or self.adverse_probe_sample(row)
        if not (row.get('committed') or row.get('gain_confirmed')):
            self.refresh(row)
            return
        self.loaded=[None,None]
        before=tuple(row['observed_rates_kbit'])
        after=tuple(row['verified_rates_kbit'])
        if after!=self.policy.rates:
            raise ValueError('Learned observation outside verified epoch')
        if row['committed']:
            i=next(i for i in range(2) if before[i]!=after[i])
            if after[i]>before[i]:
                self.pending=(i,after[i])
                self.pending_clean=self.clean_probe_sample(row)
                self.pending_adverse=self.adverse_probe_sample(row)
            else:
                preserve=self.benign_load_end(row,i,before,after)
                clean=(self.pending==(i,before[i]) and self.pending_clean and
                       self.clean_probe_sample(row))
                inconclusive=(self.pending==(i,before[i]) and not self.pending_adverse)
                self.pending=None
                self.pending_clean=False
                self.pending_adverse=False
                entry=self.entries[i]
                recent=self.last_confirmed[i]
                self.last_confirmed[i]=None
                # Clean disappearance of demand is not negative capacity
                # evidence. Retain only already confirmed, unexpired advice,
                # never the rolled-back trial value or a refreshed timestamp.
                if preserve and self.valid(i,entry):
                    if recent is not None and recent[0]['rate_kbit']==after[i] and recent[1]==(
                            self.policy.identity,self.policy.route):
                        self.last_confirmed[i]=recent
                    elif recent is not None:
                        self.save(urgent=True)
                    return self.decision(i,'retained','rollback_clean_load_ended',entry,after[i])
                if entry is not None and entry['rate_kbit']>after[i]:
                    # Invalidate the higher target, but preserve a separate
                    # exact-rate gain confirmed in this policy epoch if the
                    # entire rolled-back probe was clean. Never learn a trial.
                    if (clean and row.get('verified_rollback') is True and
                            recent is not None and recent[1]==(self.policy.identity,self.policy.route) and
                            recent[0]['rate_kbit']==after[i] and
                            self.clock()-self.MAX_AGE<=recent[0]['confirmed_at']<=self.clock() and
                            self.policy.floors[i]<=after[i]<=self.policy.caps[i] and
                            broker_policy.observable_rate_kbit(after[i])):
                        self.entries[i]=recent[0]
                        self.provenance[i]=recent[1]
                        self.last_confirmed[i]=recent
                        self.save(urgent=True)
                        return self.decision(i,'lowered','rollback_confirmed_step',entry,after[i])
                    # An inconclusive trial with no observed congestion supplies no evidence
                    # against an older confirmed target. Do not refresh it.
                    if (inconclusive and row.get('verified_rollback') is True and self.valid(i,entry) and
                            not self.changed_epoch(i) and (recent is None or recent[0]==entry)):
                        return self.decision(i,'retained','rollback_inconclusive',entry,after[i])
                    self.entries[i]=None
                    self.provenance[i]=None
                    self.load_reason='expired_or_invalidated'
                    self.save(urgent=True)
                    reason=('verified_reduction' if row.get('verified_rollback') is not True else
                            'advice_expired_or_out_of_bounds' if preserve else
                            'rollback_demand_or_traffic_uncertain' if clean else
                            'rollback_uncertain_or_congested')
                    return self.decision(i,'revoked',reason,entry,after[i])
                if recent is not None and self.scope is not None:
                    self.save(urgent=True)
        elif row['gain_confirmed'] and self.pending is not None:
            i,rate=self.pending
            self.pending=None
            self.pending_clean=False
            self.pending_adverse=False
            if after[i]==rate:
                prior=self.entries[i]
                confirmed=dict(rate_kbit=rate,confirmed_at=self.clock())
                self.last_confirmed[i]=(confirmed,(self.policy.identity,self.policy.route))
                # Preserve a higher valid target during successful retracing.
                # Never renew its age with a lower confirmed step.
                if self.valid(i,prior) and prior['rate_kbit']>rate:
                    if self.scope is not None:
                        self.save()
                    return
                self.entries[i]=confirmed
                self.provenance[i]=(self.policy.identity,self.policy.route)
                self.save()
                return self.decision(i,'confirmed','independent_gain',prior,after[i])


    def refresh(self,row):
        """Revalidate an already confirmed exact rate with sustained fresh load.

        Idle time, calibration, opposite-direction load and unconfirmed
        probes never renew a hint. No new rate is learned from this path.
        """
        if (self.pending is not None or self.policy.closed or self.policy.pending is not None or
                row.get('full_observation',True) is not True or
                row.get('baseline_ready') is not True or row.get('probe_quality') is not True or
                tuple(row.get('observed_rates_kbit',()))!=self.policy.rates or
                tuple(row.get('verified_rates_kbit',()))!=self.policy.rates):
            self.loaded=[None,None]
            return
        raw,delay=row.get('raw_excess_ms'),row.get('excess_ms')
        traffic=row.get('traffic_mbps')
        if (any(type(v) not in (int,float) or not 0<=v<=self.low for v in (raw,delay)) or
                type(traffic) not in (list,tuple) or len(traffic)!=2 or
                any(type(v) not in (int,float) or not 0<=v<=100000 for v in traffic)):
            self.loaded=[None,None]
            return
        now=self.policy.clock()
        wall=self.clock()
        updated=False
        for i,entry in enumerate(self.entries):
            rates=self.policy.rates
            if (entry is None or entry['rate_kbit']!=rates[i] or
                    not 0<=entry['confirmed_at']<=wall or
                    traffic[i]<(.90,.85)[i]*rates[i]/1000 or
                    traffic[1-i]>=.60*rates[1-i]/1000):
                self.loaded[i]=None
                continue
            previous=self.loaded[i]
            if previous is None or not 0<now-previous[1]<=2.5:
                self.loaded[i]=(now,now,1)
                continue
            start,_,count=previous
            self.loaded[i]=(start,now,min(count+1,10))
            if (count+1>=10 and now-start>=8. and
                    wall-entry['confirmed_at']>=self.REFRESH_INTERVAL):
                self.entries[i]=dict(rate_kbit=rates[i],confirmed_at=wall)
                self.provenance[i]=(self.policy.identity,self.policy.route)
                updated=True
        if updated:
            self.save()


def preparation_guard(reader,evidence,verify,stopping,*,probe=False):
    def guard():
        verify()
        native_backend.lifecycle_guard()
        if stopping() or os.path.lexists(STATE/'recovery.json'):
            raise ValueError('Native probe preparation interrupted' if probe else 'Native counter preparation interrupted')
        observed=reader.collect()
        if (observed.identity,observed.route,observed.rates)!=(
                evidence.identity,evidence.route,evidence.rates):
            raise ValueError('Native probe preparation epoch changed' if probe else 'Native counter preparation epoch changed')
    return guard


def prepare_counter_epoch(stack,factory,interface,cli,reader,evidence,verify,stopping):
    """Prepare an explicit finite-trial source before creating any journal.

    No fallback after an attempted source change. A failed preparation
    cannot create a worker or a recovery receipt. The normal backend
    independently verifies the same evidence again before journaling.
    """
    guard=preparation_guard(reader,evidence,verify,stopping)
    guard()
    counter=stack.enter_context(factory(interface,cli,guard))
    if not callable(counter):
        raise ValueError('Invalid prepared counter source')
    values=counter()
    if (type(values) is not tuple or len(values)!=2 or
            not all(broker_policy.integer(v,0,2**64-1) for v in values)):
        raise ValueError('Invalid prepared counter observation')
    guard()
    return counter


def prepare_probe_epoch(stack,factory,interface,targets,reader,evidence,verify,stopping):
    """Prepare an explicit finite probe source before journal creation."""
    guard=preparation_guard(reader,evidence,verify,stopping,probe=True)
    guard()
    probe=stack.enter_context(factory(interface,targets,guard))
    if not callable(probe):
        raise ValueError('Invalid prepared probe source')
    replies=probe()
    if (type(replies) is not tuple or len(replies)!=3 or
            any(v is not None and (type(v) not in (int,float) or not math.isfinite(v)
                or not 0<=v<=60000) for v in replies) or
            sum(v is not None for v in replies)<2):
        raise ValueError('Unverified prepared probe quorum')
    guard()
    return probe


class OperatingCheckpoint:
    """Broker-private settled operating rates, distinct from advisory hints.

    An independently confirmed gain or verified congestion reduction records
    only its direction. A trial/rollback, idle time, and configured resets
    cannot establish a capacity or renew its age. Exact scope only.
    """
    PERIOD=300.
    MAX_AGE=sqm.LEARNED_RATE_MAX_AGE

    def __init__(self,path,policy,source,*,clock=time.time,monotonic=time.monotonic):
        self.path,self.policy,self.clock,self.monotonic=Path(path),policy,clock,monotonic
        self.initial=policy.rates
        self.scope=broker_evidence.fingerprint([source,policy.identity,policy.route,
            self.initial,policy.floors,policy.caps])
        self.entries=[None,None]
        self.pending=None
        self.dirty=False
        self.writable=True
        self.failure_reported=False
        self.last_save=-math.inf
        try:
            row=sqm.bounded_private_json(self.path,4096)
        except FileNotFoundError:
            return
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
            self.writable=False
            return
        if (type(row) is not dict or set(row)!={'schema','scope','entries'} or
                type(row['schema']) is not int or row['schema']!=1 or
                not broker_policy.token(row['scope']) or type(row['entries']) is not list or
                len(row['entries'])!=2):
            self.writable=False
            return
        if row['scope']==self.scope:
            self.entries=[entry if self.valid(i,entry) else None
                          for i,entry in enumerate(row['entries'])]

    def valid(self,i,entry):
        now=self.clock()
        return (type(entry) is dict and set(entry)=={'rate_kbit','confirmed_at'} and
                broker_policy.integer(entry['rate_kbit'],self.policy.floors[i],self.policy.caps[i]) and
                broker_policy.observable_rate_kbit(entry['rate_kbit']) and
                type(entry['confirmed_at']) in (int,float) and
                now-self.MAX_AGE<=entry['confirmed_at']<=now)

    def target(self):
        if not self.writable:
            return self.initial
        return tuple(entry['rate_kbit'] if self.valid(i,entry) else self.initial[i]
                     for i,entry in enumerate(self.entries))

    def flush(self,*,urgent=False):
        if not self.writable or not self.dirty:
            return False
        now=self.monotonic()
        if not urgent and now-self.last_save<self.PERIOD:
            return False
        try:
            sqm.atomic_json(self.path,dict(schema=1,scope=self.scope,entries=self.entries))
        except (OSError,ValueError,TypeError,OverflowError):
            self.writable=False
            return False
        self.last_save=now
        self.dirty=False
        return True

    def record(self,i,rate,stamp,*,urgent=False):
        entry=dict(rate_kbit=rate,confirmed_at=stamp)
        if not self.valid(i,entry):
            return
        old=self.entries[i]
        self.entries[i]=entry
        self.dirty=True
        return self.flush(urgent=urgent or (old is not None and rate<old['rate_kbit']))

    def observe(self,row,learned):
        before=tuple(row['observed_rates_kbit'])
        after=tuple(row['verified_rates_kbit'])
        if after!=self.policy.rates:
            raise ValueError('Operating checkpoint observation outside verified epoch')
        saved=False
        if row['committed']:
            i=next(i for i in range(2) if before[i]!=after[i])
            if after[i]>before[i]:
                self.pending=(i,after[i])
            else:
                self.pending=None
                if row.get('verified_rollback') is not True:
                    # A trusted controller reduction must not leave a higher
                    # durable resume target until the next periodic flush.
                    saved=self.record(i,after[i],self.clock(),urgent=True)
        elif row['gain_confirmed'] and self.pending is not None:
            i,rate=self.pending
            self.pending=None
            if after[i]==rate:
                saved=self.record(i,rate,self.clock())
        elif self.pending is None:
            # Reuse the advisory collector's sustained clean-load refresh only
            # for the same exact already confirmed operating direction.
            for i,entry in enumerate(self.entries):
                hint=learned.entries[i]
                if (entry is not None and learned.valid(i,hint) and
                        learned.provenance[i]==(self.policy.identity,self.policy.route) and
                        hint['rate_kbit']==entry['rate_kbit']==after[i] and
                        hint['confirmed_at']>entry['confirmed_at']):
                    self.entries[i]=dict(hint)
                    self.dirty=True
        return bool(self.flush() or saved)


def run(config,supervisor_fd,parent_pid,*,stopping,publish,progress,selection_check=lambda:None,
        light_source=None,route_source=None,rule_source=None,light_stats=None,counter_source_factory=None,counter_fault_fallback=False,probe_source_factory=None,
        rotate_workers=False,rebase=lambda:None,pause_notice=lambda outcome,reason='probe_quorum_lost':None,
        native_rotation_budget=None,renew_measurements=False,recover_probe_transport=False,
        operating_resume_notice=lambda before,after:None,
        recovery_rollback_notice=lambda before,after:None):
    """Run a finite or explicitly continuous native session under the parent lock.

    The caller owns the watchdog and status publishing. Publication receives
    only trusted local cycle projection; no existing GUI compatibility claim.
    Continuous sessions only restart at verified WAN/configured-reset
    boundaries. The explicit finite counter trial may opt into one settled
    counter-fault recovery and fresh CLI epoch. No legacy fallback.
    """
    config.validate()
    if (type(recover_probe_transport) is not bool or
            (recover_probe_transport and renew_measurements is not True)):
        raise ValueError('Probe transport recovery requires explicit measurement renewal')
    if (type(renew_measurements) is not bool or
            (renew_measurements and (native_rotation_budget is None or
                not callable(counter_source_factory) or not callable(probe_source_factory)))):
        raise ValueError('Measurement renewal requires explicit bounded native pair')
    # Internal bounded integration only; no installed entry/GUI selector.
    # Default native trials still reject worker rotation.
    if native_rotation_budget is not None:
        if (type(native_rotation_budget) is not tuple or len(native_rotation_budget)!=2 or
                not all(type(v) is int for v in native_rotation_budget) or
                rotate_workers is not True or config.count is None or
                not 2<=config.count<=100 or counter_fault_fallback is not False or
                (counter_source_factory is None and probe_source_factory is None)):
            raise ValueError('Invalid native rotation trial')
        budget,rotate_at=native_rotation_budget
        if not (13<=budget<=100 and 1<=rotate_at<=budget-12 and rotate_at<config.count):
            raise ValueError('Invalid native rotation trial budget')
    if (type(rotate_workers) is not bool or
            (not rotate_workers and (config.count is None or config.count>worker_runtime.MAX_SAMPLES))):
        raise ValueError('Invalid trusted rotation mode or budget')
    if counter_source_factory is not None and (not callable(counter_source_factory) or
            config.count is None or (rotate_workers and native_rotation_budget is None)):
        raise ValueError('Native counter source requires explicit finite trial')
    if probe_source_factory is not None and (not callable(probe_source_factory) or
            config.count is None or (rotate_workers and native_rotation_budget is None) or counter_fault_fallback):
        raise ValueError('Native probe source requires explicit finite trial without fallback')
    if type(counter_fault_fallback) is not bool or (counter_fault_fallback and counter_source_factory is None):
        raise ValueError('Invalid finite counter fallback policy')
    selection_check()
    native_backend.native_preflight()
    parent=native_backend.inherited_supervisor(supervisor_fd,parent_pid,STATE/'supervisor.lock')
    parent()
    if stopping():
        raise ValueError('Supervisor already stopping')
    sqm.configure_targets(config.targets)
    sqm.configure_binding(STATE,config.binding)
    sqm.IFACE=config.interface
    native_backend.lifecycle_guard()
    # Binding is already validated against the trusted supervisor token.
    # Freeze only actual runtime dependencies, not the shared config file.
    with launch_identity.authorized_identity(
            configuration_scope=lambda root:sqm.runtime_shaper_scope_tree(root,sqm.BINDING),
            scope_from_tree=True) as (uid,gid,verify_identity):
        def identity_check():
            selection_check()
            return verify_identity()
        def sources():
            parent()
            identity=identity_check()
            own_rc=upgrade.digest(upgrade.existing(Path('/')/upgrade.RC))
            return runtime_source_fingerprint(identity,own_rc,
                sqm.binding_token(sqm.load_binding(STATE/'binding.json')),config)
        def persistent():
            selection_check()
            return verify_identity.persistent()
        def observed_snapshot():
            return sqm.snapshot(persistent_reader=persistent)
        reader=broker_evidence.Reader(sources,observed_snapshot,sqm.route_identity,sqm.verify_online)
        reader.measurement_persistent=persistent
        reader.commit_snapshot=observed_snapshot
        # The isolated production runtime holds the same writer lease across
        # every fresh policy/worker epoch. No old intent or baseline is reused.
        gate=native_backend.FirewallEpoch() if (rotate_workers or counter_source_factory is not None
            or probe_source_factory is not None) else None
        epoch=None
        expected_restart=None
        sequence=0
        reset_times=[]
        learned=None
        operating=None
        operating_disabled=False
        calibration=None
        calibration_stamp=None
        fallback_used=False
        finite_samples=finite_commits=finite_gains=0
        def finite_publish(row):
            nonlocal finite_samples,finite_commits,finite_gains
            publish(dict(row,sequence=finite_samples+1))
            finite_samples+=1
            finite_commits+=int(row['committed'])
            finite_gains+=int(row['gain_confirmed'])
        def report_operating(saved):
            nonlocal operating_disabled
            if operating is None:
                return
            try:
                if saved:
                    sqm.emit(event='isolated_operating_checkpoint',outcome='saved',
                             limit_mbps=[v/1000 for v in operating.target()])
                if not operating.writable:
                    # An I/O failure must not reuse older persisted authority
                    # after a later reload in this same broker session.
                    operating_disabled=True
                    if not operating.failure_reported:
                        operating.failure_reported=True
                        sqm.emit(event='isolated_operating_checkpoint',outcome='storage_unavailable')
            except (OSError,ValueError):
                pass
        def publish_row(row):
            nonlocal sequence
            sequence+=1
            if learned is not None:
                decision=learned.observe(row)
                if decision is not None:
                    try:
                        sqm.emit(**decision)
                    except (OSError,ValueError):
                        # Advisory logging must not interrupt regulation.
                        pass
                learned.flush_due()
                row=dict(row,learned_advice=learned.advice())
            if operating is not None:
                report_operating(operating.observe(row,learned))
            if calibration is not None:
                saved=calibration.observe(collector,same_generation=epoch==calibration_stamp)
                if saved:
                    try:
                        sqm.emit(event='isolated_calibration_checkpoint',outcome='saved')
                    except (OSError,ValueError):
                        pass
            publish(dict(row,sequence=sequence))
        with native_backend.supervised_lease(supervisor_fd,parent_pid,identity_check) as verify, ExitStack() as lifetime:
            light_reader=None
            if light_source is not None and os.path.lexists(STATE/'native-light.json'):
                if config.count is not None or not rotate_workers or type(light_source) is not bytes:
                    raise ValueError('Continuous telemetry requires pinned broker source')
                def build_guard():
                    verify()
                    identity_check()
                    if stopping():
                        raise ValueError('Stop during telemetry setup')
                try:
                    import native_light
                except ImportError:
                    if light_stats is not None:
                        light_stats.update(state='setup',fallbacks=1)
                    sqm.emit(event='isolated_native_light',outcome='fallback',reason='setup')
                else:
                    light_reader=lifetime.enter_context(native_light.prepare(light_source,config,STATE,build_guard,light_stats,route_source,rule_source))
                build_guard()
            while True:
                if stopping():
                    if config.count is None and not os.path.lexists(STATE/'recovery.json'):
                        return dict(schema=1,ok=True,reason='stopped',samples=sequence,restored=True)
                    raise ValueError('Stop requested before native epoch')
                boot_review=(BootStartupReview(STATE,reader,config,
                    lambda:(verify(),native_backend.lifecycle_guard()),stopping,progress,
                    boot_check=kernel_boot_token) if config.count is None and epoch is None and
                    expected_restart is None else None)
                context=startup_observation(gate,epoch,reader,stopping=stopping,
                    progress=progress,retry=config.count is None and epoch is None,
                    **({'boot_review':boot_review} if boot_review is not None else {}))
                # Keep the vendor shared lock until the initial journal is
                # durable. Do not hold it across worker waits.
                with ExitStack() as stack:
                    with context as (stamp,evidence):
                        if evidence is None:
                            if config.count is None and not os.path.lexists(STATE/'recovery.json'):
                                return dict(schema=1,ok=True,reason='stopped',samples=sequence,restored=True)
                            raise ValueError('Stop requested before native epoch')
                        if expected_restart is not None and (evidence.identity,evidence.route,evidence.rates)!=expected_restart:
                            raise ValueError('Reload restart evidence changed')
                        if fallback_used and (stopping() or os.path.lexists(STATE/'recovery.json')
                                or not 1<=config.count-finite_samples<=config.count):
                            raise ValueError('Counter fallback restart no longer eligible')
                        if epoch is None:
                            epoch=stamp
                        boot=None
                        if config.count is None:
                            boot=boot_review.boot if boot_review is not None else kernel_boot_token()
                            if os.path.lexists(STATE/'recovery.json'):
                                raise ValueError('Existing recovery journal')
                        if config.count is None:
                            # Never adopt arbitrary externally adapted live
                            # rates as the original power-loss recovery target.
                            # persistent() revalidates the pinned source; the
                            # backend independently checks the live pair again.
                            if sqm.configured_binding_rates(persistent(),sqm.BINDING)!=evidence.rates:
                                raise ValueError('Initial live rates differ from configured recovery target')
                        floors,caps=config.bounds(evidence.rates)
                        policy=broker_policy.Policy(secrets.token_hex(32),evidence.identity,evidence.route,
                            evidence.rates,floors,caps,active=True)
                        # Preparation may fail before begin_backend owns policy
                        # teardown. Close that provisional authority on every
                        # exit as well; close is idempotent.
                        stack.callback(policy.close)
                        initial=evidence.rates
                        sqm.emit(event='isolated_rate_bounds',limit_mbps=[v/1000 for v in initial],
                                 floor_mbps=[v/1000 for v in floors],cap_mbps=[v/1000 for v in caps],
                                 cap_auto=[v is None for v in config.caps])
                        def cli_counters():
                            return sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',config.interface))
                        counter=cli_counters
                        source_stack=stack.enter_context(ExitStack())
                        if not renew_measurements and counter_source_factory is not None and not fallback_used:
                            counter=prepare_counter_epoch(source_stack,counter_source_factory,
                                config.interface,cli_counters,reader,evidence,verify,stopping)
                        probe=None
                        if not renew_measurements and probe_source_factory is not None:
                            probe=prepare_probe_epoch(source_stack,probe_source_factory,
                                config.interface,config.targets,reader,evidence,verify,stopping)
                        prepared_native=(counter_source_factory is not None and not fallback_used or
                                         probe_source_factory is not None)
                        def before_journal():
                            if stopping() or os.path.lexists(STATE/'recovery.json'):
                                raise ValueError('Prepared native epoch interrupted before journal')
                        if prepared_native:
                            before_journal()
                        backend=stack.enter_context(native_backend.begin_backend(
                            policy,reader,config.thresholds[1],verify,
                            **({'boot_epoch':dict(boot=boot,source=reader.source)} if boot else {}),
                            **({'before_journal':before_journal} if prepared_native else {})))
                    learned=LearnedRates(STATE/'learned-rates.json',policy,
                        low=config.thresholds[0],high=config.thresholds[1],scope=reader.source,checkpoint_period=300.) if config.count is None else None
                    operating=(OperatingCheckpoint(STATE/'operating-rates.json',policy,reader.source)
                               if config.count is None and not operating_disabled else None)
                    report_operating(False)
                    if not rotate_workers:
                        remaining=config.count-finite_samples if counter_fault_fallback else config.count
                        try:
                            sources=(trusted_measurements.cli_sources(counter,config.targets,sqm.ping)
                                     if probe is None else trusted_measurements.owned_sources(counter,probe))
                            with sources as measurements:
                                collector=measurements.collector(reader,policy.identity,policy.route,floors,
                                    compact_poll=False,lean_idle=False,lean_demand=False)
                                identity_check()
                                with worker_runtime.session(uid,gid,remaining,list(policy.rates),
                                        list(floors),list(caps),config.thresholds,
                                        **({'holds':(1800.,30.)} if fallback_used else {})) as (client,alive):
                                    cycle=regulation_cycle.Cycle(client,policy,backend,collector,alive)
                                    if fallback_used:
                                        cycle.holds=(1800.,30.)
                                    result=session_lifecycle.run(cycle,count=remaining,stopping=stopping,
                                        wait=lambda:wait_next(collector,stopping),
                                        publish=finite_publish if counter_fault_fallback else publish,
                                        progress=progress,
                                        **({'boundary':lambda:gate.hold(epoch)} if gate is not None else {}))
                        except regulation_cycle.CounterSourceBoundary:
                            if (not counter_fault_fallback or fallback_used or stopping() or
                                    not 0<=finite_samples<config.count):
                                raise
                            # Both worker and Collector contexts have exited.
                            # Retire native adapter before independent recovery.
                            source_stack.close()
                            with gate.hold(epoch,stopping=stopping):
                                if stopping():
                                    raise ValueError('Counter fallback interrupted before recovery')
                                session_lifecycle.restore_clean(backend,initial,closed_epoch=True)
                                if os.path.lexists(STATE/'recovery.json'):
                                    raise ValueError('Counter fallback recovery receipt reappeared')
                            if stopping():
                                raise ValueError('Counter fallback interrupted after recovery')
                            expected_restart=(policy.identity,policy.route,initial)
                            fallback_used=True
                            rebase()
                            continue
                        if fallback_used:
                            result=dict(result,samples=finite_samples,commits=finite_commits,
                                gain_confirmations=finite_gains,counter_fallback=True)
                        return result
                    @contextmanager
                    def measurement_epochs(rates):
                        # Called only by the explicit finite renewal driver
                        # under its exact vendor boundary. The original
                        # journal already exists, so never use the pre-journal
                        # setup guard or assume the initial rates still hold.
                        if not renew_measurements or rates!=policy.rates:
                            raise ValueError('Invalid native measurement renewal rates')
                        receipt=session_lifecycle.measurement_renewal_receipt(backend,initial)
                        def check():
                            if (stopping() or policy.rates!=rates or
                                    session_lifecycle.measurement_renewal_receipt(backend,initial)!=receipt):
                                raise ValueError('Native measurement renewal preparation changed')
                        checks=[check]
                        def guard():
                            if not checks:
                                raise ValueError('Measurement preparation guard retired')
                            checks[0]()
                        with ExitStack() as owned:
                            try:
                                guard()
                                fresh_counter=owned.enter_context(counter_source_factory(config.interface,cli_counters,guard))
                                guard()
                                fresh_probe=owned.enter_context(probe_source_factory(config.interface,config.targets,guard))
                                guard()
                            finally:
                                # Setup capability expires before polling or
                                # teardown, even if a factory retained it.
                                checks.clear()
                            with trusted_measurements.owned_sources(fresh_counter,fresh_probe) as pair:
                                yield pair.collector(reader,policy.identity,policy.route,floors)
                    rotating_sources=(nullcontext(None) if renew_measurements else
                        trusted_measurements.cli_sources(counter,config.targets,sqm.ping)
                        if probe is None else trusted_measurements.owned_sources(counter,probe))
                    with rotating_sources as measurements:
                        collector=(None if renew_measurements else
                            measurements.collector(reader,policy.identity,policy.route,floors,
                                compact_poll=config.count is None,lean_idle=config.count is None,
                                lean_demand=config.count is None))
                        if light_reader is not None:
                            if collector is not None and config.count is None and counter is cli_counters:
                                collector.periodic_cli=True
                            def fresh_light(route=policy.route):
                                return native_light.Light(light_reader,config,route,light_stats)
                            if config.count is None and light_stats is not None:
                                recovery=native_light.Recovery(collector,fresh_light,light_stats)
                                source_stack.callback(recovery.close)
                                collector.commit_checks=lambda c=collector: native_light.commit_checks(reader,c)
                                collector.prime_adapter=native_light.prime_adapter
                                collector.renew_proofs=True
                                if 'route_cpu_us' in light_stats:
                                    for key in (*sqm.OPERATION_FIELDS,*sqm.DETAIL_FIELDS,*sqm.COMMIT_FIELDS):
                                        light_stats.setdefault(key,0)
                                    collector.operation_stats=light_stats
                                    collector.paired_commit=True
                                    collector.compact_commit=True
                                    collector.refresh_commit=True
                                    collector.adaptive_prime=True
                                    collector.paired_gain=True
                                    collector.paired_return=True
                                    collector.dispatch_pair=True
                                    collector.gain_checks=lambda c=collector: native_light.gain_checks(reader,c)
                            else:
                                collector.native_light=fresh_light()
                                source_stack.callback(collector.native_light.close)
                        identity_check()
                        calibration=None
                        if config.count is None:
                            calibration_stamp=epoch
                            token=CalibrationCheckpoint.scope(boot,reader.source,
                                policy.identity,policy.route,calibration_stamp)
                            calibration=CalibrationCheckpoint(STATE/'isolated-calibration.json',token)
                            collector.on_reference_discard=calibration.invalidate
                            with gate.hold(epoch):
                                backend.guard()
                                restored_reference=calibration.restore(collector,policy.rates,
                                    legacy_scope=CalibrationCheckpoint.legacy_scope(boot,reader.source,
                                        policy.identity,policy.route,calibration_stamp))
                                backend.guard()
                            if restored_reference:
                                try:
                                    sqm.emit(event='isolated_calibration_checkpoint',outcome='restored')
                                except (OSError,ValueError):
                                    pass
                        def worker(rates,holds,budget):
                            identity_check()
                            hints=learned.hints() if learned is not None else (None,None)
                            if learned is not None:
                                sqm.emit(event='isolated_learned_rates',outcome='available' if any(
                                    v is not None for v in hints) else 'unavailable',
                                    reason=learned.hint_reason(hints),
                                    learned_mbps=[v/1000 if v is not None else None for v in hints])
                            return worker_runtime.session(uid,gid,budget,rates,
                                list(floors),list(caps),config.thresholds,holds=holds,
                                learned=hints)
                        def resync_notice(outcome,reason):
                            if outcome=='started':
                                rebase()
                            if reason=='probe_quorum_lost':
                                pause_notice(outcome)
                            elif reason in ('config_lock_busy','wan_route_unavailable','firewall_reload_pending'):
                                pause_notice(outcome,reason)
                            elif reason in sqm.CONTROLLER_RECOVERY_REASONS:
                                pause_notice(outcome,'controller_recovery')
                            sqm.emit(event='isolated_measurement_resync',outcome=outcome,reason=reason)
                        def pending_rollback_notice(intent):
                            # Recovery is a transaction, not a throughput or
                            # RTT sample. Never learn from a lost interval;
                            # the old settled checkpoint remains untouched.
                            recovery_rollback_notice(intent.previous,intent.desired)
                            if learned is not None:
                                decision=learned.observe(dict(committed=True,gain_confirmed=False,
                                    verified_rollback=True,observed_rates_kbit=list(intent.previous),
                                    verified_rates_kbit=list(intent.desired)))
                                if operating is not None:
                                    operating.pending=None
                                if decision is not None:
                                    try:
                                        sqm.emit(**decision)
                                    except (OSError,ValueError):
                                        pass
                        def quorum_wait(seconds=2.):
                            deadline=time.monotonic()+seconds
                            while not stopping():
                                remaining=deadline-time.monotonic()
                                if remaining<=0:
                                    return
                                time.sleep(min(.1,remaining))
                        @contextmanager
                        def sample_boundary():
                            nonlocal epoch,calibration_stamp
                            # Ordinary pre-dispatch samples and planned worker
                            # rotations share the same settled reconciliation.
                            # Other non-stop boundaries retain exact generation.
                            with gate.hold() as stamp:
                                changed=stamp!=epoch
                                if changed:
                                    verify_unchanged_generation(backend,allow_wan_boundary=True)
                                yield changed
                                if changed:
                                    epoch=stamp
                                    calibration_stamp=stamp
                        @contextmanager
                        def pause_boundary():
                            # Do not require online evidence just to acquire
                            # the lease. The pause itself verifies the original
                            # settled receipt and two fresh same-stamp quorums.
                            with gate.hold() as stamp:
                                yield stamp
                        def accept_pause_generation(stamp):
                            nonlocal epoch,calibration_stamp
                            epoch=stamp
                            calibration_stamp=stamp
                        try:
                            result=session_lifecycle.run_rotating(policy,backend,collector,worker,
                                count=config.count,stopping=stopping,
                                wait=(lambda current:wait_next(current,stopping)) if renew_measurements else
                                     (lambda:wait_next(collector,stopping)),publish=publish_row,
                                progress=progress,boundary=lambda:gate.hold(epoch),
                                resync_notice=resync_notice if config.count is None else None,
                                quorum_wait=quorum_wait if config.count is None else None,
                                lifecycle_notice=sqm.emit if config.count is None else None,
                                extended_quorum_wait=quorum_wait if config.count is None else None,
                                recover_worker_exit=config.count is None,
                                recover_controller_fault=config.count is None,
                                observation=verify_identity.observation if config.count is None else nullcontext,
                                config_wait=quorum_wait if config.count is None else None,
                                wan_wait=quorum_wait if config.count is None else None,
                                local_shutdown=config.count is None,
                                continuous_wan_wait=config.count is None,
                                sample_boundary=sample_boundary if config.count is None else None,
                                learned_ceiling=learned.hints if learned is not None else None,
                                rotation_boundary=sample_boundary if config.count is None else None,
                                stop_boundary=gate.hold if config.count is None else None,
                                pause_boundary=pause_boundary if config.count is None else None,
                                accept_pause_generation=accept_pause_generation if config.count is None else None,
                                shorten_confirmed_rotation_hold=config.count is None,
                                recover_pending_quorum=config.count is None,
                                pending_rollback_notice=pending_rollback_notice if config.count is None else None,
                                preserve_calibration=config.count is None,
                                calibration_generation=(lambda:epoch) if config.count is None else None,
                                resume_target=operating.target if operating is not None else None,
                                resume_low=config.thresholds[0],
                                resume_notice=operating_resume_notice if operating is not None else None,
                                **({'worker_budget':budget,'rotate_at':rotate_at} if native_rotation_budget is not None else {}),
                                **({'measurement_epochs':measurement_epochs} if renew_measurements else {}),
                                **({'recover_probe_transport':True} if recover_probe_transport else {}))
                            if learned is not None:
                                learned.flush_due(urgent=True)
                            if operating is not None:
                                report_operating(operating.flush(urgent=True))
                            return result
                        except regulation_cycle.RouteRebindBoundary:
                            if config.count is not None:
                                raise
                            if calibration is not None:
                                calibration.invalidate()
                            if learned is not None:
                                learned.flush_due(urgent=True)
                            if operating is not None:
                                report_operating(operating.flush(urgent=True))
                            rebase()
                            pause_notice('started','wan_route_unavailable')
                            try:
                                epoch,new_route=settle_route_rebind(gate,epoch,backend,config,initial,
                                    stopping=stopping,progress=progress,continuous=True,
                                    follow_generation=True)
                            except WanRenewalStopped:
                                # Only raised before replacement; old worker
                                # reaped and original journal still active.
                                # A new generation does not prove changed
                                # ownership. The local stop path independently
                                # verifies the exact live pair/source/receipt.
                                with gate.hold():
                                    session_lifecycle.restore_clean(backend,initial,
                                        local_stop=True,closed_epoch=True)
                                pause_notice('completed','wan_route_unavailable')
                                sqm.emit(event='restored',reason='isolated_clean_stop',
                                         limit_mbps=[v/1000 for v in initial])
                                return dict(schema=1,ok=True,reason='stopped',
                                            samples=sequence,restored=True)
                            pause_notice('completed','wan_route_unavailable')
                            expected_restart=(policy.identity,new_route,initial)
                            sqm.emit(event='isolated_wan_rebind',automatic=True,outcome='completed')
                        except native_backend.ReloadBoundary:
                            if config.count is not None or stopping():
                                raise
                            if learned is not None:
                                learned.flush_due(urgent=True)
                            if operating is not None:
                                report_operating(operating.flush(urgent=True))
                            now=time.monotonic()
                            reset_times=[t for t in reset_times if now-t<300.]
                            if len(reset_times)>=6:
                                raise ValueError('Excessive firewall reload epochs')
                            # Clear old published measurements before waiting;
                            # the worker has been reaped by run_rotating.
                            rebase()
                            pause_notice('started','firewall_reload_pending')
                            sqm.emit(event='isolated_measurement_resync',outcome='started',
                                     reason='firewall_reload_pending')
                            epoch,new_route,rates=settle_reset(gate,epoch,backend,config,initial,
                                               stopping=stopping,progress=progress,follow_route=True,
                                               continuous=True)
                            pause_notice('completed','firewall_reload_pending')
                            sqm.emit(event='isolated_measurement_resync',outcome='completed',
                                     reason='firewall_reload_pending')
                            expected_restart=(policy.identity,new_route,rates)
                            reset_times.append(time.monotonic())
                            sqm.emit(event='isolated_configured_reset',automatic=True)
                # Old policy closed and journal archived, leases still held.
                # Exact generation and source must match before new journal.

"""Trusted coordinator for a bounded experimental regulation session.

No installed entry point. Only the local collector supplies measurements; the
worker can propose rates, never supply measurements, evidence or telemetry.
"""
import math
import time
import json
from contextlib import nullcontext

import adaptive_sqm as sqm
import controller_bridge
from controller_client import ControllerSampleInterrupted
from worker_runtime import WorkerExited
import broker_ipc
from broker_policy import DIRECTIONS,CounterEpochFault,EvidenceFreshnessExpired
from sqm_controller import NO_GAIN_RETRY_MAX
from trusted_measurements import (LIGHT_REPRIMED,CounterTimingFault,ProbeQuorumFault,RouteEpochChanged,
                                  IdleObservation,LowDemandObservation,ProbeTransportBoundary)
from identity_system import IdentitySourceError
from adaptive_sqm import RouteUnavailable


def _command_total(stats):
    if 'entry_native' in stats:
        with sqm.COMMAND_LOCK:
            return sum(sqm.COMMAND_COUNTS.values())


def _account(stats,phase,started,commands):
    stats[phase+'_cpu_us']+=(time.thread_time_ns()-started)//1000
    if commands is not None:
        stats[phase+'_commands']+=_command_total(stats)-commands


def config_lock_busy(exc):
    return isinstance(exc,IdentitySourceError) and exc.code in (
        'config_read:config_lock_busy','config_recheck:config_lock_busy')


def wan_route_missing(exc):
    return type(exc) is RouteUnavailable and exc.reason in (
        'wan_no_ipv4','probe_route_mismatch','wan_interface_missing')


class StopBeforeDispatch(ValueError):
    """Trusted supervisor requested stop before new IPC/native dispatch."""


class RouteRebindBoundary(ValueError):
    """Only trusted pre-dispatch measurement or a no-write WAN pause."""


class CounterSourceBoundary(CounterEpochFault):
    """Only a trusted counter failure during local pre-dispatch polling."""


class Cycle:
    def __init__(self,client,policy,backend,collector,alive,*,observation=nullcontext,learned_ceiling=None):
        if learned_ceiling is not None and not callable(learned_ceiling):
            raise ValueError('Invalid trusted learned ceiling provider')
        self.learned_ceiling=learned_ceiling
        self.client,self.policy,self.backend=client,policy,backend
        self.collector,self.alive=collector,alive
        self.observation=observation
        self.origin=policy.clock()
        self.closed=False
        self.started=False
        self.sequence=0
        self.holds=(0.,0.)
        self.confirmed_rotation_write=None
        self.confirmed_rotation_at=None
        self.controller_interruption=None
        self.adverse_rotation_until=(policy.last_write-self.origin+NO_GAIN_RETRY_MAX
            if math.isfinite(policy.last_write) else 0.)

    def close(self):
        self.closed=True
        self.policy.close()
        self.client.close()

    def check(self):
        p=self.policy
        if (self.closed or p.closed or self.client.closed or p.pending is not None or
                self.client.pending is not None or tuple(self.client.rates)!=p.rates or
                tuple(self.client.floors)!=p.floors or tuple(self.client.caps)!=p.caps or
                self.backend.policy is not p or self.collector.reader is not self.backend.reader or
                self.collector.identity!=p.identity or self.collector.route!=p.route or
                self.collector.floors!=p.floors):
            raise ValueError('Regulation epoch mismatch')
        self.alive()
        self.backend.guard()

    def start(self,*,minimum_counters=None):
        try:
            if self.started:
                raise ValueError('Regulation cycle already started')
            self.check()
            if minimum_counters is None:
                self.collector.prime(self.policy.rates)
            else:
                self.collector.prime(self.policy.rates,minimum_counters=minimum_counters)
            self.started=True
        except BaseException:
            self.close()
            raise

    def rotation_receipt(self):
        """Read-only quiescence proof; never replace a pending probe."""
        self.check()
        p=self.policy
        if self.backend.prepared is not None or self.backend.gain.probe is not None:
            return None
        evidence=self.backend.evidence()
        p.verify(evidence,p.rates,p.clock())
        live=self.backend.snapshot(p.rates)
        row=self.backend.journal(live)
        if (row['allowed']!=[list(live[1])] or 'unconfirmed_increase' in row):
            raise ValueError('Rotation recovery state unresolved')
        self.backend.guard()
        p.verify(evidence,p.rates,p.clock())
        if self.backend.ops.read_recovery(self.backend.path)!=row:
            raise ValueError('Rotation recovery journal changed')
        return row

    def fresh_rotation_receipt(self):
        """Bounded read-only retry; no journal write or worker IPC is repeated.

        Use when the old worker is already reaped or a fresh recovery proof
        is required. Every attempt rechecks the full settled receipt.
        """
        for attempt in range(3):
            try:
                return self.rotation_receipt()
            except EvidenceFreshnessExpired:
                if attempt==2:
                    raise

    def pause_receipt(self,initial,*,pending_gain=False):
        """Verify exact settled ownership without requiring Internet quorum.

        Caller owns the writer and vendor leases. Never use this weaker
        observation to authorize a write or replace a worker.
        """
        return self._pause_receipt(initial,pending_gain,local=False)

    def pending_wan_receipt(self,initial):
        """Local evidence only. Never sufficient for dispatch or a new worker."""
        if self.backend.authorized is not None or self.backend.dispatch_check is not None:
            raise ValueError('WAN pause during transaction')
        return self._pause_receipt(initial,True,local=True)

    def _pause_receipt(self,initial,pending_gain,*,local):
        p=self.policy
        def check_state():
            if not local:
                self.collector.state(p.rates)
            elif self.backend.reader.sources()!=self.backend.reader.source:
                raise ValueError('WAN pause source changed')
        if (type(pending_gain) is not bool or self.closed or p.closed or p.pending is not None or
                self.client.pending is not None or self.backend.prepared is not None or
                (self.backend.gain.probe is not None)!=pending_gain or tuple(self.client.rates)!=p.rates):
            raise ValueError('Quorum pause requires settled state')
        marker=None
        if pending_gain:
            # Only a fully committed upward probe, never an in-flight write
            # or an untrusted worker proposal, may enter this no-write pause.
            intent=self.backend.gain.probe[0]
            i=DIRECTIONS.index(intent.direction)
            if (intent.desired!=p.rates or intent.previous[i]>=p.rates[i] or
                    intent.previous[1-i]!=p.rates[1-i] or
                    not all(lo<=v<=hi for v,lo,hi in zip(intent.previous,p.floors,p.caps))):
                raise ValueError('Quorum pause requires settled state')
            marker=dict(direction=i,before=[v/1000 for v in intent.previous],
                        after=[v/1000 for v in intent.desired])
        self.backend.guard()
        check_state()
        live=self.backend.snapshot(p.rates)
        row=self.backend.journal(live)
        fields={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
        if pending_gain:
            fields.add('unconfirmed_increase')
        if (set(row)-fields-{'suspended','boot_epoch'} or not fields<=set(row) or
                row.get('unconfirmed_increase')!=marker or
                row.get('suspended',False) is not False or
                row['initial']!=[v/1000 for v in initial] or
                row['allowed']!=[list(live[1])]):
            raise ValueError('Quorum pause recovery state unresolved')
        check_state()
        self.backend.guard()
        if self.backend.ops.read_recovery(self.backend.path)!=row:
            raise ValueError('Quorum pause recovery journal changed')
        return row

    def rollback_paused_gain(self,initial,receipt,stopping):
        """One exact rollback after recovered quorum, through the normal broker.

        Caller holds the original writer/vendor leases and has reaped the
        controller. No old measurement, IPC proposal or worker ACK is reused.
        """
        p=self.policy
        try:
            if (not self.client.closed or self.pause_receipt(initial,pending_gain=True)!=receipt or
                    self.backend.dispatch_check is not None or self.backend.authorized is not None):
                raise ValueError('Quorum pause recovery state unresolved')
            original=self.backend.gain.probe[0]
            i=DIRECTIONS.index(original.direction)
            frame=json.dumps(dict(schema=1,session=p.session,sequence=p.sequence+1,
                operation='set_rate',direction=original.direction,rate_kbit=original.previous[i]),
                separators=(',',':'),allow_nan=False).encode('ascii')
            def guard():
                if stopping():
                    raise ValueError('Stop requested during pending gain recovery')
                self.backend.guard()
                # Before durable prepare, the receipt must remain exact.
                # Afterwards the ordinary backend verifies the prepared
                # receipt, full snapshot and fresh route/quorum itself.
                if (self.backend.prepared is None and
                        self.backend.ops.read_recovery(self.backend.path)!=receipt):
                    raise ValueError('Quorum pause recovery journal changed')
            self.backend.dispatch_check=guard
            try:
                result=broker_ipc.execute(p,self.backend,frame,live_check=guard,
                    recover_freshness=True)
            finally:
                self.backend.dispatch_check=None
            if (result.previous!=original.desired or result.desired!=original.previous or
                    p.rates!=original.previous or self.backend.gain.probe is not None):
                raise ValueError('Quorum pause recovery state unresolved')
            expected=dict(receipt,allowed=[[v/1000 for v in p.rates]])
            expected.pop('unconfirmed_increase')
            self.collector.state(p.rates)
            live=self.backend.snapshot(p.rates)
            if self.backend.journal(live)!=expected:
                raise ValueError('Quorum pause recovery journal changed')
            self.backend.guard()
            if self.backend.ops.read_recovery(self.backend.path)!=expected:
                raise ValueError('Quorum pause recovery journal changed')
            self.confirmed_rotation_write=None
            self.confirmed_rotation_at=None
            self.adverse_rotation_until=max(self.adverse_rotation_until,
                p.last_write-self.origin+NO_GAIN_RETRY_MAX)
            return expected,result
        except broker_ipc.TransactionDeferred:
            raise
        except BaseException:
            self.close()
            raise

    def config_pause_candidate(self,initial,*,kind='Config'):
        """Capture a settled receipt without reading locked config.

        This is NOT a live ownership proof. No dispatch/write is allowed
        until pause_receipt() and fresh quorum verify it after contention.
        """
        if kind not in ('Config','WAN'):
            raise ValueError('Unknown pause candidate kind')
        p=self.policy
        if (self.closed or p.closed or self.client.closed or
                p.pending is not None or self.client.pending is not None or
                self.backend.prepared is not None or self.backend.gain.probe is not None or
                tuple(self.client.rates)!=p.rates):
            raise ValueError(kind+' pause requires settled state')
        row=self.backend.ops.read_recovery(self.backend.path)
        fields={'schema','route','identity','binding_token','initial','allowed','probe_targets'}
        if (not fields<=set(row) or set(row)-fields-{'suspended','boot_epoch'} or
                row.get('suspended',False) is not False or row['route']!=p.route or
                row['initial']!=[v/1000 for v in initial] or
                row['allowed']!=[[v/1000 for v in p.rates]] or
                row['binding_token']!=self.backend.ops.BINDING_TOKEN or
                tuple(row['probe_targets'])!=self.backend.ops.TARGETS):
            raise ValueError(kind+' pause recovery state unresolved')
        return row

    def rotation_holds(self,*,planned=False):
        # Only a scheduled sample-budget rotation may use a shorter hold,
        # and only after the broker durably confirmed the latest increase.
        # Previous adverse writes and already inherited holds never shrink.
        # All error/reload/pause paths retain the original conservative hold.
        if type(planned) is not bool:
            raise ValueError('Invalid rotation policy')
        last=self.policy.last_write
        if not math.isfinite(last):
            return self.holds
        until=last-self.origin+NO_GAIN_RETRY_MAX
        if (planned and self.backend.gain.probe is None and
                self.confirmed_rotation_write==last and self.confirmed_rotation_at is not None):
            until=max(self.adverse_rotation_until,self.confirmed_rotation_at-self.origin+30.)
        return (max(self.holds[0],until),
                max(self.holds[1],last-self.origin+30.))

    def replace_worker(self,client,alive,receipt,holds,*,reset_measurements=False,minimum_counters=None,planned_rotation=False):
        """Switch IPC only; preserve policy, lease, baseline and original journal."""
        try:
            if (not self.started or not self.client.closed or receipt is None or
                    client.sequence!=0 or client.pending is not None or
                    tuple(holds)!=self.rotation_holds(planned=planned_rotation)):
                raise ValueError('Invalid replacement worker epoch')
            self.client,self.alive=client,alive
            self.holds=tuple(holds)
            if self.fresh_rotation_receipt()!=receipt:
                raise ValueError('Replacement worker recovery mismatch')
            if reset_measurements:
                self.collector.discard_calibration()
            if minimum_counters is None:
                self.collector.prime(self.policy.rates)
            else:
                self.collector.prime(self.policy.rates,minimum_counters=minimum_counters)
            self.backend.gain.reset()
            self.controller_interruption=None
        except BaseException:
            self.close()
            raise

    def step(self,*,allow_timing_resync=False,allow_quorum_pause=False,allow_config_pause=False,
             allow_wan_pause=False,allow_orderly_stop=False,allow_probe_renewal=False,
             awaiting_operating_resume=False,allow_controller_recovery=False):
        pre_dispatch=True
        controller_dispatch=False
        local_measurement_fault=False
        local_probe_fault=False
        local_config_fault=False
        local_wan_fault=False
        try:
            if not self.started or self.controller_interruption is not None:
                raise ValueError('Regulation cycle not started')
            # Cache eligibility ends before any worker dispatch, proposal,
            # journal mutation, gain confirmation or privileged write.
            with self.observation():
                try:
                    self.check()
                    p=self.policy
                    stats=getattr(self.collector,'operation_stats',None)
                    if stats is not None:
                        commands=_command_total(stats)
                        started=time.thread_time_ns()
                    try:
                        if getattr(self.collector,'lean_idle',False) is True and (
                                self.backend.gain.probe is not None or awaiting_operating_resume):
                            sample=self.collector.poll(p.rates,force_full=True)
                        else:
                            sample=self.collector.poll(p.rates)
                        if stats is not None:
                            _account(stats,'poll',started,commands)
                    except CounterEpochFault as exc:
                        raise CounterSourceBoundary(exc.reason) from exc
                    except ProbeTransportBoundary:
                        local_probe_fault=True
                        raise
                except RouteEpochChanged as exc:
                    # Only this pre-dispatch observation may request a new
                    # epoch. A route error during ACK, commit or prime cannot.
                    raise RouteRebindBoundary('Verified WAN epoch changed') from exc
                except RouteUnavailable as exc:
                    local_wan_fault=wan_route_missing(exc)
                    raise
                except IdentitySourceError as exc:
                    local_config_fault=config_lock_busy(exc)
                    raise
                except (CounterTimingFault,ProbeQuorumFault):
                    local_measurement_fault=True
                    raise
                if sample is LIGHT_REPRIMED:
                    if (self.collector.native_light is None or self.backend.prepared is not None or
                            self.backend.gain.probe is not None or awaiting_operating_resume):
                        raise ValueError('Unsafe telemetry transition')
                    self.backend.gain.reset()
                    return LIGHT_REPRIMED
                low_only=type(sample.evidence) is LowDemandObservation
                idle_only=type(sample.evidence) is IdleObservation
                telemetry_only=idle_only or low_only
                if telemetry_only:
                    if low_only:
                        self.collector.verify_low_demand(sample,p.rates,p.clock())
                    else:
                        self.collector.verify_idle(sample,p.rates,p.clock())
                    if self.backend.prepared is not None or self.backend.gain.probe is not None:
                        raise ValueError('Idle observation outside settled epoch')
                    # No light observation may enter independent gain history.
                    self.backend.gain.reset()
                else:
                    p.verify(sample.evidence,p.rates,p.clock())
                    self.backend.observe_gain(sample.evidence,sample.traffic,sample.raw,
                                              sample.delay,sample.ready,sample.quality)
            row=sample.frame(self.client.sequence+1,self.origin)
            row['increase_allowed']=[False,False] if telemetry_only or awaiting_operating_resume else self.backend.gain.eligible()
            row['gain_state']=self.backend.gain.probe_state()
            if self.learned_ceiling is not None:
                row['learned_ceiling']=list(self.learned_ceiling())
            if allow_orderly_stop:
                self.alive()
            pre_dispatch=False
            controller_dispatch=True
            self.client.step(row)
            controller_dispatch=False
            committed=False
            confirmed=False
            rollback=False
            pending=self.backend.gain.probe
            if self.client.pending is not None:
                if telemetry_only:
                    raise ValueError('Rate proposal from low-demand-only observation' if low_only else
                                     'Rate proposal from idle-only observation')
                i,rate,_=self.client.pending
                # No arbitrary rate reduction in a clean or uncalibrated
                # cycle. Exact pending-probe rollback is independently
                # authorized by the native recovery marker.
                rollback=(pending is not None and
                    DIRECTIONS[i]==pending[0].direction and
                    rate==pending[0].previous[i])
                if row['gain_state']=='hold':
                    raise ValueError('Broker write cooldown')
                if row['gain_state'] in ('rollback','no_gain') and not rollback:
                    raise ValueError('Required gain rollback not proposed')
                if not rollback and row['at']<self.holds[int(rate<p.rates[i])]:
                    raise ValueError('Proposal violates rotation cooldown')
                if rate>p.rates[i] and not row['increase_allowed'][i]:
                    raise ValueError('Proposal without trusted increase eligibility')
                if rate<p.rates[i] and not rollback:
                    if (not sample.ready or sample.raw is None or
                            sample.raw<self.backend.gain.high or
                            sample.traffic[i]<max(.05*p.rates[i],min(.60*p.rates[i],
                            .50*p.floors[i]))/1000):
                        raise ValueError('No trusted reduction evidence')
                def still_fresh():
                    self.alive()
                    p.verify(sample.evidence,p.rates,p.clock())
                previous=self.collector.previous
                if previous is None or previous[2]!=p.rates:
                    raise ValueError('Write counter epoch unavailable')
                if stats is not None:
                    commands=_command_total(stats)
                    started=time.thread_time_ns()
                self.backend.dispatch_check=still_fresh
                try:
                    # Only normal regulation. Startup, WAN recovery and stop
                    # never enter the optional native inner proof scope.
                    with getattr(self.collector,'commit_checks',nullcontext)():
                        controller_bridge.commit_pending(self.client,p,self.backend,live_check=still_fresh,
                            **({'allow_ack_recovery':True} if allow_controller_recovery else {}))
                except broker_ipc.TransactionDeferred as exc:
                    if (not allow_controller_recovery or not self.client.closed or
                            p.closed or p.pending is not None or self.backend.prepared is not None or
                            self.backend.authorized is not None or tuple(self.client.rates)!=p.rates or
                            self.client.pending is None or self.client.pending[:2]!=(i,rate)):
                        raise ValueError('Controller transaction deferral unsettled') from exc
                    self.client.pending=None
                    controller_dispatch=True
                    raise ControllerSampleInterrupted('controller_transaction_expired') from exc
                except controller_bridge.CommittedAckLost as exc:
                    # Only the trusted execute result settles this transition.
                    # Retire the dead IPC endpoint; never pretend the worker
                    # acknowledged it, reuse a proposal, or replay a write.
                    intent=exc.intent
                    if (not allow_controller_recovery or not self.client.closed or
                            p.closed or p.pending is not None or self.backend.prepared is not None or
                            self.backend.authorized is not None or
                            tuple(self.client.rates)!=intent.previous or p.rates!=intent.desired or
                            self.client.pending is None or self.client.pending[:2]!=(i,rate)):
                        raise ValueError('Controller acknowledgement recovery unsettled') from exc
                    self.client.rates=list(intent.desired)
                    self.client.pending=None
                    self.controller_interruption=exc.reason
                finally:
                    self.backend.dispatch_check=None
                    if stats is not None:
                        _account(stats,'commit',started,commands)
                committed=True
                self.confirmed_rotation_write=None
                self.confirmed_rotation_at=None
                if rate<sample.evidence.rates[i]:
                    self.adverse_rotation_until=max(self.adverse_rotation_until,
                        p.last_write-self.origin+NO_GAIN_RETRY_MAX)
                # Discard the mixed-rate interval without accepting a
                # counter reset hidden by the write/reprime boundary.
                if stats is None:
                    self.collector.prime(p.rates,minimum_counters=previous[1])
                else:
                    commands=_command_total(stats)
                    started=time.thread_time_ns()
                    self.collector.prime(p.rates,minimum_counters=previous[1],after_commit=True)
                    _account(stats,'prime',started,commands)
            elif pending is not None:
                if row['gain_state'] in ('rollback','no_gain'):
                    raise ValueError('Required gain rollback not proposed')
                if row['gain_state']=='confirm':
                    try:
                        with getattr(self.collector,"gain_checks",nullcontext)():
                            confirmed=self.backend.confirm_gain(
                                **({'defer_freshness':True} if allow_controller_recovery else {}))
                    except EvidenceFreshnessExpired as exc:
                        if not allow_controller_recovery or p.closed:
                            raise
                        # The worker may have consumed the confirmation state;
                        # never clear a marker or claim gain on stale evidence.
                        self.backend.cancel_expired(None)
                        self.client.close()
                        controller_dispatch=True
                        raise ControllerSampleInterrupted('controller_transaction_expired') from exc
                    if not confirmed:
                        # Worker was told confirmation was possible. Never
                        # continue with divergent epochs or clear the marker.
                        raise ValueError('Independent gain confirmation changed')
                    self.confirmed_rotation_write=p.last_write
                    self.confirmed_rotation_at=p.clock()
                if not confirmed and p.clock()-pending[1]>8:
                    raise ValueError('Unresolved upward probe expired')
            # Only local measurements and verified rates leave this boundary.
            # Worker reason strings and state digests are not telemetry.
            self.sequence+=1
            return dict(sequence=self.sequence,observed_rates_kbit=list(sample.evidence.rates),
                        verified_rates_kbit=list(p.rates),traffic_mbps=list(sample.traffic),
                        raw_excess_ms=sample.raw,excess_ms=sample.delay,
                        baseline_ready=sample.ready,probe_quality=sample.quality,
                        committed=committed,gain_confirmed=confirmed,
                        full_observation=not telemetry_only,
                        **({'low_demand_observation':True} if low_only else {}),
                        probe_replies_ms=list(sample.replies) if sample.replies is not None else None,
                        verified_rollback=committed and rollback)
        except EvidenceFreshnessExpired as exc:
            if (allow_controller_recovery and pre_dispatch and not self.policy.closed and
                    self.policy.pending is None and self.client.pending is None and
                    self.backend.prepared is None and self.collector.previous is not None and
                    self.collector.previous[2]==self.policy.rates):
                try:
                    self.backend.cancel_expired(None)
                    self.client.close()
                except BaseException:
                    self.close()
                    raise
                raise ControllerSampleInterrupted('controller_transaction_expired') from exc
            self.close()
            raise
        except ControllerSampleInterrupted:
            if not (allow_controller_recovery and controller_dispatch and self.client.closed and
                    not self.policy.closed and self.policy.pending is None and
                    self.client.pending is None and self.backend.prepared is None):
                self.close()
            raise
        except WorkerExited as exc:
            if (allow_controller_recovery and pre_dispatch and exc.recoverable and
                    not self.policy.closed and self.policy.pending is None and
                    self.client.pending is None and self.backend.prepared is None):
                self.client.close()
                raise ControllerSampleInterrupted('controller_worker_sigkill') from exc
            self.close()
            raise
        except StopBeforeDispatch:
            if not (allow_orderly_stop and pre_dispatch):
                self.close()
            raise
        except RouteUnavailable:
            if not (allow_wan_pause and local_wan_fault):
                self.close()
            raise
        except IdentitySourceError:
            if not (allow_config_pause and local_config_fault):
                self.close()
            raise
        except ProbeTransportBoundary:
            if not (allow_probe_renewal is True and local_probe_fault and pre_dispatch):
                self.close()
            raise
        except (CounterTimingFault,ProbeQuorumFault) as exc:
            # Only the local poll before dispatch is eligible.
            allowed=(allow_timing_resync if isinstance(exc,CounterTimingFault)
                     else allow_quorum_pause)
            if not (allowed and local_measurement_fault):
                self.close()
            raise
        except BaseException:
            self.close()
            raise

"""Source-only native broker entry adapter for a future supervisor launch.

No CLI, no automatic activation, no account provisioning. Effective settings
are passed by the trusted supervisor, not reconstructed from GUI telemetry.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass,asdict
import json
import math
from pathlib import Path
import secrets
import time

import adaptive_sqm as sqm
import broker_evidence
import broker_policy
import launch_identity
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


def wait_next(collector,stopping,clock=time.monotonic,sleep=time.sleep):
    """Schedule from the last counter acquisition, including after reprime."""
    if collector.previous is None:
        raise ValueError('Counter interval unavailable')
    deadline=collector.previous[0]+1.
    while not stopping():
        remaining=deadline-clock()
        if remaining<=0:
            return
        sleep(min(.1,remaining))


def run(config,supervisor_fd,parent_pid,*,stopping,publish,progress,selection_check=lambda:None,rotate_workers=False):
    """Run a finite or explicitly continuous native session under the parent lock.

    The caller owns the watchdog and status publishing. Publication receives
    only trusted local cycle projection; no existing GUI compatibility claim.
    No retry or legacy fallback after failure.
    """
    config.validate()
    if (type(rotate_workers) is not bool or
            (not rotate_workers and (config.count is None or config.count>worker_runtime.MAX_SAMPLES))):
        raise ValueError('Invalid trusted rotation mode or budget')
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
    with launch_identity.authorized_identity() as (uid,gid,verify_identity):
        def identity_check():
            selection_check()
            return verify_identity()
        # Full source pinning is intentionally conservative. Any config or
        # account change closes this bounded session; optimize only after
        # native latency measurements of this exact path.
        def sources():
            parent()
            identity=identity_check()
            return broker_evidence.fingerprint([identity,upgrade.resume_config(Path('/')),
                sqm.binding_token(sqm.load_binding(STATE/'binding.json')),config.interface,
                config.targets,config.floor_specs,config.caps,config.thresholds])
        projection=trusted_measurements.PinnedPersistent(sqm.config_bytes,sqm.persistent_shaper,
            identity_check(),sqm.CONFIG_LIMIT)
        def observed_snapshot():
            return sqm.snapshot(persistent_reader=projection.read)
        reader=broker_evidence.Reader(sources,observed_snapshot,sqm.route_identity,sqm.verify_online)
        evidence=reader.collect()
        floors,caps=config.bounds(evidence.rates)
        policy=broker_policy.Policy(secrets.token_hex(32),evidence.identity,evidence.route,
            evidence.rates,floors,caps,active=True)
        with native_backend.supervised_backend(policy,reader,high=config.thresholds[1],
                supervisor_fd=supervisor_fd,parent_pid=parent_pid,identity_check=identity_check) as backend:
            with ThreadPoolExecutor(max_workers=3) as pool:
                collector=trusted_measurements.Collector(reader,
                    lambda:sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',config.interface)),
                    lambda:tuple(pool.map(sqm.ping,config.targets)),policy.identity,policy.route,floors)
                identity_check()
                if not rotate_workers:
                    with worker_runtime.session(uid,gid,config.count,list(policy.rates),
                            list(floors),list(caps),config.thresholds) as (client,alive):
                        cycle=regulation_cycle.Cycle(client,policy,backend,collector,alive)
                        return session_lifecycle.run(cycle,count=config.count,stopping=stopping,
                            wait=lambda:wait_next(collector,stopping),publish=publish,progress=progress)
                def worker(rates,holds,budget):
                    identity_check()
                    return worker_runtime.session(uid,gid,budget,rates,
                        list(floors),list(caps),config.thresholds,holds=holds)
                return session_lifecycle.run_rotating(policy,backend,collector,worker,
                    count=config.count,stopping=stopping,
                    wait=lambda:wait_next(collector,stopping),publish=publish,progress=progress)

"""Trusted coordinator for a bounded experimental regulation session.

No installed entry point. Only the local collector supplies measurements; the
worker can propose rates, never supply measurements, evidence or telemetry.
"""
import controller_bridge
from broker_policy import DIRECTIONS


class Cycle:
    def __init__(self,client,policy,backend,collector,alive):
        self.client,self.policy,self.backend=client,policy,backend
        self.collector,self.alive=collector,alive
        self.origin=policy.clock()
        self.closed=False
        self.started=False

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

    def start(self):
        try:
            if self.started:
                raise ValueError('Regulation cycle already started')
            self.check()
            self.collector.prime(self.policy.rates)
            self.started=True
        except BaseException:
            self.close()
            raise

    def step(self):
        try:
            if not self.started:
                raise ValueError('Regulation cycle not started')
            self.check()
            p=self.policy
            sample=self.collector.poll(p.rates)
            p.verify(sample.evidence,p.rates,p.clock())
            self.backend.observe_gain(sample.evidence,sample.traffic,sample.raw,
                                      sample.delay,sample.ready,sample.quality)
            row=sample.frame(self.client.sequence+1,self.origin)
            self.client.step(row)
            committed=False
            confirmed=False
            pending=self.backend.gain.probe
            if self.client.pending is not None:
                i,rate,_=self.client.pending
                # No arbitrary rate reduction in a clean or uncalibrated
                # cycle. Exact pending-probe rollback is independently
                # authorized by the native recovery marker.
                rollback=(pending is not None and
                    DIRECTIONS[i]==pending[0].direction and
                    rate==pending[0].previous[i])
                if rate<p.rates[i] and not rollback:
                    if (not sample.ready or sample.raw is None or
                            sample.raw<self.backend.gain.high or
                            sample.traffic[i]<max(.05*p.rates[i],min(.60*p.rates[i],
                            .50*p.floors[i]))/1000):
                        raise ValueError('No trusted reduction evidence')
                def still_fresh():
                    self.alive()
                    p.verify(sample.evidence,p.rates,p.clock())
                self.backend.dispatch_check=still_fresh
                try:
                    controller_bridge.commit_pending(self.client,p,self.backend,live_check=still_fresh)
                finally:
                    self.backend.dispatch_check=None
                committed=True
                # Discard the counter interval spanning the native write.
                self.collector.prime(p.rates)
            elif pending is not None:
                confirmed=self.backend.confirm_gain()
                if not confirmed and p.clock()-pending[1]>8:
                    # No automatic replay/rollback on behalf of a dead or
                    # unresponsive worker. Preserve journal for recovery.
                    raise ValueError('Unresolved upward probe expired')
            # Only local measurements and verified rates leave this boundary.
            # Worker reason strings and state digests are not telemetry.
            return dict(sequence=self.client.sequence,observed_rates_kbit=list(sample.evidence.rates),
                        verified_rates_kbit=list(p.rates),traffic_mbps=list(sample.traffic),
                        raw_excess_ms=sample.raw,excess_ms=sample.delay,
                        baseline_ready=sample.ready,probe_quality=sample.quality,
                        committed=committed,gain_confirmed=confirmed)
        except BaseException:
            self.close()
            raise

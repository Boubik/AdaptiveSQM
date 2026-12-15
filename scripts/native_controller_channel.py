#!/usr/bin/env python3
"""Native full-cycle controller channel fixture: only synthetic virtual rates."""
import argparse
import json
import os
import platform
import pwd
import socket
import subprocess
import sys
import time
import tempfile

import native_controller_replay as native
import adaptive_sqm as sqm
import broker_ipc
import controller_channel as channel
import controller_client
import controller_replay as replay
import controller_bridge
import broker_journal
import broker_policy
import worker_runtime

RATES=[200000,41000]
FLOORS=[40000,8000]
CAPS=[300000,60000]

def child_source():
    return worker_runtime.child_source()


def sample(seq,rates,row,quorum=True):
    down,up,delay,raw,ready,quality=row
    return dict(schema=1,kind='sample',sequence=seq,at=float(seq),
                rates=list(rates),traffic=[down,up],delay=delay if quorum else None,
                raw=raw if quorum else None,ready=ready if quorum else False,
                quality=quality if quorum else False,quorum=quorum)


def start(child,uid,gid,count,capsicum):
    return worker_runtime.start(child,uid,gid,count,capsicum,RATES,FLOORS,CAPS)


def ready(parent,capsicum):
    worker_runtime.ready(parent,capsicum)


class VirtualBackend:
    """Durable disposable receipts and virtual rates, no native write."""
    def __init__(self,store,policy):
        self.store=store
        self.policy=policy
        self.rates=tuple(RATES)
        self.now=0.
        self.record=None
        self.commits=0

    def evidence(self):
        return broker_policy.Evidence(self.policy.identity,self.policy.route,
                                      self.rates,self.now,True)

    def prepare(self,intent):
        self.record=self.store.prepare(self.policy,intent)

    def write(self,intent):
        if self.record is None or self.store.load()!=self.record or self.rates!=intent.previous:
            raise ValueError('Virtual durable intent mismatch')
        self.rates=intent.desired

    def complete(self,intent):
        self.store.complete(self.record,self.evidence(),self.now)
        self.record=None
        self.commits+=1


def run_case(uid,gid,rows,capsicum,drop=False,missing=(),lose_ack=False,expire_prepare=False):
    with tempfile.TemporaryDirectory(prefix='adaptivesqm-channel-') as tmp:
        with broker_journal.Journal(tmp) as store:
            return exchange_case(uid,gid,rows,capsicum,drop,missing,store,lose_ack,expire_prepare)


def exchange_case(uid,gid,rows,capsicum,drop,missing,store,lose_ack=False,expire_prepare=False):
    parent,child=socket.socketpair()
    with parent,child:
        proc=start(child,uid,gid,len(rows),capsicum)
        child.close()
        client=controller_client.Client(parent,RATES,FLOORS,CAPS)
        def alive():
            if proc.poll() is not None:
                raise ValueError('Worker no longer available')
        ctl=sqm.Controller((40.,8.),(300.,60.))
        rates=list(RATES)
        # Virtual clock is advanced by the trusted fixture, not the worker.
        policy=broker_policy.Policy('a'*64,'b'*64,'c'*64,tuple(RATES),
            tuple(FLOORS),tuple(CAPS),active=True,clock=lambda:backend.now)
        backend=VirtualBackend(store,policy)
        decisions=acks=0
        worst=0.
        misses=recovered=0
        try:
            ready(parent,capsicum)
            for seq,row in enumerate(rows,1):
                msg=sample(seq,rates,row,seq not in missing)
                backend.now=msg['at']
                old=tuple(v/1000 for v in rates)
                d=None
                if not msg['quorum']:
                    misses+=1
                    recovered=0
                    ctl.hist.clear()
                    ctl.feedback=None
                    ctl.capacity_evidence.interrupt()
                else:
                    if misses:
                        recovered+=1
                        if recovered>=2:
                            misses=recovered=0
                    if not misses:
                        d=ctl.step(msg['at'],old,tuple(msg['traffic']),msg['delay'],
                                   msg['ready'],msg['raw'],msg['quality'])
                expected=None if d is None else [d[0],round(d[1]*1000),d[2]]
                begin=time.monotonic()
                reply=client.step(msg)
                worst=max(worst,time.monotonic()-begin)
                if reply['decision']!=expected or reply['state']!=channel.digest(ctl):
                    raise ValueError('Proposal parity mismatch')
                if d is not None:
                    decisions+=1
                    if drop:
                        # Kill only the fixture child, with a pending proposal.
                        # Never apply its suggested virtual rate.
                        proc.kill()
                        proc.wait(timeout=3)
                        try:
                            client.step(sample(seq+1,rates,row))
                        except ValueError:
                            pass
                        else:
                            raise ValueError('Unresolved proposal accepted')
                        try:
                            controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                        except ValueError:
                            pass
                        else:
                            raise ValueError('Closed controller authorized a write')
                        return dict(match=(client.closed and policy.closed and rates==RATES and acks==0 and
                                           backend.commits==0 and store.load() is None),
                                    pending_worker_loss=True,virtual_rates_unchanged=rates==RATES,
                                    no_broker_write=backend.commits==0 and store.load() is None)
                    rates[d[0]]=expected[1]
                    # This is a virtual backend acknowledgement, not a live write.
                    ctl.applied(msg['at'],old,d)
                    begin=time.monotonic()
                    if expire_prepare:
                        # Advance only the synthetic evidence clock after the
                        # actual durable prepare. No sleep or real rate write.
                        original_prepare=backend.prepare
                        def prepare_then_expire(intent):
                            original_prepare(intent)
                            backend.now+=2.001
                        backend.prepare=prepare_then_expire
                        try:
                            controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                        except ValueError:
                            pass
                        else:
                            raise ValueError('Expired authorization accepted')
                        record=store.load()
                        if not (client.closed and policy.closed and backend.commits==0 and
                                backend.rates==tuple(RATES) and record is not None and
                                broker_journal.classify(record,backend.evidence(),backend.now)=='before'):
                            raise ValueError('Expired prepare changed virtual state')
                        try:
                            controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                        except ValueError:
                            pass
                        else:
                            raise ValueError('Expired transaction replayed')
                        return dict(match=(backend.commits==0 and backend.rates==tuple(RATES) and
                                           store.load()==record),authorization_expired=True,
                                    durable_receipt_retained=True,no_broker_write=True,no_replay=True)
                    if lose_ack:
                        # Kill the actual sandbox only after the verified virtual
                        # write and durable receipt completion, before the ACK.
                        original_complete=backend.complete
                        def complete_then_exit(intent):
                            original_complete(intent)
                            proc.kill()
                            proc.wait(timeout=3)
                        backend.complete=complete_then_exit
                        try:
                            controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                        except (OSError,EOFError):
                            pass
                        else:
                            raise ValueError('Lost acknowledgement accepted')
                        if not (client.closed and policy.closed and backend.commits==1 and
                                backend.rates==tuple(rates) and store.load() is None):
                            raise ValueError('Uncertain acknowledgement state')
                        try:
                            controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                        except ValueError:
                            pass
                        else:
                            raise ValueError('Completed write replayed')
                        return dict(match=(backend.commits==1 and backend.rates==tuple(rates) and
                                           store.load() is None),ack_lost=True,
                                    both_sides_closed=client.closed and policy.closed,
                                    durable_virtual_commits=backend.commits,no_replay=True)
                    result=controller_bridge.commit_pending(client,policy,backend,live_check=alive)
                    if tuple(rates)!=backend.rates or store.load() is not None:
                        raise ValueError('Virtual broker verification mismatch')
                    worst=max(worst,time.monotonic()-begin)
                    if result['state']!=channel.digest(ctl):
                        raise ValueError('Acknowledgement parity mismatch')
                    acks+=1
            if drop or lose_ack or expire_prepare or backend.commits!=acks or store.load() is not None or proc.wait(timeout=3)!=0:
                raise ValueError('Unexpected fixture completion')
            return dict(match=True,samples=len(rows),decisions=decisions,acknowledgements=acks,
                        durable_virtual_commits=backend.commits,
                        max_exchange_or_virtual_commit_ms=round(worst*1000,3))
        finally:
            policy.close()
            client.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)


def custom_settings_case(uid,gid,capsicum,*,lean=False):
    if type(lean) is not bool:
        raise ValueError('Invalid worker fixture mode')
    rates=[120000,25000]
    floors=[35000,6000]
    caps=[180000,35000]
    thresholds=(10.,15.,30.)
    rows=[(115.,1.,.5,.5,True,True)]*12
    hints=[170000,30000] if lean else [None,None]
    parent,child=socket.socketpair()
    with parent,child:
        proc=worker_runtime.start(child,uid,gid,len(rows),capsicum,rates,floors,caps,thresholds,
                                  diagnostic_history=not lean,learned=hints)
        child.close()
        client=controller_client.Client(parent,rates,floors,caps)
        controller=sqm.Controller(tuple(v/1000 for v in floors),tuple(v/1000 for v in caps),
                                  *thresholds,diagnostic_history=not lean)
        controller.learned_hint=[v/1000 if v is not None else None for v in hints]
        expected=channel.Engine(controller,rates,floors,caps)
        decisions=0
        try:
            worker_runtime.ready(parent,capsicum)
            for seq,row in enumerate(rows,1):
                msg=sample(seq,client.rates,row)
                if lean:
                    # Both hints expire before the first loaded decision.
                    # A later larger ceiling must not recreate a hint.
                    msg['learned_ceiling']=[None,29999] if seq==4 else list(hints)
                reply=client.step(msg)
                if reply!=expected.step(msg):
                    raise ValueError('Custom worker settings parity mismatch')
                if client.pending is not None:
                    decisions+=1
                    new=list(client.rates)
                    new[client.pending[0]]=client.pending[1]
                    # Synthetic acknowledgement only: this case tests launcher
                    # settings, not authorization or a native write.
                    ack=dict(schema=1,kind='applied',sequence=seq,rates=new)
                    if client.acknowledge_verified(new)!=expected.acknowledge(ack):
                        raise ValueError('Custom worker acknowledgement mismatch')
            if not decisions or proc.wait(timeout=3)!=0:
                raise ValueError('Custom worker fixture incomplete')
            if lean and (controller.learned_hint!=[None,None] or controller.telemetry or
                    any(controller.capacity) or any(controller.capacity_evidence.blocks)):
                raise ValueError('Lean worker fixture retained revoked advice or diagnostics')
            result=dict(match=True,samples=len(rows),decisions=decisions)
            if lean:
                result.update(revocation_verified=True,diagnostic_history=False)
            return result
        finally:
            client.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)


def probe(uid,gid,capsicum):
    if os.geteuid()!=0 or uid<=0 or gid<=0:
        raise ValueError('Root and non-root fixture required')
    results={}
    cases=list(replay.cases())
    cases.append(('quorum_recovery',[(195.,1.,.5,.5,True,True)]*12))
    cases.append(('pending_worker_loss',[(195.,1.,.5,.5,True,True)]*8))
    cases.append(('completed_write_ack_loss',[(195.,1.,.5,.5,True,True)]*8))
    cases.append(('expired_durable_prepare',[(195.,1.,.5,.5,True,True)]*8))
    for name,rows in cases:
        try:
            results[name]=run_case(uid,gid,rows,capsicum,
                drop=name=='pending_worker_loss',missing=(3,4) if name=='quorum_recovery' else (),
                lose_ack=name=='completed_write_ack_loss',
                expire_prepare=name=='expired_durable_prepare')
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            results[name]=dict(match=False)
            break
    if len(results)==len(cases) and all(v['match'] for v in results.values()):
        try:
            results['custom_worker_settings']=custom_settings_case(uid,gid,capsicum)
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            results['custom_worker_settings']=dict(match=False)
    if len(results)==len(cases)+1 and all(v['match'] for v in results.values()):
        try:
            results['lean_worker_hint_revocation']=custom_settings_case(uid,gid,capsicum,lean=True)
        except (OSError,ValueError,RuntimeError,EOFError,subprocess.SubprocessError):
            results['lean_worker_hint_revocation']=dict(match=False)
    return dict(schema=1,ok=len(results)==len(cases)+2 and all(v['match'] for v in results.values()),
                cases=results,note='Full-cycle synthetic protocol, durable receipts and virtual acknowledgements only; no live writes.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fixture-user',required=True)
    args=p.parse_args()
    try:
        user=pwd.getpwnam(args.fixture_user)
        if platform.system()!='FreeBSD' or user.pw_shell not in (
                '/usr/sbin/nologin','/sbin/nologin','/bin/false','/usr/bin/false'):
            raise ValueError('Native non-login fixture required')
        result=probe(user.pw_uid,user.pw_gid,True)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        result=dict(schema=1,ok=False,error='fixture_unavailable')
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    sys.exit(main())

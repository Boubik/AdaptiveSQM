"""Finite controller acceptance. Real worker IPC, disposable journals, virtual WAN."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
NATIVE = sys.platform.startswith('freebsd')
if NATIVE:
    if (not sys.flags.isolated or not sys.flags.no_site or os.geteuid() != 0
            or platform.machine() != 'amd64' or not platform.release().startswith('15.1-RELEASE')):
        raise SystemExit('Use isolated Python on a disposable FreeBSD 15.1 amd64 lab only')
    for path in (ROOT, *ROOT.parents, ROOT/'scripts', ROOT/'contrib', ROOT/'contrib/experimental'):
        if path.stat().st_uid or path.stat().st_mode & 0o022 or path.is_symlink():
            raise SystemExit('Require a protected, root-owned lab tree')
elif sys.platform != 'linux' or os.geteuid() == 0:
    raise SystemExit('Use an unprivileged Linux development checkout')

sys.path.insert(0, str(ROOT/'scripts'))
from virtual_regulation_fixture import Virtual, RATES, FLOORS, CAPS, THRESHOLDS, trace
import controller_client
import controller_channel
import worker_runtime as runtime
import native_session_lifecycle as lifecycle
import native_worker_rotation
import supervised_entry
import install_guard

BINARY = (ROOT/'contrib/experimental/asqm-worker' if NATIVE else
          ROOT/'rust/freebsd/target/release/asqm-worker')


@contextmanager
def linux_session(uid, gid, count, rates, floors, caps, thresholds=THRESHOLDS,
                  *, holds=(0., 0.), learned=(None, None)):
    config = controller_channel.encode(dict(schema=1, kind='reset', floors=floors,
        rates=rates, caps=caps, thresholds=thresholds, holds=holds,
        hints=learned, diagnostics=False)).decode()
    parent, child = socket.socketpair()
    with parent, child:
        proc = subprocess.Popen([BINARY, '--offline-fixtures', str(count), config],
            stdin=child, stdout=child, stderr=subprocess.DEVNULL, env={}, cwd='/')
        child.close()
        client = controller_client.Client(parent, rates, floors, caps)

        def alive():
            if proc.poll() is not None or client.closed:
                raise ValueError('worker retired')
        try:
            runtime.ready(parent, False)
            yield client, alive
        finally:
            client.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)


def interrupted_probe(uid, gid, tmp, direction, wan=False):
    v = Virtual(tmp)
    polls, rolled_back, clients = [], [], []
    from adaptive_sqm import RouteUnavailable
    route = v.reader.route
    missing = False
    def read_route():
        if missing:
            raise RouteUnavailable('fixture WAN unavailable', 'wan_no_ipv4')
        return route()
    v.reader.route = read_route

    @contextmanager
    def worker(rates, holds, budget):
        with runtime.session(uid, gid, budget, rates, list(FLOORS), list(CAPS),
                             THRESHOLDS, holds=holds) as pair:
            clients.append(pair[0])
            yield pair

    def wait():
        nonlocal missing
        missing = wan and not polls and v.backend.gain.probe is not None
        if polls:
            v.advance((.1, .1))
            return
        load = (.5, .5) if v.now < 16 else ((195., 1.), (1., 39.))[direction]
        v.advance(load, (None, None, 14.) if v.backend.gain.probe else (10., 12., 14.))

    def pause():
        if not clients[-1].closed or len(v.writes) != 1 or 'unconfirmed_increase' not in v.journal():
            raise ValueError('unsafe quorum pause')
        nonlocal missing
        polls.append(1)
        missing = wan and len(polls) in (1, 3)
        lost = len(polls) == 5 if wan else len(polls) <= 3
        v.advance((.1, .1), (None, None, 14.) if lost else (10., 12., 14.))

    result = lifecycle.session_lifecycle.run_rotating(
        v.policy, v.backend, v.collector, worker, count=40, stopping=lambda:False,
        wait=wait, publish=lambda row:None, progress=lambda:None, worker_budget=32,
        rotate_at=20, resync_notice=lambda *args:None, wan_wait=(lambda _: None) if wan else None, quorum_wait=pause, recover_pending_quorum=True,
        preserve_calibration=True, pending_rollback_notice=rolled_back.append)
    ok = (result['restored'] and len(polls)==(7 if wan else 5) and len(rolled_back)==1 and
          rolled_back[0].desired==RATES and len(v.writes)==2 and
          v.writes[0][0]==direction and v.writes[1]==(direction,RATES[direction]/1000)
          and all(c.closed for c in clients) and not v.path.exists())
    return dict(match=ok, polls=len(polls), verified_rollbacks=len(rolled_back))


def kernel_check(uid, gid):
    """Independently verify the running child's authority on FreeBSD 15.1."""
    parent, child = socket.socketpair()
    with parent, child:
        parent.settimeout(4)
        proc = runtime.start(child, uid, gid, 5, True, list(RATES), list(FLOORS),
                             list(CAPS), THRESHOLDS, diagnostic_history=False)
        try:
            child.close()
            runtime.ready(parent, True)

            def inspect(*args):
                output = subprocess.check_output(['/usr/bin/procstat', *args, str(proc.pid)],
                    text=True, timeout=2, env={'LC_ALL':'C'})
                return [line.split() for line in output.splitlines()
                        if line.split()[:2] == [str(proc.pid), 'asqm-worker']]

            credentials, = inspect('-s')
            if (list(map(int, credentials[2:8])) != [uid]*3 + [gid]*3 or
                    credentials[8:] != ['077', 'C', str(gid)]):
                raise ValueError('unexpected credentials or missing capability mode')
            rows = inspect('-f', '-C')
            fds = {row[2]: row for row in rows if row[2].isdigit()}
            if (any(row[2] == 'ctty' for row in rows) or set(fds) != {'0','1','2'} or
                    any(fds[k][3:4] + fds[k][5:7] != ['s', rights, 'UDS']
                        for k, rights in [('0','rd,re'), ('1','wr,sd')]) or
                    fds['2'][5:] != ['wr,sd', '-', '/dev/null']):
                raise ValueError('unexpected descriptors or rights')
            parent.close()
            if proc.wait(timeout=3) != 0:
                raise ValueError('unclean worker exit')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
    return dict(capability_mode=True, descriptors=3, controlling_terminal=False)


def main():
    digest = hashlib.sha256(BINARY.read_bytes()).hexdigest()
    if NATIVE:
        if digest != supervised_entry.BETA_SHA256 or digest != install_guard.BETA_SHA256:
            raise ValueError('Unpinned worker')
        runtime.PINNED_RUST = (BINARY, digest)
        account = pwd.getpwnam('nobody')
        uid, gid = account.pw_uid, account.pw_gid
        if uid <= 0 or gid <= 0 or account.pw_shell not in ('/usr/sbin/nologin', '/bin/false'):
            raise ValueError('Invalid fixture account')
    else:
        uid, gid = os.getuid(), os.getgid()
        runtime.session = linux_session
    report = dict(worker=digest, system=platform.release(), capsicum=NATIVE, cases={})
    if NATIVE:
        report['kernel'] = kernel_check(uid, gid)
    for name in ('gain', 'rollback', 'decrease', 'budget', 'stop', 'fault', 'rotation',
                 'replacement_fault', 'continuous_stop', 'loss_down', 'loss_up', 'wan_down', 'wan_up'):
        with tempfile.TemporaryDirectory(prefix='asqm-beta-') as tmp:
            if name in ('gain', 'rollback', 'decrease'):
                with runtime.session(uid, gid, 48, list(RATES), list(FLOORS),
                                     list(CAPS), THRESHOLDS) as (client, alive):
                    result = trace(Virtual(tmp), client, alive, name)
            elif name.startswith(('loss_', 'wan_')):
                result = interrupted_probe(uid, gid, tmp, int(name.endswith('_up')), name.startswith('wan_'))
            elif name in ('replacement_fault', 'continuous_stop'):
                result = native_worker_rotation.scenario(uid, gid, name, tmp)
            elif name == 'rotation':
                result = lifecycle.rotation(uid, gid, tmp)
            else:
                result = lifecycle.scenario(uid, gid, tmp, name)
            if result['match'] is not True:
                raise ValueError('Unexpected virtual result: '+name)
            report['cases'][name] = result
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()

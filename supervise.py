#!/usr/bin/env python3
"""Independent worker watchdog; no automatic retry after a fault."""
import argparse
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import adaptive_sqm as sqm
from adaptive_sqm import private_dir, emit


def wait_for_shaper(args, stopping):
    """Wait for WAN and scheduler readiness before starting a worker; never write."""
    sqm.IFACE = args.interface
    deadline = time.monotonic() + args.startup_timeout
    next_log = 0
    while not stopping():
        try:
            initial = sqm.snapshot()
            sqm.route_identity()
            sqm.parse_counters(sqm.run('/usr/bin/netstat', '-ibn', '-I', args.interface))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            now = time.monotonic()
            if now >= deadline:
                raise RuntimeError('Shaper/WAN readiness timeout: ' + str(exc)) from exc
            if now >= next_log:
                emit(event='waiting_for_shaper', error=str(exc))
                next_log = now + 10
            time.sleep(min(2, max(0, deadline - now)))
        else:
            emit(event='preflight_ready', ids=initial[0], limit_mbps=initial[1])
            return not stopping()
    return False


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--active', action='store_true', help='experimental continuous writes; default observe')
    parser.add_argument('--interface',default='pppoe0')
    parser.add_argument('--state-dir',default='/var/db/adaptive_sqm')
    parser.add_argument('--duration',type=int,default=0,help='observe seconds, or zero for continuous; active must be zero')
    parser.add_argument('--startup-timeout',type=int,default=120,help='seconds to wait for WAN/shaper readiness at boot')
    parser.add_argument('--min-down',type=float,default=100)
    parser.add_argument('--min-up',type=float,default=15)
    parser.add_argument('--max-down',type=float)
    parser.add_argument('--max-up',type=float)
    args=parser.parse_args()
    if args.active and (os.geteuid()!=0 or args.duration!=0): parser.error('active requires root and duration zero')
    if args.duration<0: parser.error('negative duration')
    if not 0<=args.startup_timeout<=600: parser.error('startup timeout must be 0–600 seconds')
    if not sqm.re.fullmatch(r'[A-Za-z0-9_]{1,15}',args.interface): parser.error('invalid interface name')
    state=private_dir(args.state_dir)
    with open(state/'supervisor.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        heartbeat=state/'heartbeat'
        script=Path(__file__).resolve().with_name('adaptive_sqm.py')
        common=[sys.executable,'-u',str(script),'--interface',args.interface,'--state-dir',str(state)]
        cmd=common+['--persist','--duration',str(args.duration),'--min-down',str(args.min_down),'--min-up',str(args.min_up)]
        for flag,val in [('--max-down',args.max_down),('--max-up',args.max_up)]:
            if val is not None: cmd.extend([flag,str(val)])
        if args.active: cmd+=['--apply','--service']
        stopping=False
        def stop(_signum,_frame):
            nonlocal stopping
            stopping=True
        signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
        # An existing journal may belong to an earlier crashed worker; never
        # silently start a new writer. Operator must inspect/recover first.
        if args.active and (state/'recovery.json').exists():
            raise RuntimeError('Unresolved recovery journal; run adaptive_sqm.py --recover')
        if not wait_for_shaper(args, lambda: stopping):
            emit(event='supervisor_stopped_before_worker'); return 0
        heartbeat.touch(mode=0o600)
        env=dict(os.environ,ADAPTIVE_SQM_SUPERVISED=str(os.getpid()),ADAPTIVE_SQM_HEARTBEAT=str(heartbeat))
        child=subprocess.Popen(cmd,env=env)
        emit(event='supervisor_started',active=args.active,pid=child.pid)
        fault=False
        seen=heartbeat.stat().st_mtime_ns
        seen_at=time.monotonic()
        try:
            while child.poll() is None:
                stamp=heartbeat.stat().st_mtime_ns
                if stamp!=seen:
                    seen=stamp; seen_at=time.monotonic()
                if stopping or time.monotonic()-seen_at>30:
                    fault=not stopping
                    if fault: emit(event='watchdog_timeout',pid=child.pid)
                    child.terminate()
                    try: child.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        child.kill(); child.wait(); fault=True
                    break
                time.sleep(1)
        finally:
            if child.poll() is None:
                child.terminate()
                try: child.wait(timeout=20)
                except subprocess.TimeoutExpired: child.kill(); child.wait()
            # Acquire the worker's exclusive lock in a separate process.
            # If ownership changed, recovery refuses to write and preserves the journal.
            if args.active and (state/'recovery.json').exists():
                try:
                    result=subprocess.run(common+['--recover'],timeout=45,check=False)
                    fault=fault or result.returncode!=0
                except subprocess.TimeoutExpired:
                    emit(event='watchdog_recovery_timeout'); fault=True
            heartbeat.unlink(missing_ok=True)
            emit(event='supervisor_finished',worker_status=child.returncode,fault=fault)
        return 1 if fault or child.returncode!=0 else 0


if __name__=='__main__':
    try: sys.exit(main())
    except Exception as exc:
        emit(event='supervisor_fatal',error=str(exc)); sys.exit(1)

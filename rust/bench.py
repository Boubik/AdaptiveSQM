"""Linux warm policy benchmark. Run after building the release example."""
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sqm_controller import Controller


def python_pass():
    ctl = Controller((20., 4.), (200., 40.), diagnostic_history=False)
    rates = (100., 20.)
    rows = []
    for t in range(1, 3501):
        phase = t % 100
        traffic = ((0., 0.) if phase < 20 else (99., 1.) if phase < 50
                   else (1., 20.) if phase < 80 else (90., 18.))
        raw = 70. if 41 <= phase <= 45 or 70 <= phase <= 75 or 90 <= phase <= 95 else 2.
        rows.append((float(t), traffic, raw))
    times, actions = [], []
    start = time.process_time_ns()
    for t, traffic, raw in rows:
        now = time.perf_counter_ns()
        action = ctl.step(t, rates, traffic, raw, raw=raw)
        if action:
            ctl.applied(t, rates, action)
            i, new, reason = action
            rates = (rates[0], new) if i else (new, rates[1])
        times.append(time.perf_counter_ns()-now)
        if action:
            actions.append([int(t), [i, round(new*1000), reason]])
    cpu = time.process_time_ns()-start
    times.sort()
    mem = {line.split()[0]: int(line.split()[1])
           for line in Path('/proc/self/status').read_text().splitlines()
           if line.startswith(('VmRSS:', 'VmHWM:'))}
    return [cpu, times[1749], times[3324], times[3464],
            mem['VmRSS:'], mem['VmHWM:'], actions]


def report(name, rows):
    cpu, p50, p95, p99, rss, peak = zip(*(r[:6] for r in rows[1:]))
    if len(cpu) != 10 or min(cpu) <= 0:
        raise ValueError('invalid process CPU measurement')
    print(name, 'CPU ns/sample', statistics.median(cpu)/3500,
          'p50/p95/p99 ns', *(statistics.median(c) for c in (p50, p95, p99)),
          'RSS KiB', rss, 'peak KiB', max(peak))


if __name__ == '__main__':
    binary = ROOT / 'rust/controller/target/release/examples/bench'
    rust = list(map(json.loads, subprocess.check_output([binary]).splitlines()))
    python = []
    for i in range(11):
        row = python_pass()
        if row.pop() != rust[0][-1]:
            raise ValueError('benchmark action mismatch')
        python.append(row)
    print('actions/pass', len(rust[0][-1]))
    report('Python', python)
    report('Rust', rust)

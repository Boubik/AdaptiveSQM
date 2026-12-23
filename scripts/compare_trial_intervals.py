#!/usr/bin/env python3
"""Offline paired screening of sanitized native_trial_report interval JSON.

No service, network, configuration, subprocesses or privileged state access.
Traffic is a mean over measured samples; the screen does not prove equal load.
"""
import argparse
import json
import math
import os
import re
import stat
import statistics
import sys

COMMANDS = ('route', 'ifconfig', 'netstat', 'ping', 'ipfw')
MAX_BYTES = 65536
MAX_PAIRS = 20


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def reject_constant(_value):
    raise ValueError('Non-finite JSON')


def read_report(path):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError('Expected bounded regular JSON file')
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Oversized report')
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=reject_constant)


def number(value, lower, upper):
    if type(value) not in (int, float) or not lower <= value <= upper or not math.isfinite(value):
        raise ValueError('Invalid numeric report field')
    return value


def count(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError('Invalid report counter')
    return value


def rates(value, lower=0):
    if type(value) is not list or len(value) != 2:
        raise ValueError('Missing two-direction evidence')
    return [number(v, lower, 100000) for v in value]


def project(row):
    if type(row) is not dict or type(row.get('schema')) is not int or row['schema'] != 1 or row.get('ok') is not True:
        raise ValueError('Expected successful interval report')
    commit, version = row.get('installed_commit'), row.get('installed_version')
    if (type(commit) is not str or not re.fullmatch(r'[a-f0-9]{40}', commit) or
            type(version) is not str or not re.fullmatch(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-rc[0-9]{1,6})?', version)):
        raise ValueError('Missing installed source identity')
    elapsed = number(row.get('interval_seconds'), 1, 310)
    cpu = number(row.get('cpu_seconds'), 0, elapsed * 1024)
    samples = count(row.get('samples'))
    writes = count(row.get('writes'))
    gains = count(row.get('confirmed_gains'))
    sample_writes=writes
    if 'rate_writes' in row:
        breakdown=row['rate_writes']
        if (type(breakdown) is not dict or set(breakdown)!={'sample','operating_resume','recovery_rollback'} or
                sum(count(v) for v in breakdown.values())!=writes):
            raise ValueError('Invalid rate write breakdown')
        sample_writes=breakdown['sample']
    if samples == 0 or sample_writes > samples or gains > samples:
        raise ValueError('Inconsistent interval counters')
    calls = row.get('native_command_counts')
    if type(calls) is not dict or set(calls) != set(COMMANDS):
        raise ValueError('Missing command counts')
    calls = {k: count(calls[k]) for k in COMMANDS}
    return dict(commit=commit, version=version, elapsed=elapsed,
                traffic=rates(row.get('traffic_sample_mean_mbps')),
                initial=rates(row.get('initial_limit_mbps'), .001),
                final=rates(row.get('final_limit_mbps'), .001),
                metrics=dict(cpu_percent_one_core=100 * cpu / elapsed,
                             native_calls_per_sample=sum(calls.values()) / samples,
                             ping_calls_per_sample=calls['ping'] / samples,
                             samples_per_minute=60 * samples / elapsed,
                             writes_per_minute=60 * writes / elapsed,
                             gains_per_minute=60 * gains / elapsed))


def close(a, b, absolute, relative):
    return abs(a - b) <= max(absolute, relative * max(abs(a), abs(b)))


def compare(pairs, *, load_absolute=1.0, load_relative=.10, duration_relative=.10,
            initial_relative=.05):
    if not 1 <= len(pairs) <= MAX_PAIRS:
        raise ValueError('Expected 1–20 explicit report pairs')
    for v in (load_relative, duration_relative, initial_relative):
        number(v, 0, 1)
    number(load_absolute, 0, 100000)
    results, identities = [], None
    for raw_a, raw_b in pairs:
        a, b = project(raw_a), project(raw_b)
        identity = ((a['commit'], a['version']), (b['commit'], b['version']))
        if identities is not None and identities != identity:
            raise ValueError('Source identity changed within an arm')
        identities = identity
        reasons = []
        if not close(a['elapsed'], b['elapsed'], 0, duration_relative):
            reasons.append('duration_mismatch')
        for i, direction in enumerate(('download', 'upload')):
            if not close(a['traffic'][i], b['traffic'][i], load_absolute, load_relative):
                reasons.append(direction + '_traffic_mismatch')
            if not close(a['initial'][i], b['initial'][i], 0, initial_relative):
                reasons.append(direction + '_initial_limit_mismatch')
        deltas = {k: b['metrics'][k] - v for k, v in a['metrics'].items()} if not reasons else None
        results.append(dict(screen_passed=not reasons, reasons=reasons,
                            duration_seconds=[a['elapsed'], b['elapsed']],
                            traffic_sample_mean_mbps=[a['traffic'], b['traffic']],
                            initial_limit_mbps=[a['initial'], b['initial']],
                            final_limit_mbps=[a['final'], b['final']],
                            a_metrics={k: round(v, 6) for k, v in a['metrics'].items()},
                            b_metrics={k: round(v, 6) for k, v in b['metrics'].items()},
                            delta_b_minus_a=None if deltas is None else {k: round(v, 6) for k, v in deltas.items()}))
    passed = sum(r['screen_passed'] for r in results)
    aggregate = None
    # Do not silently drop non-matching pairs and summarize a selected subset.
    if passed == len(results):
        aggregate = {k: round(statistics.median(r['delta_b_minus_a'][k] for r in results), 6)
                     for k in results[0]['delta_b_minus_a']}
    return dict(schema=1, screen_passed=passed == len(results), pairs_passed=passed,
                pairs_total=len(results), arms=[dict(commit=c, version=v) for c, v in identities],
                thresholds=dict(load_absolute_mbps=load_absolute, load_relative=load_relative,
                                duration_relative=duration_relative, initial_limit_relative=initial_relative),
                pairs=results, median_paired_delta_b_minus_a=aggregate,
                note='Heuristic mean-load/duration/initial-limit screen only. Match workload, hardware, settings, link and trial order independently. '
                     'Sample means are not goodput, latency or time-weighted load. CPU percentage differences are percentage points. '
                     'No proof of causation, safety or performance improvement; no native operations.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pair', nargs=2, action='append', required=True, metavar=('A_JSON', 'B_JSON'))
    parser.add_argument('--load-absolute', type=float, default=1.0)
    parser.add_argument('--load-relative', type=float, default=.10)
    parser.add_argument('--duration-relative', type=float, default=.10)
    parser.add_argument('--initial-relative', type=float, default=.05)
    args = parser.parse_args(argv)
    try:
        if len(args.pair) > MAX_PAIRS:
            raise ValueError('Too many report pairs')
        result = compare([(read_report(a), read_report(b)) for a, b in args.pair],
                         load_absolute=args.load_absolute, load_relative=args.load_relative,
                         duration_relative=args.duration_relative, initial_relative=args.initial_relative)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        print(json.dumps(dict(schema=1, error='comparison_refused')))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result['screen_passed'] else 2


if __name__ == '__main__':
    sys.exit(main())

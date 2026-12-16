#!/usr/bin/env python3
"""Deterministic offline policy scenarios. Never reads or writes firewall state."""
import argparse
from collections import deque
import json
from pathlib import Path
import statistics
import sys

# Import the controller from the same reviewed source checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import adaptive_sqm as sqm

SCENARIOS = ("healthy", "single_missing", "rotating_missing", "quorum_outage", "quorum_outage_during_probe",
             "upload_congestion", "mixed_congestion", "low_speed",
             "idle", "single_spike", "capacity_drop")


def scenario(name):
    if name not in SCENARIOS:
        raise ValueError("Unknown scenario")
    for cycle in range(1, 41):
        replies = [20., 20., 20.]
        traffic = (95., 2.)
        excess = 2.
        if name == "single_missing":
            replies[2] = None
        elif name == "rotating_missing":
            replies[cycle % 3] = None
        elif ((name == "quorum_outage" and 6 <= cycle <= 9) or
                (name == "quorum_outage_during_probe" and 10 <= cycle <= 13)):
            replies = [None, None, 20.]
        elif name == "upload_congestion":
            traffic, excess = (4., 19.), 65.
        elif name == "mixed_congestion":
            traffic, excess = (95., 19.), 65.
        elif name == "low_speed":
            traffic = (.45, .01)
        elif name == "idle":
            traffic = (.1, .1)
        elif name == "single_spike":
            traffic = (60., 2.)
            excess = 65. if cycle == 11 else 2.
        elif name == "capacity_drop":
            # Prescribed trace, not a physical-link simulation: upload RTT
            # rises while delivery drops below the old configured ceiling.
            traffic = (4., 10.) if cycle < 11 else (4., 12.)
            excess = 65. if 11 <= cycle <= 25 else 2.
        yield cycle, traffic, excess, dict(zip(sqm.TARGETS, replies))


def replay(name, guarded=True):
    rates = (.5, .1) if name == "low_speed" else (100., 20.)
    initial = rates
    ctl = sqm.Controller(tuple(.2 * rate for rate in rates),
                         tuple(2 * rate for rate in rates))
    telemetry = sqm.ProbeTelemetry()
    recent = deque(maxlen=3)
    actions = []
    blocked = missing = 0
    recovering = False
    recovery_streak = 0
    for now, traffic, raw, rtts in scenario(name):
        telemetry.add(rtts)
        if sum(value is not None for value in rtts.values()) < 2:
            missing += 1
            recovering = True
            recovery_streak = 0
            ctl.feedback = None
            recent.clear()
            ctl.hist.clear()
            ctl.increase_ready_samples=0
            continue
        if recovering:
            recovery_streak += 1
            if recovery_streak < 2:
                continue
            recovering = False
        recent.append(raw)
        delay = statistics.median(recent) if len(recent) == 3 else None
        decision = ctl.step(now, rates, traffic, delay, True, raw=raw,
                            probe_quality_ok=not guarded or telemetry.increase_allowed())
        if ctl.reason == "increase_blocked_probe_quality":
            blocked += 1
        if decision:
            i, new, reason = decision
            ctl.applied(now, rates, decision)
            rates = tuple(new if index == i else value for index, value in enumerate(rates))
            actions.append(dict(cycle=now, direction=sqm.NAMES[i], rate_mbps=new, reason=reason))
    return dict(scenario=name, guarded=guarded, initial_mbps=initial,
                final_mbps=rates, cycles=40, missing_quorum_cycles=missing,
                blocked_cycles=blocked, actions=actions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="all")
    args = parser.parse_args()
    names = SCENARIOS if args.scenario == "all" else (args.scenario,)
    print(json.dumps([replay(name, guarded) for name in names for guarded in (False, True)],
                     indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# AdaptiveSQM 2.0 Alpha evaluation

**Recommendation — proceed to a separately approved read-only Beta design.**
The Rust controller matched the Python policy and virtual worker on the
tested inputs. Keep RC40 independent. No live writes, release or change
to the installed runtime is authorized by this evaluation.

## Identity and reproduction

The implementation under test is [9fb9af7](https://github.com/Boubik/AdaptiveSQM/commit/9fb9af7bd718657cbb4d5cabef7780f51ad36d7d)
on `feature/2.0-rust-alpha`. The Python reference is 1.22.0-rc13,
`83b5863fa7616bac1568ca5a557caeb599cf87a2`. [SHA-256 pins](../rust/reference.sha256)
cover the policy, scenario generator, adapter, channel and profile definitions.
The [fixture format](rust-alpha.md#fixture-v1) separates input and expected state.
Two generations of the 27 base traces gave the same SHA-256 digest
`be27025ba9f10f46492aa82260006c100e8e45ddf901ef8fa3051ac77cb3a243`.
Changing a hold reason was detected at step 1 of healthy-False.

Run from the root of a clean checkout on Linux. Cargo may need the registry
for the initial locked build. All controller inputs are synthetic.

```sh
rust/verify.sh
```

For separate measurements after the initial build, use these commands.

```sh
cargo build --manifest-path rust/controller/Cargo.toml --release --locked --bins --examples
python3 -B rust/replay.py
python3 -B rust/check.py --long
python3 -B rust/bench.py
```

## Differential evidence

| Input | Sessions | Events including reset and ACK | Rejected frames | Differences |
| --- | ---: | ---: | ---: | ---: |
| Ten scenarios in both guard modes and seven adapter cases | 27 | 946 | 0 | 0 |
| Profile, boundary, lifecycle and rejection cases | 104 | 6,327 | 56 | 0 |
| Seed 13, 7,000 seconds | 2 | 7,132 | 0 | 0 |
| Seed 40, 259,200 seconds | 75 | 262,241 | 0 | 0 |

The 28 deliberately invalid cases each include a further frame after closure.
Coverage includes missing, duplicate and wrong ACKs, drift, extra or duplicate
fields, invalid types, non-finite numbers, oversized frames, timing violations,
loss of quorum, quality loss, conflicting gain evidence and revoked ceilings.
All four profiles run with and without diagnostic history. Dense 10 ms input
reached the limits of 120 control rows and 1,800 diagnostic rows.

Seed 40 used one sample per simulated second, 74 rotations and 2,966 matching
virtual ACKs. Of these, 1,095 increased download and 604 increased upload.
564 reduced download and 528 reduced upload. The remaining 175 reverted
probes after unstable replies (115), no confirmed gain (30) or ended demand
(30). No session exceeded 3,500 samples. Idle tails ensured rotation outside
a probe. Rates carried over with conservative holds of 1,800 and 30 seconds
from the last virtual write. This is a scripted workload with virtual time.
It does not establish a native 72-hour soak or model WAN performance.

The driver compares the intercepted pre-limit decision and the pending
post-limit proposal on every step, including direction, integer kbit/s and
reason. It also checks closed state, sequence, time, committed rates, quorum
recovery, retry delays, cooldowns, scale, hints, probe and feedback objects
and outcomes. The control deque is checked incrementally by length and latest
row after every event. Diagnostic history is checked by count. Numeric equality
is exact after JSON decoding. No action or state tolerance is applied.

## Regression and measurement

The baseline and post-port runs each passed the 63 focused controller tests.
Both full Python runs completed 1,774 tests with zero failures and one skip
(`test_actual_privilege_drop_in_disposable_fixture` requires disposable root).
The original all-scenarios replay passed. Cargo fmt and Clippy with warnings
denied passed. All four Rust tests passed in debug and release builds.

Local Linux x86-64 cloud VM, AMD EPYC 9V74, four CPU quota, Python 3.12.14,
rustc 1.101.0 (4fe83d837), Cargo 1.101.0. Use the same host for each pair.

```sh
for pass in 1 2 3 4 5; do python3 -B rust/bench.py; done
```

[Five consecutive runs](../rust/benchmark-linux.txt) each warmed up once and
measured ten passes of 3,500 precomputed samples per language. Each pass
produced the same 42 virtual actions. The table gives the median of the five
per-run medians, with maximum observed peak RSS. Latency percentiles use
nearest rank within each pass. Process CPU includes the timing loop and
action recording. Decision latency includes applying a virtual change.
Startup, parsing, IPC, trace construction, diagnostic histories and the
worker digest are outside the timed interval.

| Runtime | CPU µs/sample | P50 µs | P95 µs | P99 µs | Peak RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python | 11.765 | 6.605 | 25.102 | 133.692 | 12,292 |
| Rust release | 0.309 | 0.110 | 0.441 | 1.197 | 1,828 |

Median first-to-last pass RSS rose from 12,272 to 12,288 KiB in Python
and 1,788 to 1,796 KiB in Rust. RSS includes harness and runtime memory.
These short measurements cannot exclude slow leaks. Shared VM scheduling
and clock overhead affect timings, particularly the tails. Across the five
runs CPU ranged from 11.448 to 16.735 µs/sample in Python and 0.291 to
0.417 in Rust. The observed reduction applies only to this policy workload.

## Safety review and remaining risks

- Rust forbids unsafe code in the crate, executable and timing example.
  The library receives data and timestamps as values. It has no socket,
  filesystem, command, device or clock access. Serde derives strict schemas.
  serde_json provides round-trip float parsing and result serialization.
  Cargo.lock pins dependencies. The example alone uses cpu-time for process
  timing. These dependencies still need independent supply-chain review.
- The worker accepts at most 512 ASCII bytes per frame and 3,600 samples per
  session. The latter also bounds subsecond probe and feedback vectors.
  Invalid frames close the worker. A pending action blocks new samples.
  Only a matching virtual acknowledgement applies the bounded proposal.
  One regression checks a raw 159,700 kbit/s request reduced to 159,650
  from 155,000 and rejects acknowledgement of the larger value.
- The reset prefix belongs to the trusted offline driver. There is no
  authentication, production IPC or write authority here. The harness
  compares semantic state, excluding Python's diagnostic digest, passive
  capacity summaries and GUI metrics. The nominal telemetry window in Rust
  retains rows for timing and eviction checks only. The profile contract
  covers four presets with explicit finite rate bounds.
- The tests do not establish exhaustive equivalence, physical disk traffic,
  FreeBSD resource use, independent gain verification or crash recovery.
  Unconfirmed-increase recovery remains a broker responsibility under S1.

## Next decision

First review the dependency graph and rejection boundary independently.
If Beta is approved, isolate a read-only FreeBSD adapter and compare sanitized
measurements alongside the reference. Require separate disposable-VM tests
of Capsicum, ownership checks, interrupted writes, journal recovery and
rollback before considering any write path. Retain the native S1–S5 gates.

# AdaptiveSQM 2.0 Alpha — offline Rust controller

[Roadmap](../ROADMAP.md#current-direction) · [Task status](TODO.md#20-alpha-development) · [Security model](security.md)

## Outcome and boundaries

Determine whether a safe Rust controller can reproduce 1.x decisions on
identical inputs. Provide a repeatable comparison and a recommendation on
whether to proceed. A documented difference is useful evidence and must stay
visible until resolved. A speedup is a hypothesis.

Work on `feature/2.0-rust-alpha` in a development environment. The reference
is [1.22.0-rc13](https://github.com/Boubik/AdaptiveSQM/commit/83b5863fa7616bac1568ca5a557caeb599cf87a2).
Keep the reference algorithm, installed bundle, Python and C runtime, GUI,
installer, service defaults and `RELEASE_VERSION` unchanged. The running
1.21.0-rc40 trial is independent. Leave it and its checkout alone.

Use a standalone crate under `rust/controller/` and an offline test driver.
Keep the controller library deterministic. Supply time and data as values.
No unsafe Rust, FFI, privileged operations, network access, device access or
subprocesses in the library. Keep fixture I/O and process orchestration in
the test harness. Use bounded inputs and histories. Prefer the standard
library and document any added dependency. Check the repository's `*.lock`
ignore rule when pinning dependencies for an executable.

## A1 — Establish the reference

1. Inspect [the pure controller](../sqm_controller.py),
   [offline scenarios](../scripts/replay_controller.py),
   [the replay adapter](../contrib/experimental/controller_replay.py) and
   [the worker state machine](../contrib/experimental/controller_channel.py).
   Record the source revision and hashes of the reference files with fixtures.
2. Generate deterministic synthetic traces from the existing cases. Define a
   versioned schema for session parameters, input events and expected results.
   Record sequence, monotonic time, rates and bounds, traffic, raw and filtered
   excess RTT, readiness, quorum, quality, gain state, trusted increase gates,
   hint ceilings and virtual acknowledgements where applicable. Specify units
   and preserve absent fields, nulls and zero distinctly.
3. Keep Python expectations separate from Rust inputs. Regenerate twice and
   check determinism. Include a negative control that changes one expectation
   and proves the comparator fails with the trace name and first divergent step.
   Sparse GUI history cannot reconstruct the controller's full input stream.

## A2 — Port the pure policy

Port rate rounding and readback granularity first. Exercise half-way values,
slow links and the 1 Gbit/s boundary. Use integer kbit/s at the worker boundary
and preserve Python rounding semantics in policy calculations.

Implement initialization, reset, bounded evidence windows, congestion
classification, independent directional timers, feedback, upward probes,
learned ceilings, confirmation and rollback. Cover all four profiles. Compare
the raw `Controller.step` result before applying worker limits. Test decisions
with and without diagnostic history. Never use an expected Python answer to
choose a Rust action.

## A3 — Reproduce the worker contract offline

Compare against `controller_channel.Engine` separately. Feed identical samples,
virtual ACKs and resets to each implementation. Apply the worker's directional
gates, rate bounds and observable steps. A proposal remains pending until its
matching verified virtual ACK. Call the equivalent of `Controller.applied` only
then, with the bounded rate. A missing, duplicate or wrong ACK must never count
as success. Simulate the permitted behavior of the reference on the next event.

Check exact agreement per event on acceptance or rejection, no action versus
action, direction, proposed kbit/s, reason, pending state, committed rates and
rollback outcome. Compare the state that influences subsequent decisions,
including cooldowns and probe outcomes. Document any numeric tolerance for
diagnostic floats separately. Never let a tolerance hide an action mismatch.
Use semantic comparisons across languages where JSON float formatting differs.

## A4 — Test failure paths and sustained runs

| Area | Cases to exercise |
| --- | --- |
| Demand | Idle, bursts, competing directions, short load endings, capacity loss and recovery |
| RTT and probes | Spike, missing RTT, rotating loss, stale evidence, quality loss and quorum loss during an increase |
| Lifecycle | Reset, new worker with hold timers, gaps, non-monotonic time, revoked hints and mismatched ACK |
| Validation | Wrong types, malformed or oversized frames, duplicate fields, non-finite numbers, rate drift and out-of-range values |
| Duration | Fixed seeds and at least one 72-hour simulated timeline at one-second cadence with bounded memory |

Respect the reference session and rotation limits on long traces. Stream
the comparisons and retain a short reproducible failure case. Report seed,
event counts, resets, rejects, mismatches and maximum retained history.
Test invalid input at the layer that validates it in 1.x. A broker-only
recovery action stays outside the controller. Track that separately under S1.
Simulated time does not count towards the native 72-hour soak.

## A5 — Evaluate and hand off

From the repository root, confirm the Python baseline before and after the port.

```sh
python3 -B scripts/replay_controller.py --scenario all
python3 -B -m unittest discover -s tests -p 'test_controller*.py' -v
python3 -B -m unittest discover -s tests -v
```

Once the crate exists, run these checks and add the exact differential replay
and benchmark commands to this section. Provide one reproducible offline
verification entry point that exits nonzero on any unexpected difference.

```sh
cargo fmt --manifest-path rust/controller/Cargo.toml --all -- --check
cargo clippy --manifest-path rust/controller/Cargo.toml --all-targets -- -D warnings
cargo test --manifest-path rust/controller/Cargo.toml
cargo test --manifest-path rust/controller/Cargo.toml --release
```

Measure the Python reference and optimized Rust on identical traces on the same
machine. Separate warm steady-state policy cost from startup, parsing and IPC.
Report toolchain, hardware, repeat count, CPU time per sample, median and P95/P99
decision latency, peak RSS and memory trend. Keep output volume separate from
physical disk traffic. Do not infer appliance CPU or WAN quality from a replay.

Write the results in `docs/rust-alpha-results.md`. Include commands, source
identity, scenario counts, exclusions, failing cases and safety review. Mark
parity only with zero unexplained decision, state or rejection differences and
successful required tests. If evidence is insufficient, report the gap. A
recommendation to advance still requires a separate decision before Beta.

## Handoff

- **Starting point** — 1.22.0-rc13 reference, offline Alpha planned.
- **Reference smoke check** — On Python 3.12.16 the 63 controller tests passed.
  Two runs of `scripts/replay_controller.py --scenario all` produced identical
  output covering ten scenarios in both guard modes, 800 cycles and 28 virtual
  actions. These summaries omit individual hold steps. A1 still needs full
  event traces for differential testing.
- A1 on b1a847c. Run `python3 -B rust/replay.py` for two generations,
  a mutated expectation and SHA-256 over 27 traces (946 records). Pins in
  `rust/reference.sha256` match rc13. Focused Python baseline passed 63/63.
  Next implement A2 and compare with the captured pre-limit decision.

### Fixture v1

Each named trace contains pairs of independent compact JSON strings. Input
starts with a reset (initial rates, floors, caps and nullable launch hints in
down/up kbit/s, low/high/severe ms, absolute increase/decrease holds in
seconds, diagnostics flag). Following frames are channel schema 1 sample or
applied messages, with sequence starting at one, monotonic seconds, traffic
in Mbit/s, excess delay and raw RTT in ms, other rates in kbit/s. Omission
selects legacy semantics only for optional gates, gain and ceilings. Null
RTT or hints mean unavailable. Zero is a measurement. Expected arrays follow
`snapshot` field order, using Python internal units (Mbit/s) inside policy
objects. Both raw and pending decisions use integer kbit/s.
- A2 after 77225db. Python baseline 1774 tests, one root-only skip.
  Rust rounding and granularity unit test passed. Policy remains private
  until wired to the bounded A3 session. Serde derives strict input records
  and serde_json provides round-trip float parsing and result serialization.
  The executable dependency graph is pinned in Cargo.lock.
- A3 on top of 6a0c0c8. Build with Cargo in release mode then run
  `python3 -B rust/check.py`. Zero differences across the initial 946 events
  including 36 proposals. The last snapshot field counts diagnostic rows.
  Clippy passed. Next extend rejection and sustained coverage.
- A4 on aa28375 with stress driver. `python3 -B rust/check.py --long`
  passed seed 13 (7000 samples) and seed 40 (259200 samples, 75 sessions,
  2966 ACKs, peak control history 120). No differences. Four Rust unit
  tests passed including 3600-sample budget and 1800-row diagnostics limit.
  Next run the complete verification and report timings.
- A5 after a5bd4c1. On Linux run `rust/verify.sh` from the repository root.
  For timing alone build the release example with
  `cargo build --manifest-path rust/controller/Cargo.toml --release --example bench --locked`
  then run `python3 -B rust/bench.py`. The example uses cpu-time for
  process CPU accounting only. No timing APIs enter the policy.

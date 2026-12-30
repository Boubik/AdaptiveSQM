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

### Reproduction on Linux

Run `rust/verify.sh` from the repository root with Python 3.12 and stable Rust
including rustfmt and Clippy. It runs the checks above, builds the executable
and example with the committed lockfile, performs the long differential
comparison and measures warm decision costs. See the [results and scope](rust-alpha-results.md)
for individual commands and the Beta recommendation.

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


The offline executable reads one line at a time. Only the harness prefixes a
new session with `!`. An ordinary frame cannot reset the library. One output
line describes the current state after each input. A rejection sets the first
field (closed) to true. A bad reset produces null. The comparator retains a
failing synthetic session prefix in a temporary file. Replay that file on
stdin of `rust/controller/target/release/adaptive-sqm`.

## Handoff

- Tested code on `feature/2.0-rust-alpha` at `9fb9af7`. The reference stays
  at rc13. A1–A5 results are recorded in [the report](rust-alpha-results.md).
- `python3 -B rust/replay.py` reproduces the pinned compact fixture digest.
  `python3 -B rust/check.py --long` checks both policy and worker results
  after building the release executable. No unexplained differences observed.
- Stop at offline evaluation. A separate Beta decision is required before
  FreeBSD adapter or broker integration. Native recovery and soak remain open.

## Read-only comparison before Beta

Run the Alpha checks on a separate Linux development host with Cargo,
rustfmt, Clippy and Python 3.12. Leave the appliance checkout at its trial
revision. The verification script checks the OS and Cargo before building.
The [Alpha CI run list](https://github.com/Boubik/AdaptiveSQM/actions/workflows/rust-alpha.yml)
is available without running the script locally.

For the synthetic observation test alone, run from the repository root.

```sh
cargo build --manifest-path rust/controller/Cargo.toml --release --locked
python3 -B rust/shadow.py
```

The [observer](../rust/shadow.py) compares the raw Rust policy decision and
reason with rc13 `advance_shadow` at each step. Seven synthetic scenarios
run across four profiles, with and without explicit resets at samples 4 and 8.
The initial run matched on 664 observations across 56 traces. It discarded
109 proposals. The driver sends only resets and samples. It starts a fresh
Rust session after discarding a proposal, checks that committed rates stay
fixed, and fails if a probe or reduction feedback appears. Python fails
immediately on any call to `applied`. Worker envelopes and matching ACKs
remain covered separately by the Alpha differential test.

### Proposed Beta sequence

1. Review the dependency lockfile and worker input boundary independently.
   Specify how sanitized measurements carry a monotonic timestamp, sequence,
   quality flags and a session identifier. Exclude credentials and raw logs.
2. In an isolated development environment, feed both observers identical
   measurements. Discard output and reset on any rate or session change.
   Record the first mismatch and stop the comparison on stale or malformed
   evidence. Require zero unexplained differences before proceeding.
3. Review FreeBSD isolation separately. A live adapter needs a distinct
   approval and a disposable VM. Verify that observation cannot call the
   broker, open devices for writing, or delay the reference controller.
   Keep journal recovery, interrupted writes and rollback under separate
   native acceptance tests.

This experiment uses fixed synthetic rates and no live measurement source.
It does not test Capsicum, production IPC, or appliance performance.

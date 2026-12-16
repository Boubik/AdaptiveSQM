# 1.17.0-rc4 native integration work plan

Development only. The installed RC3 soak stays pinned to
a4647010dc6fc80f21437868ed3c37fe8788d773 (1.17.0-rc3).
Do not upgrade it from this branch or treat the inherited release marker
as a new release. No active backend or new privileges are authorized.

## Target evidence and current priorities

RC3 stopped acceptance passed 76 core and 17 experimental stages with
unchanged appliance integrity. The active RC3 health report was ready
with all three probes, calibrated baseline and independently confirmed
rates. External stop sender remains unknown. Do not mask it with
unconditional restart. DTrace is an operator-only optional trace; the
kill syscall covers attempts, not all kernel signals.

Native counters, route, Dummynet and echo are promising. Short profiles
had different load, so their CPU differences are not matched-load proof.
Passive BPF fresh coverage varied between 0 and 22.5 percent in the
reported short windows; no passive-only write authority.

## First RC4 experiment: strict combined native measurement

The stopped development suite now includes guarded_native_strict
(--native-strict-poll), in addition to the existing five profiles.
It owns the existing native counter and native echo sources under the
same stopped-service lease and generation guard. Every native counter
read is independently bracketed by CLI (parity interval 1), including
prime, light samples, discarded tentative reads and final parity. The
report refuses any missing endpoint coverage, unequal parity/read count
or ping subprocess. This intentionally prioritizes evidence over speed.
It is not the optimized native telemetry profile and it never opens a
writable shaper journal. Compare its CPU, wall time and CLI counts
against guarded_cli, guarded_echo and guarded_native at comparable load.

The core acceptance plan now includes test_isolated_stop.py directly
instead of relying on a separate operator command.

## Integration gates

- [x] Add strict combined stopped profile and report validation.
- [x] Add regression coverage for strict source selection and projection.
- [x] Strict-profile baseline 6396d90 passed offline CI.
- [ ] Verify offline CI of the latest RC4 development commit.
- [ ] Run stopped native strict profile during a future maintenance window,
      after the RC3 soak; keep RC3 untouched meanwhile.
- [ ] Measure native/CLI agreement during idle, download, upload and mixed
      load, including counter reset and interface renewal.
- [ ] Establish both-endpoint provenance before allowing native-only
      telemetry to contribute to write-capable intervals. A verified
      current endpoint alone does not establish a verified interval.
- [ ] Verify finite writable combined integration on a disposable VM,
      including recovery, source faults, shutdown and descriptor ownership.
- [ ] Review continuous ownership, rotation, WAN/config changes, heartbeat
      deadlines and one bounded fallback only after verified clean recovery.
- [ ] Review installed raw-socket privileges and source manifest, security
      tests and any new activation configuration separately.
- [ ] Measure actual continuous CPU/commands with equivalent load before
      changing defaults. Keep active ICMP reference and passive advisory
      until fresh coverage and error bounds justify further work.
- [ ] Freeze RC4 version and build only after review. No automatic activation.

Do not run stopped-only experiments while RC3 is regulating. A passing
offline test or a fast native microbenchmark does not authorize an
active native backend.


## Finite source ownership and vendor generation

All explicit native counter/probe trials now require the vendor reload
generation lease, including counter-only trials with fallback disabled.
Preparation and journal creation share the startup lease; the existing
bounded session takes that exact generation for prime, each dispatch
and clean restoration. A changed generation is a refusal, not a
permission to continue or retry. Combined-source mock integration
covers invalid probe quorum before journal creation, runtime probe and
counter failures, generation refusal before acquisition, reverse-order
source retirement and no CLI ping pool. These checks do not replace a
disposable-VM test with actual native writes and recovery.

Stopped acceptance also reports the last completed and next planned
check when it detects state drift between checks. These are fixed plan
labels, not evidence that the earlier check caused the configuration
change. The strict integrity gate is unchanged.


## Trusted endpoint provenance and support diagnostics

The optional Collector policy require_verified_intervals tracks the
bracket provenance of each accepted endpoint, independently of the
laboratory coverage report. An unverified prime is refused. A native-only
light sample can remain telemetry, but it cannot be promoted into full
regulation evidence by verifying only the next endpoint. Such a full
interval is refused before probe acquisition or worker dispatch, and
calibration is discarded. No automatic resync, fallback or write
authorization is introduced. This is intentionally conservative and not
yet a usable optimized continuous policy: a later design needs explicit
settled re-prime behavior before native-only light sampling can be used
in the active runtime.

The strict stopped combined profile and internal finite combined broker
trial enable this policy. The latter requires a verified prepared
counter endpoint before opening any journal and keeps the existing
no-fallback and finite/non-rotating restrictions. The CLI-only runtime
does not enable the new policy. Tests exercise unverified prime,
idle-to-busy promotion, retired callbacks, and combined source setup and
runtime failures. Actual finite writable VM acceptance remains open.

Support reports now normalize CPU milliseconds by successful samples
and interval command wall milliseconds by successful samples; these
are based on existing counters, not extra probes. Overlapping command
wait times are not CPU attribution or matched-load evidence. A failed
durable stop record write is explicitly projected in diagnostics and
compact reports, without exposing raw exceptions. Mocked stop tests
verify that receipt persistence failure does not alter a clean or
faulted terminal verdict. No automatic service restart is introduced.

Offline CI passed for 154a58a (endpoint policy and strict stopped
profile); later changes require their own exact-commit CI.


## Explicit settled provenance recovery experiment

The source-only rotating lifecycle now supports an opt-in
recover_counter_provenance policy. It is not enabled by the installed
runtime or the bounded combined trial. A missing provenance value,
unverified current endpoint, counter regression or invalid clock is not
eligible. Only a known unbracketed preceding endpoint followed by a
valid, independently bracketed current endpoint can generate the
specific pre-dispatch boundary. The invalid interval is not published,
counted, dispatched or used for gain evidence.

The recovery shares the existing limit of three resynchronizations in
five minutes and prohibits consecutive retries without a successful
sample. It proves the exact settled receipt, live pair and worker
liveness, requires fresh quorum and nonregressing counters, verifies the
receipt again, closes the old worker and starts a fresh one under the
same vendor generation. Re-prime uses the fresh counters as a minimum;
calibration is discarded and existing conservative write holds remain.
A pending gain, unresolved journal, missing quorum or changed epoch
remains terminal. No service restart or counter-source fallback is
authorized by this feature.

The strict stopped benchmark also projects CPU milliseconds per sample,
commands per sample/second and bounded collection latency (median/max).
These are descriptive costs, not proof of speedup at matched load.
Fault reporting now distinguishes provenance refusal from an
unclassified runtime fault.

Offline CI passed for 08bbf0d and the initial recovery tests at
2cac5a8. The subsequent hardening and reporting changes require their
own exact-commit CI. Actual rotating native source lifetime, active
selector and disposable-VM acceptance are still open.


## Native scope profile: removing redundant route and interface commands

The new stopped-only guarded_native_scope (--native-scope-poll) profile
uses strict counter parity and native echo as before, but replaces
supplementary profile-boundary route/ifconfig subprocesses and the
echo round's address checks with fresh pinned native observations.
The underlying collector's independent CLI route identity, shaper
snapshots and source checks remain unchanged. No cached native result
or native scope token is accepted as write authorization.

Route and address libraries share the existing private, digest-checked
build boundary; only fixed kinds are accepted. The initial native
scope is compared to CLI before and after the batch, pinned to one
unambiguous IPv4 address and interface index, and checked against all
three configured routes. Every native batch brackets route lookups with
fresh address observations. Echo address checks are fresh, not cached.
The final stopped comparison repeats CLI parity and the original CLI
route identity under the same vendor generation. Any mismatch retires
the observer; no fallback or active service selector is added.

The new profile is included in development acceptance. Reports count
native scope batches, independent parity checks and echo address checks;
only fixed failure categories are exported. Unit tests cover wrong
interface/index, address or gateway drift, mid-read change, CLI parity,
invalid build kinds and retired sources. Synthetic measurement tests
compare supplemental CLI call counts; the actual CPU and total
subprocess savings on FreeBSD remain unmeasured.

This work does not replace the production route fingerprint, native
IPFW write checks, or continuous native-source ownership. Keep RC3
pinned and run the new stopped-only acceptance in a later maintenance
window. Offline CI passed for 0bbead9 and the initial scope integration
at e8f271d; the subsequent tests and diagnostics require exact-head CI.


## Selected Dummynet observation and bounded scratch space

The new stopped-only selected_shaper stage
(scripts/native_selected_shaper.py --samples 5) reads selected native
rates, queue topology and FQ-CoDel parameters without a native rule
inventory. It retains the full verified CLI snapshot and persistent
binding check at the initial and final anchors, the stopped-service
lease, vendor generation and route guards. Each native observation
brackets FQ parameters with two fresh selected shaper reads and pins
the exact rate and parameter tuple, including differences hidden by
CLI display rounding. The read sequence is not an atomic kernel
snapshot and cannot prove that a transient change did not occur.

The five inner observations execute no CLI IPFW commands. Start/end
snapshots and other stopped-state checks still use CLI; the native
observations omit rule semantics, so their times are not equivalent to
full snapshot times. Each native batch has four sequential inventory
dumps and two FQ parameter queries. The additional bracketing is
deliberate; this is a correctness experiment rather than a proven
runtime optimization. Report validation requires exactly two CLI
anchors, samples+2 native reads, zero inner IPFW calls and bounded
timings. No raw rule/address data is exported.

The native topology decoder now reuses a single 1 MiB scratch buffer
instead of simultaneously allocating two 1 MiB buffers. The first
inventory is decoded into local fields before the second overwrites
the buffer. No outputs are published unless both reads validate.
The synthetic C fixtures use the same staged path, including
truncation, invalid second dump and absent/oversized acquisition.
Actual resident memory and performance on FreeBSD remain unmeasured.

Topology and FQ libraries use the protected, digest-checked build
boundary. Native parity also rejects invalid schema values, truncated
CLI rate pairs, duplicate IDs and nonfinite/invalid rate inputs.
The selected benchmark and compiled topology fixture are in
development acceptance. Syntax/security CI explicitly includes the
new native shaper/scope/build modules.

Offline CI passed for 00377ce (previous native scope block) and
3bd2294 (initial selected-shaper benchmark and projection). Latest
shared decoder and strict-input changes require exact-head CI.
No production snapshot replacement, extra installed permissions,
native rule inventory expansion or changes to RC3 are authorized.


## Bounded native ownership across worker rotations

A new internal native_rotation_trial option in supervised_runtime.run
permits both explicitly supplied native counter and echo factories in a
finite rotating session of 21–120 samples. It requires rotate_workers,
strict endpoint provenance, both callable factories and no counter
fallback. It fixes the worker budget at 32 and rotation threshold at
20; the existing settled receipt rules still decide whether rotation
is safe. No installed entry, GUI, serialized Config or CLI selector
enables it. Continuous native injection remains refused.

Native preparation stays under the vendor generation before journaling;
the same owned pair survives planned worker replacement. The finite
trial keeps strict full observations and has no automatic worker fault,
WAN or config reconciliation policy. The existing final restoration
and failure journal semantics are unchanged. Tests cover invalid
activation, setup/runtime faults, generation refusal, absence of the
CLI ping pool and reverse-order source retirement. A separate virtual
test runs the real rotating lifecycle for 45 samples with strict
synthetic endpoints, including failure after rotation. Actual
FreeBSD native writes and production continuous lifetime remain open.

## Hybrid probe deadline margin

The offline planner and synthetic workload/fault-matrix CLI now accept
an optional deadline_margin (0–2.5 seconds, default 0). If waiting one
assumed scheduling interval would exceed the research cadence age,
request an active round now. Strict, transition, pending-write, lost
quorum and passive uncertainty guards remain authoritative. A bounded
1.2-second synthetic trace checks the tradeoff between extra probes
and exceeding the 5-second research interval. This is not a real-time
deadline guarantee: arbitrary scheduler stalls and short faults can
still evade a skipped observation. No cached replies, passive write
evidence, live scheduler or changed default are introduced.

## Learned rate refresh diagnostics

Renewing a stored exact-rate hint now requires an explicit full
observation flag rather than treating an absent flag as full.
The sustained clean directional load, baseline, quality, latency,
rate and refresh interval checks otherwise remain unchanged. The
existing advisory refresh returns a fixed refreshed/sustained_clean_load
decision including prior and current identical rates and persistence
writability. A write failure may leave in-memory advice refreshed but
does not claim durable persistence or interrupt regulation. The report
accepts this event only with identical prior/hint/verified rates.

Offline CI passed for the preceding corrected Dummynet head f7cca5b,
the bounded rotation wiring tests 7acda00 and the virtual rotation
test 871342b. Latest cadence and learned diagnostics need exact-head CI.
RC3 remains pinned; no deployment or changes to its running process.


## Target-side native ownership fixture and portable controller reference

The new full-development-only native_owned_rotation check opens the
existing strict native counter and echo factories under the stopped
service lease and a single pinned vendor generation. It retains them
across a 45-sample, three-worker Capsicum fixture with two planned
rotations. Five native observations are required: initial anchor,
one while each worker is alive, and final anchor. Each verifies counter
parity and current ICMP quorum, and worker liveness is checked around
the three worker observations. Only the IPC descriptor is passed by
the existing worker launcher; a regression test asserts its exact
launch allowlist, account and environment. Source cleanup must succeed
before reporting success.

The live counter/RTT observations are deliberately separate from the
synthetic controller inputs. The fixture uses disposable virtual
rates/journal, no real IPFW writes and no real journal mutation. It is
not the bounded writable broker trial and cannot validate the latter's
actual FreeBSD write/restore behavior. No entrypoint enables that
trial on a production appliance. The full stopped development suite
runs the ownership fixture as a bounded check (90-second child timeout),
while the candidate suite runs its offline regression tests but omits
the live native ownership experiment. Compact reports validate the
exact sample/worker/rotation/read/parity counts and explicit false
activation flags. A target failure is a refusal, not a bypass.

The portable controller_reference_vectors.py exporter describes 11
deterministic synthetic traces in schema 1 with controller source SHA256,
integer kbit/s rates/traffic, millisecond time and microsecond excess
RTT, configuration, per-step proposal, reason and next virtual pair.
It covers idle, congestion, mixed ambiguity, gain trial, quality loss,
missing RTT, slow/gigabit rates, jitter/gaps and threshold boundaries.
No live or private telemetry is included. This is a pure-controller
contract; trusted broker confirmations, IPC, journal and lifecycle
require their own differential fixtures before a future Rust port.
Use a pinned 1.x source and freeze its exported vectors before comparing
another implementation; a regenerated corpus alone is not independent
evidence of parity.

The root ROADMAP.md now records the planned 2.0 Rust migration,
entry/exit gates, security architecture and packaging. No Rust runtime
or migration has been started. The release marker still belongs to
RC3 and this branch is development-only.

Offline CI passed for 4bd9f3e (previous block), 5a43ec0 (ownership
acceptance wiring) and f120e11 (portable reference vectors).
The later cleanup/descriptor tests and exact-head CI must also pass.
Next target gates: run the full stopped suite after the RC3 soak;
evaluate all native source coverage and timing; validate finite
writable combined integration on a disposable VM before enabling
continuous native writes; review source retirement, generation
reconciliation and memory residency before changing runtime defaults.


## Acceptance integrity, comparable-load screening and stop diagnostics

Offline CI passed for 0792e18 (previous ownership/reference block),
409623f (strict stage order and child launch) and c6ea95a (initial
workload comparison). The full stopped development acceptance now
rejects duplicate, unknown, reordered or malformed experimental stage
records, including an unexpected final-state refusal after every planned
stage succeeded. Invalid stage sequences are reported explicitly and
compact reports do not assume every stage record is a valid dictionary.
Fixture Python children use -E -s -B, a fixed environment, closed
unpassed descriptors and no inherited stdin. This is launch hygiene,
not a replacement for the existing Capsicum/security acceptance.

The offline scripts/native_profile_compare.py tool reads a saved
successful stopped development report (full or compact, bounded to
256 KiB) and independently revalidates the profile counters. It
compares each native profile against guarded_cli only if directional
mean and peak traffic differ by no more than max(0.5 Mbit/s, 10% of
the larger value), full/idle/low-demand counts differ by no more than
two samples each, and elapsed durations differ by no more than 10%
of the longer duration. These are conservative engineering screening
defaults, not a statistical equivalence test or controlled traffic
generator. Differences suppress percentage savings; absolute validated
costs remain available. No matched-load claim or production
authorization is emitted, even for similar summaries. A failed
acceptance, changed integrity or running-service report is refused.
Example, on an offline trusted checkout with the saved sanitized
report:

    python3 -E -s -B scripts/native_profile_compare.py acceptance.json

The support report now classifies a valid durable stop receipt as
same_reported_session, different_reported_session or unknown using
the on-disk status and receipt identifiers. No session token or PID
is exported. This is not a liveness check, proof of sender, or evidence
that the current session stopped cleanly.

These changes do not activate any native write backend, extend worker
privileges or modify RC3. The next decision requires a real stopped
FreeBSD acceptance and disposable-VM write/recovery test. Exact-head
CI for the later changes remains a required gate.


## Controller qualification and capacity-change regressions

The controller now maintains a bounded count of consecutive qualified
pre-increase observations. Five observations spanning at least three
seconds must have a ready baseline, adequate probe quality, present
filtered RTT and raw/filtered RTT below the high threshold. Missing
observations, calibration/quality loss, clock discontinuities and applied
rate changes invalidate this evidence. Congestion history remains
separate in purpose: corroborated raw RTT spikes may still trigger a
reduction before baseline readiness. No broker authorization threshold,
rate bound, write cooldown, rollback rule or privilege is relaxed.

The local pre-probe throughput median now excludes opposite-direction
load, matching the independently measured broker baseline. Reduction
feedback discards its delay observations on missing/poor-quality
measurements or a discontinuity; the original six-second evaluation
deadline is not extended. An inconclusive response must not be reported
as a confirmed improvement from old samples.

These choices deliberately favor evidence quality over fast increases
after a WAN/quality interruption. The current isolated broker already
requires a clean pre-increase window, so the change aligns the local
controller with that policy rather than making it more permissive.
Actual acquisition speed and false-positive rates must be measured on
FreeBSD. Existing test fixtures that assumed an immediate increase after
quality recovery have been revised to assert five fresh observations.
Startup outage and outage during an actual applied probe are tested
separately. No rate change without quorum remains mandatory.

The portable reference corpus now contains 18 scenarios, adding quality
and calibration recovery, filtered RTT spikes, short sample intervals,
disappearing demand, falling physical capacity and isolated RTT spikes.
These are deterministic prescribed inputs, not a physical WAN model.
Controller state digests include the qualification count. The previous
0b67e34 offline CI passed; intermediate controller CI identified two
fixture expectations requiring updates. Final exact-head CI remains
the gate. No change to the installed RC3 or Rust roadmap is implied.


## Exact step pacing and capacity acquisition accounting

The pure controller now clamps all proposed increases to the existing
integer broker envelope (at most 3 percent and 5000 kbit/s, with the
existing minimum 1 kbit/s), and all proposed reductions to at most
15 percent with the same minimum unit. Observable-rate quantization
still rounds inward at the Gbit/s boundary. The worker channel and
independent broker keep their own checks. This removes a known local
rounding discrepancy (155000 -> 159700 rather than 159650 kbit/s),
without broadening write authority.

A 3-percent increase factor now requires both raw and filtered RTT
to be at or below the low threshold across the five qualified rows.
A modest filtered latency excursion causes the existing 1-percent
factor and prevents the larger warm-start step, even if the latest
RTT has recovered. The existing per-direction ceilings, scale, hints,
cooldowns and confirmation policy otherwise stay unchanged. This may
slow learning in borderline conditions; no throughput improvement is
claimed without matched-load measurements.

The virtual capacity-transition fixture now reports per-phase loaded
sample counts, time above the simulated physical capacity (sample
counts at 1 Hz), high-delay exposure, rate writes, verified gains,
rollbacks, mean delivered rate, and the first settled observation
within 90–102 percent of the lesser of simulated capacity and cap.
An unconfirmed increase cannot count as settled acquisition. First
arrival is not proof of sustained convergence. The synthetic latency
and throughput model is deliberately simple, not a physical WAN
benchmark. Restoration writes are excluded from phase churn metrics.

The portable reference corpus adds exact integer and filtered-caution
scenarios (20 total), tests every increase/decrease envelope, and the
target acceptance includes the pacing and probe-quality suites.
Offline CI passed for 968b038 and 31f4dbe. Later metric and reference
changes require exact-head CI. The current five-latest-samples rule
intentionally refuses an increase when those samples span less than
three seconds; a future higher-frequency control design needs
explicit time-spaced evidence on both controller and broker, not a
weaker qualification guard. No installed backend or RC3 changes.


## Time-spaced qualification for faster observations

The controller and the independent broker now select five chronological
anchors, each separated by at least 0.75 seconds, from a bounded history
of at most 32 qualified observations. The newest observation is always
an anchor; select earlier anchors backwards. The full span must remain
within the existing 5.5-second evidence horizon, and the broker retains
its independent freshness, exact-rate epoch and lease verification.
All intervening observations must be qualified; demand must be present
in at least four of five anchors AND at least 80% of observations in
the selected span. The throughput baseline uses the demanded anchors.
The controller's cautious RTT factor uses the entire span. A bad
intervening observation cannot be discarded by anchor selection.

This preserves the normal one-second schedule and permits synthetic
2 Hz and 4 Hz observation traces to qualify after actual elapsed time,
rather than permanently blocking on the last five dense samples.
At 4 Hz, the first clean anchor window is complete at sample 13
(3 seconds after the first observation). The trusted post-increase
confirmation keeps its original elapsed-time and quality requirements;
new synthetic tests exercise those requirements at 4 Hz.

The passive capacity telemetry uses the same local spacing principle,
bounded to 32 pending rows and 5.5 seconds, and clears partial windows
on quality, rate or timing discontinuity. It remains advisory only.
The broker's selection implementation is independent of the controller
helper. No write limits, freshness guards, recovery policy or
privileges were relaxed.

The existing trusted counter collector still refuses intervals below
0.5 seconds. The high-frequency tests are synthetic controller and
broker evidence tests, NOT approval for 4 Hz live regulation. No
runtime scheduler, collector timing bounds or installed backend has
changed. The 32-observation cap and greedy selection intentionally
fail conservatively if evidence arrives too quickly or irregularly.

Offline CI passed for 5cdec0a (previous block) and 5d42ef2 (controller
and independent broker time-spacing with updated regression tests).
Intermediate commits retained obsolete fast-sampling expectations
and failed those two tests; later commits updated the expectations
and added explicit negative interstitial tests. Final exact-head CI
is still required, as is stopped FreeBSD acceptance. RC3 is unchanged.


## Experimental demand-episode retry and learned advice expiry

The pure controller has a default-off adaptive_retry experiment. No
installed entry, GUI or persistent setting selects it. Only an applied
rollback of a no-confirmed-gain probe with a local deadline longer
than 300 seconds can arm a retry episode. The exact rolled-back pair
and deadline are recorded. The episode requires a continuous clean
60-second idle period (both directions below 5% of current rates),
followed by at least 30 seconds of clean isolated directional demand.
The earliest release remains 300 seconds after rollback. Each episode
can release only its own local deadline once; the exponential retry
delay and increase scale are unchanged. Continuous demand alone never
shortens the deadline. Rate changes, reset, quorum loss, time gaps,
missing/poor-quality RTT and elevated latency invalidate the episode;
other traffic interrupts the idle/demand streak.

The existing channel passes its inherited hold to the controller and
reapplies that hold before every proposal. Early release cannot bypass
it, the independent increase eligibility gate, rate bounds, native
proof or the rollback journal. The experiment is not persisted across
worker rotation or restart. A virtual broker/shaper fixture compares
the same two failed probes, idle period and subsequent synthetic
capacity upgrade with the option disabled/enabled. Tests require an
earlier independently confirmed gain with no additional writes, and
at least 300 seconds after rollback. This is not a WAN speed benchmark.
The input traffic episode does not establish a physical capacity gain.

LearnedRates.refresh now requires a currently valid entry under its
exact or changed-epoch age limit before accumulating or renewing
sustained clean evidence. An expired record cannot be revived by that
refresh path. Refresh qualification compares monotonic and wall-clock
progression, resetting the window on substantial discrepancy or a
backward wall clock. It does not claim that all historical timestamps
can be made trustworthy across system-clock changes or reboot.
No new persisted schema or direct rate restoration is introduced.

The stopped development acceptance includes adaptive retry and
time-spaced sustained-capacity tests. Offline CI passed for 55400e8
(previous qualification block), 8a3e7b7 (retry logic and first virtual
broker comparison) and 399fb31 (learned refresh hardening). Latest
expiry/clock and inherited-hold tests still require exact-head CI.
Production timing, privileges, active backend and RC3 remain unchanged.


## Overview simplification and diagnostic evidence

The main overview charts now default to average traffic (last measured
traffic for old records), verified limit, and filtered excess RTT.
An explicit local Show peak values preference enables the optional
traffic peaks and raw RTT peak. It updates legends and point inspection
together, redraws the existing data without a request and persists only
a browser preference. No sampling/history retention or regulation
setting is changed.

Automatic overview polling pauses while the document is hidden and
refreshes on return only when automatic mode is enabled. Requests
already in flight are not aborted; replies for obsolete history ranges
or a disposed page cannot replace the displayed data. Selecting a
different archive range clears its previous cache immediately, including
the advanced disclosure. The existing no-overlap request policy remains.
This reduces avoidable configd/UI work, not the broker measurement rate.

Runtime diagnostics expose measured CPU ms/sample, external command
invocations/sample and samples/minute, computed from cumulative session
counters, with null for missing or invalid values. CPU is the measured
process plus reaped children, not whole-firewall CPU. Malformed or
non-finite history timestamps fail closed rather than corrupting the
graph; live and historical availability remain independent. Missing
WAN interface is a fixed public readiness reason.

Important log filters keep explicit supervisor stop requests and
terminal outcomes visible; a terminal fault and a failure to persist
the stop receipt also appear under faults. No sender inference or
private session identifier is exposed.

The previous retry head 43296da failed CI because a newly added
missing-quorum test still supplied usable RTT and ready/quality flags.
The test now supplies the correct missing-quorum frame. The strict IPC
validation was unchanged. Corrected head fc76acb passed offline CI.
The initial new overview and browser harness passed CI at 0d2fd6d
and 1c74c33. Later cache, terminal-filter and readiness changes need
exact-head CI. Native browser rendering on OPNsense is still pending.

## RC4 freeze and target validation order

Do not accumulate feature changes indefinitely before collecting target
evidence. The next controlled test should be against one pinned,
reviewed clean source commit after exact-head offline CI is green.
Keep the installed RC3 soak separate until the operator explicitly
selects a maintenance window. No stop, restart, installation or
configuration mutation is performed by this development block.

1. Save a sanitized RC3 support report (exact installed commit, health,
   sample age, recovery state, stop receipt relation, interval CPU and
   command metrics); inspect any stop trace before restarting a failed
   session. Unknown signal origin remains unknown.
2. On a disposable OPNsense VM, or in a separately approved maintenance
   window with independent console and configuration backup, verify a
   clean stopped service and matching configured/live shaper pair. Do not
   delete a recovery journal to get a passing test.
3. From the reviewed clean RC4 source checkout run the existing
   full stopped suite with `--stopped-service --development-suite
   --fixture-user nobody --expect-source-commit SHA` (substitute the
   actual reviewed commit). The fixture account must meet the existing
   non-login identity requirements. Keep the full sanitized report
   outside the checkout, and check its exit status. Require core and
   experimental success and unchanged integrity. Use the candidate-only
   suite separately to distinguish optional research refusals; it
   never substitutes for the full native evidence.
4. Review the saved successful report with native_profile_compare.py;
   similar traffic summaries are not proof of controlled load. Evaluate
   source coverage, parity, cleanup and native observation timings.
5. The first writable combined-native experiment still requires a
   separate reviewed disposable-VM entry and write/recovery plan.
   Do not treat the read-only ownership fixture as validation of real
   native writes, or activate optional retry/hybrid backends implicitly.
6. Verify overview peak preferences, history range changes, hidden-tab
   polling, diagnostic counters and terminal log filters in actual
   OPNsense light/dark themes. Only after critical findings are closed
   freeze release version/changelog, run exact-candidate CI/packaging,
   and plan the installed RC4 soak. Rust 2.0 remains a separate roadmap
   decision.

This is a test order and release gate, not evidence that any of these
target stages has passed.


## Defense in depth before dispatch and interval validity

The trusted controller client now refuses out-of-envelope upward or
downward proposals and non-observable rate increments before forwarding
them to the transaction path. An increase also needs the supplied
directional eligibility flag and idle trusted gain state; a rollback
cannot be proposed against an explicitly idle gain state. Legacy
source-only frames without optional hints remain compatible. The
existing 512-byte frame cap is explicitly supplied by the client; it
was already the default in broker_ipc. These are additional checks,
not a new source of authorization. The cycle, independent broker,
gain guard, journal, native writer and ACK verification remain intact.
Tests exercise the early refusal and separately bypass only that early
check inside a virtual fixture to preserve independent coverage of
the original broker envelope and cycle rotation cooldown.

The transaction coordinator and native backend recheck pending intent,
policy closure and evidence age after their respective final liveness
callbacks. Expiry or revocation at that boundary refuses dispatch,
retaining the prepared recovery record. Tests inject elapsed time,
policy closure and pending-intent loss; no virtual writer call is
allowed. This does not make the last kernel write atomic with all
external root operations or eliminate native TOCTOU risk. Actual
FreeBSD write/readback and recovery acceptance remain mandatory.

The read-only interval report now compares elapsed monotonic counter
time against the wall-clock distance between published samples.
Disagreement above three seconds refuses the comparison (engineering
tolerance, not a clock calibration guarantee). Both endpoint count
sets must be exact integer counters with gains <= writes <= samples.
Successful reports include both durations and signed discrepancy.
No added WAN measurements or native write are performed. The note
continues to distinguish session cost deltas from matched-load proof.

Offline CI passed for f9b5fdd (previous GUI block) and b0f14f8
(client and downstream layered protection). Intermediate CI failures
were due to earlier refusal of deliberately forged proposals; the
downstream fixture checks were preserved rather than removed.
Final interval/dispatch fault-injection changes still need exact-head
CI. Runtime backend selection, installed privileges, RC3, cadence,
retry defaults and the version marker are unchanged.


## Broker memory high-water and bounded lifecycle evidence

The broker publisher now optionally obtains its own process lifetime
RSS high-water (KiB on FreeBSD/Linux) from resource.getrusage(RUSAGE_SELF).
It is a local kernel statistic, never supplied by a controller worker;
other platforms or unavailable/invalid results omit it. No subprocess,
extra probe, history series or new privilege is introduced. The field
broker_peak_rss_kib is bounded and optional in the selected isolated
metrics envelope; the overview shows it in MiB under runtime diagnostics,
and full/brief support reports retain it. Older samples remain readable.
An interval report with two valid same-session high-water readings
reports their absolute endpoints and nonnegative change, refusing a
regression. Missing readings yield null. A high-water increase is not
a current RSS increase or proof of a leak. This excludes the supervisor,
worker processes, subprocesses and shared-memory accounting across
processes. It is not a new memory enforcement policy.

The publication path rejects impossible cumulative gain confirmations
before advancing counters and bounds numeric input before finite-float
conversion. A 10000-observation regression verifies that the probe
publication window retains at most 120 rounds and 357 adjacent
differences, with consistent missing-reply accounting. The worker
launcher tests simulate 100 sequential sessions with cleanup before
the next launch, plus malformed, timed-out and disconnected readiness
handshakes. They assert IPC/socket cleanup, termination and reaping;
they are mocked lifecycle regressions, not measurements of actual
FreeBSD RSS, descriptor residency or Capsicum process behavior.
The existing worker budgets, kill/reap semantics, and resource limits
remain unchanged.

At the next target soak, sample the same broker lifetime high-water
alongside actual per-process RSS (broker, supervisor, and current
controller separately) across planned worker rotations. Record
baseline after calibration and after comparable activity; a stable
high-water alone cannot rule out a leak. Avoid drawing conclusions
from one process's peak or from sum of RSS values alone (shared pages
can be counted repeatedly). Continue to require actual target-side
native ownership and write/recovery validation before backend selection.

Offline CI passed for 4b42b85 (previous safety block), 4bc697a
(optional metric reader) and d27ebcc (initial memory UI). The newest
publisher integration, bounded-window and lifecycle tests require
exact-head CI. RC3, cadence, experimental feature defaults, installed
privileges and release marker are unchanged.


## Native source retirement and hybrid requalification

Retired native ICMP sources release their round and transport references.
The connected transport itself is invalidated and drops its socket
references before the existing ExitStack closes the owned descriptors.
Retained transport objects refuse sends and receives. Native counter
retirement (including failure) clears the reader, CLI and clock
callbacks; route/address and selected shaper observers also release
their reader references, and a retired direct address query refuses.
The trusted measurement pair detaches its collector, and the collector
discards calibration and releases reader/callback references. These
changes break ownership cycles and prevent accidental use after
retirement. Repeated retirement is harmless.

The explicit finite counter factory is single-use, including failed
setup. It cannot repeatedly compile/load distinct shared objects
within one experiment; planned worker rotation retains the original
source. This is not a global process loader quota. Dropping Python
references or deleting the build directory does not prove that the
dynamic loader has unmapped a CDLL. No private dlclose call is added:
continuous native operation should reuse pinned libraries or reclaim
them at a verified process exit rather than risk stale FFI pointers.

The offline cautious hybrid planner no longer counts strict,
transition or post-gap rounds toward the two clean rounds required
before skipping a probe. The paired-change research budget now
rejects a 61st successful pair before mutating counters or timestamps.
These are conservative research-policy corrections, not live passive
measurement integration. Existing active probe/quorum and write
authority requirements are unchanged.

Offline CI passed for 2384d4d (previous memory/lifecycle block) and
32ec599 (native echo/counter retirement and hybrid regressions).
Later single-use and reference cleanup tests require exact-head CI.
Actual FreeBSD descriptor and loader residency, sustained memory
usage, hybrid coverage and native write/recovery remain target gates.
No changes to installed RC3, permissions, native runtime selection
or release version.


## Sequential native counter epochs over one library

The previous collector-retirement head 7767ce2 failed four laboratory
replacement tests: the helper accessed old.reader after retirement
now cleared that reference. The helper captures the independently
pinned reader before retirement, then constructs a new collector.
No measurement callbacks, interval or calibration are transferred.
Corrected head 01cc742 passed offline CI.

A separate bounded CounterEpochOwner now supports sequential explicit
lab epochs over one pinned counter_library build context. It rejects
overlapping epochs and allows at most 16 attempted epochs (eight by
default). Each opens a fresh CounterReader/PinnedCounter with strict
CLI parity on every read. An independent caller guard brackets each
epoch and both CLI endpoints; the outer owner guard checks the
lifecycle/scope lease and retires the owner on failure. Failed setup
consumes budget. No old high-water, index, counters or RTT calibration
is reused by a new epoch. The independent caller still owns the
decision whether a new epoch is legitimate. Owner close retires any
active source; neither retired owner nor retired source is reusable.
There is no automatic fallback or production selector.

The new manual stopped-only FreeBSD check scripts/native_counter_epochs.py
uses one build context, three sequential epochs by default (2–8
allowed), and two strictly bracketed native counter reads per epoch.
It holds the stopped lifecycle lease and checks the same vendor
generation during each epoch, with fixed route and live shaper state.
Because this particular experiment is on an unchanged WAN, it also
requires counter continuity and unchanged interface index across the
otherwise independent epochs. Success is reported only after
retirement and final state validation. No raw counters, interface
identity, address or generation identifiers are exported.

After the RC3 soak, on the separately approved stopped lab checkout:

    python3 -E -s -B scripts/native_counter_epochs.py --epochs 3

Expected success: epochs=3, retired_epochs=3, native_reads=6,
cli_parity_checks=6, owner_build_contexts=1, production_authorization=false,
native_backend_active=false. This adds no ICMP probes, writes or
recovery journal mutations. The count denotes one owner build context,
not independently measured dynamic-loader mappings. No actual WAN
rebind or leak-freedom claim follows from it. The standalone driver
is included in syntax/security CI and its mock fault-injection tests
in stopped development acceptance. The live check is manual for now.

Offline CI passed for d360fda (bounded native owner and its tests).
Exact-head CI for the new standalone check and acceptance wiring is
still required. Continuous native integration must independently prove
fresh WAN/shaper identity and journal settlement across real rebinds.
No active backend, permissions, installed RC3 or version changes.


## Paired native measurement epochs

The previous sequential counter owner head d5c5334 completed offline
CI successfully. The new native_measurement_epoch.measurement_epoch
helper explicitly couples one fresh strict native counter epoch to
one newly pinned native ICMP source. It reuses only the owner's
counter library, never the counter baseline, local echo address,
socket set or echo challenge state. The independent caller still
supplies the lifecycle/vendor/route/shaper boundary, fresh local
address and CLI observation. No automatic live rebind or write
authorization is implemented.

A failure in either source, the owner guard or the independent
epoch guard invalidates the pair and retires the counter immediately.
Retained pair callbacks refuse further reads; the context exit closes
the owned ICMP descriptors and retires the counter before another
epoch is opened. Partial ICMP setup failure unwinds the counter
context too. There is no fallback to another source or automatic
retry. This is a synchronous, trusted laboratory helper, not a
thread-safe general-purpose API. The outer owner now also refuses
authorization revoked inside a guard callback even if that callback
returns normally.

The stopped native_counter_epochs.py driver additionally accepts
the explicit --with-echo flag. The default remains counter-only.
With three paired epochs, expect six bracketed native counter
reads, three active ICMP rounds (nine requests), one counter owner
build context and three retired pairs. Each round must have current
quorum; the same WAN identity, local address, configured targets,
vendor generation and live shaper state must remain unchanged.
Across these unchanged-WAN epochs the earliest CLI bracket endpoint
also cannot regress below the preceding trailing CLI high-water.
No raw identity or counter values are exported. Example for the
approved stopped FreeBSD test window:

    python3 -E -s -B scripts/native_counter_epochs.py --epochs 3 --with-echo

The target test remains manual and is not authorized to stop or
install a service. Offline mock tests include sequential local
address changes, source faults, partial setup, stale callback
refusal, missing quorum and scope drift. A simulated address change
does not establish real PPPoE rebind safety. Successful cleanup
does not establish absence of process or loader memory leaks.

Offline CI passed for ae37aee (initial paired ownership regressions).
Later driver, integration and callback revocation changes require
exact-head CI. The module is included in syntax/security CI and
its regression tests in stopped development acceptance. RC3 and
production backend selection, permissions and cadence are unchanged.


## Revocation-safe observations and paired target acceptance

The previous paired ownership head 36442f8 passed offline CI. A native
counter read now checks that the source remains open after each external
callback (clock, leading CLI, native read, trailing CLI and ending
clock), before publishing counters or parity. A callback that retires
the source cannot return a newly credible observation. Paired provenance
queries pass through the same independent guards as counter and echo
reads; revocation invalidates the pair. Echo round publication also
refuses retirement during the round or final scope check. The explicit
finite echo factory is single-use, including failed setup; paired epochs
construct a new factory with freshly pinned address and targets.

Full stopped development acceptance now directly runs the previously
manual native_counter_epochs.py --epochs 3 --with-echo stage (90-second
child timeout). It requires exactly three retired epochs, six counter
reads and parity checks, three active echo rounds, one owner build
context and explicit false activation/authorization flags. Candidate-only
acceptance does not run this live research stage. Compact reports retain
only the fixed validated counts. This replaces the earlier manual-only
placement; actual FreeBSD acceptance is still required.

Additional regression tests exercise retirement inside callback execution,
provenance revocation, exact paired acceptance evidence and single-use
echo setup. A local socketpair fixture opens real AF_UNIX descriptors
and checks that all acquired endpoints are closed over 20 normal and
partial-setup cycles. Raw socket bind/connect and FreeBSD platform
checks are simulated in this fixture; it does not exercise actual
ICMP traffic, dynamic loader residency or the live PPPoE rebind.

Offline CI passed for 5426d2f (revocation and provenance regressions)
and 14993a9 (paired acceptance integration). Latest echo lifecycle
and real local descriptor regressions require exact-head CI.
No production backend, rate authority, privileges, cadence, release
marker or RC3 changes. The next important milestone remains the
controlled stopped target acceptance and independent disposable-VM
write/recovery test, not automatic activation of these lab sources.


## Trial report refusals and paired rotation ownership

The previous exact head 8df1af0 completed offline CI successfully,
including the local socket descriptor test. During the RC3 soak,
the operator reported ready health at approximately 2h21m broker
uptime, the original supervisor and broker PIDs, and a newer worker.
Broker RSS was 66184 KiB, supervisor 29000 KiB and worker 22128 KiB.
These are single process snapshots, not a memory-leak verdict or
a session CPU benchmark. The missing original checkout and generic
report_refused response prevent a verified interval conclusion;
the exact report-source commit/version must be checked first.

RC4 interval reports now distinguish fixed reasons for rejected
state/metadata, source version, selected session, quorum, freshness,
counter accounting and clock disagreement. A typed refusal also
identifies start, end or delta where applicable. Unexpected errors
remain generic. Never print raw exception text, PID or session token.
The existing sample freshness, same-session and counter validation
requirements are unchanged. The source-version comparison is only
a compatibility hint, not a source commit attestation. Historical
sample reads now use the same bounded 64 KiB envelope limit as the
selected metrics reader. Full/brief reports include report_version
and report_version_matches.

The existing stopped native_owned_rotation fixture now opens a
single paired native measurement epoch over a single counter owner
across its three real fixture workers. Native observations remain
side evidence, never input to virtual regulation or permission for
live writes. After the five observations it closes the pair and
owner under the exact generation guard, requires retirement, and
then independently rechecks stopped state. The original virtual
45-sample/two-rotation contract and acceptance counts are unchanged.
Generic owned-source callbacks also recheck their lifetime after
return, refusing data returned by a callback that retired its pair.

Offline CI passed for e633feb (report classifications and redaction).
The rotation fixture and generic callback changes require exact-head
CI and actual stopped FreeBSD acceptance. No production selection,
permissions, scheduler or installed RC3 changes. Preserve the active
RC3 soak; recover an exact pinned report checkout without installation
or service restart. A successful report remains diagnostic evidence,
not authorization for a native backend.


## RC3 soak evidence and bounded active-probe savings experiment

The operator restored the exact detached RC3 report checkout
a4647010dc6fc80f21437868ed3c37fe8788d773. The lifetime report
confirmed that installed commit, ready health, 9167 samples over
9342.834 seconds, 14 independently confirmed gains, 28 writes,
two completed sample-budget rotations, and settled limits
189.3/33.5 Mbps from the initial 155/30 Mbps. Recovery reported
one authorized pair and no unconfirmed increase. No terminal
receipt or completed pause was present in the reported bounded
tail. This is a point-in-time operational check, not a proof of
future stability or leak freedom.

The same-session interval measured 59 samples over 59.747 seconds,
2.9375 CPU seconds (4.92% of one core), 264 command invocations,
including 177 ping and 59 netstat, with 96.61% telemetry-only
samples, no writes and mean traffic 0.407/0.099 Mbps. Command
counts are invocations, not attributed CPU costs; command wall
times include waits and can overlap. The quiet interval is not a
matched-load comparison. Keep RC3 running without installation
or artificial traffic for the ongoing soak.

The existing command wrapper now counts only three fixed failure
categories (timeout, nonzero_exit, os_error) for the five native
command names. Exception propagation and the existing timeout
behavior are unchanged. The broker takes counts, wall durations
and failure counts under the same lock, publishes optional validated
session deltas and excludes the new counters from historical
archives. Full/brief reports and interval comparisons retain the
fixed categories; missing data remains null. A failure completion
can belong to an invocation started before an interval endpoint.
No command arguments, exception text, process identifiers or stderr
are exported. These counters do not identify the sender of past
DTrace signals.

A new standalone scripts/native_idle_probe_trial.py executes actual
idle-only scheduling in a stopped, read-only research context. It
opens one pinned paired native epoch and keeps independently
bracketed counter reads on every cycle. After 15 idle rounds with
three valid replies and two new qualifying clean active rounds,
the existing cautious cadence planner may skip quiet cycles.
The experiment uses a fixed 20%-of-rate research floor, a conservative
20 ms clean threshold and a one-second deadline margin. It never
skips nonidle cycles, never substitutes passive TCP RTT, and requires
a final active round. Missing current quorum, counter regression,
invalid timing, parity loss or changed guard state refuses the
experiment. Skipped cycles produce no broker Evidence, RTT or
current health/quorum claim. It does not call the regulation worker.

In a separately approved stopped FreeBSD test window:

    python3 -E -s -B scripts/native_idle_probe_trial.py --cycles 60 --idle-seconds 3

The output distinguishes active rounds, skipped idle cycles, counter
reads, planned ICMP requests, observed active-start spacing,
collection timings, aggregate traffic and combined CPU. The always-
probe reference count is arithmetic, not a simultaneous reference
run. The strict route/shaper/CLI parity checks intentionally add
overhead. This is not a physical matched-load CPU benchmark or an
outage detection coverage test; a short event occurring entirely
between active rounds can be missed. Scheduling stalls can extend
the observed gap. No claim of production equivalence or guaranteed
deadline under arbitrary delays is made. The script is manual and
stopped-only; the test module is in development acceptance and
syntax/security CI. Production probe cadence, permissions, native
backend selection and RC3 are unchanged.

Offline CI passed for 58e4ebf (previous block), 7007908 (command
failure counters and report regressions) and 30e4581 (idle scheduler
tests). The additional stopped target driver tests and latest exact
head still require CI confirmation. Actual FreeBSD idle savings,
native writes/recovery, true WAN rebind and long-term memory remain
target validation gates.


## Actual idle reference comparison and diagnostic outcomes

The previous head 122ecaf completed offline CI successfully. The
stopped idle trial now has an explicit --always-probe reference
mode using the same measurement loop, strict counter parity and
scope/shaper guards. The default remains the adaptive research mode.
Both record actual active callback start and completion spacing;
a deadline miss is counted rather than silently attributed to the
counter timestamp. The callback start is not a wire timestamp.
The configured margin is not a hard real-time guarantee.

In the approved stopped FreeBSD test window, from the same reviewed
source checkout and with comparable natural traffic, save separate
reports outside the checkout (check each exit status):

    python3 -E -s -B scripts/native_idle_probe_trial.py --cycles 60 --idle-seconds 3 --always-probe > /root/idle-reference.json
    python3 -E -s -B scripts/native_idle_probe_trial.py --cycles 60 --idle-seconds 3 > /root/idle-adaptive.json
    python3 -E -s -B scripts/native_idle_probe_compare.py /root/idle-reference.json /root/idle-adaptive.json

The offline comparison validates successful read-only reports, exact
counter/round accounting, calibration, timing and command count
shapes. It screens both directional mean/peak traffic, idle mix,
settings, duration and active-start deadline misses. Differences
suppress percentage reductions while retaining absolute costs.
Even comparable summaries do not establish matched-load proof,
equivalent fault coverage or authorization. Run both orders and
repeat under comparable conditions before drawing conclusions.
Planned requests are not measured wire packet counts, and the
guard overhead is deliberately included in both modes.

The overview's optional runtime diagnostics now show aggregate
external command timeouts, nonzero exits and OS errors only when
the complete fixed command accounting is valid and totals fit safe
integer bounds. Measured zero is distinct from missing data. These
are observed outcomes, not necessarily application faults. The
existing detailed per-command report remains available. No extra
polling, process invocation, history series or permissions were
added for this display.

Offline CI passed for d1ba9f6 (reference mode and callback timing)
and b73906c (offline comparison). Latest GUI and delayed deadline
regressions require exact-head CI. No active runtime, cadence,
privileges or RC3 changes. Actual FreeBSD measurement remains
blocked by the ongoing RC3 soak; no operator action is required now.


## Renewal cancellation and uncertain native teardown

The previous exact head 9be01ab completed offline CI successfully.
WAN renewal and configured-reset settlement now recheck the stop
request and the applicable monotonic recovery deadline after each
potentially slow observation. The final quiet-interval observation
must still be current for the recovery phase to proceed. In the
continuous WAN path, a stop during that final observation remains
a precommit WanRenewalStopped event.

The existing archive/reset helper now accepts a trusted cancellation
check, called immediately before writing the bounded archive and after
the final independent backend guard, before removing the active
receipt. The adapted WAN path also checks again immediately before
replacing the active route receipt. Cancellation before receipt
mutation leaves the original receipt intact; a diagnostic archive
may already have been written. This is not atomic against arbitrary
external root operations, and no new restore authority is introduced.
The existing 15-second quiet interval, 120-second finite recovery
budget, and continuous waiting policy are unchanged.

Fault-injection regressions cover stop and deadline expiry during
either observation, a continuous precommit stop, and cancellation
before archive creation or after the final guard with a real
temporary receipt file. The old quiet-generation fixture now invokes
the added cancellation callback while the vendor lease is held.
Intermediate CI failed because its mock did not accept the new
keyword, not because the runtime check was relaxed. Corrected
head 25962c4 passed offline CI.

The paired native measurement context also retires its whole counter
library owner when an ExitStack cleanup callback raises. The remaining
cleanup callbacks are still attempted by ExitStack. This prevents
opening another epoch after uncertain resource teardown. A body
exception with successful cleanup does not by itself retire the
owner. Tests distinguish normal exit, body error and socket teardown
failure; the latter cannot open another pair. This is a conservative
laboratory ownership policy, not proof that a failed OS cleanup was
successfully completed. No automatic native rebind, service selector,
new privileges or RC3 changes. Latest paired cleanup and exact-head
CI require confirmation; live FreeBSD and soak validation remain
outstanding.


## Shared native pair in the finite rotating broker

The previous exact head 976be40 completed offline CI successfully.
The source-only supervised_runtime.run adapter now accepts an explicit
paired_source_factory, exclusively with native_rotation_trial=True,
rotate_workers=True and 21–120 samples. It refuses separate source
factories, fallback, unbounded sessions and nonrotating execution
before preflight. There is no serialized configuration, GUI, CLI or
installed entry selector. Existing default paths are unchanged.

The shared MeasurementSources pair is prepared under the exact
vendor generation and before any recovery receipt is created:
one validated counter observation with strict parity and current
active echo quorum are required. The phase-aware guard retains
the existing independent startup proof and no-journal condition
until the backend is created. After that it checks the pinned
source and route plus existing lifecycle/identity checks, without
requiring the journal to disappear or pinning rates to the starting
value. The normal collector, gain guard, transaction broker and
recovery journal independently retain rate authority. The pair is
bound to the actual strict Collector in the rotating adapter, not
just observed as side evidence. It persists across worker rotation;
no CLI pool, source fallback or inherited counter calibration is
introduced. This is deliberately strict and not a performance
optimization claim: independent guards still incur CLI overhead.

The new single-use finite_pair_factory pins the current local
address before opening one counter-library owner and paired
measurement epoch. Failure consumes the attempt. Successful
finite return additionally requires pair/Collector retirement under
the original vendor generation. A failed cleanup or changed final
generation refuses success; the outer stack still unwinds on faults.
No automatic retry of any failed native transaction or restoration
is permitted. Clean restoration, when reached, remains owned by
the existing session_lifecycle code.

Offline tests drive the real paired ownership/Collector callbacks
through the supervisor adapter with mocked privileged operations
and rotating lifecycle. They verify strict preparation, no journal
or worker on bad parity/quorum, shared socket lifetime across two
simulated worker launches, scope/fault refusal, no CLI pool, and
the finite/mixed-mode eligibility gates. They do not execute actual
native shaper writes, real FreeBSD raw socket I/O or continuous
WAN rebind. Additional factory and guarded teardown regressions
cover failed initialization, duplicate factory use, final generation
loss and cleanup failure. Offline CI passed for be797eb (initial
paired integration); the latest additions require exact-head CI.

Do not run this mode on the operator's active firewall. Before any
actual writable trial, require an independently approved disposable
FreeBSD/OPNsense VM and full stopped acceptance, followed by
explicit recovery validation. Native continuous selection, hybrid
cadence, production permissions, installed RC3 and release marker
remain unchanged.

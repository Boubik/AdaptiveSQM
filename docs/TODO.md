# AdaptiveSQM development TODO

Objective: regulate WAN bandwidth and bufferbloat with minimum runtime overhead.
Protect AdaptiveSQM's process, configuration and write authority, not the entire
firewall against its administrator. Do not add monitoring without a demonstrated
regulation or safety benefit.

## Current work

The [roadmap](../ROADMAP.md#current-direction) separates 1.22 stabilization
from the offline 2.0 Alpha. Use the lists here to choose work. The older
candidate sections below retain their original scope and evidence. An old open
box can refer to an older build. Check the [changelog](../CHANGELOG.md) and
current code before reimplementing anything.

### Beta 15 offline candidate

- [x] [Compare signed packages on nine synthetic workloads](beta15-lab-cs.md) with repeated forced checks, simulated stale routes, missing quorum and counter drift.
- [x] Keep independent CLI exits, protected dispatch and the original Rust worker. Show combined IPFW and route child CPU and CPU time per sample.
- [ ] Verify actual load CPU, CLI rates, matched throughput and recovery on the target before promotion.

### Beta 14 offline candidate

- [x] [Verify one bounded rollback readback retry, paired forced entry and cadence](beta14-lab-cs.md).
- [x] Compare fresh route and shaper command counts at identical synthetic load.
- [ ] Measure end-to-end session CPU, CLI rates, cadence and WAN recovery on a separate appliance before promotion.

### Beta 13 offline candidate

- [x] [Test transport denial, CLI overlap reporting and post-write renewal](beta13-lab-cs.md).
- [x] Reproduce the upload recovery limit and compare a Python-only probe sizing experiment.
- [ ] Verify the actual permission source on FreeBSD, matched CPU and cadence under load, and upload behavior across link profiles before changing the worker.

### Beta 12 rate epoch correction

- [x] Reproduce stale opening rates and preserve the native mismatch guard. See [recovery and upgrade](beta12-recovery-cs.md).
- [ ] Verify successive upload changes, rollback and health on OPNsense under load.

### Beta 11 offline preparation

- [x] [Compare signed Beta 10 and 11 packages](beta11-lab-cs.md) with fresh, renewing and expired route evidence. Recheck WAN and shaper drift, read budgets, deadlines and probe loss.
- [x] Show route check reasons and suppress inconsistent totals. Preserve measured counter timing and the 240 ms cap.
- [x] Prepare the [stopped switch and verified rollback to Beta 10](beta10-to-beta11-cs.md).
- [ ] Measure matched idle and loaded intervals on OPNsense, including actual CPU, command counts, latency and WAN recovery.

### Beta 10 offline preparation

- [x] [Compare signed Beta 9 and 10 candidates](beta10-lab-cs.md) on synthetic transactions, renewed routes and expired evidence. Retain the independent write checks.
- [x] Exercise native counter initialization, rate reconstruction, budget expiry and drift. Test the phase chart and normalized monitor output.
- [x] Add an offline paired monitor screen for unequal workload, write count, initial limits and duration.
- [x] Rehearse the [stopped manager, backup and recovery to Beta 9](beta9-to-beta10-cs.md) in disposable installations.
- [ ] Measure CPU, actual shaper behavior, delay and PPPoE recovery separately.

### Beta 9 offline preparation

- [x] [Compare paired commit checks](beta9-lab-cs.md) with the verified Beta 8 tree. Exercise CLI expiry, native drift, quorum loss and cancellation.
- [x] Report command counts by phase, session CPU by command group and older faults separately. Replay 120 delayed cycles and compare the no-write matrices.
- [x] Pin the signed FreeBSD candidate for offline verification. Preserve the active Beta 8 manager.
- [x] Add [stopped 8 ↔ 9 switches](beta8-to-beta9-cs.md) with verified backup and interrupted recovery in temporary roots.
- [ ] Measure hardware cadence, CPU under load, full-cycle CLI totals, packet delay and WAN recovery.

### Beta 8 offline preparation

- [x] [Compare expired route proofs and wake delays](beta8-lab-cs.md) on synthetic observations.
- [x] Attribute CLI selection, elapsed time and grouped child CPU. Validate the Beta 7 status decoder.
- [x] Pin the signed offline candidate and verify startup guards.
- [x] Test the [managed 7 ↔ 8 switch](beta7-to-beta8-cs.md), backup and interruption recovery in disposable roots.
- [ ] Measure hardware cadence, CPU by command, renewal frequency and WAN recovery.

### Beta 7 offline preparation

- [x] [Compare the post-commit bracket and cadence](beta7-lab-cs.md) with Beta 6.
- [x] Expose proof attempts, verified results and broker CPU by operation in diagnostics.
- [x] Sign the offline candidate and verify simulation and startup guard with `./beta.sh selftest7`.
- [x] Test the [managed 6 ↔ 7 switch](beta6-to-beta7-cs.md), backup and interrupted recovery in disposable roots.
- [ ] Measure idle and busy CPU, cadence, CLI counts and real PPPoE recovery on hardware.

### Beta 6 offline preparation

- [x] [Compare fresh inner WAN proofs and counter cadence](beta6-lab-cs.md), including pre-dispatch drift.
- [x] Expose recent command counts, broker process CPU and adapter thread cost.
- [x] Verify signed offline kit, manual start guard and isolated FreeBSD worker.
- [x] [Test managed 5 ↔ 6 switches](beta5-to-beta6-cs.md) in disposable roots, including verified backups and recovery.
- [ ] Validate live cutover, actual load budgets and physical PPPoE recovery separately.

### Beta 5 offline preparation

- [x] [Compare IPFW and native WAN overhead](beta5-lab-cs.md) against Beta 4.
  Keep CLI boundaries and verify unchanged simulated command counts.
- [x] Separate session CPU from a recent interval and label historical faults.
- [x] [Verify the signed 4 ↔ 5 managed switch](beta4-to-beta5-cs.md) with
  stopped leases, verified backups and interrupted recovery in temporary roots.
- [ ] Verify opt-in boot and a real PPPoE interruption on an isolated appliance.

### 1.22 stabilization and release evidence

Keep the running appliance trial separate. Record the exact commit, platform,
scenario, duration, observed outcome and limitations for each result. A test
that needs an appliance stays open until it has matching target evidence.
Use a disposable lab with independent console access for disruptive tests.

- [ ] **S1 Recovery.** Reproduce [issue #6](https://github.com/Boubik/AdaptiveSQM/issues/6)
  during an unconfirmed increase in each direction. The recovery path has
  offline tests. Show that missing quorum blocks writes, fresh evidence permits
  one verified rollback, and changed identity or rates block rollback. A
  successful reconnect at a settled rate does not cover this case.
- [ ] **S2 Lifecycle.** Verify PPPoE reconnect with a changed IP, midnight
  shaper reload, repeated unchanged vendor generations, unexpected edits,
  interrupted upgrade, reboot, clean stop and restart. Check watchdog behavior,
  journal ownership, restoration and retention of unrelated settings.
- [ ] **S3 Security.** Run the [native acceptance matrix](security.md) with
  separate read-only and management roles. Verify ACLs, CSRF, configd access,
  worker UID/GID, Capsicum and descriptor isolation. Record denials as well as
  successes. Add reproducible FreeBSD checks to CI where practical.
- [ ] **S4 Link quality.** Follow the [paired test design](validation.md).
  Compare static FQ-CoDel with the same setup plus AdaptiveSQM under upload,
  download and simultaneous traffic at stable and changing capacity. Report
  goodput, excess RTT P95/P99, loss, convergence and any queue resets.
- [ ] **S5 Performance and soak.** Review a pinned 72-hour candidate run.
  Include missing intervals, fallback and recovery pairs, readiness, worker
  rotations, CPU, peak RSS, command rates and writes by sink. Keep payload
  bytes, block operations and physical disk traffic distinct. Compare like
  workloads using the [interval comparison](development.md#offline-paired-interval-comparison).
  Record unresolved risks before deciding whether to release.

### 2.0 Alpha development

The [offline Rust controller plan](rust-alpha.md) defines A1–A5. Update these
boxes with links to reproducible evidence on the Alpha branch. Native S1–S5
checks can remain pending while offline Alpha development proceeds.

- [x] **A1** Pin rc13 and [27 deterministic traces](../rust/replay.py).
- [x] **A2** Port the [bounded policy](../rust/controller/src/lib.rs) for all four profiles.
- [x] **A3** [Compare raw actions, proposals, ACKs and recovery](../rust/check.py).
- [x] **A4** Exercise [failure cases and 72 simulated hours](../rust/stress.py).
- [x] **A5** Run [offline verification](../rust/verify.sh) and record
  [measurements, exclusions and the Beta recommendation](rust-alpha-results.md).

- [x] [Offline observation before Beta](rust-alpha.md#read-only-comparison-before-beta) matched 664 samples with zero ACKs.

### 2.0 Beta preparation

- [x] [Beta 2 Web](beta-checkout-cs.md) candidate 37fff80. Exercise the
  packaged session panel, explicit service controls and stopped rollback
  with `node tests/test_dashboard.js`, `python3 -B rust/beta/verify_web.py`
  and `sh beta.sh selftest`. This earlier build has read-only settings.
- [x] Beta 2 Editor 95bf6df validates proposed WAN and bandwidth settings,
  handles stale requests and interrupted saves, and restores original RC40
  bytes after multiple edits under a disposable root. The migrated trial also
  confirmed two profile saves and ready health on OPNsense.
- [x] Verify the original cards UI, service revision and positive diagnostics
  on the migrated trial. See the [Beta 2 release review](beta-release-review-cs.md).
- [ ] Verify cards-v2 on OPNsense in a later maintenance window. Check
  configd denials and separate roles against the native security matrix.

- [x] [Offline counter observer and IPC review](rust-beta.md) with synthetic FreeBSD counter records, bounded process tests and a FreeBSD target check.
- [x] Package a digest-pinned controller for the existing broker with explicit lab-only selection and no active legacy fallback.
- [x] Run 11 virtual WAN scenarios, kernel credentials and rights checks, staged install, tamper rejection and removal on emulated FreeBSD 15.1-RELEASE-p8 amd64.
- [ ] Independently review build provenance, dedicated service identity, trusted measurement epochs and installed permissions on OPNsense.
- [ ] Complete the [lab procedure](rust-beta-cs.md) including live shadow comparison, controlled writes, recovery, reload and endurance before promotion.

### Product backlog

- [ ] Complete the native MVC settings migration, including backup restore,
  transactional cutover, rollback and a single authoritative configuration.
- [ ] Extend the existing setup preview into a first-run wizard with persistent
  UUID selection, conflict handling, explicit confirmation and verification.
- [ ] Verify native service registration and add a dashboard widget with
  read-only access. Reuse the current management and diagnostics boundaries.
- [ ] Build and sign an installable `os-adaptive-sqm` package. Verify provenance,
  fresh install, upgrade, removal and downgrade on supported OPNsense versions.
- [ ] Investigate mixed-direction congestion attribution and distinguish probe
  unreachability from WAN loss using replay and controlled measurements.
- [ ] Evaluate IPv6 and dual-stack probes, then independent multi-WAN sessions.
  Keep routes, evidence, queues and recovery state bound to the correct link.

## Earlier candidate records

Preserve the observations and build identifiers below when updating current
priorities. Their release numbers and references to a running trial are historical.

## 1.16 release gate (independent of 1.17)

- [x] Frozen acceptance candidate b5a775af4883088ad1d1630a96b39490b272e53b;
  target stopped acceptance 49/49 passed, boot token supported, exact commit.
- [x] GUI-only fix in fix/rc6-settings-ui: single contextual Apply action,
  usable select widths, collapsed extra information; offline CI passed.
- [x] Exceed previous 10758-sample failure point in continuous target soak.
  Report 2026-12-15 08:24:29 CET: exact candidate, 10949 samples, 30 writes,
  10 gains, 186.9/31 Mbps, ready, 13.32% one-core average CPU, 17.37 commands/s.
  Third 3500-sample rotation completed; verified upload increase and rollback.
  config.xml modified 07:54 CET during same session. Settled journal,
  no pending gain, boot provenance present. Broker RSS 61968 KiB,
  worker 22360 KiB, supervisor 27912 KiB (previous 62340/22276/27948 KiB).
  Two points do not prove absence of leaks; bounded tail does not prove uptime.
- [ ] Continue soak and verify 24–48 h behavior or record explicit test-candidate
  transition; previous failure threshold is passed, full stable release gate is not.
- [ ] Verify controlled WAN disconnect/reconnect, clean stop/restore, explicit
  restart, startup with delayed connectivity, boot behavior and VM-only abrupt
  power loss. Keep console access and verify exact recovery evidence.
- [ ] Review GUI fix on real OPNsense, integrate reviewed changes for release
  candidate, version bump, package validation, security CI, release notes.
  No automatic stable tag or release before acceptance.

## 1.17 priority: remove work before optimizing it

- [x] Restart learning continuity: scoped advisory schema 2, per-direction
  provenance, recent advice across source-stable WAN epochs, preserve higher
  target during retracing without renewing its age. Keep original recovery
  anchor and independent gain checks. Offline CI and native acceptance pending.
- [x] Add virtual restart comparison with actual disposable journal,
  verified gain seed, changed WAN route, idle and reduced capacity.
  Legacy advice migration does not renew old timestamps. Offline CI 49462438778 passed.
- [x] Retain prior valid advice through an independently verified rollback
  only when the entire observed trial stayed clean and demand in both
  directions disappeared; do not renew its timestamp. Congestion,
  unknown evidence or loaded failure still invalidate higher advice.
- [x] Revoke expired or invalidated launch hints during an existing worker
  epoch using bounded parent advisory ceiling. Never add/revive hints via
  sample IPC; independent write evidence and channel size unchanged.
- [x] Extend virtual restart comparison to upload with a separate confirmed
  target, reduced capacity, expired changed-route advice and untouched opposite
  direction; no direct stored-rate restoration.
- [ ] Evaluate bounded warm startup versus current demand-driven retracing;
  measure recovery speed and stale line conditions without granting stored
  advice write authority.

- [x] Separate idle telemetry from write evidence. Skip full IPFW/route
  observation when settled and idle; nominal 30 s strict recheck.
- [x] One current shaper snapshot instead of two in settled calibrated active
  samples, preserving fresh transaction and pending gain checks (CI 49453511764).
- [x] Reuse verified CLI rule listing within one triplet; fuse native topology
  and queue observations in the experimental benchmark.
- [x] Add full/idle observation counters and read-only diagnostic report.
- [x] Reduce repeated NSS enumeration inside a single read-only measurement.
  CI 49453958765 passed. No reuse across IPC or writes.
- [x] Avoid duplicate local account byte reads in each read-only identity
  bracket if the freshly reopened, validated descriptor/path stamp is unchanged.
  Still read fresh bytes at the start of every identity check; retain no raw
  account snapshots on System. Strict launch/write/recovery paths unchanged.
  Regression tests added; Offline CI 49454636701 passed; native validation pending.
- [x] Add paired native identity observation benchmark (two records calls
  per bracket, exact account/config parity), plus strict/compact/lean
  collection profiles, observed load and full/idle/light counts in the
  consolidated suite. Native execution pending.
- [ ] Measure remaining identity overhead and actual CPU savings on target.
  Full checks at worker launch, privileged transactions and recovery.
- [x] Share one bounded XML parse for runtime reserved-ID and owned-shaper
  checks on changed config. Avoid normalizing non-UUID external text; retain
  full external reference coverage and existing source/ownership checks.
  Regression tests added; offline CI 49455089226 passed; native validation pending.
- [ ] Measure remaining config scope overhead on large native configs;
  consider further safe projection only if justified.
- [x] Separate calibrated sub-threshold demand telemetry from write evidence.
  Both directions below 90% of minimum reduction demand, no unresolved gain,
  strict transition and periodic scan; no proposal accepted on light rows.
  Distinct telemetry counts; offline CI 49455637568 passed; native pending.
- [ ] Benchmark loaded traffic and assess additional scan reduction only if
  fresh reduction/gain/rollback authority and response latency are preserved.
- [x] Narrow no-write reconciliation for a changed vendor generation during
  routine pre-dispatch samples with unchanged native pair/route/source and
  exact settled receipt. Rotate worker, recalibrate, retain original recovery
  anchor and verified rates; virtual repeated-generation tests added.
  Offline CI 49455228360 passed; native validation pending.
- [x] Reconcile simultaneous vendor generation and WAN renewal when the
  exact settled pair survives. Recheck after each generation, restart the
  quiet interval, bound churn and retain strict journal/source checks.
  Offline CI 49460141399 passed; native validation pending.
- [x] Reuse settled generation reconciliation at planned worker rotation;
  explicitly requested local stop acquires current vendor generation and
  retains independent exact source, pair and receipt proof. Regression tests
  cover clean rotation, pending gain and external-rate drift. Native pending.
- [x] Reconcile unchanged owned shaper during continuous no-write pauses.
  Two fresh quorums within one generation, original receipt and bounded
  generation churn; do not advance the accepted epoch until replacement.
- [x] WAN-first reconciliation: a changed vendor generation and new WAN
  may prove the exact original configured pair is already live. Archive
  settled old receipt only, no restoration write; partial pair and
  unchanged generation refused. Native pending.
- [x] Reset-first reconciliation can wait within its existing finite
  budget for a fresh route, require complete original configured pair,
  restart the quiet proof on route churn and pin the new route at restart.
  Native simultaneous WAN/vendor edits still require validation.
- [ ] Simplify WAN handling: normal IP/gateway churn is not a security incident;
  still measure correct WAN and refuse ambiguous/multi-WAN write ownership.
- [x] Light idle samples request earlier strict baseline refresh after two
  same-target hints for recovered calibration or lower RTT (10 s minimum).
  Never learn baseline from unverified telemetry. Test fast severe upload
  response after sub-threshold traffic; offline CI 49455731577 passed; native pending.
- [x] Remove unused 120-second telemetry and 15-minute capacity statistics
  from native controller worker (broker owns public telemetry). Preserve
  full legacy/replay mode, bounded decision evidence and broker authorization.
  Exact synthetic control parity and virtual recovery tests; native CPU pending.
- [x] Short-circuit congestion classification when the current RTT/demand
  gate is false; lazily traverse longer windows only for unresolved active
  congestion. Preserve exact direction, priority and score; randomized parity
  against previous implementation, existing capacity/recovery tests.
- [x] Add real subprocess lean-worker IPC fixture: custom thresholds,
  launch hints, explicit revocation and attempted revival, compare each
  decision/digest/ack with pure reference. Native Capsicum run pending.
- [ ] Benchmark baseline convergence and mixed traffic/rotation/cooldown on
  native target; keep strict write evidence.
- [x] Add read-only trial report idle share, total native calls per sample and
  average sample cadence for matched-load comparisons; regression tests added.
- [x] Reuse existing pause projection in trial report; bound retained parsed
  events, preserve complete records at tail boundary, isolate malformed deeply
  nested records. Offline CI 49454780429 passed.
- [x] Publish only sanitized current broker memory (advisory rates, reason,
  persistence health) through existing live metrics/report/overview, no new
  file/native reads and no history storage. Distinguish target from limit.
- [x] Incremental exact probe publication statistics: bounded adjacent
  difference multiset and missing count, no full-window resort each
  sample; capture command count/wall-time maps under one lock.
  Legacy quality and trusted gain evidence unchanged; offline reference parity.
- [x] Serialize daily archive once, keep durable atomic file/directory sync;
  read only requested valid recent records in reverse LF order, reject
  duplicate archive keys and isolate malformed deeply nested history.
- [x] Isolate recent/archive history sink failures independently; corrupted
  nested archive is nonfatal, repeated identical sink failure logged at most
  every 15 minutes, recovery logged once. Preserve live heartbeat and writes.
- [x] Project history sink error/recovery transitions and fixed newer
  recovery fault codes, keep last fault in compact bounded tail even after
  newer lifecycle events, refuse duplicate/nonfinite diagnostic records.
- [ ] Review remaining runtime log duplication, retention and inexpensive
  publication; consider safe directory scan reduction after measurements.
- [x] Prioritize connection graphs above technical diagnostics, shorten graph
  labels, preserve explicit gaps, consolidate SVG segments into paths and
  avoid main chart redraws when advanced details toggle. Offline JS tests.
- [x] Shared graph inspection: nearest recorded timestamp, vertical cursor,
  all series values, keyboard/touch, no interpolation across gaps or extra
  requests; retain selection across refresh. Offline browser harness.
- [x] Synchronize download/upload/RTT cursors on the exact recorded time,
  avoid repeated DOM updates for unchanged pointer selection; display
  telemetry-only scope and measured share in overview without new reads.
- [ ] Verify dark/light themes, responsive layout and actual OPNsense footer
  overlap in a real browser; screenshot stitching is not sufficient proof.
- [x] Add reproducible virtual strict/lean comparison with rate-relative
  mixed phases, verified writes/gains, clean restore and operation counts.
  Offline CI 49455833992 passed.
- [x] Add read-only same-session interval counter report, distinct from
  lifetime averages; exact installed commit and private session pin,
  fresh endpoint metrics, reject counter resets and inconsistent totals.
- [x] Interval benchmark reports mean observed traffic from bounded
  cumulative per-sample sums and exact per-command duration/call deltas.
  No additional native reads, no history fields, no invented time-weighted load.
- [ ] Run matched-load target benchmark: idle, moderate traffic, saturation,
  upload, bidirectional, outage/recovery and long soak. Compare CPU, command
  counts, RSS, sample gaps, RTT, achieved throughput and writes/gains.
- [x] Enforce exact typed worker readiness and one absolute header/payload
  receive deadline inside the sandbox (parent already bounded). Reject
  partial/trickled frames without extending the session wait.
- [x] Expand installer preflight to fixed newer runtime state paths;
  reject special mode bits on privileged files. Negative fixtures for
  symlink/writable state paths and installed exclusion of research backends.
- [x] Harden shadow acceptance result parsing: reject overflowing numbers
  anywhere, clear preliminary success on projection errors, refuse any
  explicit activation/authorization claim in core fixture reports.
- [ ] Audit worker isolation, bounded IPC, root write paths, UUID ownership,
  concurrency, recovery receipts, install/upgrade and untrusted input.
  PF/NAT/listener integrity remains stopped acceptance diagnostics, not
  periodic runtime monitoring.
- [x] Consolidated opt-in stopped development acceptance: original checks,
  additional regression modules and all 12 native shadow stages, including
  ICMP and BPF. Core fail-fast; independent experimental failures collected
  only while stopped state AND integrity evidence remain unchanged. Bounded
  report includes core/experimental planned, passed, failed and unrun counts.
  No installation or activation.
- [x] Separate candidate-only stopped acceptance (same extended core and
  offline tests, no live non-installed research) from full development suite.
  Missing planned checks cannot count as a successful suite. Report core
  and experimental outcomes separately; neither authorizes deployment.
- [x] Prepare 1.17.0-rc1 version marker and accurate candidate changelog;
  branch-only package build after test/security jobs, no publication.
  Installer uses fixed system PATH and ignores inherited Python environment
  and user site packages, with existing isolated migration preserved.
- [x] Optional exact reviewed Git source pin for stopped acceptance, clean
  status and version marker before/after; mismatch fails core without
  running native checks. No repository mutations, paths or errors exported.
- [ ] Freeze exact green 1.17 candidate commit; complete stopped core/native
  acceptance, install-only review and actual target lifecycle/soak tests.
  Optional research stages remain separate. No stable release.

## 1.17 follow-up during RC1 target soak

- [x] Single contextual Settings action and blank automatic fields; preserve
  backend rc values and stopped-service behavior. Regression tests added.
- [x] Compact stopped acceptance report retains verdicts, failed checks,
  integrity and measurement summaries; no change to acceptance authority.
- [x] Classify native compiler failures using bounded fixed categories in
  topology, FQ-CoDel, queue, combined and passive shadows; project only
  allowlisted labels, never compiler stderr. Regression tests added.
- [x] Add missing net/if.h and sys/time.h includes in topology and FQ
  native sources. OPNsense stable/26.7 ip_fw.h uses IFNAMSIZ/IF_NAMESIZE;
  working original and rule readers include net/if.h. This is a concrete
  source compatibility fix, not proof of successful target compilation.
- [ ] Verify native compiler categories and remaining ABI parity; never
  relax compiler warnings to achieve acceptance.
- [x] Add fixed BPF open-stage refusal categories through C, Python and
  compact acceptance output; CI 49493147111 passed.
- [x] Support explicit DLT_NULL in the lab backend. OPNsense stable/26.7
  sys/netgraph/ng_iface.c attaches DLT_NULL and emits native-endian
  32-bit address family via bpf_mtap2. Restrict to AF_INET, shift filter
  offsets, require exact header length, strip prefix before publication,
  pin matching layout on both descriptors. Bump private BPF ABI to 2.
  No guessed layouts, promiscuous mode, expanded capability rights or
  production integration. Offline interpreter/decoder parity added;
  native target DLT and capture coverage still unverified. Require an
  explicit raw/null layout in successful passive lab reports, reject
  unknown/mismatched descriptor layouts before read or sandbox handoff.
- [x] Separate two-second passive RTT aggregate from ten-second history.
  Nonmutating projection at actual report time; validate exact recent
  counts and median/p90 ordering in sandbox IPC. Compare recent and
  historical medians separately against independent active ICMP; report
  stale-only windows and fresh coverage. No claim of path equivalence.
- [ ] Native DLT_NULL/BPF test on stopped target, verify exact filter,
  descriptor rights, capture watermark, drop handling and fresh coverage.
  If setup still fails, inspect fixed stage codes; do not relax guards.
- [ ] Evaluate comparable passive excess latency under loaded/idle traffic;
  passive RTT does not replace active quorum or write evidence.
- [ ] Compare installed RC1 CPU, calls, RSS and latency over matched load
  and long soak; preserve exact tested commit until operator transition.

## RC2 follow-up: native collector and hybrid research

- [x] Add pinned native counter adapter with initial/periodic/final CLI
  brackets, interface index, unsigned monotonic counters and trailing CLI
  high-water mark. Native failure terminates the measurement epoch; never
  silently mix CLI and native counter sources in an interval.
- [x] Add stopped guarded CLI and native counter+ICMP profiles using the
  existing lean Collector, the same lifecycle/vendor boundary and route
  checks, bounded 20 samples, exact independent counter brackets and
  CPU/command/load accounting. Include both as optional research stages
  of development acceptance (14 native stages total). No installed
  native measurement backend or reduced probe cadence.
- [x] Compare passive/active RTT changes on disjoint recent windows, require
  all three active targets for trends, reset chain on missing reference or
  stale passive coverage; count active-only/passive-only rises and
  overlap. Keep descriptive coverage, no shared-path equivalence.
- [x] Add learned-rate decision events for confirmed gain, retained advice
  after clean load end and revoked advice after verified reduction or
  unsuccessful rollback. Redact provenance; keep latest per direction in
  compact trial reports. No change to hint authority or recovery.
- [x] Add explicit stopped-lab collector replacement boundary: retire the
  old collector irreversibly, discard all calibration/quality/counters,
  prime the new CLI collector under guard before and after, enforce old
  observed counter floor plus independently provided lower bound. Virtual
  native counter fault, route change, regression, failed guard and fresh
  interval coverage. Not wired to the live broker, no automatic retry.
- [x] Classify native counter epoch faults (CLI before/after/parity,
  native read/schema/epoch) and retain fixed failure labels through
  guarded profile and compact acceptance; never export counter values
  or interface identities in failure descriptions.
- [x] Retry transient nonblocking echo readiness within original deadline
  and fixed four-select budget; retain target round-robin and outer
  request/read budget. Add mocked deadline and persistent race tests.
- [x] Compare cautious and original cadence on successful always-probe
  lab Collector reference rows, separately from synthetic fault matrix.
- [ ] Native-run both guarded profiles, compare CPU and command counts under
  matched traffic, confirm route/vendor bracket, quorum and counter parity.
  Setup and final parity excluded from measured CPU, extra guard costs
  included; no claims of production speedup from sequential unmatched load.
- [x] Extend offline cadence research with a deterministic 100-case short-fault
  matrix per cadence: idle and low demand, loss and high RTT, 1–5 sample
  durations, five phase offsets. Add optional cautious requalification
  (two clean full three-target active rounds, known low excess RTT);
  never infer success on skipped cycles. No runtime scheduling change.
- [x] Add per-target-slot native/CLI echo reply agreement, missed replies
  and paired RTT differences; reconcile totals, export no destination IDs.
- [x] Tighten passive pairing to a total 500 ms reference+capture span,
  report exact exclusions (quorum, freshness, slow reference, late capture).
  Require these quality accounting fields in sandboxed development runs
  and preserve them in compact reports. Coverage is not a pass criterion
  for path equivalence or live regulation.
- [ ] Evaluate actual passive trend disagreement and coverage before adding
  any adaptive live cadence. Benchmark missed short outages and congestion,
  maintain mandatory active checks for all write evidence.
- [x] Preserve an existing worker warm hint through a mandatory rollback
  when current demand cleanly disappears and the trusted channel supplies
  an independent learned ceiling. The next ceiling can revoke but never
  inject/revive a hint. Keep identical rollback, scale penalty, cooldown,
  journal and independent gain rules. Add channel and virtual interrupted
  demand tests for both directions.
- [x] Keep independent history sinks alive when their advisory error/recovery
  log also fails. Do not suppress errors in journal, live metrics or
  privileged transaction paths. Add simultaneous sink/log failure tests.
- [x] Add --brief trial projection preserving exact commit verdict, health,
  recovery, counters, learned advice and significant bounded log events.
  Report total telemetry-only share directly; no additional native reads.
- [x] Bound scheduled sample-budget rotation hold after the latest durably
  confirmed independent gain to 30 seconds after confirmation, preserving
  every earlier adverse write hold and inherited hold. Unknown writes,
  rollback, reduction, pause, error, and vendor reconciliation retain the
  conservative maximum. Trusted broker verifies the same hold at replacement
  and dispatch; no worker-provided timer. Virtual lifecycle and interrupted
  retrace coverage; native rotation still to verify.
- [x] Strict recent-history JSON decoding (duplicate fields, nonfinite
  constants and overflowed floats); preserve raw records, latest record wins
  in chart projection on exact repeated timestamp; fractional seconds retained. Align graph selection and
  24-hour labels; offline history and dashboard regressions added.
- [x] Enter FreeBSD Capsicum in the worker bootstrap before evaluating
  pinned controller/channel source (standard library preloaded). Require
  a connected UNIX stream IPC descriptor outside stdio. Reap child even
  if IPC close or advisory exit logging fails; mock and source-order tests.
- [x] Bound isolation fixture report receive including EOF to one absolute
  deadline; reject duplicate fields, nonfinite/overflowed numbers and
  oversized reports. Keep pre-Capsicum permission observations visible
  in compact acceptance separately from sandbox pass/fail.
- [x] Project archive sample once for both tiers; validate and serialize
  replacement before pruning expired days, reject overflowing floats.
  Keep durable archive fsync and bounded file count. Add history regression
  module to core acceptance.
- [ ] Verify actual worker early Capsicum bootstrap on FreeBSD and inspect
  prior fixture configd_socket_write_access=true (observed before Capsicum).
  No real configd connection; do not assume sandbox pass implies account
  permissions are restrictive. Review installed service account and policy.
- [x] Remember the most recent independently confirmed step per direction
  within the current broker policy epoch, separately from a higher saved
  target. On a verified, fully clean rollback to that exact lower step,
  replace invalid higher advice with the lower confirmed step even when
  the demand transition is ambiguous. Preserve original confirmation
  age; no change to schema, recovery, worker injection or write authority.
  Do not use the exception for actual reductions, bad quality, congestion,
  changed epoch or expired evidence. Both-direction regression tests.
- [ ] RC2 native lifecycle/soak, further warm retrace improvements, GUI and
  security review remain required before release.

## Optional / deferred until measurements justify complexity

- Native counters: experimental implementation exists; verify real FreeBSD
  ABI, parity, trusted deployment and security before optional integration.
- [x] Offline passive TCP handshake RTT prototype using bounded normalized
  metadata and aggregate-only output; no packet capture, runtime wiring
  or authority over rates. Add nominal IPv4 echo traffic to trial report.
- [x] Add offline bounded raw IPv4 handshake normalizer with opaque flow identifiers,
  direction/length/fragment checks, explicit capture discontinuity and
  freshness metadata; no capture permissions or runtime wiring.
- [x] Offline capture-batch boundary: bounded header-only batches,
  cumulative drop counter, pinned epoch and monotonic timestamps,
  reject whole invalid batch and quarantine stale associations; CI 49459425255 passed.
- [x] Generate bounded classic BPF instruction arrays for DLT_RAW IPv4
  with pinned address/direction and exact header-only SYN/SYN+ACK filtering.
  Offline CI 49460293883 passed parser parity and mutation tests. Native installation
  and kernel interpreter parity still pending.
- [x] Native C BPF descriptor setup and atomic record decoder, fixed filter
  parity and bounded fixture tests. Read-only descriptor, locked filter and
  restricted statistics ioctl; offline CI 49461071289 passed.
- [x] Offline two-direction stream merger: shared drain watermark, bounded
  future records, integer timestamp ordering, permanent invalidation on
  late packets/drops/ambiguous ordering. Real driver watermark contract
  and descriptor owner remain native validation tasks; CI 49461186091 passed.
- [x] Add bounded two-descriptor native reader owner, fixed ABI, drain
  budget, aggregate-only output, cleanup on faults and source guard.
  Offline mocked I/O; no installed caller or process sandbox yet.
- [x] Add explicit stopped-service passive BPF lab runner: trusted source
  compilation, bounded collection, route/lease checks, aggregate coverage
  and timing report. No native target execution yet.
- [x] Add paired passive/independent CLI echo coverage diagnostic to the
  stopped development suite. Bounded reference rounds, fresh pair counts,
  descriptive RTT difference only; no path-comparability claim.
- [x] Add explicit non-root Capsicum passive BPF lab subprocess with
  locked read-only descriptors, bounded aggregate-only IPC, fixed trusted
  source staging and independent parent WAN guards; included in stopped
  development suite. Verify exact descriptor rights/one ioctl before handoff
  and inside Capsicum; harmless namespace denial check and cleanup fixtures.
  Native isolation/ABI execution pending, no deployment.
- [ ] Passive RTT research: verify native WAN capture position, BPF filter,
  packet loss/coverage, destination bias, CPU and privacy on a lab VM.
  Compare against active RTT under load; do not install or reduce probes
  until validated. Long-lived flows and QUIC need separate evaluation.
- [x] Offline counterfactual probe cadence: idle max 5 s, comparable fresh
  passive low-demand max 3 s, always probe during loaded/strict/pending
  work and uncertainty. Report skipped reference failures/high RTT,
  never treat skipped data as fresh quorum. Synthetic-only, offline CI 49459538964 passed.
- [x] Compare bounded cadence variants against the same synthetic trace:
  distinguish missed complete episodes, observed detection delay, censored
  end and discontinuity. Offline CI 49459538964 passed.
- [x] Experimental native echo round backend: exact IPv4/ICMP reply
  validation, fresh per-target challenges, fixed three connected sockets,
  one request per target per round, bounded deadlines/read budget.
  Offline CI 49460466490 passed; not installed or broker-wired.
- [x] Add explicit stopped-service native/CLI echo comparison with
  alternating rounds, source and vendor generation checks, reply coverage,
  paired RTT difference, CPU and wall time. Native target run pending.
- [x] Native echo lab: guard raw socket setup inside vendor lease and
  round-robin ready descriptors to avoid one noisy target starving others.
  Raw send-capable sockets stay in trusted lab owner, never controller.
- [x] Separate stateful cadence planning from active completion in offline
  shadow; one pending cycle, no result accepted on a skipped cycle, gap
  reset and explicit epoch reset. No production probe reduction yet.
- [x] Native lean acceptance computes conservative idle-only cadence
  counterfactual from successful always-probe observations, lagged readiness,
  full brackets active and no assumption of passive comparability.
  No actual probes skipped; failed quorum invalidates the measurement run.
- [x] Add finite stopped lab actual idle-only adaptive CLI echo rounds;
  counter-derived load, route/vendor lease on each cycle, active fallback
  on demand/quorum loss and mandatory final probe. Include in development
  suite, report real skipped rounds separately from the counterfactual.
- [ ] Native ICMP and adaptive probe cadence: measure process cost and
  preserve fresh multi-target quorum, baseline, write and recovery checks.
  No cached reply may masquerade as a new measurement.
- Full binary IPFW semantics and wholesale native conversion: not release
  requirements; retain experimental readers for research/diagnostics.
- Higher bandwidth: native Dummynet width and CLI precision limits must be
  respected. Do not advertise 10–25 Gbps without a supported write backend.
- Multi-WAN: explicit ownership and independent regulation design needed.
- Same-boot crash recovery: only verified settled receipt and exact native
  identity; no blind deletion or replay.

## Invariants (not cleanup candidates)

Dedicated non-root Capsicum worker, constrained trusted broker, explicit
saved binding, fresh pre/post-write evidence, lifecycle and writer leases,
durable recovery journal, fail-closed uncertain writes, graceful stop and
safe reboot recovery. No general firewall monitoring in the hot path.

Detailed rationale: [lean measurement](1.17-lean-measurement.md),
[native experiments](1.17-native-observation.md),
[1.16 acceptance](rc5-release-checklist.md).

Security CI note: run 49456630392 passed Python 3.11/3.12/3.13 but
reported one reachable-history Gitleaks finding without file/commit metadata.
Run 49456854324 identified the exact historical documentation location:
commit f35761e, docs/TODO.md line 103, generic-api-key. Reviewed the
immutable source and commit diff: prose only, no credential. Record one
commit-specific fingerprint in .gitleaksignore; retain full-history
redacted scanning, all rules, failure exit status and release gating.
No history rewrite. Offline CI 49459328050 and subsequent jobs passed.


## RC3 development — RC2 soak remains pinned

- [x] Match standalone queue reader header dependencies to the target-tested
  topology/FQ readers; compile and parity on FreeBSD still pending.
- [x] Report bounded passive sandbox startup categories including fixed child
  phases, preserve native BPF open failure codes; target cause not confirmed.
- [x] Paginate log tail (25/50/100), default important events, retain all
  events and existing filters. Browser verification pending.
- [x] Persist distinct lower independently confirmed step as optional schema 3
  advisory data, scoped to exact identity and route, preserve original age.
  Never promote it on startup. Only a verified clean exact-rate rollback can
  demote higher advice to this step; do not carry it across changed epochs.
  Schema 1/2 readable; RC2 cannot read schema 3, so a downgrade would
  conservatively lose advice, not recovery authority. No write policy change.
- [x] Evaluate 5 to 2 second warm retrace cooldown with all independent
  evidence unchanged. Virtual target confirmation remained 71 samples down
  and 63 up in both modes; reverted the proposed runtime change. Do not
  weaken the fresh-history gate for an artificial benchmark improvement.
- [x] Extract native counter ABI and pinned adapter into a dependency-free
  trusted module; move periodic parity budget into source, allow irreversible
  retirement. Guarded stopped profile uses it; now installed as dormant
  manifest-verified source, not activated.
- [x] Add owned native echo source with irreversible retirement and bounded
  result validation. Keep normal missing replies distinct from terminal
  source faults; guarded stopped profile retires both adapters on exit.
- [ ] Further warm-start ramp after real load tests; no direct restoration of
  stale rates.
- [ ] Native runtime integration: stopped parity, controlled epoch switch,
  independent guards and lifecycle/rollback tests before live activation.


- [x] RC3 settings layout: replace auto-sized Bootstrap Select buttons with
  scoped 300px controls (shrink within available width), consistent input
  widths, caret spacing and explicit default theme. Widen Overview/Log
  selectors; honor hidden rate-policy help. Markup and behavior regression
  tests; verify rendered layout on the actual OPNsense dark/light theme.


- [x] Use a single-owner source pair for the installed CLI broker and
  read-only Collector profiles. Retire the collector and source callbacks
  on all exits, freeze target tuple, no unused nested CLI pool when
  explicit sources supplied. CLI recovery semantics unchanged.
- [x] Add optional stopped guarded counter-only and echo-only profiles to
  separate costs from the combined native profile. No production toggle,
  development suite now includes all four profiles; core candidate suite
  unchanged. Four-way mock lifecycle and command-accounting coverage.
  Exact stopped target results and safe installed native library provenance
  are still required before activating a native source in the broker.

- [x] Fix missing four-profile registry detected by CI; completed CI at
  33d63d6 passed. Extend installation bundle with dormant native counter,
  and library modules plus digest-pinned C data asset. Keep ICMP, BPF and
  cadence research outside installation (existing security contract). The loader
  refuses to execute a non-Python asset; installer does not run compiler.
- [x] Build native counter library only from verified bytes and digest,
  using fixed compiler arguments and private pinned temporary directory.
  Reject symlinks/hardlinks, unsafe permissions, altered source and non-ELF
  outputs; recheck lifecycle guard and output around dynamic loading. Use
  in stopped guarded profiles with mocked compiler/loader regression tests.
- [ ] Verify new native build path and bundle installation on FreeBSD;
  separate active-source selection and fallback from dormant installation.


- [x] Wire an explicit internal counter source factory into the real finite
  supervised broker path, before journal creation. Refuse continuous or
  rotating sessions and malformed factories. Revalidate lease, identity,
  route and live rates before and after source preparation; no worker or
  journal on refusal. Installed supervisor handoff and GUI remain CLI-only.
- [x] Provide finite counter factory over pinned ephemeral library, with
  independent CLI bracket on every native read for initial write-path
  research. Retire source before leaving library context. No claimed CPU
  saving in this fully bracketed mode.
- [x] Exercise actual broker source wiring with mocks, and virtual native
  interface identity drift both before writes and during an unconfirmed
  increase; terminal policy close, exact journal preserved, no fallback or
  replay. Fixed counter preparation/read failure codes in broker report.
- [ ] Authorize a dedicated stopped native write-path acceptance only
  after target review; no command line or GUI activation yet. Design
  bounded fallback after independently verified recovery and fresh epoch,
  then evaluate reduced parity frequency before any continuous deployment.


- [x] Implement internal opt-in finite one-shot CLI fallback for a typed
  local counter poll fault before worker dispatch. Reap worker, retire
  Collector and native source; under same vendor generation verify closed
  policy, no pending/prepared write or gain marker, fresh online evidence,
  original route and exact journal. Restore initial pair via existing
  recovery writer and sync receipt removal before replacement. Recheck
  epoch before fresh CLI worker; no replay.
  Preserve remaining sample budget, cumulative report sequence, commits
  and gains; conservative 1800/30-second restart holds. Second failure,
  startup/after-write counter failure, changed epoch or unresolved gain
  are terminal. Default installed path remains unchanged.
- [ ] Expose no finite trial activation until native acceptance and
  lifecycle review. Continuous runtime fallback and production parity
  optimization remain separate work.


- [x] Add elapsed-time native counter parity budget in addition to read
  count (stopped profile: 10 reads or 10 seconds, whichever comes first).
  Refuse clock regression and native-only reads that cross the deadline.
  Publish only the last successful endpoint's bracket provenance; clear on
  retirement and failures. Finite writable trial still brackets every read.
- [x] Report both/previous-only/current-only/neither independently bracketed traffic interval
  endpoints separately for full, idle and low-demand observations in
  stopped native profiles. Validate totals and feasible parity counts in
  compact acceptance. Not a proof of traffic correctness or authority.
- [x] Implement a fifth stopped profile, guarded_counter_full, with CLI
  ICMP and explicit native counter bracket on prime, quorum check and
  full collection; ordinary native-only reads remain eligible only under
  periodic parity budget. The profile must report every full observation's
  current endpoint as bracketed. Owned verified callback is retired with
  the Collector; default runtime path is unchanged. Virtual transition
  tests cover idle-to-busy and fresh calibration.
- [ ] Evaluate endpoint coverage on real WAN and compare the full-evidence
  bracket policy with periodic checks. Never authorize a write using
  an unverified prior endpoint merely because the current read is bracketed.


- [x] Add internal finite native probe factory alongside the counter factory.
  Check scope and initial quorum under the same writer/vendor leases before
  journaling. Own raw socket lifetime in source-only native_echo module,
  pin exact local IPv4 and targets, check address before/after each round,
  reject malformed replies and retire on typed transport/result/scope fault.
  No CLI pool for native Collector probes; independent CLI broker evidence
  and recovery checks remain unchanged. Native echo is still excluded from
  installed bundle. Combined native counters + echo possible only via
  explicit internal finite injection; no mixed fallback or continuous mode.
- [x] Exercise finite probe ownership, setup refusal, local scope drift,
  no CLI probe pool and terminal failure during an unconfirmed increase.
- [ ] Target acceptance of the native probe factory, including scope-check
  overhead and raw descriptor isolation, before any installed selector.


- [x] Use actual finite echo factory in stopped guarded echo/native profiles.
  Include scope observer cost in the measured acquisition; preserve bounded
  setup/transport/result/scope diagnostics through compact acceptance.
- [x] Record paired CLI/native quorum disagreement in both directions and
  sequential probe gap/span median and maximum; reject inconsistent counts
  and invalid timing. Pair spans up to 30 seconds are descriptive only,
  never proof of equivalent network conditions. Require this accounting
  in development acceptance. No additional probes in this comparison.


- [x] Permit exact Classic ECN handshake flags (RFC 3168) alongside plain
  TCP SYN/SYN+ACK in all passive parser/filter/decoder layers. Preserve
  payload-free, IPv4-only, direction/fragment/length constraints; reject
  AccECN/AE and all other unsupported flags. Test all 256 TCP flag octets
  per direction in Python, C RAW and DLT_NULL fixture.
- [x] Split BPF setup failure boundaries into individual fixed categories
  for reject filter, buffer mode/set/readback, immediate mode, ifindex,
  lock, ioctl/capability limits and rights verification. Split read
  failures into stats-before/after, read, drop and decode. Propagate fixed
  read failure frames through isolated child, never raw headers/errors.
  Enforce 512-byte receive budget and retire client at context exit.
- [ ] Re-run stopped BPF acceptance on OPNsense to identify real
  capture_open cause; no assertion that target failure is resolved.


- [x] Report five passive window coverage categories: empty, stale-only,
  sparse (fewer than three recent samples), aged (latest older than one
  second despite sufficient recent samples), fresh. Fresh-window median
  of medians, median of p90 and median of p90-minus-median spread stay
  separate from the ten-second history; no synthetic value when unavailable.
  Reconcile compact report totals. These are overlapping-window summaries,
  not unique sample statistics, path equivalence or write authority.
- [ ] Use measured fresh coverage and spread for the advisory GUI once
  actual target BPF and isolation have passed. Do not turn no-traffic or
  stale passive windows into a successful active probe or zero RTT.


- [x] Reduce empty-read overhead without skipping either drop-statistics
  check or changing the drain contract: native decoder initializes only
  emitted records; empty EAGAIN read bypasses decoding. Python reader
  reuses bounded ctypes storage, returns independent immutable headers,
  clears emitted rows (entire storage on native failure), and refuses
  reentrant collection. Test zero padding, atomic decode, no stale alias.
- [x] Add stopped passive cost diagnostics: count empty-header windows,
  guard calls, fixed CLI command deltas, over-period acquisition cycles,
  actual median/max start gap and one-core CPU. Add explicit 250/500 ms
  sleep comparison (same nominal one-second reference spacing; actual
  interval includes acquisition cost). No catch-up burst, no weakening of
  scope checks, no extra mandatory acceptance stage.
- [ ] Compare 40 samples at 250 ms versus 20 at 500 ms under comparable
  activity, then assess real guard overhead and capture drops. Account
  for kernel BPF cost independently; do not select a production cadence
  on process CPU alone. Explore event-driven capture only with proven
  drain/watermark and drop semantics.


- Target 16a09fd (OPNsense): core 76/76, experimental 16/17, integrity
  unchanged, isolation passed; Dummynet queues now pass. Passive BPF
  reached sandbox_child_import after descriptor acquisition. The stage
  directory is deliberately 0711: Python FileFinder needs listing access
  and can therefore miss known staged modules. Fixed by explicit ordered
  file-location loading of the five staged dependencies, without granting
  directory read access or adding a search path. Added a real isolated
  interpreter regression using a non-listable directory. Target retest
  required; no weakening of Capsicum, capture filter or descriptor rights.
- Guarded native versus CLI target profile: 7132.812 vs 7515.625 ms
  combined CPU for 20 samples, sequential unmatched load. Native echo
  removed 60 ping commands but added 40 ifconfig calls for scope guards.
  Prioritize event-driven bounded passive capture and cheaper independently
  verified route/address guards; do not infer production savings from
  microbenchmarks alone.


- Target 75efa72: passive BPF DLT_NULL + Capsicum now passes at both
  250 and 500 ms. Sparse traffic: 6 / 4 headers, no fresh windows.
  530 / 330 CLI commands, 21.329 / 15.243 percent of one core,
  sequential unmatched load. Guard overhead dominates. Add optional
  stopped sandbox-only --native-scope-guard using the already target
  tested native route/address readers, exact pinned native scope on
  every guard, CLI brackets on first/every tenth/2-second expiry and
  final check. Refuse changed index/address/routes, mismatch or clock
  regression; no fallback. CLI default unchanged. Native scope covers
  supported IPv4 address representation only; no live write authority.
  Target retest required; capture event-driven delivery remains next.


- [x] Add opt-in stopped sandbox --event-driven readiness experiment:
  poll the existing two CAP_EVENT descriptors for at most 250/500 ms;
  wake on readable or timeout, then always drain both streams and check
  drops/watermark. No packet read or aggregate on unexpected poll flags.
  Preserve 512-byte IPC and exact sequence; count ready/timeout wakes,
  impose 100 ms pause between cycles. No active reference in this mode
  (count-based ICMP pacing would oversample busy traffic). Vendor lease
  covers each bounded wait+drain in this first lab path; future continuous
  design must decouple readiness from vendor lock without stale evidence.
  Linux real-pipe and mocked readiness tests; actual FreeBSD BPF poll
  semantics and overhead still need target test. No new installed code.
- [x] Native passive guard CLI parity uses one ifconfig + three route
  calls per side (previously two + six); recreate the exact existing
  route fingerprint from those observations, verify against pinned
  identity. Preserve before/after parity, reject slow initial brackets
  and report fixed scope fault stage. No change to production guard.

- [x] Split event-driven sandbox request into readiness W and guarded
  drain R with exact per-cycle sequence. Wait outside vendor lock; reacquire
  original generation before drain and publish only after exit validation.
  Poll fault, invalid hint or changed generation closes the client with no
  published aggregate. No new descriptors or capture authority. Target
  timing and BPF readiness remain unverified.

- [x] Cautious offline active cadence requalifies after demand-mode
  changes even if the caller omits transition, and excludes unresolved
  writes, unready state, passive warning/saturation or insufficient
  low-demand coverage from the two-clean-round qualification. No
  live probe skipping or change in control authority.

- [x] Measure successful event-cycle readiness round trip, vendor lease
  acquisition and guarded drain through boundary exit separately (median
  and maximum). Real socketpair test executes the exact child loop and
  verifies no drain before parent boundary authorization. Timing includes
  IPC/guard cost and scheduling; not kernel capture overhead.

## RC3 candidate follow-up — release gate consistency

- [x] Align the explicit Python compile and high-severity Bandit source
  lists in candidate and release CI; cover the installed dormant native
  counter source and library, and compile the installer guard. Package
  verification checks all compiled sources and the pinned C asset.
  Regression test derives required installed paths from the actual upgrade
  inventory, checks both CI gates and the package list for omissions,
  stale entries and divergence. No scanner exception or lowered severity.
- [x] Include the durable last-isolated-stop.json receipt in fixed
  installer preflight paths. Independent negative fixtures reject links,
  FIFO, writable and special-mode files and retain a safe private receipt.
  No runtime writer, regulation, version or release publication change.
- [x] Follow-up CI and package gate passed through e3bd144 (run
  49778955377, all three Python jobs, security and candidate-package).
  This closes offline verification of that exact source only; existing
  pinned target runs remain unchanged.
- [ ] Repeat stopped target acceptance at the next exact reviewed
  candidate; no transfer of native acceptance from an older commit.
- [x] Match the durable stop receipt to the last reported isolated session
  using a private typed session/PID/version tuple; project only a nullable
  Boolean. A historical receipt can still survive new sessions, and a
  match is not health or sender proof. Apply the same strict version and
  PID checks to historical samples and interval endpoints; no new native
  reads or runtime changes. Regression tests cover matching, mismatching
  and unavailable identity, missing version and float PID.

## RC3 follow-up — native source measurement budget

- [x] Renew the native counter read-count parity budget at every successful
  independent CLI bracket, including forced full observations and elapsed
  deadline checks. Preserve first/final checks, the maximum distance
  between bracketed endpoints, the independent time limit and every-read
  finite write trial policy. Synthetic 60-read mixed pattern expects 38
  rather than 48 CLI reads with identical native results; not a measured
  CPU improvement. Reject an invalid or regressed leading CLI result
  before calling the native reader; reject native below leading CLI before
  spending a trailing CLI call. Preserve terminal fault and provenance
  semantics. Four regression tests; CI 49778645133 passed; native validation pending.
- [x] Add an optional balanced offline fault matrix: 30 offsets (common
  multiple of 2/3/5 second periods), 600 completed episodes per variant,
  four cadence pairs and both cautious/original policies. Aggregate
  detected/missed episodes, one-second misses, maximum observed delay
  and nominal saved ping invocations over identical synthetic traces.
  Retain existing five-offset output. Refuse paired-change budget
  overflow before modifying counters or the timestamp high-water mark.
  Two regression tests; CI 49778746837 passed. No production probe reduction or WAN fault
  probability claim.
- [x] Remove duplicate immediate ifconfig from each stopped measurement
  profile guard: derive the existing CLI route fingerprint and exact local
  address from one fresh interface observation and three route commands.
  Retain initial independent route reference, lifecycle and vendor guards
  before/after each cycle, final check, and independent echo scope
  observations around each raw round. Reject address/route drift and
  malformed route output. No change to active broker scope or write
  authority. Mock five-profile command counts and original fingerprint
  parity; CI 49778955377 passed. Target CPU and timing remain to be measured.
- [x] Apply the same renewed read-count budget to the optional native
  passive scope guard (maximum ten checks between brackets, independent
  two-second deadline). Keep every native check and mandatory final CLI
  verification. Fail immediately on a leading CLI mismatch against the
  pinned scope, or on first native/CLI mismatch before trailing CLI.
  Tests verify exact counts, timing and terminal refusal; offline CI
  and target retest pending. No installed backend change.

## RC3 follow-up — acceptance completeness

- [x] Include isolated stop regressions in both native acceptance plans
  instead of a separate manual test command. Fail unittest discovery
  on zero/missing/ambiguous execution summary or all skipped tests even
  when subprocess exit status is zero; report bounded actual test and
  skip counts in compact acceptance, not raw test output. Three
  regression tests. No change to native actions, stop or recovery.
- [x] Emit the balanced 4800-case synthetic fault comparison summary in
  Python 3.13 offline CI, with optional per-group detail retained locally.
  Projection regression tests; results are not a native deployment gate
  or a real WAN outage probability estimate.
- [ ] Verify new exact candidate CI and native acceptance; no deployment
  or change of the active CLI source.

## RC3 follow-up — bounded passive comparison acceptance

- [x] Optional full development acceptance --passive-comparison adds
  four sandbox-only no-reference profiles: timer/readiness at 250/500 ms
  with native scope checks and identical 20-cycle budgets. Keep all
  default and candidate plans unchanged. Compare actual elapsed time,
  CPU, coverage, CLI cost and readiness phases; sequential traffic
  and duration can differ, no path-equivalence or production claim.
- [x] Require exact sandbox, final scope parity, collection guard counts,
  count-budget parity, wake totals and bounded phase timing. Retain
  fixed scope failure codes and compact comparison fields. Refuse
  duplicate, unknown, out-of-order or omitted experimental stages.
  Three new regression methods. Native target verification pending.

- [x] Corrected acceptance parser d442f2d passed all Python, security,
  balanced cadence and package checks (CI 49779852750). Supersedes
  failed intermediate 461ffa8; no target acceptance implied.
- [x] Record actual balanced simulation results in candidate checklist.
  Keep installed one-second active cadence: even cautious 2/2 seconds
  missed 60 of 600 synthetic episodes. Prioritize process overhead,
  not probe removal; native traffic and cost validation still pending.
- [x] Share the fresh CLI scope verification between guarded measurement
  and passive profiles; eliminate the second immediate ifconfig in
  passive CLI guards as well. Keep native scope optional, original
  route reference, lifecycle and before/after checks, and recheck
  interface index after each passive guard. Regression test plus prior
  fingerprint parity tests. Offline and FreeBSD verification pending.

## RC3 follow-up — finite source boundary hardening

- [x] Passive comparison and shared CLI scope changes passed CI
  49780323671 and 49780521151; target verification remains open.
- [x] Require vendor generation lease in all explicit finite native
  counter trials, even with fallback disabled (probe trial already
  required it). Preserve CLI-only and installed runtime behavior.
- [x] Refuse finite counter fallback on exhausted sample budget,
  stopping before/after independent restore, reappearing recovery
  receipt immediately after restore or before new journal. Retain
  one-shot policy, source retirement, exact restart identity/rates
  and conservative holds. Extend mocked finite trial tests. No
  production source selector, continuous fallback or restart policy.
- [x] Enforce native counter parity elapsed deadline on full independent
  brackets too, including initial/forced checks. Never publish stale
  endpoint provenance after an over-budget bracket.
- [x] Check native echo send completion against the original round
  monotonic high-water mark and deadline, including the final send.
  Reject replies at the exact expiry boundary; retain normal missing
  replies and fixed request/read budgets. Three regression methods
  across both adapters. Source-only/finite trial scope unchanged.
- [x] Immediately retire both owned measurement access paths and discard
  collector calibration on typed native counter/probe epoch faults,
  without waiting for outer context teardown. Preserve the original
  typed fault on the light poll path and retain ordinary CLI recovery
  semantics. Test direct/verified/probe failure, light-path provenance,
  and initial prime failure (not a pre-dispatch fallback boundary).
  No new fallback path or installed source selection.

## RC3 follow-up — native source ownership and teardown

- [x] Revoke escaped connected echo transport references before actual
  socket context teardown; reject stale send/receive and malformed
  transport requests without accessing descriptors. Release adapter
  references on explicit retirement and typed faults. Release counter
  reader and CLI callback on retirement too; retain bounded diagnostic
  counters. Three new regression methods plus context teardown checks.
  This does not claim that ctypes unloads a mapped shared library or
  that continuous native library reload is safe.
- [x] Break owned source-pair/collector reference cycles on retirement,
  revoke collector callbacks and refuse direct state/route methods
  on retired collectors. Weak-reference tests over 128 epochs and
  retained stale callback/pair cases, plus 64 real local-socket
  transport context iterations (success and partial setup faults).
  The socket fixtures exercise actual descriptor closure without raw
  sockets or network traffic; not a FreeBSD resource soak.

- [x] Revoke passive sandbox parent IPC/process/guard references on
  completion, terminal error and explicit retirement. Refuse escaped
  direct frame reads; retain only bounded timing and count diagnostics.
  Socket closing and child reaping remain the launch context's duty.
  Regression test covers all three retirement paths.

## RC3 follow-up — resource trend reporting

- [x] Optional native_trial_report.py --resources, standalone or with
  --interval-seconds 10..300, for selected broker and supervisor RSS,
  VSZ and numeric FD counts. Bracket exact root PID/parent/start and
  session identity; reject stale or changed identity and malformed
  observations. Fixed read-only ps/procstat commands, no WAN traffic,
  paths, socket names or private identifiers in output. Four offline
  regression methods; FreeBSD output and target trend validation open.
  Excludes isolated controller child, kernel and shared-page attribution;
  endpoint differences are not evidence of a memory leak.

## RC3 follow-up — process-owned native counter library

- [x] Separate one trusted library load from serial, independently
  prepared, fully CLI-bracketed counter epochs. Reject overlapping
  or retired access; discard adapter history on every clean exit;
  fail closed on guard, body, or swallowed native source failure.
  Existing explicit finite factory uses one epoch through this owner.
  No installed invocation or continuous selector; no forced dlclose.
  Two regression methods (including 32 serial epochs, one mocked
  library build/load) and unchanged independent preparation gates.
  Native mapping lifetime and process resource trends remain open.
- [x] Normalize whitespace in private ps start identity; cover aligned
  output and single-digit dates. Fix the new resource parser regression
  reported by CI 49782467834. Document exact installed-commit-pinned
  commands and target acceptance criteria. Corrected CI pending.
- [x] Prior teardown commits 507c24a, 8d500fb and 564d71e passed
  complete offline CI (49781745553, 49781853097, 49782023545).
- [x] Add real ELF compiler/ctypes integration fixture for 64 independent
  fully bracketed epochs through one library build/load. Fixed harmless
  C counters, no kernel calls, no root/network/shaper access. Check
  private staging removal and stale adapter refusal; skip only where
  the ELF compiler is unavailable. This verifies ownership and actual
  ABI execution, not dlclose or resident-memory bounds on FreeBSD.

## RC3 follow-up — controller IPC lifecycle

- [x] Make trusted controller IPC close idempotent and detach socket
  access before the actual close, including close errors. Refuse direct
  exchange after retirement. Revoke escaped worker liveness callbacks
  at session teardown before cleanup; do not poll a retired process.
  Preserve existing worker kill/reap and journal recovery behavior.
  Two regression methods; offline and native validation pending.
- [x] Resource parser correction 638f716 passed full offline CI
  49782743292; supersedes failed intermediate parser builds.
- [x] Add optional --include-controller resource projection, requiring
  a single direct child selected by existing private owned service UID,
  before/after process identity, repeated selection and receipt parity.
  No service lock, account change, PID/path export, signal or network
  action. Refuse mismatched installed commit before process commands
  and regressed in-snapshot telemetry time. Three regression methods.
  FreeBSD command compatibility and actual resource trends unverified.
- [x] Real ELF integration commit ce96497 passed CI 49782893694.
- [x] Optional stopped native counter ownership shadow, fixed 2–10
  serial epochs, 2+ fully bracketed samples per epoch, total <=100.
  One trusted library context, fresh per-epoch adapters; outer CLI
  high-water and interface index remain pinned across epochs.
  Preserve exact vendor generation, route, shaper and stopped scope;
  do not publish partial success on drift. Two regression methods.
  Target command and criteria documented; no default suite or
  installed runtime change. Actual FreeBSD verification remains open.
- [x] Optional --counter-owner full development acceptance stage,
  exact 4 epochs / 20 native reads / 40 CLI reads / one library context,
  ordered stage accounting, bounded bracket timings, fixed fault
  projection and compact report. Three regression methods; default
  and candidate plans unchanged. Actual FreeBSD acceptance pending.
- [x] Controller resource diagnostics 52cfade passed full offline CI
  49783684266. FreeBSD command compatibility remains open.
- [x] Stopped serial counter shadow dd4490a passed offline CI
  49783949140; target validation remains open.
- [x] Candidate source check rejects index flags hiding tracked changes
  (assume-unchanged/skip-worktree), unexpected/duplicate index rows,
  and disables Git replacement objects. Keep exact HEAD, clean status
  and version checks. Two regressions including a real temporary Git
  repository with hidden modified tracked files. Administrative guard,
  not a substitute for trusted clone or hostile-checkout sandbox.
- [x] Reuse hardened native_library loader in original stopped counter
  benchmark instead of its duplicate staging and ctypes path. Pin
  interface/targets/route/shaper and vendor generation during build,
  each CLI/native/CLI bracket and final guard. Refuse regressed
  leading endpoint before native read; bound measured durations.
  Preserve separate native and leading CLI timings (not total
  guarded cycle costs). Extend existing regression matrix, including
  generation drift and early refusal. Native benchmark pending.

## RC3 follow-up — combined finite native source preparation

- [x] Close provisional policy even if native preparation fails before
  backend/journal construction. Recheck stop and recovery receipt after
  both native sources prepare and before creating journal. Combined
  counter/echo finite trial regression matrix: setup faults, typed
  runtime faults, stop/receipt appearance, reverse teardown and no CLI
  fallback/pool. No installed native selection or continuous activation.
- [x] Share stopped counter scope and vendor generation checks across
  single and serial owner benchmarks. Preserve before/after proof
  and enforce complete CLI/native/CLI bracket deadline from the
  leading endpoint; reject trailing clock regression. Two regression
  methods; isolated timings still exclude scope checks.
- [x] Hardened loader benchmark 6a615ea and prior acceptance/source
  pin commits passed complete offline CI (49784647443, 49784370888,
  49784519073). Native verification remains open.

## RC3 follow-up — bounded native worker rotation integration

- [x] Internal explicit native_rotation_budget=(worker_budget,rotate_at)
  permits finite <=100-sample native counter/probe trials with planned
  worker rotation. Same owned sources, collector, policy and original
  journal across worker replacement; exact vendor generation. No
  continuous selection, fallback, automatic fault recovery, or installed
  entry activation. Existing default injection restrictions preserved.
  Combined source wiring/fault regression, invalid option matrix and
  real virtual-journal rotation with typed probe failure at replacement.
  Target native verification pending; no public activation command.
- [x] Recheck explicit prepared-source cancellation and recovery receipt
  immediately before journal creation, after final independent backend
  evidence and route verification. Preserve default production call
  path and fail closed on a reappearing receipt. Add disposable real
  journal regression and late-stop/receipt combined-trial cases.
  Correct misplaced mock helper in initial rotation test commit.
- [x] Preserve the previous same-rate counter high-water mark at every
  planned worker rotation (CLI and explicit native source trials).
  Replacement prime refuses a reset before dispatch; keep exact
  settled journal and do not replay writes. Real virtual journal
  regression and successful 45-sample/two-rotation owned-source case.
  This conservative check also affects the future installed CLI path;
  target soak validation required before deployment.
- [x] Preserve validated counter minimum across a verified shaper write
  and a trusted timing discontinuity/replacement prime. Do not reuse
  mixed-rate or timing-invalid throughput intervals. A reset during
  either transition is terminal, keeps the recovery receipt and
  prevents subsequent IPC dispatch. Two real virtual-journal tests.
- [x] Corrected native rotation and high-water commits b0ba97c and
  a173a72 passed full offline CI (49788742647, 49788881313).
- [x] Pin one interface and retain independent trailing CLI high-water
  plus interface index in the serial native library owner across clean
  epochs. New adapters still start with zero samples, no previous
  interval and no calibration. Reject incomplete seeds, changed scope,
  early leading regression or changed native identity; empty epochs
  cannot erase a prior bound. Keep independent stopped outer guard.
  Two regression methods; no automatic native recovery or selection.
- [x] Combined virtual rotation integration uses actual PinnedCounter,
  EchoRounds/codec, EchoSource, owned sources, controller and recovery
  journal. Four scenarios: normal, stale echo packets carried across
  worker replacement, counter reset at replacement prime, transport
  fault in first replacement sample. Verify no writes, exact bounded
  request counts/CLI parity on success, and original settled receipt
  with no replacement dispatch on faults. Kernel reader and raw
  transport are synthetic; target FreeBSD validation still open.

## RC3 follow-up — planned measurement epoch renewal

- [x] Internal bounded rotating lifecycle owns optional serial measurement
  contexts (<=100 samples, strict collector, no automatic recovery).
  Reap old worker, verify settled receipt, retire old source context,
  prepare fresh uncalibrated collector under exact boundary, recheck
  receipt and counter minimum, and only then replace IPC. Recheck
  receipt after prime. Wait scheduler uses current collector explicitly.
  Six virtual scenarios including stop, receipt drift, reset, dirty
  replacement and setup failure. No installed entry or public selector.
- [x] Previous continuity and combined adapter commits 51b1e78,
  025ea55, 6a2251d passed full offline CI (49789463363, 49789623964,
  49789802449). FreeBSD target acceptance still outstanding.
- [x] Prove settled receipt independently of retired sources before and
  after every replacement preparation. Require fresh source quorum
  and nonregressing counter endpoint before launching a worker;
  require a nonregressing prime and exact receipt again after launch.
  Stop during old-source teardown prevents replacement setup. Extend
  virtual renewal matrix with quorum failure, teardown mutation/stop
  and reset between successful preflight and replacement prime.
- [x] Combined native adapter integration for complete source renewal,
  not just worker rotation. One CounterEpochOwner, three fresh counter
  adapters/echo transports/collectors; actual echo codec and parity
  logic, virtual kernel counters and transport. Successful 45-sample
  run expects 51 bracketed reads, 102 CLI endpoints and 48 probe
  rounds (144 requests), no writes, fresh calibration. Four scenarios
  include stale packets in a new preflight and typed counter/echo
  preparation failure before replacement worker creation. No target
  or installed activation; native FreeBSD validation still needed.

- [x] Internal supervisor renew_measurements opt-in requires both
  explicit native factories and bounded native rotation. Original
  settled journal precedes source construction in this distinct mode;
  setup fault keeps journal and no worker is created. Shared independent
  receipt verifier pins current rates and ownership before/after source
  setup, under the driver's vendor lease. Each context closes both
  sources before another starts; scheduler receives current collector.
  No installed entry/GUI selector or automatic failure retry.
- [x] Planned renewal commits 33b800b, c667039, 9804a29 passed complete
  offline CI 49790347888, 49790490586, 49790611617.
- [x] Lazy serial_counter_factory context for explicit supervisor renewal:
  one build/load only on first authorized source setup, independent
  guard per epoch, existing cross-epoch high-water proof. Revoke escaped
  factory and first build guard; overlapping calls refused, terminal
  build/guard/body/caught adapter failure cannot reload. Three tests
  including 12 serial clean epochs; no installed selection.
- [x] Stopped guarded measurement profiles now pin the vendor generation
  before native counter compilation/loading and ICMP descriptor setup.
  Final stopped-state equality is checked inside the same generation
  boundary. Extend all five profile fixtures to require held build
  guard and final check; preserve measured interval accounting.
  Target FreeBSD lock/latency acceptance remains open.
- [x] Revoke escaped supervisor source-preparation guards before the
  fresh collector is exposed, including failed setup; no stale guard
  may collect receipt evidence during polling or teardown. Extend
  supervisor renewal tests to assert no receipt read on stale calls.
- [x] Actual compiler/ELF/ctypes fixture for lazy serial factory:
  32 fresh fully bracketed epochs, one build/load, staging removal
  and escaped-factory refusal. This complements the existing direct
  owner fixture, not a FreeBSD kernel counter or RSS bound test.
- [x] Explicit finite measurement driver may opt into one recovery
  after strict pre-dispatch owned probe transport ENOBUFS. Preserve
  validated counter floor from failed poll, exact settled receipt,
  close old worker and sources before preparation, verify fresh
  quorum and prime. All unknown/route/counter/ambiguous/pending
  faults remain terminal; no retry on setup or second fault.
  Seven virtual scenarios; no installed or supervisor selector yet.
- [x] Wire the single bounded probe transport recovery opt-in through
  the internal supervisor renewal driver; require explicit renewal and
  both native factories, default off and no installed selection.
  Extend the combined native adapter fixture with actual EchoSource
  ENOBUFS before dispatch, reuse the existing CounterEpochOwner,
  preserve 52 independently bracketed reads over 45 valid samples,
  48 completed echo rounds and three serial source contexts.
  No rate writes or stale interval replay in the fixture.
- [x] Previous supervisor/loader/profile/guard commits 687f142,
  24dd1b5, 82ed04a, 234a0e0 passed complete offline CI
  49791408822, 49791559740, 49791798517, 49791963561.
- [x] Correct pending-gain recovery fixture budget (40 samples allows
  rotation threshold 23 with the required 12-sample reserve).
  Assert actual failed poll at 21, 20 published samples and one
  unconfirmed write; CI 49792536140 initially refused invalid
  fixture parameters before starting a worker. Corrected CI pending.
- [x] Narrow recoverable buffer fault provenance to native echo
  send/receive operations themselves via typed ProbeBufferFault.
  Other ENOBUFS origins (clock/randomness), generic error category
  and other errno values remain terminal. Add codec/source regression
  matrix and worker-dispatch boundary test proving late fault closes
  policy even when renewal is explicitly enabled.

## RC4 blocker — interrupted upward probe on actual target (issue #6)

- [x] Record exact RC3 incident: 2026-12-16 19:07:10 CET, 37,339 samples,
  confirmed 191.8/33.8, attempted 193.1/33.8, lost quorum during the pending
  increase. Runtime refused settled pause; guarded manual recovery restored
  155/30 and removed the journal. Underlying ICMP loss cause unknown.
- [x] Explicit continuous isolated recovery branch retains a verified committed
  pending marker and original generation, closes/reaps controller, rejects
  counter/route/source/native/journal drift, waits for two fresh quorum rounds,
  then routes exact rollback through normal broker authorization and durable
  write/readback. No gain confirmation, sample replay or relaxed write gate.
- [x] Virtual both-direction, repeated missing replies, stop/timeout, changed
  receipt/source/route/rates/counters and uncertain post-write tests. Core
  runtime/test commit 87ccd05 and event projection commit 3a2ff68 passed full
  offline CI (49882924406, 49882994305).
- [x] Diagnostic event, GUI recovery label and explicit report version mismatch
  disclosure. Rollback is a separate lifecycle event, not a synthetic sample;
  historical sample-write metrics exclude this separate recovery transaction.
- [x] Exact RC4 candidate 28ac3b7 passed CI/package (49883502111), stopped
  target core 77/77 and experimental 17/17 with unchanged integrity. Live
  settled quorum recovery completed in six seconds; see RC5 follow-up.
- [ ] RC4/RC5 pending-gain recovery on target and 24–48 h soak; settled
  recovery alone does not demonstrate interrupted-probe rollback.
- [x] Separate cumulative recovery rollback accounting via
  `rate_writes.recovery_rollback` (see 1.18 development below). Native fault
  injection remains part of S1.
- [ ] Further bounded warm-start evaluation on real load. Manual recovery must
  still return to configured anchor; only fresh evidence may authorize rate
  retracing. No forced jump to the advisory learned pair.

## RC5 follow-up — reference continuity under sustained demand

- [x] Actual RC4 test 2026-12-16: quorum loss 21:13:10 CET, recovered
  after 6 seconds at 176.8/30, new controller, no broker restart. Reference
  discarded; 561 further samples and still calibrating at 21:23:23 under
  continuous download and IPTV. Journal settled. This was not a pending
  gain rollback and does not prove that new RC4 live path.
- [x] Separate trusted idle reference from transient counter/RTT/quality
  windows. Preserve already calibrated reference across local pre-dispatch
  quorum/timing recovery with exact ownership, source/route and counter
  continuity. Pin accepted vendor generation before pause, including first
  recovery round; refuse retention after a changed/unknown generation or
  counter reset, route absence or changed source. No age-based expiration:
  sustained load and elapsed pause duration alone cannot erase reference.
- [x] Retain only idle reference; no previous counter interval, filtered
  delay, quality history, gain evidence or stale controller request survives.
  Require normal fresh quorum and prime and all existing write guards;
  update rolling reference only from eligible idle full observations.
- [x] Tests for 640 samples under continuous demand, simulated seven-day
  same-epoch quorum pause, timing fault, vendor/counter discontinuities,
  diagnostic projection. Full offline CI passed 49897818083/49897894923.
- [x] Expanded congestion response, idle refresh and pending-gain reference
  retention tests passed full offline CI 49898060090; documentation head
  0da1bda passed CI 49898160951.
- [ ] Final RC5 exact candidate offline/package and stopped target acceptance.
- [ ] Evaluate other verified unchanged lifecycle boundaries and robust
  idle-only replacement of a genuinely shifted reference. No direct cached
  baseline restore across daemon reboot/new route/measurement-source epoch;
  remote path shifts not visible to local route identity remain a limitation.
- [ ] Revisit recovery cooldown policy separately; do not weaken broker gain
  confirmation or write authorization to improve responsiveness.

## RC6 development — bounded persistence and write budget

- [x] Add private, bounded idle-reference checkpoints for verified same-boot,
  same-source, same-route, same-topology and same vendor-generation service
  restarts. Fresh quorum and non-regressed counters required before restoring
  only RTT windows. No restored traffic intervals, quality history or write
  intent. No age-only expiry. Unknown or invalid scope is not reused.
- [x] Initial checkpoint after calibration; subsequent writes at most once per
  30 minutes per uninterrupted epoch and only with at least 15 additional
  eligible idle observations and >=1 ms percentile change or a newly ready
  target. No write on stable continuous load. Explicit reference invalidation
  removes the old checkpoint; normal retirement retains it. Storage errors
  disable advisory persistence. New vendor generation conservatively disables
  checkpointing in the current policy until a new policy/service epoch.
- [x] Coalesce positive learned-rate changes in RAM for five minutes; keep
  lowering/revocation durable immediately. Existing advice validity/age and
  independent gain evidence remain unchanged.
- [x] Keep minute recent history; batch five archive records into one durable
  per-day rewrite without altering aggregation. At most four buffered records
  may be lost from the long archive on exit; recent history is independent.
- [x] Keep supervisor freshness at 10 s in isolated runtime, but durably sync
  unchanged running/waiting status only every five minutes; every phase or
  identity change is still durable. The generic ephemeral publication path
  still rejects status and journal paths.
- [ ] Complete combined RC6 CI and package/stopped target acceptance before
  freezing candidate. Test actual service restart and same-scope reuse on
  OPNsense; no native live write authority is granted by checkpoint state.
- [ ] Re-enable persistent reference checkpoints after verified new generation
  only after genuinely fresh idle reference in that generation. Reboot/source
  changes and unobservable remote path changes remain conservative limits.
- [ ] Evaluate actual disk I/O (filesystem/hypervisor counters), not just
  application writes. Live metrics and heartbeat remain atomic non-fsync
  publications at existing cadence; availability remains minute-level;
  safety-critical recovery/binding/install receipts stay synchronous. Consider
  availability batching and live publication storage separately with tests.

## RC6 development — midnight vendor reload incident (2026-12-17)

- [x] Investigate repeated midnight stops: RC5 `native_backend/unclassified_fault` at 00:00:03 CET, then unresolved recovery; live rate pair later returned to the original configured pair while the receipt still authorized the adapted pair. The later rules.debug timestamp and ACME activity corroborate maintenance but do not identify the initiating call.
- [x] Inspect OPNsense stable/26.7 `src/etc/inc/filter.inc` and `src/opnsense/mvc/app/library/OPNsense/Core/FileObject.php`: firewall reload opens the vendor lock with mode 0600 and FileObject calls chmod before acquiring LOCK_EX. This creates a plausible ctime-only race while a shared lease is held. The RC5 fault map classified replaced/unsafe locks but not `Vendor generation changed under shared lock`.
- [x] Treat only ctime-only drift at shared-lease exit as nonfatal; independently validate the same protected inode, regular file, ownership, permissions and link count; retain the complete five-field stamp so the next cycle still detects/reconciles ctime drift. Size/mtime drift, unsafe metadata, inode replacement and unresolved writes remain fail-closed. No new read of firewall rule contents, no new write authority.
- [x] Add deterministic ctime-boundary and real chmod/flock ordering regressions, content/metadata/inode refusal tests, and fixed diagnostic codes without raw exception text.
- [ ] Verify on the actual FreeBSD/OPNsense appliance, including a scheduled maintenance window and controlled reload under load with independent console access. Confirm exact initiating action from configd/cron and distinguish ctime race from other backend failures. Do not disable ACME/QFeeds or forcibly restore/delete an unmatched journal.
- [ ] Further evaluate missing/busy/replaced vendor lock handling at pre-dispatch settled boundaries; inode replacement and changes during a live lease remain fail-closed pending a separately verified ownership protocol.
- [ ] Profile native command counts (route/ipfw/ifconfig), counter reset handling and GUI WAN RX labels. Do not coalesce independent pre-write/post-write proof or critical recovery journal durability.

- [x] Later operator logs explicitly show `Reloading filter` at 00:00:02 CET,
  one second before the RC5 fault. Stopped recovery review verified exact
  route, UUID/native identity and configured initial pair with a different
  settled authorized pair (`external_reset`). This supports the reload
  hypothesis, not proof of the specific ctime exception or initiating job.
- [ ] Freeze and verify the RC6 test candidate: package gate, stopped acceptance,
  explicit reviewed receipt retirement, controlled install, next scheduled reload.


## RC8 — operating rate continuity (2026-12-21)

- [x] Diagnose RC7: the nightly reload completed in 130 s without exiting,
  but the runtime remained on the configured 155/30 pair and later revoked
  the previously confirmed 190.568 Mbit/s download advice after an
  inconclusive trial. Directional load switching must not erase good data.
- [x] Keep a distinct root-private, exact-scope settled operating rate
  checkpoint; coalesce positive changes, flush on settled boundaries and
  persist real decreases promptly. No trial rates or historical log replay.
- [x] Guard startup/verified reload resume on fresh clean full RTT readiness,
  exact scope, age, native identity and quorum; reap worker and journal
  each direction independently with original configured recovery anchor.
- [x] Add virtual regression cases for idle resume, no-reference wait, scope
  mismatch, expiry, partial write/stop, counter/history rebase and real
  reload checkpoint continuity.
- [ ] Native target exact-commit acceptance; confirm idle restart recovery
  and next overnight filter reload restores the saved operating limits
  without saturated traffic. Test full reboot with fresh idle RTT reference,
  changed WAN identity, storage failure, and intentional config changes.
- [ ] Observe extended real traffic, actual disk writes and CPU; no
  stable publication before controlled native validation.


## RC11 — readiness under load and persistent rate promotion

- [x] Distinguish stale coherent evidence, defer startup rate restoration before
  any durable prepare, and bound read-only rotation/replacement retries. Do
  not retry an uncertain prepare/write/readback or accept a stale proof.
- [x] Fixed sanitized fault location/type and timing reason; virtual tests of
  both pre-prepare deferrals and terminal post-prepare expiry.
- [x] Source-only stopped exact-scope rate promotion preview and token-confirmed
  native model save; no automatic reload/start, no runtime XML writes.
- [ ] FreeBSD target acceptance, real memory-pressure/reboot/reload soak; capture
  fault location if any remaining interruption. System OOM can kill the entire
  service and cannot be fixed by retrying an in-process read.
- [ ] Test explicit promotion and manual Apply, native validation/history,
  interruption recovery and changed-anchor restart. Then consider a separately
  opt-in automatic promotion on clean stop or infrequent stable checkpoints,
  including crash consistency and config lock ordering. Never save each sample.

## RC12 — transaction readiness and reconciliation

- [x] Reconcile a proven undispatched prepare on coherent evidence expiry; preserve exact prior gain marker, consume sequence, retire worker, fresh quorum recovery.
- [x] Retry only readback after successful dispatch, refresh settlement proof, and report a fixed transaction stage on terminal fault.
- [x] Virtual regression coverage for expired rollback including a second expiry during paused recovery, stale upward prepare, readback/settlement delay, changed receipt/route/lease and ambiguous native dispatch.
- [x] RC12 native exact-commit acceptance: 82 checks, 1136 tests, unchanged integrity; initial live startup restored 204.1/31.7 in 9 seconds.
- [ ] RC12 24–48 h soak including midnight reload, overlapping downloads/uploads, restart and memory pressure.
- [ ] Explicit persistent promotion on target, then opt-in infrequent automatic promotion only after proving lock ordering, native Apply semantics and crash consistency.


## 1.18 development (separate from RC12 target soak)

- [x] Coalesce unchanged continuous live metrics to a two-second target cadence;
  immediate important transitions, unchanged heartbeat and regulation cadence.
- [x] Account separately for sample, operating-resume and recovery rollback
  writes; expose successful metrics replacements and interval deltas.
- [x] Flush the bounded archive tail only on verified clean completion.
- [ ] Native A/B interval comparison at matched load; inspect successful
  replacement counts, sample cadence and CPU (replacement counts are not disk I/O).
- [ ] Native test of clean-stop archive flush and injected recovery rollback.
- [x] Durable pre-save operating promotion receipt; block start and upgrades,
  independent stopped reconciliation for original or promoted anchor,
  redacted Settings and trial report diagnostics, no retry after dispatch.
- [ ] Native persistent operating-rate promotion, manual Apply and exact-anchor
  reconciliation (including interrupted native save and rule-ID verification).
- [x] Add one-shot automatic selection after a verified clean stop and a durable daily attempt budget.
- [ ] Verify on a disposable target before enabling any scheduled saves. Check
  target model save, Apply and crash consistency.
- [ ] Release only after reviewed source, independent CI and sustained target soak.

- [x] Opt-in GUI and explicit service Stop integration with session recheck.
- [ ] Verify GUI/configd timeout, CLI stop, faststop and installer exclusions on FreeBSD.
- [x] Add separate Stop Apply consent, ordered configctl calls and verified completion.
- [ ] Exercise nested configd calls, partial template generation, timeouts and readback after IPFW reload on disposable OPNsense.

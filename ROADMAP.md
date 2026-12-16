# AdaptiveSQM roadmap

Goal: a safe, portable, high-throughput adaptive SQM service for OPNsense. The default profile remains Performance (+30 ms excess RTT); user choice ranges from +5 to +60 ms. Dates and version assignments are indicative, not commitments. Checkboxes describe implementation or verification explicitly.

## Implemented in the release candidates

- [x] Asymmetric rate control, corroborated RTT, spike filtering, independent direction backoff and probe rollback.
- [x] Automatic rate floors and optional explicit rate bounds.
- [x] Supervised service, autostart, recovery journal, classified WAN reconnect, persistent calibration cache.
- [x] Version-aware installer, preserve configuration, runtime status, log throttling and newsyslog policy.
- [x] Four latency profiles with a backward-compatible default (RC3).
- [x] Automated, test-gated release packaging with ZIP/tar.gz and SHA-256 manifest.

## P0 — Security acceptance (required before production recommendation)

See [security model and native acceptance matrix](docs/security.md).

- [x] Experimental strict broker request policy and isolated UID/GID/IPC/Capsicum fixture; harden current rc Python startup and supervisor child environments (development; native fixture/runtime acceptance pending; no broker deployment).
- [x] Native isolated UID/GID/IPC/Capsicum fixture: all 12 original checks passed on one appliance; configd socket write permission observed, not command authorization. Require Capsicum for separated worker.
- [x] Experimental bounded framed socketpair transport and trusted transaction coordinator, synthetic backend tests; extended native fixture verifies named Unix socket denial, unpassed descriptor closure and synthetic broker roundtrip (native retest pending, no live writes).
- [x] Extended native Capsicum/IPC fixture all 17 checks passed on one appliance, including named Unix socket denial and descriptor exclusion (synthetic only).
- [x] Experimental durable single-write broker receipt, exclusive lock, strict file checks, read-only uncertainty classification and abrupt-exit test; native synthetic receipt retest pending. Session rollback and actual writer integration remain open.
- [x] Native durable synthetic receipt fixture: all 19 checks passed on one appliance, no live write or power-loss validation.
- [x] Experimental read-only native evidence adapter with source/route/quorum/identity bracketing and integer rate validation; bounded binding reader and process-local hard resource-limit fixture (development; native retest pending).
- [x] Native independent read-only evidence and resource-limit fixture: 25 isolation and six evidence checks passed on one appliance.
- [x] Experimental sandboxed exact-controller synthetic replay and parity regression tests (native acceptance pending; no live shadow or production worker).
- [x] Native isolated synthetic controller replay: seven cases, 83 matched samples, eight proposals, max observed roundtrip 0.420 ms (one appliance; not a production benchmark).
- [x] Extract shared pure computation module and integrate transactional installation/package validation; read-only live published telemetry parity fixture (development; native retest pending, sparse observations).
- [x] Native pure-module replay (83/83) and sparse live telemetry parity (5/5) passed; observed max exchange 0.527 ms, not a live write/throughput benchmark.
- [x] Experimental full-cycle sample/proposal/verified acknowledgement channel, quorum and pending-worker-loss guards, durable virtual broker bridge and alternate account-database fixture (native retest pending; no installed worker, real writer or account migration).
- [x] Native full-cycle channel acceptance at ad5b2f1: all nine cases matched, 95 completed trace samples, nine durable virtual commits, max observed exchange/virtual commit 4.126 ms; alternate account database all eight checks passed (one appliance, no live writes or account changes).
- [x] Experimental native lost-acknowledgement and expired-durable-prepare fault scenarios; recheck evidence age after journal preparation before allowing a write (native retest pending).
- [x] Native a994944: all eight broker IPC unit tests and all eleven channel cases passed, including completed-write ACK loss and expired durable prepare; maximum reported exchange/virtual commit 6.267 ms (one appliance; no real writes).
- [x] Experimental durable dedicated identity ownership record, unique per-plan account marker, locked descriptor-relative receipt store and conservative interrupted provisioning classification; alternate FreeBSD database lifecycle fixture (native acceptance pending; no live account or installer changes).
- [x] Native 882d9e8: ten identity unit tests and all eighteen alternate database ownership lifecycle checks passed, with real account databases unchanged.
- [x] Experimental shared provisioning coordinator, safe retry classification and explicit read-only installer identity preview; extended alternate-database and read-only preview regression tests (native retest pending; no live account writer or service launch).
- [x] Native d916c9a: sixteen identity unit tests, twenty-two alternate database checks and live read-only installer identity check passed; service identity absent on the tested appliance.
- [x] Experimental opt-in native account provisioning adapter with installer lock, fixed commands, local/NSS/configuration checks and allocation preview (native command fixture and stronger preflight pending; do not activate on production yet).
- [x] Native 98aa240: all 23 identity unit tests and 26 alternate database checks passed, including fixed native command arguments; real account files unchanged. Stronger live identity preflight failed closed at account_sources_and_allocation.
- [x] Diagnose and resolve native identity source validation failure: native af92b1b confirmed documented wwwonly:wheel mode 0640 and successful read-only allocation (1998 on this appliance).
- [x] Native 57c43a8: nine identity-system tests passed; redacted live preflight isolated refusal to config_read:owner_mismatch.
- [x] Scoped config.xml ownership compatibility for root:wheel or locally and NSS-corroborated wwwonly:wheel, preserving other file guards; native retest pending.
- [x] Native af92b1b: eleven identity system tests passed; config owner wwwonly UID 789, wheel GID 0, mode 0640; preflight absent with candidate UID/GID 1998. No live mutation.
- [x] Experimental native backend shares existing lifecycle locks, verified writer and recovery.json; conservative pending-increase handling and fault/lease fixtures (native retest pending; no production entrypoint).
- [x] RC4 candidate preparation: release identity CLI is read-only, explicit live provisioning refused before locks; isolated backend remains uninstalled. Native candidate upgrade/integrity acceptance pending.
- [x] Reusable finite worker launcher with trusted per-session rates/bounds/profile thresholds, Capsicum, UID/GID drop and explicit resource limits; native custom-settings parity and detected worker-loss tests (development, native retest pending).
- [x] Native 99637d6: 5/5 worker runtime, 10/10 broker IPC, 9/9 controller channel and 12/12 native channel cases passed including custom settings; synthetic exchange/virtual commit maximum 5.975 ms.
- [x] Independent broker gain guard with bounded trusted pre/post measurements, temporal spread, demand, latency and quality checks; verify durable recovery marker before clearing. Native virtual-writer retest pending; trusted live sample collector integration remains open.
- [x] Native 3dfb13d: all 20 native-backend and 10 broker IPC tests passed; CI passed.
- [x] Trusted counter/RTT collection and bounded cycle link isolated controller, independent gain guard, native transaction and sanitized local projection. Full-cycle virtual-kernel tests and read-only live collector diagnostic; native acceptance and performance pending. No service activation.
- [x] Native dd95931: 13/13 regulation cycle, 20/20 backend and 3/3 native complete virtual-write cycles (96 samples); live read-only collector 20/20, maximum 326.422 ms, 1 baseline-ready and 16 quality samples.
- [x] Bounded trusted session driver, guarded clean restoration with existing recovery implementation, inherited supervisor lock verification and existing writer lock. Native lifecycle fixture pending; no production entrypoint.
- [x] Native 2682f03: 12/12 lifecycle, 20/20 backend and 4/4 native session lifecycle scenarios passed; RC4 health ready.
- [x] Source-only supervisor handoff and reserved installed-only broker entry, effective settings validation, dedicated owned identity lease and trusted private telemetry projection. Offline/native adapter tests pending; no installer activation or main-loop switch.
- [x] Native 8ab9d6e: 12/12 supervised runtime, 12/12 session lifecycle and 12/12 identity system tests; read-only identity absent and RC4 ready; CI passed.
- [x] Dormant isolated runtime deployment in existing atomic installer, generated SHA-256 bundle manifest and fixed verified-source loader; broker-only projection to existing overview field names. Native install-plan and regression validation pending; no activation, account creation or GUI reader switch.
- [x] Offline e89d6d3 passed; native installer/bundle tests pending operator availability.
- [x] Isolated session-selected health/overview/export reader, existing bounded history/archive publisher, complete pinned bundle import and reserved supervisor monitor with bounded watchdog and no fallback; integration tests added. Production main-loop selection still disabled.
- [x] Offline 97401ed passed; native tests postponed.
- [x] Exact legacy-to-UUID migration preview and reserved stopped commit, bounded residual UID/GID ownership audit and native read-only migration review. No live mutation or activation; full ownership/ACL review and native validation pending.
- [x] Final migration commit 27e4ea6 passed offline CI; native preview remains deferred.
- [x] Planned multi-worker rotation under one bounded broker/writer lease, quiescent journal verification, uninterrupted trusted baseline and global telemetry sequence, conservative cooldown after replacement. Native rotation fixture and remaining continuous-runtime gates pending.
- [x] Offline c227835 rotating runtime integration passed; native rotation fixtures deferred.
- [x] Reuse only parsed configured IDs and persistent shaper projection of freshly verified unchanged XML; retain full local/NSS checks, native snapshots, route and writer guards. Add probe-free CPU/wall benchmark and collector command counts; native performance validation pending.
- [x] Offline 809887d optimization CI passed; native profiling deferred.
- [x] Explicit continuous broker mode (null total sample budget), finite rotating workers, watchdog/no-restart fault semantics and bounded exact telemetry counters. Accelerated multi-day monitor and continuous rotation tests passed offline; native activation and soak acceptance pending.
- [x] Combined reviewed stopped binding/identity coordinator with guarded account callbacks, eight passing offline migration tests; not exposed for mutation.
- [x] Consolidated native non-deployment acceptance runner and [RC5 release gate](docs/rc5-acceptance.md); freeze scope. Native tests, controlled migration and production selection still pending.
- [x] Explicit stopped migration CLI through installed pinned bundle and opt-in supervisor/rc isolated selection (legacy default), no fallback; offline integration tests added, installed native acceptance pending.
- [ ] P0 privilege separation: dedicated non-login service UID/GID, unprivileged regulation and telemetry worker, narrow root-only shaper broker with independently verified binding/rate/route/journal guards, separate trusted state and untrusted telemetry, no unrestricted sudo/configd access, automatic safe account/state migration through install.sh, native negative authorization and crash/latency tests. See [privilege separation design](docs/privilege-separation.md).

- [x] Offline regression checks for exact ACL sets, fixed commands, request validation, write-method restrictions, global read-only guard, file/lock safety and redacted telemetry (1.14.0; mocked PHP boundary, not native auth).
- [ ] Native authentication, direct API authorization, least privilege, global read-only and session CSRF tests with separate test accounts.
- [ ] Native injection/XSS, malformed requests, path/symlink and configuration integrity tests.
- [ ] Native resource exhaustion, concurrent requests, log/archive retention and failure/recovery tests.
- [x] Implement operator-only read-only native firewall integrity snapshot/diff tool and offline fixture tests (1.15.1; native output formats and capture still unverified).
- [x] Bound integrity command output during capture and reject unsafe snapshot inputs, with fixed-section failure reporting (development; offline tests; native capture pending).
- [x] Native RC2 to RC3 before/after integrity comparison: no changed, added or removed fingerprints; all eight smoke checks passed (one appliance; subsequent no-copy installer retry completed successfully; transient changes not covered).
- [ ] Repeat native firewall/NAT, route, listener and unrelated configuration comparison for fresh installation, setup, recovery and further upgrades. Independently verify shaper ownership and PF tables.
- [x] Full commit-pinned workflow actions, Bandit high-severity gate, configd command contract, and GitHub artifact provenance workflow (1.15.0; publication/verification must pass).
- [x] Add version-pinned Gitleaks history scan to CI and release security jobs with redaction (1.15.1; CI and publication gates).
- [ ] PHP security analysis, fully hash-locked scanner dependencies, package signing, independent supply-chain review and private vulnerability disclosure workflow.
- [ ] Independent security review and fix all critical/high findings before production recommendation.

## P0 — Outstanding production validation after 1.0.0

- [x] Implement short-outage two-cycle recovery gate, route-bracketed startup/recovery quorum, durable interrupted upward-probe recovery, and reject changed scheduler identity even after WAN route change (development; offline tests added).
- [x] Harden recovery journal reads (bounded private files, duplicate keys and invalid numeric fields), reject unexpected live rates even after route change, and enforce configured bounds before interrupted-probe rollback (development; offline tests added).
- [ ] Verify WAN loss and return, including PPPoE address change, with independent console access; no writes during missing quorum and no replay of stale rates. Validate both legacy and explicit UUID bindings and fault paths.
- [ ] Verify same-route shaper reload handling, unexpected external edits, partial writes, recovery journal and watchdog on native FreeBSD. Never overwrite an unrelated shaper.
- [x] Add cumulative state-based core upgrades, same-version file repair, exclusive backups, pending receipt and automatic verified rollback on installer retry (development; offline tests; native interruption validation pending).
- [x] Combine core, owned GUI files, GUI ownership manifest and installed-version metadata in one verified file transaction; auto-recover interrupted file copies repair owned UI permissions and retain manifest-bound pending configd activation for automatic retry (development; offline tests; native configd activation and power-loss validation pending).
- [x] Recover installed version from validated metadata when controller is missing; reject ambiguous remnants rather than applying fresh defaults (development; offline tests).
- [x] Add local worker readiness diagnostic and bounded post-install readiness report, separate from daemon start (RC2; native normal upgrade readiness report and standalone health passed on one PPPoE appliance).
- [x] Serialize cooperating mutating installer invocations across lifecycle; preserve normal-upgrade restart intent in a private version/configuration-bound receipt and complete on verified retry or cancel explicitly while stopped (development; offline tests; native isolated shell lock inheritance and same-version no-copy resume after startup timeout passed; power-loss, interrupted copy and full lifecycle serialization pending).
- [x] Prevent managed-start inherited-output-pipe timeout using detached stdio and regression tests (development; hypothesis based on RC3 native timeout despite ready worker; native retest pending).
- [ ] Verify boot, clean shutdown, service stop/start and upgrade recovery; observe service state and fallback rates. RC1–1.3.0 native upgrade, clean service stop/start, fallback restoration and baseline cache reuse have been observed; Native 1.15.1 → 1.16.0-rc1 upgrade and configd activation also reported successful, with retained active settings and ready worker. Reboot and fault recovery remain open.
- [x] Add opt-in backup preview and pruning, retain five newest recognized timestamp groups and all recent groups, block pending recovery and reject unsafe files (development; offline tests; native acceptance pending).
- [ ] Verify real log rotation and daemon reopen; bounded log retention including old trial logs (explicit opt-in for deletion).
- [ ] Run a 24–72 hour soak with ordinary traffic, short/long congestion, bidirectional load and a real successful reduction. Native severe-upload reduction observed in RC4 (41 to 34.9 Mbps); effect under continuing load still unverified. Track throughput, P95/P99 excess RTT, loss, CPU, memory and write frequency.
- [x] Fresh verified default observe-only; privileged installer path/backup preflight with negative tests (1.15.0; native validation pending).
- [x] Add operator-only native smoke checks for service health, existing configd read actions, rc fingerprint readability and isolated actual shell lock inheritance (RC3; offline harness tests and all eight native smoke checks passed on one appliance running RC2).
- [ ] Add native FreeBSD integration tests and CI where feasible; retain offline unit tests and sanitized fixtures. Review rollback failure paths and verify fresh install and preflight on native filesystem.

## P1 — Portability and control (next release candidates / 1.x)

- [x] Read-only live shaper inventory: report rules, queue/scheduler mappings, rule UUID hints, readiness and missing/ambiguous setup (1.1.0; native PPPoE inventory passed).
- [x] Read-only persistent pipe/queue/rule UUID relationship inspection and corroboration against the existing named live shaper (1.1.0, native PPPoE verification passed). Numeric IDs remain ephemeral.
- [x] Preview explicit rule UUID selection with arbitrary queue descriptions and candidate enumeration; reject shared targets, ambiguous mappings and potentially overlapping live rules (1.2.0; native default setup candidate enumeration passed; explicit arbitrary pair pending).
- [x] Explicitly persist verified six-UUID selection while stopped; use it in supervisor, worker, snapshot and journal checks (1.2.0 implementation; native validation pending). Preview alone never authorizes writes.
- [x] Read-only initial setup preview: compare persistent and runtime inventory; propose creation only when both explicitly empty, require safe starting rates, flag conflicts/unknown state (1.1.0; existing-pair preview passed on native PPPoE; empty/conflict cases remain offline-only).
- [x] Creation preview with explicit initial rates, empty-shaper checks, exact disabled object payloads and stale-plan confirmation token (1.3.0; offline tests).
- [ ] Complete first-run planner with broader interface mapping, rule-order analysis and confirmation UI.
- [x] Experimental native model staging: create two disabled FQ-CoDel pipes, queues and rules only after conservative conflict checks, validate under native config lock and record a receipt (1.3.0; PHP lint and mocked tests, native staging unverified).
- [x] Guarded persistent activation and explicit pre-finalization disable, full-model fingerprint, receipt status, live verification and binding finalization (1.4.0; offline tests, native verification pending). Block active startup with incomplete receipts.
- [x] Reconcile interrupted staged enable/disable against exact model fingerprint, verified runtime and stable config without repeating native writes (development; offline tests).
- [x] Explicitly cancel an interrupted pending creation only if original config bytes, creation token and verified empty runtime are unchanged; no object deletion (development; offline tests).
- [ ] Complete provisioning: automatic verified reconfigure, rollback of live configuration, uncertain creation with changed native objects, native end-to-end validation. Never auto-create from missing runtime objects alone.
- [x] Fresh installer leaves service and autostart disabled when setup checks fail (1.3.0; native fresh-install verification pending); upgrades preserve existing settings.
- [x] Show receipt-only setup review and retained recovery journal in management GUI; stop success remains distinct from recovery completion (development; offline tests).
- [x] Distinguish verified empty supported persistent/live setup from transient WAN/shaper readiness after timeout (development; offline tests, native validation pending).

- [x] Discover a single WAN from unanimous probe routes and the dedicated rule pair; explicit override and rejection of ambiguous probe routes (RC4, implementation/offline tests). Native PPPoE discovery and doctor have passed; broader interface and policy-routing validation remains open.
- [x] Classify verified shaper changes (scheduler IDs, signatures or rates) without weakening ownership checks (development; offline tests).
- [x] Add explicit stopped reload handoff for unchanged dedicated configuration: pin full config, UUID relationships, rates, route/quorum and live signatures; hold starts and mutations until verification (development; offline tests).
- [ ] Safely rediscover after a legitimate OPNsense shaper reload; authenticate the reload origin and distinguish it from an external edit or uncertain write.
- [x] Add passive sustained delivered-throughput evidence with latest/best five-cycle median, age and sample-block count, separated from configured rates (development; advisory, native validation pending).
- [x] Add optional scheduler-local aggregate queue gauges and counter deltas from existing snapshots, and advisory sustained throughput decline detection (development; offline tests; native RC1 PPPoE parsed both directions, loaded/reset semantics pending).
- [x] Preserve original auto-floor anchor across same-route reconnect, validate bounded baseline cache, and seed only independently corroborated RTT targets (development; offline tests).
- [ ] Estimate physical bottleneck capacity using verified demand/queue evidence; validate passive evidence on native variable-capacity links before using it as a control input.
- [x] Instrument worker/child CPU time and subprocess attempts; optional passive snapshot interval 1–5 seconds, default 1; keep pre/post-write verification (1.5.0; native idle command reduction verified; longer 3-second runs measured about 2.9% of one CPU core; comparative and loaded benchmarks pending).
- [ ] Benchmark passive interval changes on native FreeBSD and select a measured default; retain guard checks.
- [x] Configurable three IPv4 probe targets with route validation, cache identity and journal target pinning (1.5.0; native custom-target test pending).
- [x] Observe bounded probe non-response and same-target successive RTT variation (1.11.0; offline tests, not a control input).
- [x] Implement conservative five-cycle probe-quality gate for increases and rollback of unstable upward probes after quorum returns (development branch; native validation pending).
- [x] Implement bounded per-direction adaptive upward step multiplier based on probe outcomes; never exceed prior step ceiling (development; offline tests, native tuning pending).
- [ ] Broader probe policy, validated data-loss attribution and loss-aware reductions; native loaded validation of the quality gate.
- [x] Add deterministic offline controller comparison for healthy, single/rotating probe failure, quorum outage, upload congestion, mixed congestion and low-speed scenarios (development branch).
- [x] Compare both directions' demand during reduction feedback and pause repeated cuts after inconclusive mixed-load feedback (development; offline tests added).
- [ ] Better mixed-direction congestion attribution, packet loss evidence, and native low-speed/variable-capacity tests. Preserve safeguards against runaway reductions.
- [x] Expose per-direction committed write counts and observed probe/reduction outcomes, and verify route after every active regulation write (development; offline tests, native validation pending).
- [ ] Compare static FQ-CoDel and AdaptiveSQM under repeatable stable and changing capacity, asymmetric and mixed load, with goodput, P95/P99 excess RTT, loss, CPU and verified write counts. Keep the responsive adaptive controller as the default active strategy; do not impose a daily update cadence or globally slow it for DSL. Consider an optional stable-link strategy only after evidence supports it; maintain fast congestion response and separate measurement cadence from write policy.
- [ ] Verify native Dummynet queue state, packet loss and connection behavior across bandwidth-only reconfiguration. Check whether a write disturbs FQ-CoDel internal state even when the scheduler signature remains unchanged.
- [x] Read-only preflight/doctor CLI and service command (RC4, implementation/offline tests).
- [x] Add stopped verified file uninstall with backups, interrupted removal recovery, and preserved settings, history, binding and shaper objects through install.sh (development; offline tests; native configd acceptance pending).
- [x] Add explicit read-only stable/RC update discovery with bounded TLS request, fixed GitHub API host, validated published assets and shared installer version ordering (RC2; offline tests and native successful stable/candidate HTTPS discovery; native failure paths pending).
- [ ] Optional scheduled update notification (opt-in; no background request by default), further CLI configuration/status commands and explicit verified rollback to earlier released version. Never fetch and execute unreviewed updates automatically.

## P2 — Observability and native OPNsense integration (1.x)

- [x] Local JSON metrics snapshot and Prometheus text export with timestamp, session freshness, quorum, rate/RTT/capacity and overhead counters (1.5.0; native JSON and Prometheus output verified; no network listener).
- [x] Bounded local history with approximately one sample/minute and read-only JSON query (1.6.0; native PPPoE history sample and one-minute persistence verified).
- [x] Preserve short load bursts in minute-window mean/peak traffic, transient verified limit bounds and RTT maxima without increasing history publication frequency (1.12.0; offline regression tests, native verification pending).
- [x] Multi-resolution history for 24 hours, 7 days and 30 days; preserve weighted means, peaks and limit extrema, bounded daily archive and native range selector (1.13.0; offline tests, native retention/overhead pending).
- [x] Optional local InfluxDB line protocol export and Telegraf exec example (1.13.0; offline format tests, actual ingestion pending).
- [x] Grafana example dashboard for the Prometheus export (1.6.0; live import unverified).
- [x] Add worker quorum episode durations and supervisor reconnect wait statistics with fresh read-only waiting status (development; session-local, native validation pending).
- [x] Persist seven-day sampled availability evidence across supervisor restarts with unknown gaps and scope reset, plus fixed WAN/readiness diagnostic reasons (development; offline tests, native validation pending).
- [ ] Distinguish physical WAN state from remote probe failure; longer sanitized reproducible CPU and loaded benchmarks.
- [x] Read-only configd overview action, MVC/API controller, scoped ACL and menu definition (1.7.0; native configd and administrator API verified; non-admin ACL tests pending).
- [x] Integrate UI into standard installer, migrate exact legacy files and move menu to Services (1.8.0–1.9.0; native integrated upgrade and rendering confirmed; 1.9.1 removes separate installer and corrects MVC cache invalidation; menu visibility confirmed by native cache removal).
- [x] Fixed configd service start/stop/restart and separate management ACL; stopped-only validated rc settings editor, revision check and recovery/lock guards (1.10.0; native verification pending).
- [x] Read-only diagnostics and setup preview, bounded event log with filters, separate diagnostics ACL and native page-header service controls (1.11.0; native configd doctor, setup preview and structured event output confirmed; GUI and non-admin ACL verification pending).
- [x] Compact default overview with three principal graphs, collapsible diagnostics and advanced graphs/table (1.14.0; native layout verification pending).
- [x] Prepare non-deployed MVC settings schema/class and root-only read-only migration plan with source revisions and blockers (development; offline tests).
- [x] Add strict twelve-field MVC reverse validation, round-trip equivalence check and lexical field masks; refuse custom local rc options and ambiguous XML (development; offline tests; no source cutover).
- [ ] Native persistent MVC settings model and config backup integration; validate candidate model, implement automatic installer-driven transactional source cutover/rollback, restore-safe behavior and migration of binding/receipts without duplicate sources; no intermediate-version or manual migration requirement for standard upgrades.
- [x] Initial native read-only overview with live metrics, RTT graph and history; opt-in deployment (1.7.0; native rendering verified).
- [x] Browser-local refresh toggle/interval/manual refresh, time range, traffic/limit graphs, RTT P90 and worker diagnostics (1.9.0; automated browser harness and backend tests, native rendering confirmed; manual control behavior not yet independently verified).
- [x] Native Settings page, OPNsense selectpicker and standard form layout; improved graph time axis and dashboard toolbar (1.10.0; native overview and Settings menu verified, Settings operations pending).
- [ ] Native GUI: first-run setup wizard (use existing or create dedicated shaper, preview, confirm, verify), persistent UUID selectors, overview, profile selector, WAN/rate bounds, live/history graphs, diagnostics and safe enable/disable. Reuse the same validated backend as CLI; no stored API secrets or raw config.xml edits.
- [ ] System-wide native service registration and dashboard widget; upstream service registration uses configd start/stop/restart mappings. Verify generic service API authorization and error propagation before exposing another mutation path.
- [ ] Build, sign and document an installable `os-adaptive-sqm` plugin; test package lifecycle and OPNsense upgrades.

## P3 — Broader network support

- [ ] IPv6 probe and shaper support, with dual-stack route verification and tests.
- [ ] Multi-WAN with independent per-link state and explicit route binding; never apply a measurement from one WAN to another.
- [ ] Validate DSL, cable, fiber, wireless, cellular and satellite on different hardware and bandwidth ranges.

Version 1.0.0 is the first general release, not a certification of production readiness. P0 checks remain required before recommending unattended production use; document reproducible results, resolve critical recovery or ownership bugs, and verify rollback. P1–P3 features can proceed independently unless they expose a safety defect. Do not publish private addresses or raw user logs.


## AdaptiveSQM 2.0 — staged migration to Rust (planned)

Decision: Rust is the preferred long-term implementation language for the
daemon; continue stabilizing 1.x first. Do not start a wholesale rewrite
or change the active runtime solely because the new language is faster in
microbenchmarks. The 1.x code, deterministic fixtures and acceptance
results are the executable reference, not disposable work.

### Entry criteria (decision gate, not a calendar date)

- [ ] Freeze a reproducible 1.x reference commit and document its actual
  behavior, including the native source contracts and all remaining
  limitations. Complete critical ownership/recovery/security acceptance,
  target FreeBSD validation and a sustained soak before any production
  replacement. An offline Rust proof of concept may precede the production
  gate if it does not divert critical 1.x stabilization.
- [ ] Capture matched-load CPU, memory, command-rate and latency
  measurements; separate process-spawn cost from language/runtime cost.
- [ ] Confirm Rust toolchain, supported OPNsense/FreeBSD ABIs, packaging,
  build reproducibility and license/dependency maintenance.
- [ ] Define shared versioned controller/IPC fixtures with deterministic
  inputs, expected decisions, boundary cases and tolerated numeric error.

### 2.0 implementation TODO

- [ ] Safe-Rust controller core first, offline differential replay against
  the Python reference (integer rate units, explicit clock and thresholds).
- [ ] Bounded native FreeBSD adapters: counters, routing/address, ICMP,
  Dummynet and optional passive BPF. Use a narrowly audited unsafe/FFI
  boundary only where required; preserve exact-rate and generation proof.
- [ ] Separate supervisor, privileged broker and unprivileged controller
  processes; bounded IPC, descriptor allowlists, Capsicum and explicit
  resource lifetimes. No new kernel module or worker network privileges.
- [ ] Port recovery, writer exclusion, durable journal, learned advice,
  health and diagnostic contracts; verify interruption at every write
  boundary, clean upgrade/rollback and boot recovery.
- [ ] Keep existing OPNsense PHP/Volt/JS GUI and configd/rc integration;
  maintain migration compatibility, with Python remaining a test tool.
- [ ] Compile outside production firewalls. Evaluate native pkg and
  os-adaptive-sqm plugin packaging, signed reproducible artifacts,
  supported architecture/ABI matrix and rollback.
- [ ] Minimize dependencies; forbid unsafe in pure controller code;
  document and review every unsafe block in platform adapters, fuzz
  bounded parsers, audit dependencies and verify real Capsicum isolation.
- [ ] Compare against 1.x under equivalent traffic; aspirational goals
  below 1% of one CPU core and 20–40 MiB aggregate process RSS are
  hypotheses, not acceptance evidence or performance promises.
- [ ] Release 2.0 only after differential, native, security, migration,
  fault injection and long-running acceptance are independently reviewed.

No Rust runtime has been selected, installed or implemented by this
roadmap entry. 1.x remains the supported development path until the
entry criteria justify moving work to a separate 2.0 branch.

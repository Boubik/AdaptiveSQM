# Compare static and adaptive SQM on real links

The default active controller remains responsive across stable and variable capacity. Do not reduce measurement frequency or impose daily changes globally. Fast reaction and low unnecessary write frequency are separate goals.

## Native test design

Use an isolated FreeBSD/OPNsense appliance with independent console access, a wired client, and a controlled remote test endpoint. Never shape unrelated traffic or intentionally disconnect the production WAN. Record versions, CPU count, access technology, starting limits, profile, configured floors/caps, RTT target selection and link overhead. Establish a clean service stop with verified restoration before switching arms.

Compare A (fixed FQ-CoDel at a measured safe starting rate) and B (the same FQ-CoDel configuration plus active AdaptiveSQM). Run at least three paired trials in alternating order (AB, BA, AB), keeping the initial shaper, endpoint, demand, observation interval and test length identical. Use a separate controlled bottleneck to vary capacity, not the controller-owned shaper. Repeat with realistic stable capacity, abrupt reductions, gradual recovery, asymmetry and bursts. Test idle, upload, download, mixed-direction, competing flows and short load endings; include a low-rate link and a higher-capacity link. Do not claim one synthetic trace proves general performance.

Capture per-arm useful application goodput, P50/P95/P99 loaded RTT and idle RTT, packet loss, RTT variation, verified bandwidth-write count per minute, time to first appropriate reduction and recovery, CPU (worker plus children), and queue evidence if supported. Log faults and rollback outcomes separately. Record missing data rather than filling it with zero. Report paired differences with ranges, not just the best result. Use Flent RRUL or a controlled equivalent for simultaneous traffic and latency measurements; do not use WAN interface counters as application goodput.

## Native bandwidth-only write acceptance

With controlled long-lived TCP and UDP streams, capture Dummynet queue counters/identity and an independent packet trace before, during and after a verified bandwidth change. Measure any packet-loss burst, queue reset, latency spike, retransmission or connection interruption. Repeat a no-write control trial. Do not infer queue preservation solely from the unchanged scheduler configuration signature. Keep captures private and report only aggregate results.

Use the operator integrity audit to compare unrelated firewall policy, NAT, routes, listeners and configuration before and after controlled lifecycle tests. Account separately for expected dynamic changes. Neither the audit nor the replay is a certification.

## Offline coverage

`python3 scripts/replay_controller.py --scenario all` compares the quality gate on/off with deterministic prescribed input, including idle, isolated RTT spike, and sudden upload capacity-loss evidence. It is not a feedback simulation or a benchmark of actual throughput, queue behavior or available line rate. Regression tests require no idle/single-spike writes and a fast first reduction for sustained severe upload evidence. The adaptive step pacing can affect upward probes, but should not delay the severe reduction path. Native measurements are required before claiming improvement or choosing additional strategies.

## First native 1.16.0-rc1 observations (2026-12-13)

Operator-reported native PPPoE upgrade from 1.15.1 succeeded, preserving explicit active/autostart and a 3-second snapshot interval. Configd restarted and the worker reached running. In a quiet 661-second sample: 661 cycles, 1,983 ping attempts, zero missed quorum cycles, zero active writes, 0.4 ms P90 excess RTT over the last 120 seconds, approximately 3% of one CPU core including children. All three baseline targets corroborated cache reuse. Both scheduler directions produced parsed queue gauges and packet deltas with no observed drops in the reported interval. This is a single operator report, not an independent test; counter semantics during load/reconfiguration, native permissions, reboot, outages, crash recovery and comparative performance remain unverified. No production acceptance checkbox is closed by this observation alone.

## Native 1.16.0-rc2 observations (2026-12-13)

Operator-reported upgrade from RC1 to RC2 on the same PPPoE appliance completed with explicit active/autostart and the three-second snapshot interval preserved. The installer reported successful configd activation and observed the worker transition from waiting_wan to ready within the bounded readiness check. A separate `service adaptive_sqm health` returned ready with quorum and baseline readiness. Both explicit HTTPS release checks succeeded: stable selected 1.15.1 (older, no update) and candidate selected 1.16.0-rc2 (same, no update). This verifies the ordinary upgrade and update discovery path on one native appliance, not TLS failure handling, crash recovery, loaded regulation, security acceptance or long-term stability. No raw logs, process identifiers or site-specific network details retained here.

## Native smoke checks (RC3 development)

From the matching source checkout on a running test appliance, run `/usr/local/bin/python3 scripts/native_smoke.py` as root. This checks health, doctor, existing read-only configd actions (overview, settings, events and daily history), safe readability of the three restart-intent rc files, and shell descriptor inheritance using an isolated temporary directory. The script returns only booleans and a fixed note. It does not stop/start services, change installed files, contact GitHub, write shaping limits or perform an intentional outage. A false check requires local investigation; it may reflect a transient readiness issue or an installation without GUI. The subprocess capture has a timeout and output-size validation, not a strict streaming memory limit. This is a native operator smoke check, not a FreeBSD CI runner, privilege/CSRF test or proof of performance/security. Run the existing native_integrity.py snapshot/compare separately before and after a planned upgrade if desired; keep fingerprints local and share only the diff. Changes to dynamic routes/listeners may be legitimate and need interpretation.

## Native RC3 smoke fixture result (2026-12-13)

On the same operator-reported PPPoE appliance with RC2 still running, the RC3 candidate checkout e75c8af passed all eight smoke checks: health, doctor, overview, settings, events, daily history, inherited shell installer lock and restart-intent rc readability. This confirms actual shell descriptor inheritance and lock release for the isolated fixture on one FreeBSD appliance, not simultaneous production upgrades, interrupted installation recovery or the RC3 service startup path. No raw configuration or private fingerprints retained.

## Native integrity capture compatibility (2026-12-13)

Operator-reported FreeBSD capture initially failed because the sockstat output was not accepted by the strict listener parser. The updated helper at 70a7986 passed all eleven diagnostic checks, including listener parsing, PF filter/NAT and anchor commands, IPv4/IPv6 routes, stable configuration and snapshot schema. A subsequent pre-upgrade snapshot exited 0. This validates the capture path on one appliance; the exact originally rejected row shape was not independently collected. Before/after integrity comparison, transient changes, PF table contents and full lifecycle/security acceptance remain open. Only the sanitized diagnostic result and exit status were recorded.

## Native RC2 to RC3 integrity comparison (2026-12-13)

The operator reported a successful file transaction and healthy RC3 worker, but the managed `onestart` subprocess timed out after 45 seconds before GUI activation and restart-intent completion. Both integrity captures using helper 70a7986 succeeded; their comparison had no added, changed or removed fingerprints. All eight native smoke checks also passed with RC3 running. This demonstrates unchanged inspected state across the observed upgrade, not a fully completed installer lifecycle or absence of transient changes. The leading timeout hypothesis is inherited daemon output pipes; the development fix routes managed start stdio to DEVNULL and retains bounded exit/status checks, with a synthetic subprocess regression test. Native confirmation of the fix remains pending.

### Native RC3 same-version resume completion

The operator subsequently ran the exact RC3 installer preflight, which reported zero changed files and matching installed/source versions. A normal retry completed configd activation and reported successful interrupted-upgrade completion; no service stop or new file transaction was reported. The post-install and standalone health checks both returned ready. This confirms the normal same-version, no-copy resume path after the observed start-command timeout on one appliance. It does not confirm recovery after power loss or during file replacement, nor the detached-stdio fix for the original timeout. No raw configuration, fingerprints or private operational details retained.

## Native privilege-drop fixture acceptance (2026-12-13)

Operator reported all 12 checks passed with the fixture in checkout 262f8d9: permanent UID/GID drop, no additional groups, denied root regain, protected fixture file and directory, private inherited IPC, Capsicum entry and pathname-open denial. Observations: no read access to config.xml, no write access to installed program directory, write permission on configd socket. No connection to configd or privilege escalation attempted. RC3 production runtime unchanged. Extended synthetic broker and named Unix socket isolation checks require native retest.

## Extended native sandbox and IPC acceptance (2026-12-13)

Operator reported all 17 checks true for checkout 96c52a3, including named Unix socket connection denial in Capsicum, parent-observed single baseline connection, excluded inheritable descriptor, actual framed IPC and synthetic commit. No real configd connection or shaper write. The subsequent durable receipt fixture is a separate development step; power loss, production writer integration and full process isolation remain open.

## Native durable broker receipt fixture (2026-12-13)

Operator reported all 19 checks passed at a11957c, including durable receipt reopen and verified removal after the synthetic commit. Existing service unchanged; no native kernel writes, no real configd connection, no power-loss claim. New read-only native evidence adapter and process-local resource-limit fixture require separate native acceptance.

## Native independent evidence and resource-limit fixture (2026-12-13)

Operator reported all 25 isolation checks and six independent native evidence checks passed at de3ac90, including hard process resource limits and refusal to raise a hard limit. Live evidence included trusted local settings, interface, source fingerprint, route-bracketed shaper and quorum evidence, and rate bounds. Existing RC3 remains unchanged. No native writer, effective rc settings verification or production worker acceptance. New sandboxed synthetic controller replay requires native acceptance.

## Native sandboxed synthetic controller replay (2026-12-13)

Operator reported all seven cases matched at 8c50f9b: 83 samples, eight decisions and maximum observed roundtrip 0.420 ms. No actual rate writes. Subsequently moved unchanged computation definitions to a standalone module and added a five-sample read-only live telemetry parity fixture; native retest pending. Published telemetry is sparse and does not reproduce the live controller's internal state or actual decisions.


## Native pure controller replay and sparse live telemetry (2026-12-13)

Operator reported checkout f809399 passed all seven replay cases (83 samples, eight proposals, max observed roundtrip 0.382 ms) and five of five live telemetry parity samples (five resets, zero proposals, max observed roundtrip 0.527 ms). Sparse publication gaps prevented continuous evidence, so no proof of active controller decision parity under load. The new full-cycle two-phase controller/broker fixture and alternate account database fixture require separate native acceptance. No live service changes.

## Native full-cycle controller channel and alternate account database (2026-12-13)

Operator reported ad5b2f1 passed all nine cases, including pending worker loss, with 95 samples across the eight completed traces, nine durable virtual commits and a maximum observed exchange/virtual commit of 4.126 ms. Eight alternate account-database checks passed without modifying real account files. Additional actual-child acknowledgement-loss and synthetic expiry-after-fsync tests are implemented but native acceptance is pending. No live shaper writes, production isolation or account migration verified.

## Native broker fault acceptance and identity lifecycle (2026-12-13)

Operator reported a994944: eight broker IPC unit tests and all eleven channel scenarios passed, including exactly one durable virtual commit after ACK loss with no replay and no write after evidence expiry. Maximum reported exchange/virtual transaction 6.267 ms. The new dedicated identity ownership lifecycle and extended alternate account-database fixture require native acceptance. No real account changes or live shaper mutations are part of the tests.

## Native ownership lifecycle acceptance and provisioning preview (2026-12-13)

Operator reported 882d9e8: all ten identity unit tests and eighteen alternate FreeBSD database checks passed. Real account databases unchanged. New coordinator normal/retry/interruption scenarios and read-only installer preview require native retest. No actual user/group creation, shaper writes or service restart are requested by the preview.

## Native provisioning coordinator acceptance (2026-12-13)

Operator reported d916c9a: sixteen unit tests passed, all twenty-two alternate database checks passed, real account database fingerprints unchanged and `sh install.sh --check-identity` reported `absent`. The subsequent fixed native account adapter and stronger read-only allocation preview require separate native acceptance. Explicit live account provisioning is implemented but not yet requested for native testing or verified; it must not be confused with an ordinary installation or activation.

## Native account command acceptance and live preflight refusal (2026-12-13)

Operator reported 98aa240: 23/23 identity unit tests and 26/26 alternate database checks passed, real account databases unchanged. The strengthened live identity preflight failed closed at account_sources_and_allocation with no account mutation. Fixed redacted error codes are added for native diagnosis; no real provisioning should be attempted until the refusal is resolved.

## Native configuration ownership refusal and compatibility fix

Operator reported 57c43a8: nine identity-system tests passed and live preflight returned `config_read:owner_mismatch`. The scoped upstream-compatible root/wwwonly:wheel policy and regression tests were added; native recheck remains pending. No real account or shaper mutation is requested.

## RC4 candidate preparation

Operator reported af92b1b passed eleven identity-system tests and read-only native preflight, after confirming documented config owner/mode; candidate allocation 1998 on the test appliance. The experimental native backend tests exercise the existing session journal, virtual writer and disposable lock files; native acceptance pending. RC4 must not enable real provisioning or broker launch. Before upgrade: native unit suite, native controller channel and identity fixtures, installer check, independent console and backup, baseline integrity capture. After controlled RC3-to-RC4 upgrade: native smoke/health, unchanged user settings and mode, integrity comparison, observe recovery and normal service behavior; do not treat snapshot equality as proof of no transient changes. No release approval or tag implied by version marker on feature branch.

### RC4 pre-upgrade acceptance — operator report

Exact candidate 3e92303ddfa9fdc44607e207e1b83741817c48bc (1.16.0-rc4): Offline tests workflow 49138351112 completed successfully. Native FreeBSD operator reports 12/12 native backend tests (virtual kernel writes, real disposable recovery and lock files), 12/12 identity-system unit tests, 11/11 controller channel cases and 26/26 alternate service identity checks, with real account databases unchanged. Highest reported synthetic exchange/virtual commit 3.435 ms. Read-only identity preflight succeeded (absent; candidate UID/GID 1998). Installer --check recognized RC3 to RC4, six changed files, settings preserved. No live upgrade or release publication yet. Next gate: controlled normal upgrade of this exact tested source with independent console and backup, before/after integrity snapshots using the same helper, rc fingerprint comparison, installed version and native smoke/health. Keep raw config and fingerprints local. No power-loss, ACL, loaded traffic or actual native broker write acceptance is implied.

### RC4 installed-service acceptance and integrity limitation

Operator reports successful ordinary RC3-to-RC4 upgrade of exact candidate 3e92303, including configd activation, ready worker, calibrated baseline and probe quorum. Active/autostart, performance profile, legacy binding and three-second snapshot interval were retained. Post-upgrade eight of eight smoke checks and twelve of twelve integrity diagnostic checks passed; same-version installer check reported zero changed files. The current local AdaptiveSQM rc fragment and the backup named for this upgrade have identical SHA-256 fingerprints. Identity preview remained read-only and absent.

The immediate pre-upgrade snapshot was not captured because a multiline POSIX shell wrapper failed in the operator's csh/tcsh session, although the ordinary installer invocation subsequently succeeded. The operator compared the post-RC4 snapshot with two older snapshots from the preceding upgrade, approximately 87–90 minutes earlier. Both comparisons reported no added or removed fingerprint keys; only config/OPNsense/Nginx, config/full and config/revision changed. Captured PF rules and NAT (including anchors), IPv4/IPv6 routes, listeners and remaining config section fingerprints matched. This is not an exact before/after RC4 comparison, does not establish absence of transient changes, and does not establish causation for Nginx drift. Review the OPNsense configuration history for attribution before publication; do not modify or restore Nginx or repeat the upgrade merely to generate evidence. No full config, raw fingerprints or private network details recorded.

### RC4 historical configuration attribution

Operator compared the Nginx section fingerprint from the RC3 and RC4 snapshots with retained OPNsense configuration history. The 16:36 backup matched RC3, and the 17:50 backup matched the post-RC4 Nginx section, before the approximately 18:09 upgrade and 18:11 post-upgrade snapshot. Intermediate backups differed. Thus the observed Nginx endpoint difference already existed before the upgrade; it is not evidence of an upgrade-induced Nginx change. The immediate pre-upgrade capture remains missing, and no claim about transient changes or all privileged operations is made. Ordinary upgrade, post-upgrade smoke checks, unchanged local settings and historical integrity comparison support publication as experimental RC4, not stable or production security acceptance. Experimental provisioning and separated broker activation remain disabled.

Post-RC4 development: operator reported native 99637d6 passed all 24 selected unit tests and all 12 native channel cases; the custom worker settings case produced a matching proposal. Maximum synthetic exchange/virtual commit was 5.975 ms. No native shaper writes. Independent gain guard implementation and virtual-writer fault tests added subsequently; native retest pending.

Post-RC4 3dfb13d: native operator reports 20/20 native backend and 10/10 broker IPC tests passed; corresponding offline CI passed. New trusted measurement/cycle fixtures, including gain, rollback, congestion and negative cases, and read-only native collection diagnostic require native retest. No native mutation in these fixtures.

Post-RC4 native dd95931: all 13 cycle and 20 backend unit tests passed; native gain, rollback and decrease fixtures passed (32 samples each, 1/2/2 virtual writes respectively; one independent gain confirmation). Read-only native collection passed 20 samples, max 326.422 ms, baseline ready 1 and quality 16. New bounded session lifecycle and inherited supervisor lock checks added; native acceptance pending. No production write trial or installation.

Post-RC4 native 2682f03: all 12 lifecycle and 20 backend unit tests passed; native budget, stop, fault and inherited lock cases passed; RC4 health ready. Reserved supervisor adapter, installed-only entry refusal, strict config and dedicated identity tests added. Not installed or enabled. Native live broker lifecycle, ownership migration and existing GUI compatibility remain unverified.

Post-RC4 native 8ab9d6e: all 36 selected unit tests passed, identity preflight absent and RC4 ready. Added dormant bundle deployment with deterministic manifest, pinned source imports, rollback/symlink tests and isolated telemetry projection tests. Intermediate test import indentation error fixed; CI and native acceptance of the final revision required. No live install or activation yet.

Post-RC4 e89d6d3 offline CI passed; native tests deferred. Added session-selected isolated telemetry/health/overview/export and archive integration, isolated pinned bundle import, reserved watchdog/stop tests. Intermediate CI caught missing optional Prometheus fields; fixed. Final CI and native acceptance tracked separately; no live changes or activation.

Post-RC4 97401ed offline CI completed successfully. Added migration plan/commit tests and bounded residual numeric ownership review; native preflight remains read-only. Native acceptance deferred; no new release or live changes.

Post-RC4 27e4ea6 migration CI passed. Planned worker rotation added with eight unit cases (quiescence, retained journal/baseline, global sequence, replacement failure, external changes, budget, hold enforcement). Native session lifecycle fixture now includes a 64-sample multi-worker scenario with disposable recovery and virtual shaper writes. Native validation deferred; no production activation or installation.

Post-RC4 c227835 offline rotating runtime CI passed. Exact-byte configured-ID and persistent projection reuse added, preserving fresh identity/native checks. CI of the core change (3329ed7) and first eight regressions (36b260f) passed. Extended diagnostics and pathname/benchmark tests require final CI and native validation. No live install, account change or shaper mutation.

Post-RC4 809887d optimization CI passed. Explicit continuous broker budget implemented with finite worker epochs, unchanged watchdog, clean stop restoration, no fallback/replay, and bounded telemetry integers. Combined tests passed at 9b79753; native continuous-stop rotation fixture and final CI pending. No live write or production activation.

Post-RC4 f771378 final continuous-mode CI passed. Combined stopped migration coordinator eight tests passed at a73e2e5. Consolidated native non-deployment RC5 checks and release gates documented in rc5-acceptance.md. No native acceptance, activation or release yet.

Post-RC4 8f7ef15 final combined migration/acceptance CI passed. Added installed pinned migration CLI, explicit experimental rc/supervisor runtime selection (default legacy), guard and dispatch tests. Consolidated source-only acceptance now runs 18 selected unit suites and native fixtures. No actual account creation, deployment, active isolated write or release; native controlled acceptance pending.

## Paired application measurements

Run `python3 -B scripts/compare_fq_codel.py A1.json B1.json B2.json A2.json A3.json B3.json`
on the analysis host. Supply 3–20 pairs in actual alternating order. A means static FQ-CoDel,
B means AdaptiveSQM with the same queues. Each regular file is at most 64 KiB.
Use one direction (`down`, `up` or `both`) and capacity schedule (`stable` or
`changing`) per comparison. Use this synthetic example to check the format.

```python
import hashlib, json
from pathlib import Path
plan = hashlib.sha256(b"synthetic fixture only").hexdigest()
for i, arm in enumerate("ABBAAB"):
    pair = i // 2 + 1
    row = dict(pair=pair, arm=arm, restored=True, plan_sha256=plan,
               direction="both", capacity="changing", seconds=120,
               idle_ms=10, loaded_ms=[12]*119+[None], down_mbps=150,
               up_mbps=30, cpu_pct=1.5, writes=0, queue_resets=None, settled_s=None)
    Path(f"{arm}{pair}.json").write_text(json.dumps(row))
```

Hash a common plan with endpoints, initial limits, topology, load, probe cadence,
capacity timeline and settling criterion fixed before measurement. Mark
`restored` true only after checking the original limits. Use application goodput,
median idle RTT, one loaded RTT per second (100–3600 s), CPU as a percentage of one
core including children, verified rate writes, observed queue resets and elapsed
seconds until the predeclared criterion holds. A null probe means a sent probe
timed out. Reject missing collection intervals. Use null for unknown reset counts
or unavailable settling time and document non-convergence separately.

The script uses nearest-rank percentiles of nonnegative excess RTT, at least
100 replies, and reports paired B minus A medians and ranges. Loss differences
are percentage points. Check the contributing pair count for every field. The
plan hash checks consistency of declarations, not the actual traffic generator.

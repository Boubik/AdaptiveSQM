# RC5 release gate — privilege separation

Freeze new features. This checklist is for a release candidate, not a production
certification. The current released RC4 and stable 1.15.1 are unchanged.

## Stage A — offline and non-deployment verification

- [ ] Full CI on the exact candidate commit: Python matrix, PHP/JS tests,
  high-severity security scan, packaging and manifest consistency.
- [ ] On FreeBSD/OPNsense, while released RC4 is healthy, run the following
  source-only checks from the reviewed checkout (not an installation):

      /usr/local/bin/python3 -B scripts/native_rc5_acceptance.py --fixture-user nobody

  Optionally use `--live-measurements` to include 20 real WAN measurement
  intervals with additional ICMP probes. Default mode profiles local XML and
  identity verification only. Existing isolation, channel, session, regulation,
  rotation and alternate-account database fixtures use disposable state and
  virtual kernel writes. The runner stops its fixture sequence on first
  failure, checks health afterward, compares sanitized integrity snapshots,
  and emits no raw account/config data or fingerprints. An unrelated
  configuration, route or listener change invalidates the comparison and
  requires review, not automatic attribution to the tests.

- [ ] Review migration blockers and residual ownership results. A running RC4
  recovery journal is expected to block stopped migration. A passing scoped
  numeric ownership scan is not ACL or full-filesystem clearance.

## Stage B — controlled native migration and isolated runtime

The installed verified bundle now exposes explicit stopped migration review and token-confirmed commit through install.sh. The supervisor and rc script support an explicit isolated runtime selection; legacy is still the default. No automatic account creation on normal installation, no configd or web migration endpoint, and no fallback after isolated runtime failure. These integration paths are implemented but have not been accepted on an installed native system. **Stage A must pass before attempting Stage B.**

- [ ] Review actual account ownership, ACLs, NSS and local UID/GID policy,
  including persistence over OPNsense account synchronization and reboot.
- [ ] Test explicit stopped administrator migration/activation integration in a controlled environment; no implicit change on ordinary RC4 upgrades. The implemented migration operations are `--migration-review` and `--migration-commit=TOKEN --reviewed-ownership-scope` and require the already-installed verified bundle. The explicit rc selection is `adaptive_sqm_runtime=isolated`, with active mode, one-second snapshots and fixed Python. These are not Stage A commands; do not execute them on the live remote appliance yet.
  Preserve settings, existing verified shaper pair and original recovery
  state. A partial group creation must block retry; do not auto-delete
  accounts or guess ownership.
- [ ] Use a disposable OPNsense test system or independent console, current
  configuration backup and verified recovery instructions. Do not run first
  active isolated trial over the only remote WAN management connection.
- [ ] Verify installed bundle, native service identity, worker Capsicum and
  descriptor permissions, explicit UUID mapping, actual native write and
  readback, journal recovery, worker/broker/supervisor death, stop, WAN
  interruption, update and reboot. Inspect config, PF/NAT, routes, listeners
  and relevant ACL/API privileges before and after.
- [ ] Measure full isolated cycle and write latency, CPU including child
  commands, packet loss, flow behavior, and loaded long-running worker
  rotation. No synthetic timing claim substitutes for this trial.

## Stage C — release

- [ ] Close safety-critical findings; freeze exact reviewed candidate SHA.
- [ ] Set matching controller version and RELEASE_VERSION to 1.16.0-rc5,
  add accurate changelog and native validation evidence. Do not describe
  dormant or unverified isolation as active production separation.
- [ ] Verify full CI and archives on final commit. Merge via fast-forward or
  reviewed PR; confirm published prerelease assets and checksums. Stable
  release remains separate.

If a dormant preview is published before Stage B, it must be explicitly
described as legacy runtime with experimental components, not as the isolated
runtime release. Stage A's report is not a production authorization receipt.

## Additional release blocker: external shaper resets

Native operator result at 9953401: 595 tests passed in 10.724 seconds. Released RC4 stopped after a firewall reload coincided with external rate changes from 200/38.9 to persistent 155/30 Mbps. Exact initiator not established. The preserved legacy journal has initial 200/41 and one authorized settled pair; no recovery is authorized from the new rate pair. Health diagnostic now distinguishes recovery presence when fresh status is unavailable. Do not delete the receipt or force old rates. New source-only native_recovery_review.py acquires stopped lifecycle locks, corroborates current configured/live exclusive shaper, old journal identity/route/targets and stable evidence over two observations separated by 30 seconds, including fresh quorum. No shaper, config or receipt writes, no service start; lock files may be created. Matching persistent rates do not prove the cause of a reset. A stopped operator-approved archival path and automatic reload handling with independently established reload evidence remain separate safety gates; no automatic retirement or replay on rate equality alone. Native verification of the new review is pending.

### Settled external reset: explicit stopped retirement

Native review at cefd64b passed all six tests and confirmed the old journal's route, scheduler identity and 155/30 Mbps configured/live pair. Full CI at cefd64b passed. The default native_recovery_review.py now returns a confirmation token hashing the complete reviewed evidence, including old journal and current source fingerprints. The explicit --retire-confirmed TOKEN path repeats the two observations and quorum check under all four lifecycle locks, verifies the exact token, durably saves the validated journal contents and a private review record in a unique recovery-retired-* directory, then rechecks all evidence before removing the active receipt. Failure before removal preserves the active receipt; an archive may also remain. Failure after removal must be inspected, not automatically retried. Archived JSON preserves the validated data, not necessarily original whitespace. This is an administrator's explicit acceptance of the configured rates, not proof of a QFeeds reload. No IPFW write, service start, account change or automatic retirement. Use reviewed source only and an independent console/backup before any subsequent active service start. Automatic reload handling still requires separately established evidence and native acceptance; do not weaken unknown-change guards. No live retirement has been performed by development tools.

### Native retirement result and stopped acceptance

Native operator at 89e737b passed all 12 recovery-review tests and explicitly retired the settled legacy receipt. Verified private archive retained, active recovery.json absent, service stopped, native FQ-CoDel rates unchanged at configured 155/30 Mbps. This does not demonstrate automatic reload recovery. The consolidated acceptance runner now supports --stopped-service: it requires an explicitly verified stopped clean service, matching exclusive configured/live pair and available lifecycle locks before and between fixtures and after completion. It compares native pair evidence and configuration fingerprints; it does not hold locks across child fixtures or claim uninterrupted exclusion of external writers. Normal running-mode health gate remains unchanged. This permits non-deployment testing without restarting RC4; no real isolated write, install or provisioning authorization. Use --stopped-service --fixture-user nobody --live-measurements to include the read-only collector on the stopped appliance; omit --live-measurements for local profiling only. Automatic reload handling and controlled installed native trial remain release blockers.

### Native Stage A accepted at 52fcf77

Operator's consolidated stopped-service acceptance returned ok=true, production_authorization=false, 30 successful checks (20 selected unit suites, eight plan/native/profile checks, two stopped-state checks), unchanged integrity (no added, removed or changed fingerprints), and unchanged 155/30 Mbps configured/live limits. Full CI at 52fcf77 passed. Real Capsicum/channel/regulation/lifecycle/rotation fixtures and alternate account database passed. Candidate UID/GID 1998 absent; bounded audit inspected 3121 entries (508 symlinks not followed), no owner/group matches, errors, missing roots or cross-device entries. No migration blockers in the advisory preflight; ACLs and other filesystem locations are not cleared. No actual account provisioning, isolated IPFW write, installation or soak test.

Native measurement profile: 20 samples, 16 probe-quality samples, zero baseline-ready samples; median/max collection wall time 249.903/290.714 ms. Collector process CPU 3590.809 ms (excludes children); command counts ifconfig 84, ipfw 126, netstat 21, ping 60, route 252 (543 total including prime). XML projection median CPU 39.192 -> 3.363 ms, identity verification 26.085 -> 1.617 ms. These isolated benchmarks do not measure whole broker dispatch cost or prove baseline readiness. Avoid reducing security checks on the basis of these numbers alone.

### Reload integration investigation

Upstream OPNsense filter_configure_sync currently takes a flock on /tmp/rules.debug before calling shaper/start.sh, then invokes plugins_firewall during rule generation. See https://github.com/opnsense/core/blob/master/src/etc/inc/filter.inc and https://docs.opnsense.org/development/backend/overview.html. This is not a documented post-reload completion callback. Local version, actual lock behavior and hook semantics need corroboration. A lock held by another process, a log message or matching configured rates alone cannot authorize retirement of a journal. Do not patch /etc/rc.d/dnctl, filter.inc or the vendor shaper script, or add a synchronous service restart in a firewall hook. Existing explicit operator retirement remains available. Automatic recovery remains a release blocker; no live activation or account provisioning performed in Stage A.

### Versioned RC5 candidate: coordinated isolated reload boundary

Local operator confirmed filter.inc acquires LOCK_EX on /tmp/rules.debug before shaper/start.sh, holds it through PF load and releases it later; file is root:wheel 0600. The isolated rotating broker now takes bounded shared flock leases on this existing protected inode for initial journal creation, complete measurement/prepare/dispatch/commit cycles, worker rotation and clean restoration. It never creates/writes the vendor file or changes OPNsense scripts. No lock is held across measurement waits or the 15-second quiet interval. Missing/replaced/unsafe inode or >8 seconds contention fails closed. This only coordinates cooperating filter writers, not every root IPFW writer or independently initiated dnctl operation.

The explicit isolated continuous mode accepts a narrow configured-rate reset policy: changed vendor file generation, unchanged pinned full config/source/route and scheduler identity, exact persistent/live pair, settled journal with no pending gain or write, fresh quorum, 15 seconds of unchanged generation and repeated verification. Changed generation corroborates a reload boundary, not attribution or proof of successful PF load. On acceptance the worker is already reaped, stale telemetry invalidated, latest automatic receipt archived privately and durably before removing the old journal, then a fresh policy, worker, calibration and journal are created under the retained writer lease with pinned new-epoch identity/rates. Counters remain continuous; baseline resets. Manual recovery-retired-* archives are never overwritten. Limit six accepted resets per five minutes and 120 seconds quiet search; unknown or unresolved state faults without replay/fallback. Full configuration byte changes still fault. Legacy mode remains unchanged. Real vendor lock behavior, reload timing, actual isolated writes and account lifecycle need native acceptance.

Version metadata is now 1.16.0-rc5 on the development branch only. No tag/release or main merge yet. Before first active trial, repeat stopped acceptance on exact candidate and verify a short native shared lock acquisition. With independent console and verified config backup, install-only --no-ui can stage the core without starting or changing configd/UI; then run the installed pinned --migration-review only. Revalidate numeric ownership/ACL scope before any explicit account commit. Do not set runtime=isolated or start until review accepted. Controlled reload under load, pending-write rejection, WAN and clean stop/restart/reboot, then exact final release CI are still mandatory.

### Versioned candidate native Stage A and installed review accepted

At exact candidate 5f94124 the operator confirmed 12/12 reload coordination tests, all 31 consolidated stopped checks, unchanged native integrity and 155/30 Mbps before/after. Real vendor shared flock acquisition succeeded without a reload. Full CI 49212558648 passed. Read-only collector 20 samples, 16 quality, 0 calibrated baseline; wall median/max 294.657/366.321 ms; process CPU 4133.578 ms excluding children. This remains a profile, not full isolated runtime readiness. The operator then installed core only (--install-only --no-ui): 28 changed files, settings preserved, RC5 installed, legacy configured, active service stopped, snapshot interval 3. Installed pinned migration review succeeded, existing legacy/UUID mapping corroborated and candidate UID/GID 1998 absent. Do not store the operator token or raw configuration fingerprints in documentation. Before live provisioning, operator must assess mounted local filesystem ownership and named ACL references beyond the fixed roots, acknowledge limitations, and have independent console and backup. No real service identity or binding created yet. Installed review and stopped tests do not establish account persistence or actual write/reload recovery.

### Installed native migration accepted

Operator reported a scan of ownership and named numeric access ACLs across 13 mounted UFS/ZFS roots with no printed UID/GID 1998 matches or errors. This is not exhaustive ACL or non-filesystem clearance (other mount types and default ACLs were outside the stated scan). Explicit installed migration commit succeeded: UID/GID 1998, activated=false. NSS id confirmed only the dedicated primary group, private identity receipt phase owned, saved explicit UUID pair, and repeated pinned installed migration review confirmed owned identity, legacy=false, original native rule/scheduler IDs and configured 155/30 Mbps. Service still stopped; no live isolated write or boot persistence proved. Do not store the confirmation token, nonce or raw source fingerprints in documentation. Next gate: independent console and backup, stopped rc selection of isolated and one-second snapshots, controlled initial start (disable autostart during trial), then health, process credentials, native rates, recovery and loaded/reload tests. Runtime selection remains CLI-only; legacy MVC settings do not model the runtime field. Do not change rc settings while running or force recovery after an unknown fault.

### First installed isolated startup observed

At installed candidate 5f94124, operator selected isolated runtime, one-second snapshots, active mode, disabled autostart, and temporary explicit caps 200/41 Mbps, then used onestart. Initial status showed running/isolated with UUID binding on pppoe0, root supervisor and broker, separate controller UID/GID 1998, private isolated metrics and heartbeat, and active recovery journal. IPFW pair remained 155/30 Mbps. Initial process CPU snapshot after ~10 seconds: supervisor 0.5%, broker 17.5%, worker 2.6%; not a steady-state measurement and excludes other subprocesses. No actual rate change observed yet. Need fresh health/metrics and kernel capability-mode/file-descriptor inspection, then controlled load/reload and clean stop; no release authorization.

FreeBSD one* rc commands temporarily override rcvar in the shell, so onestatus incorrectly reported autostart enabled while the saved flag was NO. Preserve the configured flag before run_rc_command; use onedoctor for management start preflight and onehealth for running acceptance to support manually started disabled services. Operator can use onehealth/onemetrics/onedoctor without enabling autostart. Source fixes and regression tests are not installed in this running trial. Do not install over the live trial or modify the pinned rc configuration while it is running.

### First native isolated readiness and kernel sandbox corroboration

At installed candidate 5f94124 the operator confirmed saved autostart NO, all five doctor checks passing, explicit UUID binding and configured 31–200 / 6–41 Mbps bounds. After approximately four minutes, onehealth returned ready=true, phase=running, probe_quorum=true and baseline_ready=true. Session-bound metrics recorded 237 samples, zero verified writes/gains, rates 155/30 Mbps, traffic 7.32/4.51 Mbps and filtered excess RTT 0.317 ms. Kernel procstat -s showed effective/real/saved UID and GID all 1998, only group 1998, umask 077 and capability-mode flag C; procstat -f showed executable/cwd/root metadata, standard /dev/null descriptors and one Unix-domain socket, no additional opened data files or INET socket. Process CPU snapshot: supervisor 0.1%, broker 8.9%, worker 0.1%; excludes short-lived native commands. These observations confirm installed privilege separation and baseline readiness, not loaded write/reload acceptance. Diagnostics fix CI 49213972886 passed; not installed during active trial. Preserve existing running session and pinned rc configuration. Next gate is controlled ordinary traffic load with an independent console and fresh before/after health, metrics and native rate observations. Do not force IPFW changes or trigger filter reload remotely. Clean stop, reload recovery and reboot/account persistence remain separate gates.

### First active trial fault and next candidate

The first installed isolated trial stopped after 688 published samples (about 13 minutes after preflight), zero verified writes and zero confirmed gains. Last metrics and journal initial/allowed rates were all 155/30 Mbps; supervisor faulted and worker processes were gone. The original generic error cannot establish whether CPU exhaustion, measurement failure or another fault caused the exit. The bounded worker CPU budget now scales with sample budget (6–65 CPU seconds), never unlimited; inherited lower limits still apply. Correct honest rounding at the worker boundary without relaxing broker envelope checks, report fixed fault codes and kernel-observed unexpected exit status, and expose timestamped allowlisted GUI events. At 1cb8d21 full CI passed and operator reported 6 worker runtime tests and 13 recovery review tests passing natively. Stopped explicit UUID recovery review succeeded with equal initial, authorized, configured and observed rates, matching route and native identity. No archive mutation performed yet at that observation; do not store confirmation token. Read-only rc diagnostics now accept explicit isolated selection while preserving strict MVC equivalence checks. Repeat stopped acceptance after explicit no-write retirement and before any reinstall; verify exact candidate CI and independent console before deployment. Existing installed candidate remains stopped. Next live trial must exceed 688 samples and cross rotation at 3500; this is not proof that the CPU limit caused the original fault. Actual loaded writes, automatic reload and clean stop/reboot remain unverified.

### Settled session retired; second stopped acceptance

Operator explicitly retired the settled initial-rate receipt with no shaper write or service start. At c90d734, 33/34 stopped checks passed with unchanged integrity and live/configured 155/30 Mbps; measurement_profile alone failed at local_settings before any measurement. The remaining legacy-only rc guard in native_trusted_measurements.py now uses the diagnostic-only validator. This is a harness defect, not evidence of an active regulation fault. Full CI at c90d734 passed. Repeat acceptance at the exact corrected candidate before install. The read-only checkout helper scripts/native_trial_report.py provides installed commit, local health, last matching isolated sample with age, summarized recovery receipt and bounded projected events (no raw config, tokens, UUIDs, routes, or service actions). Journal presence during a healthy running session is expected. An old sample is not evidence of current readiness. On fault collect report before any restart, do not remove the journal; independent console and backup remain required for install/activation or deliberately induced load/reload. Do not reinstall while running. Future performance work belongs on a separate development branch, not the candidate being tested.

### Second isolated trial: measurement counter fault

Installed 7bf9706 preflight 2026-12-14 07:30:29 UTC; stopped with isolated_runtime_fault / trusted_measurements / counter_epoch_or_gap at 08:00:10 UTC (worker exit status 1). Last matching sample: 1603 samples, 12 verified writes, 6 independently confirmed gains, last published 184.3/30 Mbps, traffic 177.746/2.540 Mbps, excess RTT 0.587 ms, baseline and quorum true. Journal readable with initial 155/30 and sole authorized 184.3/30 Mbps, no unconfirmed increase. Last sample is stale; current kernel rates and route are not established by this report. This exceeds 688 samples but does not cross 3500 rotation. No restart, retirement or restore authorized by report alone.

Collector.poll formerly combined changed rate epoch, invalid counter interval outside inclusive 0.5–2.5 s and regressing counter values in one error. The actual subcause is unknown. This diagnostic-only branch splits fixed fault reasons while preserving the bounds, terminal behavior, journal and no-write boundary. Synthetic tests cover interval endpoints, invalid intervals, regressions, rate epoch and unknown-message redaction. Native acceptance and complete CI are pending; do not install or start while unresolved recovery exists. Next design gate: bounded trusted re-prime only at independently verified settled boundaries, never feed a fabricated sample or preserve stale gain evidence; pending write/gain, source/route/shaper change, worker death or repeated failure remain fail-closed. Automatic reload, worker rotation, clean stop and reboot acceptance remain outstanding.

### Second trial: verified stopped native pair and timing-only resynchronization

Operator on 2026-12-14 confirmed service stopped, autostart disabled, all five doctor checks green, pppoe0, explicit binding, live IPFW FQ-CoDel schedulers 10000 and 10001 at 184.3/30 Mbps with ECN, journal present. Live pair matches the sole last authorized pair, not the initial 155/30. This is not an external-reset retirement case. Normal guarded recovery may apply if the original route, UUID binding, identity, probe targets and online quorum still match. No remote write or automatic restart authorized by these observations alone; use independent console, backup and the existing stopped recovery procedure. Do not remove the journal manually.

Source candidate on fix/rc5-counter-fault-diagnostics opts into bounded timing-only resynchronization for the continuous isolated supervisor. Keep the 0.5–2.5 second sample acceptance window, classify counter regression before timing, reject nonfinite/negative intervals and timing gaps over 8 seconds. A candidate timing fault occurs before IPC dispatch. Under the vendor generation lease, verify a live worker, settled journal, no pending gain/write, fresh trusted evidence and native identity; invalidate stale metrics; reap old worker; create a fresh bounded Capsicum worker using the existing rotation mechanism and cooldowns; recheck the exact receipt, discard all old RTT calibration/quality and gain evidence, re-prime counters. Preserve policy, rates, lease and original journal; no IPFW write for resync. Require a valid sample before another attempt, at most three successful attempts in 300 seconds. Report fixed started/completed events; a completed event proves re-prime, not readiness or calibrated baseline. Unknown faults, reset counters, loss of source/route/ownership, pending transactions and dead workers remain terminal. No legacy fallback. Finite native fixtures keep original behavior unless the test explicitly enables resync.

Synthetic regressions cover resync before dispatch, cleared calibration, monotonic projected sequence, retained confirmed gain/cooldowns, simultaneous counter regression, pending increase, excessive attempts and changed native pair. Native and full CI verification of exact final candidate still required. Real worker socket deadline remains five seconds: sufficiently long stalls may still cause a terminal fault. This is intentionally narrow first-stage resilience, not a general automatic recovery/restart mechanism.

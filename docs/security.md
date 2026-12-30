# Security model and release validation

AdaptiveSQM is privileged firewall software. The current 1.x series is experimental; passing offline tests does not certify production safety. Use only on a trusted management network and maintain an independent console. Never expose configd or the management GUI directly to the Internet. Do not grant unrestricted sudo to monitoring collectors.

## Boundaries

- OPNsense authenticates API requests, authorizes the exact endpoints using native ACLs, and enforces its session CSRF protection. AdaptiveSQM must not bypass that framework.
- Overview and Diagnostics are separate read-only privileges. Management is a separate privileged role. Mutation endpoints require POST and also honor the native global user-config-readonly privilege. Service control is intentionally disruptive; give it only to trusted operators.
- API range names and actions are fixed allowlists; no user-controlled command names, paths, executable names or arbitrary shell arguments. Settings travel as bounded base64 of JSON and are validated by the backend. Do not accept caller-controlled paths or raw config.xml.
- The controller changes only verified dedicated shaper rates. It must never create an inbound allow rule, modify NAT/access policy, or open a listening port. Existing setup staging is conservative and requires explicit confirmation; full native provisioning remains unverified.
- Private state is service-owned and mode 0700; telemetry files are private. Locks reject symlinks, hardlinks, nonregular files and writable-by-others files. UI deployment refuses modified/unrelated destinations. The installer runs as root: review a pinned source release before installing.
- Metrics and event APIs expose selected fields, not raw errors, credentials, logs, journals or unrelated configuration. The local exporter can expose configured probe addresses and is intended only for authorized collectors.
- Checksums detect corruption, not publisher authenticity if the checksum and archive are both replaced. Signed releases and provenance verification are open work.

The [Rust Beta worker review](rust-beta.md#controller-ipc) covers the
archive-only controller, file descriptor execution, kernel rights and remaining
native checks. The [counter observer](rust-beta.md#ipc-review) is a separate
experiment with a different wire format.

## Automated regression checks (implemented)

- Method guards and fixed command dispatch tested against actual PHP management controller with a simulated framework/backend; global read-only denial, oversized and malformed request rejection.
- Python validation rejects duplicate JSON keys, nonfinite values, unexpected settings, shell syntax and control characters. Stale revision, running service, unresolved journal and lock conflicts block save.
- Symlink, hardlink, ownership/permissions and bounded file tests for critical paths; read-only projection, bounded history and log-tail tests.
- GUI uses text nodes for backend values; no raw HTML rendering of logs. JavaScript tests cover refresh concurrency and range validation. Static ACL tests assert separate endpoint sets and no wildcard grants.
- CI and release packaging run Python, PHP and JavaScript regression tests. These tests do not exercise a real OPNsense session or prove the absence of vulnerabilities.

## Mandatory native security acceptance tests (pending)

Run on a disposable OPNsense test appliance with console access, isolated from production. Capture sanitized results and versions. Do not intentionally exercise disruptive requests on a production firewall.

| Area | Test and expected result |
|---|---|
| Unauthenticated | No session/API key: pages and all API actions deny access, no configd side effects. |
| Least privilege | Test separate Overview, Diagnostics, Management and unprivileged users, plus native global read-only combined with Management. Each receives only its intended rights; direct API calls enforce the same boundary. Read-only cannot mutate. |
| CSRF and HTTP methods | With an authenticated browser session, POST without valid CSRF token or with invalid token is denied. GET/HEAD/PUT/DELETE cannot mutate. Validate API key authentication separately according to native OPNsense semantics. |
| Input handling | Send malformed, oversized, duplicate-key, nested and unexpected fields; harmless shell-metacharacter test strings; invalid range/path and nonfinite values. Reject without running another command or writing configuration. |
| XSS / output | Insert harmless markup-like test strings into controlled test fixtures; ensure they are text or rejected in logs, graphs, errors and settings. No script execution. |
| Local privilege and file safety | Test file ownership/modes, symlink/hardlink/FIFO rejection, cache/manifest conflicts, lock contention, interrupted install and rollback; compare unrelated files before/after. |
| Availability | Bound request sizes, archive/log reads and concurrent configd calls. Exercise request flooding at controlled load, disk full, clock changes and repeated restarts. No runaway CPU/disk or unbounded history. |
| Firewall integrity | Compare firewall/NAT rules, interfaces, routes, listening sockets and shaper identity before/after install, upgrade, stop/start, failure and setup. Only explicitly owned shaper settings may change; no new allow rule or listener. |
| Recovery | WAN loss, partial write, watchdog, reload and reboot; verify no stale-rate replay, no overwrite of foreign shapers and fail-closed recovery. |
| Supply chain | Review dependency/workflow permissions, pin actions, scan code and secrets, verify immutable release provenance and signed packages; document upgrade/rollback and vulnerability reporting. |

Block production recommendation until native security and recovery acceptance pass. Treat any discovered authentication bypass, arbitrary command execution, unintended firewall change or cross-user privilege escalation as release-blocking. Maintain a private reporting path for vulnerabilities; avoid posting exploit details or private configuration in public issues.


## Release gates (1.15.0+)

All GitHub Actions references are pinned to full commit IDs. CI and release workflows run a Bandit high-severity scan of privileged Python sources and a regression contract for exact configd commands and pinned workflows. The scanner is version-pinned, not a fully hash-locked dependency environment; medium/low findings, PHP-specific security scanning and independent review remain open. A successful scan does not prove the absence of vulnerabilities. The first scan identified legacy SHA-1 UI adoption hashes; these were replaced with SHA-256 of verified v1.7.0 source files rather than suppressed.

The main release publish job requires security and functional tests and generates GitHub artifact build provenance for both archives and SHA256SUMS before creating the release. Verify downloaded files on a trusted machine with a current GitHub CLI:

```sh
gh attestation verify AdaptiveSQM.tar.gz --repo Boubik/AdaptiveSQM
gh attestation verify SHA256SUMS --repo Boubik/AdaptiveSQM
sha256sum -c SHA256SUMS --ignore-missing
```

The provenance identifies the build repository and workflow, not a human code audit. Native FreeBSD signature-verification integration and package signing remain pending. Existing older releases are not retroactively attested.

Fresh verified installations default to observe-only instead of active; existing normal upgrades preserve configured mode. Installer preflight checks fixed paths, file types, owner, write permissions, hardlinks and backup conflicts before managed stop. Native verification of the checks remains pending. A root-run source installer still requires a trusted checkout and does not defend against already-compromised root or malicious source.

System-wide service registration is deliberately deferred until the native generic service-control authorization and return/error handling are verified; registering start/stop commands must not introduce an alternate path around Management ACL and recovery guards.

## Native integrity evidence (development)

Use the operator-only script from a reviewed checkout on an **isolated test appliance**. It is not installed as a service or API and does not invoke configd, ipfw writes, reloads or network probes. Run snapshots as root; compare can be run offline without root. Do not publish even the fingerprint files, which are not anonymized evidence and may reveal configuration changes.

```sh
umask 077
audit_dir=$(mktemp -d /tmp/adaptive-sqm-audit.XXXXXXXX)
python3 scripts/native_integrity.py snapshot > "$audit_dir/before.json"
# Independently verify successful capture before running one controlled test.
# After the test, from the same checkout:
python3 scripts/native_integrity.py snapshot > "$audit_dir/after.json"
python3 scripts/native_integrity.py compare "$audit_dir/before.json" "$audit_dir/after.json"
```

Check every command's exit status: snapshot 0 means successful capture; 2 means failure. Compare exits 0 if identical, 1 if any fingerprints differ, and 2 on invalid input or failure. Keep the directory private, and remove it manually when no longer needed. Repeat for each lifecycle transition; do not interpret missing/failed capture as success.

The tool hashes main and anchor PF filter/NAT listings, IPv4/IPv6 routing tables, listening Internet sockets (excluding PID/FD but retaining multiplicity, process name, user and endpoint), and configuration sections including the full XML file. A config change during collection aborts capture. A shaper-only change can still change the full XML fingerprint and native revision metadata; investigate every difference and explicitly document allowed changes. Route expiry, dynamic rules, formatting and service changes may legitimately differ. This is a non-atomic before/after observation, not a semantic verifier; it does not validate PF table contents, transient mutations, full interface state, runtime dummynet ownership, Unix sockets or changes outside the inspected data. Native output formats and completeness must be validated on supported OPNsense/FreeBSD before relying on it.

The CI and release security jobs additionally install Gitleaks v8.24.3 using the public Go module checksum database and scan all reachable Git history with redacted findings. A nonzero scanner exit fails the gate. Review findings privately; rotate exposed secrets rather than simply suppressing matches. Version pinning and the Go checksum database are not a complete hash-locked toolchain or independent supply-chain audit. CI execution, native validation and private vulnerability reporting configuration are separate acceptance steps.

### Native settings migration boundary (development)

The experimental native settings model is not deployed and provides no additional API, ACL or privileged write path. The root-only migration-plan command validates the existing plain rc fragment, bounds XML parsing, rejects DTD/entity declarations and reports only the proposed settings and source digests, not raw XML or unrelated fields. Unknown custom rc options/executables, existing model, recovery journal and binding/setup receipts block migration; blocked plans do not invoke service status. The rc fragment remains authoritative. Before any future cutover, test native model field and cross-field validation, config locking, backup/restore, failed template generation, stale model/rc reconciliation, boot behavior and non-admin authorization. A native model restore must not silently enable the writer or replace a verified binding.

Recovery journals are read through bounded, private regular-file checks and duplicate-key rejection before any recovery write. Unexpected live rates on a new route, invalid journal state or a pending rollback outside configured bounds require review, not automatic rebind.

The combined installer file transaction uses only fixed core and UI destination paths, deterministic backup names and verified before/after digests and modes. Duplicate or malformed ownership/upgrade receipt fields are rejected. UI deployment has no separate CLI write entry point in development; the internal helper verifies committed files and activates configd. Native activation, process restart and changes to rc/config.xml are outside the file transaction; do not treat offline tests as proof of crash or access-control safety.

The stopped reload handoff is an explicit root-only verification protocol, not an automatic call into the native shaper apply mechanism. It pins full config and runtime identity plus route/quorum evidence; no changed scheduler identity is adopted. Its private hold blocks other local mutation paths. Native OPNsense may change the runtime independently of these locks, so the protocol does not establish origin of an arbitrary external reload or certify all firewall state. No new configd mutation action or ACL. Missing-controller repair uses bounded version metadata; ambiguous remnants fail closed instead of triggering fresh-install mode.

File uninstall requires stopped service, locks, matching source bytes for core files and validated GUI ownership; it uses a distinct deletion receipt schema and verified backups for rollback. No new web action, arbitrary path, recursive purge or native shaper removal. Optional backup pruning only recognizes fixed known name patterns, retains recent/five newest groups, refuses pending transactions and rechecks digests and inode/mtime. Legacy backup ownership is inferred from fixed paths/names and secure file metadata, not authenticated historical manifests. Native configd and filesystem tests remain open.

Explicit update discovery uses a single fixed GitHub HTTPS host and fixed API paths, system TLS verification, no credentials, no redirects, bounded response parsing and no execution of remote content. It returns only validated version data and a locally constructed release link; unknown network failures are not a claim that the appliance is current. No scheduled network activity, configd action or web mutation is added. Presence of uploaded archive/checksum assets is metadata evidence only; it does not authenticate their content. Native trust-store and connectivity testing remain pending.

The development installer uses a private fixed-path lock held by the shell across cooperating mutating installer invocations. Normal-upgrade resume records contain version numbers and rc file digests only. They require unchanged fingerprints and verified committed target metadata before restoring a previously running service, and are retained on uncertain status or failed restart. Management mutations are blocked while a resume is outstanding; stop remains available. No automatic replay of explicit active/observe changes, no new network listener or API action. Native descriptor inheritance, interruption, custom rc sources and external root mutation remain open acceptance cases.

The candidate MVC reverse decoder requires exactly the supported version and scalar fields, rejects unknown/duplicate nodes, custom local rc options and invalid values, and shares Python validation with the existing editor. Read-only equivalence is not an effective boot settings proof or a migration authorization. Pending-creation cancellation verifies the original configuration fingerprint and creation token plus fresh empty live inventory before removing only a private receipt, with a distinct explicit confirmation and stopped writer locks. Native object deletion, uncertain-stage adoption and source switching are not enabled.

The integrity helper now reads fixed native command stdout with a streaming 16 MiB cap and 15-second deadline per command, discards stderr, and terminates an over-limit or timed-out direct child. Snapshot inputs are bounded regular files opened without following symlinks; FIFOs and changes detected during reading are rejected. Failure diagnostics name only the fixed check section, not raw output. These are local safeguards, not a claim of complete firewall-state coverage or atomic capture. Compare using the same helper version before and after a normal upgrade. Native smoke lock fixture passed on one FreeBSD appliance; interruption and complete lifecycle serialization remain to be tested.

If a snapshot exits 2, run `python3 scripts/native_integrity.py diagnose` from the newer audit checkout before retrying. The command reports fixed per-check status categories for config read/parse/stability, native command execution, listener parsing and final snapshot schema, without hashes or raw configuration. It does not create a snapshot and must not substitute for a successful before/after capture. Use the same reviewed helper commit for both captures.

FreeBSD sockstat may report sockets without a file-descriptor owner using four `??` ownership placeholders. The listener fingerprint retains these records and their endpoints, including duplicates; it does not discard them. Partial unknown ownership and unsupported record shapes still fail closed. If parsing fails, diagnose includes only structural column counts, not socket details. Native acceptance of the updated parser is pending.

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

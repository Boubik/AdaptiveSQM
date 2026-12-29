# Configuration, service and recovery

[Back to README](../README.md)

## WAN discovery and diagnostics

The default interface is now `auto`. Discovery requires exactly one dedicated download and upload rule, both referring to the same interface, and all three probe routes must use that interface. The subsequent shaper snapshot, address and counter checks still apply. Missing or ambiguous rules or split routing prevent startup. An explicit interface override is still supported, including existing rc settings.

```sh
service adaptive_sqm doctor
# Or directly, independent of service configuration:
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --doctor --interface auto
```

Doctor reports the interface, scheduler IDs, live rates, effective bounds, profile, route and counter checks, and journal presence as JSON. It never sends pings, starts/stops the service, modifies state, or changes IPFW. Exit status 1 indicates a failed check; a passing result does not guarantee Internet connectivity. A recovery journal is expected while active. Do not delete it merely because doctor reports it.

An auto-discovered interface is pinned for the supervisor lifetime. It is revalidated after an outage; no automatic migration to a second WAN. Explicitly configure an interface if required:

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_interface=pppoe0
service adaptive_sqm restart
```

To return to discovery, set the value to `auto`. Multi-WAN and policy routing remain unsupported; route agreement for the probes does not prove that all forwarded traffic follows that path.

### Planned shaper changes

AdaptiveSQM stops on unexpected same-route shaper changes. Do not infer ownership from a rule name alone. Before applying a planned shaper change, stop AdaptiveSQM, verify the worker stopped and any recovery journal is resolved, apply the GUI shaper configuration, run doctor, then start the service. Automatic trusted reload integration remains future work; do not bypass an ownership failure.

## Latency profiles

All thresholds are excess RTT above the learned baseline, not absolute ping or a guaranteed ceiling. The normal reduction threshold is +30 ms by default, unchanged from RC2. Download's severe threshold remains 10 ms above upload's.

| Profile | Increase target | Normal reduction | Severe down/up |
| --- | ---: | ---: | ---: |
| `low-latency` | +3 ms | +5 ms | +30/+20 ms |
| `balanced` | +10 ms | +15 ms | +45/+35 ms |
| `performance` (default) | +20 ms | +30 ms | +60/+50 ms |
| `throughput` | +40 ms | +60 ms | +100/+90 ms |

Change the service profile (with independent console access):

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_profile=balanced
service adaptive_sqm restart
service adaptive_sqm status
```

For foreground runs use `--profile balanced`; the existing `--increase-rtt`, `--decrease-rtt`, `--severe-rtt` flags override individual preset thresholds. Invalid or unordered thresholds are rejected. Profile changes do not alter FQ-CoDel settings, rate bounds, or the control algorithm. Restart restores the previous session fallback when safely possible; the new worker recalibrates and starts from the live shaper. See [ROADMAP.md](../ROADMAP.md) for planned improvements and release gates.

## Continuous service (experimental)

Start in observe mode and inspect output before enabling active operation:

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_enable=YES adaptive_sqm_active=NO
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_interface=pppoe0
service adaptive_sqm start
service adaptive_sqm status
tail -f /var/log/adaptive_sqm/service.jsonl
```

Optional rc settings: `adaptive_sqm_interface` (default `auto`), `adaptive_sqm_profile` (default `performance`), `adaptive_sqm_min_down`, `adaptive_sqm_min_up`, `adaptive_sqm_max_down`, `adaptive_sqm_max_up`, `adaptive_sqm_python`, `adaptive_sqm_startup_timeout` (default 120 seconds). Both minimum settings default to `auto`; numeric overrides remain supported. Effective floors and policy are logged at startup. When observe and bounded active trials have been validated locally, explicitly enable continuous writes:

```sh
service adaptive_sqm stop
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_active=YES
service adaptive_sqm start
```

A separate supervisor monitors worker heartbeats (30-second timeout), requests termination, then kills a nonresponsive worker after another 20 seconds. On worker exit it attempts journal-based recovery if a journal remains. For a classified WAN interruption (route loss/change, counter reset or five missing probe quorums without two consecutive recovery quorums), the worker suspends writes and the supervisor retries with 5–60 second backoff. Each readiness attempt checks the shaper, counters, route and two consecutive probe quorums, each bracketed by unchanged route checks. A fresh worker recalibrates. A suspended journal retains the initial fallback on the same verified route and allowed rates; on a changed route with the same verified scheduler identity it archives the old journal and starts with the newly observed rates without replaying old rates. A changed scheduler identity during suspension now requires review even if the WAN route changed. An unexpected same-route shaper change, uncertain write or watchdog fault still stops active operation and may require manual recovery. A stopped service while offline may retain a suspended journal; resolve it before upgrading. A running supervisor PID alone does not establish worker readiness. `service adaptive_sqm status` reports installed version, configured mode, autostart and last runtime status (`/var/db/adaptive_sqm/status.json`). The service scripts have been exercised on PPPoE; actual log rotation and fault recovery remain unverified. Check that your OPNsense `newsyslog.conf` includes `/usr/local/etc/newsyslog.conf.d/*.conf`. Rotation is size-based (2 MiB at newsyslog checks, three compressed archives); it is not a strict disk usage cap. Routine service samples are logged every 10 seconds by default (`adaptive_sqm_log_interval=1` for diagnostic per-second logs); decisions, events and samples exceeding the delay threshold remain immediate. Sampling and control remain once per second. Foreground trial logs are not covered by this rotation rule.

```sh
service adaptive_sqm stop
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_active=NO
# disable startup entirely if desired
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_enable=NO
```

## Recovery

When no active worker or supervisor is running, inspect `/var/db/adaptive_sqm/recovery.json` and the live shaper. With the same WAN and scheduler configuration:

```sh
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --interface pppoe0 --recover
```

Recovery only writes if the recorded route, scheduler identity and expected rates still match, and fresh probe quorum is bracketed by the same route. If connectivity cannot be verified, recovery performs no new write. After manual restoration of the shaper, inspect and archive the journal rather than bypassing the guard. The journal records allowed before/after states before every write, including recovery writes. If recovery refuses, do **not** delete the journal blindly. Use the GUI or independent console to restore the known safe shaper configuration, inspect and archive the journal manually, then restart the service in observe mode. No exclusive lock can prevent an unrelated OPNsense GUI/IPFW process from racing an update; avoid manual changes while active. Do not assume the watchdog can undo every system-level failure.

## Manual tests

Check the running observe service with `service adaptive_sqm status` and `tail -n 20 /var/log/adaptive_sqm/service.jsonl`. Stop it before running a foreground trial. For a foreground test **without writes**:

```sh
cd /usr/local/opnsense/scripts/adaptive_sqm
python3 -u adaptive_sqm.py --interface pppoe0 --dry-run --duration 120
```

Check route support before an active test: `route -n get -inet 1.1.1.1`, and the equivalent for the other two targets, must show the configured WAN interface. If the actual platform syntax or rule layout differs, report the output. Do not bypass the route check.

With independent console access only, run a bounded active trial (30–1800 seconds), after the previous trial has stopped:

```sh
python3 -u adaptive_sqm.py --interface pppoe0 --apply --persist --duration 1800 \
  | tee /var/log/adaptive_sqm/active-v100rc1.jsonl
```

Wait until `baseline_ready:true` before stressing the connection. Monitor `applied`, `probe_result`, `decrease_result`, `restored`, `fatal` events and live `ipfw sched show`. A clean trial restores its initial rates. No fixed maximum is needed; a 2000 Mbps technical safety guard remains. Optional `--min-down`, `--min-up`, `--max-down`, `--max-up` use Mbps; optional `--increase-rtt`, `--decrease-rtt`, `--severe-rtt` are excess RTT in milliseconds. Floors are hard policy bounds, not a guarantee that latency can be controlled when the actual line falls below them.

## WAN interruption and interrupted upward probes (development)

A missing probe quorum freezes rate decisions immediately. Two consecutive valid cycles on the original route are required to resume decisions after a short outage; five missing cycles without that recovery trigger a suspended worker. This also covers an intermittent WAN that returns for only one cycle at a time. When a foreground active trial loses WAN or the service is stopped before quorum recovery, the journal is retained rather than writing fallback rates while offline. The foreground trial exits nonzero in this case.

An upward rate probe is journaled with its pre-probe and tentative rate pair before the write. Confirmation of gain or a verified rollback clears that field. On supervised reconnect, an unconfirmed increase may be rolled back to its pre-probe rate only on the original verified route, with the same scheduler identity, allowed live rate, fresh quorum and pre/post-write checks. If the route changed and the tentative rate is still present, stop for operator review; never replay an old rate onto a different route. If the original rate is already present and allowed, no rollback write is needed. An uncertain rollback disables automatic retries. Legacy journals do not carry the new field and cannot identify earlier unconfirmed probes.

This is conservative connectivity evidence, not proof that every Internet destination is reachable or that the DSL modem has synchronized. A remote ICMP outage may also trigger suspension. No modem reset, PPPoE reconnect command, interface restart, policy-routing change or second-WAN migration is introduced. Native PPPoE disconnect/reconnect and route-change acceptance remain pending; test only with independent console access.

During a classified reconnect, the overview can now display waiting for WAN/shaper readiness and elapsed reconnect wait even when worker measurements are unavailable. Short quorum interruptions and supervisor reconnect waits are separate observations, not measured end-to-end downtime. See monitoring.md for the exact timing and reset rules.

### Classified readiness and shaper changes (development)

Waiting status reports fixed diagnostic reason codes for interface discovery, shaper/route/counter readiness, missing IPv4, probe route mismatch, route check failure, changing route, or missing/pending quorum. A worker suspension logs a structured reason (including reset interface counters). These codes describe observed failure, not physical modem synchronization or a proven ISP/remote server fault. The existing log view displays these without raw network details.

Verified shaper differences are classified as scheduler ID, signature, or bandwidth changes (in that order). Active mode still stops on unexpected differences; matching UUIDs or an ID change alone cannot prove an authorized reload. No automatic rebind, replay or ownership exception is added. Use the planned shaper-change procedure above. The rc script also defaults a missing active flag to NO; explicit existing active settings are preserved.

## Native settings migration preview (development)

The current rc fragment remains the sole authoritative settings source. To inspect a proposed native model migration as root, without saving or applying anything:

```sh
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/management.py migration-plan
```

The CLI returns a validated proposed model, source revisions and fixed blockers. It includes startup timeout and log interval as well as current GUI settings. Unknown rc options, custom Python executable, pending recovery/setup, existing native model, binding/receipt migration, running service or concurrent input changes require review. The schema and class under contrib/experimental/mvc are not in the deployed UI manifest. The preview is not an authorization token, backup, or supported import format. Do not manually write its JSON to config.xml. There is no new save endpoint, runtime model reader, template generation, or automatic migration. CLI reports failure or review_required in JSON (management command exit convention remains unchanged).

Management now displays receipt-only setup review and journal state. A confirmed stop can succeed with a retained journal, but settings save/start/restart remain blocked until recovery is resolved; a normal active journal is not by itself a fault. Missing active configuration defaults to observe in both rc and management. Explicit active settings are preserved.

## Cumulative upgrades and automatic migration contract (development)

Use the newest supported installer directly; no intermediate release sequence or separate normal migration command should be required. The upgrade path is state-based, not a chain of release numbers: it checks the actual installed files, validates the plain rc fragment, applies a combined core/UI/ownership and installed-version metadata transaction (unless UI is explicitly skipped). Missing optional rc values continue to use runtime defaults; the existing rc fragment is preserved byte-for-byte on a normal upgrade, including explicit active/autostart values. Missing active defaults to observe in the new code. A missing local fragment on an existing installation must not enable the service or create settings over system rc configuration. Unknown plain rc options are retained; unparseable/custom shell configuration requires review rather than being evaluated as migration input. Future native MVC cutover must be an automatic, idempotent installer step after native validation, not a mandatory separate CLI command. The experimental native model is not activated yet.

File replacement holds management, supervisor and writer locks after the old service has stopped. It creates exclusive backups with SHA-256 receipt, replaces changed files atomically, verifies content/mode, and restores prior files on ordinary copy failure when their identity is still known. After interruption, running the same or newer installer attempts verified rollback of the pending upgrade receipt before version detection, then continues installation. A modified/missing backup, unrelated destination, live service or unresolved shaper recovery journal blocks recovery. The new rc/supervisor/management entry points refuse to start/save against a pending core upgrade. The receipt is not a shaper recovery journal; never delete it to force startup. The old rc script cannot honor this guard until replaced. The transaction covers fixed core files, owned UI files and their manifest (unless --no-ui), and installed.json metadata. It does not include service start, native configd activation, explicit mode changes, configuration XML or removal of empty directories. Once file replacement is committed, a configd activation failure is reported separately. A private UI activation receipt tied to the manifest SHA-256 remains until configd restart and all fixed read-only action probes succeed. Re-running the installer automatically retries activation even if all files already match. Deferred activation also retains the receipt; `--no-ui` leaves it untouched. Activation takes the management lock but does not roll back a running controller. If a copy fails after stopping the service, inspect status; restart is not automatic on uncertainty. A restarted installer does not assume the service should restart after a crash. `install.sh` is the sole normal entry point; the UI helper checks and activates but no longer copies files directly from its CLI. Backups are retained; no deletion/retention migration yet. No history or shaper objects are rewritten. Native power-loss, filesystem, boot and old-release integration testing remain open.

Recovery additionally refuses unexpected live rates even when a WAN route changes, validates private journal structure before use, and refuses pending upward-probe rollback outside current configured bounds. A route change during an uncommitted bandwidth write is a fault requiring guarded recovery, not an ordinary WAN retry. The post-write route check adds commands only on a write. A verified new WAN with unchanged/previously allowed rates can resume without replaying old limits. Do not delete an unresolved journal to force startup.

After a readiness timeout at interface discovery or shaper verification, the supervisor may report `setup_required` only when the supported persistent model has no shaping objects or external target references and the live inventory verifies emptiness, with a stable config read. Otherwise normal readiness failure remains. This diagnostic does not authorize creation or replace explicit setup verification. Binding changes and setup mutations also refuse an incomplete installer transaction.

## Verified stopped shaper reload handoff (development)

This root-only workflow is for applying an **unchanged** dedicated supported shaper configuration through the existing native OPNsense GUI. It is not an automatic live reload, does not authorize changes to UUIDs, scheduler IDs, rates or policy, and does not prove that a reload actually occurred. OPNsense may affect other network traffic when applying a shaper. Use independent console access. Stop AdaptiveSQM and all trials normally and resolve any recovery journal first.

```sh
service adaptive_sqm onestop
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --prepare-reload
# Apply the unchanged shaper via OPNsense GUI, then verify:
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --finish-reload
# Only after success, explicitly restore the previous service state.
service adaptive_sqm onestart
```

Pass the same configured --interface and --probe-targets to both handoff calls if non-default. The preparation pins a hash of the complete config XML, saved or verified legacy UUID relationships, binding policy, WAN route, probe targets, persistent rates and live scheduler signatures. The full model must consist of the two dedicated enabled pipes, queues and rules, without detected external target references; the live inventory and snapshot must corroborate the pair and its configured rates. Both steps independently verify online quorum, repeat the model/live/route checks and hold management, supervisor and writer locks. No IPFW writes or config XML edits occur. The private reload-pending.json receipt blocks new writers, service startup, settings/setup/binding changes and upgrades until finish verifies the identical evidence. An interrupted preparation can be resolved with finish if nothing changed (including if the operator did not apply the reload). If any evidence changed or is uncertain, retain the receipt and investigate; do not delete the hold just to force startup. No automatic adoption of a different scheduler ID, changed model, different route or unexplained reload. Native verification and an authenticated integration with the OPNsense apply mechanism are still required before unattended reloads.

## Repairing incomplete installations (development)

When the main controller is missing, the installer uses a bounded, validated installed.json version record to distinguish repair from a fresh install and enforce downgrade policy. Existing core/GUI files or rc settings without any usable version evidence require review instead of being treated as a fresh installation. A valid installed controller with missing, malformed or mismatched metadata can repair that metadata via the ordinary installer. Existing settings are not silently reset in this process. This is not proof of source authenticity; continue verifying release archives.

## Safe file uninstall and optional backup retention (development)

Use the same release checkout as the installed core. With independent console access:

```sh
sh install.sh --uninstall-check
service adaptive_sqm onestop
sh install.sh --uninstall
```

The check lists fixed removal destinations and does not stop the service. Actual removal requires the service and foreground trials to be stopped, no shaper recovery or reload hold, and exact core file content from the matching checkout or verified GUI ownership. Unknown or modified files block removal. The file transaction backs up each removed file with verified digests; a schema-2 receipt allows the ordinary installer to restore interrupted removal before retrying. The configd action file is removed before its backend; the rc script is removed last. Native configd restart and cache invalidation follow commit; if activation fails, repeat the same uninstall command. No automatic shaper changes or config.xml edits. The rc fragment (including existing enable/active values), installed version record, state, history, logs, binding, setup receipts, backups and directories remain. With the rc script removed, the service cannot start normally; reinstall preserves the prior settings and may restore autostart on the next boot. There is no purge option, no deletion of shaper objects, and no guarantee of rollback for previously unverified local modifications. Use the matching or newer installer to reinstall, not manual copying of backups.

```sh
sh install.sh --backup-check
# Stop the service normally before the explicit cleanup:
sh install.sh --prune-backups
```

Cleanup is opt-in, never part of a normal upgrade. Retain the five newest recognized timestamped groups (ordered by newest member mtime) and every group with a member less than 30 days old; future timestamps are retained. Only fixed known backup filename patterns under the managed program directory are eligible, including legacy rc backups. Legacy backup content is not authenticated by a historical manifest. Unknown names are untouched; unsafe files and pending recovery/upgrade/reload block cleanup. The scan bounds eligible entries and hashes one file at a time, rechecks identity before removal and holds the management, supervisor and writer locks. Pruning itself is irreversible and not a group-atomic operation; retain independent backups. Log and trial-log retention are separate. Native filesystem, service removal, configd cache and interrupted removal tests remain required.

## Read-only release discovery (development)

Run `service adaptive_sqm updates` for stable or `service adaptive_sqm updates_rc` for stable plus release candidates. A development checkout can run the equivalent `sh install.sh --check-updates` or `--check-updates-rc` against the installed version, even before installing the new checker. The default installation and service startup do not contact GitHub. There is no timer, persistent update cache, GUI endpoint or automatic install. The output reports the installed and selected release versions, comparison result and a locally constructed official release URL. Stable uses GitHub's latest published stable release; candidate mode selects the highest supported version among the first 20 listed releases, including stable. Draft, unsupported version syntax, prerelease mismatch and missing/not-uploaded expected assets are ignored. Unknown HTTP, TLS, JSON or availability errors report an unavailable result, not up to date. The CLI uses a 5-second socket timeout and a 15-second process alarm, subject to platform signal/DNS behavior, and reads at most 512 KiB plus one byte. No credentials or redirects. GitHub receives normal connection metadata, not firewall configuration or measurement history. The version order is shared by install comparison, including legacy two-component releases and numeric RC suffixes. Release discovery is not signature or checksum verification: review the release and verify artifacts independently. No unreviewed downgrade or installation occurs.

## Worker readiness (1.16.0-rc2+)

`service adaptive_sqm health` reads bounded local supervisor and worker status, distinguishing starting, waiting_wan, waiting_metrics, calibrating, no_quorum, ready, reported terminal states, pending upgrade/reload and unknown state. A ready result requires fresh matching worker/supervisor metrics, live PID checks, quorum and baseline readiness; it is not a new live probe or a guarantee of link health. The installer polls for up to 15 seconds after requesting service start and reports incomplete readiness separately from successful file installation. Slow WAN initialization remains normal; no additional restart, rollback or shaper write is triggered by this check. Exit status 1 indicates readiness not confirmed, not necessarily a failed service. Existing process status and doctor remain separate checks.

## Normal-upgrade restart intent and installer serialization (development)

Mutating invocations of `install.sh` acquire one private persistent installer lock via Python BSD-style `fcntl.flock` on an inherited shell file descriptor (avoiding version-specific `lockf(1)` syntax) before recovery and file preflight, and hold it through the normal stop/copy/start/configd steps. The lock file is not removed; its existence alone does not mean an installation is running. The shell closes its lock descriptor for direct service operations to prevent a long-lived daemon from retaining it. Read-only previews and release checks do not create a lock. This serializes cooperating installers, not arbitrary root commands or older installer versions; native descriptor inheritance and interruption tests remain required.

Before an ordinary update of an already running service, the installer records a private `install-resume.json` containing old/target versions and hashes of the local rc fragment, /etc/rc.conf and /etc/rc.conf.local (including absent files). It never stores configuration contents. A subsequent normal installer run with matching/newer source and unchanged hashes first recovers any verified interrupted file transaction, then completes file installation and starts a confirmed stopped service if necessary. An already running service is not restarted on a no-copy retry. Unexpected version, configuration changes, unsafe files, unresolved shaper recovery when stopped or unknown service state block automatic restart. The intent is cleared only after the target version metadata and running service are confirmed and GUI activation step completes (or is explicitly deferred/skipped). This is not a guarantee of calibrated readiness; the separate health report still applies. Explicit mode changes are not automatically replayed. To intentionally keep a previously running service stopped after an interrupted ordinary upgrade, stop it normally and use `sh install.sh --cancel-resume`; this requires verified file recovery first, and no outstanding shaper recovery/reload. This cancels restart intent, not the installed version or autostart configuration. A future boot can still start the service if autostart is enabled. Manual stop during an interrupted upgrade is otherwise indistinguishable from installer stop. System rc scripts may reference other configuration sources not covered by the three hashes. Native power-loss, concurrent service operations and custom rc setups are not yet certified.

If RC3 reports a 45-second onestart timeout but `service adaptive_sqm health` is ready, do not remove recovery or installer receipts manually. From the exact RC3 checkout, run `sh install.sh --check`; if no files require replacement, repeat `sh install.sh` to finish the retained activation/resume receipt without stopping the healthy daemon. Use independent console access. The development managed-start fix disconnects captured stdio from daemon children; service logs remain in service.jsonl. It does not treat a timed-out start as success.


### RC8: operating rate continuity (controlled candidate)

The isolated runtime keeps configured recovery rates, advisory learned peaks and
settled operating rates separate. The private root-owned `operating-rates.json`
contains just the last independently confirmed gain or verified congestion
reduction per direction; it never learns from a tentative increase or a rollback.
Positive checkpoints are coalesced for five minutes (first save immediately),
flush on clean shutdown/epoch transition, and genuine reductions persist promptly.
Sustained fresh clean load may refresh the same confirmed rate; idle time does not.

After a verified reload or ordinary restart, a checkpoint no older than seven
days may resume its exact rates, once a full fresh calibrated clean RTT
observation is available. It must match the pinned installed source, configuration,
native topology, route fingerprint, configured recovery pair and bounds.
An expired individual direction falls back to the configured rate. Changed
source/route/topology or an invalid checkpoint never authorizes a warm write.
Current RTT calibration is separate: after router reboot it needs fresh
idle reference observations. No speedtest or saturated traffic is required to
restore valid operating rates. An already committed new regulation decision
takes precedence over a startup checkpoint.

The trusted broker alone performs the per-direction journaled resume with fresh
native identity, route, quorum and readback checks. No worker-provided target,
log reconstruction, persistent XML modification, or recovery anchor change is
allowed. Shutdown still restores configured rates; a verified reload can briefly
show configured rates while the runtime waits for fresh clean evidence.
Ambiguous mutations are terminal with the existing durable recovery receipt.
After an upgrade from a version that did not have this checkpoint, let the
controller independently confirm rates at least once; old advisory hints are
not migrated into write authority.

The read-only trial report exposes `operating_rates` and the bounded
`isolated_operating_checkpoint` / `isolated_operating_resume` events. Persisted
rates in the report are historical, not proof of live scope or readiness.


### RC9: recovery of an interrupted isolated controller (controlled candidate)

A fresh counter interval can follow a slow write/rollback while the older
controller sample clock exceeds its five-second window. RC9 treats that
distinct gap, known IPC timeout/disconnect, and a kernel-observed pre-dispatch
SIGKILL as eligible for controller replacement in continuous service mode.
The old process is reaped; the broker retains its original exclusive lease
and exact journal. Two fresh quorum observations, matching native ownership
and non-regressed counters (or existing settled epoch reconciliation) are
required before a replacement can regulate. Same-generation calibration is
preserved only when its proof survives. Persistent operating checkpoints are
unchanged.

An acknowledgement lost **after** a fully verified broker transaction cannot
authorize replay. If an upward experiment remains unconfirmed, only its
exact journaled rollback may occur after original generation, receipt and
fresh quorum checks. No unresolved write, unexpected live rate, malformed
message, invalid proposal, or unknown process exit is automatically accepted.
Repeated controller interruptions back off from two seconds to five minutes;
known replacement-launch resource errors or readiness timeouts back off too.
The service reports a controller recovery pause and continues verifying
ownership rather than writing rates while awaiting replacement; an explicitly
verified pending rollback is the sole exception. A broker/supervisor or host
crash is a different failure boundary and can still require stopped recovery.
A memory-exhausted machine may also fail to execute even read-only checks.

Native trial evidence to collect: matching candidate commit, fresh readiness,
controller recovery started/completed events and durations, retained checkpoint
and observed shaper pair, no unconfirmed receipt after recovery, and a clean
stop/start plus overnight firewall reload. Do not induce system-wide memory
exhaustion on a production firewall.


### RC10: boot recovery readiness and autostart (controlled candidate)

A host reboot is not the same as a controller or broker crash. If
`adaptive_sqm_enable=NO`, a manually started service stops at reboot
and will not be launched again by the boot service. The installer preserves
that choice. To explicitly opt into automatic boot startup **after local
candidate acceptance**, use:

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_enable=YES
service adaptive_sqm onestatus
```

This does not start a stopped service; use the documented start path.
Do not enable it simply to bypass a recovery refusal. A same-boot fault
still requires the ordinary guarded review. RC10 compares the current
kernel boot ID with the private journal provenance and reports only
`journal_boot_relation` (current/previous/unknown), not the identifiers.
This is diagnostic only: a previous boot is not itself authorization.

During continuous isolated startup, verified old-boot retirement waits
out explicitly classified transient route/quorum or coherent observation
freshness loss **before the first archival write**, releasing the vendor
lease between checks. The exact original receipt remains pinned. Unknown
source, changed pair, changed receipt, invalid bounds or any failure after
an archive attempt remains terminal. No stale intent or saved baseline
is replayed; a new boot requires fresh RTT reference before an exact-scope
operating resume. A missing or changed boot ID cannot authorize recovery.
No same-boot automatic supervisor restart or host memory policy is enabled.

If a previous version left a journal after actual reboot, start that
installed version first with the existing supported settings, let it
perform its own verified boot retirement, then stop cleanly before
installing a new candidate. If the review refuses, keep the receipt and
inspect the supported stopped recovery review. Do not remove private
state or run a competing shaper while waiting.

Observe `isolated_boot_recovery_wait`, `isolated_boot_recovery`, and
`isolated_operating_resume` in the logs and collect the exact-commit
report. Test automatic boot startup only with independent local console
access and planned maintenance; do not intentionally exhaust swap on
the firewall. Host kernel resets and memory exhaustion require separate
system diagnosis.


## Stopped operating-rate promotion (1.18 development)

The configured OPNsense pipe bandwidths are the recovery anchor. An ordinary
AdaptiveSQM stop restores that anchor; an OPNsense reload or reboot can also
reinstate it. The operating checkpoint is separate and is not configuration.
Do not use manual ipfw changes or edit config.xml to promote it.

A new experimental root-only tool allows preview and explicit save
of the settled pair while the service is stopped, autostart is disabled and
there is no recovery, setup, reload or installer transaction pending:

```sh
/usr/local/bin/python3 -B scripts/native_operating_review.py
```

The preview makes read-only checks and ICMP probes (cooperating lock files
may be created). It requires an exclusive supported native shaper, explicit
UUID binding, an intact dedicated service identity, identical configured and
live rates, matching unexpired operating checkpoint scope, and fresh native
route/quorum/inventory observations. It proposes only directions with valid
settled entries; an absent or expired entry leaves the configured value alone.
If there is no matching change it refuses. Do not copy raw checkpoint values
into the configuration just to bypass this check.

After independent console access, verified backup, native candidate acceptance
and explicit operator review, the same checkout can save the exact preview:

```sh
/usr/local/bin/python3 -B scripts/native_operating_review.py --save-confirmed TOKEN
```

Before the native save is dispatched, the tool durably creates an operating
promotion handoff in the existing reload-pending receipt. This blocks service
start, installer, binding changes and setup. The helper locks the native
configuration, checks its complete hash, validates the exclusive UUID-bound
objects and saves changed bandwidth fields via the TrafficShaper model. The
filter reload lease is not held across the PHP save. Afterward the tool checks
the expected scope and actual native pair. It does not Apply, reload, start the
service, or alter the recovery journal.

Inspect the result, then preview the pending handoff:

```sh
/usr/local/bin/python3 -B scripts/native_operating_review.py --pending
```

- `saved_apply_required`: inspect the pipes in Firewall > Shaper > Pipes and
  Apply manually in OPNsense; repeat the pending preview.
- `promoted_anchor_verified`: both configured and live rates match the
  planned target; use the **new** confirmation token to finish.
- `original_anchor_verified`: the original configured and live pair is still
  exact; the same finish operation retires the handoff without saving again.
- Any unknown outcome or changed route, saved binding, rc settings, native
  identity or selected model scope: stop and inspect the configuration and
  history. Do not remove the receipt or replay a possibly committed save.

```sh
/usr/local/bin/python3 -B scripts/native_operating_review.py --finish-confirmed TOKEN
service adaptive_sqm onedoctor
```

Only after successful reconciliation and doctor should the administrator start
the service separately. Reconciliation performs no pipe write and does not
prove that a reload occurred. The new configured pair becomes the recovery
anchor after Apply; auto floors derive from that anchor and old exact-scope
checkpoints are not relabeled or renewed. Keep the service stopped and its
autostart setting disabled throughout. A changed native numeric ID or route
may require manual review; the tool deliberately refuses ambiguous ownership.

The Settings page and trial report show only a redacted receipt hint, not proof
of a pending or successful save. Manual review does not install a periodic writer or
automatic clean-stop promotion. Native PHP/model, save/apply, interrupted
dispatch and changed-anchor restart tests remain required before broader use.

### Optional automatic selection after a clean stop (1.18 development)

Settings → Save stable rates on Stop is off by default. Enable separately
after configuring active isolated mode, saved UUIDs and disabled autostart.
The preference is bound to the current rc settings and UUID binding. Recheck
it after changes. GUI Stop and service adaptive_sqm onestop capture the running
session and recheck it after stopping. Restart, Apply & Restart, installer
stops and faststop skip this path. Use Restart for routine cycling.
An explicit onestop from another automation also counts as Stop.

By default saving changes the native model only. The live pipes remain at
their restored rates until manual Apply. To also apply, separately enable
**Enable automatic Apply** in Settings. Existing preferences default to off
for Apply. Disabling Save clears Apply consent. The policy revision is pinned
before Stop. Neither --auto-after-stop nor a pending receipt triggers Apply.

On a new eligible Stop save, the helper checks the saved configuration and
runs the two OPNsense template reloads (Shaper then IPFW), then shaper reload
and ipfw reload via configctl, requiring OK each time. This can affect traffic
and activate unrelated pending IPFW changes. Use independent console access
and avoid concurrent configuration changes. Configuration checks between steps
cannot make the four vendor calls atomic. Each call times out after six seconds.
A timeout does not cancel a queued configd job. Wait for configd to settle,
inspect the pending state and never blindly retry. The service stays stopped.
The helper closes the receipt only after repeated exact promoted observations.
Partial reload, timeout or drift leaves startup blocked for operator review.

For manual Apply or interrupted operation: Check the pending handoff with the installed helper
/usr/local/opnsense/scripts/adaptive_sqm/native_operating_review.py --pending
and follow the verified finish procedure above. Do not retry an uncertain save.

A root-operated maintenance script can invoke the following from the matching
source checkout after a deliberate service stop. Nothing is scheduled or
enabled by installation. Do not attach this to shutdown or ordinary restarts.
The check and save each require a stopped, autostart-disabled service.

    /usr/local/bin/python3 -I -B scripts/native_operating_review.py --check-auto
    /usr/local/bin/python3 -I -B scripts/native_operating_review.py --auto-after-stop

The first command only previews eligibility. The second explicitly authorizes
one automatic selection and native save without pasting a token. It repeats
the normal scoped checkpoint and live checks. It requires a matching clean
SIGTERM stop within five minutes and 16 consecutive recent minute summaries
spanning at least 15 minutes. Both directions must match the candidate
throughout each sampled window, including minima and maxima. A change of
at least 3% in either direction qualifies the pair. History can veto a
candidate but cannot supply rates. A private attempt record prevents another
automatic attempt within 24 hours, even after a failed save. Manual reviewed
saves remain independent. Missing or unstable history means no automatic save.

After a save, use the pending preview, manual Apply and verified finish above.
A pending handoff blocks startup. If no eligible change exists, a nonzero
exit is expected. Inspect the reason and any pending handoff before starting.
This is experimental. Verify on a disposable OPNsense system first.


### Last automatic save attempt

Refresh Settings or inspect stop_save in the compact trial report. The age is
relative to refresh. This is a historical diagnostic, independent of the
current receipt. A skipped save does not mean the limits were changed. Step
errors identify the template or reload that did not acknowledge success.
A timeout can leave work in progress. Inspect --pending before intervening.
Only a timestamp, schema and known result code are written to last-stop-save.json
once per returned Stop attempt. A killed helper or failed diagnostic write can
leave an older result. Recovery decisions never use this file.


### Overview load and command diagnostics (1.18)

Recent views fetch all data on entry and manual refresh. Between full
refreshes, the fixed overview_live action omits history and WAN availability
summaries. The next automatic refresh at least 60 seconds after the last
full response reads them again. Archive views keep their existing cadence.
Hidden tabs suspend polling. A visible tab with auto-refresh enabled requests
a fresh full view. If the live action fails the page falls back to full reads.
Confirm configd activation before testing, especially after --install-only.

Runtime diagnostics break out session-average calls per second and mean
elapsed milliseconds per invocation for ping, route, ifconfig, netstat and
ipfw. Concurrent calls may overlap. Elapsed time includes waiting and does
not measure command CPU. Missing counters or timings show as unavailable.
No additional probes or shaper calls are issued by the live action.

### Stop progress and recent performance (1.18.0-rc4)

Refresh Settings or use the matching checkout's read-only report:
```sh
/usr/local/bin/python3 -B scripts/native_trial_report.py --brief
```

The Stop estimate uses the journal's initial pair and the stored, age-eligible
checkpoint (initial value for an absent direction). It does not read live IPFW
or verify checkpoint scope. A checkpoint may lag the live rate. A pending
transaction, stale status, tentative change, cooldown or a difference below
3 percent in both directions can prevent a save. Even with 16 qualifying
windows spanning at least 900 seconds, Stop must independently revalidate the
session, binding, policy, checkpoint and shaper. Refresh after changing policy.
An unavailable estimate never overrides a Stop decision.

Recent performance uses differences between cumulative counters in at most
16 contiguous minute records, including rotated history. It measures broker
and reaped child CPU as a percentage of one core. The sample and write counts
cover only the interval between the oldest and newest accepted records.
Gaps, process changes and counter resets break the interval. No additional
traffic, native commands or periodic disk writes are required for these fields.
A report version mismatch makes health unknown. Run the matching checkout
with --expect-commit before diagnosing an apparent fault.

### RC5 counter trials on FreeBSD

Use a reviewed checkout on a clean stopped target with a compiler. Keep a
running soak uninterrupted. These commands do not stop the service, resolve
receipts, apply settings or enable a backend. Run only after resolving any
pending Stop promotion and verifying that the stopped shaper matches XML.

    /usr/local/bin/python3 -B scripts/native_counter_shadow.py --compare --samples 20
    /usr/local/bin/python3 -B scripts/native_counter_shadow.py --sparse --reference-endpoint --samples 20 --sparse-epochs 2
    /usr/local/bin/python3 -B scripts/native_trusted_measurements.py --native-counter-reference-poll

The comparison alternates the order of the normal indexed CLI observation
and the experimental reader under the same guard. It costs extra netstat
calls. The control reads never extend the candidate parity deadline.
Compare total CPU including reaped children. A negative candidate minus
control delta indicates a saving in the reader only. Repeat under load.
The sparse trial additionally rotates the reader and carries the final
direct high-water mark across rotations. At normal cadence the first trial
uses 5 candidate and 20 control netstats, the second uses 6 candidate
netstats. Time deadlines can add checks.

The third trial sends probes. Prime, full reads and final verification use
one CLI endpoint between two same-index direct reads. Only telemetry can
use direct-only points. A full interval starting on such a point is
discarded and re-primed. Compare with --native-counter-paired-poll at
similar load and check counter_endpoint_coverage, counter_transitions_discarded
and measurement_combined_cpu_ms. Setup and final checks are outside the
measurement window. Refusal or incomplete coverage precludes adoption.
The installed continuous service still uses CLI counters.

### RC6 combined measurement trials

During a running soak the following offline simulation is available from the
checkout. It uses synthetic counters and packets, with no native observations
or real probes. Its counts are not a performance estimate.

    /usr/local/bin/python3 -B scripts/virtual_native_pair.py

For a separate clean stopped FreeBSD test with compiler and independent
console access, first verify all pending Stop and Apply receipts are
resolved. Do not remove locks or recovery files. Run one of the following.

    /usr/local/bin/python3 -B scripts/native_trusted_measurements.py --compare-native-pair
    /usr/local/bin/python3 -B scripts/native_trusted_measurements.py --native-pair-poll

The comparison runs CLI then the combined trial with 20 emitted samples
each. The second command runs only the combined trial. Both send real ICMP
to the configured targets. The native round uses three connected sockets
reused within the profile, with independent address checks. Verified counter
endpoints retain CLI reference checks. The command neither installs a
backend nor changes the shaper. Keep a running service undisturbed.
A lease failure with lifecycle_lock_busy means lock contention, which can
include maintenance. lease_preflight_failed requires checking preflight and
lock permissions. No retry or control action follows either refusal.

Compare source_cost and combined_delta_ms_per_sample separately. Negative
deltas indicate lower CPU in this run. Check traffic, observation mix,
per-target replies and discarded transitions before comparing. CPU includes
reaped child processes. Probe source costs include local address checks.
Outer guard commands affect total cost. No setup or final parity cost enters
the timed source comparison. Profiles acquire independent leases and must
agree on the stopped fingerprint. This cannot ensure identical traffic.
No raw socket or compiled counter library is enabled in the continuous service.

### RC8 continuous native light telemetry (explicit trial)

The default remains CLI. This option is for the isolated continuous active
broker with saved UUIDs. The worker has no source selector, library path,
compiler arguments or socket descriptors. It receives ordinary measurement
frames. The CLI remains responsible for calibration, strict state checks,
pending gains, resume, writes and recovery. Light frames can influence
controller history but cannot authorize a write. Native RTT never updates
the CLI reference or requests accelerated calibration.

A running soak can use this offline replay from the checkout. Only a
temporary virtual journal is written. No service access or real traffic.

    /usr/local/bin/python3 -B scripts/virtual_native_light.py

For a target trial use an independent console. After a clean stop review
any Stop promotion first. Use the candidate suite and RC6 comparison
described above at idle and under load. Check the combined cost, coverage,
replies and transition count. Then exercise the actual combined WAN and
echo adapter for 20 rounds, spaced at least a second apart. This sends
three requests per round to configured targets under the stopped lease.
The CPU and wall times include periodic CLI parity and exclude the outer
stopped guards, sleep, compilation and setup. No controller or shaper writes.

    /usr/local/bin/python3 -B scripts/native_counter_shadow.py --wan-light --samples 20

Expect ok true, state active, 20 rounds, zero fallbacks, at least two
checks and 40–60 replies. Investigate losses before a long run. On a
busy lease, leave the running service alone. A false result means the
trial was refused or incomplete. Do not select the mode on that evidence.

After installing this candidate while stopped,
use its matching checkout to select the optional mode for the next start.

    /usr/local/bin/python3 -B scripts/native_light_policy.py --enable
    service adaptive_sqm onestart

The helper holds the stopped lease and checks installed bundle bytes against
the checkout. It writes only a private policy under the service state
directory. No automatic start, shaper reload or XML save. Consent is
scoped to the version, saved binding and counter C source digest. With
a matching policy the root broker uses the verified in-memory C source,
a private temporary build directory and /usr/bin/cc (8 second compiler
timeout). No saved binary is reused. The broker owns three non-inheritable
connected raw sockets for the configured targets. One local IPv4 is
required. Every direct getifaddrs snapshot supplies AF_LINK counters and exactly
one local IPv4, bracketed by matching interface indices. A new IPv4
or inconsistent bracket ends this adapter. On first use and at reference
boundaries (10 reads or 10 seconds) verify netstat index/counters and
check the CLI address and target routes before sending the next echo.
Direct samples are not a replacement for continuous route validation.
Regular CLI checks still bound light runs.

Check Log File / lifecycle or use the following read-only command.

    grep '"isolated_native_light"' /var/log/adaptive_sqm/service.jsonl | tail -10

Active is logged on the first successful light round and every 3500
successful rounds. Check timestamps. Absence of an event does not prove
activation. Setup failure uses CLI. A native fault, missing native quorum,
local IP change or index drift retires the pair for this epoch. Independent
CLI identity, route, journal and counter checks can still stop regulation.
A fresh verified epoch can allocate new sockets. The CLI thread pool stays
available. After a native tail the first full sample supplies a new endpoint
only. A load transition may therefore delay action by one sampling interval.
Compare recent CPU, ping, netstat, route and ifconfig counts at matched load.
The benchmark does not establish a production saving.

To return to CLI at the next start, while stopped with no pending handoff:

    /usr/local/bin/python3 -B scripts/native_light_policy.py --disable

The selector does not stop or restart a service. Explicit Stop can trigger
the separate Stop save and Apply policy. Do not remove locks or receipts.

### RC8 long-run comparison

Run the matching checkout while the installed service is healthy.

    /usr/local/bin/python3 -B scripts/native_trial_report.py --brief
    /usr/local/bin/python3 -B scripts/native_trial_report.py --interval-seconds 120

Compare the same workload with CLI and light mode independently. Keep
the sample interval and targets fixed. The Overview diagnostics and brief
report contain session totals. The interval report contains differences
and start/end states. Reads include both sides of a parity bracket and
tentative traffic checks. Rounds count completed native echo quorums.
Checks count successful counter brackets. Fallbacks count retired pairs
or failed setup attempts. Active means last successful native operation,
even during intervening full CLI polls. Waiting means the next light
round has yet to complete. CLI includes absent or nonmatching policy.
No additional per-sample file or log is created. The older ping command
count estimates CLI traffic only when native echo is selected.

### 1.22.0-rc13 WAN verification and recent performance

Run the offline checks below on the candidate checkout. Leave an ongoing
firewall trial on its installed release and use the matching trial reporter.

```sh
python3 -B scripts/virtual_flow_cost.py --edge-matrix
python3 -B scripts/virtual_flow_cost.py --load-matrix
python3 -B scripts/virtual_flow_cost.py --pressure
python3 -B scripts/virtual_flow_cost.py
python3 -B scripts/virtual_inventory_cost.py
python3 -B scripts/virtual_publication_soak.py --hours 72 --backoff --advice
node tests/test_dashboard.js
```

The sparse adapter may use the last independently verified WAN spelling
during the fourth route comparison if the reference is younger than 20
seconds and fewer than 29 address reads have used it. The third comparison
still uses the 13-second and 12-read limits. Both now require a CLI route
reference at or after the address reference. Each observation checks fresh
native address data and the interface index. Sharing gives no time credit.
Forced parity, pending recovery and changed addresses cannot use this path.

Compared with RC12, the 15 sustained profiles use 689 modeled ifconfig
calls instead of 697. The 29 edge profiles use 1,202 instead of 1,203.
Both matrices preserve all controller frame counts and the route, netstat
and shaper command counts. The pressure replay exercises 15 pairs of
scheduler occupancies, with a malformed flow before the second scheduler
and a malformed final queue flow in each case. The XML duplicate fixture
measures rejection after the document has been parsed. These simulations
cannot establish native FreeBSD speed or compatibility.

The trial report adds `fallback_history.latest_segment`. Its boundary
is the last visible rate-bounds, fault or supervisor-finished event, or
null for the start of the bounded tail. Overlapping matched intervals
count once in `union_seconds`. Missing pairs, ambiguous starts, invalid
times and reversed clocks leave the duration unknown. This segment can
start partway through a session. It gives no WAN downtime estimate.

For the availability checkpoint tradeoff and the new version comparison,
see [monitoring](monitoring.md). Recovery and rate writes remain separate.

### 1.22.0-rc12 transition parity and long backoff

Use the RC11 offline checks below. In the 450-cycle, one-second replay with
four busy samples every 40 cycles after warm-up, CLI shaper triplets fall
from 37 to 34. Both runs deliver 429 controller frames and 184 route
observations. The 100-cycle pulse pattern saves one modeled netstat call.
The 15 sustained profiles retain the RC11 command counts. The fresh
entry still checks CLI against the native reader and the exit reads the
kernel again. Forced polls, writes and recovery retain their guards.

The 72-hour backoff simulation with advice publishes 12,888 metrics files
instead of 12,960 with the same 252,720 samples and 4,248 archived minutes.
Only the replaceable view during prolonged healthy WAN fallback waits
up to 20 seconds after 60 repeats. The heartbeat is independent.
Logical payload excludes filesystem overhead and physical device writes.

Recent version comparisons include time above 5% of one core. P95 needs
at least 20 eligible buckets per version and weights bucket averages by
duration. Compare similar traffic mixes. The release summaries do not
measure instantaneous peaks. Validate the synthetic routing and shaper
results on FreeBSD before adopting this candidate.

### 1.22.0-rc11 slow load and adapter costs

Run the RC10 replays below plus `python3 -B scripts/virtual_flow_cost.py --edge-matrix`,
`python3 -B -m unittest discover -s tests -p test_native_combined.py` and
`node tests/test_dashboard.js`. At exactly 2500 ms the synthetic 300-cycle
run makes 48 CLI triplets (RC10 made 90), with 330 observations, 298
controller frames and two discarded transitions in both runs. That is the
maximum accepted interval. Keep the normal one-second schedule. A longer
gap remains invalid. A paired renewal always takes a new CLI reference.
A fresh mixed follow-up may bracket its mandatory CLI counter after four
seconds, without extending the counter lifetime.

The two new advanced charts use ratios of recorded rates within each
bucket. Fast share uses native rule reads as its denominator. Command
share uses all external calls. Neither estimates CPU time. Missing values,
zero denominators and inconsistent shares leave gaps. No extra polling
or history fields are required. Use the matching reporter for the private
rates_v1 snapshot. The 72-hour backoff simulation measures JSON bytes,
excluding filesystem overhead. Check real routing socket behaviour,
fallbacks, CPU and write rates on FreeBSD before deployment.

### 1.22.0-rc10 high occupancy and publication

Run these simulations on a development checkout. Neither requires live firewall access.

```sh
python3 -B scripts/virtual_flow_cost.py --pressure
python3 -B scripts/virtual_probe_publication.py
python3 -B scripts/virtual_publication_soak.py --backoff --advice --hours 72
```

Pressure cases list download/upload counts for each of the two synthetic
inventories. CPU includes the Python call and excludes kernel I/O. Compare
like compilers and layouts. Each case also corrupts the final queue flow
and checks both output sentinels. Failed or ambiguous reads cannot replace
a validated snapshot. CLI checks and writer authorization are unchanged.

Use a matching reporter with the installed version. Private progress_v1
stores sample count, write count and independent gains in that order.
Named snapshots remain readable. Serialized byte savings exclude logs,
filesystem overhead and device amplification. History and public keys are
unchanged. The reference share in load_costs is rule_checks / rule_reads
as a percentage and is null without reads. Adapter CPU and wall times per
sample include failed attempts and use all session samples as denominator.
They are omitted without a usable denominator. Wait times can overlap.

Keep RC40 running separately. Before switching versions, validate native
parity and stopped-service acceptance on the target FreeBSD build.

### 1.22.0-rc9 sustained load and supervisor status

The scheduled long-window threshold is now 12 successful exits with four
route matches. The full CLI entry remains compulsory and the existing
reference deadline and read count still apply. The two-second simulation
over 450 cycles retains 449 frames and 482 shaper observations. CLI shaper
triplets change from 55 to 54 and modeled netstat calls from 111 to 110.
The one-second case is unchanged. Use the same offline commands as rc8.

Continuous isolated operation reaches the 26-second status interval at
30 healthy minutes instead of one hour. This only changes early status
refreshes. Progress checks, the 30-second freshness limit, terminal state
and recovery persistence are unchanged. Keep the current RC40 trial
running separately until stopped-service validation on FreeBSD.

### 1.22.0-rc8 load transitions and publication

Run these offline comparisons from the source directory without touching a running service.

```sh
python3 -B scripts/virtual_flow_cost.py --edge-matrix
python3 -B scripts/virtual_flow_cost.py --load-matrix
python3 -B scripts/virtual_publication_soak.py --backoff --advice --hours 72
```

A short return to load may reuse the remaining pair of native shaper reads at reference age 15 to under 17 seconds. A late exit requires a strict observation. The mandatory CLI counter is bracketed with new native reads when recent parity is 3 to under 10 seconds old and the mixed path qualifies. The tentative quiet observation cannot establish load. Changes to the interface index or selected shaper invalidate the sample. Dummynet decoding remains read-only. Write checks and independent FQ-CoDel verification remain in force.

Against rc7, the 29 synthetic transition profiles retained 12,436 frames. Modeled netstat calls fell from 2,958 to 2,894 and CLI shaper triplets from 1,245 to 1,243. The savings were confined to one pulse pattern. Sustained profiles had unchanged command counts.

The backoff replay injects two minutes of healthy fallback per hour. On settled fallback the snapshot intervals reach 10, 12 and 15 seconds after 12, 20 and 30 healthy repeats respectively. Heartbeats remain independent. Compare the same replay driver across versions. Snapshot counts and serialized bytes exclude filesystem amplification and do not measure physical device writes.

### 1.22.0-rc7 counter cadence

Leave RC40 and its matching reporter running during the existing trial.
Run the RC6 offline commands below plus
`python3 -B scripts/virtual_inventory_cost.py` and
`python3 -B scripts/virtual_probe_cost.py` in the candidate checkout.

The additional six-second tier needs 16 successful load exits, three route
matches, route age below 15 seconds and remaining primed shaper credit.
An index change before the fourth match must discard the poll. The absolute
counter endpoint cap and the established steady-state cadence are unchanged.
The 450-cycle one-second fixture models 65 netstat calls (RC6 used 66).
Across 15 fixed intervals the budget is 1,258 calls and 6,735 delivered frames.
The separate edge matrix retains 12,436 frames.

Every batch still queries both schedulers and both FQ parameter sets.
A previous projection can only supply an immutable group whose complete
bytes match this successful read. The separate FQ reader poisons all twelve
outputs before each call. No write permission or recovery path changes.

Use the matching reporter for the private latency_v1 snapshot group.
The 72-hour compound simulation with advice writes 69 fewer JSON bytes
per metrics publication from field names alone. This is a payload estimate,
not physical disk I/O. Repeat stopped native parity and acceptance checks
on FreeBSD before any deployment.

### 1.22.0-rc6 WAN renewal

Keep the running RC40 service and reporter together. Use the matching RC6
reporter for RC6 private snapshots. No policy change or migration is needed.
The optional advice_v1 group is limited to disposable metrics. Older readers
may reject it. Neither historical records nor the stored rate files change.

Run these in an offline candidate checkout.

```sh
python3 -B scripts/virtual_flow_cost.py --load-matrix
python3 -B scripts/virtual_flow_cost.py --edge-matrix
python3 -B scripts/virtual_publication_soak.py --hours 72 --compound --advice
```

The 15 fixed cadences retain 6,735 dispatched observations from 6,750 polls.
Only the 1.4 and 1.6 second cases reduce modeled command counts versus RC5.
One-second traffic is unchanged. The collector skips an optional early
renewal only within the existing paired budget. Native counter, gateway
and shaper checks remain mandatory. A changed gateway must discard the
observation before controller dispatch.

The upload-only advisory fixture saves 41 JSON bytes per publication across
12,096 publications. This is serialized size only. Publication timing,
durability, heartbeat and recovery writes are unchanged. Repeat stopped
acceptance and native parity checks on FreeBSD before starting a new trial.

### 1.22.0-rc5 sustained load

Keep the RC40 checkout and watch unchanged during the trial. Use a matching
reporter for private snapshots. Before deployment repeat stopped acceptance,
native parity and installation checks on FreeBSD.

A scheduled renewal after 16 uninterrupted exits can bring the fourth
independent WAN comparison forward. With all four already verified,
the scheduled pair is eligible at 15 exits. Only a matching CLI and native pair
opens the extended shaper window. Both edges still read the live shaper.
After 26 exits the warm fused path can align the indexed counter check
with that window. The independent ten-second endpoint guard, forced checks,
quarantine and write validation remain in force.

Offline comparisons against rc4, with no appliance access:

- Run python3 -B scripts/virtual_flow_cost.py --load-matrix for 15 sustained
  cases of 450 polls each, spaced 1000 to 2000 ms. Both supplied 6735 frames.
  Modeled netstat fell from 1358 to 1267 and CLI shaper triplets from 674
  to 668. Earlier WAN checks raised route commands from 2097 to 2106.
  At exactly 1000 ms, netstat fell from 67 to 66 and triplets stayed at 38.
- The separate --edge-matrix gave 2960 versus 2967 counter calls, 1245
  versus 1247 triplets and unchanged 3672 route commands. The matrices
  overlap and must be reported separately.
- Run python3 -B scripts/virtual_publication_soak.py --hours 72 --compound.
  totals_v1 saves 1016064 JSON bytes across 12096 publications compared
  with the same rows using named totals. usage_v1 saves another 737856
  bytes for elapsed time, CPU time and sample interval, in that order.
  Both require commands_v1 and signals_v1. Physical writes, log overhead,
  live CPU and storage endurance require appliance measurements.

The private totals_v1 list contains sample, operating resume and recovery
rollback write counts followed by cumulative down and up milli-Mbit/s sums.
Readers reject duplicate named
fields or malformed layouts before normal type and consistency checks.
No publication interval, recovery record or durable archive format changes.

Use the reporter from the exact installed commit. In fallback_history,
pending_in_tail shows unmatched starts after the last visible session
boundary. A null value means an ambiguous timestamp or repeated start.
Consult current metrics for adapter state, since the log tail is bounded.

### 1.22.0-rc4 verified transitions

Leave an ongoing RC40 watch and its checkout intact. Later, repeat stopped
acceptance, native parity and installation checks from the same commit.
The following comparisons are offline. They cannot establish FreeBSD kernel
compatibility, live CPU savings, disk endurance or production readiness.

A discarded mixed interval can nominate its adapter for the next poll only.
Require an unchanged rate pair, the same adapter, a bracketed prior endpoint,
a primed WAN with four successful route comparisons, CLI age below 20 seconds
and an interval at most 2.5 seconds. The route-only path still obtains both
native observations, both strict shaper snapshots and independent counters.
A gateway mismatch at either boundary discards the sample. Forced polls,
recovery, changed adapters and cold paths receive no new fast path.

- scripts/virtual_flow_cost.py --edge-matrix replays 13050 cycles. Relative
  to rc3, the pulse-40 case fell from 132 to 120 CLI route calls. Overall
  route calls fell from 3684 to 3672 and modeled ifconfig from 1207 to 1203.
  Frames (12436), route observations (13326), modeled netstat (2967) and
  IPFW triplets (1247) stayed equal. No simulated fallbacks without faults.
- scripts/virtual_publication_soak.py --hours 72 --compound reports the saved
  JSON bytes separately for each layout. The signals group saved 2099049
  bytes in 12096 publications. There were 3888 archived minutes.
- scripts/virtual_xml_cost.py separates declaration scan cost from read pairs.
  The filter still precedes complete parsing and never authorizes reuse.

Private signals_v1 accompanies commands_v1 only. It carries attempts, no-reply
percentage, RTT variation and increase guard, then full and idle counts and
the last-full flag. The extended form appends low-demand count and last-low
flag. Never fill in missing measurements. Use the matching reader. Named
history, heartbeat, recovery and command authority are unchanged.

The --compare-watches report includes rss_growth_comparison in KiB for
broker and supervisor. Each growth is the last six-hour median minus the first
six-hour median after excluding startup hour one. Delta is after minus before.
Missing windows or dissimilar workloads yield null. A positive delta alone
does not establish a leak.

### 1.22.0-rc3 echo and reference cadence

Keep the RC40 watch running on its original checkout. No migration or policy
change is needed during the watch. Use matching code for candidate reports
and repeat stopped acceptance in a later maintenance window.

For sparse native WAN observations with four route matches, a primed shaper
reference and no active recovery or forced parity, the base counter budget
can reach five reads or five seconds. Other warm tiers and the independent
endpoint limits remain in force. Each ICMP request slot becomes a reply
template only after a full send. The receive buffer retains one byte beyond
the largest valid response so that oversized datagrams cannot be mistaken
for valid replies. No change to source binding, deadlines or write authority.

The disposable broker snapshot can encode commands_v1 as ten values. The
first five are counts for route, ifconfig, netstat, ping and ipfw, followed
by cumulative wall seconds in the same order. Readers reject mixed or
incorrectly sized layouts. Named history and command validation stay intact.
The report includes longest_paired_transport within the bounded event tail.
Missing or ambiguous recovery pairs never supply a duration.

Offline comparisons to rc2, without kernel traffic or storage amplification

- python3 -B scripts/virtual_flow_cost.py --edge-matrix replays 29 cases.
  Modeled netstat fell from 3011 to 2967 (136 to 111 at two seconds and
  2461 to 2460 across the one-second cases). Route remained 3684, with
  13326 route observations, 12436 frames and zero simulated fallbacks.
  Compare by_step_ms separately. Most savings are at slower cadence.
- python3 -B scripts/virtual_publication_soak.py --hours 72 --compound
  saved 1584576 JSON bytes across 12096 metric snapshots. This is a
  synthetic payload difference. Measure CPU, actual storage and recovery
  behavior separately under comparable WAN demand.

### 1.22.0-rc2 native counters and read-only checks

Leave RC40 and its checkout intact for the running watch. Use the rc1 stopped
checks below in a later maintenance window. Revalidate native parity and
explicitly enable fast measurement after installation. No new kernel writes
or permissions are introduced.

The private isolated-metrics.json native_light group may contain native_v1.
The first integer selects the exact field order in _NATIVE_LAYOUTS. The last
two optional counters distinguish four layouts. No missing counter is filled
in. Unknown field sets continue to use named objects and all existing semantic
checks run after unpacking. Consumers should use project_native_light or the
matching trial report, not parse the private representation. A stale reporter
may reject it. Persistent history, heartbeat, recovery and rate records retain
their formats. The sample native group used for the offline comparison fell
from 746 to 168 compact JSON bytes. This does not measure storage amplification.

Telemetry stamps its route comparison with the counter bracket time, preventing
the same CLI result from being counted again just because the subprocesses
finished later. A newer load comparison may cover one light check below 27 s
with a mature window, four spare reads and fewer than twelve entries. Forced
checks, independent deadlines and fresh lookups of all three targets remain.
With two spare pairs and a route younger than 18 s, a fused short burst may
use the nine-second counter tier. Pair scheduled long renewals with the
fourth route comparison after 22 completed load exits.

Run python3 -B scripts/virtual_flow_cost.py --edge-matrix for the offline
comparison. Against rc1, 29 cases of 450 cycles retained 12,436 controller
frames and 13,326 native route observations, with zero fallbacks. CLI route
calls stayed at 3,684. IPFW triplets went from 1,248 to 1,247 and modeled
netstat calls from 3,013 to 3,011. These differences are small. Synthetic
clocks do not reproduce the real time between the bracket and CLI completion.
Compare actual CLI counts, fresh samples, fallback duration and payload by
sink in equal workload windows before drawing conclusions.

### 1.22.0-rc1 acceptance and watch identity

Keep the active RC40 checkout unchanged while its watch runs. An earlier watch
cannot provide a complete baseline if its session ended early. With this reporter,
a confirmed change in the selected commit or process identity stops collection
at detection. With `--watch-progress`, stderr receives a partial `watch_stopped`
record. The command exits 2 and its stdout error is not a completed watch.
An ordinary missed measurement can still be recorded as a gap.

For a new trial follow the stopped procedure below. In /bin/sh set REVIEWED to
the full reviewed source commit and run this chain from the clean checkout after
resolving any pending handoff. Do not pipe the tests to tee. The final message
requires successful exit status from every check. Installation is a separate step.

    test -n "$REVIEWED" && test "$(git rev-parse HEAD)" = "$REVIEWED" &&
    python3 -B scripts/native_rc5_acceptance.py --fixture-user nobody --stopped-service --candidate-suite --expect-source-commit "$REVIEWED" --compact &&
    python3 -B scripts/native_combined_shadow.py --samples 5 --burst 5 &&
    python3 -B scripts/native_counter_shadow.py --wan-load --samples 20 &&
    echo 'Stopped checks passed. Review results before installation.'

On failure, retain private logs and inspect the failing module. For the offline
publication tests, the following regression check does not require the service
to stop or read its live state. Run in a POSIX shell.

    (umask 077 && python3 -B -m unittest discover -s tests -p test_isolated_publication.py -v)

A passing module alone never substitutes for the stopped suite. Use fresh private
output paths for each watch and keep the original reports for comparison.

### 1.21.0-rc40 controlled comparison with rc25

Keep the existing installation and checkout unchanged until the old watch has finished or its last usable report has been saved. A brief report cannot substitute for a complete watch. Check the installed version and commit in the report. Retain the old commit for rollback. Use independent console access because an explicit stop may save the learned rates and reload IPFW when automatic Apply is enabled.

1. With the old checkout, capture a brief report and check the stop policy. During the maintenance window run `service adaptive_sqm onestop`, `service adaptive_sqm onestatus`, `service adaptive_sqm onedoctor`, `ipfw pipe show` and `ipfw sched show`. Resolve any pending handoff using the matching version before proceeding. Never remove state or force the lease.
2. In the clean single checkout, switch to the exact reviewed candidate commit. Run the stopped candidate suite and require no failed checks, unchanged integrity and matching limits before and after. Run both shadow readers on the stopped firewall. These are compatibility checks only.

        python3 -B scripts/native_rc5_acceptance.py --fixture-user nobody --stopped-service --candidate-suite --expect-source-commit `git rev-parse HEAD` --compact
        python3 -B scripts/native_combined_shadow.py --samples 5 --burst 5
        python3 -B scripts/native_counter_shadow.py --wan-load --samples 20

3. Only on success, install with `sh install.sh --install-only`. Verify doctor again. To continue the isolated fast trial run `python3 -B scripts/native_light_policy.py --enable-fast` while stopped. The previous native approval is bound to the old version and sources. Require successful parity before `service adaptive_sqm onestart`. Confirm readiness, the expected commit, fresh probe quorum and active native measurements before starting the watch.
4. From the matching checkout in a POSIX shell, with a private results directory and unused filenames, keep progress separate from the final report.

        umask 077
        mkdir -p ~/adaptivesqm-results
        set -C
        nohup /usr/local/bin/python3 -B scripts/native_trial_report.py --watch-hours 72 --watch-progress --expect-commit "$(git rev-parse HEAD)" > ~/adaptivesqm-results/rc40-72h.json 2> ~/adaptivesqm-results/rc40-progress.jsonl </dev/null &

5. Compare complete equal-duration watches in chronological order. Keep partial files for diagnosis only.

        cat ~/adaptivesqm-results/rc25-72h.json ~/adaptivesqm-results/rc40-72h.json | python3 -B scripts/native_trial_report.py --compare-watches

The optional observation_comparison groups measured quarter-hours by full sample share. Deltas are candidate minus baseline. Each side needs at least four windows and the shares must be within ten percentage points. Affected intervals, absent groups and unmatched fields receive no estimated savings. Group deltas are diagnostic only. Check workload, review_required, regressions and cost_outcome separately. Logical payload and OS block counts do not measure physical disk wear.

Offline checks against rc39 covered 29 patterns of 450 cycles each. CLI route calls fell from 3,687 to 3,684 and shaper CLI triplets from 1,249 to 1,248. The third confirmed route epoch may defer a load-entry comparison from 20 to 21 seconds with a primed mixed window, at least 14 remaining reads and fewer than ten entries. Count ceilings and strict boundary checks are unchanged. During WAN fallback, 15 consecutive healthy repeats allow a ten-second GUI view until repeat 30. A loss, retry or recovery still wakes immediately. The 72-hour recovery replay saved 216 metrics replacements while retaining 3,888 archive minutes and 16,920 heartbeats. The burst-only replay showed no reduction in replacements.


### 1.21.0-rc39 native checks and archive memory

Run `python3 -B scripts/virtual_flow_cost.py --edge-matrix` offline. Across 29 synthetic cases of 450 cycles, modeled netstat calls fall from 3,025 to 3,013. The five-cycle burst accounts for all 12 saved calls. The 3,687 route commands, 13,326 route observations, 12,436 controller frames and zero fallbacks match rc38. The ten-second counter deadline, forced CLI checks and route verification remain in effect. These counts do not measure appliance CPU.

The dashboard processes each validated archive day before opening the next one. It buffers encoded output until all days succeed. A bad later day invalidates the entire history response and leaves live metrics independent. There is no archive format migration.

The report field `fallback_history.transport_by_phase_kind` groups paired recovery seconds and unpaired starts by sanitized phase and kind. Missing detail is unspecified. The bounded log tail may span sessions and does not establish WAN downtime.

XML prefix reuse still compares each byte under the descriptor checks. Temporary suffix reads are capped at one quarter of the file (minimum allowance 48 KiB, maximum 384 KiB). The early revision filter can only reject. Acceptance still requires parsing both documents.

### 1.21.0-rc38 measured windows and native parity

Advanced CPU and command panels show the measured minutes for their own series. With at least 20 eligible buckets, P95 is the lowest bucket average covering at least 95% of measured duration when sorted by value. Short spikes can disappear in long archive buckets. CPU time above budget counts durations of buckets averaging strictly above 5% of one core. The command panel requires all five rates with a matching total and ranks commands by duration-weighted calls. Missing intervals contribute no time. These calculations are local to the page.

Run python3 -B scripts/virtual_inventory_cost.py for synthetic selection, Dummynet and XML costs. Only the second scan of the IPFW listing is shortened. The CLI cadence and kernel reads are unchanged. The native reader still checks a complete 28-word response after every query. A long padding run cannot hide an adjacent non-space character.

The 72-hour offline publisher replay with recoveries produced 15,984 metrics replacements versus 16,200 on rc37, with 3,888 archived minutes and 16,920 heartbeats in each run. This simulated schedule has 432 recoveries. Savings depend on fallback frequency and filesystem behavior. No effect on durable recovery writes is intended.

### 1.21.0-rc37 live publication and short bursts

Use the matching reporter with the installed version. In the private isolated-metrics.json snapshot, publication.io_v1 holds the field count (9, 11 or 13), the corresponding base and supervisor counters, then five destination byte totals. Older reports with named fields remain readable. The public projection retains named fields. Extra keys, wrong length, mismatched counts or invalid values reject publication. There is no migration of persistent state.

The 72-hour offline publisher replay with recoveries measured 3,920,400 fewer JSON bytes in 16,200 snapshots compared with encoding the same counters as objects. Timing, number of writes, history, heartbeat and recovery durability are unchanged. This measures serialized payload only. Physical storage writes depend on filesystem behavior.

In the 1,000-cycle mixed replay, modeled netstat processes fell from 181 to 178 with 971 controller frames. The 29-case edge matrix was unchanged. No elapsed or read-count limit on the independent counter endpoint changes. The ICMP fixture covers timeout after partial success, a backwards clock and simultaneous descriptor errors. Verify actual CPU and traffic mix on FreeBSD before drawing performance conclusions.

### 1.21.0-rc36 history memory and soak review

The overview CLI validates all history before emitting JSON. Each encoded batch holds up to 32 projected points. On a synthetic 720-point month, peak traced Python allocations dropped from 4,899,313 to 2,789,481 bytes with a 1,425,984-byte response. This measures neither process RSS nor disk writes. Consumers must ignore JSON object key order.

In sparse mode the third route comparison may share the verified WAN spelling for less than 13 seconds and fewer than 12 previous uses. It requires a matching native observation, a primed shaper window and a route reference at or after the address reference. Forced checks and recovery bypass this shortcut. Sharing does not extend the reference lifetime. In the 29-case offline edge matrix, modeled ifconfig calls fell from 1212 to 1207. Route commands (3687), ipfw triplets (1249), modeled netstat calls (3025) and controller frames (12436) were unchanged.

For matched watches inspect all_command_impact alongside command_impact. A drop in ipfw, route and netstat can coincide with a larger increase in ping and ifconfig. The cost verdict now accounts for both totals. Missing breakdowns stay unknown. Compare UTF-8 reports without duplicate keys or nonfinite numbers. The fallback_history.transport_phase_timing field uses the phase at fallback onset and excludes ambiguous durations. These summaries confer no service or shaper permissions.

### 1.21.0-rc35 recent version comparison

The advanced two-hour view groups measured recent rows by validated release label. It displays two to four groups with at least one measured minute each. CPU is weighted by measured seconds. MiB/h counts broker payload only. Missing observations carry no weight. Multiple sessions of the same version are combined. Archive buckets lack reliable release attribution. Compare like traffic mixes before drawing performance conclusions.

After an hour of healthy uninterrupted isolated supervision the normal status refresh can take 26 s (4 s nominal headroom to the unchanged 30 s freshness check). Stalled progress resets the tier. A long scheduler stall can still invalidate status. This affects neither the journal nor the independent heartbeat.

The first qualifying mixed follow-up now pairs an indexed CLI counter with native endpoints when the previous check is 8–12 s old. All four route comparisons and both shaper boundaries are still required. Offline edge matrix RC34 to RC35 reduced modeled netstat from 3027 to 3025 with the same 12436 frames, 3687 route commands and 1249 CLI shaper triplets. Use `python3 -B scripts/virtual_flow_cost.py --edge-matrix` and `python3 -B scripts/virtual_publication_soak.py --hours 72 --recoveries` for offline regression checks. Simulated pause notices exercise publication only. Test real reloads, timing and transport on FreeBSD separately.

### 1.21.0-rc34 quiet checks and probe history

The quiet route path may defer the 27-second reference to 30 seconds only on a warmed, lightly used mixed window with aligned comparison timestamps. Native lookups continue. A second mixed epoch can schedule an indexed counter reference between direct reads. Index changes and exit faults still invalidate evidence. No new write authority or changes to recovery policy.

Run `python3 -B scripts/virtual_flow_cost.py --edge-matrix` on RC33 and RC34. Across 29 simulated patterns of 450 cycles, route commands went from 3702 to 3687, modeled netstat calls from 3030 to 3027 and ipfw triplets from 1253 to 1249. Two patterns each needed one more netstat call. Both runs emitted 12436 frames without fallback. These counts do not estimate appliance CPU or disk I/O.

Recent JSONL records can carry `probes_v1` in attempts, no-reply percent, RTT variation and increase-allowed order. RC34 also reads named records. Older readers may omit probe statistics for packed records after downgrade. Live probe stats and archive formats stay unchanged. A synthetic 720-row sample with all four fields saved 56160 bytes. Actual savings depend on field availability. Cumulative command durations are rounded only for publication.

Long chart lines omit redundant interior vertices at equal values. Gaps remain separate and selection uses the original samples. Check live behavior, graph navigation, fallback recovery and command rates on FreeBSD before promotion.

### 1.21.0-rc33 measurement and history costs

A third matched mixed reference can cover a second burst through age 21.5 s, with exit strictly before 22 s for reuse beyond the previous limits. Each extended check requires six remaining reads, fewer than 18 route entries and a CLI route comparison at least as recent as the topology and less than ten seconds old. No reuse resets either budget. A full reference is still compulsory at the underlying 25 s mixed expiry. Both native topology observations, interface identity and the independent write checks remain mandatory. Only warm continuous paired windows with at least eight intervening reads may use the full ten-second counter budget. The endpoint still enforces the ten-read and elapsed limits.

Run `python3 -B scripts/virtual_flow_cost.py` for the offline `twenty_step_cost` and `warm_load` scenarios. Compare CLI triplets, frames, discards and fallback counts together. The mocks do not measure FreeBSD CPU or prove live compatibility. Use `python3 -B scripts/virtual_history_cost.py` to measure logical history sizes.

Recent JSONL rows with a complete command set store `calls_v1` in route, ifconfig, netstat, ping, ipfw order. The reader accepts legacy rows and restores the named counters. It drops malformed or ambiguous vectors. Older readers cannot display these command totals for compact rows after rollback. Live metrics, rate records, recovery files and daily archives retain their formats. Large, equal-length configuration changes can reuse a byte-verified prefix when the unread suffix fits the increased 384 KiB cap and one eighth of the file. The lock and file identity checks still apply.

`pause_history.last_completed_firewall_reload` covers the last matched regulation pause in the bounded log, potentially from an earlier session. Its UTC endpoints do not establish downtime. Watch comparison reports signed `avoided_by_command_per_1000` values. Positive values indicate fewer calls. The `cost_outcome` compares CPU seconds, broker payload, block outputs and the sum of ipfw, route and netstat calls per 1000 samples. A lower total can hide a higher individual count, so inspect `increased` too. Review flags and unknown or dissimilar workloads take priority. Missing paired cost data yields `insufficient_data` on otherwise comparable runs. These are descriptive differences without a statistical significance test or production approval.

### 1.21.0-rc32 ICMP interruption and recovery

The native exchange borrows three connected nonblocking sockets from the broker. Its 850 ms deadline includes all three sends. Only EINTR can repeat an interrupted send, poll or receive. All phases share three retries. Interrupted receives repoll and poll timeouts are recomputed from the original start. A short send, invalid descriptor or exhausted interruption budget fails the exchange. ENOBUFS retains its existing handling. No completed send is repeated, and no failed exchange contributes RTTs.

After a failed transport round, the broker can continue with CLI echo and native WAN measurements. If reopening the sockets fails with EINTR or EAGAIN/EWOULDBLOCK, one more delayed attempt is allowed in that same fallback. The failed observation is discarded. The existing increasing delay applies, with fresh counter and route checks before retry. Another failure, a permission error, loss of quorum or a scope mismatch cannot take this exception. No additional privileges, firewall writes, targets, capture files or install actions are required.

The brief report includes `fallback_history.transport_timing` and `last_paired_transport`. Pairing uses only unambiguous events between observed boundaries in a bounded log tail. These are elapsed intervals between log records, and can include unrelated work. Unpaired events have no inferred duration. Public categories omit raw exceptions, socket numbers and addresses. A scheduled reopen retry remains part of its original fallback.

Advanced history shows native sends/s and CLI ping calls/s. A CLI invocation does not prove a packet was transmitted. Sends without matched replies include incomplete rounds and cannot establish WAN loss. The probe activity, share, variation, non-response and fallback charts share an exact timestamp cursor. Absent counters stay blank. The chart reuses existing history without new storage fields.

The publication window keeps at most 119 adjacent difference groups for 120 observations. The first matching mild interval now counts toward the stable publication streak. The 20 s maximum view spacing and 15 s heartbeat cap are unchanged. The advisory soak summary permits sample ages up to 20 s for ready, matching native operation with baseline, three replies, no outstanding recovery and the two-second publication policy. All other cases retain 15 s. This does not change health or control eligibility.

Run `python3 -B -m unittest discover -s tests -p test_native_echo.py`, `python3 -B scripts/virtual_probe_publication.py`, `python3 -B scripts/virtual_publication_soak.py --bursts` and `node tests/test_dashboard.js` offline. Also exercise the actual FreeBSD native transport on a stopped lab installation before deployment. Synthetic timing excludes the real network and kernel.

### 1.21.0-rc31 Live metrics and history

A route CLI check can reuse an independently verified WAN address. Subtracting light CLI checks from address references therefore rejected some valid long sessions. Shared checks still require an initial CLI reference and cannot exceed either non-CLI light sets or the available route observations. Lookup frequency, route verification and write authority are unchanged.

Run `/usr/local/bin/python3 -B scripts/native_trial_report.py --brief` from the checkout matching the installation. Inspect `last_sample.native_issue` for the failed counter group. The optional second observation in `metrics_recheck` can see a different sample. Strict health continues to reject inconsistent counters. Only the read-only overview may discard the entire native group, retain independently validated limits and traffic and show a warning. A mismatched session, stale heartbeat or invalid rate still blocks display.

Recording gaps count adjacent records separated by more than 120 seconds in recent history, or nonconsecutive archive buckets for longer ranges. The interval is between recorded timestamps. It does not measure WAN downtime. No endpoints are extrapolated and no missing values are filled.

Run `python3 -B scripts/virtual_publication_soak.py --bursts` offline to exercise 12 seconds of full load followed by 18 seconds of light traffic at 1.5-second spacing. Four consecutive healthy steady full observations can share a 12-second view. Transitions and loss still wake publication. Compare with `python3 -B scripts/virtual_publication_soak.py --hours 72 --recoveries`. Counts and serialized payload sizes describe simulated publication, excluding filesystem overhead.

### 1.21.0-rc30 Native batch validation and history

Keep an ongoing appliance test on its matching source. No installation or
policy change is required for these offline development checks.

```sh
python3 -B scripts/virtual_inventory_cost.py
python3 -B scripts/virtual_xml_cost.py
python3 -B scripts/virtual_history_cost.py
python3 -B scripts/virtual_flow_cost.py --edge-matrix
```

The selected CLI timing covers line selection and grammar checks for 5,000
unrelated rules and two queue rules. It excludes process startup, kernel
work and full inventory validation. The CLI cadence is unchanged. Each native
batch starts with invalid output words and still requires both schedulers,
both queue records and both FQ-CoDel parameter sets. No new write operations.

Recent JSONL can omit a missing excess_rtt_ms. Treat absence as unknown.
A measured zero remains explicit. The history reader restores the nullable
field on probe records. The daily archive schema, retention, sync cadence,
stop checks and recovery journal are unchanged. Compare JSON payload bytes
separately from physical device writes.

### 1.21.0-rc29 Sustained load and WAN reads

Keep the RC25 watcher on its matching source. Run the existing offline
checks below and `python3 -B scripts/virtual_probe_cost.py` on a development
checkout. The WAN fixture measures warm Python overhead with synthetic input.
Each call still invokes the address reader and checks its fresh interface index
and bytes. Each thread retains a single workspace and at most one validated row.

A full poll can move forward at first expiry after 22 load rounds. The
fourth route comparison also moves forward. Neither change qualifies a long
window by itself. Compare 330-cycle replays at 1250, 1300 and 1350 ms in
WarmLoadTests. At 1250 ms RC28 used 38 CLI triplets and RC29 uses 37.
Both observe 346 shaper and 634 route snapshots. No new Dummynet write path.

The advanced CLI chart sums five command deltas over a common interval.
Earlier records can supply ping alone. No extra history fields or polling.
Healthy unbounded sessions now space ordinary status writes at 22, 24 and
25 seconds after 2, 5 and 15 minutes respectively. Stalled progress resets
the ramp. Heartbeat and watchdog deadlines are unchanged.

### 1.21.0-rc28 Selected FQ-CoDel pair and history

Keep the RC25 watcher on its matching source. No changes to the appliance
are needed for these development checks.

```sh
python3 -B scripts/virtual_flow_cost.py --edge-matrix
python3 -B scripts/virtual_history_cost.py
python3 -B scripts/virtual_publication_soak.py --hours 72 --recoveries
```

The scheduler reader checks the selected link, optional internal flowset,
FQ_CODEL scheduler and single child in sequence. Both selected links must
still be present exactly once. Every flow, unrelated scheduler and queue
attachment remains subject to validation. Reject truncated records before
accessing their fields. The independent FQ parameter check remains required.

In the 19-second burst replay the mature mixed comparison starts up to one
second earlier. The collector discards remaining credit and requires fresh
parity. Over 450 cycles the RC27 and RC28 CLI triplet counts are 51 and 44,
and route counts are 165 and 123. The other 28 replay cases are unchanged.
Continuous load retains its existing safety checks. Synthetic counts do not
predict appliance CPU.

The recent-history fixture reports JSONL bytes across both bounded segments.
Missing optional fields are omitted. Measured zeros are preserved. Compare
like-for-like probe coverage. Complete rows may see no reduction. Count
archive replacement bytes separately from physical device I/O. Both archive
resolutions reuse merged counters only for identical input objects. A stable
WAN fallback can space GUI snapshots to 15 seconds after 60 eligible samples.
Retries and recovery still wake the publisher and the heartbeat is independent.

Before deployment repeat stopped acceptance, combined native parity, FQ-CoDel
and WAN checks with the target FreeBSD kernel. Stop on any mismatch.

### 1.21.0-rc27 Mixed traffic and WAN command history

Keep the RC25 watch and its checkout intact. In a separate development
checkout run these offline checks.

```sh
python3 -B scripts/virtual_flow_cost.py --edge-matrix
python3 -B scripts/virtual_history_cost.py
python3 -B scripts/virtual_publication_soak.py --hours 72 --recoveries
node tests/test_dashboard.js
```

The matrix starts each case cold. Compare the same 29 patterns of 450
cycles, including 7 and 14 second bursts. RC26 had 1280 CLI triplets and
3801 route commands. RC27 has 1266 and 3744 respectively, with 8534
topology observations, 13326 route observations and 12436 controller
frames in both runs. These are models, not measured CPU or appliance
traffic. The per-case CLI gaps include transitions between modes. The
collector can request parity earlier on a mixed edge. It cannot extend
an expired reference, skip a kernel observation or authorize a write.

In Advanced graphs, compare ifconfig and netstat calls per second with
route and ipfw for the same interval. Two extra minute counters share
the existing history record. Missing or reset counters leave a gap.
Mixed archives retain only common coverage. Older versions can omit
the extended activity series. No extra GUI poll or sample file is needed.
A healthy same-class return below 3 ms can reuse a recent mild view.
Loss, rising delay, mode and rate changes still interrupt coalescing.
The publication simulation reports logical replacements and payload,
not physical disk writes.

Before switching versions repeat stopped acceptance, combined native
parity, FQ-CoDel and WAN checks on the target FreeBSD build. Stop on
any mismatch. The C fixture tests cover foreign scheduler ownership and
malformed records but cannot verify the running kernel ABI.

### 1.21.0-rc26 Measurement cost windows

Leave any running watch on its matching checkout. New reports use the same
watch options as RC24. No existing results are converted. In the final JSON,
inspect `watch_costs.observation_windows` when the entire watch has uninterrupted
full-sample and fallback accounting. Each quarter-hour contributes once.

- `affected` includes a degraded endpoint or any change to the fallback or
  recovery counters, even if the native path recovered between observations.
- `mostly_telemetry` means fewer than 20% full measurements. `mixed` covers
  20% to below 80%. `mostly_full` covers 80% and higher. These measure the
  sampling path. They do not measure WAN saturation or identify a fault cause.

Rates use total duration or total samples in each group. Compare CPU, calls
per second by command, logical payload bytes per sample and output blocks
per thousand samples across similar groups. Missing fields are unknown.
Output blocks cannot establish physical SSD writes.

The optional progress stream adds `recent_interval` for the preceding
quarter-hour if both endpoints are present and classified. A missed scheduled
progress checkpoint emits `watch_gap` with a fixed reason. It has no numeric
cost estimate. After a gap, adjacent evidence can return while cumulative
command changes remain unknown. No extra sampling, sidecar or resume token
is involved. A completed report remains separate from partial evidence.

During prolonged healthy CLI measurement after WAN fallback, the disposable
view can wait 12 seconds after 30 qualifying full measurements. Retry count
changes, recovery, loss, spikes and verified changes wake the view. Probe,
heartbeat, history, transaction and journal deadlines remain unchanged.
The broker reopens the private binding on each check and caches only one
exact raw representation and its validated token. It compares the token
with the current pin each time, independently of live topology verification.

### 1.21.0-rc25 Repeated vendor changes

Continuous isolated mode can defer the seventh verified generation change
within five minutes. This applies at sample and rotation entry only.
The old worker exits after verification of the settled pair, receipt and
quorum. The existing firewall_reload_pending pause indicator covers this
wait as well as native reset recovery. It does not imply a WAN outage.
While waiting, the broker reports progress every five seconds and holds no
vendor lock between checks. There are no controller samples or rate writes
during the pause. A requested local stop still requires verified restoration.

Once a slot expires, two fresh observations at least five seconds apart
must agree on the vendor generation. The original receipt, counters and
quorum are checked again. A new worker must verify ownership and prime
before regulation resumes with fresh calibration. The retry window is
bounded to 330 seconds. Missing evidence, changed limits or a failure to
settle can still terminate the session with recovery pending. No new
permission to archive an old journal or replay a gain is granted.
Exercise the appliance's scheduled reload under independent console
supervision before inferring that the midnight incident is resolved.

### 1.21.0-rc24 Reboot and mixed load

Use an independent console. Save a final report with the current matching
checkout before reboot. A foreground or nohup watch cannot span a reboot.
From RC24 onward the matching source can also show advisory state:

    python3 -B scripts/native_trial_report.py --restart-review --expect-commit `git rev-parse HEAD`

For a new trial after installation and confirmed readiness, use
`--watch-progress` with `--watch-hours`. Keep stdout and stderr separate.
For example, in a POSIX shell in the matching checkout, with a private
results directory and fresh output names:

    umask 077
    set -C
    nohup /usr/local/bin/python3 -B scripts/native_trial_report.py --watch-hours 72 --watch-progress --expect-commit "$(git rev-parse HEAD)" > ~/adaptivesqm-results/rc24-72h.json 2> ~/adaptivesqm-results/rc24-progress.jsonl </dev/null &

The watch may wait up to 21 one-second retries per endpoint through a
quiet publication cycle. It still requires a sample at most three seconds
old from the same session. Short interval comparisons retain their own
wait limits.

The progress stream uses only existing successful observations at start,
15 minutes and hourly. No additional polling is required. A missing slot
suppresses accounting deltas. A reboot ends the observer. Preserve partial
lines separately and start a fresh watch with new filenames. Only a
complete stdout report is eligible for comparison. Flushing does not
guarantee physical persistence on power loss.

The restart review command reads the local rc fragment and binding, never evaluates shell
code, and omits policy hashes. A configured Stop can save stable limits and
reload IPFW. The rc fragment alone cannot prove effective system startup
settings. Check service status separately. Exit 2 indicates a refused report
or version/commit mismatch. Exit 0 only describes report completion.
Review all flags. A current journal can be normal while running.
If stopped with receipts, investigate with the installed release before
switching versions. Never delete or replay receipts by hand. In particular,
follow the boot retirement procedure above for an old-boot journal.
Repeat stopped native checks and candidate acceptance before installation.

The 450-cycle, one-second pulse=5 simulation issues 57 CLI shaper triplets
instead of 59 with the same 538 observations. Constant load is unchanged.
The new paired entry requires two prior mixed matches, the qualified WAN
path and route evidence under ten seconds old. It consumes no stale credit.
After 15 matching healthy full observations on WAN fallback, only the GUI
snapshot may wait eight seconds. Control and heartbeat cadence are unchanged.

### 1.21.0-rc23 Sustained paired checks

Run `python3 -B scripts/virtual_flow_cost.py` offline. The 260-cycle
`first_pair` fixture advances by 1.1 seconds and should return 259 frames
with 272 shaper observations and 32 CLI triplets. At exactly one second
the 650-cycle fixture retains 44 triplets. Neither fixture predicts host CPU.
Only the established sparse load path can bring the full check forward.
The same indexed CLI endpoint can now refresh native parity after 24
consecutive load rounds when the long window has been earned. A bad
index, counter or shaper result still discards the observation.

After one hour of uninterrupted healthy progress, continuous isolated
supervision publishes ordinary status every 26 seconds. A stall clears
the accumulated healthy time. Heartbeat polling, terminal events and
recovery writes retain their prior deadlines.

In watch comparisons, positive `resource_impact` values indicate savings
per thousand samples. A missing measurement or incomparable workload gives
null. Broker payload counts serialized bytes. OS output block counters
cannot establish SSD wear or physical bytes written.

### 1.21.0-rc22 One-second traffic dips and WAN fallback

Run `python3 -B scripts/virtual_flow_cost.py` and inspect `dip_cost`. In 450 simulated cycles with a one-second step and a five-cycle traffic pattern, IPFW reference triplets fall from 65 to 59 relative to RC21. Both runs keep 538 shaper observations and 449 controller frames. Constant load at the same cadence retains the existing 38 triplets over 450 cycles. This optimization does not extend an age or read limit. An ineligible budget is discarded before taking a fresh independent reference. Either edge can reject the sample.

The `verified_dummynet_us` figure in `scripts/virtual_inventory_cost.py` includes the Python guard with simulated batch I/O. Run FreeBSD parity checks in a stopped lab before adopting a build. A corrupt second scheduler reply must fail the complete batch. Current rates, queue settings and both FQ-CoDel records remain independently checked.

During WAN fallback, three consecutive unchanged healthy full observations can space replaceable dashboard metrics to five seconds. Loss, elevated latency, state changes and recovery wake publication. The controller, heartbeat and archive cadence are independent. In `python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries`, 1,008 synthetic recoveries yield 38,304 metrics replacements versus 42,336 in RC21 with the same 9,072 archived minutes. Simulated metrics payload falls from 67,285,367 to 60,842,919 bytes. This stress profile does not measure SSD writes or predict savings during healthy operation.

Inspect `fallback_history.last_paired_recovery` for the latest unambiguous recovery timestamp and duration per cause. The bounded log can span sessions. Unmatched events cannot establish current health or outage duration.

### 1.21.0-rc21 Slower sustained load

The 30-second reference deadline can arrive before sixteen successful load exits. With bounded native routing, a renewable shaper, native addresses and anchored echo, a scheduled full poll can pair a new CLI reference with native reads after 12–15 exits. The count survives only a successful qualifying poll. Forced checks, writer validation and the recovery journal remain independent. A name change within the route batch invalidates it even if the interface index stays constant.

Run `python3 -B scripts/virtual_flow_cost.py` and inspect `slow_load`. At two seconds per cycle in 450 simulated cycles, RC20 used 106 IPFW triplets and RC21 uses 55. Both deliver 449 frames and model 162 route commands. At one second both use 38 triplets. These fixtures do not measure throughput or FreeBSD CPU. The `route` and `wan` sections of `scripts/virtual_probe_cost.py` measure Python adapters against synthetic responses.

With `python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries`, heartbeat operations fall from 40,489 to 39,480. Only timestamp refreshes decrease. Heartbeat replacements (2,017), metrics replacements (42,336) and archived minutes (9,072) stay constant. Serialized metrics grow slightly. These counts cannot establish physical SSD writes. The heartbeat interval remains capped at 15 seconds with a 30-second watchdog.

Before deployment, verify the target headers and native parity in a stopped lab. Compare similar traffic and sample intervals, inspect fallback causes and verify the live queue hierarchy after reload. Leave an ongoing trial untouched.

### 1.21.0-rc20 Short dips under load

An isolated low-demand poll can leave zero native reads for the next busy entry. On a qualified mixed WAN, the collector now pairs the required CLI entry with a fresh native inventory. Only an exhausted, verified window is eligible for this additional pairing. An independent exit observation remains mandatory. A failed comparison rejects the poll. No extra credit is assigned to old observations.

In `python3 -B scripts/virtual_flow_cost.py`, inspect `dip_cost` for the one-second fixture with four busy cycles followed by one quiet cycle after startup. RC19 and RC20 both delivered 449 frames in 450 cycles with 538 shaper observations and no fallbacks. CLI triplets fell from 75 to 65. Constant load did not show a reduction. These counts do not measure host CPU.

A successful native batch still issues two inventory queries and two FQ-CoDel queries. The warm comparison covers 28 native words, including both rates. A change to either rate, queue or ECN field cannot return the old pair. `python3 -B scripts/virtual_inventory_cost.py` times the Python adapter with synthetic I/O. `python3 -B scripts/virtual_xml_cost.py` reports both tag-rich and large-text allocation peaks.

The stable dashboard interval reaches 20 seconds earlier. Changes in probe quality, traffic class or fallback state still wake the publisher. In `python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries`, replacements declined from 43,008 to 42,336. The fixture retained 9,072 archived minutes and 40,489 heartbeat operations. These are application counts. Check real storage traffic and live kernel compatibility separately on a test appliance.

### 1.21.0-rc19 Mixed load and publication costs

On a qualified mixed WAN, a discarded transition can bring a paired check forward when six observations remain and the reference is at least 14 seconds old. An eligible immediate follow-up can use its existing CLI counter endpoint for parity after verifying native counters on both sides. A mismatch invalidates the observation. No elapsed time or observation credit is added to an old reference.

Run `python3 -B scripts/virtual_flow_cost.py` offline. In the 650-cycle seven-step pulse fixture, RC18 and RC19 both produced 561 frames, 89 discards, 652 shaper observations and 918 route observations. CLI shaper triplets fell from 100 to 74, route commands from 237 to 159 and modeled netstat calls from 290 to 212. These counts describe the fixture only.

Run `python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries` to exercise pauses and recovery. The steady threshold is two matching samples. Snapshot replacements fell from 44,184 to 43,008 with the same 40,489 heartbeat replacements and 9,072 archived minutes. Payload sizes measure application data only. Filesystem and physical device writes require separate measurements.

Compare two completed watches of equal duration in baseline-first order.

```sh
cat rc26-72h.json rc19-72h.json | python3 -B scripts/native_trial_report.py --compare-watches --compact
```

Inspect `command_impact` for ipfw, route and netstat together. Missing counts or dissimilar workloads cannot establish savings. Check individual regressions, CPU, fallbacks and recovery alongside command volume. A comparison does not authorize deployment.

### 1.21.0-rc18 Delayed samples and device I/O

Leave the RC26 soak and its checkout unchanged. In a separate development environment
run `python3 -B scripts/virtual_flow_cost.py`, `python3 -B scripts/virtual_probe_cost.py`
and `python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries`.

Compare the last 480 cycles after a 170-cycle prefix. At 1.2 s, RC17 to RC18
changes modeled netstat from 77 to 60 and IPFW triplets from 19 to 20.
Route commands rise from 57 to 60. At 1.05 s, modeled ifconfig drops from
17 to 16. Both cases retain 480 frames and 960 route observations. These
are deterministic examples, not predicted service averages. An earlier
paired observation can shift the number of full checks inside a window.
A fresh address read is required even if a recent CLI rendering is reused.
Neither count nor expiry is reset on reuse.

For optional device evidence after switching to this source, substitute an
actual single disk name for vtbd0 on both sides. Use the same disk, interval
and comparable traffic when comparing versions.

```sh
env LC_ALL=C iostat -x -w 10 -c 7 vtbd0 | /usr/local/bin/python3 -B scripts/native_trial_report.py --device-window vtbd0 10 7
```

This separate stdin report ignores the initial boot average and expects
six uniform intervals. It checks the device, count and rate columns and
rejects mixed devices, truncated captures or incompatible formats. The
nominal duration comes from the arguments. Rounded rates yield estimates
only. A guest disk includes all VM workloads, caching and delayed writes.
Do not add this estimate to the per-process JSON bytes or infer physical
SSD wear. The reporter never starts iostat and does not change the watch.

### 1.21.0-rc17 Sustained load and short bursts

Keep the RC26 soak running. Run `python3 -B scripts/virtual_flow_cost.py` and
`python3 -B scripts/virtual_xml_cost.py` in the candidate checkout only.
The warm cases subtract the first 170 cycles of a deterministic 650-cycle replay.
They model calls and do not measure throughput or FreeBSD kernel costs.

| Last 480 cycles | RC16 | RC17 |
| --- | ---: | ---: |
| 1.1 s sustained, modeled netstat | 70 | 53 |
| Sustained, shaper observations / frames | 498 / 480 | 497 / 480 |
| Four loaded then two quiet, IPFW triplets | 53 | 32 |
| Same bursts, route commands | 126 | 48 |
| Same bursts, shaper observations / frames | 560 / 400 | 560 / 400 |

An earlier full pair moves the next deadline. The sustained window contains
one fewer periodic pair. Both cases keep their controller frame counts and
two route observations per emitted frame on average. No CLI comparison gains
time or reads. Compare fallbacks and discarded frames before comparing CPU.
The largest synthetic topology has 120,000 flow records across two dumps.
Actual FreeBSD record widths and accepted dump bounds still apply.

After 900 seconds of healthy continuous operation the supervisor targets
24 seconds between running status publications. A progress lapse resets
qualification. Count these file replacements separately from heartbeat,
metrics and physical disk writes. The status freshness limit remains 30 seconds.

### 1.21.0-rc16 Initial calibration on a verified fast path

Leave RC26 and its matching report source in place during the live test. Run these offline checks in the development checkout.

```sh
python3 -B scripts/virtual_flow_cost.py
python3 -B scripts/virtual_publication_soak.py --hours 168 --recoveries
```

Compare strict_calibration and periodic_ipfw. After five complete quality samples, while all three baselines contain 5–14 observations, the continuous fast collector can pair a fresh CLI entry with native rule, scheduler, queue, address and route checks. It still samples counters and echo via CLI. A clean exit reads the kernel again. No read budget survives the pair. Missing replies invoke the strict exit. Forced polls, writes, recovery and initial prime keep their independent checks. A mismatch discards the interval before controller dispatch.

At one-second cadence, 650 cycles produced 649 frames, 674 shaper and 1274 route observations in both cases. Modeled IPFW triplets fell from 54 to 44, ifconfig calls from 57 to 47 and route calls from 171 to 141. These savings occur at initial calibration. They must not be extrapolated to each subsequent 650 cycles. A restored calibration may skip this stage entirely.

With repeated WAN outages, lock contention, reloads and adapter recoveries, 514080 samples retained 9072 archive minutes. Pending tuple storage at 59 rows was 21600 bytes versus 24432 on the same interpreter. This excludes nested values and process RSS. Metrics snapshots fell from 45192 to 44184 with unchanged 20-second GUI and 15-second heartbeat ceilings. Serialized JSON byte counts do not measure physical disk writes.

Before switching versions, repeat stopped acceptance, native WAN and combined shaper comparisons on the actual FreeBSD host. Verify both FQ-CoDel schedulers, route identity, fallback behavior and a cold calibration. Compare steady CPU separately under matching load. No deployment or policy change is required for the offline tests.

### 1.21.0-rc15 Periodic WAN parity and short dips

Leave a running trial and its matching source checkout untouched. Run the following in a development checkout.

```sh
python3 -B scripts/virtual_flow_cost.py
python3 -B scripts/virtual_publication_soak.py --hours 24 --recoveries
python3 -B scripts/virtual_xml_cost.py
```

The periodic replay now counts both strict CLI counters and adapter references in modeled_netstat. At one-second cadence the 650-cycle replay went from 105 to 88 modeled netstat calls with 649 frames. With one quiet cycle in five after warm-up, 450 cycles went from 138 to 85 CLI shaper triplets with 538 shaper observations and 449 frames. These are fixture results. The continuous CLI collector can supply a periodic endpoint via the indexed reader after 60 verified load observations. Both direct reads must agree on interface identity and bound the CLI result. Existing read limits and the ten-second endpoint deadline still apply. A short dip retains a strict counter read and a separate exit snapshot. Neither path grants write authority.

Three matching healthy mild samples enter coalescing. After five and sixteen stable observations the GUI interval reaches 15 and 20 seconds respectively. The heartbeat ceiling remains 15 seconds. The recovery replay produced 6456 metrics replacements versus 6672 for RC14 with 1296 archived minutes. Watch broker_bytes_by_sink counts completed payload bytes only for fully covered intervals. Filesystem amplification, logs and supervisor I/O are separate.

Before deployment repeat stopped acceptance, WAN parity, native shaper and routing checks on FreeBSD. Compare matched load intervals and check for fallback, missing history or stale GUI state. Do not bypass the lifecycle lease.

### 1.21.0-rc14 Rising traffic during counter parity

Keep the installed RC26 and its matching report source unchanged during a live trial. Run the new offline replays on a separate development machine. Before any switch, repeat stopped acceptance, WAN and combined Dummynet parity on the actual FreeBSD host. No new write authority or opt-in is introduced.

A spike can arrive on the exact sample that reads the indexed CLI counter between two direct reads. On a qualified sparse path with a matching echo source, complete the pending WAN verification before both independent transition observations. Reject a changed gateway, index or shaper and re-prime. Keep the discarded interval out of the controller. A successful telemetry comparison may now supply its original counter reference time to the same adapter. The counter endpoint enforces the original read and time limits. Adapter-only gaps can exceed ten seconds across strict polls without authorizing an expired direct sample.

Run python3 -B scripts/virtual_flow_cost.py. The replay counts each strict route identity as one modeled ifconfig call, plus actual adapter references. The netstat column covers the adapter only. Shaper triplets include full CLI snapshots and independent paired comparisons.

| Synthetic cycles | IPFW triplets RC13 → RC14 | Route | Modeled ifconfig | Adapter netstat | Frames in both |
| --- | --- | --- | --- | --- | --- |
| 600, pulse 12 | 171 → 70 | 393 → 189 | 131 → 63 | 97 → 80 | 552 |
| 1000, irregular | 101 → 68 | 276 → 210 | 91 → 70 | 122 → 121 | 935 |
| 650, sustained | 54 → 54 | 171 → 171 | 57 → 57 | 67 → 67 | 649 |

Both directions are still read from the kernel every time. The fast batch path can reuse validation of the identical built-in tuple objects. It compares all 26 native words and checks current rates. Run scripts/virtual_inventory_cost.py for a synthetic wrapper benchmark without kernel work.

Run python3 -B scripts/virtual_publication_soak.py --hours 24 --recoveries. Under uninterrupted mild telemetry, GUI spacing reaches ten seconds after four matching observations and twelve after eight. Loss, latency spikes and transitions still wake publication. The recovery replay reduced metrics replacements from 6744 to 6672 and heartbeat refreshes from 5735 to 5615 with 1296 minutes archived. These counts do not measure physical device writes.

For complete comparable watches, compare_watches also flags a final six-hour RSS median increase above both 4096 KiB and 15 percent per role. Missing older fields remain unknown. Compare the workload and full measurement mix before interpreting a change.

### 1.21.0-rc13 Mixed reference timing and resource watch

Run python3 -B scripts/virtual_flow_cost.py offline. A mixed entry already discarded at a transition can advance a CLI comparison after three mixed matches. This consumes the remaining read budget. A fresh comparison is required to renew it. Only a primed bounded route window after four matches may exclude the successful CLI reference itself from the unchecked entry count. Time limits, write validation and fallback remain in force.

| Replay | CLI shaper triplets RC12 → RC13 | Route commands RC12 → RC13 | Frames in both |
| --- | --- | --- | --- |
| 550 cycles, pulse 11 | 92 → 64 | 276 → 180 | 502 |
| 1000 cycles, repeating 11/16/12/17/20/13 | 121 → 101 | 336 → 276 | 935 |
| 650 steady cycles | 54 → 54 | 171 → 171 | 649 |

These are synthetic command counts. Repeat stopped native parity and acceptance on FreeBSD before installing. The C fixture exercises dirty failed dumps and truncated headers. It cannot certify the appliance ABI.

The second locked check of changed configuration at least 256 KiB compares against the first snapshot in chunks. Any differing bytes or stamp invalidate the observation. Continuous status spacing moves from 20 to 22 seconds after two healthy minutes and returns to 10 seconds on stalled progress. This affects status.json only. Device writes depend on filesystem behavior.

With matching source and installation, scripts/native_trial_report.py --watch-hours 168 --expect-commit SHA accepts a full commit ID. Complete watches of at least 24 hours discard warmup for RSS analysis. Growth of at least 4096 KiB between the first and last six-hour medians with at least 75% rising hourly steps triggers review. Investigate workload and allocator behavior before inferring a leak. An incomplete series cannot establish stability.

### 1.21.0-rc12 Short bursts and availability

Keep RC26 running while reviewing offline. The new mixed burst tier requires three matched mixed references, a primed native pair, four route matches, actual CLI route evidence no older than the topology, fewer than 20 route entries and at least four remaining shaper observations at eligibility. Recovery, forced parity and the continuous tier exclude it. Follow-up eligibility stops after 19.5 seconds and the anchored path expires at 20 seconds. This does not reset the 25-second mixed window or its observation budget. Every native observation still checks kernel data. Repeat stopped acceptance and native parity on FreeBSD before deployment.

In scripts/virtual_flow_cost.py the 750-cycle pulse=15 replay used 60 CLI shaper triplets and 186 route calls versus 104 and 318 on RC11. Both emitted 701 controller frames and made 369 shaper observations. The steady 650-cycle replay stayed at 54 triplets and 171 route commands. Do not extrapolate synthetic command counts to whole-machine CPU. The C fixture uses a synthetic ABI.

Only availability.json uses the new 15-minute checkpoint. After the first Q minute, three batches each of 5, 8 and 10 consecutive Q observations must succeed. Gaps, other states and failed writes reset eligibility. Abrupt termination can leave up to 14 missing Q observations instead of nine. Recent history, long-range checkpoint cadence, heartbeat and recovery remain independent. The synthetic full-week rolling window in availability_cost() required 102 replacements per day instead of 147. Payload counts exclude filesystem overhead and device amplification.

Run python3 -B scripts/virtual_publication_soak.py --hours 168 with and without --recoveries. The latter adds repeated pauses and synthetic adapter transitions. Hourly process_maxrss_hourly is the OS process high-water mark in platform units, including the test harness. The table comparison counts Python row containers and shared keys at the first largest pending batch. It excludes payload objects and transient expansion at flush. This is an accelerated publisher check, not an appliance endurance test.

### 1.21.0-rc11 Dummynet and archive costs

Keep the RC26 trial and checkout unchanged. This branch is for offline review. Before deployment repeat stopped acceptance and native parity checks on the target. The flow benchmark uses a synthetic record size, so 32768 fixture flows do not imply that many FreeBSD records fit in the bounded kernel reply. The C reader keeps the same inventory limits, queue ownership and FQ checks. A different record type returns control to the enclosing parser. There is no new write authority or extension of CLI reference deadlines.

Run scripts/virtual_inventory_cost.py to exercise a late distinct target after 20000 duplicates. Only complete consecutive comma-delimited duplicates are skipped during set projection. The XML still undergoes complete parsing. The history tag pool is private to one read and capped at 32 short strings.

Run scripts/virtual_history_cost.py for a synthetic day. RC10 wrote 2098166 logical archive bytes in 32 replacements. RC11 wrote 1580074 in 24, with the same final size and coverage. Continuous isolated operation now holds up to 59 pending minute records between batches instead of 44. This increases pending memory and potential long-range gaps on abrupt termination. Day changes and verified clean stops flush pending history. Recent minute records and recovery persistence are unchanged.

Run scripts/virtual_publication_soak.py --hours 72 alone, with --compound, and with --recoveries. The latter injects adapter state changes after overlapping WAN, lock and reload pauses and checks immediate publication. It exercises the publisher, not kernel recovery. Regular and compound runs preserved 4248 and 3888 archived minutes respectively. For similar workloads the watch comparison flags increases above both 20 percent and 0.25 MiB/hour per broker sink or 10 output operations per 1000 samples per role. Missing counters are excluded. Neither measure represents physical device bytes.

### 1.21.0-rc10 FQ-CoDel parity and steady load

Keep the RC26 trial running. No installation, runtime switch or service restart is needed to review this branch. Before any future switch repeat stopped acceptance, combined shadow parity, the FQ shadow and WAN load checks with the target FreeBSD headers and ABI. Reject partial data or mismatches.

The combined path retains both inventory dumps and both FQ-CoDel queries. The C fixture exercises the standalone pair reader without opening a socket. A failed operation cannot publish the first scheduler alone. CLI parsing accepts exact integer microseconds, including fractional milliseconds that convert without rounding. The kernel pair and the standalone comparison are separate benchmarks. Run scripts/virtual_inventory_cost.py for synthetic Python CPU costs. Neither benchmark predicts whole-appliance CPU.

At a periodic entry with at least 24 continuous load rounds and three prior route matches, a primed native pair can bring forward the fourth CLI comparison. Only successful parity permits the existing long tier. No additional read credit or elapsed time is granted. In scripts/virtual_flow_cost.py the 650-cycle replay needs 54 CLI ipfw triplets instead of 55, retaining 674 observations and 649 frames. At 3500 steady cycles it saves the same single triplet. The mixed 1000-cycle fixture stays at 72.

A healthy stable native view reaches 15-second GUI spacing after seven qualifying samples and 20 seconds after twenty. An event or departure from the stable class wakes the view. The heartbeat is independent. A 72-hour scripts/virtual_publication_soak.py simulation gave 13464 GUI replacements versus 13824. With --compound it gave 14184 versus 14544. These are synthetic logical replacements, not physical block writes.

Watch comparisons check each adapter CPU cost in microseconds per sample only when traffic is similar and both counters exist. Increases must exceed both 20 percent and 50 microseconds per sample to flag review. These thresholds are diagnostic heuristics and never authorize a rate change.

### 1.21.0-rc9 short bursts and resource history

Keep RC26 running during development. For offline comparisons run scripts/virtual_flow_cost.py, scripts/virtual_inventory_cost.py and scripts/virtual_publication_soak.py --hours 72 with and without --compound. Before any changeover repeat stopped candidate acceptance, combined shadow parity and WAN load checks on the target FreeBSD build. Stop on mismatch. The native reader has no new write authority. The general decoder still handles flow records and extra queues.

A mixed reference can cover a new burst below 15 seconds only after three matched mixed references, four route matches, a primed native pair, native addressing and a route reference less than 30 seconds old. The immediate follow-up requires at least two reads remaining and age at most 14.5 seconds, otherwise the ordinary 9.5-second gate applies. No timestamp, credit or read budget is renewed by reuse. A forced check or recovery disqualifies extension. Both native boundaries remain mandatory for the shortcut.

On 550 synthetic ticks with four busy ticks per eleven after warm-up, RC8 and RC9 emitted 502 frames and discarded 48. CLI ipfw triplets fell from 110 to 92 and route commands from 330 to 276. The largest observed gap between CLI route checks was 31 ticks in both runs, including transitions. This is distinct from the age of a reference eligible for reuse. Other traffic patterns can show no savings. Check injected drift at both ends in tests/test_native_combined.py.

Only consecutive observed quorum minutes qualify for the ten-minute availability batch after three full five-minute and three full eight-minute batches. Gaps, phase changes and loss reset eligibility. Up to nine minutes may be absent after a crash. A day of uninterrupted quorum took 147 replacements versus 182 previously. The compound 72-hour simulation reduced GUI replacements from 14760 to 14544. The ordinary simulation stayed at 13824. Heartbeat and journal policy are unchanged.

Use the advanced chart cursor to compare resource measurements at one timestamp. Missing values remain unavailable. Weighted CPU and time above budget use measured bucket durations. A bucket mean cannot identify individual spikes. JSON totals exclude filesystem overhead and do not measure physical device writes.

### 1.21.0-rc8 paired checks and history

Keep the RC26 trial running. This candidate only changes the existing native measurement path, reporting and telemetry storage. No new writer or privilege. Before a future switch repeat stopped acceptance, combined shadow parity and WAN load checks on FreeBSD. Refuse mismatches.

A mandatory paired CLI entry can be followed by up to 30 native observations strictly inside its 30-second epoch under sustained load. Ordinary renewal still allows 29. Downgrade retires the additional observation immediately. Both native boundaries, periodic CLI checks and independent write guards remain mandatory. After two verified light sets, a primed topology and four route matches permit sharing a newer CLI route set below 25 seconds and 24 entries. This never renews its timestamp. A warm continuous fused path with a long rule window can use 9.5-second counter spacing while route age is below 27 seconds and more than three reads remain. The counter endpoint enforces the original deadline independently.

Using periodic(3500) from scripts/virtual_flow_cost.py with tests and scripts on PYTHONPATH, steady replay retained 3499 frames. CLI ipfw triplets fell from 154 to 150, route calls from 465 to 456 and adapter netstat from 398 to 353. All three counts were unchanged in periodic(3500,mixed=True). The extra decoder case exercises 4096 child IDs on an unrelated scheduler. It measures synthetic parsing, not kernel time.

Use scripts/virtual_history_cost.py for a full synthetic UTC day and scripts/virtual_publication_soak.py --hours 72 with and without --compound for interruptions. The continuous archive now checkpoints every 45 observed minutes with at most 44 pending minutes at risk on crash versus 29 previously. A UTC day change or verified clean stop flushes pending records. The separate recent history still receives every minute. A larger pending batch uses more memory. Recovery journal, heartbeat and stop policy remain unchanged.

Interval comparison includes broker bytes per sample and per sink only if both reports supply valid counters. A short interval can miss a whole archive batch. Prefer matched multi-hour watches and inspect load and fallback differences. Logical byte totals exclude filesystem amplification and cannot establish physical SSD writes.

### 1.21.0-rc7 bounded polls

Leave the RC26 trial running. All comparisons below are offline. Before a future switch repeat stopped acceptance, combined shaper shadow and WAN load checks on FreeBSD. Reject discrepancies. No new privileges or native write path are introduced.

After four CLI matches, a primed native shaper reference and no pending recovery or forced parity allow mixed route checks at 30 seconds or 30 entries instead of 27. Native lookups continue. Within a verified burst, counter checks can use seven or eight seconds before returning to shorter spacing near renewal. At 24 consecutive load samples an actual periodic CLI renewal can open the existing sustained rule budget early. No old reference is extended. A downgrade still retires the extra reads. Full transaction and recovery checks remain independent.

Use periodic(3500,mixed=True) and periodic(3500) from scripts/virtual_flow_cost.py with tests and scripts on PYTHONPATH. Against RC6 the mixed simulation retained 3396 frames, 104 discards and 172 CLI ipfw triplets. Route commands fell from 471 to 456 and adapter netstat from 420 to 408. Adapter ifconfig rose from 115 to 117. Steady load retained 3499 frames and 465 route commands, with 154 instead of 155 triplets. In 650 steady cycles one extra netstat call offset part of the triplet saving.

Run scripts/virtual_publication_soak.py --hours 72 with and without --compound. Stable GUI snapshots reach 18 seconds after 30 qualifying views and 20 after 60. A change of class resets the tier. The simulated regular and compound cases replaced metrics 13824 and 14760 times versus 14112 and 15480. These are logical replacements, not device writes. An abrupt exit can lose the latest unpublished GUI view. History, heartbeat and recovery schedules are unchanged.

Run scripts/virtual_xml_cost.py to inspect temporary revision comparison allocations on a synthetic 1.2 MB document. Duplicate identity names or numeric fields within a record and nested membership values now fail closed. Resolve ambiguous account XML before continuing.

### 1.21.0-rc6 mixed loads and availability history

Keep the RC26 watch and checkout unchanged. The new read path is restricted to the existing native opt-in. Before considering a later trial, verify the stopped candidate, the combined shadow and the native WAN load checks on the target. Stop on any discrepancy. The native readers have no write authority.

A second burst may reuse a CLI comparison acquired before the discarded transition only after two mixed matches. The same epoch must survive both checked native observations on the discarded interval. Only its immediate successor can use the shortcut, with unchanged rates, bracketed counters, at least two remaining reads, reference age at most 9.5 seconds and no forced check or pending recovery. The entry and exit still query the kernel. An expired ten-second window at exit requires a strict listing. The original periodic polls and transaction guards are independent.

Run scripts/virtual_flow_cost.py offline. For 3500 cycles use the periodic replay described under RC4. The mixed replay kept 3396 frames, 104 discards, 1673 shaper observations and 471 route commands. CLI ipfw triplets fell from 206 to 172. Steady demand kept 155 triplets and 3499 frames. Test both mixed_entry and mixed_exit faults. Run scripts/virtual_xml_cost.py to compare temporary allocations and timing on a synthetic 1.2 MB document. The first read of each large unchanged observation compares all bytes under lock in a local 96 KiB buffer. Any changed chunk requires a complete reread. File type, path, owner, link count, content and stamp checks remain mandatory.

Only availability.json uses the longer batch. After the first recorded quorum minute and three successful batches of five consecutive healthy observations, flush each eight. Missing quorum, gaps, non-running phases and failed saves reset that progression. Up to seven pending minutes may be unknown in the GUI or lost after a crash. Never backfill them. In the availability_day simulation a full week followed by 1440 consecutive healthy minutes required 182 replacements versus 289 for RC5. Logical JSON payload fell from 2947000 to 1855894 bytes. Measure device writes and session CPU separately. The heartbeat, recovery journal, status and per-minute traffic history retain their existing policies.

### 1.21.0-rc5 FQ-CoDel verification and publication costs

Keep the RC26 checkout unchanged during an active watch. Use a separate development environment for offline replays. On FreeBSD verify the combined shadow while stopped before considering a controlled trial. Never bypass a refused lease or clear a pending journal to run a comparison.

The batch decoder still reads two inventories and both scheduler parameter blocks. Only complete results are published. A different rate, queue parameter, FQ-CoDel field, CLI signature or binding token cannot use cached parity. The C scheduler decoder uses nonzero bandwidth as the selected-link marker. A new group and the end of the dump both require a complete scheduler and child list. The sanitizer fixtures exercise synthetic layouts only.

A compact full poll may move up to three seconds earlier when its shaper budget is exhausted and the adapter has at least 16 consecutive load observations. No extra reads or reference lifetime are granted. A primed fused reader can space counter comparisons to nine seconds after 20 consecutive load observations and four matching route checks. After 60, the scheduling threshold can reach 9.5 seconds while route age is below 14 seconds and more than three shaper reads remain. The endpoint still enforces its own deadline. Interrupted load, forced parity and expired references retain their independent checks.

Repeat the RC4 periodic replay with mixed=True and mixed=False. In 3500 mixed cycles the adapter used 420 netstat references (formerly 471), 115 ifconfig references (114), 206 CLI shaper triplets and 471 route commands (both unchanged). In steady load the corresponding numbers were 399 (425), 118 (118), 155 (156) and 465 (468). Delivered frames remained 3396 and 3499 respectively. A triplet counts three ipfw commands in the replay. Other paths including writes have separate costs.

Run python3 -B scripts/virtual_publication_soak.py --hours 72 and repeat with --compound. Under stable conditions the replaceable GUI snapshot may wait 20 seconds after 180 qualifying observations. Scheduling delays can consume the five seconds of freshness margin. Heartbeat spacing, per-observation validation, history accounting, event publication and recovery persistence are independent. In the regular replay metric replacements went from 14544 to 14112 and both retained 4248 archived minutes. Under compound interruptions both published 15480 snapshots and retained 3888 minutes. Compare real CPU, block operations and fallback windows on the target before promotion. Serialized bytes are not device writes.

### 1.21.0-rc4 transition checks and fallback accounting

The next compact poll may use native shaper reads at both boundaries only when the discarded transition completed two checked native observations and acquired a new independent CLI reference. The reference must match the primed window, be at most 2.5 seconds old and have at least two reads remaining. The transition marker expires on the very next poll. Changed rates, forced checks, pending recovery and stale evidence cannot use this shortcut. Transaction, write and rollback validation remain independent. Unsupported layouts use the existing fallback.

After four CLI route matches and full shaper parity, light observations may space comparisons to 27 seconds. If the last actual CLI route comparison reaches 30 seconds, the next light read forces a counter bracket. Both the counter and route checks still use fresh evidence. Extra netstat calls can offset some of the savings. A pause can extend wall time between polls.

Run scripts/virtual_flow_cost.py offline. For the extended mixed replay use PYTHONPATH=tests:scripts python3 -B -c 'from virtual_flow_cost import periodic; print(periodic(3500,mixed=True))'. RC3 and RC4 delivered 3396 frames, discarded 104 transitions and performed 1673 shaper and 2830 route observations. CLI shaper triplets changed from 276 to 206, route calls from 522 to 471 and adapter netstat references from 454 to 471. Sustained load alone saved one triplet in 3500 cycles. Fixtures cannot predict CPU on a busy FreeBSD router.

The offline revision reviewer feeds Expat in 64 KiB pieces. Only the revision element needs character events. The comparison still covers every byte outside the selected metadata. New long-range rows omit the version, empty probe statistics and absent delays. Recent session records keep their version. Existing archive rows remain readable. Measure logical bytes with scripts/virtual_history_cost.py and check actual device activity separately.

For complete watches with both counters, watch_costs.fallback_windows groups adjacent observations by counter changes or degraded endpoints and reports time-weighted CPU and per-sample costs. Prior incidents do not mark later quiet windows. Missing intervals suppress this comparison. The groups include other work and can have different traffic. Keep native_review alerts even after recovery. Finish the RC26 watch before changing the appliance checkout.

### 1.21.0-rc3 WAN cost and bounded configuration reads

In sparse mode, after four matching route references, compare the pinned interface with ifconfig again after 30 seconds or 60 address observations, whichever comes first. Both bracket ends count. Each observation still checks a new address row, index, mask, peer and broadcast. Clock reversal forces comparison. The route CLI schedule remains separate. After 60 consecutive load exits, a primed shaper with a fused WAN read and four route matches may retain the nine-second counter budget while route evidence is under 27 seconds old. Forced parity and independent counter deadlines still take precedence. No extension of write authority.

Run python3 -B scripts/virtual_flow_cost.py for synthetic mixed and sustained counters. For the longer paired case run python3 -B -c 'from scripts.virtual_flow_cost import periodic; print(periodic(3500))' with PYTHONPATH=scripts:tests. The paired adapter counts exclude other CLI polling. RC2 and RC3 produced 3499 controller frames and 157 CLI shaper triplets each. Adapter netstat calls fell from 484 to 425 and ifconfig from 122 to 118. Mixed traffic used 33 instead of 40 address references across 1000 cycles. Confirm appliance totals separately.

The topology decoder reads only selected link and queue fields after validating record sizes. It retains both fresh dumps and the FQ checks. Fixture timings exclude the real kernel ABI. During read-only observations, unchanged XML of at least 1 MiB is compared in 128 KiB chunks under the shared lock. Changed content is read in full. Run scripts/virtual_xml_cost.py to compare Python allocation peaks for one locked read.

After 120 consecutive stable native samples the GUI publication interval reaches 19 seconds. The heartbeat stays capped at 15 seconds. Run scripts/virtual_publication_soak.py --hours 72 with and without --compound to check the publication policy. In the regular simulation metrics replacements fell from 15048 to 14544 with 4248 archived minutes in both cases. Application payload bytes and block operation counts do not measure physical device writes. Compare watches with similar traffic and complete counters. Keep the existing RC26 checkout unchanged until its test ends.

### 1.21.0-rc2 cold shaper parity and publication

The first discarded mixed interval can now start a new topology window if the native shaper is present and the previous counter was bracketed. It requires fresh CLI rules, queues and schedulers plus native parity. No cold pairing during forced parity, pending recovery or a forced full poll. A mismatch discards the interval before dispatch. The existing independent reference deadlines and strict write path remain in effect.

Run python3 -B scripts/virtual_flow_cost.py offline. With a one-second synthetic cadence, RC1 to RC2 changes the 1,000-cycle mixed scenario from 106 to 101 CLI triplets. The 650-cycle steady case changes from 61 to 59. Each triplet is three ipfw listings. Compare route_commands, observations, frames and fallbacks under the same workload. selection_us covers only warm validation on a synthetic reader. The compiled topology timing uses a fixture ABI and does not measure kernel I/O.

The healthy isolated supervisor now refreshes status every 20 seconds instead of 15, with 10-second refreshes when heartbeat evidence is missing or old. The watchdog and status freshness limits remain 30 seconds. After 18 qualifying stable samples the GUI and heartbeat can use 15 seconds. After 42 the GUI can use 18 seconds. Loss, transition, latency spikes and verified changes still wake publication. Only disposable updates are spaced. Compare actual write counters and CPU on the appliance before drawing conclusions about disk wear or total CPU. Complete the existing soak before switching checkouts.

### 1.21.0-rc1 transition measurements and availability

The new fast path applies only after discarding a mixed native telemetry interval with a verified pair of shaper reads and a current reference. One subsequent poll may use new native route lookups at both ends and a fresh checked shaper exit. The previous counter endpoint must be at most 2.5 seconds old. A reset, forced poll or rate change cannot use this permission. Both full observations remain mandatory. No change to write authorization, rollback, CLI reference deadlines or the native opt-in policy.

The supervisor records the first healthy quorum minute immediately. Up to four more sampled minutes may appear as unknown until the fifth pending minute or a flush. A gap, clock reversal, loss of quorum, unknown observation or exit from running flushes the batch. A crash can lose buffered observations. Failed writes leave holes, never inferred availability. This only affects availability.json. Recovery journals, heartbeat, rate checkpoints and live metrics retain their write policy.

Run python3 -B scripts/virtual_flow_cost.py offline. Compare transition_cost with identical workload and instrumentation on RC26. Each CLI triplet represents three ipfw listings. The availability_day fixture starts with a full week and flushes at the end of 1,440 healthy minutes. Byte counts cover serialized JSON only, excluding filesystem and device overhead. Confirm performance on the appliance under comparable traffic after stopped-service acceptance. Keep the current soak on its original checkout.

### 1.20.0-rc26 aligned load checks

Finish the existing watch on the matching checkout. Inspect the stop result
and any pending handoff before switching. A stop with automatic save and
Apply enabled can change both configured and live rates. Record the resulting
limits. Use stopped acceptance, native rule, combined and WAN load checks
on the candidate before installation. Repeat the fast opt-in after install
because the native source digest changed. Check readiness and the reporter
commit before launching a new watch.

A successful independent entry during sustained load now keeps its original
count and timestamp through the paired native exit. After 60 consecutive
load observations, an exhausted long window can trigger the full check at
29 instead of 30 seconds. The collector still checks both endpoints and
takes a fresh native snapshot on the exit. Mixed shaper comparisons can
reach 25 seconds after three repeat matches, with at most 19 intervening
reads. No changes to pre-write verification or recovery.

Four matching WAN references retain the 27-second tier through short load
bursts. At this tier telemetry requests comparison at the next bracket
after 21 seconds. A newer CLI set less than 20 seconds old with fewer than
19 entries can cover a due telemetry comparison once. Never advance the
timestamp on reuse. Compare virtual_flow_cost.py cases separately. Counts
are synthetic and exclude unrelated calls during actual firewall work.

Stable native GUI samples can reach the existing 18-second interval after
75 qualifying observations. Heartbeats reach the 15-second interval after
30. Verify loss, latency and reload transitions and measure actual block
I/O separately from simulated JSON bytes or timestamp refresh counts.

### 1.20.0-rc25 periodic shaper comparisons

Keep the running trial and its reporter on their original checkout. After
the watch ends, use the same checkout for the candidate. With service stopped,
verify the pinned candidate suite, rule and combined shadows and WAN load
before renewing fast mode. The C sources changed. Check the installed
commit and actual native activation after startup. Compare like traffic
windows and check fallbacks, recoveries, CPU and command counts together.

On sustained load the required periodic CLI triplet can also serve as the
reference for a fresh native read. This requires at least 16 successful
load rounds, a recent bracket and an eligible shaper. A failed comparison
cannot authorize a write. Forced and pre-write checks remain separate.
The offline virtual_flow_cost.py periodic fixture counts every CLI triplet
including paired entries. In 650 cycles RC24 used 97 triplets and RC25
used 77, with 674 observations and 649 controller frames in both runs.
These counts use simulated kernel data.

Stable GUI publication can move from 15 to 18 seconds after 120 qualifying
samples. Transitions, verified commits and gains bypass this spacing.
Heartbeat spacing stays at most 15 seconds. Use virtual_publication_soak.py
for logical publication counts and virtual_history_cost.py for peak traced
Python allocations on the first archive batch. Neither measures physical
device writes or process RSS.

### 1.20.0-rc24 bounded reference intervals

Leave active trials and their matching reporter checkout alone. After the
trial, run stopped candidate acceptance, combined shaper and WAN load
shadows before a new fast trial. Confirm native activation and compare
command counts, CPU, RSS, fallback and recovery counts under similar load.

Mixed route and address CLI comparisons can reach 27 seconds after four
matches. The 22-second warm telemetry threshold still applies at the next
bracket. Mixed shaper observations can reach 20 seconds after three complete
matches, with at most 19 intermediate reads. The ten-second entry check
is unchanged. After 60 consecutive load exits and with route evidence under
15 seconds old, the counter comparison budget can reach nine. The endpoint
still checks its own ten-second deadline. CLI-only changes can take longer
to surface. Native checks still run between comparisons. These intervals
confer no permission to write or recover.

After 45 stable native samples disposable GUI metrics can use 15 seconds.
After 60 the heartbeat can also use 15 seconds. The supervisor uses the
healthy status cadence while progress is under 16 seconds old. The 30-second
watchdog and minute history period are unchanged. Metadata refreshes and
JSON payload counts do not measure physical disk I/O.

Use `scripts/virtual_flow_cost.py` for separate synthetic CLI budgets and
`scripts/virtual_history_cost.py` for a 720-row Python allocation and CPU
comparison. Run `scripts/virtual_publication_soak.py --compound --hours 72`
for simulated overlapping pauses and recovery. None of these runs
establishes FreeBSD performance or authorizes production rollout.

### 1.20.0-rc23 mixed traffic and Dummynet trial

Leave the active service and matching watch checkout untouched. After the
watch, run stopped candidate acceptance and both the WAN load and combined
shaper shadows before selecting fast mode again. The topology pin changes.

In fast mode, two complete matching CLI and native pairs allow 15 seconds
between mixed shaper references. Strict entry eligibility remains 10 seconds.
Fresh native reads and binding checks still run between references. Mixed
route comparisons progress from 10 to 15 to 20 seconds after two and three
CLI matches, with count limits as well. A newer CLI set less than 15 seconds
old can cover one due telemetry check. Its original timestamp is retained.
Warm telemetry checks become due after 22 seconds at the next bracket.
Continuous load retains the 30 second limit. Differences visible only to CLI
can therefore take longer to detect in mixed traffic. Writes and recovery
still require their own checks. These are polling thresholds, not guarantees
about wall-clock gaps during stalls or pauses.

Run `python3 -B scripts/virtual_flow_cost.py` for separate observation and
route replays. The IPFW fixture counts reference triplets. The route fixture
counts adapter commands separately from strict route checks. Use
`python3 -B scripts/virtual_inventory_cost.py` for Python allocation peaks
and mock batch cost. A warm read excludes setup, mapping pages and kernel I/O.

After 60 consecutive eligible native samples the GUI publication interval
can rise from 12 to 15 seconds. The 25 second freshness check, heartbeat,
minute history and durable writes are independent. Compare watch costs at
similar workloads. Shaper, boundary and light reference percentages use
their own observation counts. Native I/O percentage counts sends belonging
to completed C rounds, including timeouts. It does not measure packet loss.
Missing counters from older releases stay absent.

### 1.20.0-rc22 connected ICMP trial

Leave active trials and their checkouts untouched. After the trial, with the
service stopped, run the matching candidate checks, combined shaper shadow
and `python3 -B scripts/native_counter_shadow.py --wan-load --samples 20`.
On a clean run expect 20 each for `echo_io_rounds` and `echo_c_rounds`.
Inspect replies and fallbacks separately. A completed exchange can include
timeouts. Revalidate the opt-in after installation because both pins change.

Only the load and fast adapters use the C transport. The broker binds and
connects three nonblocking sockets, selects fresh entropy and retains ownership.
The shared 850 ms budget starts before entropy generation. The receive loop
caps reads at 96 and discards partial quorum on exhaustion. No extra probes
are sent on failure. Existing retry and CLI recovery policy still applies.
Run `python3 -B scripts/virtual_probe_cost.py` for synthetic costs. The I/O
fixture includes synthetic reply generation, with no live socket timings.
Verify real RTT and error behavior on FreeBSD before wider rollout.

Under healthy progress, periodic status publication drops from six to four
per minute. This does not predict physical disk writes. Status freshness
remains 30 seconds. Metrics, heartbeat checks, stop and journal semantics
are unchanged. Dummynet and route reference deadlines are unchanged.

### 1.20.0-rc21 native echo and heartbeat trial

Keep an ongoing watch on its matching checkout. After the trial, use
the stopped checks on the target machine before opting in again. The
pinned WAN source digest changes. For the stopped load check run
`python3 -B scripts/native_counter_shadow.py --wan-load --samples 20`.
Expect 20 completed `echo_c_rounds` on a clean run. Verify the selected
shaper separately with the combined shadow and run candidate acceptance.

The load and fast modes use a single C call to prepare three requests and
the corresponding complete echo reply bodies. Entropy, address checks,
fragment refusal, timeouts, sequence ownership and socket handling remain
in the broker. The codec has no sockets. A failed initialization refuses
native setup. Run `python3 -B scripts/virtual_probe_cost.py` for wire-checked
offline timings including the foreign call and Python transport fixture.

After 60 consecutive eligible load exits the maximum comparison interval
increases from 25 to 30 seconds. A mismatch visible only to CLI can take
five more seconds to detect. Native observations, transaction guards and
recovery checks still run separately. A gap above 2.5 seconds resets the
streak. Counter spacing remains bounded by eight on eligible rounds with
a route reference younger than 25 seconds. The independent ten-second
counter guard remains enabled. The extended inventory count is explicitly
tracked because the old projection could hide metrics beyond 20 reads
per warm check. Run `python3 -B scripts/virtual_flow_cost.py` to validate
all 3,500 inventory projections and replay the separate route scenario.

The continuous publisher can refresh an unchanged private heartbeat
using descriptor timestamps. It checks the selected session, directory,
file type, owner, mode, link count, inode and exact content. First writes,
rebases, long gaps, unsupported platforms and failed refreshes use atomic
replacement. The supervisor still checks identity and advancing timestamps.
Refreshes can generate filesystem metadata writes. Replacements, refreshes,
payload bytes and physical storage I/O are different quantities.
The publication replay models successful timestamp updates.

Watch comparisons flag a difference above ten percentage points in the
share of full observations and suppress savings in that case. Older
reports without both shares retain the traffic-based comparison.
Inspect CLI rates, fallback events and sample cadence before interpreting
any savings.

### 1.20.0-rc20 counter and publication trial

Keep an existing watch on its matching source. Repeat stopped native checks
and candidate acceptance on FreeBSD before testing the changed C reader.
The fast load path may now space netstat comparisons by eight rounds or
eight seconds after 60 continuous eligible exits with a route reference
younger than 20 seconds. A discrepancy visible only to netstat can take
longer to detect. Gaps over 2.5 seconds reset the streak. The independent
ten-second counter guard, route boundaries and write checks remain in force.
The replay reports the largest gap between CLI comparisons across modes,
including startup and the final tail. It is not a wall-clock SLA.

Run `python3 -B scripts/virtual_flow_cost.py` and compare against RC19.
The sustained fixture uses 559 vs 696 netstat calls for 3,499 frames.
The separate IPFW and route fixtures keep the previous reference counts.
Flow timing includes the Python call and excludes kernel I/O.

Run `python3 -B scripts/virtual_publication_soak.py --hours 72` with and
without `--compound`. Steady full samples enter six-second GUI spacing at
four observations and twelve seconds at eight. Mild telemetry reaches ten
seconds at ten and twelve at sixteen. Loss, latency spikes and changes
still wake the GUI publisher. Count replacements and serialized bytes
separately from physical device writes. Compare watches with similar
traffic and inspect full observation share, retries and CPU together.
For similar mean traffic, netstat and ifconfig now use the same regression
thresholds as route, ping and ipfw. A rise must exceed both 20 percent
and three calls per minute or both 20 percent and 50 calls per 1,000
samples. Missing command counters are not treated as zeros.

### 1.20.0-rc19 sustained load and inventory trial

Keep a running watch on its matching source. After it completes, repeat
the stopped checks on the target OS before enabling the new fast policy.
The topology source digest changes. FreeBSD headers and kernel observations
must agree with the CLI inventories on that appliance.

The fast reader still checks all native paths and selected topology on each
eligible load observation. A steady series can reach a 25-second comparison
window after 60 eligible rounds. A maximum of 24 intermediate reads applies
even with a stationary clock. A periodic full check can preserve the count
after a successful bracket, without refreshing the CLI reference timestamp.
The initial comparisons, forced checks, transaction guards and recovery
remain separate. Counter comparisons still have a six-round maximum.
A mismatch visible only to CLI may now take up to five extra seconds to
detect during continuous load. Check fallback history and CPU together.

Run `python3 -B scripts/virtual_flow_cost.py` for separate route replay,
rule reference and C flow decoding fixtures. Run
`python3 -B scripts/virtual_inventory_cost.py` for large XML and scratch
allocation fixtures. Python heap measurements exclude mapped pages. The
private Dummynet buffer retains its 1 MiB capacity and full clearing on
read failure. Assess real memory use with the broker RSS trend.

The trial report groups transport failures by acquisition phase. These
counts can span sessions in the bounded log tail. Watch comparisons include
per-command invocations per 1,000 samples when both reports supply them.
For similar mean traffic, increases above both 20 percent and 50 calls per
1,000 samples flag route, ipfw or ping for review. Older reports leave
these comparisons absent. They remain usable for common metrics.

### 1.20.0-rc18 route and history trial

Leave any running watch on the matching checkout until it completes. On a
separate test system or after the current trial, run the stopped native
route, combined shaper, WAN load and candidate checks before enabling fast
mode again. The route source digest changes. Check the installed policy
against the new bundle. Kernel ABI compatibility needs target testing.

Each observation still queries all three paths on a fresh socket. The
request shares only invariant bytes. A short write, malformed matching
reply, inconsistent index or expired deadline fails the batch. The C
fixture intercepts transport calls and exercises the production encoder.
CLI cross-check limits and write authority have not changed.

Advanced history shows route and ipfw commands per second over measured
time. Native reads are excluded. Monitor the adapter CPU and command
charts together. Counter resets and mixed older intervals can leave gaps.
Existing days remain readable. New archive buckets omit process IDs while
recent history retains them for session checks. The 30-minute batch cap,
UTC boundaries, atomic replacement and durability rules still apply.

Full stable native observations qualify for six-second publication spacing
after six consecutive eligible cycles and twelve seconds after ten. Mild
telemetry starts at four and reaches twelve seconds after twenty. Loss,
guard changes and verified writes still wake live publication. The 30-second
supervisor deadline and measurement cadence are unchanged.

Run `python3 -B scripts/virtual_history_cost.py` offline to replay 1,440
minutes into both tiers and time 20,000 sample projections. Replacement
bytes are serialized file lengths. They exclude physical storage overhead,
logs and other files. Compare repeated process CPU timings on the same host.

### 1.20.0-rc17 probe and resource trial

Keep an ongoing watch on its matching source revision until it finishes. Before a live trial,
repeat the stopped WAN load, combined shadow and acceptance checks on the appliance.
The new `python3 -B scripts/virtual_probe_cost.py` benchmark needs only a source checkout.
It uses prebuilt replies and a simulated route library. Timings exclude kernel and entropy
costs. Allocation peaks cover a warmed loop under tracemalloc and exclude previously
allocated buffers. Use the watch to evaluate actual process CPU and RSS.

Native ICMP still sends three independent challenges per round, with the same deadline
and read cap. Every batch route lookup resets output storage, asks the kernel about all
targets and resolves the interface name. The stored rendering is thread-local and bounded
to one target triplet. Normal CLI references and fallback intervals are unchanged.

Stable full samples reach 12-second publication spacing after 14 eligible observations.
Mild telemetry reaches ten seconds after 12 observations and twelve after 30.
A minute sample still collects fresh costs even when a live replacement is unnecessary.
History stores native sends and CLI ping invocations in extended fast-mode activity windows.
The graph aggregates counts before computing shares. Old windows, resets and windows
without attempts leave gaps. These counters do not measure packet loss.

A matched watch compares native send share and per-role input and output block operations
per thousand samples. Block counters cannot be converted to physical device bytes here.
For similar mean traffic, review a native share drop over ten percentage points or growth
in ping, route or IPFW exceeding both 20 percent and three commands per minute.
Missing fields do not produce savings. Review coverage and traffic patterns separately.

### 1.20.0-rc16 flow and reference trial

Leave the ongoing 1.19 watch on its matching checkout. No installed-file edits, restarts or
shadow runs are needed during the watch. After it ends, repeat the stopped combined
shadow, WAN load and acceptance checks before considering a new live trial.

Run `python3 -B scripts/virtual_flow_cost.py` from a source checkout with tests and a
C compiler. This runs separate synthetic experiments. Flow counts include both
scheduler and flowset records. The C fixture uses synthetic layouts and includes
Python dispatch. Compare repeated runs on the same host. The XML case is a setup
activation preview with 1.2 MB of unrelated data. Neither timing measures WAN CPU.
The route experiment includes periodic strict transitions. The separate IPFW
experiment uses one eligible observation per second with no transitions.

After 16 consecutive eligible load rounds the sparse native WAN path permits a
CLI reference age below 20 seconds, up from 15. The primed batch shaper retains
at most 19 intermediate reads. Every native observation still checks current
kernel data. CLI-only differences may take five additional seconds to detect.
The normal short budget returns on exit, gaps or loss of quorum. Write checks,
initial calibration and forced validation remain independent.

After 60 eligible mild samples the metrics and heartbeat spacing reaches 12 seconds.
The graph summary weights each valid CPU bucket by recorded seconds. Time covered
by buckets averaging above 5% cannot establish how long individual samples exceeded
the budget. The JSON rate excludes storage overhead. Paired watches flag growth
above 15% in broker bytes per sample and output block operations per thousand
samples where both counters exist. Block operations are not byte counts.

The trial report pairs same-reason fallbacks and recoveries in the bounded log.
An observed startup or terminal boundary clears pending pairs. Missing or duplicate
starts and reversed timestamps provide no duration. Overlapping spans cannot be
summed as downtime or used to attribute CPU cost.

### 1.20.0-rc15 cost trial

Leave the existing watch running on its original checkout. After it ends, repeat the stopped
combined shadow and acceptance checks on the candidate before testing on FreeBSD.
The batch guard removes intermediate Python lists and a dictionary. It still checks each
rate against the verified pair, including when the raw queue and scheduler bytes repeat.
The CLI reference cadence and strict write checks are unchanged.

Run `python3 -B scripts/virtual_publication_soak.py --hours 72` and repeat with
`--compound` on each revision. Compare heartbeat and metric replacements, JSON bytes,
archive minutes and pending depth. The mild interval increases from six to ten seconds
after 20 consecutive eligible observations. A demand change, lost reply or spike wakes
the display. The supervisor deadline remains 30 seconds.

In Advanced history, recorded payload is the amount for each measured bucket.
Use MiB/h to compare different window lengths. The day summary weights CPU by
observed seconds and shows the maximum broker high-water mark. Missing buckets
contribute no time. JSON payload excludes filesystem overhead and device amplification.

The session report counts historical recoveries separately only when counts agree,
both native adapters are enabled, state is active and no retry is pending.
`ready_for_72h_review` requires a matching expected commit and 72 session hours
within the summary thresholds. Review the independent watch for gaps, restarts,
new fallbacks and load coverage before drawing conclusions. The summary alone
cannot certify continuous operation or authorize a release.

### 1.20.0-rc14 sustained trial

Use the stopped compatibility and candidate checks below only after the existing watch ends.
On the fast native path, ten continuous load rounds allow a CLI reference age below 15 seconds instead of ten.
The route budget then permits 14 intervening entries. The shaper still permits at most 19 intermediate reads after warmup.
Fresh native route, address, rule, queue, rate and scheduler verification continues. This increases the time before
a CLI-only discrepancy can be detected. Mode changes, gaps and quorum loss reset warmup. Write and recovery checks stay strict.
Check the overview for combined route and IPFW calls per minute and their share of all external commands.
Compare matched watches with --compare-watches on stdin. Broker p95 RSS growth over 15 percent now triggers review.

After six healthy telemetry-only samples of the same demand class with raw excess below 6 ms and filtered excess below 3 ms,
the intermediate publication interval is six seconds. Quieter samples use the existing twelve-second policy.
A class change, lost response or threshold crossing wakes the intermediate publisher. The control loop still receives every valid sample.
The offline publication fixture spends long stretches at 4 ms raw and 2 ms filtered. Its savings do not predict device writes.
Run scripts/virtual_native_load.py and scripts/virtual_publication_soak.py --hours 72 for offline coverage.

### 1.20.0-rc13 measurement trial

Use the stopped compatibility check below after the existing watch ends. Inspect combined reads before enabling native measurements.
The batch reader reuses output space per thread and validates changed queue or FQ-CoDel parameters. A failed query invalidates the entire observation.
Mixed entries may refresh an expired shaper window using a full CLI comparison before a fresh native exit. Forced polls and write verification remain strict.
In sparse native WAN mode two validated telemetry references allow up to four intermediate native path sets. The 30-second reference limit still applies.
This helps only if the count limit is reached before the time limit. The standard mixed replay showed no route command reduction.

Stable full samples move to six-second publication after eight observations and twelve seconds after twenty. Healthy low demand uses twelve seconds after three observations.
A changed rate, lost reply or exit from stable load wakes publication. The 30-record archive cap remains. The first minute of a new UTC day flushes the old batch.
A batch crossing midnight previously required a replacement for each day, so batch counts alone cannot measure disk traffic.
Compare equal-duration watches with similar traffic. Use the individual command rates and output block counts per thousand samples to distinguish process I/O from logical payload.
Neither reports physical SSD wear. No additional device polling is required.

### 1.20.0-rc12 compatibility trial

Wait for the current watch to finish. With the service cleanly stopped and independent console access, run
`/usr/local/bin/python3 -B scripts/native_observation_suite.py --compatibility`
as root from the candidate checkout before installation. This sends active ICMP probes and acquires temporary leases.
It checks counters, routes, addresses, selected rules, five bursts of five combined reads and ten echo comparisons.
Both echo methods must reach quorum on every comparison. A transient outage can fail this check.
Review the first failed stage. A changed stopped fingerprint requires fresh review, even if rates match.
No backend is enabled. Run the normal candidate suite separately.

The brief report groups fallback events from a bounded log tail that may include earlier sessions.
Use session counters to establish current recovery. Compare matched watch intervals using broker bytes per sample
and MiB/hour by destination. These measure serialized payload. Filesystem amplification and physical device writes remain unknown.
The 72-hour offline replay produced 74,160 metrics replacements and 36,144 heartbeats over 252,720 samples.
RC11 produced 76,248 and 38,232 respectively. Both archived 4,248 minutes in 142 batches.
Settled full metrics can lag by twelve seconds plus scheduling delay. Changes still wake publication.

### 1.20.0-rc11 observation trial

After the existing watch finishes, verify the selected native pair on the
target FreeBSD version with the service stopped. Recheck the version-bound
native policy after upgrading. The selected reader now requests capacity two.
Additional shaping references invalidate this path even when disabled. The
kernel dump size, instruction checks, Dummynet checks, CLI parity deadline
and write authorization are unchanged.

For transport fallbacks inspect transport_phase (open, probe, transition)
and transport_kind (buffer, network, busy, timeout, socket, timing, validation).
These categories describe the observed failure, not the underlying cause.
Compact reports can include older sessions. Compare timestamps first.
The overview alone can omit malformed optional RTT variation. The health
reader and probe guard consistency checks remain strict.

Low-demand metrics after three calm samples and full metrics after thirty
settled samples target ten seconds. Idle remains twelve seconds. Changes in
guard, load state, loss and verified commits retain early publication.
Run `python3 -B scripts/virtual_publication_soak.py --hours 72 --compound`
for synthetic overlapping pause reasons. The count includes reason changes
during the same outage. No PPPoE, firewall or configuration changes occur.
The replay uses a temporary state directory and simulated metrics sinks.

Pipe two complete chronological watch JSON documents to
`python3 -B scripts/native_trial_report.py --compare-watches`. Adapter
costs are microseconds per sample and only shared fields receive deltas.
Savings require similar reported mean traffic. Match load patterns and
fallback exposure separately before attributing CPU changes to a release.

### 1.20.0-rc10 live metrics trial

A collector reset can inhibit increases even when the last 360 probe attempts
show no loss. The isolated publisher now copies the collector's boolean into
both representations of the guard. The reader still rejects conflicting
records, stale sessions and invalid process identities. A blocked guard alone
should leave live limits visible. This change does not authorize any increase.

Compare matched intervals after startup. CPU now uses the same self and reaped
child resource snapshots as block accounting. After 30 stable full observations
the live file cadence changes from six to eight seconds. Changes in guard state,
loss of a reply, rate commits and exits from stable full mode wake publication.
The controller still processes every sample. Compare simulated JSON bytes
separately from filesystem and device writes.

### 1.20.0-rc9 route and echo trial

Keep the installed reporter and checkout unchanged throughout an existing watch.
Run `python3 -B scripts/virtual_publication_soak.py --hours 72 --stress` offline to
exercise six WAN pauses and six reload pauses per simulated hour. The replay
drives publication and archive handling with synthetic samples and memory sinks.
It does not reload IPFW, invoke the WAN or measure physical disk writes.
Settled heartbeat spacing is now ten seconds. Other states retain five seconds
and the existing supervisor timeout still applies.

Check fresh routes on every requested boundary. Only immutable destination
inputs are reused. The nonblocking reader waits on an empty queue within the
original deadline. Echo readiness expires on send or retirement. Reply checks
still require the current challenge, address, identifier, sequence and checksum.

For matched workloads compare fallback counts, sample cadence and CPU before
interpreting the selected adapter sections. Their percentages use observed
broker and reaped child CPU as denominator. Sections exclude command children
and waits. Complete watches of at least 24 hours also show hourly RSS median
changes after the first hour. Growth alone does not establish a leak.
Verify on FreeBSD with the stopped route and combined shadows before live trials.

### 1.20.0-rc8 IPFW and archive trial

Leave the running RC12 watch and checkout alone until it completes. In the next stopped maintenance window run
`python3 -B scripts/native_rule_shadow.py --samples 5`
and repeat the combined shadow and acceptance checks described below. Renew fast opt-in after installation. Compare process RSS separately from virtual size. The private rule reader mapping reserves 4 MiB of address space and touches pages on demand. A failed system call can touch the whole mapping during cleanup.
Every observation checks native rules. A complete matching Dummynet reference can cover up to 19 intermediate reads after warm-up, always within ten seconds. Rule-only mode keeps nine. Control and write verification remain separate.

Continuous service checkpoints the long archive every 30 observed minutes and on verified clean stop. A crash may leave up to 29 pending minute records out of the long archive between successful checkpoints. The separate recent history still receives every minute. Archive tiers, retention and journal sync are unchanged. Simulated batch counts exclude extra file replacements when crossing UTC midnight.

Watch reports add median and nearest-rank p95 RSS, peak above starting RSS and combined output blocks per hour. Blocks are OS accounting units. Savings percentages use positive values for reductions and require similar measured mean traffic and a nonzero reference cost. Always inspect the review flags and traffic bursts before attributing a change to the release.

### 1.20.0-rc7 Dummynet workspace and load comparison

Keep existing watches on their original checkout. Repeat the RC6 stopped checks below before installing RC7. Re-enable fast mode only after verification. The new ABI keeps 1 MiB per active batch reader thread until release. Expect a possible one-time RSS step. No descriptor or kernel observation is cached. A reader must supply a private zero-initialized buffer of the exact size. Successful reads clear the returned regions and failed queries clear the full workspace.

After 30 consecutive stable full native samples the GUI publication interval becomes six seconds and heartbeat spacing becomes eight seconds. Leaving steady mode wakes metrics immediately. This does not change sampling, the supervisor timeout, journal sync or archive cadence. Live interval endpoints may wait for a fresh full sample, with session checks and the original three-second final age limit.

Run `python3 -B scripts/virtual_publication_soak.py --hours 72` offline to measure simulated JSON bytes for the two disposable files. Counts exclude history, logs and filesystem overhead. Synthetic process and probe data differ from a router.
Watch comparisons report sample-weighted mean traffic in both directions. A difference exceeding both 1 Mbit/s and 15% of the larger mean triggers review. Missing traffic yields unknown. Similar means do not establish equal bursts or VM contention. Adapter CPU is timed thread work per controller sample. Native load share uses native rounds as its denominator.

### 1.20.0-rc6 Dummynet trial

Leave an existing watch running against its original checkout. In a later stopped maintenance window run
`python3 -B scripts/native_combined_shadow.py --samples 5 --burst 5`
and the stopped candidate suite before a trial. Check selected queue parity and no unexpected rounding. Fast mode requires renewed opt-in after native source changes.
The batch uses one socket for two inventory dumps and two FQ-CoDel queries. These are sequential, not an atomic kernel snapshot. CLI parity, drift checks and separate write verification remain mandatory. A failed query invalidates the batch.
Advanced charts report counts per measured minute. Rule and fast shaper series overlap. Mixed legacy windows omit the new series.
Compare equal complete watches with `cat before.json after.json | python3 -B scripts/native_trial_report.py --compare-watches`.
Review cost increases above 15% (CPU also above 0.5 percentage points), or a cadence drop above 10%. Match traffic and VM load before drawing conclusions. File payload excludes filesystem amplification.
The daily archive still checkpoints every 15 observed minutes in continuous mode. Empty latency windows are absent, populated values including zero are preserved.

### 1.20.0-rc5 steady load trial

Keep the existing trial checkout unchanged until the running watch has finished.
Use python3 -B scripts/virtual_publication_soak.py --hours 72 for a synthetic
publisher replay. Each virtual hour has a WAN pause of 30 seconds and a reload
pause of 60 seconds. Selection, event and history sinks and replaceable writes
are simulated. The test exercises pause markers in a temporary directory.
It cannot validate the real firewall, actual recovery, device writes or uptime.

Continuous mode coalesces disposable metrics to four seconds after eight stable
full observations with native state active, all replies, baseline, quality and
low delay. Leaving the steady state wakes publication. Heartbeat timing, history,
write decisions and transaction durability are unchanged. During rule windows
each kernel result must still exactly match the last validated rule inventory.
Template reuse never skips native decoding. CLI parity count and time bounds
remain unchanged. Strict launch and write checks retain fresh account reads.

Select Last 24 hours and open advanced graphs for total measured broker bytes
and coverage in returned archive buckets. Bucket edges can straddle the day
boundary. A queued or incomplete bucket can leave gaps. No extrapolation,
physical SSD attribution or supervisor or log bytes are included.
The watch flags recent sustained RSS growth when four hourly groups of four
quarter-hour samples show median increases of at least 512 KiB per step and
4096 KiB overall. Missed observations disable this check. Command rates identify
frequent invocations, not their CPU shares. Confirm growth and CPU on target.

### 1.20.0-rc4 I/O and observation trial

Leave the existing soak checkout untouched until its report has completed.
Run python3 -B scripts/virtual_xml_cost.py on the candidate for a synthetic
paired CPU benchmark. It uses a temporary fixture and checks same-size inode
replacement. Real observations still read the entire XML at entry. The second
locked check can reuse bytes only after a match against the validated document
and an unchanged complete file stamp. Changed XML, launch and writes retain
full rechecks. Sparse load counter references can move from four to six reads
or seconds after three load rounds with a recent route reference. Independent
endpoint deadlines and parity on recovery remain in force.

Idle GUI publication targets 12 seconds and quiet low demand targets 8 seconds.
Changes in health, fallback, recovery or committed rates still wake publication.
No change to the control period or heartbeat. Open advanced history for block
input and output per measured minute and fallback/recovery counts per bucket.
Missing observations are unknown. Gaps over 90 seconds and rebases reset deltas.

The six getrusage counters use the broker, its reaped children and supervisor
separately. Supervisor samples lag by a status refresh. Only the broker and
reaped children contribute to the history graph. These are OS block accounting
units, not bytes, physical requests, or host SSD wear. Compare on the same OS.
Cached or deferred writes may not be charged to the process. Logical JSON and
event byte accounting remains separate.

After both watches finish, concatenate the two JSON reports in baseline then
candidate order and pipe to python3 -B scripts/native_trial_report.py --compare-watches.
Compare only complete equal-duration sessions and inspect review_required.
Positive relative_percent means an increase. Missing fields and zero baselines
have no relative change. Compare traffic mix separately. Run stopped acceptance,
native comparison and a real OPNsense soak before considering deployment.

### 1.20.0-rc3 resource history

In Overview select Last 24 hours and open advanced graphs. The interval CPU
chart includes broker and reaped child time. Peak RSS is the broker lifetime
high-water mark. File throughput counts broker atomic JSON and recent history
payloads before the next observation. Selected route, shaper and echo thread
costs in diagnostics.resources exclude waits and children. Archive rates use
summed measured durations. Initial samples, rebases and gaps over 90 seconds
contribute no interval. A partial bucket represents measured time only.

Continuous isolated mode now queues 15 minute records per daily archive
update. Recent history remains immediate. Orderly shutdown attempts a flush.
An abrupt exit can lose up to 14 queued records from the daily tier.
Recovery and transaction durability are unchanged.

The dashboard also reports process counters for supervisor atomic JSON and
UTF-8 JSON event lines emitted by each process. Supervisor totals lag by a
status refresh and can span multiple brokers. The watch reports deltas within
one broker session. These are logical bytes. They exclude rotation, other
writers, filesystem metadata and hypervisor or SSD write amplification.
The 72-hour watch includes cumulative 24/48/72 hour checkpoints when captured.
Check missed observations and final growth alerts separately. A waiting_metrics
report may show the validation stage of a second read. Even a successful second
read cannot override health.

Run the stopped candidate suite and native comparison on the target before
enabling fast mode. Exercise repeated idle-to-load changes, parity expiry,
route loss, reload and clean stop. Verify the journal and live limits after
each test. No production authorization is implied.

### 1.20.0-rc2 broker I/O trial

Keep the previous watch on its original checkout until complete. After
stopped acceptance, installation and renewed fast consent on the new
candidate, start a separate watch. Compare two complete same-duration
watch files offline from the RC2 checkout, for example

    cat /root/adaptivesqm-results/rc12-72h.json /root/adaptivesqm-results/rc2-72h.json | /usr/local/bin/python3 -B scripts/native_trial_report.py --compare-watches

Both pretty and compact JSON are accepted. Missing readings, short spans
and different durations refuse comparison. Review alerts remain visible.
Compare similar loads. The dashboard shows current broker lifetime, not
guaranteed uptime. Publication write_bytes covers completed broker writes
before the current metrics replace. Metrics and heartbeat count encoded
JSON. Recent counts appended JSONL including LF. Archive counts the entire
daily JSON replacement. Other_atomic includes remaining broker writes via
the same atomic helper. Replacements count even when content repeats.
Logs, supervisor and third-party writes, failed partial writes, filesystem
metadata, compression, host caching and SSD wear are outside the counters.
The watch takes endpoint deltas. Earlier versions supply no byte baseline.

Fast fused load counters keep a maximum of three intervening reads or
four seconds before rechecking at the next sample. Independent route
checks keep their own cadence. No transaction or recovery check is skipped.

### 1.20.0-rc1 efficiency trial

Use a fresh watch after the stopped candidate checks and fast opt-in.
The continuous isolated broker still processes each sample. Healthy idle
and light GUI updates target 10 and 6 seconds after three quiet samples.
Full observations return to the two-second cadence. Loss, change of limits,
native failure and recovery wake publication. Heartbeat spacing is 5 seconds
or 8 when quiet. The 30-second watchdog validates each new stamp and
discards replacements racing validation. Durable transactions are unchanged.

Fast telemetry can count a newer independent CLI path comparison once,
only within the same adapter, under 10 seconds old and below nine entries.
The bracket, fresh interface and three native paths remain mandatory.
The light_shared_sets counter is a subset of light_route_sets.

The watch_costs deltas span the first through last successful observation.
Historical fallbacks are separate. New fallbacks and sampled partial CLI
operation trigger review. Missing series are omitted. File replacements
exclude status, history, journals and filesystem overhead. Compare similar
traffic mixes and note missed observations before drawing conclusions.

### 1.19.0-rc12 burst trial

Follow the RC11 trial procedure below with renewed fast consent. Check the
bursts section of scripts/virtual_native_load.py for zero fallbacks and
active status. A tentative counter reference diverted into a strict poll
now triggers fresh reference sampling on the next pending WAN check.
Missing brackets still reject the sample. Compare fallback counts, CPU and
netstat calls under similar traffic mixes across independent sessions.

### 1.19.0-rc11 native retry trial

Use the single checkout, stopped acceptance and renewed fast consent described below.
Archive the previous report before switching. A running resource watch belongs to its
original broker. End that watch separately before upgrading and use a new output file.
Run scripts/virtual_native_load.py to inspect the four recovery simulations.

Only the continuous optional runtime adapter retries. Setup failures require stopped
review. Retries wait at least 30, 60, 120, 240, 480 and then 900 seconds, subject to
eligible sampling boundaries. Five minutes after recovery the delay resets on polling.
The state is in memory for the collector lifetime. No service restart or config write
is requested. A new measurement epoch creates new state.

A failed IPFW window drops the sample and uses strict snapshots until a fresh comparison
succeeds. An isolated echo transport failure retires sockets and uses CLI probes on later
rounds. Counter and WAN integrity failures retire the paired adapter together. Lost quorum
and overlapping faults can also require full fallback. The full retry checks the original
source and route, reference counters, interface index when known and probe quorum. The
trial interval is discarded and counters are primed again. Real drift still goes to normal
lifecycle handling. A recovered WAN does not certify future IPFW readings.

Use native_recovery in the brief report and isolated_native_light events. Zero delay
may mean waiting for a suitable observation. Historical fallback totals remain visible
and still flag soak review. Compare intervals only outside fallback and recovery.
The dashboard countdown is sampled. A successful simulation is not live WAN evidence.

### 1.19.0-rc10 long trial

Use one checkout. Collect RC6 baseline intervals before switching. After a clean stop,
check for pending saves, run stopped acceptance for the chosen commit, install only
on success and repeat fast opt-in. Confirm ready status and active native measurements.
Repeat matched interval comparisons under idle, light and sustained traffic.

Continuous mode spaces disposable GUI updates four seconds apart after three healthy
low-demand samples below 3 ms raw and filtered excess. Heartbeats then use six seconds.
Leaving this mode refreshes metrics immediately. This does not change recent history,
archive cadence or recovery durability. Timing counters measure replacements, not SSD writes.
The GUI percentages use observed shaper reads and boundary route sets respectively.
They exclude forced checks outside those paths. All three native routes are still queried.

Run from the matching installed checkout in a persistent console. Use 1 for a smoke
test, then 24, 48 or 72 hours. The command stays in the foreground and prints one
report at the end. Interrupting it loses the in-memory observations.

```sh
/usr/local/bin/python3 -B scripts/native_trial_report.py --watch-hours 24 --expect-commit `git rev-parse HEAD`
```

Every 15 minutes the watcher checks the same broker and supervisor, skipping transient
read failures after the first observation. Session changes invalidate the run.
Any missed point requires review. Growth of at least 8 MiB RSS or four descriptors
above the first value at all three final readings is flagged per process.
The 5% one-core CPU and 50 samples/minute thresholds use broker counter deltas.
The rotating controller is excluded. No extra probes or periodic report files are written.
A successful command can return state review. Check alerts and the regular trial report.
The 24/48/72 hour milestones there describe session age only.

### 1.19.0-rc9 shared route checks

Use the single checkout and stopped acceptance procedure below with the RC9 commit.
Repeat fast opt-in after installation. Keep the existing checkout on the installed version
while collecting the baseline. Compare compact idle, mixed and sustained reports separately.

Fast load entries can use a successful CLI route comparison from a recent boundary or
telemetry observation. Each entry still looks up all targets in the kernel. A ten-second
deadline, nine counted entries or a backwards clock force another comparison. Counter
reference scheduling remains independent. Healthy eligible boundaries keep the CLI
shaper entry and can use a fresh native exit within an established topology window.
Stale or absent windows use CLI. A mismatch retires the adapter and drops the sample.
The offline shaper replay counts eligible dispatches using a fixture, not actual savings.

Continuous mode spaces routine heartbeats six seconds apart after three healthy idle
samples and returns to three seconds on activity. Session selection, rebase, metrics
wakeup, history, supervisor timeout and recovery writes retain their existing rules.
Compare heartbeat replacements only when both reports supply them. The offline
increases_over_10_percent list flags higher CPU per sample, commands per sample and
publication rates for investigation. Null means the workloads did not qualify.
This heuristic does not establish a regression or approve deployment.

### 1.19.0-rc8 route and publication trial

Follow the RC7 stopped checks below with the RC8 commit and renew fast consent after installation.
Eligible compact full observations with stable rates and established WAN and route references
use fresh kernel lookups on both sides. Entry cross-checks use CLI again after nine entries,
at ten seconds since reference or on clock reversal. Forced observations, startup and write
validation retain their checks. Boundary savings already include transition exit savings.
The mixed replay in scripts/virtual_native_load.py compares against CLI boundaries.
It models command counts and cannot predict CPU on a particular router.

Continuous two-second publication mode spaces routine heartbeat replacements by three seconds.
Selection checks still run on every progress call. Rebase publishes immediately.
Heartbeat counts can lag until the next metrics publication. They measure file replacements,
not device writes. Recovery and history durability are unchanged. Route, shaper and echo CPU
measure broker thread time within instrumented calls, excluding child CPU and blocked time.

Capture one compact report per version using its matching checkout and installed commit.
Use comparable traffic and the same profile. Run the final line from RC8 with the older
report first. This offline comparison reads exactly two single-line JSON documents.

```sh
/usr/local/bin/python3 -B scripts/native_trial_report.py --interval-seconds 120 --compact --expect-commit `git rev-parse HEAD`
cat before.json after.json | /usr/local/bin/python3 -B scripts/native_trial_report.py --compare-intervals
```

Only active native intervals without fallback qualify.
Review flags suppress the CPU percentage for short or dissimilar intervals, different write
counts or low sample cadence. Absolute deltas remain descriptive. Repeat under idle, mixed
and sustained traffic before drawing conclusions.

### 1.19.0-rc7 native shaper trial

Keep the RC6 session on its own installed version until the trial is finished. Use the same single checkout, stopped acceptance and fresh fast opt-in described below. An RC6 marker cannot enable RC7. The combined comparison must also show zero bandwidth rounding. On unsupported platforms use the stopped policy selector with `--enable-load` or `--disable`.

Fast measurements compare native rules, topology, child queues, bandwidth in bits/s and FQ-CoDel parameters to the verified CLI snapshot. Each intermediate load round rereads the native data before reusing the matching CLI representation for binding and persistent checks. The first read, a requested rate change, nine intervening reads or a ten-second deadline require a fresh CLI triplet. Any disagreement discards the sample and retires the adapter. The mixed telemetry-to-full interval still gets two strict shaper snapshots and a CLI entry route. A verified fast adapter may check all three exit routes and WAN identity natively before discarding the interval. Forced observations, writes and recovery retain strict checks.

For a matched report inspect `native_light.shaper_fast_reads`, `transition_exits`, `fallbacks` and `load_costs`. A fast intermediate read avoids three CLI invocations relative to full CLI and two relative to RC6. A native transition exit avoids three route commands. These counts do not estimate CPU. Compare equivalent workloads and check readiness across worker rotation and firewall reload before evaluating a long run.

### 1.19.0-rc6 verified load trial

Use one checkout in `~/AdaptiveSQM`. Leave a running soak alone. Only fetch during it. Once stopped and all receipts are resolved, select the reviewed commit and run the stopped candidate suite before installing. Use an independent console for service changes. After install-only, while still stopped, run

```sh
python3 -B scripts/native_light_policy.py --enable-fast
```

This opt-in checks the installed bundle against the checkout and runs 25 combined native observations in five CLI brackets under the same stopped lease. Only a single selected in/out shaping pair qualifies. Failure of the comparison leaves the policy unchanged. For details run `python3 -B scripts/native_combined_shadow.py --samples 5 --burst 5` while stopped. Use `--enable-load` for the previous CLI rule and netstat behavior or `--disable` for CLI-only operation via the policy script. A new version needs new consent.

The first eligible loaded sample compares native rules to a fresh CLI listing. Recheck after nine intervening reads or ten seconds at the next eligible read. Between checks require exact native queue actions, directions, interface, comments, enabled sets and exclusive references. Only the two validated CLI lines are reused. Queue and scheduler observations, transaction evidence and recovery remain on the original path. A rejected rule sample retires the adapter and primes through the original checks. Native counters still check the link and monotonicity on every round. Load reference rounds retain both native guards around netstat at entry and at most four load rounds or four seconds apart while sampling. The CLI cross-check of all three paths can force an extra reference.

Use `python3 -B scripts/native_trial_report.py --brief` with the matching checkout. Load costs are cumulative wall times including waits, not CPU attribution. The soak summary is advisory. It requires a fresh ready session, at least 24 hours, ten contiguous recent history points, 50 samples/minute and at most 5% of one core averaged over both session and recent history. These are trial budgets, not proof of continuous WAN availability. Verify load coverage separately via rule_reads, rule_checks and load_rounds.

Recent history stays at one minute. Continuous daily archive batches now hold up to eight records. A crash can lose up to seven queued archive records between flushes. Orderly closure flushes the batch. Calm GUI publication targets eight seconds. Heartbeat and recovery durability are unchanged.

### 1.19.0-rc5 single checkout and fused WAN reads

Keep one clean checkout in `~/AdaptiveSQM`. Fetch a candidate there, verify the expected commit and switch with `git switch --detach` only when finished using the old checkout for reports. No extra worktree is needed. A fetch alone does not install code. Use the matching report version for each running service.

Run `python3 -B scripts/virtual_native_load.py` offline. In load mode, fused_reads counts successful lower guards that also supplied the local IPv4, mask and peer or broadcast from the same getifaddrs list. A fresh route check precedes netstat and the upper guard. The post-probe address is always read again. Use the RC4 stopped checks below and renew the explicit load policy after installing matching sources.

For a clean stopped FreeBSD lab only, use
`python3 -B scripts/native_combined_shadow.py --samples 5 --burst 5`.
Each pair of CLI snapshots brackets five independent native observations. The complete series must agree on static identity and have monotonic counters. Native CPU is process time per observation in milliseconds, excluding lease checks and compilation. CLI timing includes child waits. Rule shadow reports full_cli_snapshot for the entire CLI snapshot. IPFW remains comparison-only pending target parity. No native rule result authorizes a write.

After three calm samples the continuous isolated GUI metrics target is now six seconds. Wake conditions, history, heartbeat and durable receipts are unchanged. This reduces file replacements, not necessarily physical device writes.

### 1.19.0-rc4 WAN and queue verification

Keep existing trials running. Offline replay uses `python3 -B scripts/virtual_native_load.py`.
At the next clean stopped lab window, run from the candidate checkout as root on FreeBSD.

```sh
python3 -B scripts/native_rule_shadow.py --samples 5
python3 -B scripts/native_combined_shadow.py --samples 5
python3 -B scripts/native_counter_shadow.py --wan-load --samples 20
```

Check selected_queue_semantics in the first result and require all three comparisons to succeed before testing load mode. IPFW decoding checks selected direction, interface and comment together with queue ownership. Unsupported rules must fail comparison. Live IPFW verification stays on CLI.

After installing matching assets, explicitly renew the load policy with `--enable-load` while stopped. Old source pins do not enable new code. The adapter checks one IPv4 address, interface index, mask, peer and broadcast via getifaddrs between CLI references. Drift or unsupported observations retire the adapter. Overview counts only adapter address references. Other full checks can still invoke ifconfig. Compare CPU over similar traffic windows.

### 1.19.0-rc3 telemetry route checks

Only the explicit load policy changes. At each light parity boundary the
broker still reads ifconfig and verifies the entire route fingerprint.
It issues three native GET requests and compares the interface index
with the counter observation. On entry, after two native-only checks or
at the first boundary at least 30 seconds after the last CLI comparison,
it also checks all three paths through route. A CLI-only discrepancy can
therefore take longer to surface. Any detected mismatch retires the adapter
and the rejected observation cannot reach the controller. Full CLI
observations, busy checks and write guards retain their own schedules.
Light-only policy continues using CLI route validation at every checkpoint.

Use scripts/virtual_native_load.py to compare the same mixed traffic with
every checkpoint cross-checked and with spaced references. In Overview and
the matching brief report, light_route_sets includes light_cli_sets. A set
covers three destinations. The interval field light_route_commands_avoided
is relative to checking every light set through CLI. It does not estimate
CPU savings. The load route_sets field excludes all light sets.
For the next maintenance trial, check that native state stays active,
light counts advance at idle, and load counts advance during sustained traffic.

### 1.19.0-rc2 idle publication

Continuous isolated service uses a five-second target between replaceable
GUI snapshots after three consecutive idle-only observations with all
three replies, good probe quality, a ready baseline and both raw and
filtered excess RTT below 3 ms. Scheduling follows sample boundaries.
The normal two-second interval resumes immediately on leaving this state.
History deadlines, verified writes, gain confirmation, native state and
advice changes can force earlier publication. Sampling, heartbeat, journal
and control cadence are unchanged. The reported minimum interval is the
base setting. Grouped samples count observations without a separate GUI
replacement. This does not measure physical disk writes or missing probes.

An interval report may wait up to seven half-second sleeps per endpoint
for a fresh idle sample. Each retry checks the installed session. A stale
or changed endpoint still fails. Use reported elapsed time for comparison.

### 1.19.0-rc1 development trial

Leave any running soak alone. Use the RC9 maintenance procedure below with
the 1.19 checkout, matching commit and installed version. Check policy again
after upgrading. The optimization requires explicit load mode.
Run python3 -B scripts/virtual_native_load.py offline first. The mixed case
compares identical virtual traffic with and without native transition probes.
CLI ping counts assume three processes per reference round. Strict route
counts are collector calls, not individual destination queries.

A transition is a full check after native telemetry. Its mixed counter
delta and RTT never enter calibration, controller or gain history. Where
the transport is already open and parity is current, use native echo for
quorum only. On transport error retire the adapter and re-prime. On loss
of quorum retain the full state checks and enter normal quorum recovery.
Ordinary native rounds exclude transition_rounds. Echo packet totals include
both, even partial sends. No additional periodic file writes are needed.

For comparisons use the matching brief report after at least 16 contiguous
minute records in each trial. Compare similar traffic, writes and sample
cadence. Recent CPU milliseconds per sample include reaped child processes.
Command share counts invocations and does not attribute CPU time. Stored
learned rates can survive a configuration change while advice is unavailable.
A scope mismatch alone never authorizes reuse of older rates.

### RC10 route batches and echo accounting

Use the RC9 trial procedure below with a matching RC10 checkout and installed helper.
A complete native load round opens two route sockets instead of six. Each
boundary checks three destinations individually. No result or socket carries
over to the next boundary. The independent CLI checks remain enabled.
Compare equal idle and busy intervals with the same traffic and profile.
Check route sets, fallback state, CPU and samples per minute together.
Overview counts successful native sends and validated replies, including
partial rounds. A gap can include discarded or late replies. It does not
measure WAN uptime. Nominal IPv4 estimates include native sends from RC10
onward and CLI invocations at 84 bytes each. Older samples lack native send counts.

### RC9 sustained load trial

Default is CLI. The RC8 --enable choice still selects only light telemetry.
The separate --enable-load choice includes light telemetry and allows native
measurement on settled busy intervals after CLI calibration. Re-select it
after a version or UUID binding change. Both C assets are pinned by digest.
There is no automatic conversion from a previous light policy.

During a running trial use only the offline replay from the new checkout.

    /usr/local/bin/python3 -B scripts/virtual_native_load.py

In a maintenance window use an independent console. An explicit Stop can
save and apply configured bandwidth. Review any pending handoff before
testing. Do not remove locks or journals. With the service stopped and the
candidate checkout pinned, run these checks individually.

    /usr/local/bin/python3 -B scripts/native_route_shadow.py --samples 5
    /usr/local/bin/python3 -B scripts/native_counter_shadow.py --wan-load --samples 20
    /usr/local/bin/python3 -B scripts/native_trusted_measurements.py --compare-native-pair
    /usr/local/bin/python3 -B scripts/native_rc5_acceptance.py --fixture-user nobody --stopped-service --candidate-suite --expect-source-commit `git rev-parse HEAD` --compact

The route check compares all three target paths with CLI before and after.
The WAN trial uses the combined library, emits real echo requests to the
three configured targets and takes no controller actions. Run it at idle
and again during a representative transfer. It does not generate bulk
traffic. Expect ok true, load_rounds 20, route_sets 40, checks 20 and no
fallback. Investigate losses and any mismatch before selecting load mode.
The pair comparison is a separate profile. No stopped test proves a live
CPU reduction. Only after passing the checks and installing this exact
candidate while stopped, use the matching checkout.

    /usr/local/bin/python3 -B scripts/native_light_policy.py --enable-load
    service adaptive_sqm onestart

Watch Overview and the matching brief and interval reports described
above. Native rounds include light and busy echo quorums. load_rounds counts
completed busy brackets. route_sets counts verified three-target lookups,
so a rejected post-echo check can leave an odd total. Compare equal time
windows at similar traffic, including CLI ping and route invocations, CPU
per core, probe loss and throughput. Avoid assuming that a zero load count
at idle indicates a problem.

Each busy bracket checks fresh interface addresses and native IPv4 RTM_GET
paths before and after measurement. Each lookup has a 75 ms poll budget.
CLI route parity is checked on entry and every 10 load rounds or 10 seconds
at the next load round. Each netstat endpoint is bracketed by native WAN
reads. The live shaper and source are still checked. Native echo can affect
ordinary rate decisions. Initial calibration, periodic full checks, pending
gain verification, resume and independent write checks keep their CLI paths.
The adapter never writes routes. Ambiguous addresses, unsupported gateways,
index changes, lookup failures or lost quorum retire the optional adapter.
A rejected busy sample has no controller dispatch. Strict CLI re-priming
must pass before continuing. Real WAN or ownership changes can still pause
or stop the service. To revert after a clean stopped review use
scripts/native_light_policy.py --disable before starting again.

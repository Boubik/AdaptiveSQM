# AdaptiveSQM for OPNsense

**v1.0.0-rc4 — release candidate (experimental active mode).** A dependency-free Python controller for an existing IPFW/dummynet FQ-CoDel WAN shaper. It adjusts bandwidth from measured aggregate traffic and corroborated ICMP excess RTT, aiming for high throughput without persistent bufferbloat. It is not an official OPNsense plugin and does not edit `config.xml`.

## Safety and scope

- Requires FreeBSD/OPNsense, Python 3.11+, IPv4, a single WAN, two dedicated FQ-CoDel schedulers, and local/independent console access for active tests.
- v0.5 was exercised on OPNsense with PPPoE. v0.6 adds unverified FreeBSD runtime paths (route inspection, service, watchdog, journal and persistence). Offline tests do not prove appliance compatibility.
- Fresh installations default to active service with autostart. Use `sh install.sh --dry-run` to install and run observe-only mode. Upgrades preserve the configured mode and running/stopped state. Review the shaper and ensure independent console access before installation. Active trials restore the starting rates on exit when the same rules, route and rates can be verified. A killed worker can be recovered by the supervisor; a simultaneous supervisor/worker failure, reboot, external configuration race, or changed route can require manual recovery. Never depend on this as your only remote-access safeguard.
- Not designed for multi-WAN, IPv6, shared pipes, nonzero delay/burst, VLAN-specific matching rules, or unrelated traffic using the managed queues. Rule matching is deliberately strict. If your output differs, stop and inspect rather than weakening checks.
- ICMP sampling targets are Cloudflare, Google and Quad9 (1.1.1.1, 8.8.8.8, 9.9.9.9). Each is probed about once per second; no periodic bandwidth-consuming speedtests. Use only where such probing is permitted. RTT is round-trip and not a one-way congestion measurement. One-second sampling misses some microbursts. WAN RX/TX is not client goodput and cannot prove the physical line rate or distinguish all congestion sources.

## Prepare the OPNsense shaper

In **Firewall → Shaper**, create one download and one upload pipe with a positive bandwidth, no mask, no added delay/burst, and scheduler **FlowQueue-CoDel**. Suggested FQ-CoDel defaults: target 5 ms, interval 100 ms, ECN enabled, quantum suitable for your WAN MTU (1492 for the tested PPPoE configuration). The separate CoDel option is not required for the FQ-CoDel scheduler.

Create one queue per pipe, no mask, e.g. weight 100, and set the queue descriptions **`SQM_DOWN_QUEUE`** and **`SQM_UP_QUEUE`**. Create two enabled IPv4 rules matching all traffic on the WAN interface, download `in`, upload `out`, targeting their respective queues. The active rule comment must end with the queue name. Check the actual `ipfw list`, `ipfw queue show`, `ipfw sched show` outputs. The controller resolves the active scheduler IDs, not hardcoded IDs, and refuses shared/unexpected schedulers. Start with bandwidth known to be safe for your link, below the observed bottleneck when possible. Automatic floors default to 20% of each verified starting shaper rate, rounded to Kbit/s (minimum 1 Kbit/s). Fixed floors are optional. These are policy bounds, not measurements of guaranteed physical capacity; choose a lower fixed floor if the WAN can fall below the automatic floor. Configure safe static fallback rates in the GUI; an appliance reload can restore them.

See [OPNsense traffic shaping](https://docs.opnsense.org/manual/shaping.html) and [shaper how-to](https://docs.opnsense.org/manual/how-tos/shaper.html).

## Install and test

Download a versioned `.tar.gz` or `.zip` from [GitHub Releases](https://github.com/Boubik/AdaptiveSQM/releases) for a reproducible installation; both contain the full source, installer, service files, tests and license. A standalone `install.sh` is not sufficient. GitHub also provides automatic source archives.

Download `SHA256SUMS` from the same release and compare the appropriate digest with `sha256 AdaptiveSQM-<version>.tar.gz` (FreeBSD) or `sha256sum -c SHA256SUMS` on Linux with both archives available. Extract the verified archive, review the code and README, and transfer the extracted directory to the firewall using SSH/SCP. As root, from the source directory:

```sh
sh install.sh --dry-run
/usr/local/bin/python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --version
```

The installer backs up existing project scripts and service configuration. It stops an existing managed service cleanly before updating, enables autostart via `/etc/rc.conf.d/adaptive_sqm`, and launches the supervisor in active mode on a fresh normal install (observe with `--dry-run`). It does not directly alter the shaper. Stop any foreground trial before installing. Use plain `sh install.sh` for a fresh active installation only with an independently accessible console; use `sh install.sh --install-only` to copy files without changing boot settings or starting a service (stop the service first). A normal upgrade preserves the configured mode, autostart, interface, rate bounds and prior running/stopped state. The installer prints installed and source versions, skips equal versions (unless `--force`), refuses downgrades, and records version, previous version, commit and time in `installed.json` in the installed script directory. Use `sh install.sh --check` to compare the installed version and current checkout without changing anything. Explicit `--dry-run` (legacy `--observe`) or `--active` changes mode even on the same version. Installer `--dry-run` still installs files, but the service never writes bandwidth; `--check` makes no changes. Foreground Python defaults to read-only, and accepts `--dry-run` explicitly. A blocked recovery journal must be resolved first. The installed files are under `/usr/local/opnsense/scripts/adaptive_sqm`, `/usr/local/etc/rc.d` and `/usr/local/etc/newsyslog.conf.d`. An unresolved recovery journal blocks installation.

### Download directly on OPNsense

Use FreeBSD's built-in `fetch` (no Git or wget installation required). Python 3.11+ and the prepared shaper described above are still required. Run these commands as root in a POSIX shell: enter `sh` first if using the default csh/tcsh shell.

Choose a version explicitly (currently the first public prerelease):

```sh
version=1.0.0-rc4
```

Or, once a stable release is available, discover the latest stable version automatically:

```sh
set -eu
work=$(mktemp -d /tmp/adaptive-sqm.XXXXXXXX)
fetch -o "$work/release.json" https://api.github.com/repos/Boubik/AdaptiveSQM/releases/latest
version=$(/usr/local/bin/python3 -c 'import json,re,sys; r=json.load(open(sys.argv[1])); t=r["tag_name"]; assert not r["draft"] and not r["prerelease"] and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+",t); print(t[1:])' "$work/release.json")
```

GitHub's latest-release endpoint excludes prereleases; it may return HTTP 404 until the first stable release. Do not silently fall back to a release candidate.

After choosing the version, download, verify and extract the full release archive:

```sh
set -eu
work=$(mktemp -d /tmp/adaptive-sqm.XXXXXXXX)
cd "$work"
archive="AdaptiveSQM-$version.tar.gz"
base="https://github.com/Boubik/AdaptiveSQM/releases/download/v$version"
fetch -o "$archive" "$base/$archive"
fetch -o SHA256SUMS "$base/SHA256SUMS"
expected=$(awk -v name="$archive" '$2 == name {print $1}' SHA256SUMS)
[ -n "$expected" ] && [ "$(sha256 -q "$archive")" = "$expected" ] || { echo 'SHA256 mismatch' >&2; exit 1; }
tar -xzf "$archive"
cd "AdaptiveSQM-$version"
sh install.sh --check
```

Review the extracted files before installing. With an independently accessible console, run:

```sh
sh install.sh
service adaptive_sqm status
service adaptive_sqm doctor
```

For a first observe-only installation use `sh install.sh --dry-run` instead. Normal upgrades preserve the previous mode. Use the same procedure to update an existing installation; there is no need to clone the repository. Do not run the installer from an unverified download.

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

RC4 still stops on unexpected same-route shaper changes. Do not infer ownership from a rule name alone. Before applying a planned shaper change, stop AdaptiveSQM, verify the worker stopped and any recovery journal is resolved, apply the GUI shaper configuration, run doctor, then start the service. Automatic trusted reload integration remains future work; do not bypass an ownership failure.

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

For foreground runs use `--profile balanced`; the existing `--increase-rtt`, `--decrease-rtt`, `--severe-rtt` flags override individual preset thresholds. Invalid or unordered thresholds are rejected. Profile changes do not alter FQ-CoDel settings, rate bounds, or the control algorithm. Restart restores the previous session fallback when safely possible; the new worker recalibrates and starts from the live shaper. See [ROADMAP.md](ROADMAP.md) for planned improvements and release gates.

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

A separate supervisor monitors worker heartbeats (30-second timeout), requests termination, then kills a nonresponsive worker after another 20 seconds. On worker exit it attempts journal-based recovery if a journal remains. For a classified WAN interruption (route loss/change, counter reset or five consecutive missing probe quorums), the worker suspends writes and the supervisor retries with 5–60 second backoff. Each readiness attempt checks the shaper, counters, route and two consecutive probe quorums on a stable route. A fresh worker recalibrates. A suspended journal retains the initial fallback on the same verified route and allowed rates; on a changed route it archives the old journal and starts with the newly observed rates without replaying old rates. An unexpected same-route shaper change, uncertain write or watchdog fault still stops active operation and may require manual recovery. A stopped service while offline may retain a suspended journal; resolve it before upgrading. A running supervisor PID alone does not establish worker readiness. `service adaptive_sqm status` reports installed version, configured mode, autostart and last runtime status (`/var/db/adaptive_sqm/status.json`). The service scripts and `newsyslog` integration are supplied for testing, not yet verified on a running appliance. Check that your OPNsense `newsyslog.conf` includes `/usr/local/etc/newsyslog.conf.d/*.conf`. Rotation is size-based (2 MiB at newsyslog checks, three compressed archives); it is not a strict disk usage cap. Routine service samples are logged every 10 seconds by default (`adaptive_sqm_log_interval=1` for diagnostic per-second logs); decisions, events and samples exceeding the delay threshold remain immediate. Sampling and control remain once per second. Foreground trial logs are not covered by this rotation rule.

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

Recovery only writes if the recorded route, scheduler identity and expected rates still match. The journal records allowed before/after states before every write, including recovery writes. If recovery refuses, do **not** delete the journal blindly. Use the GUI or independent console to restore the known safe shaper configuration, inspect and archive the journal manually, then restart the service in observe mode. No exclusive lock can prevent an unrelated OPNsense GUI/IPFW process from racing an update; avoid manual changes while active. Do not assume the watchdog can undo every system-level failure.

## Algorithm

| Policy | Download | Upload |
| --- | ---: | ---: |
| Minimum (auto) | 20% of starting rate | 20% of starting rate |
| User maximum | optional | optional |
| Increase target / tolerance | +20 / +30 ms | +20 / +30 ms |
| Severe threshold | +60 ms | +50 ms |
| Increase evidence | 4/5 loaded samples at 90% | 4/5 at 85% |
| Increase step ceiling | 5 Mbps | 0.5 Mbps |
| Normal/severe decrease | 3% / 10% | 5% / 15% |

- Per-target baseline (20th percentile during low demand) and cross-target consensus. A three-sample median rejects single spikes; repeated severe spikes and sustained or chronic elevated RTT with matching WAN activity can trigger reductions. 10/30/120-second diagnostic windows survive our own rate changes; control history resets at writes so stale events cannot immediately repeat a cut. Longer-window control checks recent evidence before acting. A 15-minute loaded-traffic P90 is advisory, not a hard capacity cap.
- Increase probes verify a small real observed gain under continuing load; rollback if unconfirmed or congestion occurs. Failed-capacity retry intervals grow 5→10→20→30 minutes, separately per direction; successful probes reset backoff. No routine cut merely because traffic goes idle. Confirmed rates remain while running, but clean shutdown restores the initial safe rates. Reduction feedback looks for improved delay under comparable demand and pauses repeated ineffective cuts.
- Persistent state under `/var/db/adaptive_sqm` is mode 0700. `state.json` records baseline samples, last observed stable-state limits, capacity estimate and retry timestamps once per minute and immediately after confirmed gain or delay improvement. Reuse requires matching route/scheduler identity, age ≤24 h, and five fresh idle samples per host agreeing within 5 ms. Cached retry timers only apply when live bandwidth matches. Cached bandwidth is **never automatically written**; after restart the current live shaper remains the starting point. Cache is observational, not proof of capacity. Route fingerprints are hashes; logs and state may still expose network configuration; do not publish raw logs.

## Release process

Maintainers update the controller version, matching changelog section and `RELEASE_VERSION` in the same release change. A push to main changing the marker triggers the [Publish release workflow](.github/workflows/release.yml). It requires all three Python test jobs to pass, builds ZIP and tar.gz from the committed tree, checks both archives, runs tests on extracted sources, calculates SHA-256 digests and creates a versioned GitHub Release. Release candidates are published as prereleases. Existing releases and tags are never overwritten by the workflow. A failed publish can be retried from Actions using the same commit/version. Ordinary development commits do not publish releases.

Build the same package locally on a Linux build machine with Git, Python, tar, unzip and sha256sum using `sh scripts/package_release.sh /absolute/output/directory`. No live firewall changes are performed by the packaging process. Stable releases remain subject to the safety gates in ROADMAP.md.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile adaptive_sqm.py supervise.py
sh -n install.sh && sh -n contrib/freebsd/adaptive_sqm
```

Tests use synthetic traffic and mocked system commands; they never invoke live IPFW or networking. CI runs offline on Linux with Python 3.11–3.13. FreeBSD integration, prolonged real-life reduction tests and OPNsense GUI/configd packaging remain open work. Contributions should include reproducible sanitized fixtures and tests. See [SECURITY.md](SECURITY.md).

License: [MIT](LICENSE).

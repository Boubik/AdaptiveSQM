# Setup and installation

[Back to README](../README.md)

## Safety and scope

- Requires FreeBSD/OPNsense, Python 3.11+, IPv4, a single WAN, two dedicated FQ-CoDel schedulers, and local/independent console access for active tests.
- Native PPPoE service, upgrade, WAN discovery, diagnostics and a real upload reduction have been observed. Reboot, WAN reconnect, watchdog fault recovery, log rotation and long-duration loaded testing remain unverified. See [ROADMAP.md](../ROADMAP.md). Offline tests do not certify appliance safety.
- Fresh verified installations default to observe-only service with autostart (1.15.0+). Explicit `sh install.sh --active` enables rate changes; use independent console access. Upgrades preserve the configured mode and running/stopped state. Review the shaper and ensure independent console access before installation. Active trials restore the starting rates on exit when the same rules, route and rates can be verified. A killed worker can be recovered by the supervisor; a simultaneous supervisor/worker failure, reboot, external configuration race, or changed route can require manual recovery. Never depend on this as your only remote-access safeguard.
- Not designed for multi-WAN, IPv6, shared pipes, nonzero delay/burst, VLAN-specific matching rules, or unrelated traffic using the managed queues. Rule matching is deliberately strict. If your output differs, stop and inspect rather than weakening checks.
- ICMP sampling targets are Cloudflare, Google and Quad9 (1.1.1.1, 8.8.8.8, 9.9.9.9). Each is probed about once per second; no periodic bandwidth-consuming speedtests. Use only where such probing is permitted. RTT is round-trip and not a one-way congestion measurement. One-second sampling misses some microbursts. WAN RX/TX is not client goodput and cannot prove the physical line rate or distinguish all congestion sources.

## Prepare the OPNsense shaper

In **Firewall → Shaper**, create one download and one upload pipe with a positive bandwidth, no mask, no added delay/burst, and scheduler **FlowQueue-CoDel**. Suggested FQ-CoDel defaults: target 5 ms, interval 100 ms, ECN enabled, quantum suitable for your WAN MTU (1492 for the tested PPPoE configuration). The separate CoDel option is not required for the FQ-CoDel scheduler.

Create one queue per pipe, no mask, e.g. weight 100, and set the queue descriptions **`SQM_DOWN_QUEUE`** and **`SQM_UP_QUEUE`**. Create two enabled IPv4 rules matching all traffic on the WAN interface, download `in`, upload `out`, targeting their respective queues. The active rule comment must end with the queue name. Check the actual `ipfw list`, `ipfw queue show`, `ipfw sched show` outputs. The controller resolves the active scheduler IDs, not hardcoded IDs, and refuses shared/unexpected schedulers. Start with bandwidth known to be safe for your link, below the observed bottleneck when possible. Automatic floors default to 20% of each verified starting shaper rate, rounded to Kbit/s (minimum 1 Kbit/s). Fixed floors are optional. These are policy bounds, not measurements of guaranteed physical capacity; choose a lower fixed floor if the WAN can fall below the automatic floor. Configure safe static fallback rates in the GUI; an appliance reload can restore them.

See [OPNsense traffic shaping](https://docs.opnsense.org/manual/shaping.html) and [shaper how-to](https://docs.opnsense.org/manual/how-tos/shaper.html).

## Installation details

Use the quick-start commands in the [README](../README.md). They require a new private temporary directory, HTTPS downloads, and a matching SHA-256 checksum before extracting and installing. Commands are chained with `&&` so a failed step stops the sequence. On failure the temporary directory remains for inspection; remove it manually only after checking its contents. Never reuse an existing installation staging directory.

On systems without `sha256sum`, compare the tar archive's `sha256 -q AdaptiveSQM.tar.gz` output with its entry in `SHA256SUMS` before extracting. For reproducible installs, download both files from the same version-specific [release](https://github.com/Boubik/AdaptiveSQM/releases). If the latest release changes between downloads, verification fails; retry in a fresh directory.

Run as root with an independent console. Review the release and source before installation. Fresh verified installations enable observe-only mode and autostart; explicit `--active` is required for a fresh active install. Setup-required installations remain disabled. Updates preserve mode, settings and running/stopped state. Stop foreground trials first. An unresolved recovery journal blocks installation. Equal versions are skipped and downgrades refused.

| Option | Purpose |
| --- | --- |
| `--check` | Compare versions only |
| `--dry-run` | Install or switch to observe-only service |
| `--active` | Explicitly enable active service |
| `--install-only` | Copy files without changing boot settings or starting; stop service first |
| `--force` | Reinstall same version |

The installer performs read-only checks of fixed privileged destination paths before executing an installed controller or stopping the service. Symlinked/nonregular files, hardlinks, writable-by-others paths and non-root-owned ancestors are refused. This intentionally conservative policy may reject nonstandard filesystem layouts; investigate rather than bypass it. Backup names include the process ID and collision checks. Existing backups are not automatically pruned. A complete transactional installer rollback is still planned.

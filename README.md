# AdaptiveSQM for OPNsense

[![Release](https://img.shields.io/github/v/release/Boubik/AdaptiveSQM)](https://github.com/Boubik/AdaptiveSQM/releases/latest)
[![Tests](https://github.com/Boubik/AdaptiveSQM/actions/workflows/ci.yml/badge.svg)](https://github.com/Boubik/AdaptiveSQM/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Adaptive bandwidth control for OPNsense. AdaptiveSQM adjusts existing FQ-CoDel download and upload limits to maximize throughput while reducing bufferbloat.

- Automatic WAN detection and per-direction rate adjustment
- Automatic minimum bandwidth and four latency profiles
- Background service, autostart, watchdog and WAN recovery logic
- No external Python dependencies or periodic speedtests

## 2.0 Beta lab

[Beta 3 ↔ Beta 4 lab over SSH with backup and recovery (Czech)](docs/beta3-to-beta4-cs.md).
Use `./beta.sh plan4` to preview. Switching requires a stopped service.

[Beta 2 Editor ↔ Beta 3 lab over SSH (Czech)](docs/beta2-to-beta3-cs.md).
Use `./beta.sh plan3` for a read-only file preview. Only switch in a separate
maintenance window with a stopped service. The default `apply` still targets Beta 2.

[Beta 1 → Beta 2 over SSH with backup and web checks (Czech)](docs/beta1-to-beta2-cs.md)

Already migrated from RC40? Use [one Git checkout for updates, monitoring and rollback](docs/beta-checkout-cs.md). Run `./beta.sh help`.

Existing isolated RC40 installations have a separate
[SSH switch and rollback kit](rust/beta/migration/README.md).
Start with the read-only compatibility check. Keep an independent console
and a system snapshot for the stopped switch.

For the isolated FreeBSD 15.1 amd64 controller trial, read the
[Beta build and security report](docs/rust-beta.md) and
[Czech OPNsense test procedure](docs/rust-beta-cs.md). Use only the
separate verified Beta archive in a disposable lab. Its first check is
`sh rust/beta/smoke.sh`. The normal 1.x install commands below do not
select the Rust worker.

## Development candidate

See [RELEASE_VERSION](RELEASE_VERSION) and the [changelog](CHANGELOG.md) for
this checkout. The 1.22 series is undergoing stabilization. Pin the exact
reviewed commit for any controlled appliance test. The isolated bundle includes
native echo sources. Their presence alone does not establish which backend ran.

The [2.0 Rust controller project](docs/rust-alpha.md) starts with offline replay.
The 1.x service needs no Rust toolchain. See the [roadmap](ROADMAP.md) and
[current tasks](docs/TODO.md#current-work) for the separate acceptance criteria.

## Requirements

OPNsense/FreeBSD, Python 3.11+, single IPv4 WAN, and two dedicated FQ-CoDel pipes and queues for active operation.

Use the [manual shaper setup](docs/setup.md) or the [experimental first-run setup](docs/setup-wizard.md).

> Active mode is still experimental. Use independent console access. Native WAN reconnect, reboot, fault recovery and log rotation still need validation. This is not an official OPNsense plugin.

## Install or update

Run as root directly in the OPNsense shell. Review the [release](https://github.com/Boubik/AdaptiveSQM/releases/latest) and its source first.

```sh
cd /tmp && mkdir -m 700 adaptive-sqm-install && cd adaptive-sqm-install && \
fetch https://github.com/Boubik/AdaptiveSQM/releases/latest/download/AdaptiveSQM.tar.gz && \
fetch https://github.com/Boubik/AdaptiveSQM/releases/latest/download/SHA256SUMS && \
sha256sum -c SHA256SUMS --ignore-missing && \
tar -xzf AdaptiveSQM.tar.gz && cd AdaptiveSQM && \
sh install.sh && cd && rm -r /tmp/adaptive-sqm-install
```

No Git, wget or shell change is needed. Downloads are verified; after success the shell returns to your home directory and removes the temporary directory. If a step fails, stop and inspect the staging directory before retrying. For older systems without `sha256sum`, see the [installation guide](docs/setup.md).

Since 1.15.0, fresh installs start in observe-only mode with autostart only after a compatible shaper passes setup checks. Otherwise they leave the service and autostart disabled. After reviewing the safety requirements and with console access, explicitly select `sh install.sh --active` to enable rate changes. Existing normal upgrades preserve their configured mode. Updates are cumulative: run the latest installer directly, without installing intermediate versions. The development upgrade path validates and replaces only changed owned core and GUI files together with ownership and installed-version metadata, preserves the rc fragment and repairs verified interrupted file upgrades on the next run. Same-version updates also repair missing/changed owned components and installation metadata. If the main controller is missing, validated installed-version metadata identifies the repair; ambiguous legacy remnants require review. `install.sh` is the sole normal entry point; `install_guard.py`, `upgrade.py` and `deploy_ui.py` are internal helpers. Unsafe or custom unparseable settings and uncertain recovery still require review. Since 1.8.0 the native GUI is installed automatically under Services → AdaptiveSQM → Overview. The installer reloads configd after a file upgrade or a failed action check; use `--defer-configd` to defer activation or `--no-ui` to skip UI deployment.

## Checking for updates (1.16.0-rc2+)

```sh
service adaptive_sqm updates      # stable releases
service adaptive_sqm updates_rc   # stable and release candidates
```

The same checks are available from a newer source checkout as `sh install.sh --check-updates` and `sh install.sh --check-updates-rc`. These commands only report release metadata. They never download an archive, change settings, stop the service, or install software. Stable is the default; candidate discovery is opt-in. An older stable version is not a downgrade recommendation for RC users. Review and verify the desired release before using the normal installer.

## Maintenance (development / 1.16 RC)

Development: normal upgrades record the previous running state before stopping the service. Rerun the same or a newer `install.sh` after an interruption to recover verified files and resume service startup when configuration hashes still match. If you intentionally want the service to remain stopped, stop it normally and use `sh install.sh --cancel-resume` before resuming maintenance. Mutating installer operations are serialized by a private installer lock.

Use the matching release checkout and independent console access. Preview removal with `sh install.sh --uninstall-check`; stop the service normally before `sh install.sh --uninstall`. Only verified program/UI files are removed; rc settings, history, shaper objects, bindings, backups and version metadata are retained. Reinstall using the normal installer. Preview optional backup cleanup with `sh install.sh --backup-check`; while stopped, `sh install.sh --prune-backups` removes eligible old backup groups. See [operations](docs/operations.md) for details.

## Usage

```sh
service adaptive_sqm status
service adaptive_sqm doctor
service adaptive_sqm health
service adaptive_sqm metrics
service adaptive_sqm prometheus
service adaptive_sqm history
service adaptive_sqm inventory
service adaptive_sqm setup
service adaptive_sqm start
service adaptive_sqm stop
service adaptive_sqm restart
```

`inventory` and `setup` are read-only diagnostics (1.1.0+). See the [setup guide](docs/setup-wizard.md); optional [UUID binding](docs/setup-wizard.md) is available in 1.2.0+. Experimental first-run setup (1.3.0+) can stage dedicated objects. 1.4.0 adds guarded activation and finalization; manual GUI apply and native validation are required.

Logs: `/var/log/adaptive_sqm/service.jsonl`

## Profiles

| Profile | Excess RTT threshold |
| --- | ---: |
| `low-latency` | +5 ms |
| `balanced` | +15 ms |
| `performance` (default) | +30 ms |
| `throughput` | +60 ms |

```sh
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_profile=balanced
service adaptive_sqm restart
```

Thresholds are relative to idle RTT, not guaranteed maximum latency.

## Documentation

- [Setup and installation](docs/setup.md)
- [First-run setup and GUI design](docs/setup-wizard.md)
- [Configuration, service and recovery](docs/operations.md)
- [Controller algorithm](docs/algorithm.md)
- [Monitoring and measurement tuning](docs/monitoring.md)
- [Experimental native overview and management](docs/native-ui.md)
- [Development and releases](docs/development.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)

License: [MIT](LICENSE).

## Security

AdaptiveSQM is experimental privileged firewall software. Review the [security model and mandatory native acceptance tests](docs/security.md) and [roadmap](ROADMAP.md) before production deployment. Offline tests are not a security certification. Keep management access private and use an independent console for disruptive tests.

For a running native test appliance, `/usr/local/bin/python3 scripts/native_smoke.py` from the matching checkout performs local smoke checks and an isolated temporary installer-lock test. See [validation](docs/validation.md); this is not a production acceptance test.

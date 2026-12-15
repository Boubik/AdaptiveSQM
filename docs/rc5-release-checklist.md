# RC5 completion gate (isolated single-WAN service)

This cumulative branch is a source candidate, not a stable release. Freeze feature
scope until the gates below are passed. No automatic main merge, release,
activation, or boot enablement. Keep the existing rollback/recovery procedure
available. Use an independent console and a configuration backup before any
live installation. A disposable OPNsense VM is required for deliberate crash or
power-loss tests; do not pull power on a production firewall.

## A. Offline gate

- Exact candidate commit, clean checkout; all three Python CI jobs and security
  job successful. No unresolved failing test. Native decoder fixture is not
  a FreeBSD ABI test.
- Virtual soak, capacity changes (fixed vs automatic cap), worker rotation,
  route changes, startup/shutdown and reboot-journal regressions pass.
- Confirm no unreviewed changes to PF, NAT, accounts, privileges, bound shaper
  selection or lifecycle lock ownership.

## B. Target preflight (service stopped cleanly)

Review the **existing** installed recovery journal first, if present. A journal
without boot provenance is not automatically retired. Use the existing
operator-reviewed recovery procedure in rc5-acceptance.md; do not delete the
receipt. Abort on uncertain ownership or configuration.

From the reviewed candidate checkout:

```sh
/usr/local/bin/python3 -B scripts/native_rc5_acceptance.py --stopped-service --fixture-user nobody --live-measurements --require-boot-recovery
```

Require ok=true, integrity.unchanged=true, all fixture checks passing, stable
native boot-ID capability. The runner never authorizes production. The optional
native API shadow comparison is exploratory and is not required to activate the
existing CLI backend. A failure is not permission to weaken a security check.

## C. Install and verify selected commit

Follow the existing reviewed install-only and explicit UI activation procedure.
Check the installed source commit against the **actual** candidate SHA, not the
version label (multiple candidates share rc5). From the candidate checkout:

```sh
/usr/local/bin/python3 -B scripts/native_trial_report.py --compact --expect-commit "$(git rev-parse HEAD)"
service adaptive_sqm onedoctor
```

A commit mismatch exits 2 and prints the report; no rate change or service
action. Installed metadata match is not a replacement for the pinned bundle
integrity checks. Start explicitly only after passing preflight, then verify
health and the report. Require actual isolated runtime, verified baseline,
and boot_provenance=true in the active journal. Do not enable autostart until
manual start/stop and reboot acceptance pass.

## D. Live acceptance and soak

| Scenario | Required observation |
| --- | --- |
| Manual stop (idle and adapted) | All processes exit; exact configured pair restored; no active receipt on success |
| Graceful VM shutdown | rc.d stop works with both boot flags; no orphan worker; safe restore or retained receipt |
| Boot with delayed PPPoE | Wait for readiness; no premature rate writes |
| Ordinary WAN interruption | No writes while unavailable; fresh measurement after reconnect |
| New IP / counter reset | Fresh calibration, same owned pair; no permanent lockout solely due to IP |
| Config change unrelated to shaping | No invalid ownership adoption; service continues or safely revalidates |
| Actual shaper configuration change | Reject uncertain ownership; no foreign writes |
| Abrupt VM reset with settled adapted rates | Confirm new boot, configured pair already live, archive old receipt, fresh policy |
| Abrupt VM reset with interrupted probe / write | Same verified configured-pair rule; no replay |
| Same-boot process crash | No automatic previous-boot retirement; retained recovery evidence |
| Disk/receipt fault | Preserve evidence; no further unauthorized mutation |
| 24–48h continuous soak | Fresh healthy samples, repeat rotations, no unexpected fatal faults or resource growth; demand-driven independent gains and safe rollbacks |

Capture a compact trial report before/after each scenario and at intervals during
soak, using the same expected SHA. For stop/reboot tests compare configured and
live rates, process state, recovery presence, and relevant logs. Presence of an
active journal is normal while running. A bounded log tail or a recent sample
alone does not prove a fault-free soak. Record CPU and RSS with the actual host
tools; judge throughput/latency under real traffic and compare against baseline.
Keep an explicit record of the tested system version, commit, mode, start/end
time, scenario outcomes and any blockers. A report is read-only, never a service
health guarantee.

## E. Release boundary

Release only after A–D and review of native privilege separation, installer/UI
behavior and firewall integrity. If a real native failure appears, fix it and
repeat affected tests before tagging. Multi-WAN, native replacement of CLI
measurements, limits above 2 Gbit/s and additional dashboard redesign are
post-release candidates; they are not blockers to a reliable single-WAN
release. Existing branch remains unmerged until acceptance.

## F. 1.17 candidate vs optional research

`--candidate-suite` runs the same extended core, offline regression
modules, boot capability and strict/compact/lean trusted CLI measurement
checks as `--development-suite`, but omits live experimental native
decoders, raw echo and passive capture. The full development suite adds
those 12 independent stages. Inspect `core_ok`, `experimental_ok`,
`integrity.unchanged` and all planned/passed/failed/not_run counts.
Candidate-only reports mark experimental outcome unknown, not passed.
Neither mode authorizes deployment.

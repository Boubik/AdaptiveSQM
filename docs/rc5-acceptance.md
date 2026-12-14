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

The source-only coordinator now composes reviewed UUID binding and dedicated
account preparation under the existing lifecycle locks. It is **not exposed
by install.sh, configd, the web API, or a public mutation CLI**. Existing
supervisor main remains legacy. These are intentional unresolved release gates.

- [ ] Review actual account ownership, ACLs, NSS and local UID/GID policy,
  including persistence over OPNsense account synchronization and reboot.
- [ ] Implement and test explicit stopped administrator migration/activation
  integration; no implicit change on ordinary RC4 upgrades until accepted.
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

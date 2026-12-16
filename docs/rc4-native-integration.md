# 1.17.0-rc4 native integration work plan

Development only. The installed RC3 soak stays pinned to
a4647010dc6fc80f21437868ed3c37fe8788d773 (1.17.0-rc3).
Do not upgrade it from this branch or treat the inherited release marker
as a new release. No active backend or new privileges are authorized.

## Target evidence and current priorities

RC3 stopped acceptance passed 76 core and 17 experimental stages with
unchanged appliance integrity. The active RC3 health report was ready
with all three probes, calibrated baseline and independently confirmed
rates. External stop sender remains unknown. Do not mask it with
unconditional restart. DTrace is an operator-only optional trace; the
kill syscall covers attempts, not all kernel signals.

Native counters, route, Dummynet and echo are promising. Short profiles
had different load, so their CPU differences are not matched-load proof.
Passive BPF fresh coverage varied between 0 and 22.5 percent in the
reported short windows; no passive-only write authority.

## First RC4 experiment: strict combined native measurement

The stopped development suite now includes guarded_native_strict
(--native-strict-poll), in addition to the existing five profiles.
It owns the existing native counter and native echo sources under the
same stopped-service lease and generation guard. Every native counter
read is independently bracketed by CLI (parity interval 1), including
prime, light samples, discarded tentative reads and final parity. The
report refuses any missing endpoint coverage, unequal parity/read count
or ping subprocess. This intentionally prioritizes evidence over speed.
It is not the optimized native telemetry profile and it never opens a
writable shaper journal. Compare its CPU, wall time and CLI counts
against guarded_cli, guarded_echo and guarded_native at comparable load.

The core acceptance plan now includes test_isolated_stop.py directly
instead of relying on a separate operator command.

## Integration gates

- [x] Add strict combined stopped profile and report validation.
- [x] Add regression coverage for strict source selection and projection.
- [ ] Verify offline CI of the exact RC4 development commit.
- [ ] Run stopped native strict profile during a future maintenance window,
      after the RC3 soak; keep RC3 untouched meanwhile.
- [ ] Measure native/CLI agreement during idle, download, upload and mixed
      load, including counter reset and interface renewal.
- [ ] Establish both-endpoint provenance before allowing native-only
      telemetry to contribute to write-capable intervals. A verified
      current endpoint alone does not establish a verified interval.
- [ ] Verify finite writable combined integration on a disposable VM,
      including recovery, source faults, shutdown and descriptor ownership.
- [ ] Review continuous ownership, rotation, WAN/config changes, heartbeat
      deadlines and one bounded fallback only after verified clean recovery.
- [ ] Review installed raw-socket privileges and source manifest, security
      tests and any new activation configuration separately.
- [ ] Measure actual continuous CPU/commands with equivalent load before
      changing defaults. Keep active ICMP reference and passive advisory
      until fresh coverage and error bounds justify further work.
- [ ] Freeze RC4 version and build only after review. No automatic activation.

Do not run stopped-only experiments while RC3 is regulating. A passing
offline test or a fast native microbenchmark does not authorize an
active native backend.

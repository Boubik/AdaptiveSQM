# Development and releases

[Back to README](../README.md)

## Where to start

Read the [roadmap](../ROADMAP.md#current-direction) and
[current work list](TODO.md#current-work). For the offline Rust project use
[the Alpha work plan](rust-alpha.md) and [repository instructions](../AGENTS.md).
The 1.x release process below is independent of Alpha. Run development work in
a development checkout, away from a running appliance and its trial reporter.

## Release process

Maintainers update the controller version, matching changelog section and `RELEASE_VERSION` in the same release change. A push to main changing the marker triggers the [Publish release workflow](../.github/workflows/release.yml). It requires all three Python test jobs to pass, builds AdaptiveSQM.zip and AdaptiveSQM.tar.gz from the committed tree, checks both archives, runs tests on extracted sources, calculates SHA-256 digests and creates a versioned GitHub Release. Release candidates are published as prereleases. Existing releases and tags are never overwritten by the workflow. A failed publish can be retried from Actions using the same commit/version. Ordinary development commits do not publish releases.

Build the same package locally on a Linux build machine with Git, Python, tar, unzip and sha256sum using `sh scripts/package_release.sh /absolute/output/directory`. No live firewall changes are performed by the packaging process. See ROADMAP.md for outstanding production validation.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile adaptive_sqm.py supervise.py
sh -n install.sh && sh -n contrib/freebsd/adaptive_sqm
```

Tests use synthetic traffic and mocked system commands; they never invoke live IPFW or networking. CI runs offline on Linux with Python 3.11–3.13. FreeBSD integration, prolonged real-life reduction tests and OPNsense GUI/configd packaging remain open work. Contributions should include reproducible sanitized fixtures and tests. See [SECURITY.md](../SECURITY.md).

## Offline paired interval comparison

Collect separate successful interval reports using the exact installed commit on each test arm, for example on the appliance:

```sh
python3 -B scripts/native_trial_report.py --interval-seconds 60 --compact > interval-a1.json
```

On a development machine, compare already collected reports (no root, native commands or network required):

```sh
python3 -B scripts/compare_trial_intervals.py --pair interval-a1.json interval-b1.json --pair interval-a2.json interval-b2.json
```

The source-only comparator recomputes CPU percent of one core, native calls and ping calls per sample, sample cadence, and writes/gains per minute. A and B are explicitly supplied arms; differences are B minus A. It requires the same source identity within each arm and screens each pair for duration (10%), initial rates (5%) and each direction's measured sample-mean traffic (1 Mbit/s or 10%, whichever is larger). These configurable defaults are heuristic, not validated experimental tolerances. An unmatched pair or malformed input returns exit 2; no aggregate is emitted if any pair fails the screen. The tool does not silently select favorable pairs. Use repeated alternating-order controlled tests and keep settings/hardware/workload identical. This is not a test of goodput, latency, causation or safety. No appliance operations or runtime activation are performed. The tool is not an installed service command.

License: [MIT](../LICENSE).

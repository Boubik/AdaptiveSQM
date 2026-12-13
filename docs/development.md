# Development and releases

[Back to README](../README.md)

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

License: [MIT](../LICENSE).

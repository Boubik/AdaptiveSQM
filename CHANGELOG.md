# Changelog

## 0.6.0 — 2026-12-13 (experimental)
- Retain 10/30/120-second diagnostic RTT windows across writes; extended chronic congestion evidence and advisory 15-minute capacity P90.
- Independent exponential retry backoff, validated baseline cache, persisted observed rates and retry hints (no automatic replay of cached bandwidth).
- WAN route checks, atomic write-ahead recovery journal, strict recovery ownership checks, worker heartbeat supervisor and experimental rc.d/newsyslog integration.
- Installer, documentation, MIT license, CI and synthetic safety tests.
- Native integration testing is still required; no automatic active restart on failure.

## 0.5 — development prototype
- Asymmetric regulation, multi-window spike detection, confirmation of increase and reduction feedback.

## 0.4.2 — development prototype
- Early confirmation of gain, independent cooldowns and preservation of confirmed limits while idle.

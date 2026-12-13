# Controller algorithm

[Back to README](../README.md)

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

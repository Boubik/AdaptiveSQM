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

## Probe-quality guard (development)

An upward rate probe requires five recent probe cycles with quorum and at most one distinct nonresponding target across those cycles. A consistently unavailable third endpoint alone does not block increases. Rotating failures or a missing quorum block increases until the five-cycle window is healthy again. An in-flight increase is rolled back when usable quorum and RTT return but the quality window is still unstable; no decision is made during missing quorum. Existing corroborated RTT-based reductions and ownership/route checks are unchanged. ICMP non-response alone does not cause a congestion reduction or establish data packet loss. The threshold is intentionally conservative and requires native loaded validation.

## Offline policy comparison

From a reviewed source checkout on a development machine, run `python3 scripts/replay_controller.py --scenario all`. Seven deterministic synthetic scenarios compare the same controller with and without the new quality guard. The output records proposed/applied-in-simulation rate changes, blocked cycles and missing quorum cycles. It models the worker's no-quorum skip and filtered excess RTT but not baseline discovery, real queue dynamics, route checks, recovery journals or actual throughput response to rate changes. No firewall state, network commands or root privileges are used. Treat this as regression evidence, not a performance benchmark.

After a missing quorum, the worker requires two consecutive valid cycles on the original route before resuming decisions; the offline replay models this short-outage gate. Longer outages trigger supervisor/journal handling outside the replay model. Interrupted upward probes are journaled and can be resolved only through verified recovery (see operations.md).

## Sustained throughput evidence (development)

In addition to the existing loaded-throughput P90, each direction collects nonoverlapping blocks of five consecutive qualifying cycles at unchanged verified rates. Require a mature baseline, stable probe quality, both raw and filtered excess RTT at or below the profile's low threshold, no in-flight increase or decrease feedback, direction load at least 90% download / 85% upload, and opposite load below 60% of its rate. A gap longer than 2.5 seconds, ineligible cycle or rate write discards the incomplete block. Store the median, not the instantaneous peak. Keep at most 180 completed blocks per direction for 15 minutes; report latest median, best median, age and count separately. Idle traffic does not reduce the evidence; expired evidence is unknown. These values are passive delivered WAN throughput, not a modem synchronization rate, physical capacity estimate, hard cap or proof of demand. They are not control inputs. No extra system calls or persistent evidence state are introduced.

## Bidirectional reduction feedback (development)

A rate reduction is evaluated against the pre-write median traffic of both directions. Only count post-write samples with target traffic at least 70% of the lesser of prior traffic and the new limit, and opposite-side traffic within 15% of its configured limit of the pre-write median. If the opposite load changes materially, a falling RTT is not sufficient to credit the reduction. Comparable bidirectional traffic can now provide feedback; shared RTT still cannot establish a one-way bottleneck. If the pre-write opposite direction had at least 30% utilization and feedback remains inconclusive, wait at least 15 more seconds before another cut in that direction. Existing rate floors, ambiguity guard, reduction sizes and backoff after ineffective cuts remain unchanged. Native loaded validation is required.

### Advisory congestion and capacity evidence

Optional aggregate FQ-CoDel counters and sustained throughput trend are observational only. Neither missing queue rows nor local drops are treated as WAN packet loss; neither a lower qualified throughput median nor a lower configured rate authorizes a new cut. Native validation and a defensible demand/bottleneck model are required before any control integration. See monitoring.md for qualification and reset rules.

## Adaptive upward step pacing (development)

Each direction starts with the original upward step size and a multiplier of 1.0. Congestion, no confirmed gain or unstable replies during an upward probe halve that direction's multiplier, bounded below by 0.25; a confirmed gain restores 0.25 up to 1.0. Apply it to the already capped step, preserving the existing rounding and minimum 1 Kbit/s increment. A load ending alone does not penalize pacing. All existing baseline, probe-quality, cooldown, rate cap, rollback and route/ownership checks remain. The multiplier is worker-local and resets on controller reset; no faster-than-original step or persistent tuning is introduced. Decrease sizes and latency profile thresholds are unchanged. Native performance validation is pending.

## Calibration continuity (development)

Auto floors remain 20% of the verified original session rate across a suspended same-route reconnect, including an interrupted upward-probe rollback; they are not recalculated from the already reduced live bandwidth. A changed verified route uses a new live anchor. Explicit bounds are still authoritative, and a live or pending rollback rate outside them is refused rather than silently changed. This preserves rapid regulation within existing safety bounds and prevents the same-route floor from ratcheting down through repeated outages.

The advisory idle RTT cache is read as bounded private JSON (64 KiB) with strict numeric samples and duplicate-key rejection. Fresh idle samples corroborate each target independently; when at least two match within 5 ms after at least five samples per matched target, only those targets are seeded from cache. A missing or changed third target learns from new samples only. Retry timers are restored only if all targets match and the corresponding live rate matches; no stored bandwidth is replayed. Cache rejection falls back to fresh calibration. This is baseline continuity, not estimation of physical bottleneck capacity; native loaded validation remains necessary.

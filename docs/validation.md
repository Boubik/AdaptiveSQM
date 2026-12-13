# Compare static and adaptive SQM on real links

The default active controller remains responsive across stable and variable capacity. Do not reduce measurement frequency or impose daily changes globally. Fast reaction and low unnecessary write frequency are separate goals.

## Native test design

Use an isolated FreeBSD/OPNsense appliance with independent console access, a wired client, and a controlled remote test endpoint. Never shape unrelated traffic or intentionally disconnect the production WAN. Record versions, CPU count, access technology, starting limits, profile, configured floors/caps, RTT target selection and link overhead. Establish a clean service stop with verified restoration before switching arms.

Compare A (fixed FQ-CoDel at a measured safe starting rate) and B (the same FQ-CoDel configuration plus active AdaptiveSQM). Run at least three paired trials in alternating order (AB, BA, AB), keeping the initial shaper, endpoint, demand, observation interval and test length identical. Use a separate controlled bottleneck to vary capacity, not the controller-owned shaper. Repeat with realistic stable capacity, abrupt reductions, gradual recovery, asymmetry and bursts. Test idle, upload, download, mixed-direction, competing flows and short load endings; include a low-rate link and a higher-capacity link. Do not claim one synthetic trace proves general performance.

Capture per-arm useful application goodput, P50/P95/P99 loaded RTT and idle RTT, packet loss, RTT variation, verified bandwidth-write count per minute, time to first appropriate reduction and recovery, CPU (worker plus children), and queue evidence if supported. Log faults and rollback outcomes separately. Record missing data rather than filling it with zero. Report paired differences with ranges, not just the best result. Use Flent RRUL or a controlled equivalent for simultaneous traffic and latency measurements; do not use WAN interface counters as application goodput.

## Native bandwidth-only write acceptance

With controlled long-lived TCP and UDP streams, capture Dummynet queue counters/identity and an independent packet trace before, during and after a verified bandwidth change. Measure any packet-loss burst, queue reset, latency spike, retransmission or connection interruption. Repeat a no-write control trial. Do not infer queue preservation solely from the unchanged scheduler configuration signature. Keep captures private and report only aggregate results.

Use the operator integrity audit to compare unrelated firewall policy, NAT, routes, listeners and configuration before and after controlled lifecycle tests. Account separately for expected dynamic changes. Neither the audit nor the replay is a certification.

## Offline coverage

`python3 scripts/replay_controller.py --scenario all` compares the quality gate on/off with deterministic prescribed input, including idle, isolated RTT spike, and sudden upload capacity-loss evidence. It is not a feedback simulation or a benchmark of actual throughput, queue behavior or available line rate. Regression tests require no idle/single-spike writes and a fast first reduction for sustained severe upload evidence. The adaptive step pacing can affect upward probes, but should not delay the severe reduction path. Native measurements are required before claiming improvement or choosing additional strategies.

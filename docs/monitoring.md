# Monitoring and measurement tuning

Version 1.5.0 publishes a private, atomic local metrics snapshot every 10 seconds during supervised operation, including probe quorum failures. This does not add a network listener. Monitoring write failures are logged; the active control policy does not depend on exporting metrics.

```sh
service adaptive_sqm metrics
service adaptive_sqm prometheus
```

The JSON output contains the current rates, measured WAN traffic, per-target RTT and baseline, excess RTT, available latency windows and observed loaded capacity, probe replies, profile, reason, sample counts, applied writes, cumulative subprocess attempts and worker plus reaped child CPU time. Counters restart with the worker. CPU seconds include the worker's startup but not the separate supervisor; this is not total firewall CPU utilization.

The snapshot is only considered available while the current supervisor and worker PIDs, status, heartbeat and timestamp agree. If it is unavailable, the JSON command returns `available: false`, and the Prometheus command prints `adaptive_sqm_up 0`. Both exit 1. Up means a fresh worker snapshot, not Internet reachability; inspect `adaptive_sqm_probe_quorum` as well. Unavailable RTT values are omitted, not reported as zero. The metrics file is private to the service account; do not expose the state directory or give an exporter unrestricted root access.

For a local Prometheus node exporter textfile collector, a trusted administrator may invoke the command from a scheduled local job, write its output to a temporary file in the configured collector directory, and atomically rename it to `adaptive_sqm.prom`. Publish the up=0 result on normal unavailable exit; do not retain a stale success file after stopping the service. Use the metrics timestamp and collector health for independent freshness checking. Configure the exporter ACLs and network access separately. No exporter, cron job, endpoint or dashboard is installed automatically.

## Probe configuration

Defaults remain Cloudflare, Google and Quad9. Exactly three distinct usable IPv4 literals are required; hostnames are not accepted. All three routes must use the shaped interface. Choose independently operated reachable endpoints. Stop the service and ensure recovery has completed before changing targets:

```sh
service adaptive_sqm stop
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_probe_targets=1.0.0.1,8.8.4.4,149.112.112.112
service adaptive_sqm doctor
service adaptive_sqm start
```

Use the configured target list explicitly for manual recovery if needed. A recovery journal pins the original targets; changing them cannot authorize replay of old rates. A different target set invalidates the route-bound baseline cache.

## Measure before tuning

The default full passive snapshot interval remains one second. The optional setting 2–5 seconds reduces routine IPFW reads, but also delays detection of external shaper changes. The one-second traffic and RTT loop, periodic route checks and full pre/post-write verification are unchanged. Do not use this setting to hide external modifications. Native CPU savings and loaded behavior must be measured.

With independent console access, collect metrics during comparable idle and loaded runs, each for several minutes, before changing the interval:

```sh
service adaptive_sqm metrics
sysrc -f /etc/rc.conf.d/adaptive_sqm adaptive_sqm_snapshot_interval=3
service adaptive_sqm restart
service adaptive_sqm metrics
```

Compare changes in IPFW subprocess attempts per elapsed second and CPU seconds per elapsed second. A 3-second passive interval can theoretically reduce the passive IPFW reads from 3 to about 1 per second, excluding startup, writes and other checks. This is not a measured CPU reduction. Compare throughput, loss and loaded RTT as well. Restore interval 1 if behavior degrades. Metrics expose observed loaded throughput, not a guaranteed physical link capacity.

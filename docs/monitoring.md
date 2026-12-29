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

## Local history (1.6.0+)

The supervised worker stores a compact measurement approximately once per minute, independent of the JSONL service log. Two private rotating segments of 512 KiB each limit total history data to 1 MiB. Actual time retention depends on record size and restarts. No database dependency is required. History is best effort, not a durable audit trail; abrupt shutdowns, outages, concurrent rotation and restarts may cause gaps. No raw configuration, journal, or target addresses are included. Files remain readable after service stop; historical values are not live health indicators.

```sh
service adaptive_sqm history
python3 /usr/local/opnsense/scripts/adaptive_sqm/adaptive_sqm.py --history 1440
```

The service command returns up to 120 recent rows. The direct command accepts 1–1440 rows. Timestamps are Unix seconds; counters reset per worker. Do not interpolate missing measurements as zero. This API is intended for a future native GUI.

## Grafana

Import [contrib/grafana/adaptive-sqm.json](../contrib/grafana/adaptive-sqm.json) into Grafana and select your Prometheus datasource. The dashboard is an example, not an installed service. Configure a local textfile collector and scrape first (see above). It plots traffic and limits, excess RTT, individual probes, worker CPU, command rates, service/quorum health, writes and observed throughput. Counter panels use a five-minute rate window; use a scrape and collector interval suitable for that window. Select one firewall in the Grafana datasource or add a label filter when monitoring several instances. Missing values remain gaps. Grafana import has not yet been tested against a live server.

## Native measurement, 1.5.0

A first matched 11-sample idle comparison on native PPPoE reported 36 versus 12 IPFW commands (1 s versus 3 s). Total instrumented commands fell from 93 to 69. Worker/child CPU seconds were 0.516 versus 0.617 over approximately 11 seconds. This confirms the command reduction, not CPU savings. Both had full quorum and no rate writes. Longer steady-state and loaded comparisons remain necessary.


## Probe health (1.11.0+)

The worker observes up to the latest 120 completed probe cycles (normally approximately two minutes, three requests per cycle). `probe_attempts` is the count of attempted probes in that window. `probe_no_reply_pct` is the percentage with no usable RTT result, not an end-to-end data packet loss measurement: ICMP filtering, rate limiting, timeout and local probe errors can contribute. `rtt_variation_ms` is the median absolute difference between adjacent successful RTT measurements of the same target; no delta is constructed across a missing reply. It is not the RFC IP packet delay variation metric or the Speedtest jitter algorithm. Until a valid pair exists, variation is null.

The latest snapshot, new history samples, native overview and Prometheus export include these metrics. Old records remain readable with gaps. Counter windows reset on worker restart; no historical measurements are invented. The aggregate non-response and variation values themselves remain instrumentation only. The development probe-quality guard separately checks a five-cycle window (see algorithm.md). Native measurement validation is pending.


## Peak-preserving history (1.12.0+)

Older history stores point-in-time measurements about once per minute; a short speed test can fall entirely between records. The supervised worker now accumulates each measured cycle, including traffic during missing probe quorum. At the existing history publication cadence it records an arithmetic mean and maximum of measured traffic, minimum and maximum verified limits (including successful rate writes), maximum filtered and raw excess RTT, and sample counts. The latest instantaneous values are retained separately for compatibility. Missing RTT is not treated as zero. A peak represents a measured cycle average, not a sub-second line-rate maximum.

The history window begins at worker startup or the previous history publication and is reset after each publication attempt. The initial record may contain a single sample; subsequent windows are normally about a minute, but timing varies with publication cadence. Pending in-memory aggregates are lost on restart, suspension or sudden failure. No historical peaks can be reconstructed from old snapshots. No additional ping, IPFW calls, disk write frequency or control changes are introduced. Record size increases slightly; the existing 1 MiB history data bound remains. Native loaded verification is pending.


## Multi-resolution history (1.13.0+)

Short history remains unchanged (two 512 KiB segments, latest 120 windows in the GUI). New minute aggregates are also rolled into UTC-aligned 15-minute and hourly buckets. Each bucket uses the actual measurement count to weight the minute means, preserves maxima of traffic and raw/filtered excess RTT, and minima/maxima of verified limits. A minute window is assigned to the bucket containing its publication timestamp, not split across boundaries. CPU, probe non-response, RTT variation, rolling P90 and last limits are the latest observed snapshot in the bucket, not period averages or percentiles. Missing periods do not become zero values.

The archive keeps up to 31 UTC daily files, each capped at 256 KiB (7.75 MiB of archive data, plus the existing 1 MiB short history). An atomic replacement temporarily needs one extra daily file. The current day document is updated approximately once per minute; no additional measurements or shaper commands are made. Expired recognized private files are pruned on publication, not by a separate background process. Duplicate or backward timestamps within a day are ignored. System clock jumps and downtime may reduce available retention. No archive is reconstructed from old snapshot history.

Archive creation starts after upgrade; no prior month is invented. The new range actions expose bounded sanitized JSON:

```sh
configctl adaptivesqm overview_day
configctl adaptivesqm overview_week
configctl adaptivesqm overview_month
```

The day query uses 15-minute buckets; week and month use hourly buckets. An incomplete current bucket is visible and updated on subsequent publications. Archive I/O is best effort and errors do not change control decisions. Native disk and CPU impact remain to be measured.


## InfluxDB / Telegraf (1.13.0+)

Run `service adaptive_sqm influx` for local line protocol. Four measurement families expose collector health, general worker metrics, directional rates and per-target RTT. Health is collected at scrape time; other points carry the original observation timestamp (nanoseconds). No stale measurements are emitted when the service is unavailable, and missing fields are omitted. The collector must be able to read the private service state and verify live process identity. Do not relax directory permissions, grant unrestricted sudo, or expose a web endpoint for this purpose.

Example for an already authorized local Telegraf collector (does not install or configure Telegraf automatically):

```toml
[[inputs.exec]]
  commands = ["/usr/sbin/service adaptive_sqm influx"]
  interval = "15s"
  timeout = "5s"
  data_format = "influx"
```

Configure the InfluxDB output and credentials in Telegraf separately. See the [exec input documentation](https://docs.influxdata.com/telegraf/v1/input-plugins/exec/) and [line protocol parser](https://docs.influxdata.com/telegraf/v1/data_formats/input/influx/). Native collector ingestion is not yet verified.

The development build additionally exposes `probe_stats.increase_allowed` in the worker snapshot/history, `probe_increase_allowed` in the sanitized overview JSON, `adaptive_sqm_probe_increase_allowed` (0/1) in Prometheus and `probe_increase_allowed` in the general Influx measurement. Older samples omit the field or project null. The flag is necessary but not sufficient for an increase; other existing control gates still apply. No extra probes or shaper commands are added.

## Sustained throughput evidence (development)

The live snapshot's `latency_windows` and overview JSON expose directional pairs `sustained_latest_mbps`, `sustained_peak_15m_mbps`, `sustained_age_seconds`, and `sustained_windows_15m`. Prometheus uses the same names prefixed with `adaptive_sqm_` and the existing direction label; Influx exposes fields in `adaptive_sqm_direction`. Missing values stay unknown, not zero throughput; zero windows means no qualifying evidence. Values are live-only and intentionally not added to the bounded history/archive format. They are displayed in the existing collapsed runtime diagnostics, not as new graphs. They reset with the worker or controller reset. No additional probes or shaper commands are made; see algorithm.md for qualification rules and limitations. Decrease-result events additionally carry a boolean `mixed_load` for substantial pre-write opposite traffic.

## Optional FQ-CoDel scheduler telemetry (development)

Reuse the existing verified `ipfw sched show` snapshot. Only a single unmasked aggregate row of the already verified FQ-CoDel scheduler is accepted. The FreeBSD source [list_flow output](https://cgit.freebsd.org/src/tree/sbin/ipfw/dummynet.c?id=1f95a517880bae5fc0a9fe4463a8f2ec36ed734a) defines packet/byte totals, queued packets/bytes and drops. Multiple instances, missing rows, masked or unfamiliar formats yield unknown, not zero. Only numeric aggregates are exported, never flow addresses or raw output. `queue_stats` in live JSON contains the directional queued packets/bytes, optional packet and drop deltas, observation interval and sample age. Prometheus and Influx expose these as directional `queue_*` metrics/fields. Deltas require successive samples at matching shaper identity and rates, within seven seconds, with nondecreasing counters. Writes, missing quorum, and controller reset invalidate comparisons. Counter reuse or resets between observations cannot always be detected. A drop is a scheduler-local event, not an end-to-end loss percentage; ECN marks are not counted here. Repeated scrapes can report the same last interval; do not sum delta samples without deduplication. No additional subprocess, history records, network listener or control changes. Native output and counter semantics remain unverified on the target OPNsense version.

The new `sustained_decline` directional flag compares the median of qualified throughput blocks completed in the latest 60 seconds with the median of blocks from the preceding part of the 15-minute window. Require at least three blocks in each group; at least 20% lower recent median flags a decline. Null means insufficient evidence. Different configured rates can contribute, so this is a measured throughput trend, not proof of physical capacity loss. It is advisory and live-only; the compact dashboard retains its existing graphs.

## Interruption and pacing statistics (development)

The live worker snapshot/overview reports `quorum_episodes` with completed count, completed duration sum, most recent and longest completed duration, and ongoing duration. Monotonic timing begins at the first missing quorum and ends when the two-cycle recovery gate passes. A worker exit ends observation, not a completed episode; counters reset per worker. Prometheus and Influx export the `quorum_episode_*` fields (omit unknown durations), plus directional `increase_scale` (Prometheus prefix `adaptive_sqm_`). These are live-only, not archive fields. The supervisor separately reports `reconnect_wait` in status.json and sanitized overview JSON, timing from a classified worker retry until verified startup readiness; it survives worker restarts but not supervisor restart. The two sets measure different phases and must not be summed or used to calculate an SLA. Startup waiting before the first worker is not a reconnect episode. Status updates at most approximately every 10 seconds during readiness/backoff; a fresh status and live PID are best-effort indications, not proof of identity or connectivity. Missing worker metrics remain unavailable, even if the supervisor is alive. No raw PID, route or address is exported in the overview supervisor object. Duration events remain in the existing bounded service log. No extra network probes or commands are added.

## Persistent sampled availability (development)

The supervisor writes at most one observation per UTC minute to private `availability.json` (maximum 10,080 one-character slots, seven days; read cap 16 KiB). Q = fresh worker snapshot with quorum; M = fresh worker snapshot without quorum; W = supervisor waiting for WAN/shaper readiness; ? = no qualifying observation. The first observation in a minute wins; unobserved minutes are unknown, including stopped service, reboots, clock gaps and time before installation. A backward clock step does not rewrite prior slots. The file is atomically replaced under the existing supervisor lock; malformed/unsafe files are not overwritten and are reported as an availability error, independent of control decisions. The observation scope is a hash of requested interface policy, configured probe targets and binding token; a changed scope starts fresh in the next minute. It does not identify a physical DSL line or prove that auto discovery selected the same interface in separate sessions. No target addresses, route identities, raw messages or PIDs are exported by this history.

Overview exposes only 24-hour and seven-day counts of quorum, missing, waiting and unknown sampled minutes. Counts sum to the full requested window. This is sparse evidence, not actual seconds online, guaranteed Internet availability or an SLA; short failures can fall between observations and W can indicate shaper readiness rather than Internet failure. The GUI displays these in existing collapsed diagnostics without adding graphs. Session-local duration metrics remain separate. The supervisor records the first observed minute immediately. Consecutive quorum observations use batches of 5, 8, 10 and 15 minutes after 0, 3, 6 and 9 complete batches respectively. Starting in 1.22.0-rc13 the batch reaches 20 minutes after 13 complete batches. A phase boundary, gap or different observation flushes pending minutes. A failed checkpoint resets the cadence. During a long healthy period up to 19 recent minutes can appear unknown until the next checkpoint or remain unknown after a crash. Heartbeat and recovery state use separate paths.

With an existing seven-day document, the simulated 24-hour quorum run including its final flush drops from 102 to 80 replacements and from 1,040,112 to 815,770 serialized bytes. This counts only availability JSON. Filesystem amplification and physical device writes depend on the host.

### Recent performance by version

Advanced history compares two to four releases with at least 60 seconds of measured resource windows each. Only recent samples carry an unambiguous release. Average CPU and broker payload use resource duration. CLI calls use their own measured duration and require at least 60 seconds of complete, consistent command counts. Missing data stays blank or appears as a dash. Each column uses its own maximum. A zero is a measured value. P95 requires 20 buckets and describes time-weighted averages. Compare periods with similar traffic and sample mix.

## Regulation outcome evidence (development)

The fresh worker JSON sample and sanitized overview now expose `regulation_stats`: per-direction verified increase, decrease and rollback write counts, upward-probe outcomes, reduction-feedback outcomes and monotonic age of the latest committed regulation write. Counts reset with the worker, not a controller window reset. A reported probe outcome is distinct from a successfully committed rollback. Observe-only sessions contain no applied-write or applied-outcome counts. Manual, startup and shutdown recovery writes are excluded. These counters are evidence of observed traffic/RTT response, not proof of causal benefit; compare against controlled static FQ-CoDel trials. No additional graphs, sampling or history retention.

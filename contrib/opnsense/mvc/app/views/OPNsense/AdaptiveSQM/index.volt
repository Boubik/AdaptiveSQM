<style>
    #asqm-overview { padding: 16px; padding-bottom: 48px; }
    #asqm-overview [hidden] { display:none !important; }
    #asqm-overview .row { margin-left:0; margin-right:0; }
    #asqm-overview .asqm-toolbar { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:12px; }
    #asqm-overview .asqm-card { padding: 12px 16px; border: 1px solid rgba(128,128,128,.35); border-radius: 0; margin-bottom: 12px; }
    #asqm-overview .asqm-value { font-size: 23px; font-weight: 600; }
    #asqm-overview .asqm-graph { width: 100%; max-height: 240px; display: block; cursor:crosshair; }
    #asqm-overview .asqm-graph:focus-visible { outline:2px solid currentColor; outline-offset:2px; }
    #asqm-overview .asqm-chart-inspect { min-height:2.8em; font-size:12px; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }
    #asqm-overview .asqm-chart-inspect:not(:empty) { border-left:2px solid currentColor; padding-left:8px; }
    #asqm-overview .asqm-toolbar .text-muted { overflow-wrap:anywhere; }
    #asqm-overview #asqm-wan-status:empty, #asqm-overview #asqm-summary:empty { display:none; }
    #asqm-overview .asqm-card h4 { margin-top:0; }
    #asqm-release-costs .asqm-release-row { display:grid; grid-template-columns:minmax(155px,1fr) repeat(3,minmax(120px,1fr)); gap:8px 20px; align-items:start; border-top:1px solid rgba(128,128,128,.25); padding:12px 0; font-variant-numeric:tabular-nums; }
    #asqm-release-costs .asqm-release-row:last-child { padding-bottom:0; }
    #asqm-release-costs small { display:block; margin-top:3px; }
    #asqm-release-costs svg { display:block; width:100%; height:6px; margin:6px 0; border-radius:3px; background:rgba(128,128,128,.18); }
    @media (max-width:1000px) {
        #asqm-release-costs .asqm-release-row { grid-template-columns:repeat(2,minmax(0,1fr)); overflow-wrap:anywhere; }
    }
    @media (max-width:520px) {
        #asqm-release-costs .asqm-release-row { grid-template-columns:minmax(0,1fr); }
    }
    @media (max-width:767px) {
        #asqm-overview { padding:8px 8px 40px; }
        #asqm-overview .asqm-card { padding:10px 12px; }
        #asqm-overview .asqm-value { font-size:20px; }
    }
    /* Keep native details/summary keyboard and accessibility semantics.
       OPNsense themes can hide the browser's default disclosure marker. */
    #asqm-overview .asqm-disclosure { border:1px solid rgba(128,128,128,.45); border-radius:0; margin-bottom:16px; }
    #asqm-overview .asqm-disclosure > summary { display:flex; align-items:center; gap:10px; padding:12px 14px; cursor:pointer; font-weight:600; list-style:none; background:rgba(128,128,128,.08); border-radius:4px; }
    #asqm-overview .asqm-disclosure > summary::-webkit-details-marker { display:none; }
    #asqm-overview .asqm-disclosure > summary::marker { content:""; }
    #asqm-overview .asqm-disclosure > summary:hover { background:rgba(128,128,128,.18); }
    #asqm-overview .asqm-disclosure > summary:focus-visible { outline:2px solid currentColor; outline-offset:2px; }
    #asqm-overview .asqm-disclosure > summary::before { content:""; display:block; flex:0 0 8px; width:8px; height:8px; border-right:2px solid currentColor; border-bottom:2px solid currentColor; transform:rotate(-45deg); }
    #asqm-overview .asqm-disclosure[open] > summary::before { transform:rotate(45deg); }
    #asqm-overview .asqm-disclosure[open] > summary { border-bottom:1px solid rgba(128,128,128,.35); }
    #asqm-overview .asqm-disclosure > summary::after { content:"Expand"; margin-left:auto; font-size:12px; font-weight:400; }
    #asqm-overview .asqm-disclosure[open] > summary::after { content:"Collapse"; }
    #asqm-overview .asqm-disclosure-body { padding:12px; }
    #asqm-overview .asqm-scroll { max-height: 300px; overflow: auto; }
    #asqm-overview .text-muted {color:inherit;opacity:.8}
    #asqm-overview .asqm-heading {display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 10px}
    #asqm-overview .asqm-heading h3 {margin:0 auto 0 0;font-size:18px}
    #asqm-overview .asqm-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-bottom:12px}
    #asqm-overview .asqm-grid > div {width:auto;padding:0;float:none;min-width:0}
    #asqm-overview .asqm-grid .asqm-card {height:100%;margin:0;overflow-wrap:anywhere}
    #asqm-overview .asqm-grid .col-xs-12 {grid-column:1/-1}
    #asqm-overview .asqm-live {grid-template-columns:repeat(3,minmax(0,1fr));font-variant-numeric:tabular-nums}
    #asqm-overview .asqm-live .asqm-card {border-top:3px solid var(--accent)}
    #asqm-overview .asqm-live i {color:var(--accent);margin-right:6px}
    #asqm-overview .asqm-live strong {font-size:30px;font-weight:600;line-height:1.5}
    #asqm-overview .asqm-live progress {display:block;width:100%;height:6px;margin:6px 0 10px;accent-color:var(--accent)}
    #asqm-overview .asqm-stats {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));margin:0 0 8px;gap:8px;font-variant-numeric:tabular-nums}
    #asqm-overview .asqm-stats div {border-left:2px solid rgba(128,128,128,.35);padding-left:10px}
    #asqm-overview .asqm-stats dt {font-size:13px;font-weight:400}
    #asqm-overview .asqm-stats dd {margin:0;font-size:18px;font-weight:600;overflow-wrap:anywhere}
    #asqm-overview .asqm-heading .label {font-size:13px;padding:4px 8px;white-space:normal}
    #asqm-overview .asqm-heading small {margin-left:auto}
    #asqm-overview .asqm-memory {border-left:3px solid #428bca;padding:6px 10px;margin-bottom:12px;background:rgba(66,139,202,.07)}
    #asqm-overview .asqm-memory b {margin-right:8px}
    #asqm-overview .asqm-card {container-type:inline-size}
    @container (max-width:380px) {
        #asqm-overview .asqm-graph text {font-size:26px}
    }
    #asqm-overview .asqm-guide {margin-bottom:10px}
    #asqm-overview .asqm-guide summary {cursor:pointer}
    #asqm-overview .asqm-guide summary:before {content:"+ ";font-weight:bold}
    #asqm-overview .asqm-guide[open] summary:before {content:"− "}
    #asqm-overview .asqm-guide summary::-webkit-details-marker {display:none}
    #asqm-overview .asqm-guide summary {list-style:none}
    #asqm-overview .asqm-guide p {margin:6px 0}
    #asqm-overview .asqm-healthline {display:flex;gap:4px 16px;flex-wrap:wrap;margin-bottom:10px}
    #asqm-overview .asqm-healthline p {margin:0}
    @media(min-width:1450px) {
        #asqm-overview .asqm-history {grid-template-columns:repeat(3,minmax(0,1fr))}
        #asqm-overview .asqm-history .col-xs-12 {grid-column:auto}
    }
    @media(max-width:1100px){
        #asqm-overview .asqm-stats {grid-template-columns:repeat(3,minmax(0,1fr))}
    }
    @media(max-width:900px){
        #asqm-overview .asqm-grid {grid-template-columns:minmax(0,1fr);gap:8px}
        #asqm-overview .asqm-live strong {font-size:24px}
        #asqm-overview .asqm-live progress {margin:3px 0 6px}
    }
    @media(max-width:520px){
        #asqm-overview .asqm-stats {grid-template-columns:repeat(2,minmax(0,1fr))}
    }
</style>
<div class="tab-content content-box __mb" id="asqm-overview">
    <div class="content-box-main">
        <section id="asqm-beta" aria-label="Beta session" hidden>
            <div class="asqm-heading">
                <b>AdaptiveSQM · Beta 2</b>
                <span id="asqm-regulation" role="status" class="label label-default"></span>
                <small id="asqm-beta-build" class="text-muted"></small>
            </div>
            <dl class="asqm-stats" id="asqm-session" hidden>
                <div><dt>Session time</dt><dd id="asqm-beta-hours">—</dd></div>
                <div><dt>Samples / min</dt><dd id="asqm-beta-rate">—</dd></div>
                <div><dt>Broker CPU (one core)</dt><dd id="asqm-beta-cpu">—</dd></div>
                <div><dt>Native rounds</dt><dd id="asqm-beta-rounds">—</dd></div>
                <div><dt>Fallbacks</dt><dd id="asqm-beta-fallbacks">—</dd></div>
                <div><dt>Rate writes</dt><dd id="asqm-beta-writes">—</dd></div>
            </dl>
            <p><b>Session</b> · <span id="asqm-beta-state"></span> <span class="text-muted" id="asqm-beta-note"></span></p>
        </section>
        <div class="asqm-toolbar">
            <label class="checkbox-inline"><input type="checkbox" id="asqm-auto" checked> Auto refresh</label>
            <label for="asqm-interval" >Interval</label>
            <select id="asqm-interval" class="selectpicker" data-width="140px" data-style="btn-default">
                <option value="5">5 s</option><option value="10">10 s</option><option value="15" selected>15 s</option>
                <option value="30">30 s</option><option value="60">60 s</option><option value="120">120 s</option>
            </select>
            <button type="button" id="asqm-refresh" class="btn btn-default btn-sm"><i class="fa fa-refresh"></i> Refresh</button>
            <span id="asqm-refresh-mode" class="text-muted"></span> <span id="asqm-refresh-state" class="text-muted" role="status"></span>
        </div>
        <div class="asqm-healthline">
            <p id="asqm-health" role="status" class="text-muted">Loading…</p>
            <p id="asqm-summary"></p>
        </div>
        <p id="asqm-wan-status" role="status"></p>
        <section class="asqm-grid asqm-live" id="asqm-live" aria-label="Live measurements" hidden>
            <div><div class="asqm-card" style="--accent:#428bca">
                <b><i class="fa fa-arrow-down" aria-hidden="true"></i>Download</b>
                <div><strong id="asqm-down-traffic">—</strong> Mbit/s</div>
                <progress id="asqm-down-load" max="100" aria-label="Download traffic as share of limit" hidden></progress>
                <span>Limit <b id="asqm-down-limit">—</b> Mbit/s</span>
            </div></div>
            <div><div class="asqm-card" style="--accent:#38a89d">
                <b><i class="fa fa-arrow-up" aria-hidden="true"></i>Upload</b>
                <div><strong id="asqm-up-traffic">—</strong> Mbit/s</div>
                <progress id="asqm-up-load" max="100" aria-label="Upload traffic as share of limit" hidden></progress>
                <span>Limit <b id="asqm-up-limit">—</b> Mbit/s</span>
            </div></div>
            <div><div class="asqm-card" style="--accent:#dc963c">
                <b><i class="fa fa-clock-o" aria-hidden="true"></i>Excess RTT</b>
                <div><strong id="asqm-rtt">—</strong> ms</div>
                <div>Probe replies <b id="asqm-probes">—</b> / 3</div>
                <div>Baseline <b id="asqm-baseline">—</b></div>
            </div></div>
        </section>
        <p id="asqm-limit-basis" class="text-muted" hidden></p>
        <div id="asqm-memory" class="asqm-memory" hidden>
            <b>Learned capacity</b><span id="asqm-learned" role="status"></span>
        </div>
        <div class="asqm-heading form-inline">
            <h3>Connection history</h3>
            <label for="asqm-range">Time range</label>
            <select id="asqm-range" class="selectpicker" data-width="190px" data-style="btn-default">
                <option value="15">Last 15 minutes</option><option value="60">Last hour</option><option value="120" selected>Last 2 hours</option><option value="1440">Last 24 hours</option><option value="10080">Last 7 days</option><option value="43200">Last 30 days</option>
            </select>
        </div>
        <details class="asqm-guide"><summary>Chart controls and recording intervals</summary>
        <p class="text-muted">Refresh interval affects this page only. Recent history uses minute windows; longer ranges use archived summaries. Older snapshots may show last traffic instead of an average. Gaps are not filled.</p>
        <p class="text-muted" id="asqm-chart-help">Move across a chart, tap a point, or focus it and use ← / → (Home / End, Esc to clear). Download, upload and RTT share the selected recorded timestamp. CPU, payload, memory, command, adapter and block I/O charts share a separate cursor. ICMP activity, mix, non-response, variation and fallback charts share another cursor. Missing values stay blank.</p>
        </details>
        <div class="asqm-grid asqm-history">
            <div class="col-md-6"><div class="asqm-card">
                <h4>Download (Mbit/s)</h4><p><span style="color:#428bca">■ Average traffic</span> · <span style="color:#38a89d">■ Peak</span> · <span style="color:#dc963c">■ Limit</span></p>
                <svg class="asqm-graph" id="asqm-down-chart" viewBox="0 0 720 210" role="img" aria-label="Download traffic and limit" tabindex="0" aria-describedby="asqm-chart-help asqm-down-chart-inspect"></svg><div id="asqm-down-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6"><div class="asqm-card">
                <h4>Upload (Mbit/s)</h4><p><span style="color:#428bca">■ Average traffic</span> · <span style="color:#38a89d">■ Peak</span> · <span style="color:#dc963c">■ Limit</span></p>
                <svg class="asqm-graph" id="asqm-up-chart" viewBox="0 0 720 210" role="img" aria-label="Upload traffic and limit" tabindex="0" aria-describedby="asqm-chart-help asqm-up-chart-inspect"></svg><div id="asqm-up-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-xs-12"><div class="asqm-card">
                <h4>Excess RTT (ms)</h4><p><span style="color:#428bca">■ Filtered</span> · <span style="color:#d16b80">■ Raw peak</span></p>
                <svg class="asqm-graph" id="asqm-chart" viewBox="0 0 720 210" role="img" aria-label="Filtered excess RTT and raw peak" tabindex="0" aria-describedby="asqm-chart-help asqm-chart-inspect"></svg><div id="asqm-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
        </div>
        <p id="asqm-history-status" class="text-muted"></p>
        <details id="asqm-runtime" class="asqm-disclosure"><summary>Runtime diagnostics</summary>
            <div class="asqm-disclosure-body">
        <div class="row" style="margin-top:12px">
            <div class="col-sm-6"><div class="asqm-card"><div class="text-muted">ICMP non-response (recorded cycles)</div><div class="asqm-value" id="asqm-no-reply">—</div><div id="asqm-attempts">—</div><div id="asqm-probe-quality">—</div></div></div>
            <div class="col-sm-6"><div class="asqm-card"><div class="text-muted">Median successive RTT variation</div><div class="asqm-value" id="asqm-variation">—</div><div>Same target, adjacent successful replies</div></div></div>
        </div>

            <div class="table-responsive"><table class="table table-condensed">
                <tbody>
                    <tr><th>Measurement process + reaped child CPU (one core)</th><td id="asqm-cpu">—</td><th>IPFW calls/s</th><td id="asqm-ipfw">—</td></tr>
                    <tr><th>Worker elapsed (s)</th><td id="asqm-elapsed">—</td><th>Samples</th><td id="asqm-samples">—</td></tr>
                    <tr><th>Bandwidth writes</th><td id="asqm-writes">—</td><th>Independently confirmed gains</th><td id="asqm-gains">—</td></tr>
                    <tr id="asqm-transition-detail" hidden><th>Native transition rounds</th><td id="asqm-transition-count">—</td><th>Transition RTT use</th><td>Quorum only</td></tr>
                    <tr id="asqm-echo-detail" hidden><th>Native echo requests sent</th><td id="asqm-echo-sent">—</td><th>Native replies matched</th><td id="asqm-echo-matched">—</td></tr>
                    <tr id="asqm-echo-ratio-detail" hidden><th>Native sends without a match (session)</th><td id="asqm-echo-unmatched">—</td><th>Native replies matched (%)</th><td id="asqm-echo-ratio">—</td></tr>
                    <tr><th>Route + IPFW calls/min (session)</th><td id="asqm-pair-minute">—</td><th>Share of external calls</th><td id="asqm-pair-share">—</td></tr>
                    <tr id="asqm-coverage" hidden><th>Native shaper reads without CLI (%)</th><td id="asqm-coverage-shaper">—</td><th>Boundary route sets without CLI (%)</th><td id="asqm-coverage-route">—</td></tr>
                    <tr id="asqm-boundary-detail" hidden><th>Boundary route commands avoided</th><td id="asqm-boundary-saved">—</td><th>IPFW commands avoided vs full CLI</th><td id="asqm-shaper-saved">—</td></tr>
                    <tr id="asqm-byte-detail" hidden><th>Broker JSON + history (MiB/h)</th><td id="asqm-byte-rate">—</td><th>Largest payload source (session)</th><td id="asqm-byte-source">—</td></tr>
                    <tr id="asqm-extra-io" hidden><th>Supervisor JSON (KiB)</th><td id="asqm-super-json">—</td><th>Events, broker / supervisor (KiB)</th><td id="asqm-event-kib">—</td></tr>
                    <tr id="asqm-session-detail" hidden><th>Broker session (hours)</th><td id="asqm-session-hours">—</td><th>Native fallbacks / recoveries</th><td id="asqm-session-retries">—</td></tr>
                    <tr id="asqm-file-detail" hidden><th>Metrics + heartbeat replacements/h</th><td id="asqm-files-hour">—</td><th>Shared WAN checks</th><td id="asqm-shared-wan">—</td></tr>
                    <tr id="asqm-cost-detail" hidden><th>Broker thread CPU, route / shaper / echo (ms total)</th><td id="asqm-cost-cpu">—</td><th>Heartbeat file replacements</th><td id="asqm-heartbeats">—</td></tr>
                    <tr id="asqm-codec-detail" hidden><th>ICMP rounds in C (encoded / I/O)</th><td id="asqm-echo-c">—</td><th>Heartbeat timestamp refreshes</th><td id="asqm-beat-refresh">—</td></tr>
                    <tr id="asqm-fast-detail" hidden><th>Native IPFW reads / CLI checks</th><td id="asqm-fast-rules">—</td><th>Load netstat references</th><td id="asqm-fast-refs">—</td></tr>
                    <tr id="asqm-fused-detail" hidden><th>Combined WAN reads</th><td id="asqm-fused-reads">—</td><th>Separate address reads</th><td id="asqm-separate-reads">—</td></tr>
                    <tr id="asqm-address-detail" hidden><th>Native WAN address reads</th><td id="asqm-address-reads">—</td><th>ifconfig cross-checks</th><td id="asqm-address-refs">—</td></tr>
                    <tr id="asqm-light-path-detail" hidden><th>Native telemetry route sets</th><td id="asqm-light-paths">—</td><th>CLI cross-checks (sets)</th><td id="asqm-light-cli">—</td></tr>
                    <tr id="asqm-load-detail" hidden><th>Native load rounds</th><td id="asqm-load-rounds">—</td><th>Verified native route sets</th><td id="asqm-route-sets">—</td></tr>
                    <tr id="asqm-retry-detail" hidden><th>Native retries / recoveries</th><td id="asqm-retries">—</td><th>Recovery status</th><td id="asqm-retry-status">—</td></tr>
                    <tr id="asqm-detail-native" hidden><th>Native WAN measurement</th><td id="asqm-native-state">—</td><th>Echo rounds / WAN reads / parity checks / fallbacks</th><td id="asqm-native-counts">—</td></tr>
                    <tr id="asqm-publication-detail" hidden><th>Samples without a separate GUI update</th><td id="asqm-coalesced">—</td><th>Share of samples</th><td id="asqm-coalesced-pct">—</td></tr>
                    <tr id="asqm-detail-write-breakdown" hidden><th>Regulation / resume / recovery writes</th><td id="asqm-write-breakdown">—</td><th>Live metrics replacements</th><td id="asqm-publication-count">—</td></tr>
                    <tr id="asqm-detail-missed"><th>Missed quorum samples</th><td id="asqm-missed">—</td><td colspan="2"></td></tr>
                    <tr><th>Mean command time (ms, includes waits)</th><td id="asqm-command-time" colspan="3">—</td></tr>
                    <tr><th>Commands/s by type (session average)</th><td id="asqm-command-rates" colspan="3">—</td></tr>
                    <tr><th>Snapshot interval (s)</th><td id="asqm-snapshot">—</td><th>Native commands/s</th><td id="asqm-native-calls">—</td></tr>
                    <tr id="asqm-detail-observation" hidden><th>Full / idle / light samples</th><td id="asqm-observation-counts">—</td><th>Telemetry-only share</th><td id="asqm-observation-share">—</td></tr>
                    <tr id="asqm-detail-capacity"><th>Observed loaded throughput P90 (DL / UL)</th><td id="asqm-capacity" colspan="3">—</td></tr>
                    <tr id="asqm-detail-sustained"><th>Recent sustained throughput (DL / UL Mbps)</th><td id="asqm-sustained">—</td><th>Evidence age (DL / UL s)</th><td id="asqm-capacity-age">—</td></tr>
                    <tr id="asqm-detail-sustained-peak"><th>Best sustained throughput, 15 min (DL / UL Mbps)</th><td id="asqm-sustained-peak">—</td><th>Evidence windows (DL / UL)</th><td id="asqm-capacity-count">—</td></tr>
                    <tr id="asqm-detail-queue"><th>Queued packets (DL / UL)</th><td id="asqm-queued">—</td><th>Scheduler drops / last interval (DL / UL)</th><td id="asqm-drops">—</td></tr>
                    <tr id="asqm-detail-decline"><th>Sustained throughput decline (DL / UL)</th><td id="asqm-decline" colspan="3">—</td></tr>
                    <tr id="asqm-detail-scale"><th>Increase step scale (DL / UL)</th><td id="asqm-increase-scale">—</td><th>Completed worker quorum interruptions</th><td id="asqm-quorum-episodes">—</td></tr>
                    <tr id="asqm-detail-reg-writes"><th>Verified writes (DL / UL)</th><td id="asqm-regulation-writes" colspan="3">—</td></tr>
                    <tr id="asqm-detail-reg-outcomes"><th>Observed regulation outcomes (DL / UL)</th><td id="asqm-regulation-outcomes" colspan="3">—</td></tr>
                    <tr><th>WAN observations, 24h</th><td id="asqm-availability-day" colspan="3">—</td></tr>
                    <tr><th>WAN observations, 7 days</th><td id="asqm-availability-week" colspan="3">—</td></tr>
                    <tr id="asqm-detail-p90"><th>Excess RTT P90 (10 / 30 / 120 s)</th><td id="asqm-p90" colspan="3">—</td></tr>
                </tbody>
            </table></div>
            <p class="text-muted">Counters and timing depend on the runtime. Missing metrics are not zero. ICMP non-response covers recorded samples, not total WAN availability. Observed throughput is not physical line capacity.</p>
                    </div>
        </details>
        <details id="asqm-advanced" class="asqm-disclosure"><summary>Advanced graphs and history</summary>
            <div class="asqm-disclosure-body">
        <p class="text-muted">Additional diagnostics do not change the main connection charts.</p>
        <div class="asqm-grid">
            <div class="col-md-6" id="asqm-cost-cpu-panel" hidden><div class="asqm-card">
                <h4>Interval CPU (%)</h4><p>Broker and reaped children, percent of one core. Dashed line marks the 5% test budget.</p>
                <p class="text-muted" id="asqm-cost-cpu-summary" hidden></p>
                <svg class="asqm-graph" id="asqm-cost-cpu-chart" viewBox="0 0 720 210" role="img" aria-label="Interval CPU" tabindex="0" aria-describedby="asqm-chart-help asqm-cost-cpu-chart-inspect"></svg>
                <div id="asqm-cost-cpu-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-cost-payload-panel" hidden><div class="asqm-card">
                <h4>Broker file writes (MiB/h)</h4><p>Atomic JSON and recent history over measured time. Excludes logs, supervisor and storage overhead.</p>
                <svg class="asqm-graph" id="asqm-cost-payload-chart" viewBox="0 0 720 210" role="img" aria-label="Broker file writes" tabindex="0" aria-describedby="asqm-chart-help asqm-cost-payload-chart-inspect"></svg>
                <div id="asqm-cost-payload-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-cost-peak-panel" hidden><div class="asqm-card">
                <h4>Broker peak RSS (MiB)</h4><p>High-water mark since broker startup</p>
                <svg class="asqm-graph" id="asqm-cost-peak-chart" viewBox="0 0 720 210" role="img" aria-label="Broker peak RSS" tabindex="0" aria-describedby="asqm-chart-help asqm-cost-peak-chart-inspect"></svg>
                <div id="asqm-cost-peak-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-volume-panel" hidden><div class="asqm-card">
                <h4>Recorded payload (MiB)</h4><p>Broker JSON and history per recorded bucket. Partial buckets include only measured bytes.</p>
                <svg class="asqm-graph" id="asqm-volume-chart" viewBox="0 0 720 210" role="img" aria-label="Recorded payload" tabindex="0" aria-describedby="asqm-chart-help asqm-volume-chart-inspect"></svg>
                <div id="asqm-volume-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-block-panel" hidden><div class="asqm-card">
                <h4>Block I/O per minute</h4><p>Broker and reaped children · OS accounting units · excludes supervisor</p>
                <p><span style="color:#428bca">■ Input</span> · <span style="color:#18a999">■ Output</span></p>
                <svg class="asqm-graph" id="asqm-block-chart" viewBox="0 0 720 210" role="img" aria-label="Block I/O per minute" tabindex="0" aria-describedby="asqm-chart-help asqm-block-chart-inspect"></svg>
                <div id="asqm-block-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-rounds-panel" hidden><div class="asqm-card">
                <h4>Native measurement rounds</h4><p>Per measured minute · gaps are unknown</p>
                <p><span style="color:#428bca">■ All rounds</span> · <span style="color:#18a999">■ Load rounds</span></p>
                <svg class="asqm-graph" id="asqm-rounds-chart" viewBox="0 0 720 210" role="img" aria-label="Native measurement rounds" tabindex="0" aria-describedby="asqm-chart-help asqm-rounds-chart-inspect"></svg>
                <div id="asqm-rounds-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-rules-panel" hidden><div class="asqm-card">
                <h4>Native IPFW reads</h4><p>Per measured minute · gaps are unknown</p>
                <p><span style="color:#428bca">■ Rule reads</span> · <span style="color:#18a999">■ Fast shaper reads</span></p>
                <svg class="asqm-graph" id="asqm-rules-chart" viewBox="0 0 720 210" role="img" aria-label="Native IPFW reads" tabindex="0" aria-describedby="asqm-chart-help asqm-rules-chart-inspect"></svg>
                <div id="asqm-rules-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-commands-panel" hidden><div class="asqm-card">
                <h4>Route and IPFW commands per second</h4><p>Measured CLI invocations divided by observed time. Native calls are excluded. Gaps indicate missing counters.</p>
                <p><span style="color:#428bca">■ route</span> · <span style="color:#18a999">■ ipfw</span></p>
                <svg class="asqm-graph" id="asqm-commands-chart" viewBox="0 0 720 210" role="img" aria-label="Route and IPFW commands per second" tabindex="0" aria-describedby="asqm-chart-help asqm-commands-chart-inspect"></svg>
                <div id="asqm-commands-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-wan-cli-panel" hidden><div class="asqm-card">
                <h4>WAN interface commands per second</h4><p>Interface and traffic counter checks. Earlier versions leave gaps.</p>
                <p><span style="color:#428bca">■ ifconfig</span> · <span style="color:#18a999">■ netstat</span></p>
                <svg class="asqm-graph" id="asqm-wan-cli-chart" viewBox="0 0 720 210" role="img" aria-label="WAN interface commands per second" tabindex="0" aria-describedby="asqm-chart-help asqm-wan-cli-chart-inspect"></svg>
                <div id="asqm-wan-cli-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-cli-total-panel" hidden><div class="asqm-card">
                <h4>CLI commands per second</h4><p>Total includes ping, route, ipfw, ifconfig and netstat. Gaps indicate incomplete coverage.</p>
                <p><span style="color:#428bca">■ All CLI</span> · <span style="color:#18a999">■ ping</span></p>
                <p class="text-muted" id="asqm-cli-total-summary" hidden></p>
                <svg class="asqm-graph" id="asqm-cli-total-chart" viewBox="0 0 720 210" role="img" aria-label="CLI commands per second" tabindex="0" aria-describedby="asqm-chart-help asqm-cli-total-chart-inspect"></svg>
                <div id="asqm-cli-total-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-probe-share-panel" hidden><div class="asqm-card">
                <h4>ICMP probe mix (%)</h4><p>Native sends and CLI ping invocations per measured window. Gaps indicate missing counts or no attempts.</p>
                <p><span style="color:#428bca">■ Native</span> · <span style="color:#18a999">■ CLI</span></p>
                <svg class="asqm-graph" id="asqm-probe-share-chart" viewBox="0 0 720 210" role="img" aria-label="ICMP probe mix (%)" tabindex="0" aria-describedby="asqm-chart-help asqm-probe-share-chart-inspect"></svg>
                <div id="asqm-probe-share-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-probe-rate-panel" hidden><div class="asqm-card">
                <h4>ICMP activity per second</h4><p>Native sends and ping invocations divided by measured time. Zero indicates no recorded attempts.</p>
                <p><span style="color:#428bca">■ Native sends</span> · <span style="color:#18a999">■ ping</span></p>
                <svg class="asqm-graph" id="asqm-probe-rate-chart" viewBox="0 0 720 210" role="img" aria-label="ICMP activity per second" tabindex="0" aria-describedby="asqm-chart-help asqm-probe-rate-chart-inspect"></svg>
                <div id="asqm-probe-rate-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-returns-panel" hidden><div class="asqm-card">
                <h4>Native fallback and recovery</h4><p>Events per measured window · gaps are unknown</p>
                <p><span style="color:#428bca">■ Fallback</span> · <span style="color:#18a999">■ Recovery</span></p>
                <svg class="asqm-graph" id="asqm-returns-chart" viewBox="0 0 720 210" role="img" aria-label="Native fallback and recovery" tabindex="0" aria-describedby="asqm-chart-help asqm-returns-chart-inspect"></svg>
                <div id="asqm-returns-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-fast-share-panel" hidden><div class="asqm-card">
                <h4>Fast shaper reads (%)</h4><p>Share of native rule reads using the fast path. Gaps indicate missing or zero rule volume.</p>
                <svg class="asqm-graph" id="asqm-fast-share-chart" viewBox="0 0 720 210" role="img" aria-label="Fast shaper reads (%)" tabindex="0" aria-describedby="asqm-chart-help asqm-fast-share-chart-inspect"></svg>
                <div id="asqm-fast-share-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-cli-share-panel" hidden><div class="asqm-card">
                <h4>IPFW and netstat share (%)</h4><p>Combined share of external commands by count. Missing or zero totals leave a gap.</p>
                <svg class="asqm-graph" id="asqm-cli-share-chart" viewBox="0 0 720 210" role="img" aria-label="IPFW and netstat share (%)" tabindex="0" aria-describedby="asqm-chart-help asqm-cli-share-chart-inspect"></svg>
                <div id="asqm-cli-share-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-adapter-panel" hidden><div class="asqm-card">
                <h4>Selected adapter CPU (% of one core)</h4>
                <p>Broker thread only, excluding child processes and waits</p>
                <p><span style="color:#428bca">■ Route</span> · <span style="color:#18a999">■ Shaper</span> · <span style="color:#dc8350">■ Echo</span></p>
                <svg class="asqm-graph" id="asqm-adapter-chart" viewBox="0 0 720 210" role="img" aria-label="Adapter CPU" tabindex="0" aria-describedby="asqm-chart-help asqm-adapter-chart-inspect"></svg>
                <div id="asqm-adapter-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-cpu-panel" hidden><div class="asqm-card">
                <h4>Measurement CPU (% of one core)</h4><p>Average since measurement process startup, including reaped child processes</p>
                <svg class="asqm-graph" id="asqm-cpu-chart" viewBox="0 0 720 210" role="img" aria-label="Measurement CPU average" tabindex="0" aria-describedby="asqm-chart-help asqm-cpu-chart-inspect"></svg><div id="asqm-cpu-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div>
            </div></div>
            <div class="col-md-6" id="asqm-loss-panel" hidden><div class="asqm-card"><h4>ICMP non-response (%)</h4><p>Up to 120 recorded measurement cycles; outages without samples are not counted.</p><svg class="asqm-graph" id="asqm-loss-chart" viewBox="0 0 720 210" role="img" aria-label="ICMP non-response history" tabindex="0" aria-describedby="asqm-chart-help asqm-loss-chart-inspect"></svg><div id="asqm-loss-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div></div></div>
            <div class="col-md-6" id="asqm-variation-panel" hidden><div class="asqm-card"><h4>RTT variation (ms)</h4><p>Median absolute successive RTT difference</p><svg class="asqm-graph" id="asqm-variation-chart" viewBox="0 0 720 210" role="img" aria-label="RTT variation history" tabindex="0" aria-describedby="asqm-chart-help asqm-variation-chart-inspect"></svg><div id="asqm-variation-chart-inspect" class="asqm-chart-inspect" aria-live="off"></div></div></div>
        </div>
        <section id="asqm-release-costs" class="asqm-card" aria-labelledby="asqm-release-heading" hidden>
            <h4 id="asqm-release-heading">Recent performance by version</h4>
            <p class="text-muted">Each column starts at zero and scales to its highest average. CPU uses one core. Payload covers broker JSON and history. Workloads and measured time may differ.</p>
            <div id="asqm-release-rows"></div>
        </section>
        <p id="asqm-day-bytes" class="text-muted" hidden></p>
        <p id="asqm-advanced-empty" class="text-muted" hidden>No advanced measurements in this range. Earlier samples may not include these metrics.</p>
        <div class="table-responsive asqm-scroll">
            <table class="table table-condensed table-striped">
                <thead><tr><th>Time</th><th>DL limit</th><th>UL limit</th><th>DL traffic (last)</th><th>UL traffic (last)</th><th>DL peak</th><th>UL peak</th><th>Excess RTT (ms)</th><th>Probe quorum</th></tr></thead>
                <tbody id="asqm-history"></tbody>
            </table>
        </div>
                    </div>
        </details>
        <p class="text-muted">Live measurements are read-only. Settings and service actions are on the Settings page.</p>
    </div>
</div>
<div class="clearfix"></div>
<script>
$(function () {
    "use strict";
    var timer, disposed = false, inflight = false, lastRows = [], historyAvailable = false;
    var intervals = [5,10,15,30,60,120], ranges = [15,60,120,1440,10080,43200];
    function rangeName(){return range===1440?"day":range===10080?"week":range===43200?"month":"recent";}
    function rangeStep(){return range===1440?900:range>1440?3600:60;}
    var loadedRange=null, historyAt=null, liveSupported=true;
    function autoRefresh(){refresh(true);}
    // Keep an explicit manual refresh and range changes authoritative.
    function visible(){return document.hidden!==true;}
    function preference(key, fallback, allowed) {
        try {
            var value = JSON.parse(localStorage.getItem("adaptivesqm."+key));
            return allowed.indexOf(value) >= 0 ? value : fallback;
        } catch (e) { return fallback; }
    }
    function store(key, value) {
        try { localStorage.setItem("adaptivesqm."+key,JSON.stringify(value)); } catch (e) {}
    }
    var auto = preference("auto",true,[true,false]);
    var interval = preference("interval",15,intervals);
    var range = preference("range",120,ranges);
    $("#asqm-auto").prop("checked",auto);
    $("#asqm-interval").val(String(interval));
    $("#asqm-range").val(String(range));
    $("#asqm-interval,#asqm-range").selectpicker("refresh");
    function numeric(v) {
        return typeof v === "number" && Number.isFinite(v);
    }
    function fmt(v) {
        return numeric(v) ? v.toFixed(2) : "—";
    }
    function at(v) {
        return numeric(v) && Math.abs(v) <= 8640000000000 ? new Date(v * 1000).toLocaleString(undefined,{hourCycle:"h23",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"}) : "—";
    }
    function val(row, field, idx) {
        return row && Array.isArray(row[field]) ? fmt(row[field][idx]) : "—";
    }
    function svgElement(tag, attrs, text) {
        var e = document.createElementNS("http://www.w3.org/2000/svg", tag);
        Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); });
        if (text !== undefined) { e.textContent = text; }
        return e;
    }
    var plotLeft=92, plotRight=698;
    function axisTime(t,includeDate){
        var d=new Date(t*1000);
        var clock=d.toLocaleTimeString(undefined,{hourCycle:"h23",hour:"2-digit",minute:"2-digit"});
        return includeDate?d.toLocaleDateString(undefined,{month:"short",day:"numeric"})+" · "+clock:clock;
    }
    function axisRate(v){
        if(v===0){return "0";}
        if(v>=100000){return v.toExponential(1);}
        if(v<0.01){return v.toPrecision(1);}
        return String(Number(v.toFixed(v>=1000?0:v>=100?1:2)));
    }
    var inspections=Object.create(null);
    var linkedCharts=["asqm-down-chart","asqm-up-chart","asqm-chart"];
    var costCharts=["asqm-cost-cpu-chart","asqm-cost-payload-chart","asqm-cost-peak-chart",
                    "asqm-volume-chart","asqm-commands-chart","asqm-wan-cli-chart","asqm-cli-total-chart","asqm-fast-share-chart","asqm-cli-share-chart","asqm-adapter-chart","asqm-block-chart"];
    var probeCharts=["asqm-probe-rate-chart","asqm-probe-share-chart","asqm-returns-chart","asqm-loss-chart","asqm-variation-chart"];
    function linkedGroup(id){
        if(probeCharts.indexOf(id)>=0){return probeCharts;}
        return linkedCharts.indexOf(id)>=0?linkedCharts:costCharts.indexOf(id)>=0?costCharts:[id];
    }
    function clearInspection(id,announce) {
        var state=inspections[id];
        if(state){state.selected=null;if(state.cursor){state.cursor.setAttribute("visibility","hidden");}}
        $("#"+id+"-inspect").attr("aria-live",announce?"polite":"off").text("");
    }
    var stampOptions={year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",
                      second:"2-digit",hourCycle:"h23",timeZoneName:"short"};
    var stampFormats=[];
    function recordedTime(seconds){
        var stamp=new Date(seconds*1000), precise=stamp.getMilliseconds()?1:0;
        if(!stampFormats[precise]){
            stampFormats[precise]=new Intl.DateTimeFormat(undefined,
                precise?Object.assign({},stampOptions,{fractionalSecondDigits:3}):stampOptions);
        }
        return stampFormats[precise].format(stamp);
    }
    function inspect(id,index,announce) {
        var state=inspections[id];
        if(!state || !state.cursor || index<0 || index>=state.points.length){clearInspection(id,announce);return;}
        var row=state.points[index];
        // Pointer events can outnumber recorded timestamps by orders of
        // magnitude. Do not reformat identical values or mutate the DOM.
        if(state.selected===row.updated_at && state.announced===announce){return;}
        state.selected=row.updated_at;
        state.announced=announce;
        var pos=state.x(row.updated_at);
        state.cursor.setAttribute("x1",pos);
        state.cursor.setAttribute("x2",pos);
        state.cursor.setAttribute("visibility","visible");
        var fields=["Recorded "+recordedTime(row.updated_at)];
        if(numeric(row.bucket_start) && row.bucket_start>=0 && row.bucket_start<=row.updated_at){
            fields.push("Window starts "+at(row.bucket_start));
        }
        state.series.forEach(function(line){
            var value=line.get(row);
            var name=typeof line.label==="function"?line.label(row):line.label;
            fields.push(name+": "+(numeric(value)&&value>=0?String(value)+" "+line.unit:"—"));
        });
        $("#"+id+"-inspect").attr("aria-live",announce?"polite":"off").text(fields.join(" · "));
    }
    function nearest(points,t) {
        var lo=0,hi=points.length;
        while(lo<hi){var m=(lo+hi)>>1;if(points[m].updated_at<t){lo=m+1;}else{hi=m;}}
        if(lo===0){return 0;}
        if(lo===points.length){return lo-1;}
        return t-points[lo-1].updated_at<=points[lo].updated_at-t?lo-1:lo;
    }
    function clearLinked(id,announce){
        linkedGroup(id).forEach(function(other){clearInspection(other,announce&&other===id);});
    }
    function inspectLinked(id,index,announce){
        var state=inspections[id];
        if(!state||index<0||index>=state.points.length){clearLinked(id,announce);return;}
        var t=state.points[index].updated_at;
        linkedGroup(id).forEach(function(other){
            var target=inspections[other];
            if(!target||!target.points.length){clearInspection(other,false);return;}
            var i=nearest(target.points,t);
            // No interpolation or substitution when a graph lacks this time.
            if(target.points[i].updated_at!==t){clearInspection(other,false);return;}
            inspect(other,i,announce&&other===id);
        });
    }
    function pointAtPointer(id,event) {
        var state=inspections[id],svg=document.getElementById(id),e=event.originalEvent||event;
        if(!state || !state.points.length || !numeric(e.clientX) || !numeric(e.clientY)){return;}
        // Default SVG preserveAspectRatio is xMidYMid meet. Account for
        // letterboxing on narrow cards and the max-height CSS constraint.
        var rect=svg.getBoundingClientRect(),scale=Math.min(rect.width/720,rect.height/210);
        if(!numeric(scale)||scale<=0){clearLinked(id,false);return;}
        var px=(e.clientX-rect.left-(rect.width-720*scale)/2)/scale;
        var py=(e.clientY-rect.top-(rect.height-210*scale)/2)/scale;
        if(px<plotLeft||px>plotRight||py<25||py>175){clearLinked(id,false);return;}
        var t=state.start+(px-plotLeft)/(plotRight-plotLeft)*(state.end-state.start),i=nearest(state.points,t);
        // Do not report a distant point as a measurement in an empty interval.
        if(Math.abs(state.points[i].updated_at-t)>state.step/2){clearLinked(id,false);return;}
        inspectLinked(id,i,false);
    }
    function bindInspection(id) {
        $("#"+id).on("pointermove",function(e){if((e.originalEvent||e).pointerType!=="touch"){pointAtPointer(id,e);}})
            .on("pointerdown",function(e){pointAtPointer(id,e);})
            .on("pointerleave",function(e){if((e.originalEvent||e).pointerType!=="touch"){clearLinked(id,false);}})
            .on("pointercancel",function(){clearLinked(id,false);})
            .on("blur",function(){clearLinked(id,false);})
            .on("keydown",function(e){
                var state=inspections[id],key=e.key;
                if(key==="Escape"){e.preventDefault();clearLinked(id,true);return;}
                if(!state||!state.points.length||["ArrowLeft","ArrowRight","Home","End"].indexOf(key)<0){return;}
                e.preventDefault();
                var i=state.selected===null?state.points.length-1:nearest(state.points,state.selected);
                if(key==="Home"){i=0;}else if(key==="End"){i=state.points.length-1;}
                else if(state.selected!==null){i=Math.max(0,Math.min(state.points.length-1,i+(key==="ArrowLeft"?-1:1)));}
                inspectLinked(id,i,true);
            });
    }
    function draw(id, rows, series) {
        var svg = document.getElementById(id),old=inspections[id];
        var selected=old&&old.range===range?old.selected:null;
        while (svg.firstChild) { svg.removeChild(svg.firstChild); }
        // history() validates, clips, deduplicates and sorts once per render.
        var end = chartEnd, start = end-range*60, points=rows;
        // Fit available data inside the chosen range, rather than leaving a large blank area.
        if(points.length){start=Math.max(start,Math.min(points[0].updated_at,end-60));}
        function x(t) { return plotLeft+(t-start)/(end-start)*(plotRight-plotLeft); }
        var ymax = 1, seen = false;
        // Evaluate each series once. Discard these arrays after rendering,
        // keeping original rows for exact keyboard and pointer inspection.
        var values=series.map(function (line) {
            return points.map(function (r) {
                var v=line.get(r);
                if (numeric(v) && v>=0) { ymax=Math.max(ymax,v); seen=true; }
                return v;
            });
        });
        if (!seen) {
            delete inspections[id];
            clearInspection(id,false);
            svg.appendChild(svgElement("text",{x:360,y:105,"text-anchor":"middle",fill:"currentColor","font-size":21},"No measurements in selected range"));
            return;
        }
        function y(v) { return 175-v/ymax*150; }
        if(id==="asqm-cost-cpu-chart"){
            ymax=Math.max(5.5,ymax);
            svg.appendChild(svgElement("line",{x1:plotLeft,x2:plotRight,y1:y(5),y2:y(5),
                stroke:"#d99030","stroke-dasharray":"6 4","aria-hidden":"true"}));
        }
        [0,0.5,1].forEach(function (fraction) {
            var h=y(ymax*fraction);
            svg.appendChild(svgElement("line",{x1:plotLeft,x2:plotRight,y1:h,y2:h,stroke:"currentColor","stroke-opacity":"0.18"}));
            svg.appendChild(svgElement("text",{x:plotLeft-9,y:h+6,"text-anchor":"end",fill:"currentColor","font-size":21},axisRate(ymax*fraction)));
        });
        var coords=points.map(function(r){return x(r.updated_at).toFixed(2);});
        series.forEach(function (line,index) {
            var prev=null, segments=[], dots=[], dense=points.length>64;
            // Collapse only horizontal runs with exactly equal values.
            // Keep each endpoint, both sides of every gap and every spike.
            var lastValue=null,flat=false;
            points.forEach(function (r,i) {
                var v=values[index][i];
                if (!numeric(v) || v<0 || r.updated_at<start || r.updated_at>end) { prev=null; return; }
                var connected=prev && adjacentWindow(prev,r);
                var xy=coords[i]+" "+y(v).toFixed(2);
                var repeat=dense && connected && v===lastValue;
                if(repeat && flat){
                    segments[segments.length-1]="L"+xy;
                    dots[dots.length-1]="M"+xy+"h0";
                }else{
                    segments.push((connected?"L":"M")+xy);
                    if(dense){
                        dots.push("M"+xy+"h0");
                    }else{
                        dots.push(svgElement("circle",{cx:x(r.updated_at),cy:y(v),r:2.4,fill:line.color}));
                    }
                }
                flat=repeat;
                lastValue=v;
                prev=r;
            });
            if(segments.length){svg.appendChild(svgElement("path",{d:segments.join(" "),fill:"none",stroke:line.color,"stroke-width":2}));}
            if(dense && dots.length){
                svg.appendChild(svgElement("path",{d:dots.join(" "),fill:"none",stroke:line.color,
                    "stroke-linecap":"round","stroke-width":4.8}));
            }else{dots.forEach(function(dot){svg.appendChild(dot);});}
        });
        var dates=new Date(start*1000).toDateString()!==new Date(end*1000).toDateString();
        svg.appendChild(svgElement("text",{x:plotLeft,y:204,fill:"currentColor","font-size":21},axisTime(start,dates)));
        svg.appendChild(svgElement("text",{x:plotRight,y:204,fill:"currentColor","font-size":21,"text-anchor":"end"},axisTime(end,dates)));
        var cursor=svgElement("line",{x1:plotLeft,x2:plotLeft,y1:25,y2:175,stroke:"currentColor","stroke-width":1.5,
            "stroke-dasharray":"4 3",visibility:"hidden","pointer-events":"none"});
        svg.appendChild(cursor);
        inspections[id]={points:points,series:series,x:x,start:start,end:end,step:rangeStep(),range:range,cursor:cursor,selected:null};
        if(selected!==null && points.length && points[nearest(points,selected)].updated_at===selected){
            inspect(id,nearest(points,selected),false);
        }else{clearInspection(id,false);}
    }
    function item(row,key,i) { return Array.isArray(row[key]) ? row[key][i] : null; }
    function advancedOpen(){return document.getElementById("asqm-advanced").open===true;}
    function rateChart(id,rows,i) {
        var series=[{color:"#428bca",label:function(r){return r.aggregate?"Average traffic":"Last traffic";},unit:"Mbit/s",get:function(r){return r.aggregate ? item(r.aggregate,"traffic_mean_mbps",i) : item(r,"traffic_mbps",i);}},
                      {color:"#38a89d",label:"Peak",unit:"Mbit/s",get:function(r){return r.aggregate ? item(r.aggregate,"traffic_peak_mbps",i) : null;}},
                      {color:"#dc963c",label:"Limit",unit:"Mbit/s",get:function(r){return item(r,"limit_mbps",i);}}];
        draw(id,rows,series);
    }
    function elapsed(seconds) {
        if(!numeric(seconds) || seconds<0){return "—";}
        if(seconds<60){return Math.floor(seconds)+" s";}
        var minutes=Math.floor(seconds/60), hours=Math.floor(minutes/60);
        return hours?hours+" h "+minutes%60+" min":minutes+" min";
    }
    function regulation(sample,sup) {
        if(sup && sup.degraded===true){return ["Regulation paused","warning"];}
        if(sup && sup.phase==="waiting_wan"){return ["Waiting for WAN","warning"];}
        if(sup && sup.phase==="starting"){return ["Starting","info"];}
        if(!sample){return ["No fresh sample","default"];}
        if(sample.mode==="observe"){return ["Monitoring only","info"];}
        if(sample.probe_quorum!==true){return ["Check probe quorum","warning"];}
        if(sample.baseline_ready!==true){return ["Calibrating","info"];}
        if(sample.native_issue){return ["Check diagnostics","warning"];}
        if(sample.mode==="apply_service" && sup && sup.phase==="running" && sup.degraded===false){
            return ["Regulation active","success"];
        }
        return ["Regulation unconfirmed","default"];
    }
    function beta(data) {
        var build=data && data.beta_build;
        var valid=typeof build==="string" && /^[a-f0-9]{12}$/.test(build);
        $("#asqm-beta").prop("hidden",!valid);
        var s=valid && data.available===true && data.sample;
        $("#asqm-session").prop("hidden",!s);
        var d=(s && s.diagnostics) || {}, n=d.native_light || {};
        var seconds=d.worker_elapsed_seconds;
        var timed=numeric(seconds) && seconds>0;
        function count(v){return Number.isSafeInteger(v) && v>=0;}
        var rate=timed && count(d.samples_total)?60*d.samples_total/seconds:null;
        var cpu=numeric(d.cpu_core_fraction) && d.cpu_core_fraction>=0?100*d.cpu_core_fraction:null;
        var review=[];
        if(s){
            if(s.probe_quorum!==true){review.push("probe quorum missing");}
            if(s.native_issue || n.state!=="active"){review.push("native path unavailable");}
            if(count(n.fallbacks) && n.fallbacks>0){review.push("check fallback history");}
            if(!timed || !numeric(rate) || !numeric(cpu) || !count(n.fallbacks)){review.push("incomplete metrics");}
            if(timed && seconds>=60 && numeric(rate) && rate<50){review.push("below 50 samples/min");}
            if(timed && seconds>=60 && numeric(cpu) && cpu>5){review.push("CPU above 5%");}
        }
        var badge=regulation(s,data && data.supervisor);
        $("#asqm-regulation").attr("class","label label-"+badge[1]).text(valid?badge[0]:"");
        $("#asqm-beta-build").text(valid?"Build "+build:"");
        $("#asqm-beta-state").attr("class","label "+(!s?"label-default":review.length?"label-warning":
            s.baseline_ready!==true || seconds<60?"label-info":"label-default")).text(!s?"No fresh sample":review.length?"Review":
            s.baseline_ready!==true?"Calibrating":"Collecting");
        $("#asqm-beta-hours").text(timed?elapsed(seconds):"—");
        $("#asqm-beta-rate").text(fmt(rate));
        $("#asqm-beta-cpu").text(numeric(cpu)?fmt(cpu)+"%":"—");
        $("#asqm-beta-rounds").text(count(n.rounds)?String(n.rounds):"—");
        $("#asqm-beta-fallbacks").text(count(n.fallbacks)?String(n.fallbacks):"—");
        $("#asqm-beta-writes").text(count(d.writes_total)?String(d.writes_total):"—");
        $("#asqm-beta-note").text(!s?"Showing recorded history only. Check service status and WAN readiness.":review.length?review.join(" · "):
            (seconds>=259200?"72 h reached. Review the SSH report.":
            seconds>=86400?"24 h reached. Continue to 72 h.":"First review at 24 h."));
    }
    function live(sample) {
        $("#asqm-live").prop("hidden",!sample);
        ["down","up"].forEach(function(side,i){
            var rate=sample && item(sample,"traffic_mbps",i), limit=sample && item(sample,"limit_mbps",i);
            var usable=numeric(rate) && rate>=0 && numeric(limit) && limit>0;
            $("#asqm-"+side+"-load").prop("hidden",!usable).prop("value",usable?Math.min(100,100*rate/limit):0);
        });
        $("#asqm-down-limit").text(val(sample,"limit_mbps",0));
        $("#asqm-up-limit").text(val(sample,"limit_mbps",1));
        $("#asqm-down-traffic").text(val(sample,"traffic_mbps",0));
        $("#asqm-up-traffic").text(val(sample,"traffic_mbps",1));
        $("#asqm-rtt").text(sample ? fmt(sample.excess_rtt_ms) : "—");
        $("#asqm-probes").text(sample && numeric(sample.probe_replies) ? sample.probe_replies : "—");
        $("#asqm-baseline").text(sample ? (sample.baseline_ready ? "Ready" : "Learning / unavailable") : "—");
        var profile=sample && sample.profile;
        var mode=sample && (sample.mode==="apply_service"?"Adaptive shaping":sample.mode==="observe"?"Observe only":null);
        $("#asqm-summary").text(sample ? [profile?profile.charAt(0).toUpperCase()+profile.slice(1):"Unknown profile",
            mode || "Unknown mode","Updated "+at(sample.updated_at)].join(" · ") : "");
        var memory=sample && sample.learned_advice;
        var reasons={exact_epoch_advice:"Previously verified",source_matched_advice:"Same WAN · Recheck required",
            missing:"No verified capacity saved yet.",unreadable:"Cannot read saved capacity.",invalid_schema:"Unsupported capacity record.",
            scope_changed:"Previous estimates do not match this configuration. Waiting for new measurements.",
            expired_or_out_of_bounds:"Previous estimates expired or exceed the configured range.",
            expired_or_invalidated:"Previous estimates are no longer valid."};
        var memoryOk=memory && Array.isArray(memory.target_mbps) && memory.target_mbps.length===2 &&
            memory.target_mbps.every(function(v){return v===null || (numeric(v) && v>0 && v<=2000);}) &&
            Object.prototype.hasOwnProperty.call(reasons,memory.reason) && typeof memory.writable==="boolean";
        var estimates=[], message="";
        if(memoryOk){
            memory.target_mbps.forEach(function(v,i){
                if(v!==null){estimates.push((i?"Upload ":"Download ")+fmt(v)+" Mbit/s");}
            });
            var present=memory.reason==="exact_epoch_advice" || memory.reason==="source_matched_advice";
            if(present===(estimates.length>0)){
                message=(present?estimates.join(" · ")+" · ":"")+reasons[memory.reason]+
                    (present?" · Advisory, not current limit":"")+(memory.writable?"":" · Saving unavailable");
            }
        }
        $("#asqm-memory").prop("hidden",!message);
        $("#asqm-learned").prop("hidden",!message).text(message);
        var obs=sample && sample.observation;
        var basis={full:"Latest sample: full shaper observation",
            idle:"Latest sample: idle telemetry · Limits are last verified rates",
            low_demand:"Latest sample: light-demand telemetry · Limits are last verified rates"};
        var obsOk=obs && Object.prototype.hasOwnProperty.call(basis,obs.last_kind) &&
            [obs.full_samples,obs.idle_samples,obs.low_demand_samples].every(function(v){return Number.isSafeInteger(v)&&v>=0;}) &&
            numeric(obs.telemetry_only_percent)&&obs.telemetry_only_percent>=0&&obs.telemetry_only_percent<=100;
        $("#asqm-limit-basis").prop("hidden",!obsOk).text(obsOk?basis[obs.last_kind]:"");
        $("#asqm-detail-observation").prop("hidden",!obsOk);
        $("#asqm-observation-counts").text(obsOk?[obs.full_samples,obs.idle_samples,obs.low_demand_samples].join(" / "):"—");
        $("#asqm-observation-share").text(obsOk?fmt(obs.telemetry_only_percent)+"%":"—");
        var d=sample && sample.diagnostics || {};
        $("#asqm-no-reply").text(sample && numeric(sample.probe_no_reply_pct) ? fmt(sample.probe_no_reply_pct)+"%" : "—");
        $("#asqm-attempts").text(sample && numeric(sample.probe_attempts) ? sample.probe_attempts+" probe attempts in window" : "No window data");
        $("#asqm-probe-quality").text(!sample || typeof sample.probe_increase_allowed !== "boolean" ? "Increase guard: unavailable" : (sample.probe_increase_allowed ? "Increase guard: eligible" : "Increase guard: holding"));
        $("#asqm-variation").text(sample && numeric(sample.rtt_variation_ms) ? fmt(sample.rtt_variation_ms)+" ms" : "—");
        $("#asqm-cpu").text(numeric(d.cpu_core_fraction) ? fmt(d.cpu_core_fraction*100)+"%" : "—");
        $("#asqm-ipfw").text(fmt(d.ipfw_calls_per_second));
        $("#asqm-native-calls").text(fmt(d.native_calls_per_second));
        var rates=d.command_rates, names=["ping","netstat","route","ifconfig","ipfw"];
        $("#asqm-command-rates").text(rates && names.every(function(k){return numeric(rates[k]) && rates[k]>=0;}) ?
            names.map(function(k){return k+" "+fmt(rates[k]);}).join(" · ") : "—");
        var validRates=rates && names.every(function(k){return numeric(rates[k]) && rates[k]>=0;});
        var pair=validRates ? rates.route+rates.ipfw : 0;
        var total=validRates ? names.reduce(function(sum,k){return sum+rates[k];},0) : 0;
        $("#asqm-pair-minute").text(validRates ? fmt(pair*60) : "—");
        $("#asqm-pair-share").text(total>0 ? fmt(100*pair/total)+"%" : "—");
        var times=d.command_mean_ms;
        $("#asqm-command-time").text(times && names.some(function(k){return numeric(times[k]);}) ?
            names.map(function(k){return k+" "+fmt(times[k]);}).join(" · ") : "—");
        $("#asqm-elapsed").text(fmt(d.worker_elapsed_seconds));
        $("#asqm-samples").text(numeric(d.samples_total) ? d.samples_total : "—");
        $("#asqm-missed").text(numeric(d.missed_quorum_total) ? d.missed_quorum_total : "—");
        $("#asqm-gains").text(numeric(d.independently_confirmed_gains) ? d.independently_confirmed_gains : "—");
        $("#asqm-writes").text(numeric(d.writes_total) ? d.writes_total : "—");
        var writeParts=d.rate_writes && [d.rate_writes.sample,d.rate_writes.operating_resume,d.rate_writes.recovery_rollback];
        var partsOk=Array.isArray(writeParts) && writeParts.every(function(n){return Number.isSafeInteger(n) && n>=0;}) &&
            writeParts.reduce(function(a,b){return a+b;},0)===d.writes_total;
        var light=d.native_light;
        var validLight=light && ["cli","waiting","active","counter","echo","wan","setup","quorum"].indexOf(light.state)>=0 &&
            ["rounds","reads","checks","fallbacks"].every(function(k){return Number.isSafeInteger(light[k]) && light[k]>=0;});
        var loadOk=validLight && Number.isSafeInteger(light.load_rounds) && Number.isSafeInteger(light.route_sets) &&
            light.load_rounds>=0 && light.load_rounds<=light.rounds && light.route_sets>=2*light.load_rounds;
        var delegated=validLight && light.cli_echo_rounds!==undefined?light.cli_echo_rounds:0;
        var echoOk=validLight && Number.isSafeInteger(delegated) && delegated>=0 && delegated<=light.rounds && light.state!=="cli" && Number.isSafeInteger(light.echo_sent) &&
            Number.isSafeInteger(light.echo_matched) && light.echo_sent>=3*(light.rounds-delegated) &&
            light.echo_matched>=0 && light.echo_matched<=light.echo_sent;
        var transitionOk=echoOk && loadOk && Number.isSafeInteger(light.transition_rounds) &&
            light.transition_rounds>=0 && light.echo_sent>=3*(light.rounds-delegated+light.transition_rounds);
        $("#asqm-transition-detail").prop("hidden",!transitionOk);
        $("#asqm-transition-count").text(transitionOk?light.transition_rounds:"—");
        $("#asqm-echo-detail").prop("hidden",!echoOk);
        $("#asqm-echo-sent").text(echoOk?light.echo_sent:"—");
        $("#asqm-echo-matched").text(echoOk?light.echo_matched:"—");
        $("#asqm-echo-ratio-detail").prop("hidden",!echoOk || light.echo_sent===0);
        $("#asqm-echo-unmatched").text(echoOk && light.echo_sent ? light.echo_sent-light.echo_matched : "—");
        $("#asqm-echo-ratio").text(echoOk && light.echo_sent ? (100*light.echo_matched/light.echo_sent).toFixed(3)+"%" : "—");
        var shared=loadOk && light.light_shared_sets!==undefined ? light.light_shared_sets : 0;
        var pathOk=loadOk && Number.isSafeInteger(shared) && shared>=0 && Number.isSafeInteger(light.light_route_sets) && Number.isSafeInteger(light.light_cli_sets) &&
            light.light_cli_sets>=0 && light.light_cli_sets<=light.light_route_sets &&
            light.light_route_sets<=light.checks && shared+light.light_cli_sets<=light.light_route_sets &&
            light.light_route_sets<=3*(light.light_cli_sets+shared)+
                (Number.isSafeInteger(light.address_reads)?2*Math.max(0,light.light_cli_sets+shared-1):0);
        var addressOk=pathOk && Number.isSafeInteger(light.address_reads) && Number.isSafeInteger(light.address_references) &&
            light.address_references>=0 && light.address_references<=light.address_reads;
        var fusedOk=addressOk && Number.isSafeInteger(light.fused_reads) && light.fused_reads>=0 &&
            light.fused_reads<=Math.min(light.address_reads,light.reads);
        var longChecks=light && light.long_rule_checks!==undefined?light.long_rule_checks:0;
        var fastOk=fusedOk && Number.isSafeInteger(longChecks) && longChecks>=0 &&
            longChecks<=Math.max(0,light.rule_checks-1) && Number.isSafeInteger(light.rule_reads) && Number.isSafeInteger(light.rule_checks) &&
            light.rule_checks>=0 && light.rule_checks<=light.rule_reads && light.rule_reads<=10*light.rule_checks+
                Math.min(Number.isSafeInteger(light.shaper_fast_reads)?light.shaper_fast_reads:0,10*(Math.max(0,light.rule_checks-1)+longChecks)) &&
            Number.isSafeInteger(light.load_references) && light.load_references>=0 && light.load_references<=light.checks;
        var boundaries=fastOk && ["route_entries","route_exits","route_entry_checks","shaper_fast_reads"].every(function(k){
            return Number.isSafeInteger(light[k]) && light[k]>=0;
        }) && light.route_entry_checks<=light.route_entries && light.shaper_fast_reads<=light.rule_reads-light.rule_checks &&
            light.route_entries+light.route_exits+2*light.load_rounds<=light.route_sets;
        $("#asqm-coverage").prop("hidden",!boundaries);
        var sets=boundaries?light.route_entries+light.route_exits:0;
        $("#asqm-coverage-route").text(sets?fmt(100*(sets-light.route_entry_checks)/sets):"—");
        $("#asqm-coverage-shaper").text(boundaries && light.rule_reads?fmt(100*light.shaper_fast_reads/light.rule_reads):"—");
        $("#asqm-boundary-detail").prop("hidden",!boundaries);
        $("#asqm-boundary-saved").text(boundaries?3*(light.route_entries+light.route_exits-light.route_entry_checks):"—");
        $("#asqm-shaper-saved").text(boundaries?light.rule_reads-light.rule_checks+2*light.shaper_fast_reads:"—");
        var cpuFields=["route_cpu_us","shaper_cpu_us","echo_cpu_us"];
        var measured=boundaries && cpuFields.every(function(k){return Number.isSafeInteger(light[k]) && light[k]>=0;});
        var beats=d.publication && d.publication.heartbeat_replacements;
        var beatsOk=Number.isSafeInteger(beats) && beats>=0;
        $("#asqm-cost-detail").prop("hidden",!measured && !beatsOk);
        $("#asqm-cost-cpu").text(measured?cpuFields.map(function(k){return fmt(light[k]/1000);}).join(" / "):"—");
        $("#asqm-heartbeats").text(beatsOk?beats:"—");
        var refreshes=d.publication && d.publication.heartbeat_refreshes;
        var refreshOk=beatsOk && Number.isSafeInteger(refreshes) && refreshes>=0;
        var codecOk=echoOk && Number.isSafeInteger(light.echo_c_rounds) &&
            light.echo_c_rounds>=0 && 3*light.echo_c_rounds<=light.echo_sent;
        $("#asqm-codec-detail").prop("hidden",!codecOk && !refreshOk);
        var ioOk=codecOk && Number.isSafeInteger(light.echo_io_rounds) &&
            light.echo_io_rounds>=0 && light.echo_io_rounds<=light.echo_c_rounds;
        $("#asqm-echo-c").text(codecOk?light.echo_c_rounds+" / "+(ioOk?light.echo_io_rounds:"—"):"—");
        $("#asqm-beat-refresh").text(refreshOk?refreshes:"—");
        $("#asqm-fast-detail").prop("hidden",!fastOk);
        $("#asqm-fast-rules").text(fastOk?light.rule_reads+" / "+light.rule_checks:"—");
        $("#asqm-fast-refs").text(fastOk?light.load_references:"—");
        $("#asqm-fused-detail").prop("hidden",!fusedOk);
        $("#asqm-fused-reads").text(fusedOk?light.fused_reads:"—");
        $("#asqm-separate-reads").text(fusedOk?light.address_reads-light.fused_reads:"—");
        $("#asqm-address-detail").prop("hidden",!addressOk);
        $("#asqm-address-reads").text(addressOk?light.address_reads:"—");
        $("#asqm-address-refs").text(addressOk?light.address_references:"—");
        $("#asqm-light-path-detail").prop("hidden",!pathOk);
        $("#asqm-light-paths").text(pathOk?light.light_route_sets:"—");
        $("#asqm-light-cli").text(pathOk?light.light_cli_sets:"—");
        $("#asqm-load-detail").prop("hidden",!loadOk);
        $("#asqm-load-rounds").text(loadOk?light.load_rounds:"—");
        $("#asqm-route-sets").text(loadOk?light.route_sets:"—");
        $("#asqm-detail-native").prop("hidden",!validLight);
        var retryOk=validLight && ["retry_attempts","recoveries","retry_seconds","shaper_cli","echo_cli"].every(function(k){
            return Number.isSafeInteger(light[k]) && light[k]>=0;
        }) && light.retry_seconds<=900 && light.shaper_cli+light.echo_cli<=1 && light.recoveries<=light.retry_attempts;
        $("#asqm-retry-detail").prop("hidden",!retryOk);
        $("#asqm-retries").text(retryOk?light.retry_attempts+" / "+light.recoveries:"—");
        var waiting=retryOk && (light.shaper_cli || light.echo_cli || ["active","waiting"].indexOf(light.state)<0);
        var retryLabel=!retryOk?"—":waiting?
            (light.shaper_cli?"IPFW CLI":light.echo_cli?"ICMP CLI":"CLI")+" · "+(light.retry_seconds?"retry in ~"+light.retry_seconds+" s":"awaiting verification"):
            (light.state==="active"?"Active":"Waiting");
        var causes=["","WAN","interface index","WAN address","scope","route lookup","route identity",
            "CLI route parity","transition","counter bracket","IPFW","counter epoch","counter read",
            "counter parity","ICMP transport","probe quorum","ICMP","counters","multiple components"];
        if (retryOk && Number.isSafeInteger(light.retry_cause) && light.retry_cause>0 && light.retry_cause<causes.length) {
            var reason=causes[light.retry_cause];
            if (!waiting || !(light.shaper_cli && reason==="IPFW" || light.echo_cli && reason==="ICMP")) {
                retryLabel+=(waiting?" · cause: ":" · last fallback: ")+reason;
            }
        }
        $("#asqm-retry-status").text(retryLabel);
        $("#asqm-native-state").text(validLight?(["cli","waiting","active"].indexOf(light.state)>=0?light.state:"CLI fallback ("+light.state+")"):"—");
        $("#asqm-native-counts").text(validLight?[light.rounds,light.reads,light.checks,light.fallbacks].join(" / "):"—");
        var publication=d.publication;
        var pubOk=publication && Number.isSafeInteger(publication.metrics_replacements) &&
            publication.metrics_replacements>0 && publication.metrics_replacements<=d.samples_total;
        $("#asqm-detail-write-breakdown").prop("hidden",!partsOk && !pubOk);
        $("#asqm-write-breakdown").text(partsOk?writeParts.join(" / "):"—");
        var grouped=pubOk && Number.isSafeInteger(d.samples_total);
        var fileRate=grouped && beatsOk && Number.isFinite(d.worker_elapsed_seconds) && d.worker_elapsed_seconds>0;
        var sharedOk=addressOk && light.light_shared_sets!==undefined && shared+light.light_cli_sets<=light.address_references;
        $("#asqm-file-detail").prop("hidden",!fileRate && !sharedOk);
        $("#asqm-files-hour").text(fileRate?fmt(3600*(publication.metrics_replacements+beats)/d.worker_elapsed_seconds):"—");
        $("#asqm-shared-wan").text(sharedOk?shared:"—");
        var bytes=publication && publication.write_bytes;
        var sources=["metrics","heartbeat","recent","archive","other_atomic"];
        var byteOk=fileRate && bytes && sources.every(function(k){return Number.isSafeInteger(bytes[k]) && bytes[k]>=0;});
        var total=byteOk?sources.reduce(function(n,k){return n+bytes[k];},0):0;
        var biggest=total?sources.reduce(function(a,b){return bytes[a]>=bytes[b]?a:b;}):null;
        $("#asqm-byte-detail").prop("hidden",!byteOk);
        $("#asqm-byte-rate").text(byteOk?fmt(total*3600/1048576/d.worker_elapsed_seconds):"—");
        $("#asqm-byte-source").text(biggest?biggest+" ("+fmt(100*bytes[biggest]/total)+"%)":"—");
        var extraIo=pubOk && ["emit_bytes","supervisor_emit_bytes","supervisor_atomic_bytes"].every(function(k){
            return Number.isSafeInteger(publication[k]) && publication[k]>=0;
        });
        $("#asqm-extra-io").prop("hidden",!extraIo);
        $("#asqm-super-json").text(extraIo?fmt(publication.supervisor_atomic_bytes/1024):"—");
        $("#asqm-event-kib").text(extraIo?fmt(publication.emit_bytes/1024)+" / "+fmt(publication.supervisor_emit_bytes/1024):"—");
        var uptimeOk=Number.isFinite(d.worker_elapsed_seconds) && d.worker_elapsed_seconds>0;
        $("#asqm-session-detail").prop("hidden",!uptimeOk);
        $("#asqm-session-hours").text(uptimeOk?fmt(d.worker_elapsed_seconds/3600):"—");
        $("#asqm-session-retries").text(light && Number.isSafeInteger(light.fallbacks) && Number.isSafeInteger(light.recoveries)?
            light.fallbacks+" / "+light.recoveries:"—");
        var skipped=grouped ? d.samples_total-publication.metrics_replacements : 0;
        $("#asqm-publication-detail").prop("hidden",!grouped);
        $("#asqm-coalesced").text(grouped?skipped:"—");
        $("#asqm-coalesced-pct").text(grouped?fmt(100*skipped/d.samples_total)+"%":"—");
        $("#asqm-publication-count").text(pubOk?publication.metrics_replacements:"—");
        $("#asqm-snapshot").text(sample ? fmt(sample.snapshot_interval_seconds) : "—");
        $("#asqm-capacity").text(sample && Array.isArray(sample.observed_capacity_mbps) ? sample.observed_capacity_mbps.map(fmt).join(" / ") : "—");
        [["asqm-sustained","sustained_latest_mbps"],["asqm-capacity-age","sustained_age_seconds"],["asqm-sustained-peak","sustained_peak_15m_mbps"],["asqm-capacity-count","sustained_windows_15m"]].forEach(function(entry){
            $("#"+entry[0]).text(sample && Array.isArray(sample[entry[1]]) ? sample[entry[1]].map(fmt).join(" / ") : "—");
        });
        var queue=sample && sample.queue_stats;
        [["asqm-queued","queued_packets"],["asqm-drops","drop_delta"]].forEach(function(entry){
            $("#"+entry[0]).text(queue && Array.isArray(queue.directions) ? queue.directions.map(function(d){return fmt(d && d[entry[1]]);}).join(" / ") : "—");
        });
        $("#asqm-decline").text(sample && Array.isArray(sample.sustained_decline) ? sample.sustained_decline.map(function(v){return v===true ? "Lower" : v===false ? "Not detected" : "Unknown";}).join(" / ") : "—");
        $("#asqm-increase-scale").text(sample && Array.isArray(sample.increase_scale) ? sample.increase_scale.map(fmt).join(" / ") : "—");
        $("#asqm-quorum-episodes").text(sample && sample.quorum_episodes ? fmt(sample.quorum_episodes.completed) : "—");
        var reg=sample && sample.regulation_stats;
        function counts(group,key){
            var v=reg && reg[group] && reg[group][key];
            return Array.isArray(v) && v.length===2 && v.every(function(n){return numeric(n) && n>=0 && Number.isInteger(n);}) ? v.join(" / ") : "—";
        }
        $("#asqm-regulation-writes").text(reg ? "Increase "+counts("writes","increase")+" · Decrease "+counts("writes","decrease")+" · Rollback "+counts("writes","rollback") : "—");
        $("#asqm-regulation-outcomes").text(reg ? "Gain "+counts("probes","gain_observed")+" · Delay improved "+counts("feedback","delay_improved")+" · No clear delay gain "+counts("feedback","no_clear_delay_gain") : "—");
        $("#asqm-p90").text(sample && Array.isArray(sample.latency_p90_ms) ? sample.latency_p90_ms.map(fmt).join(" / ") : "—");
        // Availability, not truthiness: measured zero must remain visible.
        function hasNumbers(v){return Array.isArray(v) && v.some(numeric);}
        function hasNestedNumbers(v){
            return !!v && Object.keys(v).some(function(k){
                return numeric(v[k]) || hasNumbers(v[k]) ||
                    (v[k] && typeof v[k]==="object" && hasNestedNumbers(v[k]));
            });
        }
        function optional(id,available){$("#asqm-detail-"+id).prop("hidden",!available);}
        optional("missed",numeric(d.missed_quorum_total));
        optional("capacity",sample && hasNumbers(sample.observed_capacity_mbps));
        optional("sustained",sample && (hasNumbers(sample.sustained_latest_mbps)||hasNumbers(sample.sustained_age_seconds)));
        optional("sustained-peak",sample && (hasNumbers(sample.sustained_peak_15m_mbps)||hasNumbers(sample.sustained_windows_15m)));
        optional("queue",queue && Array.isArray(queue.directions) && queue.directions.some(function(q){return q && (numeric(q.queued_packets)||numeric(q.drop_delta));}));
        optional("decline",sample && Array.isArray(sample.sustained_decline) && sample.sustained_decline.some(function(v){return typeof v==="boolean";}));
        optional("scale",sample && (hasNumbers(sample.increase_scale) || (sample.quorum_episodes && numeric(sample.quorum_episodes.completed))));
        optional("reg-writes",reg && hasNestedNumbers(reg.writes));
        optional("reg-outcomes",reg && (hasNestedNumbers(reg.probes)||hasNestedNumbers(reg.feedback)));
        optional("p90",sample && hasNumbers(sample.latency_p90_ms));
        $("#asqm-health").text(sample ? (sample.probe_quorum ? "At last update: worker fresh — probe quorum available" : "At last update: worker fresh — probe quorum missing") : "Live measurements unavailable");
        if(sample && sample.native_issue){
            $("#asqm-health").text("Live measurements available · Native diagnostics rejected ("+sample.native_issue+")");
        }
    }
    function optionalChart(panel,id,rows,get,label,unit) {
        var present=rows.some(function(r){var v=get(r);return numeric(v) && v>=0;});
        $("#asqm-"+panel).prop("hidden",!present);
        if(present){draw(id,rows,[{color:"#428bca",get:get,label:label,unit:unit}]);}
        else{delete inspections[id];clearInspection(id,false);}
        return present;
    }
    function adjacentWindow(previous, current) {
        return current.updated_at>previous.updated_at && (range>120 ?
            numeric(previous.bucket_start) && numeric(current.bucket_start) &&
            current.bucket_start-previous.bucket_start===rangeStep() :
            current.updated_at-previous.updated_at<=120);
    }
    function historyLabel(rows) {
        var gaps=0, longest=0;
        for(var i=1;i<rows.length;i++){
            if(!adjacentWindow(rows[i-1],rows[i])){
                gaps++;
                longest=Math.max(longest,rows[i].updated_at-rows[i-1].updated_at);
            }
        }
        var label=rows.length+" windows · "+(rangeStep()/60)+" min nominal resolution";
        if(gaps){label+=" · Recording gaps: "+gaps+" · Longest interval between records: "+Math.round(longest)+" s";}
        return label;
    }
    function releaseCosts(groups) {
        var root=document.getElementById("asqm-release-rows");
        while(root.firstChild){root.removeChild(root.firstChild);}
        var rows=[], maxCpu=0, maxPayload=0, maxCalls=0;
        groups.forEach(function(g,version){
            if(g.seconds<60 || !Number.isSafeInteger(g.bytes) || !numeric(g.cpu)){return;}
            var cpu=g.cpu/g.seconds, payload=g.bytes*3600/1048576/g.seconds;
            var calls=g.cliSeconds>=60 && numeric(g.calls) ? g.calls/g.cliSeconds : null;
            if(!numeric(cpu) || !numeric(payload)){return;}
            maxCpu=Math.max(maxCpu,cpu);
            maxPayload=Math.max(maxPayload,payload);
            if(calls!==null){maxCalls=Math.max(maxCalls,calls);}
            rows.push({version:version,group:g,cpu:cpu,payload:payload,calls:calls});
        });
        var show=rows.length>=2 && rows.length<=4;
        $("#asqm-release-costs").prop("hidden",!show);
        if(!show){return;}
        function add(parent,tag,text){
            var e=document.createElement(tag);
            if(text!==undefined){e.textContent=text;}
            parent.appendChild(e);
            return e;
        }
        function bar(parent,label,value,units,maximum,color){
            var cell=add(parent,"div",label+" ");
            add(cell,"strong",value===null?"—":fmt(value)+units);
            if(value!==null){
                var svg=svgElement("svg",{"aria-hidden":"true",focusable:"false"});
                svg.appendChild(svgElement("rect",{width:(maximum?100*(value/maximum):0)+"%",height:"100%",fill:color}));
                cell.appendChild(svg);
            }
            return cell;
        }
        rows.forEach(function(r){
            var row=add(root,"div"), g=r.group;
            row.setAttribute("class","asqm-release-row");
            var name=add(row,"div");
            add(name,"strong",r.version);
            add(name,"small",fmt(g.seconds/60)+" measured min");
            var cpu=bar(row,"CPU",r.cpu,"%",maxCpu,"#428bca");
            add(cpu,"small",fmt(100*g.above/g.seconds)+"% of time above 5%");
            if(g.p95!==null){add(cpu,"small","P95 of averages "+fmt(g.p95)+"%");}
            bar(row,"Payload",r.payload," MiB/h",maxPayload,"#28a99e");
            var cli=bar(row,"CLI",r.calls," calls/s",maxCalls,"#d69a38");
            if(r.calls!==null){add(cli,"small",fmt(g.cliSeconds/60)+" measured min");}
        });
    }
    var chartEnd;
    function history(rows, available, advancedOnly) {
        var now=Date.now()/1000;
        chartEnd=now;
        // Exact timestamps identify graph points. Keep the last record for
        // a repeated timestamp; distinct fractional seconds remain distinct.
        var unique=new Map();
        rows.forEach(function(r){
            if(r && numeric(r.updated_at) && r.updated_at>=now-range*60 && r.updated_at<=now){unique.set(r.updated_at,r);}
        });
        rows=Array.from(unique.values()).sort(function(a,b){return a.updated_at-b.updated_at;});
        if(!advancedOnly){
            $("#asqm-history-status").text(available ? historyLabel(rows) : "History unavailable");
            rateChart("asqm-down-chart",rows,0);
            rateChart("asqm-up-chart",rows,1);
            var latency=[{color:"#428bca",label:"Filtered",unit:"ms",get:function(r){return r.probe_quorum ? r.excess_rtt_ms : null;}},
                         {color:"#d16b80",label:"Raw peak",unit:"ms",get:function(r){return r.aggregate ? r.aggregate.raw_excess_rtt_peak_ms : null;}}];
            draw("asqm-chart",rows,latency);
        }
        if(!advancedOpen()){return;}
        var body = $("#asqm-history").empty();
        // Sum measured bytes once per distinct measured bucket. No extrapolation.
        var releases=new Map(), cpuBuckets=[], cliBuckets=[];
        var commands=["ipfw","route","netstat","ifconfig","ping"], commandTotals=[0,0,0,0,0];
        var commandSeconds=0;
        // Duration-weighted percentile of measured bucket averages.
        // Entries with no reading never contribute time or a zero.
        function weightedP95(buckets,seconds){
            if(buckets.length<20 || !(seconds>0)){return null;}
            buckets.sort(function(a,b){return a[0]-b[0];});
            var cutoff=seconds*0.95, covered=0;
            for(var i=0;i<buckets.length;i++){
                covered+=buckets[i][1];
                if(covered>=cutoff){return buckets[i][0];}
            }
            return null;
        }
        function summarize(id,buckets,seconds,unit,detail){
            var box=$("#asqm-"+id+"-summary"), text="";
            if(seconds>0){
                text=fmt(seconds/60)+" measured min";
                var p95=weightedP95(buckets,seconds);
                if(p95!==null){text+=" · Time-weighted P95 of averages "+fmt(p95)+unit;}
                text+=detail;
            }
            box.prop("hidden",!text).text(text);
        }
        var totalBytes=0, measuredSeconds=0, cpuSum=0, cpuSeconds=0, maxPeak=null, aboveBudget=0;
        function payloadMiB(r){
            var v=r.diagnostics && r.diagnostics.resources;
            if(!v || !Number.isSafeInteger(v.payload_bytes) || v.payload_bytes<0 ||
               !numeric(v.seconds) || v.seconds<=0 || v.seconds>3700){return null;}
            return v.payload_bytes/1048576;
        }
        rows.forEach(function(r){
            var v=r.diagnostics && r.diagnostics.resources;
            var a=r.diagnostics && r.diagnostics.activity;
            var eligible=rangeName()==="recent" && typeof r.release==="string" &&
                /^[0-9]{1,4}(?:\.[0-9]{1,4}){2}(?:-rc[0-9]{1,4})?$/.test(r.release);
            var group=eligible ? releases.get(r.release) : null;
            if(eligible && !group){
                group={seconds:0,bytes:0,cpu:0,above:0,buckets:[],calls:0,cliSeconds:0};
                releases.set(r.release,group);
            }
            if(a && numeric(a.seconds) && a.seconds>0 && a.seconds<=3700 &&
                    numeric(a.total_calls) && a.total_calls>=0 &&
                    commands.every(function(k){var n=a[k+"_calls"];return numeric(n) && n>=0;})){
                var sum=0;
                commands.forEach(function(k){sum+=a[k+"_calls"];});
                if(numeric(sum) && Math.abs(sum-a.total_calls)<=1e-9*Math.max(1,sum) &&
                        Number.isSafeInteger(Math.round(sum*a.seconds))){
                    if(group){
                        group.cliSeconds+=a.seconds;
                        group.calls+=a.total_calls*a.seconds;
                    }
                    commandSeconds+=a.seconds;
                    cliBuckets.push([a.total_calls,a.seconds]);
                    commands.forEach(function(k,i){commandTotals[i]+=a[k+"_calls"]*a.seconds;});
                }
            }
            if(payloadMiB(r)!==null){
                if(numeric(v.cpu) && v.cpu>=0){
                    var bucket=[v.cpu,v.seconds];
                    cpuBuckets.push(bucket);
                    if(group){
                        group.buckets.push(bucket);
                        if(v.cpu>5){group.above+=v.seconds;}
                        group.seconds+=v.seconds;
                        group.cpu+=v.cpu*v.seconds;
                        group.bytes+=v.payload_bytes;
                    }
                    cpuSum+=v.cpu*v.seconds;
                    cpuSeconds+=v.seconds;
                    if(v.cpu>5){aboveBudget+=v.seconds;}
                }
                if(numeric(v.peak) && v.peak>=0){maxPeak=Math.max(maxPeak || 0,v.peak);}
                totalBytes+=v.payload_bytes;
                measuredSeconds+=v.seconds;
            }
        });
        var busiest=Math.max.apply(null,commandTotals);
        var leaders=commands.filter(function(k,i){return commandTotals[i]===busiest;});
        summarize("cli-total",cliBuckets,commandSeconds,"/s",busiest>0?
            " · Most frequent "+leaders.join(" / ")+" ("+fmt(busiest/commandSeconds)+"/s)":"");
        summarize("cost-cpu",cpuBuckets,cpuSeconds,"%",cpuSeconds>0?
            " · Above 5% for "+fmt(100*aboveBudget/cpuSeconds)+"% of measured time":"");
        releases.forEach(function(g){g.p95=weightedP95(g.buckets,g.seconds);});
        releaseCosts(releases);
        var showDay=measuredSeconds>0 && Number.isSafeInteger(totalBytes);
        $("#asqm-day-bytes").prop("hidden",!showDay).text(showDay?
            "Broker JSON + history in selected buckets: "+fmt(totalBytes/1048576)+" MiB over "+
            fmt(measuredSeconds/3600)+" measured hours ("+
            fmt(totalBytes*3600/1048576/measuredSeconds)+" MiB/h)."+
            (cpuSeconds>0?" Weighted CPU "+fmt(cpuSum/cpuSeconds)+"% over "+fmt(cpuSeconds/3600)+" h.":"")+
            (cpuSeconds>0?" Buckets averaging above 5% CPU cover "+fmt(aboveBudget/60)+" measured min.":"")+
            (maxPeak!==null?" Peak RSS "+fmt(maxPeak)+" MiB.":"")+
            " Excludes logs, supervisor and storage overhead.":"");
        function activityChart(name,keys,labels,unit){
            var id="asqm-"+name+"-chart";
            var series=keys.map(function(key,i){
                return {label:labels[i],color:i?"#18a999":"#428bca",unit:unit,
                    get:function(r){var a=r.diagnostics && r.diagnostics.activity;return a?a[key]:null;}};
            });
            var available=rows.some(function(r){return series.every(function(s){return numeric(s.get(r)) && s.get(r)>=0;});});
            $("#asqm-"+name+"-panel").prop("hidden",!available);
            if(available){draw(id,rows,series);}
            else{delete inspections[id];clearInspection(id,false);}
            return available;
        }
        var roundsGraph=activityChart("rounds",["rounds","load"],["All rounds","Load rounds"],"/min");
        var rulesGraph=activityChart("rules",["rules","fast"],["Rule reads","Fast shaper reads"],"/min");
        var commandsGraph=activityChart("commands",["route_calls","ipfw_calls"],["route","ipfw"],"/s");
        var totalGraph=activityChart("cli-total",["total_calls","ping_calls"],["All CLI","ping"],"/s");
        var wanGraph=activityChart("wan-cli",["ifconfig_calls","netstat_calls"],["ifconfig","netstat"],"/s");
        var probeShare=activityChart("probe-share",["native_pct","cli_pct"],["Native","CLI"],"%");
        var probeRate=activityChart("probe-rate",["native_sends","ping_calls"],["Native sends","ping"],"/s");
        var blocks=activityChart("block",["inputs","outputs"],["Input","Output"],"/min");
        var returns=activityChart("returns",["fallbacks","recoveries"],["Fallback","Recovery"],"events");
        var adapters=["route","shaper","echo"].map(function(key,i){
            return {label:["Route","Shaper","Echo"][i],color:["#428bca","#18a999","#dc8350"][i],unit:"%",
                get:function(r){var v=r.diagnostics && r.diagnostics.resources;return v?v[key]:null;}};
        });
        var adapterData=rows.some(function(r){return adapters.some(function(s){return numeric(s.get(r));});});
        $("#asqm-adapter-panel").prop("hidden",!adapterData);
        if(adapterData){draw("asqm-adapter-chart",rows,adapters);}
        else{delete inspections["asqm-adapter-chart"];clearInspection("asqm-adapter-chart",false);}
        function portion(part,total){
            return numeric(total) && total>0 && numeric(part) && part>=0 && part<=total ? (part/total)*100 : null;
        }
        var fastShare=optionalChart("fast-share-panel","asqm-fast-share-chart",rows,function(r){
            var a=r.diagnostics && r.diagnostics.activity;
            return a?portion(a.fast,a.rules):null;
        },"Fast reads","%");
        var cliShare=optionalChart("cli-share-panel","asqm-cli-share-chart",rows,function(r){
            var a=r.diagnostics && r.diagnostics.activity;
            if(!a || !numeric(a.ipfw_calls) || !numeric(a.netstat_calls) || a.ipfw_calls<0 || a.netstat_calls<0){return null;}
            return portion(a.ipfw_calls+a.netstat_calls,a.total_calls);
        },"IPFW + netstat","%");
        var cost_cpu=optionalChart("cost-cpu-panel","asqm-cost-cpu-chart",rows,function(r){var v=r.diagnostics && r.diagnostics.resources;return v?v.cpu:null;},"Interval CPU","%");
        var cost_payload=optionalChart("cost-payload-panel","asqm-cost-payload-chart",rows,function(r){var v=r.diagnostics && r.diagnostics.resources;return v?v.payload:null;},"Broker file writes","MiB/h");
        var volume=optionalChart("volume-panel","asqm-volume-chart",rows,payloadMiB,"Recorded payload","MiB");
        var cost_peak=optionalChart("cost-peak-panel","asqm-cost-peak-chart",rows,function(r){var v=r.diagnostics && r.diagnostics.resources;return v?v.peak:null;},"Broker peak RSS","MiB");
        var cpu=optionalChart("cpu-panel","asqm-cpu-chart",rows,function(r){var v=r.diagnostics && r.diagnostics.cpu_core_fraction;return numeric(v)?v*100:null;},"CPU average","%");
        var loss=optionalChart("loss-panel","asqm-loss-chart",rows,function(r){return r.probe_no_reply_pct;},"ICMP non-response","%");
        var variation=optionalChart("variation-panel","asqm-variation-chart",rows,function(r){return r.rtt_variation_ms;},"RTT variation","ms");
        $("#asqm-advanced-empty").prop("hidden",cpu || loss || variation || cost_cpu || cost_peak || volume || cost_payload || roundsGraph || rulesGraph || commandsGraph || wanGraph || totalGraph || probeShare || probeRate || adapterData || fastShare || cliShare || blocks || returns);
        rows.slice(-12).reverse().forEach(function (r) {
            var tr = $("<tr>");
            [at(r.updated_at),val(r,"limit_mbps",0),val(r,"limit_mbps",1),val(r,"traffic_mbps",0),val(r,"traffic_mbps",1),val(r.aggregate,"traffic_peak_mbps",0),val(r.aggregate,"traffic_peak_mbps",1),fmt(r.excess_rtt_ms),r.probe_quorum ? "OK" : "Missing"].forEach(function (v) {
                $("<td>").text(v).appendTo(tr);
            });
            body.append(tr);
        });
    }
    function schedule() {
        clearTimeout(timer);
        var effective=range>120?Math.max(60,interval):interval;
        $("#asqm-refresh-mode").text(auto ? "Auto: "+effective+" s"+(range>120?" (archive view)":effective<60?" · History about once a minute":"") : "Paused — values may be stale");
        if (!disposed && visible() && auto && !inflight) { timer=setTimeout(autoRefresh,effective*1000); }
    }
    function refresh(automatic) {
        clearTimeout(timer);
        if (disposed || inflight || !visible() || (automatic===true && !auto)) { return; }
        inflight=true;
        var requested=rangeName(),age=Date.now()-historyAt;
        var light=automatic===true && liveSupported && requested==="recent" && loadedRange===requested &&
            historyAvailable && historyAt!==null && age>=0 && age<60000;
        var endpoint=light?"live":requested;
        $("#asqm-refresh").prop("disabled",true);
        $("#asqm-refresh-state").text("Refreshing…");
        $.ajax({url:"/api/adaptivesqm/overview/get?range="+endpoint,method:"GET",dataType:"json",cache:false,timeout:10000})
            .done(function (response) {
                var data = response && response.status === "ok" ? response.overview : null;
                if(light && (!data || data.history_range!=="live")){
                    liveSupported=false;
                    historyAt=null;
                    data=null;
                }
                beta(data);
                live(data && data.available === true ? data.sample : null);
                var sup=data && data.supervisor, reconnect=sup && sup.reconnect_wait;
                var message=sup && sup.phase==="waiting_wan" ? "Waiting for WAN / shaper readiness" : "";
                if(reconnect && numeric(reconnect.ongoing_seconds) && sup.phase==="waiting_wan"){message+=" · "+fmt(reconnect.ongoing_seconds)+" s";}
                if(reconnect && numeric(reconnect.completed) && reconnect.completed>0){message+=(message?" · ":"")+"Completed reconnect waits: "+reconnect.completed+"; last "+fmt(reconnect.last_seconds)+" s";}
                var reasons={setup_required:"Setup required: no configured or live shaper",interface_discovery:"Interface discovery",shaper_readiness:"Shaper not ready",route_readiness:"Checking routes",counter_readiness:"Checking counters",probe_quorum_pending:"Checking probe quorum",probe_quorum_lost:"Probe quorum missing",route_changed:"Route changed",wan_no_ipv4:"No WAN IPv4 address",wan_interface_missing:"Shaped WAN interface unavailable",probe_route_mismatch:"Probe route mismatch",route_check_failed:"Route check failed",wan_unverified:"WAN unverified"};
                if(sup && sup.phase==="waiting_wan" && Object.prototype.hasOwnProperty.call(reasons,sup.wait_reason)){message+=" · "+reasons[sup.wait_reason];}
                if(sup && sup.degraded===true){message=sup.wait_reason==="controller_recovery"?"Degraded — regulation paused; verifying recovery before replacing the controller.":sup.wait_reason==="firewall_reload_pending"?"Degraded — regulation paused; waiting for firewall reload to settle. No new rates are applied.":sup.wait_reason==="config_lock_busy"?"Degraded — regulation paused; waiting for OPNsense configuration save. No new rates are applied.":sup.wait_reason==="wan_route_unavailable"?"Degraded — regulation paused; waiting for the original WAN route. No new rates are applied.":"Degraded — regulation paused; waiting for probe quorum. No new rates are applied.";}
                $("#asqm-wan-status").text(message);
                if(!light){
                    ["day","week"].forEach(function(key){
                        var a=data && data.availability_history && data.availability_history[key];
                        $("#asqm-availability-"+key).text(a ? "Quorum "+fmt(a.quorum)+" · Missing "+fmt(a.missing)+" · Waiting "+fmt(a.waiting)+" · Unknown "+fmt(a.unknown)+" sampled min" : "—");
                    });
                    loadedRange=requested;
                    historyAt=Date.now();
                    if(requested===rangeName()){
                        lastRows=data && Array.isArray(data.history) ? data.history.slice(-744) : [];
                        historyAvailable=!!(data && data.history_available);
                        history(lastRows,historyAvailable);
                    }
                }
                $("#asqm-refresh-state").text(data ? "Last refresh: "+new Date().toLocaleTimeString(undefined,{hourCycle:"h23"}) : "Refresh failed");
            })
            .fail(function () {
                if(light){liveSupported=false;} historyAt=null;
                $("#asqm-wan-status").text(""); $("#asqm-availability-day").text("—"); $("#asqm-availability-week").text("—"); beta(null); live(null); loadedRange=requested; lastRows=[]; historyAvailable=false; history([],false); $("#asqm-refresh-state").text("Refresh failed"); })
            .always(function () { inflight=false; $("#asqm-refresh").prop("disabled",false); if(requested!==rangeName()){refresh();}else{schedule();} });
    }
    $("#asqm-auto").on("change",function(){auto=this.checked;store("auto",auto);schedule();});
    $("#asqm-interval").on("change",function(){var v=Number(this.value);if(intervals.indexOf(v)>=0){interval=v;store("interval",v);schedule();}});
    $("#asqm-range").on("change",function(){var v=Number(this.value);if(ranges.indexOf(v)>=0){range=v;store("range",v);if(loadedRange===rangeName()){history(lastRows,historyAvailable);schedule();}else{history([],false);refresh();}}});
    var chartIds=["asqm-down-chart","asqm-up-chart","asqm-chart","asqm-cost-cpu-chart","asqm-cost-payload-chart","asqm-cost-peak-chart","asqm-volume-chart","asqm-fast-share-chart","asqm-cli-share-chart","asqm-adapter-chart","asqm-block-chart","asqm-rounds-chart","asqm-rules-chart","asqm-probe-share-chart","asqm-probe-rate-chart","asqm-commands-chart","asqm-wan-cli-chart","asqm-cli-total-chart","asqm-returns-chart","asqm-cpu-chart","asqm-loss-chart","asqm-variation-chart"];
    chartIds.forEach(bindInspection);
    $("#asqm-advanced").on("toggle",function(){
        if(advancedOpen()){history(lastRows,historyAvailable,true);}
        else{chartIds.slice(3).forEach(function(id){clearInspection(id,false);});}
    });
    $("#asqm-refresh").on("click",refresh);
    $(document).on("visibilitychange",function(){
        clearTimeout(timer);
        if(visible() && (auto || loadedRange===null) && !disposed){refresh();}
    });
    $(window).on("pagehide",function () { disposed = true; clearTimeout(timer); });
    $(window).on("pageshow",function(e){if(e.originalEvent && e.originalEvent.persisted){disposed=false;refresh();}});
    if(visible()){refresh();}else{schedule();}
});
</script>

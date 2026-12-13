<div class="content-box">
    <div class="content-box-main">
        <h2>AdaptiveSQM — Overview</h2>
        <p id="asqm-health" role="status" class="text-muted">Loading…</p>
        <p id="asqm-summary"></p>
        <table class="table table-striped">
            <thead><tr><th>Direction</th><th>Limit (Mbit/s)</th><th>WAN traffic (Mbit/s)</th></tr></thead>
            <tbody>
                <tr><th>Download</th><td id="asqm-down-limit">—</td><td id="asqm-down-traffic">—</td></tr>
                <tr><th>Upload</th><td id="asqm-up-limit">—</td><td id="asqm-up-traffic">—</td></tr>
            </tbody>
        </table>
        <p>Excess RTT: <strong id="asqm-rtt">—</strong> ms |
            Probe replies: <strong id="asqm-probes">—</strong> / 3 |
            Baseline: <strong id="asqm-baseline">—</strong></p>
        <h3>Recent history</h3>
        <p class="text-muted">Up to 120 samples, approximately one per minute. Gaps indicate unavailable measurements.</p>
        <div style="width:100%;overflow-x:auto">
            <svg id="asqm-chart" viewBox="0 0 720 210" width="100%" role="img" aria-label="Historical excess RTT in milliseconds"></svg>
        </div>
        <p id="asqm-history-status" class="text-muted"></p>
        <div class="table-responsive">
            <table class="table table-condensed table-striped">
                <thead><tr><th>Time</th><th>DL limit</th><th>UL limit</th><th>DL traffic</th><th>UL traffic</th><th>Excess RTT (ms)</th><th>Probe quorum</th></tr></thead>
                <tbody id="asqm-history"></tbody>
            </table>
        </div>
        <p class="text-muted">Read-only preview. Configuration and service control remain in the CLI.</p>
    </div>
</div>
<script>
$(function () {
    "use strict";
    var timer;
    function numeric(v) {
        return typeof v === "number" && Number.isFinite(v);
    }
    function fmt(v) {
        return numeric(v) ? v.toFixed(2) : "—";
    }
    function at(v) {
        return numeric(v) && Math.abs(v) <= 8640000000000 ? new Date(v * 1000).toLocaleString() : "—";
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
    function draw(rows) {
        var svg = document.getElementById("asqm-chart");
        while (svg.firstChild) { svg.removeChild(svg.firstChild); }
        var points = rows.filter(function (r) { return numeric(r.updated_at); });
        if (!points.length) { return; }
        var times = points.map(function (r) { return r.updated_at; });
        var first = Math.min.apply(null, times);
        var last = Math.max.apply(null, times);
        var ymax = Math.max.apply(null, [1].concat(points.map(function (r) {
            return numeric(r.excess_rtt_ms) && r.excess_rtt_ms >= 0 ? r.excess_rtt_ms : 0;
        })));
        function x(t) { return 55 + (t-first) / Math.max(60,last-first) * 640; }
        function y(v) { return 175 - v/ymax*150; }
        [0,0.5,1].forEach(function (fraction) {
            var height = y(ymax*fraction);
            svg.appendChild(svgElement("line",{x1:55,x2:695,y1:height,y2:height,stroke:"currentColor","stroke-opacity":"0.18"}));
            svg.appendChild(svgElement("text",{x:48,y:height+4,"text-anchor":"end",fill:"currentColor","font-size":11},fmt(ymax*fraction)));
        });
        var prev = null;
        points.forEach(function (r) {
            if (!numeric(r.excess_rtt_ms) || r.excess_rtt_ms < 0 || r.probe_quorum !== true) {
                prev = null;
                return;
            }
            if (prev && r.updated_at > prev.updated_at && r.updated_at-prev.updated_at <= 120) {
                svg.appendChild(svgElement("line",{x1:x(prev.updated_at),y1:y(prev.excess_rtt_ms),x2:x(r.updated_at),y2:y(r.excess_rtt_ms),stroke:"#428bca","stroke-width":2}));
            }
            svg.appendChild(svgElement("circle",{cx:x(r.updated_at),cy:y(r.excess_rtt_ms),r:2,fill:"#428bca"}));
            prev = r;
        });
        svg.appendChild(svgElement("text",{x:55,y:200,fill:"currentColor","font-size":11},at(first)));
        svg.appendChild(svgElement("text",{x:695,y:200,fill:"currentColor","font-size":11,"text-anchor":"end"},at(last)));
    }
    function live(sample) {
        $("#asqm-down-limit").text(val(sample,"limit_mbps",0));
        $("#asqm-up-limit").text(val(sample,"limit_mbps",1));
        $("#asqm-down-traffic").text(val(sample,"traffic_mbps",0));
        $("#asqm-up-traffic").text(val(sample,"traffic_mbps",1));
        $("#asqm-rtt").text(sample ? fmt(sample.excess_rtt_ms) : "—");
        $("#asqm-probes").text(sample && numeric(sample.probe_replies) ? sample.probe_replies : "—");
        $("#asqm-baseline").text(sample ? (sample.baseline_ready ? "Ready" : "Learning / unavailable") : "—");
        $("#asqm-summary").text(sample ? [sample.profile || "Unknown profile",sample.mode || "Unknown mode","Updated "+at(sample.updated_at)].join(" · ") : "");
        $("#asqm-health").text(sample ? (sample.probe_quorum ? "Worker fresh — probe quorum available" : "Worker fresh — probe quorum missing") : "Live measurements unavailable");
    }
    function history(rows, available) {
        var body = $("#asqm-history").empty();
        $("#asqm-history-status").text(available ? rows.length+" historical samples (latest 12 shown)" : "History unavailable");
        draw(rows);
        rows.slice(-12).reverse().forEach(function (r) {
            var tr = $("<tr>");
            [at(r.updated_at),val(r,"limit_mbps",0),val(r,"limit_mbps",1),val(r,"traffic_mbps",0),val(r,"traffic_mbps",1),fmt(r.excess_rtt_ms),r.probe_quorum ? "OK" : "Missing"].forEach(function (v) {
                $("<td>").text(v).appendTo(tr);
            });
            body.append(tr);
        });
    }
    function refresh() {
        $.ajax({url:"/api/adaptivesqm/overview/get",method:"GET",dataType:"json",cache:false,timeout:10000})
            .done(function (response) {
                var data = response && response.status === "ok" ? response.overview : null;
                live(data && data.available === true ? data.sample : null);
                history(data && Array.isArray(data.history) ? data.history.slice(-120) : [],!!(data && data.history_available));
            })
            .fail(function () { live(null); history([],false); })
            .always(function () { timer = setTimeout(refresh,15000); });
    }
    $(window).on("pagehide",function () { clearTimeout(timer); });
    refresh();
});
</script>

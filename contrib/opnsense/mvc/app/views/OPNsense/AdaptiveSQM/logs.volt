<script>
$(function(){
    "use strict";
    var rows=[],busy=false;
    var labels={isolated_worker_ready:"Worker ready",isolated_worker_rotation:"Worker rotation",
        isolated_baseline:"RTT calibration",isolated_rate_bounds:"Configured rate bounds",isolated_learned_rates:"Learned capacity hints",isolated_measurement_resync:"Measurement recovery",
        isolated_configured_reset:"Verified configured reset",isolated_wan_rebind:"Verified WAN epoch renewal",isolated_boot_recovery:"Verified reboot recovery",isolated_runtime_fault:"Runtime fault",
        isolated_worker_exit:"Unexpected worker exit",applied:"Verified rate change",
        probe_result:"Probe result",restored:"Original rates restored",preflight_ready:"Preflight ready",
        history_error:"History unavailable",history_recovered:"History recovered"};
    var lifecycle=["startup","preflight_ready","supervisor_started","supervisor_finished","active_finished",
        "observe_finished","isolated_worker_ready","isolated_worker_rotation","isolated_baseline","isolated_learned_rates","isolated_rate_bounds"];
    var recovery=["isolated_measurement_resync","isolated_configured_reset","isolated_wan_rebind","isolated_boot_recovery","recovery","restored",
        "restore_failed","wan_suspended","wan_wait_retry","wan_reconnect_wait","wan_readiness_restored",
        "probe_quorum_missing","probe_quorum_restored","watchdog_timeout","watchdog_recovery_timeout"];
    function render(){
        var query=String($("#asqm-log-filter").val()||"").toLowerCase();
        var type=$("#asqm-log-type").val();
        var body=$("#asqm-events").empty(), count=0;
        rows.slice().reverse().forEach(function(r){
            var rate=Array.isArray(r.limit_mbps)?r.limit_mbps.join(" / "):"—";
            var details=Object.keys(r).filter(function(k){return ["ts","event","limit_mbps"].indexOf(k)<0;}).map(function(k){return k+": "+String(r[k]);}).join(" · ");
            if(type==="writes" && ["applied","probe_result","decrease_result","restored","recovery"].indexOf(r.event)<0){return;}
            if(type==="lifecycle" && lifecycle.indexOf(r.event)<0){return;}
            if(type==="recovery" && recovery.indexOf(r.event)<0){return;}
            if(type==="faults" && !/fault|worker_exit|fatal|error|failed|missing|timeout|suspended|external_change|unavailable/.test(r.event) && r.event!=="history_recovered"){return;}
            var label=Object.prototype.hasOwnProperty.call(labels,r.event)?labels[r.event]:r.event;
            if(query && [r.ts,r.event,label,rate,details].join(" ").toLowerCase().indexOf(query)<0){return;}
            var tr=$("<tr>");
            [r.ts,label===r.event?label:label+" ("+r.event+")",rate,details||"—"].forEach(function(v){$("<td>").text(v).appendTo(tr);});
            body.append(tr);count++;
        });
        $("#asqm-log-count").text(count+" / "+rows.length+" events");
    }
    function showPauses(summary){
        var reasons=summary&&summary.reasons,parts=[];
        [["wan_route_unavailable","WAN route"],["probe_quorum_lost","Probe quorum"],
         ["config_lock_busy","Configuration save"]].forEach(function(pair){
            var r=reasons&&reasons[pair[0]];
            if(!r||!Number.isInteger(r.completed)||r.completed<0||r.completed>200||
                !Number.isFinite(r.total_seconds)||r.total_seconds<0||r.total_seconds>518400000||
                !Number.isInteger(r.incomplete)||r.incomplete<0||r.incomplete>200){return;}
            if(r.completed||r.incomplete){
                parts.push(pair[1]+": "+r.completed+" completed, "+r.total_seconds.toFixed(1)+" s"+
                    (r.incomplete?", "+r.incomplete+" unpaired":""));
            }
        });
        $("#asqm-pause-summary").text(parts.length?"Observed regulation pauses (log tail): "+parts.join(" · "):"");
    }
    function refresh(){
        if(busy){return;}busy=true;$("#asqm-log-refresh").prop("disabled",true);
        $("#asqm-log-status").text("Loading…");showPauses(null);
        $.ajax({url:"/api/adaptivesqm/diagnostics/events",method:"GET",dataType:"json",cache:false,timeout:15000})
          .done(function(r){rows=r&&r.available&&Array.isArray(r.events)?r.events:[];
            $("#asqm-log-status").text(r&&r.available?"Current log tail only"+(r.tail_truncated?" (bounded)":""):"Unavailable");showPauses(r&&r.available?r.pause_history:null);render();})
          .fail(function(){rows=[];render();$("#asqm-log-status").text("Unavailable");})
          .always(function(){busy=false;$("#asqm-log-refresh").prop("disabled",false);});
    }
    $("#asqm-log-type").on("change",render).selectpicker("refresh");
    $("#asqm-log-filter").on("input",render);
    $("#asqm-log-refresh").on("click",refresh);
    refresh();
});
</script>
<div class="content-box __mb">
    <div class="content-box-main" style="padding:12px">
        <div class="form-inline">
            <select class="selectpicker" data-width="160px" id="asqm-log-type"><option value="all">All events</option><option value="writes">Rate changes</option><option value="faults">Faults / warnings</option><option value="lifecycle">Worker / calibration</option><option value="recovery">Recovery / WAN</option></select>
            <input id="asqm-log-filter" class="form-control" type="search" placeholder="Filter events" aria-label="Filter events">
            <button id="asqm-log-refresh" class="btn btn-default"><i class="fa fa-refresh"></i> Refresh</button>
            <span id="asqm-log-status" role="status"></span>
        </div>
        <p class="help-block">Up to 200 structured events from the last 512 KiB of the current service log. Rotated logs, raw errors and periodic samples are excluded. Verified changes are logged as events; missing historical events cannot be reconstructed.</p>
        <p id="asqm-pause-summary" class="help-block"></p>
        <p id="asqm-log-count"></p>
        <div class="table-responsive"><table class="table table-striped table-condensed">
            <thead><tr><th>Time (UTC)</th><th>Event</th><th>DL / UL (Mbit/s)</th><th>Details</th></tr></thead>
            <tbody id="asqm-events"></tbody>
        </table></div>
    </div>
</div>

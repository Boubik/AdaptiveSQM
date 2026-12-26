<script>
$(function(){
    "use strict";
    var rows=[],busy=false,page=0;
    var labels={isolated_native_light:"Native light telemetry",isolated_worker_ready:"Worker ready",isolated_worker_rotation:"Worker rotation",
        isolated_learned_decision:"Learned capacity decision",isolated_baseline:"RTT calibration",isolated_rate_bounds:"Configured rate bounds",isolated_learned_rates:"Learned capacity hints",isolated_measurement_resync:"Measurement recovery",isolated_controller_retry:"Controller restart waiting",isolated_probe_rollback:"Interrupted increase rolled back",isolated_calibration_recovery:"RTT calibration recovery",isolated_calibration_checkpoint:"RTT calibration checkpoint",isolated_operating_checkpoint:"Operating rate checkpoint",isolated_operating_resume:"Operating rates resumed",
        isolated_configured_reset:"Verified configured reset",isolated_wan_rebind:"Verified WAN epoch renewal",isolated_boot_recovery:"Verified reboot recovery",isolated_boot_recovery_wait:"Waiting for reboot recovery",isolated_runtime_fault:"Runtime fault",
        isolated_worker_exit:"Unexpected worker exit",applied:"Verified rate change",
        probe_result:"Probe result",restored:"Original rates restored",preflight_ready:"Preflight ready",
        history_error:"History unavailable",history_recovered:"History recovered",
        supervisor_stop_requested:"Supervisor stop requested",supervisor_finished:"Supervisor finished"};
    var lifecycle=["isolated_native_light","startup","preflight_ready","supervisor_started","supervisor_stop_requested","supervisor_finished","active_finished",
        "observe_finished","isolated_worker_ready","isolated_worker_rotation","isolated_baseline","isolated_learned_rates","isolated_rate_bounds"];
    var recovery=["isolated_operating_resume","isolated_operating_checkpoint","isolated_measurement_resync","isolated_controller_retry","isolated_probe_rollback","isolated_calibration_recovery","isolated_calibration_checkpoint","isolated_configured_reset","isolated_wan_rebind","isolated_boot_recovery","isolated_boot_recovery_wait","recovery","restored",
        "restore_failed","wan_suspended","wan_wait_retry","wan_reconnect_wait","wan_readiness_restored",
        "probe_quorum_missing","probe_quorum_restored","watchdog_timeout","watchdog_recovery_timeout"];
    function displayValue(v){
        if(Array.isArray(v)){return v.map(displayValue).join(", ");}
        return Number.isFinite(v) && !Number.isInteger(v)?String(Number(v.toFixed(3))):String(v);
    }
    function render(){
        var query=String($("#asqm-log-filter").val()||"").toLowerCase();
        var type=$("#asqm-log-type").val();
        var body=$("#asqm-events").empty(), matched=[];
        var size=Number($("#asqm-log-page-size").val());
        if([25,50,100].indexOf(size)<0){size=25;}
        rows.slice().reverse().forEach(function(r){
            var rate=Array.isArray(r.limit_mbps)?r.limit_mbps.join(" / "):"—";
            var details=Object.keys(r).filter(function(k){return ["ts","event","limit_mbps"].indexOf(k)<0;}).map(function(k){return k+": "+displayValue(r[k]);}).join(" · ");
            if(type==="learning" && ["isolated_learned_decision","isolated_learned_rates","isolated_operating_checkpoint","isolated_operating_resume","isolated_rate_bounds","isolated_configured_reset"].indexOf(r.event)<0){return;}
            if(type==="writes" && ["applied","probe_result","decrease_result","restored","recovery","isolated_learned_decision","isolated_operating_resume"].indexOf(r.event)<0){return;}
            var supervisorFault=r.event==="supervisor_finished" && r.fault===true;
            var nativeFallback=r.event==="isolated_native_light" && r.outcome==="fallback";
            if(type==="important" && !nativeFallback && lifecycle.indexOf(r.event)>=0 && r.event!=="isolated_worker_rotation" && r.event!=="supervisor_stop_requested" && !supervisorFault){return;}
            if(type==="lifecycle" && lifecycle.indexOf(r.event)<0){return;}
            if(type==="recovery" && recovery.indexOf(r.event)<0){return;}
            if(type==="faults" && !nativeFallback && !supervisorFault && !/fault|worker_exit|fatal|error|failed|missing|timeout|suspended|external_change|unavailable/.test(r.event) && r.event!=="history_recovered"){return;}
            var label=supervisorFault?"Supervisor fault":Object.prototype.hasOwnProperty.call(labels,r.event)?labels[r.event]:r.event;
            if(query && [r.ts,r.event,label,rate,details].join(" ").toLowerCase().indexOf(query)<0){return;}
            matched.push([r.ts,label===r.event?label:label+" ("+r.event+")",rate,details||"—"]);
        });
        var pages=Math.max(1,Math.ceil(matched.length/size));
        page=Math.max(0,Math.min(page,pages-1));
        var start=page*size,end=Math.min(start+size,matched.length);
        matched.slice(start,end).forEach(function(values){
            var tr=$("<tr>");
            values.forEach(function(v){$("<td>").text(v).appendTo(tr);});
            body.append(tr);
        });
        $("#asqm-log-count").text((matched.length?start+1:0)+"–"+end+" / "+matched.length+" matching ("+rows.length+" total)");
        $("#asqm-log-page").text("Page "+(page+1)+" / "+pages);
        $("#asqm-log-prev").prop("disabled",page===0);
        $("#asqm-log-next").prop("disabled",page+1>=pages);
    }
    function showPauses(summary){
        var reasons=summary&&summary.reasons,parts=[];
        [["wan_route_unavailable","WAN route"],["probe_quorum_lost","Probe quorum"],
         ["config_lock_busy","Configuration save"],["firewall_reload_pending","Firewall reload"],["controller_recovery","Controller recovery"]].forEach(function(pair){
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
        $("#asqm-log-status").text("Loading…");showPauses(null);$("#asqm-last-fault").text("");
        $.ajax({url:"/api/adaptivesqm/diagnostics/events",method:"GET",dataType:"json",cache:false,timeout:15000})
          .done(function(r){rows=r&&r.available&&Array.isArray(r.events)?r.events.slice(-200).filter(function(v){return v&&typeof v==="object"&&typeof v.event==="string";}):[];
            var last=r&&r.last_fault, f=last&&last.fault;
            if(f && f.reason){
                var relation=last.matches_reported_session===true?"same reported session":last.matches_reported_session===false?"different session":"session unknown";
                $("#asqm-last-fault").text(["Last recorded broker fault ("+relation+")",last.version,f.ts,f.reason,
                    f.module,f.function,f.line?"line "+f.line:"",f.exception_type,f.transaction_stage,last.supervisor_reason].filter(Boolean).join(" · "));
            }
            $("#asqm-log-status").text(r&&r.available?"Current log tail only"+(r.tail_truncated?" (bounded)":""):"Unavailable");showPauses(r&&r.available?r.pause_history:null);render();})
          .fail(function(){rows=[];render();$("#asqm-log-status").text("Unavailable");})
          .always(function(){busy=false;$("#asqm-log-refresh").prop("disabled",false);});
    }
    function reset(){page=0;render();}
    $("#asqm-log-type").val("important").on("change",reset).selectpicker("refresh");
    $("#asqm-log-page-size").val("25").on("change",reset).selectpicker("refresh");
    $("#asqm-log-filter").on("input",reset);
    $("#asqm-log-prev").on("click",function(){page--;render();});
    $("#asqm-log-next").on("click",function(){page++;render();});
    $("#asqm-log-refresh").on("click",refresh);
    refresh();
});
</script>
<div class="content-box __mb">
    <div class="content-box-main" style="padding:12px">
        <div class="form-inline">
            <select class="selectpicker" data-width="210px" data-style="btn-default" id="asqm-log-type" aria-label="Event category"><option value="important">Important events</option><option value="all">All events</option><option value="writes">Rate changes</option><option value="learning">Capacity history</option><option value="faults">Faults / warnings</option><option value="lifecycle">Worker / calibration</option><option value="recovery">Recovery / WAN</option></select>
            <input id="asqm-log-filter" class="form-control" type="search" placeholder="Filter events" aria-label="Filter events">
            <button id="asqm-log-refresh" class="btn btn-default"><i class="fa fa-refresh"></i> Refresh</button>
            <span id="asqm-log-status" role="status"></span>
        </div>
        <p class="help-block">Up to 200 structured events from the last 512 KiB of the current service log. Rotated logs, raw errors and periodic samples are excluded. Verified changes are logged as events; missing historical events cannot be reconstructed.</p>
        <p id="asqm-last-fault" class="help-block"></p>
        <p id="asqm-pause-summary" class="help-block"></p>
        <div class="form-inline" style="margin:8px 0">
            <button id="asqm-log-prev" class="btn btn-default" type="button">Previous</button>
            <span id="asqm-log-page" role="status"></span>
            <button id="asqm-log-next" class="btn btn-default" type="button">Next</button>
            <select class="selectpicker" data-width="135px" data-style="btn-default" id="asqm-log-page-size" aria-label="Events per page">
                <option value="25">25 rows</option><option value="50">50 rows</option><option value="100">100 rows</option>
            </select>
            <span id="asqm-log-count" role="status"></span>
        </div>
        <div class="table-responsive"><table class="table table-striped table-condensed">
            <thead><tr><th>Time (UTC)</th><th>Event</th><th>DL / UL (Mbit/s)</th><th>Details</th></tr></thead>
            <tbody id="asqm-events"></tbody>
        </table></div>
    </div>
</div>

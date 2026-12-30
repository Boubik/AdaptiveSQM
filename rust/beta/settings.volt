<style>
#asqm-trial {padding:16px; max-width:1100px}
#asqm-trial .trial-bar {display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px}
#asqm-trial .trial-bar strong {margin-right:auto; font-size:17px}
#asqm-trial .trial-grid {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr)); gap:16px}
#asqm-trial section {border:1px solid rgba(128,128,128,.35); border-radius:5px; padding:16px}
#asqm-trial h4 {margin-top:0}
#asqm-trial dl {margin:0}
#asqm-trial dl div {display:flex; gap:8px; justify-content:space-between; padding:9px 0; border-top:1px solid rgba(128,128,128,.2)}
#asqm-trial dd {text-align:right; overflow-wrap:anywhere; font-variant-numeric:tabular-nums}
#asqm-trial .trial-note {margin:16px 0; line-height:1.55}
</style>
<div id="asqm-trial" class="tab-content content-box __mb">
    <div class="trial-bar">
        <strong>AdaptiveSQM · Beta 2</strong>
        <span id="asqm-trial-state" role="status">Loading…</span>
        <button id="asqm-trial-refresh" class="btn btn-default" type="button">Refresh</button>
        <button id="asqm-trial-start" class="btn btn-primary" type="button" disabled>Start</button>
        <button id="asqm-trial-stop" class="btn btn-danger" type="button" disabled>Stop</button>
    </div>
    <p id="asqm-trial-result" role="status"></p>
    <div class="trial-grid">
        <section>
            <h4>Service</h4>
            <dl>
                <div><dt>Profile</dt><dd id="asqm-trial-profile">—</dd></div>
                <div><dt>Operating mode</dt><dd id="asqm-trial-active">—</dd></div>
                <div><dt>Autostart</dt><dd id="asqm-trial-enable">—</dd></div>
                <div><dt>WAN interface</dt><dd id="asqm-trial-interface">—</dd></div>
                <div><dt>Snapshot interval (s)</dt><dd id="asqm-trial-snapshot_interval">—</dd></div>
            </dl>
        </section>
        <section>
            <h4>Configured limits · Mbit/s</h4>
            <dl>
                <div><dt>Download floor</dt><dd id="asqm-trial-min_down">—</dd></div>
                <div><dt>Download ceiling</dt><dd id="asqm-trial-max_down">—</dd></div>
                <div><dt>Upload floor</dt><dd id="asqm-trial-min_up">—</dd></div>
                <div><dt>Upload ceiling</dt><dd id="asqm-trial-max_up">—</dd></div>
                <div><dt>Probe targets</dt><dd id="asqm-trial-probe_targets">—</dd></div>
            </dl>
        </section>
    </div>
    <p class="trial-note">See Overview for live limits and probe readiness. Stopping ends the measurement session without saving new rates to OPNsense. Settings are locked during this trial to preserve the RC40 return path.</p>
    <p class="text-muted">Use the SSH manager in /root/AdaptiveSQM for upgrades and rollback. Keep an independent console available.</p>
</div>
<script>
$(function(){
    "use strict";
    var base="/api/adaptivesqm/management/", busy=false, allowed=null;
    var keys=["profile","active","enable","interface","snapshot_interval","min_down","max_down","min_up","max_up","probe_targets"];
    function el(name){return $("#asqm-trial-"+name);}
    function controls(){
        el("refresh").prop("disabled",busy);
        ["start","stop"].forEach(function(k){el(k).prop("disabled",busy || allowed!==k);});
    }
    function clear(){
        allowed=null;
        keys.forEach(function(k){el(k).text("—");});
        el("state").text("Status unavailable");
    }
    function load(){
        if(busy){return;}
        busy=true;clear();controls();el("state").text("Checking…");
        $.ajax({url:base+"get",method:"GET",cache:false,dataType:"json",timeout:15000})
        .done(function(r){
            if(!r || r.status!=="ok" || r.beta_service!==true || typeof r.running!=="boolean" ||
               !r.settings || !keys.every(function(k){return typeof r.settings[k]==="string";})){
                clear();return;
            }
            keys.forEach(function(k){el(k).text(r.settings[k] || "Default");});
            el("active").text(r.settings.active==="YES"?"Active":"Observe");
            var clean=r.recovery_pending===false && r.reload_pending===false &&
                r.setup_state==="no_pending_receipt" && r.settings.enable==="NO" && r.settings.active==="YES";
            allowed=r.running?"stop":clean?"start":null;
            el("state").text(r.running?"Running":clean?"Stopped":"Stopped · Check diagnostics before starting");
        }).fail(clear).always(function(){busy=false;controls();});
    }
    function request(name){
        if(busy || allowed!==name){return;}
        if(!window.confirm(name==="stop"?"End this session and restore the configured limits?":"Start active regulation? This may change WAN limits.")){return;}
        busy=true;allowed=null;controls();el("result").text("Waiting for service…");
        ajaxCall(base+name,{},function(r){
            el("result").text(r && typeof r.message==="string"?r.message:"Check service status before retrying.");
            busy=false;load();
        });
    }
    el("refresh").on("click",load);
    ["start","stop"].forEach(function(k){el(k).on("click",function(){request(k);});});
    load();
});
</script>

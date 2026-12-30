<style>
#asqm-trial {padding:16px; max-width:1100px}
#asqm-trial .trial-bar {display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px}
#asqm-trial .trial-bar strong {margin-right:auto; font-size:17px}
#asqm-trial .trial-grid {display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr)); gap:16px}
#asqm-trial section {border:1px solid rgba(128,128,128,.35); border-radius:5px; padding:16px}
#asqm-trial h4 {margin-top:0}
#asqm-trial section, #asqm-trial .trial-pair > div {min-width:0}
#asqm-trial .trial-pair {display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:0 12px}
#asqm-trial label {display:block; font-weight:600; margin:12px 0 5px}
#asqm-trial .form-control {width:100%; min-width:0; height:36px; border-radius:4px; padding:6px 9px}
#asqm-trial section p {margin:14px 0 0}
#asqm-trial-change {margin-right:auto; overflow-wrap:anywhere}
#asqm-trial-result:not(:empty) {padding:10px; border-left:3px solid #27877e; background:rgba(39,135,126,.08)}
@media(max-width:520px){#asqm-trial {padding:10px} #asqm-trial .form-control {font-size:16px} #asqm-trial-change {width:100%}}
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
            <h4>Regulation</h4>
            <label for="asqm-trial-profile">Latency profile</label>
            <select class="form-control" id="asqm-trial-profile" disabled>
                <option value="low-latency">Low latency</option>
                <option value="balanced">Balanced</option>
                <option value="performance">Performance</option>
                <option value="throughput">Throughput</option>
            </select>
            <label for="asqm-trial-interface">WAN interface</label>
            <input id="asqm-trial-interface" class="form-control" maxlength="15" placeholder="Automatic" disabled>
            <label for="asqm-trial-probe_targets">Three IPv4 probe targets</label>
            <input id="asqm-trial-probe_targets" class="form-control" maxlength="100" placeholder="Comma-separated addresses" disabled>
            <p class="text-muted">Use distinct addresses reachable through this WAN. Automatic detection uses the current route.</p>
        </section>
        <section>
            <h4>Bandwidth limits · Mbit/s</h4>
            <div class="trial-pair">
                <div><label for="asqm-trial-min_down">Download floor</label>
                <input class="form-control" id="asqm-trial-min_down" inputmode="decimal" maxlength="8" placeholder="Automatic" disabled></div>
                <div><label for="asqm-trial-max_down">Download ceiling</label>
                <input class="form-control" id="asqm-trial-max_down" inputmode="decimal" maxlength="8" placeholder="Automatic" disabled></div>
                <div><label for="asqm-trial-min_up">Upload floor</label>
                <input class="form-control" id="asqm-trial-min_up" inputmode="decimal" maxlength="8" placeholder="Automatic" disabled></div>
                <div><label for="asqm-trial-max_up">Upload ceiling</label>
                <input class="form-control" id="asqm-trial-max_up" inputmode="decimal" maxlength="8" placeholder="Automatic" disabled></div>
            </div>
            <p class="text-muted">Leave a field empty for automatic limits. The automatic floor is 20% of the starting rate. Use up to three decimal places. Each range must include the configured shaper rate.</p>
            <p>Isolated control · Active · 1 s samples · Manual start</p>
        </section>
    </div>
    <div class="trial-bar trial-note">
        <span id="asqm-trial-change" role="status"></span>
        <button id="asqm-trial-reset" type="button" class="btn btn-default" disabled>Discard changes</button>
        <button id="asqm-trial-save" type="button" class="btn btn-primary" disabled>Save</button>
    </div>
    <p class="trial-note">Changes apply only to this Beta. Returning to RC40 restores its original settings. Stop ends the session without saving rates to OPNsense.</p>
    <p class="text-muted">Use the SSH manager in /root/AdaptiveSQM for upgrades and rollback. Keep an independent console available.</p>
</div>
<script>
$(function(){
    "use strict";
    var base="/api/adaptivesqm/management/", busy=false, allowed=null;
    var keys=["profile","active","enable","interface","snapshot_interval","min_down","max_down","min_up","max_up","probe_targets"];
    var fields=["profile","interface","probe_targets","min_down","max_down","min_up","max_up"];
    var saved=null, token=null, active=false, dirty=false, retry=false, limit=0;
    function el(name){return $("#asqm-trial-"+name);}
    function fill(){
        fields.forEach(function(k){var v=saved?saved[k]:"";el(k).val(v==="auto"?"":v);});
        dirty=false;
    }
    function values(){
        var v={enable:"NO",active:"YES",snapshot_interval:"1"};
        fields.forEach(function(k){
            var value=String(el(k).val() || "").trim();
            if(k==="probe_targets"){value=value.split(",").map(function(a){return a.trim();}).join(",");}
            if(k.indexOf("min_")===0 || k.indexOf("max_")===0){value=value.replace(",",".");}
            if(!value && (k==="interface" || k.indexOf("min_")===0)){value="auto";}
            v[k]=value;
        });
        return v;
    }
    function problem(v){
        if(!v.profile || !/^[A-Za-z0-9_]{1,15}$/.test(v.interface)){return "Check the profile and interface name.";}
        var targets=v.probe_targets.split(",");
        if(targets.length!==3 || !targets.every(function(t,i){
            var parts=t.split(".");
            return targets.indexOf(t)===i && parts.length===4 && parts.every(function(o){
                return /^(0|[1-9][0-9]?[0-9]?)$/.test(o) && Number(o)<=255;
            });
        })){return "Enter three distinct IPv4 addresses.";}
        for(var i=0;i<2;i++){
            var side=i?"up":"down", lo=v["min_"+side], hi=v["max_"+side];
            function valid(x){return /^[0-9]{1,4}(\.[0-9]{1,3})?$/.test(x) && Number(x)>0 && Number(x)<=limit;}
            if((lo!=="auto" && !valid(lo)) || (hi!=="" && !valid(hi))){
                return "Enter 0.001 to "+limit+" Mbit/s or leave blank.";
            }
            if(lo!=="auto" && hi!=="" && Number(lo)>Number(hi)){return "The floor cannot exceed the ceiling.";}
        }
        return "";
    }
    function controls(){
        var v=values();
        dirty=!!token && fields.some(function(k){return v[k]!==saved[k];});
        var error=token?problem(v):"";
        el("refresh").prop("disabled",busy);
        fields.forEach(function(k){el(k).prop("disabled",busy || !token);});
        ["start","stop"].forEach(function(k){el(k).prop("disabled",busy || dirty || allowed!==k);});
        el("reset").prop("disabled",busy || !dirty);
        el("save").prop("disabled",busy || !token || !!error || (!dirty && !retry))
            .text(active?"Save and restart":"Save");
        el("change").text(busy?"Please wait…":!token?"Editing unavailable. Verify the migration and service state.":
            error || (dirty?"Unsaved changes":retry?"Interrupted save. Review and save again.":"Settings loaded"));
    }
    function clear(){
        allowed=null;token=null;saved=null;active=false;retry=false;
        fill();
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
            saved=r.settings;active=r.running;fill();
            var clean=r.reload_pending===false && r.setup_state==="no_pending_receipt" &&
                saved.enable==="NO" && saved.active==="YES" && saved.snapshot_interval==="1" &&
                (active || r.recovery_pending===false);
            allowed=active?"stop":clean && r.beta_editor!==false?"start":null;
            limit=r.rate_policy && r.rate_policy.automatic_max_mbps;
            if(clean && r.beta_editor===true && typeof r.revision==="string" && /^[a-f0-9]{64}$/.test(r.revision) &&
                Number.isFinite(limit) && limit>0){
                token=r.revision;retry=r.pending_edit===true;
            }
            el("state").text(active?"Running":clean?"Stopped":"Stopped · Check diagnostics before starting");
        }).fail(clear).always(function(){busy=false;controls();});
    }
    function submit(name,payload){
        busy=true;allowed=null;controls();el("result").text("Waiting for service…");
        ajaxCall(base+name,payload,function(r){
            el("result").text(r && typeof r.message==="string"?r.message:"Check service status before retrying.");
            busy=false;load();
        });
    }
    function request(name){
        if(busy || dirty || allowed!==name){return;}
        if(!window.confirm(name==="stop"?"End this session and restore the configured limits?":"Start active regulation? This may change WAN limits.")){return;}
        submit(name,{});
    }
    fields.forEach(function(k){el(k).on("input",controls).on("change",controls);});
    el("reset").on("click",function(){if(!busy){fill();controls();}});
    el("save").on("click",function(){
        controls();
        if(busy || !token || (!dirty && !retry) || problem(values())){return;}
        if(!window.confirm(active?"End this session, save settings and restart active regulation? WAN limits may change.":"Save Beta settings and leave the service stopped?")){return;}
        submit("save",{operation:active?"beta_apply":"beta_save",settings:values(),revision:token});
    });
    el("refresh").on("click",function(){if(!dirty || window.confirm("Discard unsaved changes and refresh?")){load();}});
    ["start","stop"].forEach(function(k){el(k).on("click",function(){request(k);});});
    load();
});
</script>

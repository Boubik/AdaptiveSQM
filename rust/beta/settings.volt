<style>
#asqm-trial .table {width:100%; table-layout:fixed; margin-bottom:0}
#asqm-trial .field-col {width:27%}
#asqm-trial td {vertical-align:middle; white-space:normal; overflow-wrap:anywhere}
#asqm-trial thead th {font-size:16px; padding:10px 8px}
#asqm-trial label {margin:0}
#asqm-trial .form-control, #asqm-trial .bootstrap-select, #asqm-trial .input-group {width:100%; max-width:346px}
#asqm-trial .input-group {display:table}
#asqm-trial .input-group .form-control {width:100%}
#asqm-trial .btn-link {padding:0 4px; vertical-align:baseline}
#asqm-trial [hidden] {display:none!important}
#asqm-trial .help-block {margin:5px 0 0; max-width:640px}
#asqm-trial .trial-actions {display:flex; align-items:center; flex-wrap:wrap; gap:8px}
#asqm-trial .trial-footer {padding:10px}
#asqm-trial-result {margin:0}
#asqm-trial-result:empty {display:none}
@media (max-width:680px) {
    #asqm-trial table, #asqm-trial tbody, #asqm-trial thead, #asqm-trial tr, #asqm-trial td, #asqm-trial th {display:block; width:100%}
    #asqm-trial colgroup {display:none}
    #asqm-trial tbody td+td {padding-top:2px; padding-bottom:9px; border-top:0}
    #asqm-trial .form-control, #asqm-trial .bootstrap-select, #asqm-trial .input-group {max-width:none; font-size:16px}
}
</style>
<div id="asqm-trial" class="tab-content content-box __mb">
    <div class="form-inline">
        <table class="table table-striped table-condensed">
            <colgroup><col class="field-col"><col></colgroup>
            <thead><tr><th colspan="2">
                <span class="pull-right">
                    <button id="asqm-trial-help" type="button" class="btn btn-link btn-xs" aria-pressed="false">
                        <small>full help</small> <i id="asqm-help-icon" class="fa fa-toggle-off fa-fw text-danger" aria-hidden="true"></i>
                    </button>
                </span>
                <b>General settings</b>
            </th></tr></thead>
            <tbody>
                <tr><td><b>Service</b></td><td>
                    <div class="trial-actions">
                        <span id="asqm-trial-state" class="label label-default" role="status">Loading…</span>
                        <span class="btn-group">
                            <button id="asqm-trial-start" class="btn btn-default btn-sm" type="button" aria-label="Start" title="Start" disabled><i class="fa fa-play fa-fw" aria-hidden="true"></i></button>
                            <button id="asqm-trial-stop" class="btn btn-default btn-sm" type="button" aria-label="Stop" title="Stop" disabled><i class="fa fa-stop fa-fw" aria-hidden="true"></i></button>
                            <button id="asqm-trial-refresh" class="btn btn-default btn-sm" type="button" aria-label="Refresh" title="Refresh"><i class="fa fa-refresh fa-fw" aria-hidden="true"></i></button>
                        </span>
                        <small class="text-muted">Beta 2 · Isolated · Active · 1 s · Manual start</small>
                    </div>
                </td></tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-profile-help" aria-controls="asqm-trial-profile-hint" aria-expanded="false" aria-label="Help for latency profile"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-profile">Latency profile</label></td>
                    <td>
                        <select class="selectpicker" id="asqm-trial-profile" data-width="100%" data-container="body" data-style="btn-default" disabled>
                            <option value="low-latency">Low latency</option>
                            <option value="balanced">Balanced</option>
                            <option value="performance">Performance</option>
                            <option value="throughput">Throughput</option>
                        </select>
                        <p id="asqm-trial-profile-hint" class="help-block" hidden>Choose the delay thresholds for congestion control. Lower thresholds favour latency over throughput.</p>
                    </td>
                </tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-interface-help" aria-controls="asqm-trial-interface-hint" aria-expanded="false" aria-label="Help for wan interface"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-interface">WAN interface</label></td>
                    <td>
                        <input type="text" id="asqm-trial-interface" class="form-control" maxlength="15" placeholder="Automatic" disabled>
                        <p id="asqm-trial-interface-hint" class="help-block" hidden>Leave empty for automatic detection or enter a device name such as pppoe0. The existing shaper binding must match.</p>
                    </td>
                </tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-probe_targets-help" aria-controls="asqm-trial-probe_targets-hint" aria-expanded="false" aria-label="Help for icmp targets"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-probe_targets">ICMP targets</label></td>
                    <td>
                        <input type="text" id="asqm-trial-probe_targets" class="form-control" maxlength="100" placeholder="Three IPv4 addresses" disabled>
                        <p id="asqm-trial-probe_targets-hint" class="help-block" hidden>Enter three distinct IPv4 addresses separated by commas. All three must route through this WAN.</p>
                    </td>
                </tr>
            </tbody>
        </table>
        <table class="table table-striped table-condensed">
            <colgroup><col class="field-col"><col></colgroup>
            <thead><tr><th colspan="2"><b>Bandwidth limits</b></th></tr></thead>
            <tbody>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-min_down-help" aria-controls="asqm-trial-min_down-hint" aria-expanded="false" aria-label="Help for minimum download"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-min_down">Minimum download</label></td>
                    <td>
                        <div class="input-group">
                            <input type="text" id="asqm-trial-min_down" class="form-control" inputmode="decimal" maxlength="8" placeholder="Automatic" aria-describedby="asqm-trial-min_down-unit" disabled>
                            <span id="asqm-trial-min_down-unit" class="input-group-addon">Mbit/s</span>
                        </div>
                        <p id="asqm-trial-min_down-hint" class="help-block" hidden>Leave empty for an automatic floor of 20% of the starting download rate.</p>
                    </td>
                </tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-max_down-help" aria-controls="asqm-trial-max_down-hint" aria-expanded="false" aria-label="Help for maximum download"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-max_down">Maximum download</label></td>
                    <td>
                        <div class="input-group">
                            <input type="text" id="asqm-trial-max_down" class="form-control" inputmode="decimal" maxlength="8" placeholder="Automatic" aria-describedby="asqm-trial-max_down-unit" disabled>
                            <span id="asqm-trial-max_down-unit" class="input-group-addon">Mbit/s</span>
                        </div>
                        <p id="asqm-trial-max_down-hint" class="help-block" hidden>Leave empty for an automatic ceiling. Include the configured download rate in the selected range.</p>
                    </td>
                </tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-min_up-help" aria-controls="asqm-trial-min_up-hint" aria-expanded="false" aria-label="Help for minimum upload"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-min_up">Minimum upload</label></td>
                    <td>
                        <div class="input-group">
                            <input type="text" id="asqm-trial-min_up" class="form-control" inputmode="decimal" maxlength="8" placeholder="Automatic" aria-describedby="asqm-trial-min_up-unit" disabled>
                            <span id="asqm-trial-min_up-unit" class="input-group-addon">Mbit/s</span>
                        </div>
                        <p id="asqm-trial-min_up-hint" class="help-block" hidden>Leave empty for an automatic floor of 20% of the starting upload rate.</p>
                    </td>
                </tr>
                <tr>
                    <td><button class="btn btn-link btn-xs" type="button" id="asqm-trial-max_up-help" aria-controls="asqm-trial-max_up-hint" aria-expanded="false" aria-label="Help for maximum upload"><i class="fa fa-info-circle fa-fw" aria-hidden="true"></i></button>
                        <label for="asqm-trial-max_up">Maximum upload</label></td>
                    <td>
                        <div class="input-group">
                            <input type="text" id="asqm-trial-max_up" class="form-control" inputmode="decimal" maxlength="8" placeholder="Automatic" aria-describedby="asqm-trial-max_up-unit" disabled>
                            <span id="asqm-trial-max_up-unit" class="input-group-addon">Mbit/s</span>
                        </div>
                        <p id="asqm-trial-max_up-hint" class="help-block" hidden>Leave empty for an automatic ceiling. Include the configured upload rate in the selected range.</p>
                    </td>
                </tr>
            </tbody>
        </table>
        <div class="trial-footer">
            <div class="trial-actions">
                <button id="asqm-trial-save" type="button" class="btn btn-primary" disabled>Save</button>
                <button id="asqm-trial-reset" type="button" class="btn btn-default" disabled>Discard changes</button>
                <span id="asqm-trial-change" class="text-muted" role="status"></span>
            </div>
            <p class="help-block">Saving while running ends this session and restarts the service. Returning to RC40 restores its original settings.</p>
            <p id="asqm-trial-result" role="status"></p>
        </div>
    </div>
</div>
<script>
$(function(){
    "use strict";
    var base="/api/adaptivesqm/management/", busy=false, allowed=null;
    var keys=["profile","active","enable","interface","snapshot_interval","min_down","max_down","min_up","max_up","probe_targets"];
    var fields=["profile","interface","probe_targets","min_down","max_down","min_up","max_up"];
    var saved=null, token=null, active=false, dirty=false, retry=false, limit=0;
    function el(name){return $("#asqm-trial-"+name);}
    var expanded={};
    function help(k,open){
        expanded[k]=open;
        el(k+"-hint").prop("hidden",!open);
        el(k+"-help").attr("aria-expanded",String(open));
        var all=fields.every(function(f){return expanded[f];});
        el("help").attr("aria-pressed",String(all));
        $("#asqm-help-icon").attr("class",all?"fa fa-toggle-on fa-fw text-success":"fa fa-toggle-off fa-fw text-danger");
    }
    fields.forEach(function(k){el(k+"-help").on("click",function(){help(k,!expanded[k]);});});
    el("help").on("click",function(){
        var open=el("help").attr("aria-pressed")!=="true";
        fields.forEach(function(k){help(k,open);});
    });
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
        if(typeof el("profile").selectpicker==="function"){el("profile").selectpicker("refresh");}
        el("change").attr("class",error?"text-danger":dirty || retry?"text-warning":"text-muted");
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
        el("state").attr("class","label label-default").text("Status unavailable");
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
            el("state").attr("class",active?"label label-success":clean?"label label-default":"label label-warning").text(active?"Running":clean?"Stopped":"Stopped · Check diagnostics before starting");
        }).fail(clear).always(function(){busy=false;controls();});
    }
    function submit(name,payload){
        busy=true;allowed=null;controls();el("result").text("Waiting for service…");
        ajaxCall(base+name,payload,function(r){
            el("result").attr("class",r && r.status==="ok"?"text-success":"text-danger").text(r && typeof r.message==="string"?r.message:"Check service status before retrying.");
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

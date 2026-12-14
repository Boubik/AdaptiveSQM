<style>
#asqm-service-actions .btn-success[disabled], #asqm-service-actions .btn-danger[disabled] { opacity: 1; }
</style>
<script>
$(function () {
    "use strict";
    var base="/api/adaptivesqm/management/", revision=null, busy=false, running=null, recovery=null, setup=null, reload=null;
    var fields=["enable","active","interface","profile","probe_targets","snapshot_interval","min_down","min_up","max_down","max_up"];
    function message(text){$("#asqm-settings-message").text(text);}
    function unknown(){revision=null;running=null;recovery=null;setup=null;reload=null;$("#asqm-setup-state").text("Unknown");$("#asqm-service-state").text("Unknown").removeClass("label-success label-danger");}
    function canApply(){
        return !busy && running===true && !!revision && recovery!==null &&
            reload===false && setup==="no_pending_receipt";
    }
    function buttons(){
        $("#asqm-apply").prop("disabled",!canApply());
        $("#asqm-start").removeClass("btn-success btn-default").addClass(running===true?"btn-success":"btn-default")
            .attr("title",running===true?"Service running":"Start")
            .attr("aria-label",running===true?"Service running":"Start");
        $("#asqm-stop").removeClass("btn-danger btn-default").addClass(running===false?"btn-danger":"btn-default")
            .attr("title",running===false?"Service stopped":"Stop")
            .attr("aria-label",running===false?"Service stopped":"Stop");
        $("#asqm-save").prop("disabled",busy || running!==false || !revision || recovery!==false || reload!==false);
        $("#asqm-start").prop("disabled",busy || running!==false || recovery!==false || reload!==false || setup!=="no_pending_receipt");
        $("#asqm-stop").prop("disabled",busy || running!==true);
        $("#asqm-restart").prop("disabled",busy || running!==true || reload!==false || setup!=="no_pending_receipt");
        $("#asqm-load").prop("disabled",busy);
        fields.forEach(function(k){$("#asqm-setting-"+k).prop("disabled",busy || !revision || (running!==false && !canApply()));});
        $(".selectpicker").selectpicker("refresh");
    }
    function load(){
        if(busy){return;}
        busy=true;buttons();
        $.ajax({url:base+"get",method:"GET",cache:false,dataType:"json",timeout:15000})
        .done(function(r){
            if(r.status!=="ok"){unknown();message(r.message||"Settings unavailable");return;}
            revision=r.revision;running=r.running;
            recovery=typeof r.recovery_pending==="boolean" ? r.recovery_pending : null;
            setup=r.setup_state;
            reload=typeof r.reload_pending==="boolean" ? r.reload_pending : null;
            var state=setup==="no_pending_receipt" ? "No pending setup receipt (live shaper not verified)" : setup==="setup_review_required" ? "Setup review required; start blocked" : "Unknown";
            if(recovery===true){state+=running ? " · Recovery journal present (normal during active operation)" : " · Recovery journal retained; resolve before save/start";}
            if(reload===true){state+=" · Shaper reload verification pending; start/save blocked";}
            $("#asqm-setup-state").text(state);
            fields.forEach(function(k){$("#asqm-setting-"+k).val(r.settings[k]);});
            $("#asqm-service-state").text(running?"Service running":"Service stopped").removeClass("label-success label-danger").addClass("label "+(running?"label-success":"label-danger"));
        }).fail(function(){unknown();message("Settings unavailable");})
        .always(function(){busy=false;buttons();});
    }
    function action(name,payload){
        if(busy){return;}
        busy=true;buttons();message("Operation in progress…");
        // OPNsense AJAX helper adds the normal CSRF protection.
        ajaxCall(base+name,payload,function(r){
            busy=false;
            message(r && r.message ? r.message : "Operation result unavailable; inspect status");
            load();
        });
    }
    function values(){
        var data={};
        fields.forEach(function(k){data[k]=String($("#asqm-setting-"+k).val());});
        return data;
    }
    $("#asqm-apply").on("click",function(){
        if(!canApply()){return;}
        if(window.confirm("Apply settings and restart AdaptiveSQM? This briefly interrupts regulation. Use independent console access.")){
            action("save",{revision:revision,settings:values(),operation:"apply_restart"});
        }
    });
    $("#asqm-save").on("click",function(){
        if(running!==false || !revision || recovery!==false || reload!==false){return;}
        action("save",{revision:revision,settings:values()});
    });
    ["start","stop","restart"].forEach(function(name){
        $("#asqm-"+name).on("click",function(){
            if(window.confirm("Confirm "+name+" of AdaptiveSQM. This may affect active network traffic. Use independent console access.")){
                action(name,{});
            }
        });
    });
    $("#asqm-load").on("click",load);
    // Reuse the native page header's service control slot without introducing
    // an unguarded second start/stop API or losing confirmation/error messages.
    var controls=$("#asqm-service-actions").detach();
    $("#service_status_container").append(controls);
    buttons();load();
});
</script>
<div class="tab-content content-box __mb">
    <div class="table-responsive">
        <table class="table table-striped opnsense_standard_table_form">
            <thead><tr><th colspan="2">Service management</th></tr></thead>
            <tbody>
                <tr><td>Service status</td><td><span id="asqm-service-state">Unknown</span>
                    <button id="asqm-load" class="btn btn-default btn-sm"><i class="fa fa-refresh"></i> Refresh</button></td></tr>
                <tr><td>Setup / recovery</td><td id="asqm-setup-state">Unknown</td></tr>
                <tr><td>Service actions</td><td>
                    <span id="asqm-service-actions" class="btn-group">
                        <button id="asqm-start" class="btn btn-sm btn-default" title="Start" aria-label="Start" disabled><i class="fa fa-play fa-fw"></i></button>
                        <button id="asqm-stop" class="btn btn-sm btn-default" title="Stop" aria-label="Stop" disabled><i class="fa fa-stop fa-fw"></i></button>
                        <button id="asqm-restart" class="btn btn-sm btn-default" title="Restart" aria-label="Restart" disabled><i class="fa fa-repeat fa-fw"></i></button>
                    </span>
                    <p class="help-block">Use independent console access. Apply & Restart performs a clean stop, saves settings and starts the service. Unresolved recovery blocks the operation.</p>
                </td></tr>
            </tbody>
            <thead><tr><th colspan="2">General settings</th></tr></thead>
            <tbody>
                <tr><td><label for="asqm-setting-enable">Autostart</label></td><td><select id="asqm-setting-enable" class="selectpicker" data-width="auto"><option value="YES">Enabled</option><option value="NO">Disabled</option></select></td></tr>
                <tr><td><label for="asqm-setting-active">Operating mode</label></td><td><select id="asqm-setting-active" class="selectpicker" data-width="auto"><option value="YES">Active</option><option value="NO">Observe only</option></select></td></tr>
                <tr><td><label for="asqm-setting-profile">Profile</label></td><td><select id="asqm-setting-profile" class="selectpicker" data-width="auto"><option value="low-latency">Low latency</option><option value="balanced">Balanced</option><option value="performance">Performance</option><option value="throughput">Throughput</option></select></td></tr>
                <tr><td><label for="asqm-setting-interface">WAN interface</label></td><td><input id="asqm-setting-interface" class="form-control" type="text" maxlength="15"><p class="help-block">auto or runtime interface name, e.g. pppoe0.</p></td></tr>
                <tr><td><label for="asqm-setting-probe_targets">ICMP targets</label></td><td><input id="asqm-setting-probe_targets" class="form-control" type="text" maxlength="60"><p class="help-block">Exactly three distinct IPv4 addresses separated by commas.</p></td></tr>
                <tr><td><label for="asqm-setting-snapshot_interval">Shaper check interval</label></td><td><select id="asqm-setting-snapshot_interval" class="selectpicker" data-width="auto"><option value="1">1 second</option><option value="2">2 seconds</option><option value="3">3 seconds</option><option value="4">4 seconds</option><option value="5">5 seconds</option></select></td></tr>
            </tbody>
            <thead><tr><th colspan="2">Bandwidth bounds (Mbit/s)</th></tr></thead>
            <tbody>
                <tr><td><label for="asqm-setting-min_down">Minimum download</label></td><td><input id="asqm-setting-min_down" class="form-control" type="text" maxlength="9"></td></tr>
                <tr><td><label for="asqm-setting-min_up">Minimum upload</label></td><td><input id="asqm-setting-min_up" class="form-control" type="text" maxlength="9"><p class="help-block">auto or a positive decimal rate.</p></td></tr>
                <tr><td><label for="asqm-setting-max_down">Maximum download</label></td><td><input id="asqm-setting-max_down" class="form-control" type="text" maxlength="9"></td></tr>
                <tr><td><label for="asqm-setting-max_up">Maximum upload</label></td><td><input id="asqm-setting-max_up" class="form-control" type="text" maxlength="9"><p class="help-block">Leave empty for no configured maximum.</p></td></tr>
                <tr><td></td><td><button id="asqm-save" class="btn btn-primary" disabled>Save</button>
                <button id="asqm-apply" class="btn btn-primary" disabled>Apply &amp; Restart</button>
                <p class="help-block">Save is available while stopped. Apply &amp; Restart is available while running and requires confirmation.</p><p id="asqm-settings-message" role="status"></p></td></tr>
            </tbody>
        </table>
    </div>
</div>

<div class="clearfix"></div>

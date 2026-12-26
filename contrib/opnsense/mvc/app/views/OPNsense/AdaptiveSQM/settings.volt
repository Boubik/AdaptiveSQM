<style>
#asqm-recover-start[hidden] { display: none !important; }
#asqm-service-actions .btn-success[disabled], #asqm-service-actions .btn-danger[disabled] { opacity: 1; }
/* Match the text inputs instead of deriving a button width from an
   initially disabled selection. Keep the label and caret fully visible. */
#asqm-settings .asqm-setting-control,
#asqm-settings .bootstrap-select.asqm-setting-control {
    width: 100% !important;
    max-width: 300px;
    box-sizing: border-box;
}
#asqm-settings .bootstrap-select.asqm-setting-control > .dropdown-toggle {
    width: 100%;
    min-height: 34px;
    padding-right: 28px;
}
#asqm-settings .bootstrap-select.asqm-setting-control .filter-option {
    text-align: left;
}
/* Prevent expanded help from renegotiating the form's column widths. */
#asqm-settings .asqm-settings-table {
    table-layout: fixed;
    width: 100%;
    min-width: 560px;
}
#asqm-settings .asqm-settings-label-column { width: 230px; }
#asqm-settings .asqm-settings-table td {
    vertical-align: top;
    overflow-wrap: anywhere;
}
#asqm-settings .asqm-rate-policy-text {
    white-space: normal;
    overflow-wrap: anywhere;
}
#asqm-settings .help-block[hidden] { display: none !important; }
</style>
<script>
$(function () {
    "use strict";
    var base="/api/adaptivesqm/management/", revision=null, busy=false, running=null, recovery=null, setup=null, reload=null;
    var stopPolicy=null, recoveryOffer=null;
    var fields=["enable","active","interface","profile","probe_targets","snapshot_interval","min_down","min_up","max_down","max_up"];
    function message(text){$("#asqm-settings-message").text(text);}
    function policyHelp(policy){
        var valid=policy && Number.isFinite(policy.automatic_max_mbps) &&
            policy.automatic_max_mbps>0 && policy.automatic_max_mbps<=100000 &&
            Number.isInteger(policy.no_gain_initial_seconds) && policy.no_gain_initial_seconds>0 &&
            Number.isInteger(policy.no_gain_max_seconds) &&
            policy.no_gain_max_seconds>=policy.no_gain_initial_seconds && policy.no_gain_max_seconds<=86400;
        var text=valid ? "Empty = automatic (default). AdaptiveSQM's current supported ceiling is "+
            policy.automatic_max_mbps+" Mbit/s per direction. This is not a measured link speed. "+
            "A numeric maximum is a hard limit. Increases require sustained demand and verified gain. "+
            "After a clean no-gain probe the retry delay grows from "+policy.no_gain_initial_seconds/60+
            " to at most "+policy.no_gain_max_seconds/60+" minutes; successful gains reset the backoff." :
            "Empty = automatic (default). Numeric maximum = hard limit. Effective technical ceiling unavailable.";
        $(".asqm-rate-policy-text").text(text);
        $(".asqm-rate-policy-info").attr("title",text);
    }
    function unknown(){$("#asqm-stop-progress").text("Unknown");recoveryOffer=null;$("#asqm-last-save").text("Unknown");stopPolicy=null;$("#asqm-policy-status").text("Unknown");policyHelp(null);revision=null;running=null;recovery=null;setup=null;reload=null;$("#asqm-setup-state").text("Unknown");$("#asqm-service-state").text("Unknown").removeClass("label-success label-danger");}
    // Never retain a previously valid revision or partially load a malformed reply.
    function validReply(r){
        return r && r.status==="ok" && typeof r.revision==="string" &&
            r.revision.length>0 && typeof r.running==="boolean" &&
            typeof r.recovery_pending==="boolean" && typeof r.reload_pending==="boolean" &&
            ["no_pending_receipt","setup_review_required"].indexOf(r.setup_state)>=0 &&
            r.settings && typeof r.settings==="object" &&
            fields.every(function(k){return typeof r.settings[k]==="string";});
    }
    function canApply(){
        return !busy && running===true && !!revision && recovery!==null &&
            reload===false && setup==="no_pending_receipt";
    }
    function canSave(){
        return !busy && running===false && !!revision && recovery===false && reload===false;
    }
    var automaticFields=["interface","min_down","min_up","max_down","max_up"];
    function buttons(){
        $("#asqm-apply").text(running===true?"Apply & Restart":"Apply").prop("disabled",!canApply() && !canSave());
        $("#asqm-start").removeClass("btn-success btn-default").addClass(running===true?"btn-success":"btn-default")
            .attr("title",running===true?"Service running":"Start")
            .attr("aria-label",running===true?"Service running":"Start");
        $("#asqm-stop").removeClass("btn-danger btn-default").addClass(running===false?"btn-danger":"btn-default")
            .attr("title",running===false?"Service stopped":"Stop")
            .attr("aria-label",running===false?"Service stopped":"Stop");
        $("#asqm-start").prop("disabled",busy || running!==false || recovery!==false || reload!==false || setup!=="no_pending_receipt");
        $("#asqm-recover-start").prop("hidden",!recoveryOffer).prop("disabled",busy || !recoveryOffer);
        $("#asqm-stop").prop("disabled",busy || running!==true);
        $("#asqm-restart").prop("disabled",busy || running!==true || reload!==false || setup!=="no_pending_receipt");
        $("#asqm-auto-apply").prop("disabled",busy || !stopPolicy || !stopPolicy.active || reload!==false);
        $("#asqm-policy-toggle").prop("disabled",busy || !stopPolicy || reload!==false);
        $("#asqm-load").prop("disabled",busy);
        fields.forEach(function(k){$("#asqm-setting-"+k).prop("disabled",busy || !revision || (running!==false && !canApply()));});
        $("#asqm-settings select.selectpicker").selectpicker("refresh");
    }
    function progressText(p,active){
        if(!active){return "Available during active operation";}
        if(!p){return "Waiting for fresh status";}
        if(p.reason==="checkpoint_missing"){return "Waiting for a saved checkpoint";}
        if(p.reason==="already_attempted"){return "Already attempted in this session";}
        function pair(v){return Array.isArray(v) && v.length===2 &&
            v.every(function(x){return Number.isFinite(x) && x>0 && x<=2000;});}
        if(!pair(p.initial_mbps) || !pair(p.target_mbps) || !Number.isInteger(p.windows) ||
           p.windows<0 || p.windows>16 || !Number.isInteger(p.span_seconds) || p.span_seconds<0 ||
           !Number.isInteger(p.cooldown_seconds) || p.cooldown_seconds<0){return "Unavailable";}
        var messages={pending:"Pending Apply review",unsettled:"Waiting for a settled checkpoint",
            cooldown:"Daily limit",small:"Below 3% change",stability:"Waiting for stable rates",
            check_on_stop:"History criteria met. Final checks on Stop"};
        var parts=["Initial "+p.initial_mbps.join(" / ")+" → saved target "+p.target_mbps.join(" / ")+" Mbit/s",
            p.windows+"/16 stable windows ("+Math.floor(p.span_seconds/60)+" min)",
            Object.prototype.hasOwnProperty.call(messages,p.reason)?messages[p.reason]:"Unavailable"];
        if(p.cooldown_seconds){parts.push("Cooldown "+Math.ceil(p.cooldown_seconds/60)+" min");}
        if(!stopPolicy || !stopPolicy.active){parts.push("Automatic save inactive");}
        else {parts.push(stopPolicy.auto_apply?"Automatic Apply on":"Manual Apply");}
        return parts.join(" · ");
    }
    function load(){
        if(busy){return;}
        busy=true;buttons();
        $.ajax({url:base+"get",method:"GET",cache:false,dataType:"json",timeout:15000})
        .done(function(r){
            if(!validReply(r)){unknown();message(r && typeof r.message==="string"?r.message:"Settings unavailable; refresh before retrying");return;}
            policyHelp(r.rate_policy);
            var last=r.stop_save;
            $("#asqm-last-save").text(last && Number.isSafeInteger(last.age_seconds) && last.age_seconds>=0 &&
                typeof last.message==="string" ? last.message+" ("+Math.floor(last.age_seconds/60)+" min ago at refresh)" :
                "No recorded result");
            var policy=r.stop_policy;
            stopPolicy=policy && typeof policy.enabled==="boolean" && typeof policy.active==="boolean" &&
                typeof policy.revision==="string" && /^[a-f0-9]{64}$/.test(policy.revision) ? policy : null;
            $("#asqm-auto-apply").text(stopPolicy && stopPolicy.auto_apply===true?"Disable automatic Apply":"Enable automatic Apply");
            $("#asqm-policy-toggle").text(stopPolicy && stopPolicy.enabled?"Disable":"Enable");
            $("#asqm-policy-status").text(!stopPolicy?"Unavailable":stopPolicy.active?"Enabled":
                stopPolicy.enabled?"Inactive after settings change. Disable and enable again.":"Disabled");
            $("#asqm-stop-progress").text(progressText(r.stop_progress,r.running));
            revision=r.revision;running=r.running;
            recovery=typeof r.recovery_pending==="boolean" ? r.recovery_pending : null;
            setup=r.setup_state;
            reload=typeof r.reload_pending==="boolean" ? r.reload_pending : null;
            var state=setup==="no_pending_receipt" ? "No pending setup receipt (live shaper not verified)" : setup==="setup_review_required" ? "Setup review required; start blocked" : "Unknown";
            if(recovery===true){state+=running ? " · Recovery journal present (normal during active operation)" : " · Recovery journal retained; resolve before save/start";}
            var offer=r.recovery_offer;
            recoveryOffer=!running && recovery && !reload && setup==="no_pending_receipt" &&
                offer && ["previous_boot","interrupted_reload"].indexOf(offer.kind)>=0 &&
                typeof offer.revision==="string" && /^[a-f0-9]{64}$/.test(offer.revision) ? offer : null;
            if(recoveryOffer){
                state=recoveryOffer.kind==="previous_boot"?"Previous boot journal":"Interrupted firewall reload";
                state+=" · Verify & Start requests a live check. A mismatch keeps the journal and blocks regulation.";
            }
            if(reload===true){
                state+=r.promotion_handoff && r.promotion_handoff.state==="verification_required" ?
                    " · Operating-rate promotion pending; inspect native review, Apply if required, then verify before start/save" :
                    " · Shaper reload verification pending; start/save blocked";
            }
            $("#asqm-setup-state").text(state);
            fields.forEach(function(k){var v=r.settings[k];$("#asqm-setting-"+k).val(automaticFields.indexOf(k)>=0 && v==="auto"?"":v);});
            $("#asqm-service-state").text(running?"Service running":"Service stopped").removeClass("label-success label-danger").addClass("label "+(running?"label-success":"label-danger"));
        }).fail(function(){unknown();message("Settings unavailable");})
        .always(function(){busy=false;buttons();});
    }
    function action(name,payload){
        if(busy || running===null){return;}
        busy=true;buttons();message("Operation in progress…");
        // OPNsense AJAX helper adds the normal CSRF protection.
        ajaxCall(base+name,payload,function(r){
            busy=false;
            message(r && r.message ? r.message : "Operation result unavailable; inspect status");
            load();
        });
    }
    $("#asqm-recover-start").on("click",function(){
        if(busy || !recoveryOffer){return;}
        if(window.confirm("Verify recovery and start AdaptiveSQM if safe? This can change traffic limits. Use independent console access.")){
            action("save",{operation:"recovery_start",kind:recoveryOffer.kind,revision:recoveryOffer.revision});
        }
    });
    $("#asqm-policy-toggle").on("click",function(){
        if(busy || !stopPolicy || reload!==false || !revision){return;}
        if(!stopPolicy.enabled && !window.confirm("Allow Stop to save stable rates to OPNsense? Manual Shaper Apply and CLI verification may be required before starting again.")){return;}
        action("save",{operation:"stop_policy",revision:stopPolicy.revision,enabled:!stopPolicy.enabled});
    });
    $("#asqm-auto-apply").on("click",function(){
        if(busy || !stopPolicy || !stopPolicy.active || reload!==false || !revision){return;}
        var enable=stopPolicy.auto_apply!==true;
        if(enable && !window.confirm("After a successful Stop save, reload Shaper and IPFW? This may interrupt other traffic. Use independent console access.")){return;}
        action("save",{operation:"stop_policy",revision:stopPolicy.revision,enabled:true,auto_apply:enable});
    });
    function values(){
        var data={};
        fields.forEach(function(k){data[k]=String($("#asqm-setting-"+k).val());});
        ["interface","min_down","min_up"].forEach(function(k){if(data[k]===""){data[k]="auto";}});
        return data;
    }
    $("#asqm-apply").on("click",function(){
        if(canSave()){action("save",{revision:revision,settings:values()});return;}
        if(!canApply()){return;}
        if(window.confirm("Apply settings and restart AdaptiveSQM? This briefly interrupts regulation. Use independent console access.")){
            action("save",{revision:revision,settings:values(),operation:"apply_restart"});
        }
    });
    ["start","stop","restart"].forEach(function(name){
        $("#asqm-"+name).on("click",function(){
            if(busy || $("#asqm-"+name).prop("disabled")){return;}
            if(window.confirm("Confirm "+name+" of AdaptiveSQM. This may affect active network traffic. Use independent console access.")){
                action(name,{});
            }
        });
    });
    $(".asqm-rate-policy-info").on("click",function(){
        var button=$(this),expanded=button.attr("aria-expanded")==="true";
        button.attr("aria-expanded",String(!expanded));
        $("#"+button.attr("aria-controls")).prop("hidden",expanded);
    });
    policyHelp(null);
    $("#asqm-load").on("click",load);
    // Reuse the native page header's service control slot without introducing
    // an unguarded second start/stop API or losing confirmation/error messages.
    var controls=$("#asqm-service-actions").detach();
    $("#service_status_container").append(controls);
    buttons();load();
});
</script>
<div id="asqm-settings" class="tab-content content-box __mb">
    <div class="table-responsive">
        <table class="table table-striped opnsense_standard_table_form asqm-settings-table">
            <colgroup><col class="asqm-settings-label-column"><col></colgroup>
            <thead><tr><th colspan="2">Service management</th></tr></thead>
            <tbody>
                <tr><td>Service status</td><td><span id="asqm-service-state">Unknown</span>
                    <button id="asqm-load" class="btn btn-default btn-sm"><i class="fa fa-refresh"></i> Refresh</button></td></tr>
                <tr><td>Setup / recovery</td><td id="asqm-setup-state">Unknown</td></tr>
                <tr><td>Save stable rates on Stop</td><td><span id="asqm-policy-status">Unknown</span>
                    <button id="asqm-policy-toggle" class="btn btn-default btn-sm" disabled>Enable</button>
                    <button id="asqm-auto-apply" class="btn btn-default btn-sm" disabled>Enable automatic Apply</button>
                    <p class="help-block">Explicit Stop only. Requires isolated active mode and disabled autostart. Saves after 15 stable minutes and a 3% change, at most once daily. Automatic Apply also reloads IPFW. If disabled or verification fails, inspect the pending save via CLI before restart. Changing settings can deactivate this option.</p></td></tr>
                <tr><td>Stop save estimate</td><td><span id="asqm-stop-progress">Unknown</span>
                    <div class="help-block">At refresh only. Final checks include current binding, checkpoint scope, live limits and a clean Stop.</div></td></tr>
                <tr><td>Last automatic save attempt</td><td id="asqm-last-save">Unknown</td></tr>
                <tr><td>Service actions</td><td>
                    <span id="asqm-service-actions" class="btn-group">
                        <button id="asqm-start" class="btn btn-sm btn-default" title="Start" aria-label="Start" disabled><i class="fa fa-play fa-fw"></i></button>
                        <button id="asqm-stop" class="btn btn-sm btn-default" title="Stop" aria-label="Stop" disabled><i class="fa fa-stop fa-fw"></i></button>
                        <button id="asqm-restart" class="btn btn-sm btn-default" title="Restart" aria-label="Restart" disabled><i class="fa fa-repeat fa-fw"></i></button>
                    </span>
                    <button id="asqm-recover-start" type="button" class="btn btn-sm btn-warning" hidden disabled>Verify &amp; Start</button>
                    <p class="help-block">Use independent console access. Apply & Restart performs a clean stop, saves settings and starts the service. Unresolved recovery blocks the operation.</p>
                </td></tr>
            </tbody>
            <thead><tr><th colspan="2">General settings</th></tr></thead>
            <tbody>
                <tr><td><label for="asqm-setting-enable">Autostart</label></td><td><select id="asqm-setting-enable" class="selectpicker asqm-setting-control" data-width="300px" data-style="btn-default"><option value="YES">Enabled</option><option value="NO">Disabled</option></select></td></tr>
                <tr><td><label for="asqm-setting-active">Operating mode</label></td><td><select id="asqm-setting-active" class="selectpicker asqm-setting-control" data-width="300px" data-style="btn-default"><option value="YES">Active</option><option value="NO">Observe only</option></select></td></tr>
                <tr><td><label for="asqm-setting-profile">Profile</label></td><td><select id="asqm-setting-profile" class="selectpicker asqm-setting-control" data-width="300px" data-style="btn-default"><option value="low-latency">Low latency</option><option value="balanced">Balanced</option><option value="performance">Performance</option><option value="throughput">Throughput</option></select></td></tr>
                <tr><td><label for="asqm-setting-interface">WAN interface</label></td><td><input id="asqm-setting-interface" class="form-control asqm-setting-control" type="text" maxlength="15" placeholder="Automatic"><p class="help-block">Leave empty for automatic detection, or enter a runtime interface name (e.g. pppoe0).</p></td></tr>
                <tr><td><label for="asqm-setting-probe_targets">ICMP targets</label></td><td><input id="asqm-setting-probe_targets" class="form-control asqm-setting-control" type="text" maxlength="60"><p class="help-block">Exactly three distinct IPv4 addresses separated by commas.</p></td></tr>
                <tr><td><label for="asqm-setting-snapshot_interval">Shaper check interval</label></td><td><select id="asqm-setting-snapshot_interval" class="selectpicker asqm-setting-control" data-width="300px" data-style="btn-default"><option value="1">1 second</option><option value="2">2 seconds</option><option value="3">3 seconds</option><option value="4">4 seconds</option><option value="5">5 seconds</option></select></td></tr>
            </tbody>
            <thead><tr><th colspan="2">Bandwidth bounds (Mbit/s)</th></tr></thead>
            <tbody>
                <tr><td><label for="asqm-setting-min_down">Minimum download</label></td><td><input id="asqm-setting-min_down" class="form-control asqm-setting-control" type="text" maxlength="9" placeholder="Automatic"></td></tr>
                <tr><td><label for="asqm-setting-min_up">Minimum upload</label></td><td><input id="asqm-setting-min_up" class="form-control asqm-setting-control" type="text" maxlength="9" placeholder="Automatic"><p class="help-block">Leave empty for automatic minimum, or enter a positive decimal rate.</p></td></tr>
                <tr><td><label for="asqm-setting-max_down">Maximum download</label> <button type="button" class="btn btn-link btn-xs asqm-rate-policy-info" aria-label="Maximum download information" aria-expanded="false" aria-controls="asqm-max-down-info"><i class="fa fa-info-circle"></i></button></td><td><input id="asqm-setting-max_down" class="form-control asqm-setting-control" type="text" maxlength="9" placeholder="Automatic"><p id="asqm-max-down-info" class="help-block asqm-rate-policy-text" hidden></p></td></tr>
                <tr><td><label for="asqm-setting-max_up">Maximum upload</label> <button type="button" class="btn btn-link btn-xs asqm-rate-policy-info" aria-label="Maximum upload information" aria-expanded="false" aria-controls="asqm-max-up-info"><i class="fa fa-info-circle"></i></button></td><td><input id="asqm-setting-max_up" class="form-control asqm-setting-control" type="text" maxlength="9" placeholder="Automatic"><p id="asqm-max-up-info" class="help-block asqm-rate-policy-text" hidden></p></td></tr>
                <tr><td></td><td><button id="asqm-apply" class="btn btn-primary" disabled>Apply</button>
                <p class="help-block">Apply saves settings while stopped. While running, Apply &amp; Restart requires confirmation.</p><p id="asqm-settings-message" role="status"></p></td></tr>
            </tbody>
        </table>
    </div>
</div>

<div class="clearfix"></div>

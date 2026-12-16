<script>
$(function () {
    "use strict";
    var base="/api/adaptivesqm/diagnostics/", busy=false;
    var checks=["interface","route","shaper","counters","bounds"];
    function check(name, render) {
        $.ajax({url:base+name,method:"GET",dataType:"json",cache:false,timeout:40000})
          .done(function(r){render(r && r.available===true ? r : null);})
          .fail(function(){render(null);})
          .always(function(){busy=false;$("#asqm-doctor,#asqm-setup").prop("disabled",false);});
    }
    function status(id,ok) {
        $(id).text(ok===true?"Passed":ok===false?"Failed":"Unknown")
          .removeClass("text-success text-danger text-muted").addClass(ok===true?"text-success":ok===false?"text-danger":"text-muted");
    }
    $("#asqm-doctor").on("click",function(){
        if(busy){return;} busy=true;$("#asqm-doctor,#asqm-setup").prop("disabled",true);
        checks.forEach(function(k){status("#asqm-check-"+k,null);});
        $("#asqm-journal").text("Unknown");
        $("#asqm-doctor-state").removeClass("text-success text-danger text-muted").text("Checking…");
        check("doctor",function(r){
            checks.forEach(function(k){status("#asqm-check-"+k,r && r.checks ? r.checks[k]:null);});
            status("#asqm-doctor-state",r?r.ok:null);
            $("#asqm-journal").text(r && r.recovery_journal_present===true?"Present — may be normal during active operation":r && r.recovery_journal_present===false?"Not present":"Unknown");
        });
    });
    $("#asqm-setup").on("click",function(){
        if(busy){return;} busy=true;$("#asqm-doctor,#asqm-setup").prop("disabled",true);
        $("#asqm-setup-state").text("Checking…");
        $("#asqm-setup-action").text("—");
        check("setup",function(r){
            $("#asqm-setup-state").text(r && typeof r.state==="string"?r.state:"Unavailable");
            $("#asqm-setup-action").text(r && typeof r.proposed_action==="string"?r.proposed_action:"—");
        });
    });
});
</script>
<div class="content-box __mb">
    <table class="table table-striped opnsense_standard_table_form">
        <thead><tr><th colspan="2">Runtime checks</th></tr></thead>
        <tbody>
            <tr><td>Doctor</td><td><button id="asqm-doctor" class="btn btn-primary"><i class="fa fa-stethoscope"></i> Run checks</button> <span id="asqm-doctor-state" role="status">Not run</span></td></tr>
            <tr><td>WAN interface</td><td id="asqm-check-interface">—</td></tr>
            <tr><td>Probe routing</td><td id="asqm-check-route">—</td></tr>
            <tr><td>Shaper identity</td><td id="asqm-check-shaper">—</td></tr>
            <tr><td>Traffic counters</td><td id="asqm-check-counters">—</td></tr>
            <tr><td>Bandwidth bounds</td><td id="asqm-check-bounds">—</td></tr>
            <tr><td>Recovery journal</td><td id="asqm-journal">—</td></tr>
        </tbody>
        <thead><tr><th colspan="2">Shaper setup preview</th></tr></thead>
        <tbody>
            <tr><td>Setup</td><td><button id="asqm-setup" class="btn btn-default"><i class="fa fa-search"></i> Inspect configuration</button></td></tr>
            <tr><td>State</td><td id="asqm-setup-state" role="status">Not run</td></tr>
            <tr><td>Proposed action</td><td id="asqm-setup-action">—</td></tr>
            <tr><td></td><td class="help-block">Read-only checks. No reload, service restart, configuration or rate changes. Doctor does not establish Internet reachability or journal ownership.</td></tr>
        </tbody>
    </table>
</div>

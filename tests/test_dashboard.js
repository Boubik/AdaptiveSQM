// Execute the actual Volt script with a deterministic browser/network harness.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const view = fs.readFileSync(process.argv[3] || path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/index.volt"),"utf8");
const source = view.match(/<script>([\s\S]*?)<\/script>/)[1];

function harness(initial={},script=source,Clock=Date) {
    let seq=0, requests=[], posts=[], timers=new Map(), storage=new Map(Object.entries(initial)), controls=new Map(), nodes=new Map(), window={confirm:()=>true};
    function node() {
        return {children:[],attrs:{},textContent:"",
            get firstChild(){return this.children[0]||null;},
            appendChild(child){this.children.push(child);},
            removeChild(child){this.children.splice(this.children.indexOf(child),1);},
            setAttribute(key,value){this.attrs[key]=String(value);}};
    }
    function $(selector) {
        if (typeof selector==="function") {selector();return;}
        if (selector && typeof selector==="object" && selector.events) {return selector;}
        if (!controls.has(selector)) {
            let c={events:{},props:{},classes:new Set(),attrs:{},value:"",label:"",
                addClass(v){v.split(" ").forEach(k=>this.classes.add(k));return this;},
                removeClass(v){v.split(" ").forEach(k=>this.classes.delete(k));return this;},
                attr(k,v){if(arguments.length===1){return this.attrs[k];}this.attrs[k]=v;return this;},detach(){return this;},
                on(k,fn){this.events[k]=fn;return this;},
                prop(k,v){if(arguments.length===1){return this.props[k];}this.props[k]=v;return this;},
                val(v){if(arguments.length===0){return this.value;}this.value=v;return this;},
                text(v){this.label=v;return this;},
                empty(){return this;},append(){return this;},appendTo(){return this;},selectpicker(){return this;}};
            controls.set(selector,c);
        }
        return controls.get(selector);
    }
    $.ajax=function(options) {
        const req={options,done(fn){this.success=fn;return this;},fail(fn){this.failure=fn;return this;},always(fn){this.complete=fn;return this;}};
        requests.push(req);
        return req;
    };
    const document={hidden:false};
    vm.runInNewContext(script,{$,window,Date:Clock,Number,JSON,Math,
        ajaxCall:(url,payload,callback)=>posts.push({url,payload,callback}),
        document:Object.assign(document,{getElementById:id=>{if(!nodes.has(id)){nodes.set(id,node());}return nodes.get(id);},createElementNS:node,createElement:node}),
        localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},
        setTimeout:(fn,ms)=>{const id=++seq;timers.set(id,{fn,ms});return id;},
        clearTimeout:id=>timers.delete(id)});
    return {requests,posts,timers,storage,controls,nodes,window,document,
        control(id){return controls.get("#asqm-"+id);},
        event(id,k,context){this.control(id).events[k].call(context);},
        fire(){const [id,t]=timers.entries().next().value;timers.delete(id);t.fn();},
        finish(i){const r=requests[i];r.success({status:"ok",overview:{available:false,history_available:true,history:[]}});r.complete();}
    };
}

const h=harness();
assert.equal(h.requests.length,1);
assert.equal(h.requests[0].options.method,"GET");
assert.equal(h.timers.size,0);
h.event("refresh","click");
assert.equal(h.requests.length,1,"no overlapping request");
h.finish(0);
assert.equal([...h.timers.values()][0].ms,15000);
h.event("interval","change",{value:"30"});
assert.equal(h.timers.size,1);
assert.equal([...h.timers.values()][0].ms,30000);
h.event("auto","change",{checked:false});
assert.equal(h.timers.size,0);
assert.match(h.control("refresh-mode").label,/Paused/);
h.event("refresh","click");
assert.equal(h.requests.length,2);
h.finish(1);
assert.equal(h.timers.size,0,"manual refresh stays paused");
h.event("auto","change",{checked:true});
h.fire();
assert.equal(h.requests.length,3);
h.controls.get(h.window).events.pagehide();
h.requests[2].complete();
assert.equal(h.timers.size,0,"no timer after navigation");
let clockMs=100000;
class Clock extends Date {static now(){return clockMs;}}
const timed=harness({},source,Clock);
timed.finish(0);
for(let n=1;n<=4;n++){
    clockMs+=15000;
    timed.fire();
    assert.match(timed.requests[n].options.url,n===4?/range=recent$/:/range=live$/);
    timed.requests[n].success({status:"ok",overview:{available:false,history_range:n===4?"recent":"live",history_available:n===4,history:[]}});
    timed.requests[n].complete();
}
const light=harness();
light.finish(0);
light.fire();
assert.match(light.requests[1].options.url,/range=live$/);
light.requests[1].success({status:"ok",overview:{available:true,history_range:"live",history:[],
    sample:{diagnostics:{command_rates:{ping:3,netstat:1,ifconfig:2,route:6,ipfw:5}}}}});
light.requests[1].complete();
assert.match(light.control("command-rates").label,/ping 3.00/);
light.document.hidden=true;
light.controls.get(light.document).events.visibilitychange();
assert.equal(light.timers.size,0);
light.document.hidden=false;
light.controls.get(light.document).events.visibilitychange();
assert.match(light.requests[2].options.url,/range=recent$/);
light.finish(2);
light.fire();
light.requests[3].failure();
light.requests[3].complete();
light.fire();
assert.match(light.requests[4].options.url,/range=recent$/);
const paused=harness({"adaptivesqm.auto":"false","adaptivesqm.interval":"60","adaptivesqm.range":"15"});
assert.equal(paused.control("auto").props.checked,false);
assert.equal(paused.control("interval").value,"60");
assert.equal(paused.control("range").value,"15");
paused.finish(0);
assert.equal(paused.timers.size,0);
console.log("Dashboard refresh and preference tests passed");

const settings = fs.readFileSync(path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/settings.volt"),"utf8");
new vm.Script(settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
console.log("Settings script syntax passed");

for (const name of ["diagnostics","logs"]) {
    const template=fs.readFileSync(path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/"+name+".volt"),"utf8");
    new vm.Script(template.match(/<script>([\s\S]*?)<\/script>/)[1]);
}
console.log("Diagnostics and logs script syntax passed");

const archive=harness({"adaptivesqm.range":"43200","adaptivesqm.interval":"15"});
assert.match(archive.requests[0].options.url,/range=month$/);
archive.finish(0);
assert.equal([...archive.timers.values()][0].ms,60000);
archive.event("auto","change",{checked:false});
archive.event("range","change",{value:"1440"});
assert.match(archive.requests[1].options.url,/range=day$/);
archive.event("range","change",{value:"10080"});
assert.equal(archive.requests.length,2);
archive.finish(1);
assert.match(archive.requests[2].options.url,/range=week$/);
archive.finish(2);
assert.equal(archive.timers.size,0);
console.log("Archive range and refresh tests passed");

for (const id of ["runtime","advanced"]) {
    assert.match(view,new RegExp('<details id="asqm-'+id+'" class="asqm-disclosure"><summary>'));
}
assert.match(view,/\.asqm-disclosure > summary::before/);
assert.match(view,/\.asqm-disclosure\[open\] > summary::before/);
assert.match(view,/summary:focus-visible/);
const disclosures=harness();
disclosures.finish(0);
disclosures.event("advanced","toggle");
assert.equal(disclosures.requests.length,1,"opening details redraws existing data without network request");
assert.ok(view.indexOf("Connection history") < view.indexOf('id="asqm-runtime"'),
    "primary charts precede technical runtime diagnostics");
console.log("Native disclosure affordance and no-extra-request tests passed");

const costs38=harness({"adaptivesqm.range":"1440"});
costs38.nodes.set("asqm-advanced",{open:true});
const rows38=Array.from({length:20},(_,i)=>{
    const seconds=i===0?900:60, cpu=i===0?8:1, ipfw=i===0?5:0;
    return {updated_at:Date.now()/1000-60-900*i,diagnostics:{
        resources:{seconds,cpu,payload_bytes:100,peak:70},
        activity:{seconds,ipfw_calls:ipfw,route_calls:1,total_calls:ipfw+1,
                  ping_calls:0,netstat_calls:0,ifconfig_calls:0}}};
});
rows38.push({updated_at:rows38[19].updated_at-900,diagnostics:{
    activity:{seconds:900,total_calls:800,ipfw_calls:800}}});
costs38.requests[0].success({status:"ok",overview:{available:false,history_available:true,
    history_range:"day",history:rows38}});
costs38.requests[0].complete();
assert.match(costs38.control("cost-cpu-summary").label,/34.00 measured min.*P95 of averages 8.00%.*44.12%/);
assert.match(costs38.control("cli-total-summary").label,/34.00 measured min.*P95 of averages 6.00.*ipfw .*2.21/);
assert.equal(costs38.requests.length,1);
const dayCosts=harness({"adaptivesqm.range":"1440"});
dayCosts.nodes.set("asqm-advanced",{open:true});
const stamp=Date.now()/1000-60;
const windowRow={updated_at:stamp,diagnostics:{resources:{seconds:900,payload_bytes:1048576,cpu:2,peak:70}}};
dayCosts.requests[0].success({status:"ok",overview:{available:false,history_available:true,history_range:"day",
    history:[windowRow,windowRow,{updated_at:stamp-900,diagnostics:{resources:{seconds:300,payload_bytes:0,cpu:6,peak:55}}},{updated_at:stamp-1800,diagnostics:{}}]}});
dayCosts.requests[0].complete();
assert.match(dayCosts.control("day-bytes").label,/1.00 MiB over 0.33 measured hours \(3.00 MiB\/h\). Weighted CPU 3.00% over 0.33 h. Buckets averaging above 5% CPU cover 5.00 measured min. Peak RSS 70.00 MiB/);
assert.equal(dayCosts.control("volume-panel").props.hidden,false);
assert.equal(dayCosts.control("cli-total-summary").props.hidden,true);
assert.doesNotMatch(dayCosts.control("cost-cpu-summary").label,/P95/);
const resourceKey=key=>dayCosts.control("cost-cpu-chart").events.keydown({key,preventDefault(){}});
resourceKey("End");
assert.match(dayCosts.control("volume-chart-inspect").label,/Recorded payload: 1 MiB/);
assert.match(dayCosts.control("cost-peak-chart-inspect").label,/Broker peak RSS: 70 MiB/);
resourceKey("ArrowLeft");
assert.match(dayCosts.control("volume-chart-inspect").label,/Recorded payload: 0 MiB/);
resourceKey("Home");
assert.match(dayCosts.control("volume-chart-inspect").label,/Recorded payload: —/);
resourceKey("Escape");
assert.equal(dayCosts.control("volume-chart-inspect").label,"");
assert.equal(dayCosts.requests.length,1);
const versions=harness();
versions.nodes.set("asqm-advanced",{open:true});
const measured=(age,release,seconds,cpu,payload_bytes)=>({updated_at:stamp-age,release,
    diagnostics:{resources:{seconds,cpu,payload_bytes}}});
versions.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:[
    measured(240,"1.21.0-rc25",120,1,1048576),measured(120,"1.21.0-rc25",60,4,0),
    measured(60,"<script>",60,3,1024),measured(0,"1.21.0-rc35",60,0,0)]}});
versions.requests[0].complete();
const releaseRows=ui=>ui.nodes.get("asqm-release-rows").children;
const labelTree=node=>[node.textContent,...node.children.map(labelTree)].join("").trim();
const releaseWidths=row=>row.children.slice(1).map(cell=>cell.children[1]?.children[0]?.attrs.width);
assert.equal(versions.control("release-costs").props.hidden,false);
assert.equal(releaseRows(versions).length,2);
assert.match(labelTree(releaseRows(versions)[0]),/rc25.*3.00 measured min.*CPU 2.00%.*Payload 20.00 MiB.h.*CLI —/);
assert.match(labelTree(releaseRows(versions)[1]),/rc35.*1.00 measured min.*CPU 0.00%.*Payload 0.00 MiB.h/);
assert.deepEqual(releaseWidths(releaseRows(versions)[0]),["100%","100%",undefined]);
assert.deepEqual(releaseWidths(releaseRows(versions)[1]),["0%","0%",undefined]);
assert.equal(dayCosts.control("release-costs").props.hidden,true);
assert.doesNotMatch(labelTree(versions.nodes.get("asqm-release-rows")),/P95|script>/);
versions.event("refresh","click");
versions.finish(1);
assert.equal(releaseRows(versions).length,0);
assert.equal(versions.control("release-costs").props.hidden,true);
const percentiles=harness();
percentiles.nodes.set("asqm-advanced",{open:true});
const seriesByRelease=Array.from({length:20},(_,i)=>measured((21-i)*60,"1.22.0-rc11",60,i===0?9:5,0));
seriesByRelease.push(measured(60,"1.22.0-rc12",60,0,0));
percentiles.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:seriesByRelease}});
percentiles.requests[0].complete();
assert.match(labelTree(releaseRows(percentiles)[0]),/rc11.*5.00% of time above 5%.*P95 of averages 5.00%/);
assert.match(labelTree(releaseRows(percentiles)[1]),/rc12.*0.00% of time above 5%/);
assert.doesNotMatch(labelTree(releaseRows(percentiles)[1]),/P95/);
const compareCalls=harness();
compareCalls.nodes.set("asqm-advanced",{open:true});
const withCalls=(age,release,cpu,seconds,rate,total=rate)=>{
    const row=measured(age,release,60,cpu,0);
    row.diagnostics.activity={seconds,total_calls:total,route_calls:rate,ipfw_calls:0,netstat_calls:0,ifconfig_calls:0,ping_calls:0};
    return row;
};
compareCalls.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:[
    withCalls(240,"1.22.0-rc11",2,30,4),withCalls(180,"1.22.0-rc11",2,90,0),
    withCalls(120,"1.22.0-rc12",4,60,2),withCalls(60,"1.22.0-rc13",0,59,3),
    withCalls(0,"1.22.0-rc13",0,60,3,7)]}});
compareCalls.requests[0].complete();
assert.deepEqual(releaseWidths(releaseRows(compareCalls)[0]),["50%","0%","50%"]);
assert.match(labelTree(releaseRows(compareCalls)[0]),/CLI 1.00 calls.s2.00 measured min/);
assert.match(labelTree(releaseRows(compareCalls)[2]),/CLI —/);
const crowded=harness();
crowded.nodes.set("asqm-advanced",{open:true});
crowded.requests[0].success({status:"ok",overview:{available:false,history_available:true,
    history:Array.from({length:5},(_,i)=>measured(i*60,"1.22.0-rc"+i,60,0,0))}});
assert.equal(crowded.control("release-costs").props.hidden,true);
assert.equal(releaseRows(crowded).length,0);
for(const [activity,hidden] of [
    [{rules:0,fast:0,ipfw_calls:0,netstat_calls:0,total_calls:0},true],
    [{rules:1,fast:2,ipfw_calls:2,netstat_calls:1,total_calls:1},true],
    [{rules:1,fast:null,ipfw_calls:1,total_calls:1},true],
    [{rules:1,fast:0,ipfw_calls:0,netstat_calls:0,total_calls:1},false]
]){
    const shares=harness();
    shares.nodes.set("asqm-advanced",{open:true});
    shares.requests[0].success({status:"ok",overview:{available:false,history_available:true,
        history:[{updated_at:Date.now()/1000-1,diagnostics:{activity}}]}});
    shares.requests[0].complete();
    for(const id of ["fast-share-panel","cli-share-panel"]) assert.equal(shares.control(id).props.hidden,hidden);
}
const graphs=harness();
graphs.nodes.set("asqm-advanced",{open:true});
const now=Date.now()/1000-1;
const reply=graphs.requests[0];
reply.success({status:"ok",overview:{available:false,history_available:true,history:[
    {updated_at:now,diagnostics:{cpu_core_fraction:0.12,activity:{route_calls:0,ipfw_calls:1.2,ifconfig_calls:0,netstat_calls:0.25,total_calls:1.45,ping_calls:0,native_sends:2.84,native_pct:100,cli_pct:0,rounds:52,load:10,rules:14,fast:12,inputs:0,outputs:2,fallbacks:0,recoveries:0},resources:{cpu:2.1,payload:0,peak:56,route:0.1,shaper:0.3,echo:0}},probe_no_reply_pct:0,rtt_variation_ms:null}
]}});
reply.complete();
assert.equal(graphs.control("adapter-panel").props.hidden,false);
for(const key of ["fast-share","cli-share","block","returns","rules","rounds","probe-share","probe-rate","commands","wan-cli","cli-total"]) assert.equal(graphs.control(key+"-panel").props.hidden,false);
assert.equal(graphs.control("cpu-panel").props.hidden,false);
for(const key of ["cpu","payload","peak"]) assert.equal(graphs.control("cost-"+key+"-panel").props.hidden,false);
assert.equal(graphs.control("loss-panel").props.hidden,false,"zero non-response is measured data");
assert.equal(graphs.control("variation-panel").props.hidden,true);
assert.equal(graphs.control("advanced-empty").props.hidden,true);
graphs.control("commands-chart").events.keydown({key:"End",preventDefault(){}});
assert.match(graphs.control("fast-share-chart-inspect").label,/Fast reads: 85.71/);
assert.match(graphs.control("cli-share-chart-inspect").label,/netstat: 100/);
assert.match(graphs.control("cli-total-chart-inspect").label,/All CLI: 1.45.*ping: 0/);
graphs.control("returns-chart").events.keydown({key:"End",preventDefault(){}});
assert.match(graphs.control("probe-share-chart-inspect").label,/Native: 100.*CLI: 0/);
assert.match(graphs.control("probe-rate-chart-inspect").label,/Native sends: 2.84.*ping: 0/);
assert.match(graphs.control("wan-cli-chart-inspect").label,/ifconfig: 0.*netstat: 0.25/);
graphs.event("refresh","click");
graphs.finish(1);
assert.equal(graphs.control("adapter-panel").props.hidden,true);
for(const key of ["fast-share","cli-share","block","returns","rules","rounds","probe-share","probe-rate","commands","wan-cli","cli-total"]) assert.equal(graphs.control(key+"-panel").props.hidden,true);
assert.equal(graphs.control("cpu-panel").props.hidden,true);
for(const key of ["cpu","payload","peak"]) assert.equal(graphs.control("cost-"+key+"-panel").props.hidden,true);
assert.equal(graphs.control("loss-panel").props.hidden,true);
assert.equal(graphs.control("variation-panel").props.hidden,true);
assert.equal(graphs.control("advanced-empty").props.hidden,false);
console.log("Optional charts distinguish missing and zero metrics");

const logView=fs.readFileSync(process.argv[4] || path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/logs.volt"),"utf8");
const logHarness=harness({},logView.match(/<script>([\s\S]*?)<\/script>/)[1]);
const logRows=[
    {ts:"2026-12-14T08:22:22+00:00",event:"isolated_worker_ready",limit_mbps:[155,30]},
    {ts:"2026-12-14T08:22:21+00:00",event:"isolated_learned_rates",outcome:"available",learned_mbps:[174.3,30.5]},
    {ts:"2026-12-14T08:23:00+00:00",event:"applied",reason:"verified_rollback"},
    {ts:"2026-12-14T08:24:00+00:00",event:"isolated_measurement_resync",outcome:"completed"},
    {ts:"2026-12-14T08:25:00+00:00",event:"isolated_runtime_fault",reason:"counter_regressed"}
];
logHarness.requests[0].success({available:true,events:logRows,
    last_fault:{matches_reported_session:false,fault:{reason:"counter_regressed",line:140}},pause_history:{reasons:{
    wan_route_unavailable:{completed:2,total_seconds:12.5,incomplete:1},
    probe_quorum_lost:{completed:0,total_seconds:0,incomplete:0},
    config_lock_busy:{completed:1,total_seconds:3,incomplete:0}
}}});
assert.match(logHarness.control("pause-summary").label,/WAN route: 2 completed, 12\.5 s, 1 unpaired/);
assert.match(logHarness.control("pause-summary").label,/Configuration save: 1 completed, 3\.0 s/);
assert.match(logHarness.control(process.argv[4]?"old-fault":"last-fault").label,/different session.*counter_regressed.*line 140/);
if(process.argv[4]){
    assert.equal(logHarness.control("fault-history").props.hidden,false);
    for(const matched of [true,null]){
        const live=harness({},logView.match(/<script>([\s\S]*?)<\/script>/)[1]);
        live.requests[0].success({available:true,events:[],last_fault:{matches_reported_session:matched,
            fault:{reason:"current_evidence"}}});
        assert.equal(live.control("fault-history").props.hidden,true);
        assert.match(live.control("last-fault").label,/current_evidence/);
    }
}
logHarness.requests[0].complete();
for(const [kind,count] of [["learning",1],["all",5],["writes",1],["faults",1],["lifecycle",2],["recovery",1]]){
    logHarness.control("log-type").val(kind);
    logHarness.event("log-type","change");
    assert.equal(logHarness.control("log-count").label,"1–"+count+" / "+count+" matching (5 total)");
}
logHarness.control("log-type").val("all");
logHarness.control("log-filter").val("worker ready");
logHarness.event("log-filter","input");
assert.equal(logHarness.control("log-count").label,"1–1 / 1 matching (5 total)");
logHarness.control("log-filter").val("learned capacity hints");
logHarness.event("log-filter","input");
assert.equal(logHarness.control("log-count").label,"1–1 / 1 matching (5 total)");
assert.equal(logHarness.requests.length,1,"local filters do not make network requests");
console.log("Log categories and human-readable search passed");

const seriesTest=harness();
const seriesNow=Date.now()/1000-1;
seriesTest.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:[
    {updated_at:seriesNow,limit_mbps:[155,30],traffic_mbps:[100,20],probe_quorum:true,excess_rtt_ms:2,
     latency_p90_ms:[3,4,5],aggregate:{traffic_mean_mbps:[100,20],traffic_peak_mbps:[150,29],
        limit_max_mbps:[160,32],limit_min_mbps:[150,28],raw_excess_rtt_peak_ms:6}}
]}});
seriesTest.requests[0].complete();
function chartColors(id){
    return [...new Set(seriesTest.nodes.get(id).children.map(c=>c.attrs.fill)
        .filter(c=>c && /^#[0-9a-f]{6}$/i.test(c)))].sort();
}
function assertMainColors(){
    for(const id of ["asqm-down-chart","asqm-up-chart"]){
        assert.deepEqual(chartColors(id),["#38a89d","#428bca","#dc963c"].sort());
    }
    assert.deepEqual(chartColors("asqm-chart"),["#428bca","#d16b80"].sort());
}
assertMainColors();
const mainBefore=seriesTest.nodes.get("asqm-down-chart").children.slice();
seriesTest.nodes.get("asqm-advanced").open=true;
seriesTest.event("advanced","toggle");
assertMainColors();
assert.deepEqual(seriesTest.nodes.get("asqm-down-chart").children,mainBefore,
    "advanced opening does not rebuild primary charts");
seriesTest.nodes.get("asqm-advanced").open=false;
seriesTest.event("advanced","toggle");
assertMainColors();
assert.equal(seriesTest.requests.length,1);
console.log("Main chart legends match rendered colors in both disclosure states");


const degraded=harness();
degraded.requests[0].success({status:"ok",overview:{available:false,history_available:true,
    history:[],supervisor:{phase:"running",degraded:true}}});
degraded.requests[0].complete();
assert.match(degraded.control("wan-status").label,/Degraded.*regulation paused/);
assert.equal(degraded.control("down-limit").label,"—","no stale limits during pause");
const wanPause=harness();
wanPause.requests[0].success({status:"ok",overview:{available:false,history_available:true,
    history:[],supervisor:{phase:"running",degraded:true,wait_reason:"wan_route_unavailable"}}});
wanPause.requests[0].complete();
assert.match(wanPause.control("wan-status").label,/original WAN route/);
assert.equal(wanPause.control("down-limit").label,"—");
console.log("Verified degraded status and unavailable live metrics");

const settingsUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
const settingsValues={enable:"NO",active:"YES",interface:"auto",profile:"performance",
    probe_targets:"1.1.1.1,8.8.8.8,9.9.9.9",snapshot_interval:"1",
    min_down:"auto",min_up:"auto",max_down:"200",max_up:"41"};
function settingsReply(i,running,recovery){
    settingsUI.requests[i].success({status:"ok",revision:"revision",running,
        recovery_pending:recovery,reload_pending:false,setup_state:"no_pending_receipt",settings:settingsValues});
    settingsUI.requests[i].complete();
}
settingsReply(0,true,true);
assert.equal(settingsUI.control("apply").props.disabled,false);
assert.equal(settingsUI.control("apply").label,"Apply & Restart");
assert.doesNotMatch(settings,/id="asqm-save"/);
assert.equal(settingsUI.control("setting-profile").props.disabled,false);
assert.ok(settingsUI.control("start").classes.has("btn-success"));
settingsUI.control("setting-profile").val("balanced");
settingsUI.window.confirm=()=>false;
settingsUI.event("apply","click");
assert.equal(settingsUI.posts.length,0);
settingsUI.window.confirm=()=>true;
settingsUI.event("apply","click");
assert.equal(settingsUI.posts.length,1);
assert.equal(settingsUI.posts[0].payload.operation,"apply_restart");
assert.equal(settingsUI.posts[0].payload.settings.profile,"balanced");
settingsUI.event("apply","click");
assert.equal(settingsUI.posts.length,1);
settingsUI.posts[0].callback({status:"failed",message:"Journal retained"});
settingsReply(1,false,true);
assert.equal(settingsUI.control("apply").props.disabled,true);
assert.doesNotMatch(settings,/id="asqm-save"/);
assert.ok(settingsUI.control("stop").classes.has("btn-danger"));
settingsUI.event("load","click");
settingsReply(2,false,false);
assert.equal(settingsUI.control("apply").props.disabled,false);
assert.equal(settingsUI.control("apply").label,"Apply");
for(const k of ["interface","min_down","min_up"]){
    assert.equal(settingsUI.control("setting-"+k).val(),"");
}
settingsUI.control("setting-max_down").val("");
settingsUI.event("apply","click");
assert.equal(settingsUI.posts.length,2);
assert.equal(settingsUI.posts[1].payload.operation,undefined);
for(const k of ["interface","min_down","min_up"]){
    assert.equal(settingsUI.posts[1].payload.settings[k],"auto");
}
assert.equal(settingsUI.posts[1].payload.settings.max_down,"");
console.log("Settings apply confirmation, status colors and recovery gates passed");


const details=harness();
function detailReply(i,sample){
    details.requests[i].success({status:"ok",overview:{available:!!sample,sample,
        history_available:true,history:[]}});
    details.requests[i].complete();
}
detailReply(0,{diagnostics:{writes_total:0,independently_confirmed_gains:0},
    sustained_decline:[null,null],observed_capacity_mbps:[null,null],
    queue_stats:{directions:[{queued_packets:null,drop_delta:null},null]}});
for(const id of ["missed","capacity","sustained","sustained-peak","queue","decline","scale","reg-writes","reg-outcomes","p90"]){
    assert.equal(details.control("detail-"+id).props.hidden,true,id);
}
assert.equal(details.control("writes").label,0);
assert.equal(details.control("gains").label,0);
details.event("refresh","click");
detailReply(1,{diagnostics:{missed_quorum_total:0},
    queue_stats:{directions:[{queued_packets:0,drop_delta:0},null]},
    sustained_decline:[false,null],regulation_stats:{writes:{increase:[0,0]}}});
for(const id of ["missed","queue","decline","reg-writes"]){
    assert.equal(details.control("detail-"+id).props.hidden,false,id);
}
details.event("refresh","click");
detailReply(2,null);
assert.equal(details.control("detail-queue").props.hidden,true);
assert.equal(details.control("detail-reg-writes").props.hidden,true);
console.log("Runtime diagnostics distinguish missing values from measured zero");

const gaps=harness();
const t=Date.now()/1000-1;
gaps.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:[
    {updated_at:t-360,limit_mbps:[155,30],traffic_mbps:[1,1]},
    {updated_at:t-300,limit_mbps:[155,30],traffic_mbps:[2,1]},
    {updated_at:t-60,limit_mbps:[155,30],traffic_mbps:[3,1]},
    {updated_at:t,limit_mbps:[155,30],traffic_mbps:[4,1]}
]}});
gaps.requests[0].complete();
const trafficPath=gaps.nodes.get("asqm-down-chart").children.find(c=>c.attrs.stroke==="#428bca");
assert.equal((trafficPath.attrs.d.match(/M/g)||[]).length,2,"two separate subpaths across gap");
assert.equal((trafficPath.attrs.d.match(/L/g)||[]).length,2,"only adjacent observations connected");
console.log("SVG series paths preserve measurement gaps");

const denseUI=harness();
denseUI.nodes.set("asqm-advanced",{open:true});
const denseRows=Array.from({length:100},(_,i)=>({updated_at:t-(99-i)*60,
    limit_mbps:[155,30],traffic_mbps:[i===45?null:i,1]}));
denseUI.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:denseRows}});
denseUI.requests[0].complete();
const densePaths=denseUI.nodes.get("asqm-down-chart").children.filter(c=>c.attrs.stroke==="#428bca");
assert.equal(densePaths.length,2);
assert.equal((densePaths[0].attrs.d.match(/M/g)||[]).length,2);
assert.equal(densePaths[1].attrs["stroke-linecap"],"round");
assert.equal((densePaths[1].attrs.d.match(/h0/g)||[]).length,99);
assert.equal(denseUI.control("wan-cli-panel").props.hidden,true);
const flatUI=harness();
const flatRows=denseRows.map((r,i)=>Object.assign({},r,{traffic_mbps:[i===45?null:i===80?100:2,1]}));
flatUI.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:flatRows}});
flatUI.requests[0].complete();
const flatPaths=flatUI.nodes.get("asqm-down-chart").children.filter(c=>c.attrs.stroke==="#428bca");
assert.equal((flatPaths[0].attrs.d.match(/M/g)||[]).length,2);
assert.equal((flatPaths[1].attrs.d.match(/h0/g)||[]).length,7);
assert.match(flatPaths[0].attrs.d,/ 78[.]23/);
const flatKey=key=>flatUI.control("down-chart").events.keydown({key,preventDefault(){}});
flatKey("Home");
const flatFirst=flatUI.control("down-chart-inspect").label;
flatKey("ArrowRight");
assert.ok(flatFirst && flatUI.control("down-chart-inspect").label!==flatFirst);
const learnedUI=harness();
learnedUI.requests[0].success({status:"ok",overview:{available:true,sample:{
    limit_mbps:[155,30],learned_advice:{target_mbps:[189.3,31],reason:"source_matched_advice",writable:true}},
    history_available:true,history:[]}});
learnedUI.requests[0].complete();
assert.equal(learnedUI.control("down-limit").label,"155.00");
assert.match(learnedUI.control("learned").label,/Download 189\.30 Mbit\/s · Upload 31\.00 Mbit\/s.*Advisory, not current limit/);
assert.equal(learnedUI.control("learned").props.hidden,false);
learnedUI.event("refresh","click");
learnedUI.finish(1);
assert.equal(learnedUI.control("learned").props.hidden,true);
assert.equal(learnedUI.control("learned").label,"");
console.log("Live learned capacity and current limit are distinct");

// Shared timestamp readout: no interpolation, missing is not zero, no API I/O.
const inspectUI=harness();
const ti=Date.now()/1000-5;
const inspectRows=[
    {updated_at:ti-300,limit_mbps:[155,30],traffic_mbps:[12.345,0],probe_quorum:true,excess_rtt_ms:0},
    {updated_at:ti,limit_mbps:[189.3,31],probe_quorum:true,excess_rtt_ms:.323,
        aggregate:{traffic_mean_mbps:[123.456,0],traffic_peak_mbps:[188.87,2],raw_excess_rtt_peak_ms:5.432}}
];
function inspectReply(i,rows){
    inspectUI.requests[i].success({status:"ok",overview:{available:false,history_available:true,history:rows}});
    inspectUI.requests[i].complete();
}
inspectReply(0,inspectRows);
const keyboard=inspectUI.control("down-chart").events.keydown;
const key=k=>keyboard({key:k,preventDefault(){}});
key("End");
assert.match(inspectUI.control("down-chart-inspect").label,/Recorded .*Average traffic: 123\.456 Mbit\/s · Peak: 188\.87 Mbit\/s · Limit: 189\.3 Mbit\/s/);
const svg=inspectUI.nodes.get("asqm-down-chart");
const cursor=()=>svg.children.find(c=>c.attrs["stroke-dasharray"]==="4 3");
assert.equal(cursor().attrs.visibility,"visible");
assert.match(inspectUI.control("up-chart-inspect").label,/Average traffic: 0 Mbit\/s · Peak: 2 Mbit\/s · Limit: 31 Mbit\/s/);
assert.match(inspectUI.control("chart-inspect").label,/Filtered: 0\.323 ms · Raw peak: 5\.432 ms/);
assert.equal(inspectUI.control("up-chart-inspect").attrs["aria-live"],"off");
key("ArrowLeft");
assert.match(inspectUI.control("down-chart-inspect").label,/Last traffic: 12\.345 Mbit\/s · Peak: — · Limit: 155 Mbit\/s/);
key("Escape");
assert.equal(cursor().attrs.visibility,"hidden");
assert.equal(inspectUI.control("down-chart-inspect").label,"");
assert.equal(inspectUI.control("up-chart-inspect").label,"");
assert.equal(inspectUI.control("chart-inspect").label,"");
key("End");
// Wide letterboxed SVG: 720x210 plot centered in a 900x210 element.
svg.getBoundingClientRect=()=>({left:10,top:20,width:900,height:210});
const px=Number(cursor().attrs.x1);
inspectUI.control("down-chart").events.pointermove({clientX:100+px,clientY:100,pointerType:"mouse"});
assert.match(inspectUI.control("down-chart-inspect").label,/123\.456/);
inspectUI.control("down-chart").events.pointermove({clientX:100+(92+px)/2,clientY:100,pointerType:"mouse"});
assert.equal(inspectUI.control("down-chart-inspect").label,"","do not snap across a missing interval");
key("End");
inspectUI.event("refresh","click");
inspectReply(1,inspectRows);
assert.match(inspectUI.control("down-chart-inspect").label,/123\.456/,"retain exact selected timestamp on refresh");
inspectUI.event("refresh","click");
inspectReply(2,[]);
assert.equal(inspectUI.control("down-chart-inspect").label,"");
assert.equal(inspectUI.requests.length,3,"inspection is local");
console.log("Shared graph inspection, keyboard, gap, letterbox and refresh tests passed");

const scopeUI=harness();
scopeUI.requests[0].success({status:"ok",overview:{available:true,sample:{
    limit_mbps:[189.3,31],observation:{last_kind:"idle",full_samples:20,idle_samples:70,
        low_demand_samples:10,telemetry_only_percent:80},diagnostics:{command_rates:{ping:1,netstat:1,route:2,ipfw:1,ifconfig:0},worker_elapsed_seconds:120,samples_total:100,writes_total:4,
        rate_writes:{sample:1,operating_resume:2,recovery_rollback:1},
        native_light:{state:"active",retry_attempts:2,recoveries:1,retry_seconds:30,retry_cause:10,echo_cli:0,shaper_cli:1,load_rounds:30,route_sets:64,route_entries:2,route_exits:2,route_entry_checks:1,long_rule_checks:1,echo_c_rounds:70,echo_io_rounds:69,shaper_fast_reads:37,route_cpu_us:1100,shaper_cpu_us:2300,echo_cpu_us:4500,light_shared_sets:1,light_route_sets:8,light_cli_sets:1,rule_reads:40,rule_checks:2,load_references:7,fused_reads:30,address_reads:72,address_references:5,transition_rounds:2,echo_sent:216,echo_matched:209,rounds:70,reads:82,checks:8,fallbacks:0},
        publication:{metrics_replacements:50,minimum_interval_seconds:2,heartbeat_refreshes:47,heartbeat_replacements:33,emit_bytes:1024,supervisor_emit_bytes:512,supervisor_atomic_bytes:2048,write_bytes:{metrics:1048576,heartbeat:0,archive:0,recent:0,other_atomic:0}}}},history_available:true,history:[]}});
scopeUI.requests[0].complete();
assert.match(scopeUI.control("limit-basis").label,/idle telemetry.*last verified rates/);
assert.equal(scopeUI.control("observation-counts").label,"20 / 70 / 10");
assert.equal(scopeUI.control("observation-share").label,"80.00%");
assert.equal(scopeUI.control("write-breakdown").label,"1 / 2 / 1");
assert.equal(scopeUI.control("transition-count").label,2);
assert.equal(scopeUI.control("echo-sent").label,216);
assert.equal(scopeUI.control("echo-matched").label,209);
assert.equal(scopeUI.control("echo-unmatched").label,7);
assert.equal(scopeUI.control("echo-ratio").label,"96.759%");
assert.equal(scopeUI.control("boundary-saved").label,9);
assert.equal(scopeUI.control("retries").label,"2 / 1");
assert.equal(scopeUI.control("retry-status").label,"IPFW CLI · retry in ~30 s");
assert.equal(scopeUI.control("coverage-route").label,"75.00");
assert.equal(scopeUI.control("coverage-shaper").label,"92.50");
assert.equal(scopeUI.control("pair-minute").label,"180.00");
assert.equal(scopeUI.control("pair-share").label,"60.00%");
assert.equal(scopeUI.control("shaper-saved").label,112);
assert.equal(scopeUI.control("cost-cpu").label,"1.10 / 2.30 / 4.50");
assert.equal(scopeUI.control("heartbeats").label,33);
assert.equal(scopeUI.control("echo-c").label,"70 / 69");
assert.equal(scopeUI.control("beat-refresh").label,47);
assert.equal(scopeUI.control("super-json").label,"2.00");
assert.equal(scopeUI.control("event-kib").label,"1.00 / 0.50");
assert.equal(scopeUI.control("byte-rate").label,"30.00");
assert.equal(scopeUI.control("byte-source").label,"metrics (100.00%)");
assert.equal(scopeUI.control("session-hours").label,"0.03");
assert.equal(scopeUI.control("files-hour").label,"2490.00");
assert.equal(scopeUI.control("shared-wan").label,1);
assert.equal(scopeUI.control("fast-rules").label,"40 / 2");
assert.equal(scopeUI.control("fast-refs").label,7);
assert.equal(scopeUI.control("fused-reads").label,30);
assert.equal(scopeUI.control("separate-reads").label,42);
assert.equal(scopeUI.control("address-reads").label,72);
assert.equal(scopeUI.control("address-refs").label,5);
assert.equal(scopeUI.control("light-paths").label,8);
assert.equal(scopeUI.control("light-cli").label,1);
assert.equal(scopeUI.control("load-rounds").label,30);
assert.equal(scopeUI.control("route-sets").label,64);
assert.equal(scopeUI.control("native-state").label,"active");
assert.equal(scopeUI.control("native-counts").label,"70 / 82 / 8 / 0");
assert.equal(scopeUI.control("publication-count").label,50);
assert.equal(scopeUI.control("coalesced").label,50);
assert.equal(scopeUI.control("coalesced-pct").label,"50.00%");
scopeUI.event("refresh","click");
scopeUI.finish(1);
assert.equal(scopeUI.control("limit-basis").props.hidden,true);
assert.equal(scopeUI.control("detail-observation").props.hidden,true);
assert.equal(scopeUI.control("load-detail").props.hidden,true);
assert.equal(scopeUI.control("detail-native").props.hidden,true);
assert.equal(scopeUI.control("detail-write-breakdown").props.hidden,true);
console.log("Overview labels verified limits and lightweight observation share");


const duplicateUI=harness();
const duplicateTime=Date.now()/1000-5;
duplicateUI.requests[0].success({status:"ok",overview:{available:false,history_available:true,history:[
    {updated_at:duplicateTime,limit_mbps:[155,30],traffic_mbps:[1,1]},
    {updated_at:duplicateTime-.25,limit_mbps:[155,30],traffic_mbps:[2,1]},
    {updated_at:duplicateTime,limit_mbps:[180,30],traffic_mbps:[3,1]}
]}});
duplicateUI.requests[0].complete();
assert.match(duplicateUI.control("history-status").label,/^2 windows/);
const duplicateKey=k=>duplicateUI.control("down-chart").events.keydown({key:k,preventDefault(){}});
duplicateKey("End");
assert.match(duplicateUI.control("down-chart-inspect").label,/Last traffic: 3 Mbit\/s.*Limit: 180 Mbit\/s/);
duplicateKey("ArrowLeft");
assert.match(duplicateUI.control("down-chart-inspect").label,/Last traffic: 2 Mbit\/s/);
console.log("Exact duplicate history timestamps are deterministic without collapsing fractional samples");


const paginationView=fs.readFileSync(path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/logs.volt"),"utf8");
const logUI=harness({},paginationView.match(/<script>([\s\S]*?)<\/script>/)[1]);
const events=Array.from({length:60},(_,i)=>({ts:"2026-12-15T09:00:00Z",event:"applied",limit_mbps:[155+i,30],reason:i===59?"needle":"verified_increase"}));
events.push({ts:"2026-12-15T09:00:01Z",event:"isolated_baseline"},{ts:"2026-12-15T09:00:02Z",event:"isolated_learned_decision"});
logUI.requests[0].success({available:true,events});logUI.requests[0].complete();
assert.equal(logUI.control("log-type").value,"important");
assert.match(logUI.control("log-count").label,/1–25 \/ 61 matching \(62 total\)/);
assert.equal(logUI.control("log-prev").props.disabled,true);
logUI.event("log-next","click");
assert.match(logUI.control("log-count").label,/26–50/);
logUI.event("log-next","click");
assert.match(logUI.control("log-count").label,/51–61/);
assert.equal(logUI.control("log-next").props.disabled,true);
logUI.control("log-filter").val("needle");logUI.event("log-filter","input");
assert.match(logUI.control("log-count").label,/1–1 \/ 1 matching/);
assert.equal(logUI.control("log-prev").props.disabled,true);
logUI.control("log-filter").val("");logUI.control("log-type").val("all");logUI.event("log-type","change");
logUI.control("log-page-size").val("100");logUI.event("log-page-size","change");
assert.match(logUI.control("log-count").label,/1–62 \/ 62 matching/);
console.log("Log pagination, important filter and reset tests passed");


// Layout contract: do not use selectpicker's text-derived auto width on
// Settings. The browser harness tests markup and behavior, not rendering.
for(const key of ["enable","active","profile","snapshot_interval"]){
    const tag=settings.match(new RegExp('<select id="asqm-setting-'+key+'"[^>]*>'))[0];
    assert.match(tag,/class="selectpicker asqm-setting-control"/);
    assert.match(tag,/data-width="300px"/);
    assert.match(tag,/data-style="btn-default"/);
}
assert.doesNotMatch(settings,/data-width="auto"/);
assert.match(settings,/#asqm-settings \.bootstrap-select\.asqm-setting-control\s*\{[^}]*width: 100% !important;[^}]*max-width: 300px;/);
assert.match(settings,/#asqm-settings \.bootstrap-select\.asqm-setting-control > \.dropdown-toggle\s*\{[^}]*padding-right: 28px;/);
assert.match(settings,/#asqm-settings \.help-block\[hidden\] \{ display: none !important; \}/);
for(const key of ["interface","probe_targets","min_down","min_up","max_down","max_up"]){
    assert.match(settings,new RegExp('<input id="asqm-setting-'+key+'" class="form-control asqm-setting-control"'));
}
assert.match(view,/id="asqm-interval"[^>]*data-width="140px"/);
assert.match(view,/id="asqm-range"[^>]*data-width="190px"/);
assert.match(logView,/data-width="210px"[^>]*id="asqm-log-type"/);
assert.match(logView,/data-width="135px"[^>]*id="asqm-log-page-size"/);
console.log("Select widths, caret spacing, scoped refresh and hidden help layout contracts passed");


// A malformed refresh must invalidate the previous revision and prevent
// mutation even when a click callback is invoked programmatically.
const strictSettings=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
const validSettingsReply={status:"ok",revision:"revision",running:false,
    recovery_pending:false,reload_pending:false,setup_state:"no_pending_receipt",settings:settingsValues};
for(const allowed of [true,false]){
    const recoveryUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
    const offer={kind:"interrupted_reload",revision:"a".repeat(64)};
    recoveryUI.requests[0].success({...validSettingsReply,recovery_pending:true,
        recovery_offer:offer,reload_pending:!allowed});
    recoveryUI.requests[0].complete();
    assert.equal(recoveryUI.control("start").props.disabled,true);
    assert.equal(recoveryUI.control("recover-start").props.disabled,!allowed);
    recoveryUI.window.confirm=()=>false;
    recoveryUI.event("recover-start","click");
    assert.equal(recoveryUI.posts.length,0);
    recoveryUI.window.confirm=()=>true;
    recoveryUI.event("recover-start","click");
    assert.equal(recoveryUI.posts.length,allowed?1:0);
    if(allowed){assert.deepEqual({...recoveryUI.posts[0].payload},{...offer,operation:"recovery_start"});}
}
function strictReply(i,reply){
    strictSettings.requests[i].success(reply);
    strictSettings.requests[i].complete();
}
const policyUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
policyUI.requests[0].success({...validSettingsReply,stop_policy:{enabled:false,active:false,revision:"a".repeat(64)}});
policyUI.requests[0].complete();
policyUI.event("policy-toggle","click");
assert.equal(policyUI.posts.length,1);
assert.deepEqual({...policyUI.posts[0].payload},{operation:"stop_policy",revision:"a".repeat(64),enabled:true});
const applyUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
applyUI.requests[0].success({...validSettingsReply,stop_save:{message:"Verified",age_seconds:123},stop_policy:{enabled:true,active:true,auto_apply:false,revision:"b".repeat(64)}});
applyUI.requests[0].complete();
assert.match(applyUI.control("last-save").label,/Verified.*2 min/);
applyUI.event("auto-apply","click");
assert.deepEqual({...applyUI.posts[0].payload},{operation:"stop_policy",auto_apply:true,revision:"b".repeat(64),enabled:true});
strictReply(0,validSettingsReply);
assert.equal(strictSettings.control("start").props.disabled,false);
for(const invalid of [null,{...validSettingsReply,running:"false"},
    {...validSettingsReply,recovery_pending:null},{...validSettingsReply,reload_pending:null},
    {...validSettingsReply,setup_state:"unexpected"},{...validSettingsReply,revision:""},
    {...validSettingsReply,settings:null},{...validSettingsReply,settings:{...settingsValues,profile:7}}]){
    strictSettings.event("load","click");
    strictReply(strictSettings.requests.length-1,invalid);
    for(const id of ["apply","start","stop","restart","setting-profile"]){
        assert.equal(strictSettings.control(id).props.disabled,true,id);
    }
    for(const id of ["apply","start","stop","restart"]){strictSettings.event(id,"click");}
    assert.equal(strictSettings.posts.length,0);
    strictSettings.event("load","click");
    strictReply(strictSettings.requests.length-1,validSettingsReply);
    assert.equal(strictSettings.control("start").props.disabled,false);
}
strictSettings.event("load","click");
strictReply(strictSettings.requests.length-1,{...validSettingsReply,reload_pending:true,
    promotion_handoff:{state:"verification_required",before_mbps:[155,30],target_mbps:[204.1,31.7]}});
assert.match(strictSettings.control("setup-state").label,/Operating-rate promotion pending/);
assert.equal(strictSettings.control("start").props.disabled,true);
assert.equal(strictSettings.control("apply").props.disabled,true);
strictSettings.event("start","click");
assert.equal(strictSettings.posts.length,0);
strictSettings.event("load","click");
strictReply(strictSettings.requests.length-1,validSettingsReply);
strictSettings.event("start","click");
assert.equal(strictSettings.posts.length,1);
assert.match(strictSettings.posts[0].url,/\/start$/);
console.log("Settings rejects malformed replies and disabled mutation callbacks");

// Both help controls toggle their own content without requesting anything.
const helpUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
const helpClick=helpUI.controls.get(".asqm-rate-policy-info").events.click;
const helpButtons=["down","up"].map(dir=>{
    const button={events:{},attrs:{"aria-controls":"asqm-max-"+dir+"-info","aria-expanded":"false"},
        attr(k,v){if(arguments.length===1){return this.attrs[k];}this.attrs[k]=v;return this;}};
    return button;
});
for(const button of helpButtons){
    helpClick.call(button);
    assert.equal(button.attrs["aria-expanded"],"true");
    assert.equal(helpUI.controls.get("#"+button.attrs["aria-controls"]).props.hidden,false);
}
helpClick.call(helpButtons[0]);
assert.equal(helpUI.control("max-down-info").props.hidden,true);
assert.equal(helpUI.control("max-up-info").props.hidden,false);
assert.equal(helpUI.requests.length,1);
assert.equal(helpUI.posts.length,0);
assert.match(settings,/\.asqm-settings-table\s*\{[^}]*table-layout: fixed;/);
assert.match(settings,/<colgroup><col class="asqm-settings-label-column"><col><\/colgroup>/);
console.log("Independent help disclosure and fixed layout contract passed");

const diagnosticView=fs.readFileSync(path.join(__dirname,"../contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM/diagnostics.volt"),"utf8");
const diagnosticUI=harness({},diagnosticView.match(/<script>([\s\S]*?)<\/script>/)[1]);
diagnosticUI.event("doctor","click");
diagnosticUI.requests[0].success({available:true,ok:true,checks:{interface:true,route:true},
    recovery_journal_present:false});
diagnosticUI.requests[0].complete();
assert.equal(diagnosticUI.control("check-interface").label,"Passed");
assert.equal(diagnosticUI.control("journal").label,"Not present");
diagnosticUI.event("doctor","click");
assert.equal(diagnosticUI.control("check-interface").label,"Unknown");
assert.equal(diagnosticUI.control("journal").label,"Unknown");
diagnosticUI.event("setup","click");
assert.equal(diagnosticUI.requests.length,2);
diagnosticUI.requests[1].success({available:true,ok:false,checks:{interface:false}});
diagnosticUI.requests[1].complete();
assert.equal(diagnosticUI.control("check-interface").label,"Failed");
assert.equal(diagnosticUI.control("check-interface").classes.has("text-muted"),false);
assert.equal(diagnosticUI.control("journal").label,"Unknown");
diagnosticUI.event("setup","click");
diagnosticUI.requests[2].success({available:true,state:"ready",proposed_action:"reuse_existing_pair"});
diagnosticUI.requests[2].complete();
diagnosticUI.event("setup","click");
assert.equal(diagnosticUI.control("setup-action").label,"—");
diagnosticUI.requests[3].failure();
diagnosticUI.requests[3].complete();
assert.equal(diagnosticUI.control("setup-state").label,"Unavailable");
console.log("Diagnostic refresh clears previous evidence and rejects unknown journal state");

const stopLog=harness({},logView.match(/<script>([\s\S]*?)<\/script>/)[1]);
stopLog.requests[0].success({available:true,events:[
    {ts:"2026-12-16T00:00:00Z",event:"supervisor_stop_requested",reason:"sigterm"},
    {ts:"2026-12-16T00:00:01Z",event:"supervisor_finished",fault:false},
    {ts:"2026-12-16T00:01:00Z",event:"supervisor_finished",fault:true,reason:"unexpected_broker_exit"}
]});
stopLog.requests[0].complete();
assert.match(stopLog.control("log-count").label,/2 matching \(3 total\)/);
stopLog.control("log-type").val("faults");stopLog.event("log-type","change");
assert.match(stopLog.control("log-count").label,/1 matching \(3 total\)/);
stopLog.control("log-filter").val("supervisor fault");stopLog.event("log-filter","input");
assert.match(stopLog.control("log-count").label,/1 matching/);
stopLog.control("log-type").val("lifecycle");stopLog.control("log-filter").val("");
stopLog.event("log-type","change");
assert.match(stopLog.control("log-count").label,/3 matching/);
console.log("Supervisor stop and fault classification regression passed");

const readinessUI=harness({},settings.match(/<script>([\s\S]*?)<\/script>/)[1]);
readinessUI.requests[0].success({...validSettingsReply,running:true,
    stop_policy:{enabled:true,active:true,auto_apply:true,revision:"b".repeat(64)},
    stop_progress:{initial_mbps:[204.1,32.3],target_mbps:[206.6,33.8],
        windows:16,span_seconds:905,cooldown_seconds:61,reason:"cooldown"}});
assert.match(readinessUI.control("stop-progress").label,/206.6 \/ 33.8.*16\/16.*Cooldown 2 min.*Automatic Apply on/);

const gapUI=harness();
const now31=Date.now()/1000-1;
gapUI.requests[0].success({status:"ok",overview:{available:true,
    sample:{limit_mbps:[185.9,38.1],native_issue:"native_shared_routes",probe_quorum:true},
    history_available:true,history:[0,121,241,241].map(t=>({updated_at:now31-t,limit_mbps:[185.9,38.1]}))}});
gapUI.requests[0].complete();
assert.match(gapUI.control("health").label,/Native diagnostics rejected .native_shared_routes/);
assert.match(gapUI.control("history-status").label,/3 windows.*Recording gaps: 1.*121 s/);

{
    const app=harness();
    const d={worker_elapsed_seconds:1942,samples_total:1853,cpu_core_fraction:0.0116,
        native_light:{state:"active",rounds:1766,fallbacks:0},writes_total:1};
    const payload={beta_build:"012345abcdef",available:true,history:[],sample:{
        updated_at:Date.now()/1000,baseline_ready:true,probe_quorum:true,diagnostics:d}};
    function show(){app.requests[0].success({status:"ok",overview:payload});}
    show();
    assert.equal(app.control("regulation").label,"Regulation unconfirmed");
    payload.sample.mode="apply_service";
    payload.sample.profile="performance";
    payload.supervisor={phase:"running",degraded:false};
    for (const [seconds,expected] of [[35,"35 s"],[855,"14 min"],[3600,"1 h 0 min"],[259260,"72 h 1 min"]]){
        d.worker_elapsed_seconds=seconds;
        d.samples_total=seconds;
        show();
        assert.equal(app.control("beta-hours").label,expected);
    }
    assert.equal(app.control("regulation").label,"Regulation active");
    assert.match(app.control("summary").label,/Performance · Adaptive shaping/);
    assert.doesNotMatch(app.control("summary").label,/apply_service/);
    payload.supervisor.degraded=true;show();
    assert.equal(app.control("regulation").label,"Regulation paused");
    payload.supervisor={phase:"waiting_wan",degraded:false};show();
    assert.equal(app.control("regulation").label,"Waiting for WAN");
    payload.supervisor.phase="running";
    payload.sample.mode="observe";show();
    assert.equal(app.control("regulation").label,"Monitoring only");
    payload.sample.mode="apply_service";
    payload.sample.probe_quorum=false;show();
    assert.equal(app.control("regulation").label,"Check probe quorum");
    payload.sample.probe_quorum=true;
    payload.sample.baseline_ready=false;show();
    assert.equal(app.control("regulation").label,"Calibrating");
    payload.sample.baseline_ready=true;
    const hint=payload.sample.learned_advice={target_mbps:[null,null],reason:"scope_changed",writable:true};
    show();
    assert.match(app.control("learned").label,/do not match/);
    assert.doesNotMatch(app.control("learned").label,/Mbit|—/);
    hint.target_mbps=[null,39.6];show();
    assert.equal(app.control("memory").props.hidden,true);
    hint.reason="exact_epoch_advice";show();
    assert.match(app.control("learned").label,/^Upload 39.60 Mbit/);
    hint.target_mbps=[42,null];hint.writable=false;show();
    assert.match(app.control("learned").label,/^Download 42.00 Mbit.*Saving unavailable/);
    d.worker_elapsed_seconds=1942;d.samples_total=1853;show();
    assert.equal(app.control("beta-state").label,"Collecting");
    assert.equal(app.control("down-load").props.hidden,true);
    payload.sample.limit_mbps=[200,40];
    payload.sample.traffic_mbps=[60,42];
    show();
    assert.equal(app.control("down-load").props.value,30);
    assert.equal(app.control("up-load").props.value,100);
    assert.equal(app.control("up-traffic").label,"42.00");
    assert.equal(app.control("live").props.hidden,false);
    assert.equal(app.control("beta-cpu").label,"1.16%");
    assert.equal(app.control("beta-writes").label,"1");
    if(process.argv[3]){
        assert.match(view,/Beta 16 lab/);
        payload.history_available=true;
        payload.interval_cpu={percent:4.85,seconds:61,ended:1700000000};show();
        assert.match(app.control("minute").label,/61 s.*4.85%/);
        Object.assign(payload.interval_cpu,{samples_per_minute:57,commands_per_sample:2,
            commands:{route:33,ipfw:25,ifconfig:11,netstat:9,ping:36}});show();
        assert.match(app.control("minute").label,/57.00 samples.*2.00 commands.*route 33.*ipfw 25/);
        assert.match(app.control("minute").label,/IPFW \+ route\/min 57.05/);
        assert.doesNotMatch(app.control("minute").label,/below 50/);
        assert.match(app.control("minute").label,/CPU 51.05 ms\/sample/);
        payload.interval_cpu.samples_per_minute=49;show();
        assert.match(app.control("minute").label,/below 50/);
        payload.interval_cpu.commands.route=-1;show();
        assert.doesNotMatch(app.control("minute").label,/commands/);
        payload.interval_cpu.seconds=90;show();
        assert.equal(app.control("minute").props.hidden,true);
        const cost=app.control("session-cost");
        assert.equal(cost.props.hidden,true);
        Object.assign(d.native_light,{route_cpu_us:1853,shaper_cpu_us:3706,echo_cpu_us:0});
        d.native_calls_per_second=3706/1942;
        show();
        assert.equal(cost.props.hidden,false);
        assert.match(cost.label,/2.00 external commands.*route 1.00.*shaper 2.00.*echo 0.00/s);
        Object.assign(d.native_light,{proof_calls:8,proof_verified:5,proof_cli:2,paired_primes:2,
            poll_cpu_us:19420000,commit_cpu_us:0,prime_cpu_us:0});
        show();
        assert.match(cost.label,/poll 1.00.*Native checks passed . attempted 5 . 6.*CLI checks 2/s);
        Object.assign(d.native_light,{proof_renewed:1,cli_expired:2,cli_inactive:0,
            cli_recovery:0,cli_adapter:0,cli_anchor:0,cli_warming:0,cli_clock:0});show();
        assert.match(app.control("route-proof").label,/CLI 2 of 8.*expired route comparison 2/);
        d.native_light.cli_clock=1;show();
        assert.equal(app.control("route-proof").props.hidden,true);
        assert.equal(app.control("route-proof").label,"");
        d.native_light.cli_clock=0;show();
        assert.match(cost.label,/Native share 75.00%.*Renewed 1.*CLI reasons expired 2/s);
        Object.assign(d.native_light,{entry_native:6,extra_native:3,poll_commands:25,commit_commands:31,prime_commands:4,
            child_route_us:19420000,child_ipfw_us:0,child_ifconfig_us:0,child_ping_us:0,child_netstat_us:0,child_mixed_us:0});
        show();
        assert.match(cost.label,/IPFW \+ route child CPU 1.00%/);
        assert.match(cost.label,/Native entry routes 6.*commit 31/s);
        assert.equal(app.control("cpu-route").label,"1.00%");
        assert.equal(app.control("phases").props.hidden,false);
        assert.equal(app.control("phase-commit").label,"31 · 51.67%");
        assert.equal(app.control("share-prime").value,400/60);
        d.native_light.poll_commands=-1;show();
        assert.equal(app.control("phases").props.hidden,true);
        Object.assign(d.native_light,{poll_commands:0,commit_commands:0,prime_commands:0});show();
        assert.equal(app.control("phases").props.hidden,true);
        assert.equal(app.control("external").props.hidden,false);
        delete d.native_light.child_ping_us;show();
        assert.equal(app.control("external").props.hidden,true);
        d.native_light.proof_verified=7;show();
        assert.doesNotMatch(cost.label,/Native checks/);
        d.native_light.echo_cpu_us=-1;show();
        assert.doesNotMatch(cost.label,/Adapter/);
        d.native_light.echo_cpu_us=0;show();
    }
    d.native_light.fallbacks=1; show();
    assert.equal(app.control("beta-state").label,"Review");
    payload.available=false;show();
    if(process.argv[3]){assert.equal(app.control("session-cost").label,"");}
    assert.equal(app.control("regulation").label,"No fresh sample");
    assert.equal(app.control("memory").props.hidden,true);
    assert.equal(app.control("live").props.hidden,true);
    assert.equal(app.control("session").props.hidden,true);
    assert.equal(app.control("down-load").props.hidden,true);
    assert.equal(app.control("down-load").props.value,0);
    assert.equal(app.control("beta-rate").label,"—");
    payload.beta_build="<script>";show();
    assert.equal(app.control("beta").props.hidden,true);
    app.requests[0].failure();
    assert.equal(app.control("beta-build").label,"");
}
{
    const trial=fs.readFileSync(path.join(__dirname,"../rust/beta/settings.volt"),"utf8");
    const app=harness({},trial.match(/<script>([\s\S]*?)<\/script>/)[1]);
    const settings={profile:"balanced",enable:"NO",active:"YES",interface:"auto",probe_targets:"fixture",
        min_up:"auto",min_down:"auto",max_up:"",max_down:"",snapshot_interval:"1"};
    const r={status:"ok",running:true,beta_service:true,settings,reload_pending:false,
        recovery_pending:false,setup_state:"no_pending_receipt"};
    function reply(row){const q=app.requests.at(-1); q.success(row);q.complete();}
    reply({...r,beta_service:false});
    app.event("trial-stop","click");assert.equal(app.posts.length,0);
    app.event("trial-refresh","click");reply(r);
    app.window.confirm=()=>false;
    app.event("trial-stop","click");assert.equal(app.posts.length,0);
    app.window.confirm=()=>true;
    app.event("trial-stop","click");app.event("trial-stop","click");
    assert.equal(app.posts.length,1);assert.match(app.posts[0].url,/management\/stop$/);
    app.posts[0].callback({message:"OK"});
    reply({...r,running:false,recovery_pending:true});
    assert.equal(app.control("trial-start").props.disabled,true);
    app.event("trial-refresh","click");reply({...r,running:false});
    app.event("trial-start","click");assert.equal(app.posts.length,2);
    assert.match(app.posts[1].url,/management\/start$/);
}
console.log("Beta dashboard, stale fields and explicit service controls passed");
{
    const view=fs.readFileSync(path.join(__dirname,"../rust/beta/settings.volt"),"utf8");
    const app=harness({},view.match(/<script>([\s\S]*?)<\/script>/)[1]);
    const settings={profile:"balanced",enable:"NO",active:"YES",interface:"auto",probe_targets:"1.1.1.1,8.8.8.8,9.9.9.9",
        min_up:"auto",min_down:"auto",max_up:"",max_down:"",snapshot_interval:"1"};
    const r={status:"ok",running:true,beta_service:true,beta_editor:true,settings,reload_pending:false,
        recovery_pending:true,setup_state:"no_pending_receipt",rate_policy:{automatic_max_mbps:2000},revision:"a".repeat(64)};
    function reply(row){const q=app.requests.at(-1); q.success(row);q.complete();}
    function edit(k,v){app.control("trial-"+k).val(v);app.event("trial-"+k,"input");}
    function click(k){app.event("trial-"+k,"click");}
    reply(r);
    assert.equal(app.control("trial-save").props.disabled,true);
    click("profile-help");
    assert.equal(app.control("trial-profile-hint").props.hidden,false);
    click("help");
    assert.equal(app.control("trial-max_up-hint").props.hidden,false);
    click("help");
    assert.equal(app.control("trial-profile-hint").props.hidden,true);
    assert.equal(app.control("trial-max_up-hint").props.hidden,true);
    assert.equal(app.requests.length,1);
    assert.equal(app.posts.length,0);
    edit("profile","performance"); edit("min_down","150");edit("max_down","100");
    click("save");click("stop");assert.equal(app.posts.length,0);
    click("reset");assert.equal(app.control("trial-profile").val(),"balanced");
    edit("max_up","50,5");app.window.confirm=()=>false;
    click("save");assert.equal(app.posts.length,0);
    app.window.confirm=()=>true;click("save");click("save");assert.equal(app.posts.length,1);
    const post=app.posts[0];assert.equal(post.payload.operation,"beta_apply");
    assert.equal(post.payload.settings.max_up,"50.5");assert.equal(post.payload.settings.min_up,"auto");
    assert.equal(post.payload.revision,r.revision);post.callback({message:"Saved"});
    reply({...r,running:false,recovery_pending:false});
    edit("interface","pppoe0");click("save");
    assert.equal(app.posts[1].payload.operation,"beta_save");
    app.posts[1].callback({message:"Reload"});
    reply({...r,beta_editor:false});edit("profile","throughput");click("save");
    assert.equal(app.posts.length,2);
}
console.log("Beta settings validation, discard, confirmation and revision checks passed");

// Optionally exercise the final staged Beta 3 template, including package substitutions.
if(process.argv[2]){
    const view=fs.readFileSync(process.argv[2],"utf8");
    assert.match(view,process.argv[3]?/Beta 16 lab/:/Beta 3 lab/);
    const script=view.match(/<script>([\s\S]*?)<\/script>/)[1];
    for(const pending of [true,false,undefined]){
        const app=harness({},script);
        const settings={profile:"performance",enable:"NO",active:"YES",interface:"auto",
            probe_targets:"1.1.1.1,8.8.8.8,9.9.9.9",min_up:"auto",min_down:"auto",
            max_up:"",max_down:"",snapshot_interval:"1"};
        const row={status:"ok",running:false,beta_service:true,beta_editor:true,settings,
            reload_pending:false,recovery_pending:false,setup_state:"no_pending_receipt",
            rate_policy:{automatic_max_mbps:2000},revision:"a".repeat(64),pending_edit:pending};
        const q=app.requests.at(-1);
        q.success(row);q.complete();
        assert.equal(app.control("trial-start").props.disabled,pending!==false);
        if(pending===true){assert.equal(app.control("trial-save").props.disabled,false);}
        app.event("trial-start","click");
        assert.equal(app.posts.length,pending===false?1:0);
    }
    console.log("Packaged Beta start guard passed");
}

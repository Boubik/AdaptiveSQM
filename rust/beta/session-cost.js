        // Session means. Adapter CPU is a subset of broker CPU.
        var costs=[];
        $("#asqm-route-proof").prop("hidden",true).text("");
        if(timed && count(d.samples_total) && d.samples_total>0){
            if(numeric(d.native_calls_per_second) && d.native_calls_per_second>=0){
                costs.push(fmt(d.native_calls_per_second*seconds/d.samples_total)+" external commands/sample");
            }
            if(!s.native_issue && ["proof_calls","proof_verified","proof_cli","paired_primes",
                    "poll_cpu_us","commit_cpu_us","prime_cpu_us"].every(function(k){return count(n[k]);}) &&
                    n.proof_verified+n.proof_cli<=n.proof_calls && n.paired_primes<=n.proof_calls){
                var attempts=n.proof_calls-n.proof_cli;
                if(count(n.proof_renewed) && n.proof_renewed<=n.proof_verified && n.proof_calls){
                    costs.push("Native share "+fmt(100*attempts/n.proof_calls)+"% · Renewed "+n.proof_renewed);
                    var reasons=["inactive","recovery","adapter","anchor","warming","expired","clock"];
                    var cli=reasons.filter(function(k){return count(n["cli_"+k]) && n["cli_"+k]>0;});
                    var names=["inactive adapter","recovery","adapter unavailable","missing anchor",
                        "warming up","expired route comparison","clock discontinuity"];
                    if(reasons.every(function(k){return count(n["cli_"+k]);}) &&
                            reasons.reduce(function(sum,k){return sum+n["cli_"+k];},0)===n.proof_cli){
                        $("#asqm-route-proof").prop("hidden",false).text("Route checks · CLI "+
                            n.proof_cli+" of "+n.proof_calls+" · renewed "+n.proof_renewed+
                            (cli.length?" · "+cli.map(function(k){
                                return names[reasons.indexOf(k)]+" "+n["cli_"+k];}).join(", "):""));
                    }
                    if(cli.length){costs.push("CLI reasons "+cli.map(function(k){
                        return k+" "+n["cli_"+k];}).join(", "));}
                }
                costs.push("Broker CPU (% of one core) "+["poll","commit","prime"].map(function(k){
                    return k+" "+fmt(n[k+"_cpu_us"]/(seconds*10000));
                }).join(" · "));
                costs.push("Native checks passed / attempted "+n.proof_verified+" / "+
                    (n.proof_calls-n.proof_cli)+" · CLI checks "+n.proof_cli+" · Paired counter checks "+n.paired_primes);
            }
            var fields=["route","shaper","echo"];
            if(!s.native_issue && fields.every(function(k){return count(n[k+"_cpu_us"]);})){
                costs.push("Adapter CPU (µs/sample, included above) "+fields.map(function(k){
                    return k+" "+fmt(n[k+"_cpu_us"]/d.samples_total);
                }).join(" · "));
            }
        }
        $("#asqm-external").prop("hidden",true);
        $("#asqm-phases").prop("hidden",true);
        if(timed && !s.native_issue && seconds>0 && n && count(n.entry_native) && count(n.extra_native)){
            costs.push("Native entry routes "+n.entry_native+" · Supplemental shaper checks "+n.extra_native);
            var phases=["poll","commit","prime"];
            if(phases.every(function(k){return count(n[k+"_commands"]);})){
                var total=phases.reduce(function(sum,k){return sum+n[k+"_commands"];},0);
                if(total>0 && total<=9007199254740991){
                    phases.forEach(function(k){
                        var calls=n[k+"_commands"],share=100*calls/total;
                        $("#asqm-share-"+k).val(share);
                        $("#asqm-phase-"+k).text(calls+" · "+fmt(share)+"%");
                    });
                    $("#asqm-phases").prop("hidden",false);
                }
                costs.push("External commands by phase · "+phases.map(function(k){
                    return k+" "+n[k+"_commands"];}).join(" · "));
            }
            var children=["ipfw","route","ifconfig","ping","netstat","mixed"];
            if(children.every(function(k){return count(n["child_"+k+"_us"]);})){
                children.forEach(function(k){
                    $("#asqm-cpu-"+k).text(fmt(n["child_"+k+"_us"]/(seconds*10000))+"%");
                });
                costs.push("IPFW + route child CPU "+fmt((n.child_ipfw_us+n.child_route_us)/
                    (seconds*10000))+"% of one core · excludes mixed commands");
                $("#asqm-external").prop("hidden",false);
            }
        }
        $("#asqm-cost-details").prop("hidden",!costs.length);
        $("#asqm-session-cost").prop("hidden",!costs.length).text(costs.length?
            "Session · "+costs.join("\n"):"");
        // A dated history observation, never carried into the live health decision.
        if(!s || data.history_range!=="live"){
            var interval=s && data.history_available && data.interval_cpu;
            var visible=!!interval && numeric(interval.percent) && interval.percent>=0 &&
                numeric(interval.seconds) && interval.seconds>=55 && interval.seconds<=75 &&
                numeric(interval.ended) && interval.ended>0 && interval.ended<8640000000000;
            var activity="";
            if(visible && numeric(interval.samples_per_minute)){
                activity+=" · "+fmt(interval.samples_per_minute)+" samples/min";
                var keys=["route","ipfw","ifconfig","netstat","ping"];
                if(numeric(interval.commands_per_sample) && interval.commands &&
                        keys.every(function(k){return count(interval.commands[k]);})){
                    activity+=" · "+fmt(interval.commands_per_sample)+" commands/sample · "+
                        keys.map(function(k){return k+" "+interval.commands[k];}).join(" / ");
                    activity+=" · IPFW + route/min "+fmt(60*(interval.commands.ipfw+
                        interval.commands.route)/interval.seconds);
                    if(interval.samples_per_minute>0){
                        activity+=" · CPU "+fmt(interval.percent*600/interval.samples_per_minute)+" ms/sample";
                    }
                    if(interval.samples_per_minute<50){activity+=" · below 50 samples/min";}
                }
            }
            $("#asqm-minute").prop("hidden",!visible).text(visible?
                "Broker CPU · last recorded "+Math.round(interval.seconds)+" s ending "+
                new Date(interval.ended*1000).toLocaleTimeString()+" · "+fmt(interval.percent)+
                "% of one core"+(interval.percent>5?" · above 5%":"")+activity:"");
        }

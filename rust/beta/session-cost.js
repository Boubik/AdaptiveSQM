        // Session means. Adapter CPU is a subset of broker CPU.
        var costs=[];
        if(timed && count(d.samples_total) && d.samples_total>0){
            if(numeric(d.native_calls_per_second) && d.native_calls_per_second>=0){
                costs.push(fmt(d.native_calls_per_second*seconds/d.samples_total)+" external commands");
            }
            var fields=["route","shaper","echo"];
            if(!s.native_issue && fields.every(function(k){return count(n[k+"_cpu_us"]);})){
                costs.push("Adapter CPU (µs) "+fields.map(function(k){
                    return k+" "+fmt(n[k+"_cpu_us"]/d.samples_total);
                }).join(" · "));
            }
        }
        $("#asqm-session-cost").prop("hidden",!costs.length).text(costs.length?
            "Session average per sample · "+costs.join(" · "):"");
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
                }
            }
            $("#asqm-minute").prop("hidden",!visible).text(visible?
                "Broker CPU · last recorded "+Math.round(interval.seconds)+" s ending "+
                new Date(interval.ended*1000).toLocaleTimeString()+" · "+fmt(interval.percent)+
                "% of one core"+(interval.percent>5?" · above 5%":"")+activity:"");
        }

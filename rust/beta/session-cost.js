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

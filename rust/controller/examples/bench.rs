#![forbid(unsafe_code)]
use serde_json::json;
use std::{fs, time::Instant};
fn main() {
    let mut baseline = None;
    for pass in 0..=10 {
        let mut trace = adaptive_sqm::workload();
        let mut times = Vec::with_capacity(3500);
        let mut actions = vec![];
        let start = cpu_time::ProcessTime::now();
        for i in 1..=3500 {
            let now = Instant::now();
            let a = trace.next().unwrap();
            times.push(now.elapsed().as_nanos() as u64);
            if let Some(d) = a {
                actions.push((i, d))
            }
        }
        let spent = start.elapsed().as_nanos() as u64;
        times.sort_unstable();
        let status = fs::read_to_string("/proc/self/status").unwrap();
        let mem = |key: &str| {
            status
                .lines()
                .find(|line| line.starts_with(key))
                .unwrap()
                .split_whitespace()
                .nth(1)
                .unwrap()
                .parse::<u64>()
                .unwrap()
        };
        let mut result = json!([
            spent,
            times[1749],
            times[3324],
            times[3464],
            mem("VmRSS:"),
            mem("VmHWM:")
        ]);
        if pass == 0 {
            result.as_array_mut().unwrap().push(json!(actions));
            baseline = Some(actions);
        } else {
            assert_eq!(Some(actions), baseline);
        }
        println!("{result}");
    }
}

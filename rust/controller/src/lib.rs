#![forbid(unsafe_code)]
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::VecDeque;

type Pair = [f64; 2];
type Rates = [u32; 2];
type Action = (usize, u32, String);
type Row = (f64, Pair, f64, Option<f64>);
const NAMES: [&str; 2] = ["down", "up"];
const LOAD: Pair = [0.90, 0.85];
fn mb(r: Rates) -> Pair {
    r.map(|x| x as f64 / 1000.)
}
fn kb(x: f64) -> u32 {
    (x * 1000.).round_ties_even() as u32
}
// Decimal formatting rounds the original binary float, avoiding double
// rounding from multiplying by a power of ten before rounding.
fn rounded(x: f64, n: usize) -> f64 {
    format!("{x:.n$}").parse().expect("formatted finite number")
}
fn rate(x: f64, r: f64) -> f64 {
    rounded(
        x,
        if r >= 10. {
            1
        } else if r >= 1. {
            2
        } else {
            3
        },
    )
}
fn observable(old: u32, mut new: u32, up: bool) -> u32 {
    if new >= 1_000_000 {
        new = if up { new / 1000 } else { new.div_ceil(1000) } * 1000
    }
    if up {
        new.max(old)
    } else {
        new.min(old)
    }
}
fn median(mut v: Vec<f64>) -> f64 {
    v.sort_unstable_by(f64::total_cmp);
    let m = v.len() / 2;
    if v.len() % 2 == 1 {
        v[m]
    } else {
        (v[m - 1] + v[m]) / 2.
    }
}
#[derive(Serialize)]
struct Probe {
    i: usize,
    old: f64,
    new: f64,
    before: f64,
    start: f64,
    samples: Vec<f64>,
    delays: Vec<f64>,
    low_load: u32,
}
#[derive(Serialize)]
struct Feedback {
    i: usize,
    start: f64,
    delay: f64,
    traffic: f64,
    delays: Vec<f64>,
    other_traffic: f64,
    mixed: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sample {
    schema: u32,
    kind: String,
    sequence: u32,
    at: f64,
    rates: Rates,
    traffic: Pair,
    #[serde(deserialize_with = "Deserialize::deserialize")]
    delay: Option<f64>,
    #[serde(deserialize_with = "Deserialize::deserialize")]
    raw: Option<f64>,
    ready: bool,
    quality: bool,
    quorum: bool,
    #[serde(default, deserialize_with = "present")]
    increase_allowed: Option<[bool; 2]>,
    #[serde(default, deserialize_with = "present")]
    learned_ceiling: Option<[Option<u32>; 2]>,
    #[serde(default, deserialize_with = "present")]
    gain_state: Option<String>,
}
fn present<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    d: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}

struct Policy {
    floors: Pair,
    caps: Pair,
    thresholds: [f64; 3],
    hist: VecDeque<Row>,
    hint: [Option<f64>; 2],
    retry: [u32; 2],
    scale: Pair,
    blocked: Pair,
    down: Pair,
    no_response: [u32; 2],
    probe: Option<Probe>,
    feedback: Option<Feedback>,
    reason: &'static str,
    result: Value,
    response: Value,
}
impl Policy {
    fn new(floors: Rates, caps: Rates, thresholds: [f64; 3], hints: [Option<u32>; 2]) -> Self {
        Self {
            floors: mb(floors),
            caps: mb(caps),
            thresholds,
            hist: VecDeque::with_capacity(120),
            hint: hints.map(|v| v.map(|x| x as f64 / 1000.)),
            retry: [300; 2],
            scale: [1.; 2],
            blocked: [0.; 2],
            down: [0.; 2],
            no_response: [0; 2],
            probe: None,
            feedback: None,
            reason: "hold",
            result: Value::Null,
            response: Value::Null,
        }
    }
    fn loaded(&self, row: &Row, i: usize, r: Pair) -> bool {
        row.1[i] >= (0.05 * r[i]).max((0.6 * r[i]).min(0.5 * self.floors[i]))
    }
    fn window(&self, t: f64, seconds: f64) -> impl Iterator<Item = &Row> {
        self.hist
            .iter()
            .rev()
            .take_while(move |x| t - x.0 <= seconds)
    }
    fn classify(&self, t: f64, r: Pair, ready: bool) -> Vec<(usize, &'static str, f64)> {
        let mut out = vec![];
        let [_, high, severe] = self.thresholds;
        let Some(last) = self.hist.back() else {
            return out;
        };
        if last.2 < high {
            return out;
        }
        for i in 0..2 {
            if !self.loaded(last, i, r) {
                continue;
            }
            let spike =
                |x: &&Row| x.2 >= severe + if i == 0 { 10. } else { 0. } && self.loaded(x, i, r);
            let elevated = |x: &&Row| x.2 >= high && self.loaded(x, i, r);
            let chronic = |seconds, n, min_count, fraction| {
                let w = self.window(t, seconds);
                let len = w.count();
                let hits = self.window(t, seconds).filter(elevated).count();
                len >= n && hits >= min_count && hits as f64 >= fraction * len as f64
            };
            let kind = if self.window(t, 4.5).take(3).filter(spike).count() >= 2 {
                "severe"
            } else if !ready {
                continue;
            } else if self.window(t, 12.5).filter(spike).count() >= 3 {
                "repeated_spikes"
            } else if self
                .window(t, 4.5)
                .filter(elevated)
                .filter(|x| x.3.is_some_and(|d| d >= high))
                .count()
                >= 3
            {
                "sustained"
            } else if chronic(30., 0, 6, 0.25) {
                "chronic"
            } else if chronic(120., 30, 12, 0.15) {
                "chronic_long"
            } else {
                continue;
            };
            out.push((
                i,
                kind,
                median(
                    self.window(t, 12.5)
                        .filter(elevated)
                        .map(|x| x.1[i] / r[i])
                        .collect(),
                ),
            ));
        }
        out.sort_by(|a, b| b.2.total_cmp(&a.2));
        out
    }
    fn assess(&mut self, t: f64, r: Pair, v: Pair, raw: f64) {
        let Some(p) = self.feedback.as_mut() else {
            return;
        };
        let i = p.i;
        if t - p.start >= 0.9
            && (v[1 - i] - p.other_traffic).abs() <= 0.15 * r[1 - i]
            && v[i] >= 0.7 * p.traffic.min(r[i])
        {
            p.delays.push(raw)
        }
        if t - p.start < 6. {
            return;
        }
        let after = (p.delays.len() >= 3).then(|| median(p.delays.clone()));
        let outcome = match after {
            None => {
                if p.mixed {
                    self.down[i] = self.down[i].max(t + 15.)
                }
                "inconclusive"
            }
            Some(x) if x < self.thresholds[1] || x <= 0.8 * p.delay => {
                self.no_response[i] = 0;
                "delay_improved"
            }
            _ => {
                self.no_response[i] += 1;
                if self.no_response[i] >= 2 {
                    self.down[i] = self.down[i].max(t + 30.);
                    self.no_response[i] = 0
                }
                "no_clear_delay_gain"
            }
        };
        self.response = json!({"direction":NAMES[i],"outcome":outcome,"before_excess_ms":rounded(p.delay,2),"after_excess_ms":after.map(|x|rounded(x,2)),"valid_samples":p.delays.len(),"mixed_load":p.mixed});
        self.feedback = None;
    }
    fn finish(
        &mut self,
        t: f64,
        outcome: &'static str,
        mut retry: u32,
        retain: bool,
    ) -> Option<Action> {
        let p = self.probe.take()?;
        let i = p.i;
        if outcome == "no_confirmed_gain" {
            retry = self.retry[i];
            self.retry[i] = (retry * 2).min(1800)
        }
        let gain = outcome == "gain_observed";
        if gain {
            self.retry[i] = 300;
            if self.hint[i].is_some_and(|h| p.new < h) {
                retry = 5
            }
            self.scale[i] = (self.scale[i] + 0.25).min(1.)
        }
        let failure = matches!(
            outcome,
            "congestion" | "no_confirmed_gain" | "unstable_probe_replies" | "trusted_evidence_lost"
        );
        if failure {
            self.scale[i] = (self.scale[i] * 0.5).max(0.25)
        }
        if !retain && (failure || outcome == "missing_rtt") {
            self.hint[i] = None
        }
        self.blocked[i] = t + retry as f64;
        let after = (!p.samples.is_empty()).then(|| rounded(median(p.samples.clone()), 3));
        self.result = json!({"direction":NAMES[i],"outcome":outcome,"old_mbps":p.old,"tested_mbps":p.new,"before_traffic_mbps":rounded(p.before,3),"after_traffic_mbps":after,"valid_samples":p.samples.len(),"retry_seconds":retry});
        self.reason = outcome;
        (!gain).then(|| (i, kb(p.old), format!("rollback_probe_{outcome}")))
    }
    fn monitor(&mut self, s: &Sample, r: Pair, raw: f64, congestion: bool) -> Option<Action> {
        let t = s.at;
        if congestion {
            return self.finish(t, "congestion", 120, false);
        }
        if !s.quality {
            return self.finish(t, "unstable_probe_replies", 30, false);
        }
        let p = self.probe.as_mut()?;
        let i = p.i;
        let elapsed = t - p.start;
        if elapsed >= 0.9 {
            if let Some(delay) = s
                .delay
                .filter(|_| s.traffic[i] >= 0.85 * p.old && s.traffic[1 - i] < 0.6 * r[1 - i])
            {
                p.samples.push(s.traffic[i]);
                p.delays.push(raw.max(delay));
                p.low_load = 0
            } else {
                p.low_load += 1
            }
        }
        let needed = (0.005 * p.old)
            .clamp(0.001, [0.5, 0.2][i])
            .max((p.new - p.old) * 0.4);
        let n = p.samples.len();
        let gain = if n == 0 {
            0.
        } else {
            median(p.samples.clone()) - p.before
        };
        let trusted = s.gain_state.as_deref();
        if n >= 3
            && elapsed >= 3.
            && gain >= needed
            && p.samples
                .iter()
                .filter(|&&v| v >= p.before + needed)
                .count()
                >= (2 * n).div_ceil(3)
            && p.delays.iter().all(|&d| d < self.thresholds[1])
            && matches!(trusted, None | Some("confirm"))
        {
            return self.finish(t, "gain_observed", 20, false);
        }
        if trusted == Some("confirm") {
            return self.finish(t, "trusted_evidence_lost", 30, false);
        }
        if p.low_load >= 2 || elapsed >= 8. {
            if n >= 3 && gain < needed {
                return self.finish(t, "no_confirmed_gain", 300, false);
            }
            let why = if p.low_load >= 2 {
                "load_ended"
            } else {
                "insufficient_or_unstable_gain"
            };
            return self.finish(t, why, 20, false);
        }
        self.reason = "probe_in_progress";
        None
    }
    fn step(&mut self, s: &Sample) -> Option<Action> {
        self.reason = "hold";
        self.result = Value::Null;
        self.response = Value::Null;
        let t = s.at;
        let r = mb(s.rates);
        let v = s.traffic;
        let [low, high, _] = self.thresholds;
        if let Some(p) = &self.probe {
            match s.gain_state.as_deref() {
                Some("hold") => {
                    self.reason = "trusted_write_cooldown";
                    return None;
                }
                Some("no_gain") => return self.finish(t, "no_confirmed_gain", 300, false),
                Some("rollback") => {
                    let mut orig = r;
                    orig[p.i] = p.old;
                    let keep = s.learned_ceiling.is_some()
                        && self.hint[p.i].is_some()
                        && s.ready
                        && s.quality
                        && [s.raw, s.delay].iter().all(|x| x.is_some_and(|d| d <= low))
                        && (0..2).all(|i| v[i] < 0.5 * orig[i]);
                    return self.finish(t, "trusted_evidence_lost", 30, keep);
                }
                _ => {}
            }
        }
        let Some(raw) = s.raw.or(s.delay) else {
            self.hist.clear();
            self.reason = "learning_or_probe_failure";
            if self.probe.as_ref().is_some_and(|p| t - p.start >= 8.) {
                return self.finish(t, "missing_rtt", 30, false);
            }
            return None;
        };
        if self.hist.back().is_some_and(|x| t - x.0 > 2.5) {
            self.hist.clear()
        }
        if self.hist.len() == 120 {
            self.hist.pop_front();
        }
        self.hist.push_back((t, v, raw, s.delay));
        self.assess(t, r, v, raw);
        let congestion = self.classify(t, r, s.ready);
        if self.probe.is_some() {
            return self.monitor(s, r, raw, !congestion.is_empty());
        }
        if let Some(&(i, kind, score)) = congestion.first() {
            if congestion.len() > 1 && score - congestion[1].2 < 0.25 {
                self.reason = "congestion_direction_ambiguous";
                return None;
            }
            if t < self.down[i] || self.feedback.is_some() {
                self.reason = "decrease_cooldown";
                return None;
            }
            if r[i] <= self.floors[i] {
                self.reason = "at_minimum";
                return None;
            }
            let fraction = if kind == "severe" {
                [0.10, 0.15]
            } else {
                [0.03, 0.05]
            };
            let target = rate(r[i] * (1. - fraction[i]), r[i])
                .min(rounded(r[i] - 0.001, 3))
                .max(self.floors[i]);
            let new = observable(s.rates[i], kb(target), false);
            if new < s.rates[i] {
                self.down[i] = t + 6.;
                self.blocked[i] = t + 120.;
                return Some((i, new, format!("decrease_{}_{kind}", NAMES[i])));
            }
            return None;
        }
        if !s.ready {
            self.reason = "learning_baseline";
            return None;
        }
        if !s.quality {
            self.reason = "increase_blocked_probe_quality";
            return None;
        }
        let delay = s.delay?;
        let recent: Vec<_> = self.window(t, 5.5).take(5).collect();
        if recent.len() < 5 || recent.iter().any(|x| x.2 >= high) || self.feedback.is_some() {
            return None;
        }
        // Opposing load must be below 60%, so candidates are mutually exclusive.
        let i = (0..2).find(|&i| {
            let demanded =
                |traffic: Pair| traffic[i] >= LOAD[i] * r[i] && traffic[1 - i] < 0.6 * r[1 - i];
            t >= self.blocked[i]
                && t >= self.down[i]
                && demanded(v)
                && recent.iter().filter(|x| demanded(x.1)).count() >= 4
        })?;
        let clean = recent.iter().all(|x| x.2 <= low);
        let factor = if clean { 0.03 } else { 0.01 };
        let warm = self.hint[i].filter(|&h| h > r[i] && h <= self.caps[i] && clean && delay <= low);
        let ceiling = if i == 0 || r[i] >= 1000. || warm.is_some() {
            5.
        } else {
            0.5
        };
        let target = rate(r[i] + (r[i] * factor).min(ceiling) * self.scale[i], r[i])
            .max(rounded(r[i] + 0.001, 3))
            .min(warm.unwrap_or(self.caps[i]));
        let old = s.rates[i];
        let new = observable(
            old,
            if warm.is_some() {
                kb(target).min(upper(old))
            } else {
                kb(target)
            },
            true,
        );
        (new > old).then(|| (i, new, format!("increase_{}", NAMES[i])))
    }
    fn applied(&mut self, t: f64, r: Pair, (i, new, reason): Action) {
        if reason.starts_with("increase_") {
            let samples = self
                .window(t, 5.5)
                .take(5)
                .map(|x| x.1[i])
                .filter(|&v| v >= LOAD[i] * r[i])
                .collect();
            self.probe = Some(Probe {
                i,
                old: r[i],
                new: new as f64 / 1000.,
                before: median(samples),
                start: t,
                samples: vec![],
                delays: vec![],
                low_load: 0,
            })
        } else if reason.starts_with("decrease_") {
            self.hint[i] = None;
            let rows: Vec<_> = self
                .window(t, 5.)
                .filter(|x| x.2 >= self.thresholds[1] && self.loaded(x, i, r))
                .collect();
            if !rows.is_empty() {
                let other = median(rows.iter().map(|x| x.1[1 - i]).collect());
                self.feedback = Some(Feedback {
                    i,
                    start: t,
                    delay: median(rows.iter().map(|x| x.2).collect()),
                    traffic: median(rows.iter().map(|x| x.1[i]).collect()),
                    delays: vec![],
                    other_traffic: other,
                    mixed: other >= 0.3 * r[1 - i],
                })
            }
        }
        self.hist.clear()
    }
}
fn upper(old: u32) -> u32 {
    old + (old * 3 / 100).clamp(1, 5000)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rounding() {
        assert_eq!(rounded(2.675, 2), 2.67);
        assert_eq!(rate(10.25, 10.), 10.2);
        assert_eq!(rate(10.75, 10.), 10.8);
        assert_eq!(rate(0.0625, 0.1), 0.062);
        assert_eq!(observable(999999, 1000999, true), 1000000);
        assert_eq!(observable(1001000, 1000001, false), 1001000);
        assert_eq!(observable(1000000, 999999, false), 999999);
        assert_eq!(upper(155000), 159650);
    }
}
mod worker;
pub use worker::Engine;

/// Precomputed synthetic policy workload for offline timing. No worker
/// authority. Every returned action is applied to this iterator only.
pub fn workload() -> impl Iterator<Item = Option<(usize, u32, String)>> {
    let mut p = Policy::new([20000, 4000], [200000, 40000], [20., 30., 50.], [None; 2]);
    let mut rates = [100000, 20000];
    let rows: Vec<_> = (1..=3500)
        .map(|sequence| {
            let phase = sequence % 100;
            let traffic = match phase {
                0..=19 => [0., 0.],
                20..=49 => [99., 1.],
                50..=79 => [1., 20.],
                _ => [90., 18.],
            };
            let raw = Some(if matches!(phase,41..=45|70..=75|90..=95) {
                70.
            } else {
                2.
            });
            Sample {
                schema: 1,
                kind: String::new(),
                sequence,
                at: sequence as f64,
                rates,
                traffic,
                delay: raw,
                raw,
                ready: true,
                quality: true,
                quorum: true,
                increase_allowed: None,
                learned_ceiling: None,
                gain_state: None,
            }
        })
        .collect();
    rows.into_iter().map(move |mut s| {
        s.rates = rates;
        let action = p.step(&s);
        if let Some((i, new, _)) = &action {
            p.applied(s.at, mb(rates), action.clone().unwrap());
            rates[*i] = *new;
        }
        action
    })
}

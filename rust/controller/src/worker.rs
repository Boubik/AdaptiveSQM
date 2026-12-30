use super::*;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Session {
    schema: u32,
    kind: String,
    rates: Rates,
    floors: Rates,
    caps: Rates,
    thresholds: [f64; 3],
    holds: Pair,
    hints: [Option<u32>; 2],
    diagnostics: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ack {
    schema: u32,
    kind: String,
    sequence: u32,
    rates: Rates,
}
pub struct Engine {
    policy: Policy,
    rates: Rates,
    floors: Rates,
    caps: Rates,
    holds: Pair,
    sequence: u32,
    last: f64,
    missing: u32,
    recovery: u32,
    pending: Option<Action>,
    raw: Option<Action>,
    closed: bool,
    diagnostics: bool,
    telemetry: VecDeque<Row>,
}
fn bounded(data: &[u8]) -> bool {
    data.len() <= 512
        && data.is_ascii()
        && data.iter().find(|x| !x.is_ascii_whitespace()) == Some(&b'{')
}
fn valid_hints(h: [Option<u32>; 2], lo: Rates, hi: Rates) -> bool {
    (0..2).all(|i| {
        h[i].is_none_or(|x| (lo[i]..=hi[i]).contains(&x) && (x < 1000000 || x % 1000 == 0))
    })
}
impl Engine {
    pub fn new(data: &[u8]) -> Option<Self> {
        if !bounded(data) {
            return None;
        }
        let s: Session = serde_json::from_slice(data).ok()?;
        if s.schema != 1
            || s.kind != "reset"
            || !(0..2).all(|i| {
                s.floors[i] > 0
                    && s.caps[i] <= 2000000
                    && (s.floors[i]..=s.caps[i]).contains(&s.rates[i])
                    && (0.0..=1e9).contains(&s.holds[i])
            })
            || s.holds[0] < s.holds[1]
            || !valid_hints(s.hints, s.floors, s.caps)
            || !s.thresholds.iter().all(|x| (1.0..=1000.0).contains(x))
            || !s.thresholds.windows(2).all(|pair| pair[0] < pair[1])
        {
            return None;
        }
        Some(Self {
            policy: Policy::new(s.floors, s.caps, s.thresholds, s.hints),
            rates: s.rates,
            floors: s.floors,
            caps: s.caps,
            holds: s.holds,
            sequence: 0,
            last: -1.,
            missing: 0,
            recovery: 0,
            pending: None,
            raw: None,
            closed: false,
            diagnostics: s.diagnostics,
            telemetry: VecDeque::new(),
        })
    }
    pub fn frame(&mut self, data: &[u8]) -> bool {
        self.raw = None;
        if self.closed || !bounded(data) {
            self.closed = true;
            return false;
        }
        let accepted = if let Ok(s) = serde_json::from_slice::<Sample>(data) {
            self.sample(&s)
        } else if let Ok(a) = serde_json::from_slice::<Ack>(data) {
            self.ack(a)
        } else {
            false
        };
        self.closed = !accepted;
        accepted
    }
    fn ack(&mut self, a: Ack) -> bool {
        let Some((i, new, _)) = &self.pending else {
            return false;
        };
        let mut desired = self.rates;
        desired[*i] = *new;
        if a.schema != 1 || a.kind != "applied" || a.sequence != self.sequence || a.rates != desired
        {
            return false;
        }
        self.policy
            .applied(self.last, mb(self.rates), self.pending.take().unwrap());
        self.rates = desired;
        true
    }
    fn sample(&mut self, s: &Sample) -> bool {
        let gain = s.gain_state.as_deref();
        if self.pending.is_some()
            || self.sequence >= 3600
            || s.kind != "sample"
            || s.schema != 1
            || s.sequence != self.sequence + 1
            || s.rates != self.rates
            || !(0.0..=1e9).contains(&s.at)
            || s.at <= self.last
            || (self.sequence > 0 && s.at - self.last > 5.)
            || !s.traffic.iter().all(|v| (0.0..=100000.).contains(v))
            || [s.raw, s.delay]
                .into_iter()
                .flatten()
                .any(|d| !(0.0..=60000.).contains(&d))
            || (s.delay.is_some() && s.raw.is_none())
            || (!s.quorum && (s.ready || s.quality || s.raw.is_some()))
            || !matches!(
                gain,
                None | Some("idle" | "wait" | "hold" | "confirm" | "rollback" | "no_gain")
            )
        {
            return false;
        }
        let p = &mut self.policy;
        if let Some(h) = s.learned_ceiling {
            if !valid_hints(h, self.floors, self.caps) {
                return false;
            }
            for (current, limit) in p.hint.iter_mut().zip(h) {
                if current.map(kb) > limit {
                    *current = None
                }
            }
        }
        self.sequence += 1;
        self.last = s.at;
        if !s.quorum {
            self.missing += 1;
            self.recovery = 0;
            p.hist.clear();
            p.feedback = None;
            return self.missing < 5;
        }
        if self.missing > 0 {
            self.recovery += 1;
            if self.recovery < 2 {
                return true;
            }
            self.recovery = 0;
            self.missing = 0;
        }
        for i in 0..2 {
            p.blocked[i] = p.blocked[i].max(self.holds[0]);
            p.down[i] = p.down[i].max(self.holds[1])
        }
        if gain.is_some_and(|g| (g != "idle") != p.probe.is_some()) {
            return false;
        }
        self.raw = p.step(s);
        if self.diagnostics {
            if let Some(row) = p.hist.back().filter(|row| row.0 == s.at) {
                while self.telemetry.len() >= 1800
                    || self.telemetry.front().is_some_and(|x| s.at - x.0 > 120.)
                {
                    self.telemetry.pop_front();
                }
                self.telemetry.push_back(*row)
            }
        }
        let Some((i, mut new, why)) = self.raw.clone() else {
            return true;
        };
        let old = self.rates[i];
        if why.starts_with("increase_") {
            if !s.increase_allowed.unwrap_or([true; 2])[i] {
                return true;
            }
            new = observable(old, new.min(upper(old)), true);
        } else if why.starts_with("decrease_") {
            new = observable(old, new.max(old - (old * 15 / 100).max(1)), false)
        }
        if new == old {
            return true;
        }
        if !(self.floors[i]..=self.caps[i]).contains(&new)
            || (new > old) != why.starts_with("increase_")
        {
            return false;
        }
        self.pending = Some((i, new, why));
        true
    }
    /// Host interface. A proposal remains pending until a matching ACK.
    pub fn pending(&self) -> Option<&(usize, u32, String)> {
        self.pending.as_ref()
    }

    pub fn sequence(&self) -> u32 {
        self.sequence
    }

    pub fn snapshot(&self) -> Value {
        let p = &self.policy;
        json!([
            self.closed,
            self.sequence,
            self.last,
            self.missing,
            self.recovery,
            self.rates,
            self.pending,
            self.raw,
            p.reason,
            p.retry,
            p.scale,
            p.blocked,
            p.down,
            p.no_response,
            p.hint,
            p.probe,
            p.feedback,
            p.result,
            p.response,
            p.hist.len(),
            p.hist.back(),
            self.telemetry.len()
        ])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const RESET:&[u8]=br#"{"schema":1,"kind":"reset","floors":[1,1],"caps":[200000,40000],"rates":[155000,20000],"hints":[null,null],"thresholds":[20,30,50],"holds":[0,0],"diagnostics":true}"#;
    fn row(seq: u32, load: f64) -> Vec<u8> {
        serde_json::to_vec(&json!({"schema":1,"kind":"sample","sequence":seq,"at":seq as f64/100.,"rates":[155000,20000],"traffic":[load,0],"delay":1,"raw":1,"ready":true,"quorum":true,"quality":true})).unwrap()
    }
    #[test]
    fn budget_and_history() {
        let mut e = Engine::new(RESET).unwrap();
        for i in 1..=3600 {
            assert!(e.frame(&row(i, 0.)))
        }
        assert_eq!(e.policy.hist.len(), 120);
        assert_eq!(e.telemetry.len(), 1800);
        assert!(!e.frame(&row(3601, 0.)));
    }
    #[test]
    fn verified_bounded_rate_only() {
        for verified in [true, false] {
            let mut e = Engine::new(RESET).unwrap();
            for i in 1..=5 {
                assert!(e.frame(&row(i, 150.)))
            }
            assert_eq!(e.raw.as_ref().unwrap().1, 159700);
            assert_eq!(e.pending.as_ref().unwrap().1, 159650);
            assert!(e.policy.probe.is_none());
            let new = if verified { 159650 } else { 159700 };
            let ack = serde_json::to_vec(
                &json!({"schema":1,"kind":"applied","sequence":5,"rates":[new,20000]}),
            )
            .unwrap();
            assert_eq!(e.frame(&ack), verified);
            assert_eq!(
                e.policy.probe.as_ref().map(|p| p.new),
                verified.then_some(159.65)
            );
            assert!(!e.frame(&ack));
            assert_eq!(e.rates[0], if verified { 159650 } else { 155000 });
        }
    }
    #[test]
    fn invalid_config_and_frames() {
        let reset = std::str::from_utf8(RESET).unwrap();
        for bad in [
            reset.replace("155000", "0"),
            reset.replace("null", "1000001"),
            reset.replace("[0,0]", "[0,1]"),
            reset.replace("true", "null"),
        ] {
            assert!(Engine::new(bad.as_bytes()).is_none());
        }
        for bad in [&[0xff][..], &[b' '; 513], br#"{"schema":1,"schema":1}"#] {
            let mut e = Engine::new(RESET).unwrap();
            assert!(!e.frame(bad));
            assert!(!e.frame(&row(1, 0.)));
        }
    }
}

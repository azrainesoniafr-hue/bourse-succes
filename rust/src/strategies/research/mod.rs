//! The research rules in paper (PROP_*, LEAD_*, SCALP_*): backend/strategies/implementations/research_rules_strategy.py
//! running the research code (backend/strategies/research/), line for line. None is validated.
//!
//! Each call recomputes the rule on the last 24 000 M15 bars (2 000 M1 bars) plus flat future bars, as Python does:
//! pandas' moving averages depend on where the series starts, so the same window gives the same bits.

mod extra;
mod macro_rules;
pub mod market;
pub(super) mod rules;

use super::{Side, Signal, Strategy, Tf, View};
use market::{ny_minute, weekday, Market, Sig, DAY};
use std::collections::{HashMap, HashSet};

const RR_PLACEHOLDER: f64 = 20.0;
pub const M15_BARS: usize = 24_000;
pub const M1_BARS: usize = 2_000;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Bars {
    M15,
    M1,
    /// cash-session M1 bars only
    M1C,
}

type Rule = fn(&Market, &Market) -> Sig;

/// config/research_rules.py INFO: (name, rule, bars, US100 only)
static RULES: [(&str, Rule, Bars, bool); 22] = [
    ("PROP_SILVER_BULLET", |m, _| rules::silver_bullet(m), Bars::M15, false),
    ("PROP_TURTLE_SOUP", |m, _| rules::turtle_soup(m), Bars::M15, false),
    ("PROP_ASIAN_BREAKOUT", |m, _| rules::asian_breakout(m), Bars::M15, false),
    ("PROP_NY_ORB", |m, _| rules::ny_orb(m), Bars::M15, false),
    ("PROP_NR7", |m, _| rules::nr7(m), Bars::M15, false),
    ("PROP_WILLIAMS_VB", |m, _| rules::williams_vb(m), Bars::M15, false),
    ("PROP_EMA_CROSS_ADX", |m, _| rules::ema_cross_adx(m), Bars::M15, false),
    ("PROP_HOLY_GRAIL", |m, _| rules::holy_grail(m), Bars::M15, false),
    ("PROP_DONCHIAN", |m, _| rules::donchian(m), Bars::M15, false),
    ("PROP_SUPERTREND", |m, _| rules::supertrend_rule(m), Bars::M15, false),
    ("PROP_RSI2", |m, _| rules::rsi2(m), Bars::M15, false),
    ("PROP_BOLLINGER_MR", |m, _| rules::bollinger_mr(m), Bars::M15, false),
    ("PROP_IBS", |m, _| rules::ibs(m), Bars::M15, false),
    ("PROP_NIGHT_MR", |m, _| rules::night_mr(m), Bars::M15, false),
    ("PROP_TTM_SQUEEZE", |m, _| rules::ttm_squeeze(m), Bars::M15, false),
    ("LEAD_OVERNIGHT_US100", |m, _| extra::overnight(m), Bars::M15, true),
    ("LEAD_NOISE_AREA_US100", |m, _| extra::noise_area(m), Bars::M15, true),
    ("LEAD_FORMED_ORB_US100", extra::formed_orb, Bars::M1C, true),
    ("SCALP_VWAP_TREND_US100", extra::vwap_trend, Bars::M1C, true),
    ("SCALP_ORB5_US100", |m, _| extra::orb5(m), Bars::M1C, true),
    ("SCALP_EMA_STOCH", |m, _| extra::ema_stoch(m), Bars::M1, false),
    ("SCALP_EMA_RSI", |m, _| extra::ema_rsi(m), Bars::M1, false),
];

/// Rust-only macro rules on FRED data (research/macro_2026_12_19/PLAN.md): not in research_rules.py, paper or live.
static MACRO_RULES: [(&str, Rule, Bars, bool); 4] = [
    ("MACRO_RATE_DOLLAR", |m, _| macro_rules::rate_dollar(m), Bars::M15, false),
    ("MACRO_RELEASE_DRIFT", |m, _| macro_rules::release_drift(m), Bars::M15, false),
    // research/macro_v2_2026_12_20/PLAN.md
    ("MACRO_RATE_DOLLAR_H4", |m, _| macro_rules::rate_dollar_h4(m), Bars::M15, false),
    ("MACRO_REAL_RATE", |m, _| macro_rules::real_rate(m), Bars::M15, false),
];

fn all() -> impl Iterator<Item = &'static (&'static str, Rule, Bars, bool)> {
    RULES.iter().chain(MACRO_RULES.iter())
}

/// `_future`: the symbol's trading slots after its last bar, those seen in its last four weeks, else weekdays.
fn future(t: &[i64], minutes: i64, cash_only: bool) -> Vec<i64> {
    let last = t[t.len() - 1];
    let days = if minutes >= 15 { 15 } else { 3 };
    let grid = (1..=days * 1440 / minutes).map(|k| last + k * minutes * 60);
    let slot = |x: i64| weekday(x) * 1440 + x.rem_euclid(DAY) / 60;
    let mut out: Vec<i64> = if minutes >= 15 && last - t[0] >= 14 * DAY {
        let seen: HashSet<i64> = t.iter().filter(|&&x| x > last - 28 * DAY).map(|&x| slot(x)).collect();
        grid.filter(|&x| seen.contains(&slot(x))).collect()
    } else {
        grid.filter(|&x| weekday(x) < 5).collect()
    };
    if cash_only {
        out.retain(|&x| (570..960).contains(&ny_minute(x)));
    }
    out
}

/// `market_of`: the research Market of the closed bars plus flat future bars, and the number of real bars.
fn market_of(symbol: &str, b: &crate::data::Bars, rows: std::ops::Range<usize>, minutes: i64, cash_only: bool) -> (Market, usize) {
    let keep: Vec<usize> = rows.filter(|&i| !cash_only || (570..960).contains(&ny_minute(b.t[i]))).collect();
    let pick = |v: &[f64]| keep.iter().map(|&i| v[i]).collect::<Vec<f64>>();
    let (mut t, mut o, mut h, mut l, mut c): (Vec<i64>, _, _, _, _) =
        (keep.iter().map(|&i| b.t[i]).collect(), pick(&b.open), pick(&b.high), pick(&b.low), pick(&b.close));
    let n = t.len();
    if n > 0 {
        let flat = c[n - 1];
        for x in future(&t, minutes, cash_only) {
            t.push(x);
            o.push(flat);
            h.push(flat);
            l.push(flat);
            c.push(flat);
        }
    }
    (Market::new(symbol, t, o, h, l, c), n)
}

/// `run_rule`: the rule's signal arrays on the M15 rows and, for an M1 rule, the M1 rows given; with the market they
/// were computed on and its number of real bars. None for a name that is not a research rule.
pub fn run_rule(
    name: &str,
    symbol: &str,
    m15: &crate::data::Bars,
    rows15: std::ops::Range<usize>,
    m1: Option<(&crate::data::Bars, std::ops::Range<usize>)>,
) -> Option<(Sig, Market, usize)> {
    let &(_, rule, bars, _) = all().find(|r| r.0 == name)?;
    let (src, n15) = market_of(symbol, m15, rows15, 15, false);
    Some(match (bars, m1) {
        (Bars::M15, _) => (rule(&src, &src), src, n15),
        (_, Some((b, rows))) => {
            let (m, n) = market_of(symbol, b, rows, 1, bars == Bars::M1C);
            (rule(&m, &src), m, n)
        }
        (_, None) => return None,
    })
}

/// `exit_due`, paper's exit on the rule's own signal: is a position opened at `entry_bar` (server seconds; None: any
/// bar) closed at the open of the next bar or of the one just closed? `rows15`, `m1`: the bars paper fetched, of
/// which the last 24 000 M15 and 2 000 M1 are read.
pub fn exit_due(
    name: &str,
    symbol: &str,
    buy: bool,
    entry_bar: Option<i64>,
    m15: &crate::data::Bars,
    rows15: std::ops::Range<usize>,
    m1: Option<(&crate::data::Bars, std::ops::Range<usize>)>,
) -> bool {
    let &(_, _, bars, _) = all().find(|r| r.0 == name).expect("a research rule");
    if rows15.len() < 2 || (bars != Bars::M15 && !m1.as_ref().is_some_and(|(_, r)| r.len() >= 2)) {
        return false;
    }
    let tail = |r: std::ops::Range<usize>, k: usize| r.end.saturating_sub(k).max(r.start)..r.end;
    let (sig, m, n) = run_rule(name, symbol, m15, tail(rows15, M15_BARS), m1.map(|(b, r)| (b, tail(r, M1_BARS))))
        .expect("M1 bars given");
    let flags = if buy { &sig.exit_long } else { &sig.exit_short };
    [n.wrapping_sub(1), n].into_iter().any(|j| j < flags.len() && flags[j] && entry_bar.map_or(true, |e| m.t[j] > e))
}

pub struct ResearchRule {
    name: &'static str,
    bars: Bars,
    us100_only: bool,
    /// `_daily_traded`: entry bars already signalled
    traded: HashSet<i64>,
    /// `_daily_signals`: signals per day of the entry bar (the research engine's max_per_day)
    signals: HashMap<i64, i64>,
    exit_at: Option<i64>,
    /// metadata `entry_bar` of the last signal (server seconds)
    entry_bar: Option<i64>,
}

/// `name in RULES`.
pub fn is_rule(name: &str) -> bool {
    all().any(|r| r.0 == name)
}

/// `name in M1_RULES`: decides on M1 bars.
pub fn is_m1(name: &str) -> bool {
    all().any(|r| r.0 == name && r.2 != Bars::M15)
}

/// `name in LONG_M15`: reads about 200 days of M15 bars.
pub fn is_long_m15(name: &str) -> bool {
    all().any(|r| r.0 == name && r.2 != Bars::M1)
}

pub fn create(name: &str) -> Option<ResearchRule> {
    all().find(|r| r.0 == name).map(|&(name, _, bars, us100_only)| ResearchRule {
        name,
        bars,
        us100_only,
        traded: HashSet::new(),
        signals: HashMap::new(),
        exit_at: None,
        entry_bar: None,
    })
}

impl Strategy for ResearchRule {
    fn frames(&self) -> &'static [Tf] {
        if self.bars == Bars::M15 { &[] } else { &[Tf::M1] }
    }

    fn reset_daily_state(&mut self) {
        self.traded.clear();
        self.signals.clear();
    }

    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (None, self.exit_at)
    }

    fn entry_bar(&self) -> Option<i64> {
        self.entry_bar
    }

    // M15 rules only: an M1 rule's exit would need the M1 window here (none of the 7 of 2026-12-18 is one).
    fn rule_exit(&self, symbol: &str, m15: &crate::data::Bars, i: usize, buy: bool) -> bool {
        self.bars == Bars::M15 && exit_due(self.name, symbol, buy, self.entry_bar, m15, 0..i + 1, None)
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let hold = Signal::hold(0.0);
        if self.us100_only && !matches!(v.symbol, "US100.cash" | "US100") {
            return hold;
        }
        if v.j + 1 < 50 {
            return hold; // not enough M15 bars
        }
        let m1 = (self.bars != Bars::M15).then(|| &v.frames[0]);
        if m1.is_some_and(|w| w.len() < 50) {
            return hold;
        }
        // what the paper fetches; the validation passes its whole history
        let rows15 = (v.j + 1).saturating_sub(M15_BARS)..v.j + 1;
        let Some((sig, m, n)) = run_rule(self.name, v.symbol, &v.m15.bars, rows15, m1.map(|w| (&w.frame.bars, w.start..w.end))) else {
            return hold;
        };
        let price = m1.map_or(v.m15.bars.close[v.j], |w| w.close()[w.len() - 1]);
        // The next bar first, unless the market is shut until it opens; the bar just closed when the call came
        // late or when its stop or limit order filled inside it.
        let step = if self.bars == Bars::M15 { 15 * 60 } else { 60 };
        let next_ok = 0 < n && n < m.n && m.t[n] - m.t[n - 1] <= step;
        let ok = |j: usize| j < sig.entry.len() && sig.entry[j] != 0 && (j + 1 == n || (next_ok && sig.entry_px[j].is_nan()));
        let Some(j) = [Some(n), n.checked_sub(1)].into_iter().flatten().find(|&j| ok(j)) else { return hold };
        if self.traded.contains(&m.t[j]) {
            return hold;
        }
        let day = m.t[j].div_euclid(DAY);
        if *self.signals.get(&day).unwrap_or(&0) >= sig.max_per_day {
            return hold;
        }
        let d = sig.entry[j] as i64;
        let (stop, mut target) = (sig.sl[j], sig.tp[j]);
        let risk = d as f64 * (price - stop);
        if !stop.is_finite() || !(risk > 0.0) {
            return hold; // price already beyond the rule's stop
        }
        if target.is_finite() && d as f64 * (target - price) <= 0.0 {
            return hold; // or beyond its target
        }
        if !target.is_finite() {
            target = price + d as f64 * RR_PLACEHOLDER * risk;
        }
        self.traded.insert(m.t[j]);
        *self.signals.entry(day).or_insert(0) += 1;
        let exit_at = sig.exit_at[j];
        self.exit_at = (0 <= exit_at && (exit_at as usize) < m.n).then(|| m.t[exit_at as usize]);
        self.entry_bar = Some(m.t[j]);
        Signal {
            entry: Some(price),
            side: Some(if d > 0 { Side::Buy } else { Side::Sell }),
            confidence: 60.0, // no score: the rule is either met or not
            stop_loss: Some(stop),
            take_profit: Some(target),
        }
    }
}

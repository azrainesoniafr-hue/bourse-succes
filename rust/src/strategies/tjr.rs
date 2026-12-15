//! TJR (H4 liquidity sweep, M15 confirmation and zone, M5 micro-confirmation, H4 draw on liquidity, SMT pair):
//! backend/strategies/implementations/tjr_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, juan_swing_fib::swing_indices, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;
const MIN_CONFIDENCE_ENTRY: f64 = 55.0;
const MIN_RR: f64 = 2.0;

/// `SYMBOL_CONFIGS` (upper-case keys): pip size and minimum stop in pips.
fn cfg(symbol: &str) -> (f64, f64) {
    match symbol.to_uppercase().as_str() {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" => (0.0001, 12.0),
        "USDJPY" => (0.01, 12.0),
        "GBPJPY" => (0.01, 20.0),
        "EURJPY" => (0.01, 15.0),
        "XAUUSD" => (0.1, 40.0),
        "XAGUSD" => (0.01, 25.0),
        "US30.CASH" | "US100.CASH" => (1.0, 40.0),
        _ => (0.0001, 12.0),
    }
}

/// `_RUNTIME_SPECS["TJR"]["smt"]["pairs"]`, keyed upper-case.
fn smt_pair(symbol: &str) -> Option<&'static str> {
    Some(match symbol.to_uppercase().as_str() {
        "EURUSD" => "GBPUSD",
        "GBPUSD" => "EURUSD",
        "USDJPY" => "GBPJPY",
        "GBPJPY" => "USDJPY",
        "XAUUSD" => "XAGUSD",
        "XAGUSD" => "XAUUSD",
        _ => return None,
    })
}

/// Rows of one frame, oldest first.
#[derive(Clone, Copy)]
struct Rows<'a> {
    o: &'a [f64],
    h: &'a [f64],
    l: &'a [f64],
    c: &'a [f64],
}

impl<'a> Rows<'a> {
    fn of(w: &Window<'a>) -> Rows<'a> {
        Rows { o: w.open(), h: w.high(), l: w.low(), c: w.close() }
    }
    fn len(&self) -> usize {
        self.c.len()
    }
    /// `df.iloc[-n:]`
    fn tail(&self, n: usize) -> Rows<'a> {
        let k = self.len().saturating_sub(n);
        Rows { o: &self.o[k..], h: &self.h[k..], l: &self.l[k..], c: &self.c[k..] }
    }
}

fn max_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

fn min_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

/// `_find_fvg`: the most recent 3-candle gap: (high, low, mid).
fn find_fvg(r: Rows, side: Side, lookback: usize) -> Option<(f64, f64, f64)> {
    let end = r.len() - 1;
    let start = 2.max(end.saturating_sub(lookback));
    for i in (start + 1..=end).rev() {
        let (h1, l1, h3, l3) = (r.h[i - 2], r.l[i - 2], r.h[i], r.l[i]);
        match side {
            Side::Buy if h1 < l3 => return Some((l3, h1, (l3 + h1) / 2.0)),
            Side::Sell if l1 > h3 => return Some((l1, h3, (l1 + h3) / 2.0)),
            _ => {}
        }
    }
    None
}

/// `_find_order_block`: the last opposing candle followed by a move the trade's way: (high, low, mid).
fn find_order_block(r: Rows, side: Side, lookback: usize) -> Option<(f64, f64, f64)> {
    let end = r.len() - 1;
    let start = 1.max(end.saturating_sub(lookback));
    for i in (start + 1..end).rev() {
        let (c, o, c_next) = (r.c[i], r.o[i], r.c[i + 1]);
        let hit = match side {
            Side::Buy => c < o && c_next - c > 0.0,
            Side::Sell => c > o && c_next - c < 0.0,
        };
        if hit {
            return Some((r.h[i], r.l[i], (r.h[i] + r.l[i]) / 2.0));
        }
    }
    None
}

/// `_find_bos`: the last close beyond the last 3-bar swing of the last `lookback` rows.
fn find_bos(r: Rows, side: Side, lookback: usize) -> bool {
    let sub = r.tail(lookback);
    let (sh, sl) = swing_indices(sub.h, sub.l, 3);
    let last = sub.c[sub.len() - 1];
    match side {
        Side::Buy => sh.last().is_some_and(|&i| last > sub.h[i]),
        Side::Sell => sl.last().is_some_and(|&i| last < sub.l[i]),
    }
}

/// `_find_choch`: the last close beyond the middle close, and the first half's mean on the other side.
fn find_choch(r: Rows, side: Side, lookback: usize) -> bool {
    let sub = r.tail(lookback);
    if sub.len() < 10 {
        return false;
    }
    let mid = sub.len() / 2;
    let (prior, current) = (sub.c[mid], sub.c[sub.len() - 1]);
    let first_half = pairwise_sum(&sub.c[..mid]) / mid as f64;
    match side {
        Side::Buy => current > prior && first_half > current * 0.998,
        Side::Sell => current < prior && first_half < current * 1.002,
    }
}

/// The confirmation found on M15, as `_score` reads its type.
#[derive(Clone, Copy)]
enum Confirm {
    Choch,
    Bos,
    Ifvg,
    Fvg,
    Ext79,
}

/// `_m15_confirmation` on the last 60 M15 rows.
fn m15_confirmation(m15: Rows, side: Side) -> Option<Confirm> {
    let sub = m15.tail(60);
    if find_choch(sub, side, 30) {
        return Some(Confirm::Choch);
    }
    if find_bos(sub, side, 50) {
        return Some(Confirm::Bos);
    }
    let opposite = if side == Side::Buy { Side::Sell } else { Side::Buy };
    let current = sub.c[sub.len() - 1];
    if let Some((hi, lo, _)) = find_fvg(sub, opposite, 20) {
        if current >= lo && current <= hi {
            return Some(Confirm::Ifvg);
        }
    }
    if find_fvg(sub, side, 20).is_some() {
        return Some(Confirm::Fvg);
    }
    // `_is_at_79_extension`
    if sub.len() >= 20 {
        let recent = sub.tail(20);
        let (hi, lo) = (max_of(recent.h), min_of(recent.l));
        let rng = hi - lo;
        if rng != 0.0 {
            let ext = if side == Side::Sell { lo + rng * 0.79 } else { hi - rng * 0.79 };
            if (recent.c[recent.len() - 1] - ext).abs() / rng < 0.05 {
                return Some(Confirm::Ext79);
            }
        }
    }
    None
}

/// `_find_continuation_zone` on the last 60 M15 rows: (entry, `zone_scores` points).
fn continuation_zone(m15: Rows, side: Side) -> (f64, f64) {
    let sub = m15.tail(60);
    let close = sub.c[sub.len() - 1];
    if let Some((hi, lo, mid)) = find_fvg(sub, side, 40) {
        if (side == Side::Buy && close > lo) || (side == Side::Sell && close < hi) {
            return (mid, 18.0);
        }
    }
    if let Some((hi, lo, mid)) = find_order_block(sub, side, 40) {
        if close >= lo && close <= hi {
            return (mid, 15.0);
        }
    }
    // `_find_equilibrium`
    if sub.len() >= 20 {
        let recent = sub.tail(20);
        let (hi, lo) = (max_of(recent.h), min_of(recent.l));
        let rng = hi - lo;
        if rng != 0.0 {
            let eq = (hi + lo) / 2.0;
            if (recent.c[recent.len() - 1] - eq).abs() <= rng * 0.05 {
                return (eq, 12.0);
            }
        }
    }
    (close, 5.0) // market entry
}

/// `_m5_micro_confirmation` on the last 40 M5 rows.
fn m5_confirmation(m5: Rows, side: Side) -> bool {
    let sub = m5.tail(40);
    if find_choch(sub, side, 20) || find_bos(sub, side, 20) {
        return true;
    }
    let c = sub.c[sub.len() - 1];
    find_fvg(sub, side, 15).is_some_and(|(hi, lo, _)| lo <= c && c <= hi)
}

/// `_detect_h4_sweep`: (side, invalidation, relaxed), or None.
fn h4_sweep(h4: Rows, lookback: usize) -> Option<(Side, f64, bool)> {
    let window = lookback.min(h4.len() - 2);
    let sub = h4.tail(window + 1);
    let (sh, sl) = swing_indices(sub.h, sub.l, 3);
    let n = h4.len() - 1;
    let (lo_, lh, ll, lc) = (h4.o[n], h4.h[n], h4.l[n], h4.c[n]);
    let body = (lc - lo_).abs();
    for &i in sh.iter().rev() {
        let level = sub.h[i];
        if lh > level && lc < level && body > 0.0 && (lh - pyfloat::max(lo_, lc)) / body >= 0.3 {
            return Some((Side::Sell, lh, false));
        }
    }
    for &i in sl.iter().rev() {
        let level = sub.l[i];
        if ll < level && lc > level && body > 0.0 && (pyfloat::min(lo_, lc) - ll) / body >= 0.3 {
            return Some((Side::Buy, ll, false));
        }
    }
    if sh[sh.len().saturating_sub(3)..].iter().rev().any(|&i| lh > sub.h[i] && lc < sub.h[i]) {
        return Some((Side::Sell, lh, true));
    }
    if sl[sl.len().saturating_sub(3)..].iter().rev().any(|&i| ll < sub.l[i] && lc > sub.l[i]) {
        return Some((Side::Buy, ll, true));
    }
    None
}

/// `_detect_smt_divergence` with lookback 10: the primary makes a new extreme its pair does not.
fn smt_divergence(p: Rows, s: Option<Rows>, side: Side) -> bool {
    let Some(s) = s else { return false };
    if s.len() < 12 {
        return false;
    }
    let (n, m) = (p.len(), s.len());
    match side {
        Side::Sell => {
            let (hi_p, hi_s) = (max_of(&p.h[n - 10..]), max_of(&s.h[m - 10..]));
            let prev_p = if n >= 20 { max_of(&p.h[n - 20..n - 10]) } else { hi_p * 0.999 };
            let prev_s = if m >= 20 { max_of(&s.h[m - 20..m - 10]) } else { hi_s * 1.001 };
            hi_p > prev_p && hi_s <= prev_s
        }
        Side::Buy => {
            let (lo_p, lo_s) = (min_of(&p.l[n - 10..]), min_of(&s.l[m - 10..]));
            let prev_p = if n >= 20 { min_of(&p.l[n - 20..n - 10]) } else { lo_p * 1.001 };
            let prev_s = if m >= 20 { min_of(&s.l[m - 20..m - 10]) } else { lo_s * 0.999 };
            lo_p < prev_p && lo_s >= prev_s
        }
    }
}

/// `_find_draw_on_liquidity`: the nearest 3-bar swing of the last 20 H4 rows beyond the minimum target
/// (equal highs / lows add the same levels again, which changes neither the nearest nor `found`).
fn draw_on_liquidity(h4: Rows, side: Side, min_tp: f64, lookback: usize) -> Option<f64> {
    let sub = h4.tail(lookback);
    let (sh, sl) = swing_indices(sub.h, sub.l, 3);
    match side {
        Side::Buy => sh.iter().map(|&i| sub.h[i]).filter(|&x| x > min_tp).reduce(pyfloat::min),
        Side::Sell => sl.iter().map(|&i| sub.l[i]).filter(|&x| x < min_tp).reduce(pyfloat::max),
    }
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's: one value for all symbols. session_start_hour is `_LONDON_START`,
/// session_end_hour `_NY_END`.
pub struct Tjr {
    symbol: String,
    daily: Daily,
    min_confidence: f64,
    max_signals_per_day: u32,
    h4_sweep_lookback: usize,
    dol_lookback: usize,
    sl_buf_atr: f64,
    london_start: i64,
    ny_end: i64,
    min_rr: f64,
}

impl Tjr {
    pub fn new(symbol: &str) -> Tjr {
        Tjr {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE_ENTRY,
            max_signals_per_day: MAX_SIGNALS_PER_DAY,
            h4_sweep_lookback: 10,
            dol_lookback: 20,
            sl_buf_atr: 0.15,
            london_start: 10,
            ny_end: 23,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for Tjr {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn others(&self) -> Option<(Tf, Vec<String>)> {
        smt_pair(&self.symbol).map(|p| (Tf::H4, vec![p.to_string()]))
    }

    /// The entry is an FVG's or order block's middle, a np.float64: the stop and target built on it are too.
    fn numpy_levels(&self) -> (bool, bool) {
        (true, true)
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "max_signals_per_day" => self.max_signals_per_day = whole(key, v)? as u32,
            "h4_sweep_lookback" => self.h4_sweep_lookback = whole(key, v)?,
            "dol_lookback" => self.dol_lookback = whole(key, v)?,
            "sl_buf_atr" => self.sl_buf_atr = v,
            "session_start_hour" => self.london_start = whole(key, v)? as i64,
            "session_end_hour" => self.ny_end = whole(key, v)? as i64,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of TJR")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips) = cfg(&self.symbol);
        let (h4, m5) = (Rows::of(&v.frames[0]), Rows::of(&v.frames[1]));
        let j = v.j;
        let bars = &v.m15.bars;
        // `df`, the M15 prefix: the warm-up keeps it over 50 rows, missing_runtime_inputs H4 at 499.
        let s = (j + 1).saturating_sub(60);
        let m15 = Rows { o: &bars.open[s..=j], h: &bars.high[s..=j], l: &bars.low[s..=j], c: &bars.close[s..=j] };
        assert!(j + 1 >= 50 && h4.len() >= self.h4_sweep_lookback + 5 && m5.len() >= 20);

        // `_session_of` on the M15 bar's server hour
        let hour = bars.t[j].rem_euclid(86_400) / 3600;
        if !((14..15).contains(&hour) || (15..self.ny_end).contains(&hour) || (self.london_start..19).contains(&hour)) {
            return Signal::hold(0.0);
        }
        let Some((side, invalidation, relaxed)) = h4_sweep(h4, self.h4_sweep_lookback) else { return Signal::hold(0.0) };
        let smt = smt_divergence(h4, v.others.first().map(|o| Rows::of(&o.1)), side);
        let Some(confirm) = m15_confirmation(m15, side) else { return Signal::hold(15.0) };
        let (zone_entry, zone_points) = continuation_zone(m15, side);
        let m5_ok = m5_confirmation(m5, side);

        // `_atr(df)`: the M15 atr column, defined after the warm-up
        let atr = v.m15.atr[j];
        assert!(!atr.is_nan());
        let sl_buf = atr * self.sl_buf_atr;
        let mut sl = if side == Side::Buy { invalidation - sl_buf } else { invalidation + sl_buf };
        let mut sl_dist = (zone_entry - sl).abs();
        let min_sl = min_sl_pips * pip;
        if sl_dist < min_sl {
            sl_dist = min_sl;
            sl = if side == Side::Buy { zone_entry - sl_dist } else { zone_entry + sl_dist };
        }
        let min_tp = if side == Side::Buy { zone_entry + sl_dist * self.min_rr } else { zone_entry - sl_dist * self.min_rr };
        let dol = draw_on_liquidity(h4, side, min_tp, self.dol_lookback);
        let tp = dol.unwrap_or(min_tp);
        let entry = bars.close[j];
        let geometry = match side {
            Side::Buy => sl < entry && entry < tp,
            Side::Sell => tp < entry && entry < sl,
        };
        if !geometry {
            return Signal::hold(35.0);
        }
        let rr = (tp - entry).abs() / (entry - sl).abs();
        if rr < self.min_rr {
            return Signal::hold(35.0);
        }

        // `_score`
        let mut score = 0.0;
        score += if relaxed { 15.0 } else { 25.0 };
        score += match confirm {
            Confirm::Choch => 25.0,
            Confirm::Bos => 18.0,
            Confirm::Ifvg => 20.0,
            Confirm::Fvg => 15.0,
            Confirm::Ext79 => 12.0,
        };
        score += zone_points;
        score += if m5_ok { 10.0 } else { 3.0 };
        score += if dol.is_some() { 8.0 } else { 0.0 };
        // under 2.0 only once the lab's tuning lowers min_rr
        score += if rr >= 3.0 {
            8.0
        } else if rr >= 2.5 {
            5.0
        } else if rr >= 2.0 {
            2.0
        } else {
            0.0
        };
        let mut confidence = pyfloat::round(pyfloat::min(score, 100.0), 1);
        if smt {
            confidence = pyfloat::round(pyfloat::min(confidence + 10.0, 100.0), 1);
        }
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }
        let day = clock::server_day(bars.t[j]);
        if self.daily.count(day) >= self.max_signals_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(bars.close[j]), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

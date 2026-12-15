//! LIQUIDITY_SWEEP_REVERSAL (M15 sweep of a key level with a rejection wick, M5 gap, H4 EMA200 context):
//! backend/strategies/implementations/liquidity_sweep_strategy.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::data::Frame;
use crate::pyfloat;

const MAX_DAILY: u32 = 4;
const MIN_CONFIDENCE: f64 = 62.0;
const MIN_RR: f64 = 3.0;

/// `SYMBOL_CONFIGS`, matched on the upper-cased symbol: (key, pip, min_sl_pips, spread).
const CONFIGS: &[(&str, f64, f64, f64)] = &[
    ("EURUSD", 0.0001, 8.0, 0.0001),
    ("GBPUSD", 0.0001, 10.0, 0.00012),
    ("USDJPY", 0.01, 8.0, 0.010),
    ("GBPJPY", 0.01, 18.0, 0.020),
    ("EURJPY", 0.01, 12.0, 0.015),
    ("XAUUSD", 0.1, 20.0, 0.30),
    ("XAGUSD", 0.01, 15.0, 0.03),
    ("USOIL.CASH", 0.01, 40.0, 0.03),
    ("UKOIL.CASH", 0.01, 40.0, 0.03),
    ("AUDUSD", 0.0001, 8.0, 0.00012),
    ("NZDUSD", 0.0001, 8.0, 0.00015),
    ("USDCAD", 0.0001, 10.0, 0.00012),
    ("USDCHF", 0.0001, 10.0, 0.00015),
];

struct Levels {
    /// Descending.
    highs: Vec<f64>,
    /// Ascending.
    lows: Vec<f64>,
}

/// `_get_key_levels`: previous day's range in the last 300 M15 bars, the last 20 H4 bars' range, equal and recent
/// 5-bar M15 swings of the last 60 bars; rounded to 5 decimals, duplicates out.
fn key_levels(m15: &Frame, j: usize, h4: &Window, atr: f64, eq_level_tol_atr: f64) -> Levels {
    let bars = &m15.bars;
    let tol = atr * eq_level_tol_atr;
    let (mut highs, mut lows) = (Vec::new(), Vec::new());

    let first = (j + 1).saturating_sub(300);
    let today = bars.t[j] - bars.t[j].rem_euclid(86_400);
    let yday: Vec<usize> = (first..=j).filter(|&i| bars.t[i] >= today - 86_400 && bars.t[i] < today).collect();
    if !yday.is_empty() {
        highs.push(yday.iter().map(|&i| bars.high[i]).fold(f64::NEG_INFINITY, f64::max));
        lows.push(yday.iter().map(|&i| bars.low[i]).fold(f64::INFINITY, f64::min));
    }
    if h4.len() >= 20 {
        let k = h4.len() - 20;
        highs.push(h4.high()[k..].iter().copied().fold(f64::NEG_INFINITY, f64::max));
        lows.push(h4.low()[k..].iter().copied().fold(f64::INFINITY, f64::min));
    }

    let s = (j + 1).saturating_sub(60);
    let (sh, sl) = (&bars.high[s..=j], &bars.low[s..=j]);
    let (mut swing_highs, mut swing_lows) = (Vec::new(), Vec::new());
    for i in 2..sh.len().saturating_sub(2) {
        let hi = sh[i - 2..i + 3].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let lo = sl[i - 2..i + 3].iter().copied().fold(f64::INFINITY, f64::min);
        if sh[i] >= hi * 0.9999 {
            swing_highs.push(sh[i]);
        }
        if sl[i] <= lo * 1.0001 {
            swing_lows.push(sl[i]);
        }
    }
    let equal = |swings: &[f64], out: &mut Vec<f64>| {
        for a in 0..swings.len().saturating_sub(1) {
            for b in a + 1..swings.len() {
                if (swings[a] - swings[b]).abs() <= tol {
                    out.push((swings[a] + swings[b]) / 2.0);
                }
            }
        }
    };
    equal(&swing_highs, &mut highs);
    equal(&swing_lows, &mut lows);
    highs.extend_from_slice(&swing_highs[swing_highs.len().saturating_sub(3)..]);
    lows.extend_from_slice(&swing_lows[swing_lows.len().saturating_sub(3)..]);

    let tidy = |v: Vec<f64>| {
        let mut v: Vec<f64> = v.into_iter().map(|x| pyfloat::round(x, 5)).collect();
        v.sort_by(|a, b| a.partial_cmp(b).unwrap());
        v.dedup();
        v
    };
    let mut highs = tidy(highs);
    highs.reverse();
    Levels { highs, lows: tidy(lows) }
}

/// A sweep: (side, level, wick extreme, wick share rounded to 2 decimals).
type Sweep = (Side, f64, f64, f64);

/// `_detect_sweep` on the last M15 bar, else the one before confirmed by the last close.
fn detect_sweep(o: &[f64], h: &[f64], l: &[f64], c: &[f64], levels: &Levels) -> Option<Sweep> {
    let n = c.len();
    let (c_hi, c_lo, c_cl, c_op) = (h[n - 1], l[n - 1], c[n - 1], o[n - 1]);
    let c_rng = c_hi - c_lo;
    if c_rng <= 0.0 {
        return None;
    }
    let upper_wick = c_hi - pyfloat::max(c_cl, c_op);
    let lower_wick = pyfloat::min(c_cl, c_op) - c_lo;
    let mut best: Option<(Sweep, f64)> = None; // with its size
    let offer = |s: Sweep, size: f64, best: &mut Option<(Sweep, f64)>| {
        if best.map_or(true, |(_, b)| size > b) {
            *best = Some((s, size));
        }
    };
    for &lv in &levels.highs {
        if c_hi > lv && c_cl < lv {
            let wick = upper_wick / c_rng;
            if wick >= 0.40 {
                offer((Side::Sell, lv, c_hi, pyfloat::round(wick, 2)), c_hi - lv, &mut best);
            }
        }
    }
    for &lv in &levels.lows {
        if c_lo < lv && c_cl > lv {
            let wick = lower_wick / c_rng;
            if wick >= 0.40 {
                offer((Side::Buy, lv, c_lo, pyfloat::round(wick, 2)), lv - c_lo, &mut best);
            }
        }
    }
    if let Some((s, _)) = best {
        return Some(s);
    }
    if n < 2 {
        return None;
    }
    let (p_hi, p_lo, p_cl, p_op) = (h[n - 2], l[n - 2], c[n - 2], o[n - 2]);
    let p_rng = p_hi - p_lo;
    if p_rng <= 0.0 {
        return None;
    }
    let p_upper = p_hi - pyfloat::max(p_cl, p_op);
    let p_lower = pyfloat::min(p_cl, p_op) - p_lo;
    if let Some(&lv) = levels.highs.iter().find(|&&lv| p_hi > lv && p_cl < lv && p_upper / p_rng >= 0.40 && c_cl < lv) {
        return Some((Side::Sell, lv, p_hi, pyfloat::round(p_upper / p_rng, 2)));
    }
    levels
        .lows
        .iter()
        .find(|&&lv| p_lo < lv && p_cl > lv && p_lower / p_rng >= 0.40 && c_cl > lv)
        .map(|&lv| (Side::Buy, lv, p_lo, pyfloat::round(p_lower / p_rng, 2)))
}

/// `_find_fvg_m5`: a 3-bar gap among the last 8 M5 bars.
fn m5_gap(m5: &Window, side: Side, lookback: usize) -> bool {
    let (h, l) = (m5.high(), m5.low());
    if h.len() < 4 {
        return false;
    }
    let end = h.len() - 1;
    (2.max(end.saturating_sub(lookback)) + 1..=end).rev().any(|i| match side {
        Side::Buy => h[i - 2] < l[i],
        Side::Sell => l[i - 2] > h[i],
    })
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct LiquiditySweep {
    cfg: (f64, f64, f64),
    /// `_daily_signals` keyed on `date.today()` only: one count per UTC day across symbols.
    daily: Daily,
    min_confidence: f64,
    max_daily: u32,
    session_start: i64,
    session_end: i64,
    sl_buf_atr: f64,
    eq_level_tol_atr: f64,
    fvg_lookback_m5: usize,
    min_rr: f64,
}

impl LiquiditySweep {
    pub fn new(symbol: &str) -> LiquiditySweep {
        let up = symbol.to_uppercase().replace(' ', "");
        let cfg = CONFIGS.iter().find(|c| c.0 == up).map_or((0.0001, 10.0, 0.00015), |c| (c.1, c.2, c.3));
        LiquiditySweep {
            cfg,
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            max_daily: MAX_DAILY,
            session_start: 9,
            session_end: 22,
            sl_buf_atr: 0.15,
            eq_level_tol_atr: 0.5,
            fvg_lookback_m5: 8,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for LiquiditySweep {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "max_daily" => self.max_daily = whole(key, v)? as u32,
            "session_start_hour" => self.session_start = whole(key, v)? as i64,
            "session_end_hour" => self.session_end = whole(key, v)? as i64,
            "sl_buf_atr" => self.sl_buf_atr = v,
            "eq_level_tol_atr" => self.eq_level_tol_atr = v,
            "fvg_lookback_m5" => self.fvg_lookback_m5 = whole(key, v)?,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of LIQUIDITY_SWEEP_REVERSAL")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let (pip, min_sl_pips, spread) = self.cfg;
        let j = v.j;
        let bars = &v.m15.bars;
        assert!(j + 1 >= 30, "the warm-up keeps 30 M15 bars");
        let hour = bars.t[j].rem_euclid(86_400) / 3600;
        if !(self.session_start..self.session_end).contains(&hour) || self.daily.count_in(v, "liquidity_sweep") >= self.max_daily {
            return Signal::hold(0.0);
        }
        let atr = v.m15.atr[j]; // `_atr` reads the M15 atr column
        assert!(!atr.is_nan(), "the warm-up keeps the M15 atr defined");
        let levels = key_levels(v.m15, j, h4, atr, self.eq_level_tol_atr);
        if levels.highs.is_empty() && levels.lows.is_empty() {
            return Signal::hold(0.0);
        }
        let Some((side, level, extreme, wick_pct)) =
            detect_sweep(&bars.open[..=j], &bars.high[..=j], &bars.low[..=j], &bars.close[..=j], &levels)
        else {
            return Signal::hold(12.0);
        };
        let fvg_bonus = if m5_gap(m5, side, self.fvg_lookback_m5) { 15.0 } else { -5.0 };

        // H4 context: the frame's ema_200 column (live's window), 205+ bars here.
        assert!(h4.len() >= 205, "missing_runtime_inputs keeps the H4 window at 499 bars");
        let (close4, ema4) = (h4.close(), h4.ema(&h4.frame.ema200, 200));
        assert!(!ema4.last().unwrap().is_nan(), "the windowed ema_200 is defined on live's window");
        let n4 = close4.len();
        let slope = (n4 - 10..n4).filter(|&i| close4[i] > ema4[i]).count() as f64 / 10.0;
        let bias = match close4[n4 - 1].partial_cmp(&ema4[n4 - 1]).unwrap() {
            std::cmp::Ordering::Greater => 1,
            std::cmp::Ordering::Less => -1,
            std::cmp::Ordering::Equal => 0,
        };
        let (hh, hl) = (&h4.high()[n4 - 20..], &h4.low()[n4 - 20..]);
        let up_bars = (1..20).filter(|&i| hh[i] > hh[i - 1] && hl[i] > hl[i - 1]).count() as f64;
        let down_bars = (1..20).filter(|&i| hh[i] < hh[i - 1] && hl[i] < hl[i - 1]).count() as f64;
        let trending = pyfloat::max(up_bars / 19.0, down_bars / 19.0) > 0.65;

        let against = (side == Side::Sell && bias == 1) || (side == Side::Buy && bias == -1);
        let counter = against && slope >= 0.60;
        let penalty = if counter { 15.0 } else { 0.0 };
        let entry = bars.close[j];
        if trending && counter {
            let (numer, denom) = match side {
                Side::Buy => (entry - extreme, level - extreme),
                Side::Sell => (extreme - entry, extreme - level),
            };
            let pullback = if denom <= 0.0 { 1.0 } else { numer / denom };
            if pullback < 0.50 {
                return Signal::hold(10.0);
            }
        }
        let h4_bonus = match (against, bias) {
            (_, 0) => 0.0,
            (false, _) => 8.0,
            (true, _) if slope < 0.60 => -2.0,
            (true, _) => -5.0,
        };

        let sl_buf = pyfloat::max(atr * self.sl_buf_atr, spread * 3.0);
        let min_rr = self.min_rr;
        let mut sl = match side {
            Side::Buy => extreme - sl_buf,
            Side::Sell => extreme + sl_buf,
        };
        let mut sl_dist = (entry - sl).abs();
        let min_sl = min_sl_pips * pip;
        if sl_dist < min_sl {
            sl_dist = min_sl;
            sl = match side {
                Side::Buy => entry - sl_dist,
                Side::Sell => entry + sl_dist,
            };
        }
        let tp = match side {
            Side::Buy => {
                let min_tp = entry + sl_dist * min_rr;
                let floor = pyfloat::max(entry * 1.001, min_tp);
                let opp = levels.highs.iter().copied().filter(|&lv| lv > floor).fold(None, |m: Option<f64>, lv| {
                    Some(m.map_or(lv, |m| pyfloat::min(m, lv)))
                });
                opp.filter(|&d| d > min_tp).unwrap_or(min_tp)
            }
            Side::Sell => {
                let min_tp = entry - sl_dist * min_rr;
                let ceiling = pyfloat::min(entry * 0.999, min_tp);
                let opp = levels.lows.iter().copied().filter(|&lv| lv < ceiling).fold(None, |m: Option<f64>, lv| {
                    Some(m.map_or(lv, |m| pyfloat::max(m, lv)))
                });
                opp.filter(|&d| d < min_tp).unwrap_or(min_tp)
            }
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { min_rr };

        let wick_bonus = pyfloat::min(wick_pct * 20.0, 12.0);
        let rr_bonus = pyfloat::min((rr - min_rr) * 4.0, 10.0);
        let confidence = 48.0 + fvg_bonus + h4_bonus + wick_bonus + rr_bonus - penalty;
        let confidence = pyfloat::round(pyfloat::min(confidence, 94.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }
        self.daily.increment_in(v, "liquidity_sweep");
        Signal {
            entry: Some(entry),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

//! EMA_PULLBACK (pullback to the H4 EMA20/EMA50 band in an H4 EMA stack with ADX, M5 reversal candle):
//! backend/strategies/implementations/ema_pullback_strategy.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::pyfloat;

const MAX_DAILY_SIGNALS: u32 = 3;
const MIN_CONFIDENCE: f64 = 62.0;
const MIN_RR: f64 = 2.5;

/// `SYMBOL_CONFIGS`, in its order (the prefix lookup depends on it): (key, pip, min_sl_pips, adx_thresh).
const CONFIGS: &[(&str, f64, f64, f64)] = &[
    ("EURUSD", 0.0001, 12.0, 22.0),
    ("GBPUSD", 0.0001, 12.0, 22.0),
    ("USDJPY", 0.01, 12.0, 22.0),
    ("GBPJPY", 0.01, 20.0, 20.0),
    ("EURJPY", 0.01, 15.0, 20.0),
    ("XAUUSD", 0.1, 40.0, 20.0),
    ("XAGUSD", 0.01, 25.0, 20.0),
    ("US30.CASH", 1.0, 50.0, 20.0),
    ("US30", 1.0, 50.0, 20.0),
    ("AUDUSD", 0.0001, 12.0, 22.0),
    ("US100.CASH", 1.0, 30.0, 18.0),
    ("US100", 1.0, 30.0, 18.0),
    ("US500.CASH", 1.0, 20.0, 18.0),
    ("US500", 1.0, 20.0, 18.0),
    ("NZDUSD", 0.0001, 10.0, 22.0),
    ("BTCUSD", 1.0, 200.0, 20.0),
];

/// `_cfg`: exact key, else the first key whose 4 first letters start the symbol, else the default.
fn cfg(sym: &str) -> (f64, f64, f64) {
    let found = CONFIGS.iter().find(|c| c.0 == sym).or_else(|| CONFIGS.iter().find(|c| sym.starts_with(&c.0[..4])));
    found.map_or((0.0001, 12.0, 22.0), |c| (c.1, c.2, c.3))
}

/// `_reversal_candle_m5` on the last two M5 bars handed over (VWAP_REVERSAL's `_rejection_candle` is the same with
/// other ratios). Their short-window guards (5 and 4 bars) never trigger: the window is live's 299 bars.
pub(super) fn m5_reversal(m5: &Window, side: Side, engulf: f64, wick: f64, opposite_wick: f64, body_share: f64) -> bool {
    let (o, h, l, c) = (m5.open(), m5.high(), m5.low(), m5.close());
    let n = c.len();
    assert!(n >= 5, "missing_runtime_inputs keeps the M5 window at 299 bars");
    let (o1, h1, l1, cl1) = (o[n - 1], h[n - 1], l[n - 1], c[n - 1]);
    let (o2, cl2) = (o[n - 2], c[n - 2]);
    let body1 = (cl1 - o1).abs();
    let range1 = h1 - l1;
    let body_pct1 = if range1 > 0.0 { body1 / range1 } else { 0.0 };
    let upper_wick1 = h1 - pyfloat::max(o1, cl1);
    let lower_wick1 = pyfloat::min(o1, cl1) - l1;
    let body2 = (cl2 - o2).abs();
    match side {
        Side::Buy => {
            (cl1 > o1 && cl1 > cl2 && o1 < o2 && body1 > body2 * engulf)
                || (cl1 > o1 && lower_wick1 >= body1 * wick && upper_wick1 <= body1 * opposite_wick)
                || (cl1 > o1 && body_pct1 > body_share && (cl1 - l1) > range1 * 0.7)
        }
        Side::Sell => {
            (cl1 < o1 && cl1 < cl2 && o1 > o2 && body1 > body2 * engulf)
                || (cl1 < o1 && upper_wick1 >= body1 * wick && lower_wick1 <= body1 * opposite_wick)
                || (cl1 < o1 && body_pct1 > body_share && (h1 - cl1) > range1 * 0.7)
        }
    }
}

/// `_swing_target_h4`: the nearest H4 high beyond the minimum target (BUY), or low (SELL), among the 59 bars before
/// the last.
fn swing_target(h4: &Window, side: Side, entry: f64, min_tp: f64) -> Option<f64> {
    let n = h4.len();
    if n < 20 {
        return None;
    }
    let rows = n.saturating_sub(60)..n - 1;
    match side {
        Side::Buy => {
            h4.high()[rows].iter().copied().filter(|&v| v > pyfloat::max(entry, min_tp)).reduce(pyfloat::min)
        }
        Side::Sell => {
            h4.low()[rows].iter().copied().filter(|&v| v < pyfloat::min(entry, min_tp)).reduce(pyfloat::max)
        }
    }
}

/// Its cap is keyed on date.today() and the symbol; a simulation runs one symbol.
/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct EmaPullback {
    symbol: String,
    daily: Daily,
    min_confidence: f64,
    max_daily_signals: u32,
    session_start: u32,
    session_end: u32,
    sl_atr_mult: f64,
    zone_tol_frac: f64,
    zone_floor_pct: f64,
    min_rr: f64,
}

impl EmaPullback {
    pub fn new(symbol: &str) -> EmaPullback {
        EmaPullback {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            max_daily_signals: MAX_DAILY_SIGNALS,
            session_start: 8,
            session_end: 21,
            sl_atr_mult: 1.5,
            zone_tol_frac: 0.3,
            zone_floor_pct: 0.0008,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for EmaPullback {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "max_daily_signals" => self.max_daily_signals = whole(key, v)? as u32,
            "session_start_hour" => self.session_start = whole(key, v)? as u32,
            "session_end_hour" => self.session_end = whole(key, v)? as u32,
            "sl_atr_mult" => self.sl_atr_mult = v,
            "zone_tol_frac" => self.zone_tol_frac = v,
            "zone_floor_pct" => self.zone_floor_pct = v,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of EMA_PULLBACK_TREND")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips, adx_thresh) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 30 {
            return Signal::hold(0.0);
        }
        if !(self.session_start..self.session_end).contains(&clock::hour(v.m15.bars.t[j])) {
            return Signal::hold(0.0);
        }
        if self.daily.count(v.today) >= self.max_daily_signals {
            return Signal::hold(0.0);
        }

        // `_h4_ema_trend` on the ema_20/50/200 and adx columns, or on the window without them (the window is 499 bars >= 210).
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let f = h4.frame;
        let (ema20, ema50, ema200) = (h4.ema_last(&f.ema20, 20), h4.ema_last(&f.ema50, 50), h4.ema_last(&f.ema200, 200));
        let price = *h4.close().last().unwrap();
        let adx = h4.adx_last();
        assert!(!adx.is_nan(), "the adx column is set from the first bar");
        let side = if price > ema20 && ema20 > ema50 && ema50 > ema200 {
            Side::Buy
        } else if price < ema20 && ema20 < ema50 && ema50 < ema200 {
            Side::Sell
        } else {
            return Signal::hold(10.0);
        };
        if adx < adx_thresh {
            return Signal::hold(15.0);
        }

        // `_in_pullback_zone` on the M15 bar.
        let b = &v.m15.bars;
        let (lo, hi, close) = (b.low[j], b.high[j], b.close[j]);
        let zone_high = pyfloat::max(ema20, ema50);
        let zone_low = pyfloat::min(ema20, ema50);
        let tolerance = pyfloat::max((ema20 - ema50).abs() * self.zone_tol_frac, ema20.abs() * self.zone_floor_pct);
        let in_zone = match side {
            Side::Buy => lo <= zone_high + tolerance && lo >= zone_low - tolerance && close >= zone_low - tolerance,
            Side::Sell => hi >= zone_low - tolerance && hi <= zone_high + tolerance && close <= zone_high + tolerance,
        };
        if !in_zone {
            return Signal::hold(25.0);
        }
        // The M5 window is always there (missing_runtime_inputs), so no candle means no trade.
        if !m5_reversal(m5, side, 0.9, 2.0, 0.8, 0.5) {
            return Signal::hold(35.0);
        }
        let m5_bonus = 15.0;

        let entry = close;
        let atr_h4 = if h4.len() > 15 { h4.last(&f.atr) } else { v.m15.atr[j] };
        let sl_buf = atr_h4 * self.sl_atr_mult;
        let mut sl = match side {
            Side::Buy => ema50 - sl_buf,
            Side::Sell => ema50 + sl_buf,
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

        let min_rr = self.min_rr;
        let min_tp = match side {
            Side::Buy => entry + sl_dist * min_rr,
            Side::Sell => entry - sl_dist * min_rr,
        };
        let tp = match (side, swing_target(h4, side, entry, min_tp)) {
            (Side::Buy, Some(s)) if s > min_tp => s,
            (Side::Sell, Some(s)) if s < min_tp => s,
            _ => min_tp,
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { min_rr };

        let adx_bonus = pyfloat::min((adx - adx_thresh) * 1.5, 12.0);
        let rr_bonus = pyfloat::min((rr - min_rr) * 4.0, 10.0);
        let confidence = pyfloat::round(pyfloat::min(50.0 + m5_bonus + adx_bonus + rr_bonus, 93.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        self.daily.increment(v.today);
        Signal {
            entry: Some(entry),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

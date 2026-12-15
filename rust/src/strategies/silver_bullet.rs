//! SILVER_BULLET (M5 liquidity sweep, structure shift and fair value gap in three one-hour windows):
//! backend/strategies/implementations/silver_bullet_strategy.py, line for line.

use super::{whole, killzone_ob::next_h4_dol, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::indicators::{com_from_span, ewm_last};
use crate::pyfloat;
use chrono::NaiveDate;

/// Across all symbols in the module; a simulation runs one symbol.
const MAX_DAILY_TOTAL: u32 = 4;
const MIN_CONFIDENCE: f64 = 60.0;
const SWEEP_LOOKBACK: usize = 20;
const FVG_LOOKBACK: usize = 6;
const MIN_RR: f64 = 2.5;

/// `SYMBOL_CONFIGS`, in its order (the prefix lookup depends on it): (key, pip, min_sl_pips, spread).
const CONFIGS: &[(&str, f64, f64, f64)] = &[
    ("EURUSD", 0.0001, 8.0, 0.0001),
    ("GBPUSD", 0.0001, 10.0, 0.00012),
    ("USDJPY", 0.01, 8.0, 0.01),
    ("GBPJPY", 0.01, 18.0, 0.02),
    ("EURJPY", 0.01, 12.0, 0.015),
    ("XAUUSD", 0.1, 25.0, 0.3),
    ("XAGUSD", 0.01, 20.0, 0.03),
    ("US100.CASH", 1.0, 30.0, 1.0),
    ("US100", 1.0, 30.0, 1.0),
    ("AUDUSD", 0.0001, 8.0, 0.00012),
    ("NZDUSD", 0.0001, 8.0, 0.00015),
];

/// `_cfg`: exact key, else the first key whose 5 first letters start the symbol, else the default.
fn cfg(sym: &str) -> (f64, f64, f64) {
    let found = CONFIGS.iter().find(|c| c.0 == sym).or_else(|| CONFIGS.iter().find(|c| sym.starts_with(&c.0[..5])));
    found.map_or((0.0001, 10.0, 0.00015), |c| (c.1, c.2, c.3))
}

/// `_h4_bias`'s `_THRESHOLDS`.
fn bias_threshold(sym: &str) -> f64 {
    match sym {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" => 0.0008,
        "USDJPY" => 0.0010,
        "GBPJPY" | "XAGUSD" => 0.0015,
        "EURJPY" | "XAUUSD" => 0.0012,
        "US100" | "US100.CASH" => 0.0020,
        _ => 0.0010,
    }
}

/// `_h4_bias`: EMA200 of the H4 bars handed over, with the symbol's band.
fn h4_bias(close: &[f64], sym: &str) -> i8 {
    if close.len() < 205 {
        return 0;
    }
    let t = bias_threshold(sym);
    let ema200 = ewm_last(close, com_from_span(200.0));
    let price = *close.last().unwrap();
    if price > ema200 * (1.0 + t) {
        1
    } else if price < ema200 * (1.0 - t) {
        -1
    } else {
        0
    }
}

/// `_detect_liquidity_sweep`: the last bar wicks past the latest 5-bar swing of the 21 bars before it and closes back
/// inside. (side, the wick's extreme).
fn liquidity_sweep(m5: &Window, lookback: usize) -> Option<(Side, f64)> {
    let (h, l, c) = (m5.high(), m5.low(), m5.close());
    let n = c.len();
    if n < lookback + 3 {
        return None;
    }
    let sub = n - lookback - 2..n - 1;
    let (sh, sl) = (&h[sub.clone()], &l[sub]);
    let (mut last_high, mut last_low) = (None, None);
    for i in 2..sh.len() - 2 {
        if sh[i] == sh[i - 2..i + 3].iter().copied().fold(f64::NEG_INFINITY, f64::max) {
            last_high = Some(sh[i]);
        }
        if sl[i] == sl[i - 2..i + 3].iter().copied().fold(f64::INFINITY, f64::min) {
            last_low = Some(sl[i]);
        }
    }
    let (c_hi, c_lo, c_cl) = (h[n - 1], l[n - 1], c[n - 1]);
    if let Some(level) = last_high {
        if c_hi > level && c_cl < level {
            return Some((Side::Sell, c_hi));
        }
    }
    if let Some(level) = last_low {
        if c_lo < level && c_cl > level {
            return Some((Side::Buy, c_lo));
        }
    }
    None
}

/// `_detect_mss`: a higher low closing up (BUY), or a lower high closing down (SELL), on the last M5 bar.
fn structure_shift(m5: &Window, side: Side) -> bool {
    let (o, h, l, c) = (m5.open(), m5.high(), m5.low(), m5.close());
    let n = c.len();
    match side {
        Side::Buy => l[n - 1] > l[n - 2] && c[n - 1] > o[n - 1],
        Side::Sell => h[n - 1] < h[n - 2] && c[n - 1] < o[n - 1],
    }
}

/// `_find_fvg`: the most recent 3-bar gap in the last 6 M5 bars: (high, low).
fn fair_value_gap(m5: &Window, side: Side, lookback: usize) -> Option<(f64, f64)> {
    let (h, l) = (m5.high(), m5.low());
    let end = h.len() - 1;
    let start = 2.max(end.saturating_sub(lookback));
    for i in (start + 1..=end).rev() {
        match side {
            Side::Buy if h[i - 2] < l[i] => return Some((l[i], h[i - 2])),
            Side::Sell if l[i - 2] > h[i] => return Some((l[i - 2], h[i])),
            _ => {}
        }
    }
    None
}

/// `_daily_signals` keyed day_symbol_window: one day's count per window (London, NY AM, NY PM).
#[derive(Default)]
struct WindowCaps(Option<(NaiveDate, [u32; 3])>);

impl WindowCaps {
    fn counts(&self, day: NaiveDate) -> [u32; 3] {
        match self.0 {
            Some((d, c)) if d == day => c,
            _ => [0; 3],
        }
    }
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct SilverBullet {
    symbol: String,
    caps: WindowCaps,
    /// `_total_today()`: the sum of the window counts, every symbol's in live.
    total: Daily,
    min_confidence: f64,
    sweep_lookback: usize,
    fvg_lookback: usize,
    max_daily_total: u32,
    fvg_retest_tol: f64,
    fvg_max_dist: f64,
    sl_buf_atr: f64,
    min_rr: f64,
}

impl SilverBullet {
    pub fn new(symbol: &str) -> SilverBullet {
        SilverBullet {
            symbol: symbol.to_string(),
            caps: WindowCaps::default(),
            total: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            sweep_lookback: SWEEP_LOOKBACK,
            fvg_lookback: FVG_LOOKBACK,
            max_daily_total: MAX_DAILY_TOTAL,
            fvg_retest_tol: 0.2,
            fvg_max_dist: 2.0,
            sl_buf_atr: 0.2,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for SilverBullet {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.caps = WindowCaps::default();
        self.total.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "sweep_lookback" => self.sweep_lookback = whole(key, v)?,
            "fvg_lookback" => self.fvg_lookback = whole(key, v)?,
            "max_daily_total" => self.max_daily_total = whole(key, v)? as u32,
            "fvg_retest_tol" => self.fvg_retest_tol = v,
            "fvg_max_dist" => self.fvg_max_dist = v,
            "sl_buf_atr" => self.sl_buf_atr = v,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of ICT_SILVER_BULLET")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let sym = self.symbol.to_uppercase().replace(' ', "");
        let (pip, min_sl_pips, spread) = cfg(&sym);
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        assert!(m5.len() >= 40, "missing_runtime_inputs keeps the M5 window at 299 bars, its working frame");

        // The window is read on the last M5 bar's hour (the M15 bar's, 10 minutes later).
        let t = m5.frame.bars.t[m5.end - 1];
        let (window, window_bonus) = match t.rem_euclid(86_400) / 3600 {
            10 => (0, 8.0),
            17 => (1, 12.0),
            21 => (2, 8.0),
            _ => return Signal::hold(0.0),
        };
        let counts = self.caps.counts(v.today);
        if self.total.count_in(v, "silver_bullet") >= self.max_daily_total || counts[window] > 0 {
            return Signal::hold(0.0);
        }

        let bias = h4_bias(h4.close(), &sym);
        let Some((side, sweep_extreme)) = liquidity_sweep(m5, self.sweep_lookback) else { return Signal::hold(15.0) };
        let h4_penalty = match (bias, side) {
            (0, _) => -8.0,
            (-1, Side::Buy) | (1, Side::Sell) => -12.0,
            _ => 0.0,
        };
        if !structure_shift(m5, side) {
            return Signal::hold(22.0);
        }
        let Some((fvg_high, fvg_low)) = fair_value_gap(m5, side, self.fvg_lookback) else { return Signal::hold(30.0) };

        let entry = *m5.close().last().unwrap();
        let fvg_range = fvg_high - fvg_low;
        let fvg_tol = fvg_range * self.fvg_retest_tol;
        let fvg_bonus = if (fvg_low - fvg_tol) <= entry && entry <= (fvg_high + fvg_tol) {
            15.0
        } else {
            let dist = pyfloat::min((entry - fvg_low).abs(), (entry - fvg_high).abs());
            if dist > fvg_range * self.fvg_max_dist {
                return Signal::hold(35.0);
            }
            5.0
        };

        let sl_buf = pyfloat::max(m5.last(&m5.frame.atr) * self.sl_buf_atr, spread * 2.0);
        let min_rr = self.min_rr; // the M5 frame's atr column
        let mut sl = match side {
            Side::Buy => sweep_extreme - sl_buf,
            Side::Sell => sweep_extreme + sl_buf,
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
        let min_tp = match side {
            Side::Buy => entry + sl_dist * min_rr,
            Side::Sell => entry - sl_dist * min_rr,
        };
        let tp = match (side, next_h4_dol(h4, side, entry, min_tp)) {
            (Side::Buy, Some(d)) if d > min_tp => d,
            (Side::Sell, Some(d)) if d < min_tp => d,
            _ => min_tp,
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { min_rr };

        let rr_bonus = pyfloat::min((rr - min_rr) * 5.0, 12.0);
        let confidence =
            pyfloat::round(pyfloat::min(50.0 + window_bonus + fvg_bonus + rr_bonus + h4_penalty, 94.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        let mut counts = counts;
        counts[window] += 1;
        self.caps.0 = Some((v.today, counts));
        self.total.increment_in(v, "silver_bullet");
        Signal {
            entry: Some(*m5.close().last().unwrap()),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

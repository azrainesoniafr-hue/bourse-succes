//! KILLZONE_OB (retest of a fresh M15 order block in the London or New York killzone, H4 EMA200 bias, M5
//! displacement): backend/strategies/implementations/killzone_ob_strategy.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::{com_from_span, ewm_last};
use crate::pyfloat;

const MAX_DAILY_PER_SYMBOL: u32 = 2;
const OB_LOOKBACK: usize = 50;
const MIN_CONFIDENCE: f64 = 62.0;
const MIN_RR: f64 = 2.5;

/// `SYMBOL_CONFIGS` / `_DEFAULT_CFG`: (pip, min_sl_pips, spread); min_rr is 2.5 everywhere.
fn cfg(sym: &str) -> (f64, f64, f64) {
    match sym {
        "EURUSD" => (0.0001, 10.0, 0.0001),
        "GBPUSD" => (0.0001, 12.0, 0.00012),
        "USDJPY" => (0.01, 10.0, 0.01),
        "GBPJPY" => (0.01, 20.0, 0.02),
        "EURJPY" => (0.01, 15.0, 0.015),
        "XAUUSD" => (0.1, 30.0, 0.3),
        "XAGUSD" => (0.01, 20.0, 0.03),
        "AUDUSD" => (0.0001, 10.0, 0.00012),
        _ => (0.0001, 10.0, 0.00015),
    }
}

/// `_h4_ema200_bias`: EMA200 of the H4 bars handed over, 0.1 % bands.
fn h4_bias(close: &[f64]) -> i8 {
    if close.len() < 205 {
        return 0;
    }
    let ema200 = ewm_last(close, com_from_span(200.0));
    let price = *close.last().unwrap();
    if price > ema200 * 1.001 {
        1
    } else if price < ema200 * 0.999 {
        -1
    } else {
        0
    }
}

/// `_find_order_block`: the last opposite candle before an impulse among the 50 bars before j whose extreme price
/// has not come back to: (high, low).
fn order_block(v: &View, side: Side, lookback: usize) -> Option<(f64, f64)> {
    let b = &v.m15.bars;
    let end = v.j;
    let start = 2.max(end.saturating_sub(lookback));
    let mut best = None;
    for i in start..end.saturating_sub(1) {
        let (o, c, h, l, c_next) = (b.open[i], b.close[i], b.high[i], b.low[i], b.close[i + 1]);
        match side {
            Side::Buy => {
                if c < o && c_next > o {
                    let future_low = b.low[i + 1..=end].iter().copied().fold(f64::INFINITY, f64::min);
                    if future_low > l {
                        best = Some((h, l));
                    }
                }
            }
            Side::Sell => {
                if c > o && c_next < o {
                    let future_high = b.high[i + 1..=end].iter().copied().fold(f64::NEG_INFINITY, f64::max);
                    if future_high < h {
                        best = Some((h, l));
                    }
                }
            }
        }
    }
    best
}

/// `_displacement_candle_m5`: one of the last 3 M5 bodies at least 1.5 M5 ATR, in the trade's direction.
fn displacement(m5: &Window, side: Side, atr_mult: f64) -> bool {
    let n = m5.len();
    assert!(n >= 16, "missing_runtime_inputs keeps the M5 window at 299 bars");
    let min_body = m5.last(&m5.frame.atr) * atr_mult; // the M5 frame's own atr column
    let (o, c) = (m5.open(), m5.close());
    (1..=3).any(|k| {
        let body = (c[n - k] - o[n - k]).abs();
        let bull = c[n - k] > o[n - k];
        body >= min_body && (if side == Side::Buy { bull } else { !bull })
    })
}

/// `_next_h4_dol` (SILVER_BULLET's `_next_dol` is the same): the nearest H4 high beyond the minimum target (BUY), or low (SELL), among bars -50..-2.
pub(super) fn next_h4_dol(h4: &Window, side: Side, entry: f64, min_tp: f64) -> Option<f64> {
    let n = h4.len();
    if n < 15 {
        return None;
    }
    let rows = n.saturating_sub(50)..n - 2;
    match side {
        Side::Buy => {
            let floor = pyfloat::max(entry * 1.001, min_tp);
            h4.high()[rows].iter().copied().filter(|&v| v > floor).reduce(pyfloat::min)
        }
        Side::Sell => {
            let ceiling = pyfloat::min(entry * 0.999, min_tp);
            h4.low()[rows].iter().copied().filter(|&v| v < ceiling).reduce(pyfloat::max)
        }
    }
}

/// Its cap is keyed on date.today() and the symbol; a simulation runs one symbol.
/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct KillzoneOb {
    symbol: String,
    daily: Daily,
    min_confidence: f64,
    ob_lookback: usize,
    max_daily_per_symbol: u32,
    disp_atr_mult: f64,
    ob_tolerance: f64,
    sl_buf_atr: f64,
    ny_kz_start: u32,
    min_rr: f64,
}

impl KillzoneOb {
    pub fn new(symbol: &str) -> KillzoneOb {
        KillzoneOb {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            ob_lookback: OB_LOOKBACK,
            max_daily_per_symbol: MAX_DAILY_PER_SYMBOL,
            disp_atr_mult: 1.5,
            ob_tolerance: 0.3,
            sl_buf_atr: 0.2,
            ny_kz_start: 15,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for KillzoneOb {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "ob_lookback" => self.ob_lookback = whole(key, v)?,
            "max_daily_per_symbol" => self.max_daily_per_symbol = whole(key, v)? as u32,
            "disp_atr_mult" => self.disp_atr_mult = v,
            "ob_tolerance" => self.ob_tolerance = v,
            "sl_buf_atr" => self.sl_buf_atr = v,
            "ny_kz_start" => self.ny_kz_start = whole(key, v)? as u32,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of KILLZONE_ORDER_BLOCK")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips, spread) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 30 {
            return Signal::hold(0.0);
        }
        let hour = clock::hour(v.m15.bars.t[j]);
        let kz_bonus = if (9..12).contains(&hour) {
            8.0 // London killzone, 09-12 server
        } else if (self.ny_kz_start..18).contains(&hour) {
            5.0 // New York killzone, 15-18 server
        } else {
            return Signal::hold(0.0);
        };
        if self.daily.count(v.today) >= self.max_daily_per_symbol {
            return Signal::hold(0.0);
        }

        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let side = match h4_bias(h4.close()) {
            1 => Side::Buy,
            -1 => Side::Sell,
            _ => return Signal::hold(10.0),
        };
        let Some((ob_high, ob_low)) = order_block(v, side, self.ob_lookback) else { return Signal::hold(20.0) };
        let entry = v.m15.bars.close[j];
        let tolerance = (ob_high - ob_low) * self.ob_tolerance;
        if !((ob_low - tolerance) <= entry && entry <= (ob_high + tolerance)) {
            return Signal::hold(28.0);
        }
        // The M5 window is always there, so no displacement means no trade.
        if !displacement(m5, side, self.disp_atr_mult) {
            return Signal::hold(38.0);
        }
        let m5_bonus = 18.0;

        let sl_buffer = v.m15.atr[j] * self.sl_buf_atr + spread;
        let min_rr = self.min_rr;
        let mut sl = match side {
            Side::Buy => ob_low - sl_buffer,
            Side::Sell => ob_high + sl_buffer,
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
        let confidence = pyfloat::round(pyfloat::min(48.0 + m5_bonus + rr_bonus + kz_bonus, 93.0), 1);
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

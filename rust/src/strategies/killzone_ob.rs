//! KILLZONE_OB (retest of a fresh M15 order block in the London or New York killzone, H4 EMA200 bias, M5
//! displacement): backend/strategies/implementations/killzone_ob_strategy.py, line for line.

use super::{Daily, Side, Signal, Strategy, Tf, View, Window};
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
fn order_block(v: &View, side: Side) -> Option<(f64, f64)> {
    let b = &v.m15.bars;
    let end = v.j;
    let start = 2.max(end.saturating_sub(OB_LOOKBACK));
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
fn displacement(m5: &Window, side: Side) -> bool {
    let n = m5.len();
    assert!(n >= 16, "missing_runtime_inputs keeps the M5 window at 299 bars");
    let min_body = m5.last(&m5.frame.atr) * 1.5; // the M5 frame's own atr column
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
pub struct KillzoneOb {
    symbol: String,
    daily: Daily,
}

impl KillzoneOb {
    pub fn new(symbol: &str) -> KillzoneOb {
        KillzoneOb { symbol: symbol.to_string(), daily: Daily::default() }
    }
}

impl Strategy for KillzoneOb {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips, spread) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 30 {
            return Signal::hold(0.0);
        }
        let hour = clock::hour(v.m15.bars.t[j]);
        let kz_bonus = match hour {
            9..=11 => 8.0,   // London killzone, 09-12 server
            15..=17 => 5.0,  // New York killzone, 15-18 server
            _ => return Signal::hold(0.0),
        };
        if self.daily.count(v.today) >= MAX_DAILY_PER_SYMBOL {
            return Signal::hold(0.0);
        }

        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let side = match h4_bias(h4.close()) {
            1 => Side::Buy,
            -1 => Side::Sell,
            _ => return Signal::hold(10.0),
        };
        let Some((ob_high, ob_low)) = order_block(v, side) else { return Signal::hold(20.0) };
        let entry = v.m15.bars.close[j];
        let tolerance = (ob_high - ob_low) * 0.3;
        if !((ob_low - tolerance) <= entry && entry <= (ob_high + tolerance)) {
            return Signal::hold(28.0);
        }
        // The M5 window is always there, so no displacement means no trade.
        if !displacement(m5, side) {
            return Signal::hold(38.0);
        }
        let m5_bonus = 18.0;

        let sl_buffer = v.m15.atr[j] * 0.2 + spread;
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
            Side::Buy => entry + sl_dist * MIN_RR,
            Side::Sell => entry - sl_dist * MIN_RR,
        };
        let tp = match (side, next_h4_dol(h4, side, entry, min_tp)) {
            (Side::Buy, Some(d)) if d > min_tp => d,
            (Side::Sell, Some(d)) if d < min_tp => d,
            _ => min_tp,
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { MIN_RR };

        let rr_bonus = pyfloat::min((rr - MIN_RR) * 5.0, 12.0);
        let confidence = pyfloat::round(pyfloat::min(48.0 + m5_bonus + rr_bonus + kz_bonus, 93.0), 1);
        if confidence < MIN_CONFIDENCE {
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

//! RSI mean reversion: backend/strategies/implementations/rsi_strategy.py, line for line.
//!
//! Known Python flaw kept as is (owner's rule: same trades first, fixes later and one by one): its pip table lacks
//! AUDJPY, USDCAD, USDCHF, US500 and the oils, so their minimum stop is 10 x 0.0001 in price, nothing on AUDJPY.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_span, ewm_last};
use crate::pyfloat;

const OVERSOLD: f64 = 30.0;
const OVERBOUGHT: f64 = 70.0;
const MIN_CONFIDENCE: f64 = 55.0;
const SL_ATR: f64 = 1.5;
const TP_ATR: f64 = 3.5;
const MAX_DAILY: u32 = 2;

/// `_SYMBOL_PIP` of the module (keys upper-cased like `sym`).
fn symbol_pip(sym: &str) -> f64 {
    match sym {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" => 0.0001,
        "USDJPY" | "GBPJPY" | "EURJPY" => 0.01,
        "XAUUSD" => 0.1,
        "XAGUSD" => 0.01,
        "US30.CASH" | "US30" | "US100.CASH" | "US100" | "BTCUSD" => 1.0,
        _ => 0.0001,
    }
}

/// `_MIN_SL_PIPS` of the module.
fn min_sl_pips(sym: &str) -> f64 {
    match sym {
        "EURUSD" | "AUDUSD" | "NZDUSD" | "USDJPY" => 10.0,
        "GBPUSD" | "EURJPY" => 12.0,
        "GBPJPY" => 18.0,
        "XAUUSD" => 20.0,
        "XAGUSD" => 15.0,
        "US30.CASH" | "US30" => 30.0,
        "US100.CASH" | "US100" => 25.0,
        "BTCUSD" => 200.0,
        _ => 10.0,
    }
}

/// The class constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct Rsi {
    symbol: String,
    daily: Daily,
    oversold: f64,
    overbought: f64,
    sl_atr: f64,
    tp_atr: f64,
    min_confidence: f64,
    session_start: u32,
    session_end: u32,
    h4_ema_span: f64,
}

impl Rsi {
    pub fn new(symbol: &str) -> Rsi {
        Rsi {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            oversold: OVERSOLD,
            overbought: OVERBOUGHT,
            sl_atr: SL_ATR,
            tp_atr: TP_ATR,
            min_confidence: MIN_CONFIDENCE,
            session_start: 8,
            session_end: 21,
            h4_ema_span: 50.0,
        }
    }
}

/// `_h4_trend`: close against EMA50 of the H4 bars handed over, 0.1 % bands (VOLUME_PROFILE's is the same).
pub(super) fn h4_trend(close: &[f64]) -> i8 {
    h4_trend_span(close, 50.0)
}

/// `_h4_trend` with its `ewm(span=..)` set by the lab's tuning (the 55-bar floor stays).
pub(super) fn h4_trend_span(close: &[f64], span: f64) -> i8 {
    if close.len() < 55 {
        return 0;
    }
    let ema50 = ewm_last(close, com_from_span(span));
    let price = *close.last().unwrap();
    if price > ema50 * 1.001 {
        1
    } else if price < ema50 * 0.9990 {
        -1
    } else {
        0
    }
}

/// `_reversal_candle` on bar j (and j - 1).
fn reversal_candle(v: &View, side: Side) -> bool {
    let b = &v.m15.bars;
    let j = v.j;
    if j < 1 {
        return false;
    }
    let (o, h, l, cl) = (b.open[j], b.high[j], b.low[j], b.close[j]);
    let (o2, cl2) = (b.open[j - 1], b.close[j - 1]);
    let rng = h - l;
    if rng < 1e-10 {
        return true;
    }
    let body = (cl - o).abs();
    let u_wick = h - o.max(cl);
    let l_wick = o.min(cl) - l;
    match side {
        Side::Buy => {
            (l_wick >= body * 2.0 && u_wick <= body * 0.5)
                || (cl > o && cl > o2 && o < cl2)
                || (cl > o && (cl - l) / rng > 0.60)
        }
        Side::Sell => {
            (u_wick >= body * 2.0 && l_wick <= body * 0.5)
                || (cl < o && cl < o2 && o > cl2)
                || (cl < o && (h - cl) / rng > 0.60)
        }
    }
}

impl Strategy for Rsi {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "oversold" => self.oversold = v,
            "overbought" => self.overbought = v,
            "sl_atr" => self.sl_atr = v,
            "tp_atr" => self.tp_atr = v,
            "min_confidence" => self.min_confidence = v,
            "session_start" => self.session_start = whole(key, v)? as u32,
            "session_end" => self.session_end = whole(key, v)? as u32,
            "h4_ema_span" => self.h4_ema_span = v,
            _ => return Err(format!("{key}: not a tuning parameter of RSI")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let sym = self.symbol.to_uppercase().replace(' ', "");
        let j = v.j;
        if j + 1 < 20 {
            return Signal::hold(0.0);
        }
        let h4 = match v.frames.first() {
            Some(w) if w.len() >= 20 => w,
            _ => return Signal::hold(0.0),
        };

        let hour = clock::hour(v.m15.bars.t[j]);
        if !(self.session_start..self.session_end).contains(&hour) {
            return Signal::hold(0.0);
        }
        if self.daily.count(v.today) >= MAX_DAILY {
            return Signal::hold(0.0);
        }

        let rsi = &v.m15.rsi;
        // shortcut: the loader's rsi column is never NaN (its first value is 0), so the module's own RSI fallback
        // is not ported; a NaN here holds instead.
        if rsi[j].is_nan() {
            return Signal::hold(0.0);
        }
        let rsi_now = rsi[j];
        let rsi_prev = if j >= 1 { rsi[j - 1] } else { rsi_now };
        let rsi_prev2 = if j >= 2 { rsi[j - 2] } else { rsi_prev };
        let entry = v.m15.bars.close[j];

        let (oversold, overbought) = (self.oversold, self.overbought);
        let (side, mut confidence_base) = if rsi_prev <= oversold && rsi_now > rsi_prev {
            let depth = oversold - rsi_prev.min(rsi_prev2);
            (Side::Buy, 60.0 + (depth * 1.5).min(20.0))
        } else if rsi_prev >= overbought && rsi_now < rsi_prev {
            let depth = rsi_prev.max(rsi_prev2) - overbought;
            (Side::Sell, 60.0 + (depth * 1.5).min(20.0))
        } else if rsi_now < oversold || rsi_now > overbought {
            return Signal::hold(20.0);
        } else {
            return Signal::hold(0.0);
        };

        match (side, h4_trend_span(h4.close(), self.h4_ema_span)) {
            (Side::Buy, 1) | (Side::Sell, -1) => confidence_base += 10.0,
            (_, 0) => {}
            _ => return Signal::hold(20.0),
        }

        confidence_base += if reversal_candle(v, side) { 8.0 } else { -5.0 };
        let confidence = pyfloat::round(confidence_base.max(0.0).min(100.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        // The loader's atr column, set from bar 13 on; the module's fallback is not reached after the warm-up.
        let atr_val = v.m15.atr[j];
        let min_sl = min_sl_pips(&sym) * symbol_pip(&sym);
        let sl_dist = (atr_val * self.sl_atr).max(min_sl);
        let tp_dist = sl_dist * self.tp_atr / self.sl_atr;
        let (sl, tp) = match side {
            Side::Buy => (entry - sl_dist, entry + tp_dist),
            Side::Sell => (entry + sl_dist, entry - tp_dist),
        };

        self.daily.increment(v.today);
        Signal {
            entry: Some(v.m15.bars.close[j]),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 6)),
            take_profit: Some(pyfloat::round(tp, 6)),
        }
    }
}

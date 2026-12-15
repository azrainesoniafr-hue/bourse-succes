//! ORB_LONDON_OPEN (07:00-07:15 server-clock range on M5, first close outside it from 07:15 to 10:00, H4 EMA50 bias,
//! one trade a day): backend/strategies/implementations/orb_strategy.py, line for line. The Python file stays
//! untouched (owner's standing rule on ORB; this port approved 2026-12-13).

use super::{whole, Side, Signal, Strategy, Tf, View};
use crate::indicators::{com_from_span, ewm_last, pairwise_sum};
use crate::{clock, pyfloat};
use chrono::{NaiveDate, Timelike};

const MIN_CONFIDENCE: f64 = 58.0;
const TP_MULT: f64 = 1.5;

/// SYMBOL_CONFIGS (pip, min_range_pips, sl_buf_atr), `_DEFAULT_CFG` for the others (indices, oil, BTC included).
fn config(symbol: &str) -> (f64, f64, f64) {
    match symbol.to_uppercase().replace(' ', "").as_str() {
        "GBPUSD" => (0.0001, 10.0, 0.25),
        "USDJPY" => (0.01, 8.0, 0.25),
        "GBPJPY" => (0.01, 15.0, 0.30),
        "EURJPY" => (0.01, 12.0, 0.30),
        "XAUUSD" => (0.1, 80.0, 0.35),
        "XAGUSD" => (0.01, 40.0, 0.30),
        "AUDUSD" | "NZDUSD" => (0.0001, 7.0, 0.25),
        _ => (0.0001, 8.0, 0.25), // EURUSD and the default
    }
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them (the bot's own
/// ORB file stays as it is). Its tp_mult lines are every config's and the default's: one value for all symbols.
pub struct OrbLondonOpen {
    cfg: (f64, f64, f64),
    /// `_daily_traded`: the date.today() (UTC day) this symbol last signalled; only today's key is ever read.
    traded: Option<NaiveDate>,
    min_confidence: f64,
    tp_mult: f64,
    range_hour: u32,
    range_end_minute: u32,
    window_end_hour: u32,
    sl_floor_mult: f64,
}

impl OrbLondonOpen {
    pub fn new(symbol: &str) -> OrbLondonOpen {
        OrbLondonOpen {
            cfg: config(symbol),
            traded: None,
            min_confidence: MIN_CONFIDENCE,
            tp_mult: TP_MULT,
            range_hour: 7,
            range_end_minute: 15,
            window_end_hour: 10,
            sl_floor_mult: 0.6,
        }
    }
}

impl Strategy for OrbLondonOpen {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.traded = None;
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "tp_mult" => self.tp_mult = v,
            "range_hour" => self.range_hour = whole(key, v)? as u32,
            "range_end_minute" => self.range_end_minute = whole(key, v)? as u32,
            "window_end_hour" => self.window_end_hour = whole(key, v)? as u32,
            "sl_floor_mult" => self.sl_floor_mult = v,
            _ => return Err(format!("{key}: not a tuning parameter of ORB_LONDON_OPEN")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_range_pips, sl_buf_atr) = self.cfg;
        // work_df: the M5 window (the simulator only asks with live's 299 closed bars, so never the M15 fallback).
        let w = &v.frames[1];
        let b = &w.frame.bars;
        let last = w.end - 1;
        let ts = clock::naive(b.t[last]);
        let total_min = ts.hour() * 60 + ts.minute();
        if !(self.range_hour * 60 + 15..=self.window_end_hour * 60).contains(&total_min) {
            return Signal::hold(0.0);
        }
        if self.traded == Some(v.today) {
            return Signal::hold(0.0);
        }

        // STEP 1: 07:00-07:15 bars of the last bar's day, at least two.
        let day = b.t[last] - b.t[last].rem_euclid(clock::D1);
        let from = day + self.range_hour as i64 * 3600;
        let (from, to) = (from, from + self.range_end_minute as i64 * clock::MINUTE);
        let rows: Vec<usize> = (w.start..w.end).filter(|&k| from <= b.t[k] && b.t[k] < to).collect();
        if rows.len() < 2 {
            return Signal::hold(0.0);
        }
        let hi = rows.iter().map(|&k| b.high[k]).fold(f64::NEG_INFINITY, f64::max);
        let lo = rows.iter().map(|&k| b.low[k]).fold(f64::INFINITY, f64::min);
        let range = hi - lo;

        // STEP 2
        let min_range = min_range_pips * pip;
        if range < min_range {
            return Signal::hold(10.0);
        }

        // STEP 3: the current close outside (the "continuation" branch after it can never fire).
        let close = b.close[last];
        let side = if close > hi {
            Side::Buy
        } else if close < lo {
            Side::Sell
        } else {
            return Signal::hold(15.0);
        };

        // STEP 4: EMA50 of the H4 window's closes, started on its first bar.
        let h4 = &v.frames[0];
        let h4_bonus: i32 = if h4.len() < 55 {
            0
        } else {
            let closes = h4.close();
            let ema = ewm_last(closes, com_from_span(50.0));
            let price = closes[closes.len() - 1];
            let bias = if price > ema * 1.0005 {
                Some(Side::Buy)
            } else if price < ema * 0.9995 {
                Some(Side::Sell)
            } else {
                None
            };
            match bias {
                None => 0,
                Some(s) if s == side => 15,
                Some(_) => -10,
            }
        };

        // STEP 5-7
        let atr = if w.frame.atr[last].is_nan() {
            let spans: Vec<f64> = (w.end.saturating_sub(14).max(w.start)..w.end).map(|k| b.high[k] - b.low[k]).collect();
            pairwise_sum(&spans) / spans.len() as f64
        } else {
            w.frame.atr[last]
        };
        let buf = atr * sl_buf_atr;
        let mut sl = match side {
            Side::Buy => lo - buf,
            Side::Sell => hi + buf,
        };
        let min_sl = min_range_pips * pip * self.sl_floor_mult;
        if (close - sl).abs() < min_sl {
            sl = match side {
                Side::Buy => close - min_sl,
                Side::Sell => close + min_sl,
            };
        }
        let tp_dist = range * self.tp_mult;
        let tp = match side {
            Side::Buy => close + tp_dist,
            Side::Sell => close - tp_dist,
        };

        let range_bonus = ((range / min_range - 1.0) * 10.0).min(12.0);
        let confidence = pyfloat::round(((52 + h4_bonus) as f64 + range_bonus).min(92.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }
        self.traded = Some(v.today);
        Signal {
            entry: Some(close),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

//! ASIAN_RANGE (break of the 01:00-09:00 range at the London open):
//! backend/strategies/implementations/asian_range_strategy.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::indicators::{com_from_span, ewm_last};
use crate::pyfloat;

/// Across all symbols in the module; a simulation runs one symbol.
const MAX_DAILY_SIGNALS: u32 = 4;
const MIN_CONFIDENCE: f64 = 60.0;
const MIN_RR: f64 = 2.5;

/// `SYMBOL_CONFIGS` / `_DEFAULT_CFG`: (pip, min_range_pips, sl_buf_atr); min_rr is 2.5 everywhere.
fn cfg(sym: &str) -> (f64, f64, f64) {
    match sym {
        "EURUSD" => (0.0001, 15.0, 0.3),
        "GBPUSD" => (0.0001, 18.0, 0.3),
        "USDJPY" => (0.01, 15.0, 0.3),
        "GBPJPY" => (0.01, 25.0, 0.35),
        "EURJPY" => (0.01, 20.0, 0.35),
        "XAUUSD" => (0.1, 150.0, 0.4),
        "AUDUSD" => (0.0001, 12.0, 0.3),
        _ => (0.0001, 15.0, 0.3),
    }
}

/// `_build_asian_range`: high and low of the bar day's 01:00-08:59 bars before bar j, if at least 4.
fn asian_range(v: &View, start_hour: i64, end_hour: i64) -> Option<(f64, f64)> {
    let b = &v.m15.bars;
    let midnight = b.t[v.j] - b.t[v.j].rem_euclid(86_400);
    let (mut hi, mut lo, mut n) = (f64::NEG_INFINITY, f64::INFINITY, 0);
    for k in (0..v.j).rev() {
        if b.t[k] < midnight {
            break;
        }
        let hour = b.t[k].rem_euclid(86_400) / 3600;
        if (start_hour..end_hour).contains(&hour) {
            hi = hi.max(b.high[k]);
            lo = lo.min(b.low[k]);
            n += 1;
        }
    }
    (n >= 4).then_some((hi, lo))
}

/// `_h4_trend`: close above EMA20 above EMA50 (or below both), on the H4 bars handed over.
fn h4_trend(close: &[f64]) -> i8 {
    if close.len() < 55 {
        return 0;
    }
    let ema20 = ewm_last(close, com_from_span(20.0));
    let ema50 = ewm_last(close, com_from_span(50.0));
    let price = *close.last().unwrap();
    if price > ema20 && ema20 > ema50 {
        1
    } else if price < ema20 && ema20 < ema50 {
        -1
    } else {
        0
    }
}

/// `_find_swing_target`: the nearest H4 swing high beyond the minimum target (BUY), or swing low (SELL), among the
/// last 40 bars, a swing being the extreme of its own bar and 3 on each side.
fn swing_target(h4: &Window, side: Side, entry: f64, min_tp: f64) -> Option<f64> {
    if h4.len() < 20 {
        return None;
    }
    let (high, low) = (h4.high(), h4.low());
    let s = high.len().saturating_sub(40);
    let (high, low) = (&high[s..], &low[s..]);
    let n = high.len();
    let around = |i: usize| i.saturating_sub(3)..(i + 4).min(n);
    match side {
        Side::Buy => (0..n.saturating_sub(5))
            .filter(|&i| {
                high[i] > pyfloat::max(entry, min_tp)
                    && high[i] == high[around(i)].iter().copied().fold(f64::NEG_INFINITY, f64::max)
            })
            .map(|i| high[i])
            .reduce(pyfloat::min),
        Side::Sell => (0..n.saturating_sub(5))
            .filter(|&i| {
                low[i] < pyfloat::min(entry, min_tp)
                    && low[i] == low[around(i)].iter().copied().fold(f64::INFINITY, f64::min)
            })
            .map(|i| low[i])
            .reduce(pyfloat::max),
    }
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct AsianRange {
    symbol: String,
    daily: Daily,
    min_confidence: f64,
    max_daily_signals: u32,
    asian_start_hour: i64,
    asian_end_hour: i64,
    window_start_hour: i64,
    window_end_hour: i64,
    breakout_buf_atr: f64,
    min_rr: f64,
}

impl AsianRange {
    pub fn new(symbol: &str) -> AsianRange {
        AsianRange {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            max_daily_signals: MAX_DAILY_SIGNALS,
            asian_start_hour: 1,
            asian_end_hour: 9,
            window_start_hour: 8,
            window_end_hour: 12,
            breakout_buf_atr: 0.15,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for AsianRange {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "max_daily_signals" => self.max_daily_signals = whole(key, v)? as u32,
            "asian_start_hour" => self.asian_start_hour = whole(key, v)? as i64,
            "asian_end_hour" => self.asian_end_hour = whole(key, v)? as i64,
            "window_start_hour" => self.window_start_hour = whole(key, v)? as i64,
            "window_end_hour" => self.window_end_hour = whole(key, v)? as i64,
            "breakout_buf_atr" => self.breakout_buf_atr = v,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of ASIAN_RANGE_BREAKOUT")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_range_pips, sl_buf_atr) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 50 {
            return Signal::hold(0.0);
        }
        let minute_of_day = v.m15.bars.t[j].rem_euclid(86_400) / 60;
        if !(self.window_start_hour * 60 + 45..=self.window_end_hour * 60).contains(&minute_of_day) {
            return Signal::hold(0.0);
        }
        if self.daily.count_in(v, "asian_range") >= self.max_daily_signals {
            return Signal::hold(0.0);
        }

        let Some((asian_high, asian_low)) = asian_range(v, self.asian_start_hour, self.asian_end_hour) else { return Signal::hold(0.0) };
        let range_size = asian_high - asian_low;
        let min_range = min_range_pips * pip;
        if range_size < min_range {
            return Signal::hold(15.0);
        }

        let close = &v.m15.bars.close;
        let (curr, prev) = (close[j], close[j - 1]);
        let atr = v.m15.atr[j]; // the loader's column, set long before bar 50
        let buf = atr * self.breakout_buf_atr;
        let side = if curr > asian_high + buf && prev <= asian_high {
            Side::Buy
        } else if curr < asian_low - buf && prev >= asian_low {
            Side::Sell
        } else {
            // The previous bar broke out and this one holds beyond the range.
            let prev2 = close[j - 2];
            if prev > asian_high + buf && prev2 <= asian_high && curr > asian_high {
                Side::Buy
            } else if prev < asian_low - buf && prev2 >= asian_low && curr < asian_low {
                Side::Sell
            } else {
                return Signal::hold(20.0);
            }
        };

        let h4 = &v.frames[0];
        let h4_bonus = match (h4_trend(h4.close()), side) {
            (0, _) => 0.0,
            (1, Side::Buy) | (-1, Side::Sell) => 20.0,
            _ => -10.0,
        };

        let entry = curr;
        let sl_buf = atr * sl_buf_atr;
        let mut sl = match side {
            Side::Buy => asian_low - sl_buf,
            Side::Sell => asian_high + sl_buf,
        };
        let mut sl_dist = (entry - sl).abs();
        let min_sl = min_range_pips * pip * 0.8;
        if sl_dist < min_sl {
            sl_dist = min_sl;
            sl = match side {
                Side::Buy => entry - sl_dist,
                Side::Sell => entry + sl_dist,
            };
        }

        let min_rr = self.min_rr;
        let min_tp_dist = sl_dist * min_rr;
        let tp = match side {
            Side::Buy => {
                let min_tp = entry + min_tp_dist;
                match swing_target(h4, side, entry, min_tp) {
                    Some(s) if s > min_tp => s,
                    _ => min_tp,
                }
            }
            Side::Sell => {
                let min_tp = entry - min_tp_dist;
                match swing_target(h4, side, entry, min_tp) {
                    Some(s) if s < min_tp => s,
                    _ => min_tp,
                }
            }
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { min_rr };

        let range_quality = pyfloat::min((range_size / min_range - 1.0) * 20.0, 15.0);
        let rr_bonus = pyfloat::min((rr - min_rr) * 5.0, 10.0);
        let confidence = pyfloat::round(pyfloat::min(55.0 + h4_bonus + range_quality + rr_bonus, 94.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        self.daily.increment_in(v, "asian_range");
        Signal {
            entry: Some(entry),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

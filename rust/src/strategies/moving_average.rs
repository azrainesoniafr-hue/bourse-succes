//! MOVING_AVERAGE (SMA20/SMA50 pullback, or their cross):
//! backend/strategies/implementations/moving_average_strategy.py, line for line.

use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::pyfloat;

const MAX_DAILY: u32 = 3;
const MIN_CONFIDENCE: f64 = 55.0;
const PULLBACK_ZONE_ATR: f64 = 0.6;
const SL_SLOW_BUFFER_ATR: f64 = 0.3;
const SLOW_PERIOD: usize = 50;

/// `_slope(series, 5)`: slope of the least-squares line through the last 5 values.
/// shortcut: closed form instead of np.polyfit's SVD; the two can differ in the last bits, so only a slope within
/// ~1e-16 of zero could change sign (an SMA20 flat over 5 bars). If a comparison ever differs there, replay lstsq.
fn slope(y: &[f64]) -> f64 {
    let n = y.len();
    (2.0 * (y[n - 1] - y[n - 5]) + (y[n - 2] - y[n - 4])) / 10.0
}

/// Its cap is keyed on date.today() and the symbol; a simulation runs one symbol.
pub struct MovingAverage {
    daily: Daily,
}

impl MovingAverage {
    pub fn new(_symbol: &str) -> MovingAverage {
        MovingAverage { daily: Daily::default() }
    }
}

fn signal(side: Side, confidence: f64, entry: f64, sl: f64, tp: f64) -> Signal {
    Signal { entry: Some(entry), side: Some(side), confidence, stop_loss: Some(pyfloat::round(sl, 6)), take_profit: Some(pyfloat::round(tp, 6)) }
}

impl Strategy for MovingAverage {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let j = v.j;
        if j + 1 < SLOW_PERIOD + 5 {
            return Signal::hold(0.0);
        }
        if !(8..21).contains(&clock::hour(v.m15.bars.t[j])) {
            return Signal::hold(0.0);
        }
        if self.daily.count(v.today) >= MAX_DAILY {
            return Signal::hold(0.0);
        }

        // The loader's ma_fast / ma_slow columns (sma_20 / sma_50), set from bar 49 on.
        let (fast_s, slow_s) = (&v.m15.sma20[..=j], &v.m15.sma50[..=j]);
        let (ma_fast, ma_slow) = (fast_s[j], slow_s[j]);
        let (fast_prev, slow_prev) = (fast_s[j - 1], slow_s[j - 1]);
        let entry = v.m15.bars.close[j];
        let prev_close = v.m15.bars.close[j - 1];
        let atr = v.m15.atr[j];
        let fast_slope = slope(fast_s);

        // Mode B, the cross: its stop reads the last H4 ATR (the H4 frame's own atr column).
        let h4 = &v.frames[0];
        let cross_atr = if h4.len() > 15 { *h4.atr().last().unwrap() } else { atr };
        assert!(!cross_atr.is_nan() && !atr.is_nan(), "loader columns are set long before the 499th H4 bar");
        let gap = (ma_fast - ma_slow).abs();
        let min_gap = cross_atr * 0.05;
        if fast_prev <= slow_prev && ma_fast > ma_slow && gap >= min_gap {
            let confidence = if entry > ma_fast && entry > ma_slow { 82.0 } else { 75.0 };
            let sl_dist = (entry - ma_slow).abs() + cross_atr * 0.3;
            let sl = entry - pyfloat::max(sl_dist, cross_atr * 1.0);
            let tp = entry + (entry - sl).abs() * 3.0;
            self.daily.increment(v.today);
            return signal(Side::Buy, confidence, entry, sl, tp);
        }
        if fast_prev >= slow_prev && ma_fast < ma_slow && gap >= min_gap {
            let confidence = if entry < ma_fast && entry < ma_slow { 82.0 } else { 75.0 };
            let sl_dist = (ma_slow - entry).abs() + cross_atr * 0.3;
            let sl = entry + pyfloat::max(sl_dist, cross_atr * 1.0);
            let tp = entry - (sl - entry).abs() * 3.0;
            self.daily.increment(v.today);
            return signal(Side::Sell, confidence, entry, sl, tp);
        }

        // Mode A, the pullback to SMA20 in the SMA20/SMA50 trend.
        let side = if ma_fast > ma_slow * 1.0001 {
            Side::Buy
        } else if ma_fast < ma_slow * 0.9999 {
            Side::Sell
        } else {
            return Signal::hold(10.0);
        };
        let near_fast = (entry - ma_fast).abs() <= atr * PULLBACK_ZONE_ATR;
        let in_zone = match side {
            Side::Buy => entry <= ma_fast * 1.001,
            Side::Sell => entry >= ma_fast * 0.999,
        };
        if !(near_fast || in_zone) {
            return Signal::hold(15.0);
        }
        let mut confidence = 58.0;
        let (resuming, aligned) = match side {
            Side::Buy => (entry > prev_close, fast_slope > 0.0),
            Side::Sell => (entry < prev_close, fast_slope < 0.0),
        };
        confidence += if resuming { 10.0 } else { -5.0 };
        confidence += if aligned { 7.0 } else { -8.0 };
        if confidence < MIN_CONFIDENCE {
            return Signal::hold(confidence);
        }

        let (sl, tp) = match side {
            Side::Buy => {
                let sl = pyfloat::min(ma_slow - atr * SL_SLOW_BUFFER_ATR, entry - atr * 1.2);
                (sl, entry + (entry - sl) * 2.5)
            }
            Side::Sell => {
                let sl = pyfloat::max(ma_slow + atr * SL_SLOW_BUFFER_ATR, entry + atr * 1.2);
                (sl, entry - (sl - entry) * 2.5)
            }
        };
        self.daily.increment(v.today);
        signal(side, confidence, entry, sl, tp)
    }
}

//! MOVING_AVERAGE (SMA20/SMA50 pullback, or their cross):
//! backend/strategies/implementations/moving_average_strategy.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::pyfloat;

const MAX_DAILY: u32 = 3;
const MIN_CONFIDENCE: f64 = 55.0;
const PULLBACK_ZONE_ATR: f64 = 0.6;
const SL_SLOW_BUFFER_ATR: f64 = 0.3;
const SLOW_PERIOD: usize = 50;

/// `_slope(series, 5)`: slope of the least-squares line through the last 5 values.
/// shortcut: closed form instead of np.polyfit's lstsq (OpenBLAS dgelsd: QR, then the SVD of R); the two differ in
/// the last bits, so a slope whose exact value is 0 (an SMA20 flat over 5 bars) can take either sign. Seen once in the
/// lab's tuning files (MovingAverage GBPJPY 2020-11-19 10:15, min_confidence 65: numpy -1.2e-14, here +2.8e-15, one
/// trade of 1 033). Upgrade: replay dgelsd's operations, checked against numpy on every flat window.
fn slope(y: &[f64]) -> f64 {
    let n = y.len();
    (2.0 * (y[n - 1] - y[n - 5]) + (y[n - 2] - y[n - 4])) / 10.0
}

/// Its cap is keyed on date.today() and the symbol; a simulation runs one symbol.
/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct MovingAverage {
    daily: Daily,
    pullback_zone_atr: f64,
    sl_slow_buffer_atr: f64,
    min_sl_atr: f64,
    pullback_rr: f64,
    cross_rr: f64,
    min_confidence: f64,
    session_start: u32,
    session_end: u32,
}

impl MovingAverage {
    pub fn new(_symbol: &str) -> MovingAverage {
        MovingAverage {
            daily: Daily::default(),
            pullback_zone_atr: PULLBACK_ZONE_ATR,
            sl_slow_buffer_atr: SL_SLOW_BUFFER_ATR,
            min_sl_atr: 1.2,
            pullback_rr: 2.5,
            cross_rr: 3.0,
            min_confidence: MIN_CONFIDENCE,
            session_start: 8,
            session_end: 21,
        }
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

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "pullback_zone_atr" => self.pullback_zone_atr = v,
            "sl_slow_buffer_atr" => self.sl_slow_buffer_atr = v,
            "min_sl_atr" => self.min_sl_atr = v,
            "pullback_rr" => self.pullback_rr = v,
            "cross_rr" => self.cross_rr = v,
            "min_confidence" => self.min_confidence = v,
            "session_start" => self.session_start = whole(key, v)? as u32,
            "session_end" => self.session_end = whole(key, v)? as u32,
            _ => return Err(format!("{key}: not a tuning parameter of MovingAverage")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let j = v.j;
        if j + 1 < SLOW_PERIOD + 5 {
            return Signal::hold(0.0);
        }
        if !(self.session_start..self.session_end).contains(&clock::hour(v.m15.bars.t[j])) {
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
            let tp = entry + (entry - sl).abs() * self.cross_rr;
            self.daily.increment(v.today);
            return signal(Side::Buy, confidence, entry, sl, tp);
        }
        if fast_prev >= slow_prev && ma_fast < ma_slow && gap >= min_gap {
            let confidence = if entry < ma_fast && entry < ma_slow { 82.0 } else { 75.0 };
            let sl_dist = (ma_slow - entry).abs() + cross_atr * 0.3;
            let sl = entry + pyfloat::max(sl_dist, cross_atr * 1.0);
            let tp = entry - (sl - entry).abs() * self.cross_rr;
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
        let near_fast = (entry - ma_fast).abs() <= atr * self.pullback_zone_atr;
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
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        let (sl, tp) = match side {
            Side::Buy => {
                let sl = pyfloat::min(ma_slow - atr * self.sl_slow_buffer_atr, entry - atr * self.min_sl_atr);
                (sl, entry + (entry - sl) * self.pullback_rr)
            }
            Side::Sell => {
                let sl = pyfloat::max(ma_slow + atr * self.sl_slow_buffer_atr, entry + atr * self.min_sl_atr);
                (sl, entry - (sl - entry) * self.pullback_rr)
            }
        };
        self.daily.increment(v.today);
        signal(side, confidence, entry, sl, tp)
    }
}

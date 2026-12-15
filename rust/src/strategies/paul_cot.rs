//! PAUL_COT_FUNDAMENTAL (weekly-proxy RSI and MACD bias from H4, H4 RSI divergence, H1 MACD cross):
//! backend/strategies/implementations/paul_cot_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, juan_swing_fib::swing_points, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_alpha, com_from_span, ewm_mean, rolling_mean, rsi, true_range};
use crate::pyfloat;

const WEEKLY_BARS: usize = 6;
const MIN_CONFIDENCE: f64 = 55.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 2;

/// `_macd`'s histogram: ewm(span=fast) - ewm(span=slow), minus its ewm(span=signal).
fn macd_hist(close: &[f64], fast: f64, slow: f64, signal: f64) -> Vec<f64> {
    let (f, s) = (ewm_mean(close, com_from_span(fast)), ewm_mean(close, com_from_span(slow)));
    let line: Vec<f64> = f.iter().zip(&s).map(|(a, b)| a - b).collect();
    let sig = ewm_mean(&line, com_from_span(signal));
    line.iter().zip(&sig).map(|(a, b)| a - b).collect()
}

fn min_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

fn max_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct PaulCot {
    daily: Daily,
    weekly_bars: usize,
    rsi_long_max: f64,
    rsi_short_min: f64,
    displacement_lookback: usize,
    divergence_lookback: usize,
    sl_atr_buffer: f64,
    tp1_rr: f64,
    min_confidence: f64,
}

impl Default for PaulCot {
    fn default() -> Self {
        PaulCot {
            daily: Daily::default(),
            weekly_bars: WEEKLY_BARS,
            rsi_long_max: 60.0,
            rsi_short_min: 40.0,
            displacement_lookback: 120,
            divergence_lookback: 40,
            sl_atr_buffer: 0.3,
            tp1_rr: 1.5,
            min_confidence: MIN_CONFIDENCE,
        }
    }
}

impl Strategy for PaulCot {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::H1]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "weekly_bars" => self.weekly_bars = whole(key, v)?,
            "rsi_long_max" => self.rsi_long_max = v,
            "rsi_short_min" => self.rsi_short_min = v,
            "displacement_lookback" => self.displacement_lookback = whole(key, v)?,
            "divergence_lookback" => self.divergence_lookback = whole(key, v)?,
            "sl_atr_buffer" => self.sl_atr_buffer = v,
            "tp1_rr" => self.tp1_rr = v,
            "min_confidence" => self.min_confidence = v,
            _ => return Err(format!("{key}: not a tuning parameter of PAUL_COT_FUNDAMENTAL")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h4, h1) = (&v.frames[0], &v.frames[1]);
        assert!(h4.len() >= 60 && h1.len() >= 30, "missing_runtime_inputs keeps windows full");
        let close = h4.close();
        let n = close.len();

        // Step 1: every 6th H4 close from the window's first, as a weekly proxy.
        let weekly: Vec<f64> = close.iter().step_by(self.weekly_bars).copied().collect();
        if weekly.len() < 15 {
            return Signal::hold(0.0);
        }
        let w_rsi = *rsi(&weekly, com_from_alpha(1.0 / 14.0)).last().unwrap();
        let w_macd = *macd_hist(&weekly, 5.0, 13.0, 3.0).last().unwrap();
        if w_rsi.is_nan() || w_macd.is_nan() {
            return Signal::hold(0.0);
        }
        let net = close[n - 1] - close[n - self.displacement_lookback.min(n - 1)];
        let side = if net > 0.0 && w_rsi < self.rsi_long_max && w_macd > 0.0 {
            Side::Buy
        } else if net < 0.0 && w_rsi > self.rsi_short_min && w_macd < 0.0 {
            Side::Sell
        } else {
            return Signal::hold(10.0);
        };

        // Step 2: H4 RSI divergence over the last 40 bars, halves compared.
        let h4_rsi = rsi(close, com_from_alpha(1.0 / 14.0));
        // `_rsi_divergence(lookback)`: the last bars split in two halves, none under 10 bars
        let lb = self.divergence_lookback.min(n);
        let (p, r) = (&close[n - lb..], &h4_rsi[n - lb..]);
        let half = lb / 2;
        let (p1, p2, r1, r2) = (&p[..half], &p[half..], &r[..half], &r[half..]);
        let divergence = lb >= 10
            && match side {
                Side::Buy => min_of(p2) < min_of(p1) && min_of(r2) > min_of(r1) + 2.0,
                Side::Sell => max_of(p2) > max_of(p1) && max_of(r2) < max_of(r1) - 2.0,
            };
        if !divergence {
            return Signal::hold(20.0);
        }

        // Step 3: H1 MACD histogram crossing zero.
        let hist = macd_hist(h1.close(), 12.0, 26.0, 9.0);
        let (last, prev) = (hist[hist.len() - 1], hist[hist.len() - 2]);
        let h1_cross = match side {
            Side::Buy => last > 0.0 && prev <= 0.0,
            Side::Sell => last < 0.0 && prev >= 0.0,
        };

        let entry = close[n - 1];
        let atr = *rolling_mean(&true_range(h4.high(), h4.low(), close), 14).last().unwrap();
        assert!(!atr.is_nan(), "499 H4 bars keep the rolling ATR defined");
        let k = n.saturating_sub(80);
        let (highs, lows) = swing_points(&h4.high()[k..], &h4.low()[k..], 5);
        let mut sl = match side {
            Side::Buy => lows.last().map_or(entry - atr * 1.5, |lo| lo - atr * self.sl_atr_buffer),
            Side::Sell => highs.last().map_or(entry + atr * 1.5, |hi| hi + atr * self.sl_atr_buffer),
        };
        let mut sl_dist = (entry - sl).abs();
        if sl_dist < 1e-9 {
            sl_dist = atr;
            sl = match side {
                Side::Buy => entry - sl_dist,
                Side::Sell => entry + sl_dist,
            };
        }
        let tp1 = match side {
            Side::Buy => entry + sl_dist * self.tp1_rr,
            Side::Sell => entry - sl_dist * self.tp1_rr,
        };
        let rr = (tp1 - entry).abs() / sl_dist;
        let confidence = 45.0
            + 20.0
            + if h1_cross { 15.0 } else { 5.0 }
            + if (w_rsi - 50.0).abs() > 10.0 { 10.0 } else { 5.0 }
            + pyfloat::min(rr * 5.0, 15.0);
        let confidence = pyfloat::round(pyfloat::min(confidence, 95.0), 1);

        let geometry_ok = match side {
            Side::Buy => sl < entry && entry < tp1,
            Side::Sell => tp1 < entry && entry < sl,
        };
        if !geometry_ok || confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        let day = clock::server_day(v.m15.bars.t[v.j]);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(entry), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp1) }
    }
}

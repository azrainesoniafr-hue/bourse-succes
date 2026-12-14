//! PAUL_COT_FUNDAMENTAL (weekly-proxy RSI and MACD bias from H4, H4 RSI divergence, H1 MACD cross):
//! backend/strategies/implementations/paul_cot_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{juan_swing_fib::swing_points, Daily, Side, Signal, Strategy, Tf, View};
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

#[derive(Default)]
pub struct PaulCot {
    daily: Daily,
}

impl Strategy for PaulCot {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::H1]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h4, h1) = (&v.frames[0], &v.frames[1]);
        assert!(h4.len() >= 60 && h1.len() >= 30, "missing_runtime_inputs keeps windows full");
        let close = h4.close();
        let n = close.len();

        // Step 1: every 6th H4 close from the window's first, as a weekly proxy.
        let weekly: Vec<f64> = close.iter().step_by(WEEKLY_BARS).copied().collect();
        if weekly.len() < 15 {
            return Signal::hold(0.0);
        }
        let w_rsi = *rsi(&weekly, com_from_alpha(1.0 / 14.0)).last().unwrap();
        let w_macd = *macd_hist(&weekly, 5.0, 13.0, 3.0).last().unwrap();
        if w_rsi.is_nan() || w_macd.is_nan() {
            return Signal::hold(0.0);
        }
        let net = close[n - 1] - close[n - 120.min(n - 1)];
        let side = if net > 0.0 && w_rsi < 60.0 && w_macd > 0.0 {
            Side::Buy
        } else if net < 0.0 && w_rsi > 40.0 && w_macd < 0.0 {
            Side::Sell
        } else {
            return Signal::hold(10.0);
        };

        // Step 2: H4 RSI divergence over the last 40 bars, halves compared.
        let h4_rsi = rsi(close, com_from_alpha(1.0 / 14.0));
        let (p, r) = (&close[n - 40..], &h4_rsi[n - 40..]);
        let (p1, p2, r1, r2) = (&p[..20], &p[20..], &r[..20], &r[20..]);
        let divergence = match side {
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
            Side::Buy => lows.last().map_or(entry - atr * 1.5, |lo| lo - atr * 0.3),
            Side::Sell => highs.last().map_or(entry + atr * 1.5, |hi| hi + atr * 0.3),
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
            Side::Buy => entry + sl_dist * 1.5,
            Side::Sell => entry - sl_dist * 1.5,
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
        if !geometry_ok || confidence < MIN_CONFIDENCE {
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

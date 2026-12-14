//! CHOON_SCALP (H1 EMA20 bias, support/resistance or round level, M5 Bollinger touch and RSI divergence):
//! backend/strategies/implementations/choon_scalp_strategy.py, line for line.

use super::{juan_swing_fib::swing_indices, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_alpha, com_from_span, ewm_last, rolling_mean, rolling_std, rsi};
use crate::pyfloat;

const MAX_DAILY_TRADES: u32 = 3;
const SR_TOL_PIPS: f64 = 5.0;
const SL_PIPS: f64 = 12.0;
const TP_PIPS: f64 = 12.0;
const MIN_CONFIDENCE: f64 = 60.0;

/// `_pip_size`: on the symbol as the validator names it (US500 and the oils fall to 0.0001).
fn pip_size(symbol: &str) -> f64 {
    let s = symbol.to_uppercase();
    if s.contains("JPY") {
        0.01
    } else if s.contains("XAU") {
        0.1
    } else if s.contains("XAG") {
        0.01
    } else if s.contains("US30") || s.contains("NAS") || s.contains("US100") {
        1.0
    } else {
        0.0001
    }
}

fn min_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

fn max_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

pub struct ChoonScalp {
    pip: f64,
    /// `_DailyState`: trades per symbol and server day (its pips stay 0: trades are recorded without them).
    daily: Daily,
}

impl ChoonScalp {
    pub fn new(symbol: &str) -> ChoonScalp {
        ChoonScalp { pip: pip_size(symbol), daily: Daily::default() }
    }
}

impl Strategy for ChoonScalp {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1, Tf::M5, Tf::H4]
    }

    // `reset_strategy_daily_state` leaves `_DailyState` alone; a simulation starts with it empty.
    fn reset_daily_state(&mut self) {}

    fn analyze(&mut self, v: &View) -> Signal {
        let (h1, m5) = (&v.frames[0], &v.frames[1]);
        assert!(h1.len() >= 25 && m5.len() >= 25, "missing_runtime_inputs keeps windows full");
        let pip = self.pip;
        let t = v.m15.bars.t[v.j];
        let day = clock::server_day(t);
        if self.daily.count(day) >= MAX_DAILY_TRADES {
            return Signal::hold(0.0);
        }
        let minutes = t.rem_euclid(86_400) / 60;
        if !((540..810).contains(&minutes) || (840..1110).contains(&minutes)) {
            return Signal::hold(0.0);
        }

        // Step 1: H1 EMA20 bias.
        let close_h1 = *h1.close().last().unwrap();
        let side = if close_h1 > ewm_last(h1.close(), com_from_span(20.0)) { Side::Buy } else { Side::Sell };

        // Step 2: 5-bar H1 swings of the last 50 bars and round numbers every 100 pips, sorted, duplicates out.
        let k = h1.len().saturating_sub(50);
        let (hh, hl) = (&h1.high()[k..], &h1.low()[k..]);
        let (si, sj) = swing_indices(hh, hl, 5);
        let step = pip * 100.0;
        let base = (close_h1 / step).round_ties_even() * step;
        let mut levels: Vec<f64> = si.iter().map(|&i| hh[i]).chain(sj.iter().map(|&i| hl[i])).collect();
        levels.extend((-3..=3).map(|i| base + step * i as f64));
        levels.sort_by(|a, b| a.partial_cmp(b).unwrap());
        levels.dedup();
        let tol = pip * SR_TOL_PIPS;
        let current = v.m15.bars.close[v.j];
        let nearest = match levels.iter().find(|&&l| (current - l).abs() <= tol) {
            Some(&l) => l,
            None => {
                let mut best = levels[0];
                for &l in &levels[1..] {
                    if (l - current).abs() < (best - current).abs() {
                        best = l;
                    }
                }
                if (current - best).abs() > tol * 3.0 {
                    return Signal::hold(15.0);
                }
                best
            }
        };

        // Step 3: M5 Bollinger (20, 2) touch and a 12-bar RSI divergence.
        let c5 = m5.close();
        let n = c5.len();
        let (mid, sd) = (rolling_mean(c5, 20)[n - 1], rolling_std(c5, 20)[n - 1]);
        let (bb_up, bb_lo) = (mid + 2.0 * sd, mid - 2.0 * sd);
        let v_close = c5[n - 1];
        let bb_touch = match side {
            Side::Sell => v_close >= bb_up * 0.999,
            Side::Buy => v_close <= bb_lo * 1.001,
        };
        let r = rsi(c5, com_from_alpha(1.0 / 14.0));
        let (p, r) = (&c5[n - 12..], &r[n - 12..]);
        let rsi_div = match side {
            Side::Buy => min_of(&p[6..]) < min_of(&p[..6]) && min_of(&r[6..]) > min_of(&r[..6]) + 1.0,
            Side::Sell => max_of(&p[6..]) > max_of(&p[..6]) && max_of(&r[6..]) < max_of(&r[..6]) - 1.0,
        };
        if !bb_touch {
            return Signal::hold(25.0);
        }
        if !rsi_div {
            return Signal::hold(35.0);
        }

        // Step 4: the last M5 candle closing the trade's way.
        let body = c5[n - 1] - m5.open()[n - 1];
        let bounce = match side {
            Side::Buy => body > 0.0,
            Side::Sell => body < 0.0,
        };
        let (sl_dist, tp_dist) = (pip * SL_PIPS, pip * TP_PIPS);
        let (sl, tp) = match side {
            Side::Buy => (current - sl_dist, current + tp_dist),
            Side::Sell => (current + sl_dist, current - tp_dist),
        };
        let confidence = 55.0
            + 10.0
            + 10.0
            + if bounce { 10.0 } else { 0.0 }
            + if (current - nearest).abs() < tol { 5.0 } else { 0.0 };
        let confidence = pyfloat::round(pyfloat::min(confidence, 95.0), 1);
        if confidence < MIN_CONFIDENCE {
            return Signal::hold(confidence);
        }
        self.daily.increment(day);
        Signal { entry: Some(v.m15.bars.close[v.j]), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

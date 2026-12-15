//! JUAN_SWING_FIB (D1 SMA200 bias, H4 swing 61.8 % retracement, H1 sweep, M15 break of structure):
//! backend/strategies/implementations/juan_swing_fib_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::rolling_mean;
use crate::pyfloat;

const FIB_ZONE_TOL: f64 = 0.003;
const MIN_RR: f64 = 2.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;

/// `_swing_points`' scan: rows at least as high (low) as the `lb` rows on each side, in order: (highs, lows).
/// PEPIJN_PYRAMID's `_swing_points` returns these rows.
pub(super) fn swing_indices(high: &[f64], low: &[f64], lb: usize) -> (Vec<usize>, Vec<usize>) {
    let (mut highs, mut lows) = (Vec::new(), Vec::new());
    for i in lb..high.len().saturating_sub(lb) {
        let around = |j: usize| [i - j, i + j];
        if (1..=lb).flat_map(around).all(|k| high[i] >= high[k]) {
            highs.push(i);
        }
        if (1..=lb).flat_map(around).all(|k| low[i] <= low[k]) {
            lows.push(i);
        }
    }
    (highs, lows)
}

/// `_swing_points`: their prices. PAUL_COT's `_swing_h_l` is the same scan.
pub(super) fn swing_points(high: &[f64], low: &[f64], lb: usize) -> (Vec<f64>, Vec<f64>) {
    let (hi, lo) = swing_indices(high, low, lb);
    (hi.iter().map(|&i| high[i]).collect(), lo.iter().map(|&i| low[i]).collect())
}

/// `_equal_hl_swept`: one of the last 10 bars wicked beyond the level by more than `tol` and closed back.
fn swept(high: &[f64], low: &[f64], close: &[f64], level: f64, tol: f64) -> bool {
    let n = close.len();
    if n < 5 {
        return false;
    }
    let first = n.saturating_sub(10);
    (first + 1..n).any(|i| (low[i] < level - tol && close[i] > level) || (high[i] > level + tol && close[i] < level))
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct JuanSwingFib {
    daily: Daily,
    fib_zone_tol: f64,
    fib_entry_level: f64,
    swing_lb: usize,
    sma_period: usize,
    sl_atr_buffer: f64,
    tp1_extension: f64,
    min_rr: f64,
    min_confidence: f64,
}

impl Default for JuanSwingFib {
    fn default() -> Self {
        JuanSwingFib {
            daily: Daily::default(),
            fib_zone_tol: FIB_ZONE_TOL,
            fib_entry_level: 0.618,
            swing_lb: 5,
            sma_period: 200,
            sl_atr_buffer: 0.5,
            tp1_extension: 0.5,
            min_rr: MIN_RR,
            min_confidence: 55.0,
        }
    }
}

impl Strategy for JuanSwingFib {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1, Tf::D1, Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "fib_zone_tol" => self.fib_zone_tol = v,
            "fib_entry_level" => self.fib_entry_level = v,
            "swing_lb" => self.swing_lb = whole(key, v)?,
            "sma_period" => self.sma_period = whole(key, v)?,
            "sl_atr_buffer" => self.sl_atr_buffer = v,
            "tp1_extension" => self.tp1_extension = v,
            "min_rr" => self.min_rr = v,
            "min_confidence" => self.min_confidence = v,
            _ => return Err(format!("{key}: not a tuning parameter of JUAN_SWING_FIB")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h1, d1, h4) = (&v.frames[0], &v.frames[1], &v.frames[2]);
        let t = v.m15.bars.t[v.j];
        if !(14..23).contains(&(t.rem_euclid(86_400) / 3600)) {
            return Signal::hold(0.0);
        }

        // Step 1: D1 has live's 309 bars here (>= 205), never the H4 or M15 fallback.
        assert!(d1.len() >= 205 && h4.len() >= 30 && h1.len() >= 10, "missing_runtime_inputs keeps windows full");
        let sma200 = *rolling_mean(d1.close(), self.sma_period).last().unwrap();
        if sma200.is_nan() {
            return Signal::hold(0.0);
        }
        let side = if *d1.close().last().unwrap() > sma200 { Side::Buy } else { Side::Sell };

        // Step 2: H4 swings of the last 60 bars.
        let k = h4.len().saturating_sub(60);
        let (highs, lows) = swing_points(&h4.high()[k..], &h4.low()[k..], self.swing_lb);
        if highs.is_empty() || lows.is_empty() {
            return Signal::hold(10.0);
        }
        let swing_hi = highs[highs.len().saturating_sub(5)..].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let swing_lo = lows[lows.len().saturating_sub(5)..].iter().copied().fold(f64::INFINITY, f64::min);
        if swing_hi <= swing_lo {
            return Signal::hold(10.0);
        }
        let rng = swing_hi - swing_lo;
        let (fib_618, fib_786) = match side {
            Side::Buy => (swing_hi - rng * self.fib_entry_level, swing_hi - rng * 0.786),
            Side::Sell => (swing_lo + rng * self.fib_entry_level, swing_lo + rng * 0.786),
        };

        // Step 3: price in the 61.8 % zone, or an H1 sweep of it.
        let current_price = v.m15.bars.close[v.j];
        let tol = fib_618.abs() * self.fib_zone_tol;
        let in_fib_zone = (current_price - fib_618).abs() < tol * 3.0;
        let eq_sweep = swept(h1.high(), h1.low(), h1.close(), fib_618, tol);
        if !in_fib_zone && !eq_sweep {
            return Signal::hold(20.0);
        }

        // Step 4: M15 break of structure over the last 30 bars (3-bar swings).
        let first = (v.j + 1).saturating_sub(30);
        let m15 = &v.m15.bars;
        let (bh, bl) = swing_points(&m15.high[first..=v.j], &m15.low[first..=v.j], 3);
        let bos = match side {
            Side::Buy => !bh.is_empty() && current_price > bh.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            Side::Sell => !bl.is_empty() && current_price < bl.iter().copied().fold(f64::INFINITY, f64::min),
        };

        // `_atr(df)` on the M15 prefix is the loader's atr column at j (same true range, same rolling sums).
        let atr = v.m15.atr[v.j];
        assert!(!atr.is_nan(), "the warm-up keeps the M15 atr defined");
        let entry = fib_618;
        let (sl, tp1) = match side {
            Side::Buy => {
                let sl = fib_786 - atr * self.sl_atr_buffer;
                (sl, swing_hi + (entry - sl).abs() * self.tp1_extension)
            }
            Side::Sell => {
                let sl = fib_786 + atr * self.sl_atr_buffer;
                (sl, swing_lo - (entry - sl).abs() * self.tp1_extension)
            }
        };
        if (entry - sl).abs() < 1e-9 {
            return Signal::hold(30.0);
        }
        let entry = current_price; // the order goes at market
        let geometry_ok = match side {
            Side::Buy => sl < entry && entry < tp1,
            Side::Sell => tp1 < entry && entry < sl,
        };
        if !geometry_ok {
            return Signal::hold(30.0);
        }
        let rr = (tp1 - entry).abs() / (entry - sl).abs();
        if rr < self.min_rr {
            return Signal::hold(30.0);
        }

        let confidence = 50.0
            + if eq_sweep { 15.0 } else { 0.0 }
            + if bos { 20.0 } else { 5.0 }
            + if in_fib_zone { 10.0 } else { 0.0 }
            + pyfloat::min(rr * 3.0, 15.0);
        let confidence = pyfloat::round(pyfloat::min(confidence, 95.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        let day = clock::server_day(t);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(entry), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp1) }
    }
}

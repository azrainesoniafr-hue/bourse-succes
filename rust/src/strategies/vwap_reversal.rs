//! VWAP_REVERSAL (touch of the day's VWAP +-2 sigma band, M5 rejection candle, target VWAP or the opposite 1 sigma):
//! backend/strategies/implementations/vwap_reversal_strategy.py, line for line.

use super::{ema_pullback::m5_reversal, whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

/// Across all symbols in the module; a simulation runs one symbol.
const MAX_DAILY: u32 = 3;
const MIN_CONFIDENCE: f64 = 60.0;
const MIN_RR: f64 = 2.0;

/// `SYMBOL_CONFIGS`, in its order (the prefix lookup depends on it): (key, pip, min_sl_pips).
const CONFIGS: &[(&str, f64, f64)] = &[
    ("EURUSD", 0.0001, 8.0),
    ("GBPUSD", 0.0001, 10.0),
    ("USDJPY", 0.01, 8.0),
    ("GBPJPY", 0.01, 18.0),
    ("XAUUSD", 0.1, 20.0),
    ("XAGUSD", 0.01, 15.0),
    ("US30.CASH", 1.0, 30.0),
    ("US30", 1.0, 30.0),
    ("US100.CASH", 1.0, 25.0),
    ("US100", 1.0, 25.0),
    ("AUDUSD", 0.0001, 8.0),
];

/// `_cfg`: exact key, else the first key whose 4 first letters start the symbol, else the default.
fn cfg(sym: &str) -> (f64, f64) {
    let found = CONFIGS.iter().find(|c| c.0 == sym).or_else(|| CONFIGS.iter().find(|c| sym.starts_with(&c.0[..4])));
    found.map_or((0.0001, 10.0), |c| (c.1, c.2))
}

/// `_compute_vwap_bands` on the M5 bars of the last bar's day: (vwap, sd). The bar range stands in for volume.
fn vwap_bands(m5: &Window) -> Option<(f64, f64)> {
    let t = &m5.frame.bars.t[m5.start..m5.end];
    let n = t.len();
    if n < 5 {
        return None;
    }
    // shortcut: its 300-bar trim is not ported, the window being live's 299 bars.
    let midnight = t[n - 1] - t[n - 1].rem_euclid(86_400);
    let first = t.partition_point(|&x| x < midnight);
    let (h, l, c) = (&m5.high()[first..], &m5.low()[first..], &m5.close()[first..]);
    let m = h.len();
    if m < 5 {
        return None;
    }
    let tp: Vec<f64> = (0..m).map(|i| (h[i] + l[i] + c[i]) / 3.0).collect();
    let range: Vec<f64> = (0..m).map(|i| h[i] - l[i]).collect();
    let mean_range = pairwise_sum(&range) / m as f64;
    let vol: Vec<f64> = range.iter().map(|&r| if r == 0.0 { mean_range } else { r }).collect();

    // cumsum is sequential (np.cumsum); the sums are pairwise (np.add.reduce).
    let (mut cum_tpv, mut cum_vol) = (0.0, 0.0);
    let mut weighted_sq = Vec::with_capacity(m);
    for i in 0..m {
        cum_tpv += tp[i] * vol[i];
        cum_vol += vol[i];
        let dev = tp[i] - cum_tpv / cum_vol;
        weighted_sq.push((dev * dev) * vol[i]);
    }
    let vwap = cum_tpv / cum_vol;
    let variance = pairwise_sum(&weighted_sq) / cum_vol;
    let sd = if variance > 0.0 {
        variance.sqrt()
    } else {
        pairwise_sum(&tp.iter().map(|&x| (x - vwap).abs()).collect::<Vec<_>>()) / m as f64
    };
    if sd <= 0.0 {
        return None;
    }
    Some((vwap, sd))
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's and the default's, so one value serves all symbols.
pub struct VwapReversal {
    symbol: String,
    daily: Daily,
    sigma_entry: f64,
    sigma_sl: f64,
    touch_tol: f64,
    min_rr: f64,
    min_confidence: f64,
    max_daily: u32,
    session_start: u32,
    session_end: u32,
}

impl VwapReversal {
    pub fn new(symbol: &str) -> VwapReversal {
        VwapReversal {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            sigma_entry: 2.0,
            sigma_sl: 2.5,
            touch_tol: 0.15,
            min_rr: MIN_RR,
            min_confidence: MIN_CONFIDENCE,
            max_daily: MAX_DAILY,
            session_start: 8,
            session_end: 21,
        }
    }
}

impl Strategy for VwapReversal {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "sigma_entry" => self.sigma_entry = v,
            "sigma_sl" => self.sigma_sl = v,
            "touch_tol" => self.touch_tol = v,
            "min_rr" => self.min_rr = v,
            "min_confidence" => self.min_confidence = v,
            "max_daily" => self.max_daily = whole(key, v)? as u32,
            "session_start" => self.session_start = whole(key, v)? as u32,
            "session_end" => self.session_end = whole(key, v)? as u32,
            _ => return Err(format!("{key}: not a tuning parameter of VWAP_INSTITUTIONAL_REVERSAL")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 20 {
            return Signal::hold(0.0);
        }
        if !(self.session_start..self.session_end).contains(&clock::hour(v.m15.bars.t[j])) {
            return Signal::hold(0.0);
        }
        if self.daily.count_in(v, "vwap_reversal") >= self.max_daily {
            return Signal::hold(0.0);
        }

        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let Some((vwap, sd)) = vwap_bands(m5) else { return Signal::hold(0.0) };
        let b = &v.m15.bars;
        let (entry, curr_hi, curr_lo) = (b.close[j], b.high[j], b.low[j]);
        let (sd2_upper, sd2_lower) = (vwap + self.sigma_entry * sd, vwap - self.sigma_entry * sd);

        let tol = sd * self.touch_tol;
        let side = if curr_hi >= sd2_upper - tol && entry <= sd2_upper + sd * 0.5 {
            Side::Sell
        } else if curr_lo <= sd2_lower + tol && entry >= sd2_lower - sd * 0.5 {
            Side::Buy
        } else {
            return Signal::hold(10.0);
        };

        // `_h4_bias` on the validator's ema_50 column (windows are 499 bars >= 55).
        let ema50 = h4.ema_last(&h4.frame.ema50, 50);
        let price = *h4.close().last().unwrap();
        let bias = if price > ema50 * 1.0005 {
            1
        } else if price < ema50 * 0.9995 {
            -1
        } else {
            0
        };
        let h4_bonus = match (bias, side) {
            (1, Side::Buy) | (-1, Side::Sell) => 12.0,
            (0, _) => 4.0,
            _ => -5.0,
        };
        // The M5 window is always there, so no candle means no trade.
        if !m5_reversal(m5, side, 0.8, 1.8, 1.0, 0.55) {
            return Signal::hold(30.0);
        }
        let rej_bonus = 16.0;

        let atr = v.m15.atr[j];
        let mut sl = match side {
            Side::Buy => (vwap - self.sigma_sl * sd) - atr * 0.1,
            Side::Sell => (vwap + self.sigma_sl * sd) + atr * 0.1,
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

        let min_rr = self.min_rr;
        let tp = match side {
            Side::Buy => {
                let opposite = vwap + sd;
                if opposite > entry && (opposite - entry).abs() / sl_dist >= min_rr {
                    opposite
                } else if vwap > entry && (vwap - entry).abs() / sl_dist >= min_rr * 0.8 {
                    vwap
                } else {
                    entry + sl_dist * min_rr
                }
            }
            Side::Sell => {
                let opposite = vwap - sd;
                if opposite < entry && (opposite - entry).abs() / sl_dist >= min_rr {
                    opposite
                } else if vwap < entry && (vwap - entry).abs() / sl_dist >= min_rr * 0.8 {
                    vwap
                } else {
                    entry - sl_dist * min_rr
                }
            }
        };
        let rr = if sl_dist > 0.0 { (tp - entry).abs() / sl_dist } else { min_rr };

        let rr_bonus = pyfloat::min((rr - min_rr) * 6.0, 10.0);
        let confidence = pyfloat::round(pyfloat::min(44.0 + rej_bonus + h4_bonus + rr_bonus, 93.0), 1);
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        self.daily.increment_in(v, "vwap_reversal");
        Signal {
            entry: Some(v.m15.bars.close[v.j]),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

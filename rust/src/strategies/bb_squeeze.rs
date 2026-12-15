//! BB_SQUEEZE_SCALPING (M5 Bollinger squeeze then expansion, H4 volatility regime and EMA20):
//! backend/strategies/implementations/gamma_scalping_strategy.py and volatility_regime_filter.py, line for line.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_alpha, com_from_span, ewm_last, pairwise_sum, rolling_mean, rolling_std, rsi, true_range};
use crate::pyfloat;

const MAX_DAILY: u32 = 5;
const SUPPORTED: &[&str] = &[
    "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash",
];
const SQUEEZE_RATIO: f64 = 0.65;
const EXPANSION_RATIO: f64 = 1.04;
const SL_ATR_MULT: f64 = 0.5;
const TP_ATR_MULT: f64 = 1.5;
const MIN_CONF: f64 = 52.0;
const BB_PERIOD: usize = 20;
const BB_STD: f64 = 2.0;
const SQUEEZE_LOOKBACK: usize = 20;

/// `get_regime_multiplier`: last H4 ATR(14) against the mean of its last 100 values.
fn regime_multiplier(h: &[f64], l: &[f64], c: &[f64]) -> f64 {
    if c.len() < 20 {
        return 1.0;
    }
    let atr = rolling_mean(&true_range(h, l, c), 14);
    let current = *atr.last().unwrap();
    if current.is_nan() {
        return 1.0;
    }
    let defined: Vec<f64> = atr.iter().copied().filter(|v| !v.is_nan()).collect();
    let lookback = defined.len().min(100);
    let mean = pairwise_sum(&defined[defined.len() - lookback..]) / lookback as f64;
    if mean < 1e-10 {
        return 1.0;
    }
    let ratio = current / mean;
    if ratio > 1.5 {
        0.50
    } else if ratio < 0.70 {
        1.25
    } else {
        1.00
    }
}

fn min_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

/// The class constants are fields: the lab's tuning (tune_params.json) sets them.
pub struct BbSqueeze {
    supported: bool,
    daily: Daily,
    squeeze_ratio: f64,
    expansion_ratio: f64,
    sl_atr_mult: f64,
    tp_atr_mult: f64,
    bb_period: usize,
    bb_std: f64,
    squeeze_lookback: usize,
    min_conf: f64,
}

impl BbSqueeze {
    pub fn new(symbol: &str) -> BbSqueeze {
        let up = symbol.to_uppercase();
        let head: String = up.chars().take(4).collect();
        let supported = SUPPORTED.iter().any(|s| up.starts_with(&s.to_uppercase()) || s.to_uppercase().starts_with(&head));
        BbSqueeze {
            supported,
            daily: Daily::default(),
            squeeze_ratio: SQUEEZE_RATIO,
            expansion_ratio: EXPANSION_RATIO,
            sl_atr_mult: SL_ATR_MULT,
            tp_atr_mult: TP_ATR_MULT,
            bb_period: BB_PERIOD,
            bb_std: BB_STD,
            squeeze_lookback: SQUEEZE_LOOKBACK,
            min_conf: MIN_CONF,
        }
    }
}

impl Strategy for BbSqueeze {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "squeeze_ratio" => self.squeeze_ratio = v,
            "expansion_ratio" => self.expansion_ratio = v,
            "sl_atr_mult" => self.sl_atr_mult = v,
            "tp_atr_mult" => self.tp_atr_mult = v,
            "bb_period" => self.bb_period = whole(key, v)?,
            "bb_std" => self.bb_std = v,
            "squeeze_lookback" => self.squeeze_lookback = whole(key, v)?,
            "min_conf" => self.min_conf = v,
            _ => return Err(format!("{key}: not a tuning parameter of BB_SQUEEZE_SCALPING")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let day = clock::server_day(v.m15.bars.t[v.j]);
        if self.daily.count(day) >= MAX_DAILY || !self.supported {
            return Signal::hold(0.0);
        }
        let mult = regime_multiplier(h4.high(), h4.low(), h4.close());
        if mult > 1.10 {
            return Signal::hold(10.0);
        }
        let (period, k, lb) = (self.bb_period, self.bb_std, self.squeeze_lookback);
        assert!(m5.len() >= period + lb + 5, "missing_runtime_inputs keeps the M5 window at 299 bars, its working frame");

        let close = m5.close();
        let n = close.len();
        let atr = *rolling_mean(&true_range(m5.high(), m5.low(), close), 14).last().unwrap(); // on the window
        assert!(!atr.is_nan(), "299 M5 bars keep the rolling ATR defined");
        let (mid, sd) = (rolling_mean(close, period), rolling_std(close, period));
        let width: Vec<f64> = mid.iter().zip(&sd).map(|(m, s)| (m + k * s) - (m - k * s)).collect();
        let width_mean = pairwise_sum(&width[n - (lb + 5)..n - 5]) / lb as f64;
        let current_width = width[n - 1];
        let min_width = min_of(&width[n - (lb + 1)..n - 1]);
        if !(min_width < width_mean * self.squeeze_ratio) {
            return Signal::hold(20.0);
        }
        let depth = (width_mean - min_width) / (width_mean + 1e-10);
        if !(current_width > width[n - 2] * self.expansion_ratio) {
            return Signal::hold(28.0);
        }

        let c = close[n - 1];
        let rsi_now = *rsi(close, com_from_alpha(1.0 / 14.0)).last().unwrap();
        let (side, sl, tp) = if c >= mid[n - 1] && rsi_now > 48.0 {
            (Side::Buy, c - atr * self.sl_atr_mult, c + atr * self.tp_atr_mult)
        } else if c < mid[n - 1] && rsi_now < 52.0 {
            (Side::Sell, c + atr * self.sl_atr_mult, c - atr * self.tp_atr_mult)
        } else {
            return Signal::hold(32.0);
        };

        let mut h4_bonus = 0.0;
        if h4.len() >= 22 {
            let h4_close = *h4.close().last().unwrap();
            let ema20 = ewm_last(h4.close(), com_from_span(20.0));
            if (side == Side::Buy && h4_close > ema20) || (side == Side::Sell && h4_close < ema20) {
                h4_bonus = 12.0;
            }
        }
        let high_vol_bonus = if mult <= 0.5 { 8.0 } else { 0.0 };
        // Python adds the float squeeze term first: kept in that order.
        let confidence = 40.0 + pyfloat::min(depth * 40.0, 18.0) + h4_bonus + high_vol_bonus + 5.0;
        let confidence = pyfloat::round(pyfloat::min(confidence, 92.0), 1);
        if confidence < self.min_conf {
            return Signal::hold(confidence);
        }
        self.daily.increment(day);
        Signal { entry: Some(c), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

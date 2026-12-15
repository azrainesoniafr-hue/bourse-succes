//! TRIPLE_RSI_MEAN_REVERSION (long when RSI2 < 10, RSI4 < 30, RSI14 < 45 above SMA200, daily bars):
//! backend/strategies/implementations/triple_rsi_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::{com_from_alpha, rolling_mean, rsi, true_range};
use crate::pyfloat;

const RSI2_THRESH: f64 = 10.0;
const RSI4_THRESH: f64 = 30.0;
const RSI14_THRESH: f64 = 45.0;
const SMA_PERIOD: usize = 200;
const ATR_PERIOD: usize = 14;
const SL_ATR_MULT: f64 = 2.0;
const MIN_RR: f64 = 2.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 1;

/// Last values on the bars handed over: (sma200, rsi2, rsi4, rsi14, atr14, close).
fn last_values(w: &Window, sma_period: usize) -> [f64; 6] {
    let close = w.close();
    let rsi_last = |period: f64| *rsi(close, com_from_alpha(1.0 / period)).last().unwrap();
    [
        *rolling_mean(close, sma_period).last().unwrap(),
        rsi_last(2.0),
        rsi_last(4.0),
        rsi_last(14.0),
        *rolling_mean(&true_range(w.high(), w.low(), close), ATR_PERIOD).last().unwrap(),
        *close.last().unwrap(),
    ]
}

/// The class constants are fields: the lab's tuning (tune_params.json) sets them.
pub struct TripleRsi {
    daily: Daily,
    /// The daily bars change once a day: their values, keyed on the window, instead of recomputing at every M15 bar.
    cache: Option<((usize, usize), [f64; 6])>,
    rsi2_thresh: f64,
    rsi4_thresh: f64,
    rsi14_thresh: f64,
    sma_period: usize,
    sl_atr_mult: f64,
    min_rr: f64,
}

impl Default for TripleRsi {
    fn default() -> Self {
        TripleRsi {
            daily: Daily::default(),
            cache: None,
            rsi2_thresh: RSI2_THRESH,
            rsi4_thresh: RSI4_THRESH,
            rsi14_thresh: RSI14_THRESH,
            sma_period: SMA_PERIOD,
            sl_atr_mult: SL_ATR_MULT,
            min_rr: MIN_RR,
        }
    }
}

impl Strategy for TripleRsi {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::D1, Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "rsi2_thresh" => self.rsi2_thresh = v,
            "rsi4_thresh" => self.rsi4_thresh = v,
            "rsi14_thresh" => self.rsi14_thresh = v,
            "sma_period" => self.sma_period = whole(key, v)?,
            "sl_atr_mult" => self.sl_atr_mult = v,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of TRIPLE_RSI_MEAN_REVERSION")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        // It prefers D1 when 210+ bars; the simulation never asks with fewer than live's 309.
        let d1 = &v.frames[0];
        assert!(d1.len() >= 210, "missing_runtime_inputs keeps windows full");
        let key = (d1.start, d1.end);
        let [sma200, rsi2, rsi4, rsi14, atr, entry] = match self.cache {
            _ if v.live.is_some() => last_values(d1, self.sma_period), // live's window keeps (0, 309) while its bars move
            Some((k, vals)) if k == key => vals,
            _ => {
                let vals = last_values(d1, self.sma_period);
                self.cache = Some((key, vals));
                vals
            }
        };
        let met = [entry > sma200, rsi14 < self.rsi14_thresh, rsi4 < self.rsi4_thresh, rsi2 < self.rsi2_thresh];
        let n_met = met.iter().filter(|&&m| m).count();
        if n_met < met.len() {
            return Signal::hold(pyfloat::round(n_met as f64 * 22.0, 1));
        }
        let sl = entry - self.sl_atr_mult * atr;
        let tp = entry + (entry - sl).abs() * self.min_rr;
        let confidence = pyfloat::min(
            60.0 + (self.rsi2_thresh - rsi2) * 2.0 + (self.rsi4_thresh - rsi4) * 0.5 + (self.rsi14_thresh - rsi14) * 0.4,
            100.0,
        );

        let day = clock::server_day(v.m15.bars.t[v.j]);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal {
            entry: Some(entry),
            side: Some(Side::Buy),
            confidence: pyfloat::round(confidence, 1),
            stop_loss: Some(sl),
            take_profit: Some(tp),
        }
    }
}

//! TRIPLE_RSI_MEAN_REVERSION (long when RSI2 < 10, RSI4 < 30, RSI14 < 45 above SMA200, daily bars):
//! backend/strategies/implementations/triple_rsi_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{Daily, Side, Signal, Strategy, Tf, View, Window};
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
fn last_values(w: &Window) -> [f64; 6] {
    let close = w.close();
    let rsi_last = |period: f64| *rsi(close, com_from_alpha(1.0 / period)).last().unwrap();
    [
        *rolling_mean(close, SMA_PERIOD).last().unwrap(),
        rsi_last(2.0),
        rsi_last(4.0),
        rsi_last(14.0),
        *rolling_mean(&true_range(w.high(), w.low(), close), ATR_PERIOD).last().unwrap(),
        *close.last().unwrap(),
    ]
}

#[derive(Default)]
pub struct TripleRsi {
    daily: Daily,
    /// The daily bars change once a day: their values, keyed on the window, instead of recomputing at every M15 bar.
    cache: Option<((usize, usize), [f64; 6])>,
}

impl Strategy for TripleRsi {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::D1, Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        // It prefers D1 when 210+ bars; the simulation never asks with fewer than live's 309.
        let d1 = &v.frames[0];
        assert!(d1.len() >= 210, "missing_runtime_inputs keeps windows full");
        let key = (d1.start, d1.end);
        let [sma200, rsi2, rsi4, rsi14, atr, entry] = match self.cache {
            _ if v.live.is_some() => last_values(d1), // live's window keeps (0, 309) while its bars move
            Some((k, vals)) if k == key => vals,
            _ => {
                let vals = last_values(d1);
                self.cache = Some((key, vals));
                vals
            }
        };
        let met = [entry > sma200, rsi14 < RSI14_THRESH, rsi4 < RSI4_THRESH, rsi2 < RSI2_THRESH];
        let n_met = met.iter().filter(|&&m| m).count();
        if n_met < met.len() {
            return Signal::hold(pyfloat::round(n_met as f64 * 22.0, 1));
        }
        let sl = entry - SL_ATR_MULT * atr;
        let tp = entry + (entry - sl).abs() * MIN_RR;
        let confidence = pyfloat::min(
            60.0 + (RSI2_THRESH - rsi2) * 2.0 + (RSI4_THRESH - rsi4) * 0.5 + (RSI14_THRESH - rsi14) * 0.4,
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

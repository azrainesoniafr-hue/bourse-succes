//! STATISTICAL_ARBITRAGE (rolling z-score of each H1 return against the basket's mean return):
//! backend/strategies/implementations/stat_arb_strategy.py, line for line, with BaseStrategy's daily cap.
//! The basket is all 11 symbols of the spec, whatever the symbol's own basket (`basket_members` is unused in Python).

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::{pairwise_sum, rolling_mean, rolling_mean_min, rolling_std_min, true_range};
use crate::pyfloat;

/// `_RUNTIME_SPECS["STATISTICAL_ARBITRAGE"]["basket"]["symbols"]`, also `ALL_BASKET_SYMBOLS`.
const BASKET: &[&str] = &[
    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "US100.cash", "US30.cash",
];
const Z_ENTRY: f64 = 2.0;
const CORR_WINDOW: usize = 20;
const MIN_CONF: f64 = 55.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;

/// `_basket_for`: is the symbol in a basket (equal, or one 6-letter prefix of the other)?
/// Python bug kept: it compares the upper-cased symbol with mixed-case names, so US30.cash is in none.
fn in_basket(symbol: &str) -> bool {
    let up = symbol.to_uppercase();
    let head = |s: &str| s.chars().take(6).collect::<String>();
    BASKET.iter().any(|m| up == *m || up.starts_with(&head(m)) || m.starts_with(&head(&up)))
}

/// `pct_change()` of the window's closes, stamped with its bar times (the first bar has none).
fn returns<'a>(w: &Window<'a>) -> (&'a [i64], Vec<f64>) {
    let c = w.close();
    let t = &w.frame.bars.t[w.start..w.end];
    (&t[1..], (1..c.len()).map(|i| c[i] / c[i - 1] - 1.0).collect())
}

/// `_compute_zscores`: the rows every symbol has (`DataFrame(...).dropna()`), each column's spread to the row
/// mean (summed left to right, as pandas does across columns), z of its last value against `window` rows (60, min 20).
fn z_scores(series: &[(&[i64], Vec<f64>)], window: usize) -> Option<Vec<f64>> {
    let (t0, _) = &series[0];
    let mut rows: Vec<Vec<f64>> = Vec::new();
    'time: for (p, &t) in t0.iter().enumerate() {
        let mut row = Vec::with_capacity(series.len());
        for (k, (ts, r)) in series.iter().enumerate() {
            if k == 0 {
                row.push(series[0].1[p]);
                continue;
            }
            match ts.binary_search(&t) {
                Ok(q) => row.push(r[q]),
                Err(_) => continue 'time,
            }
        }
        rows.push(row);
    }
    if rows.len() < CORR_WINDOW + 2 {
        return None;
    }
    let ncol = series.len();
    let mean: Vec<f64> = rows.iter().map(|r| r[1..].iter().fold(r[0], |s, &x| s + x) / ncol as f64).collect();
    Some(
        (0..ncol)
            .map(|k| {
                let spread: Vec<f64> = rows.iter().zip(&mean).map(|(r, m)| r[k] - m).collect();
                let (rm, rs) = (rolling_mean_min(&spread, window, 20), rolling_std_min(&spread, window, 20));
                let last = spread.len() - 1;
                let sd = if rs[last] == 0.0 { f64::NAN } else { rs[last] };
                let z = (spread[last] - rm[last]) / sd;
                if z.is_nan() { 0.0 } else { z }
            })
            .collect(),
    )
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct StatArb {
    symbol: String,
    daily: Daily,
    z_entry: f64,
    z_window: usize,
    sl_atr_mult: f64,
    tp_atr_mult: f64,
    max_signals_per_day: u32,
}

impl StatArb {
    pub fn new(symbol: &str) -> StatArb {
        StatArb {
            symbol: symbol.to_string(),
            daily: Daily::default(),
            z_entry: Z_ENTRY,
            z_window: 60,
            sl_atr_mult: 1.5,
            tp_atr_mult: 3.0,
            max_signals_per_day: MAX_SIGNALS_PER_DAY,
        }
    }
}

impl Strategy for StatArb {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1]
    }

    fn others(&self) -> Option<(Tf, Vec<String>)> {
        Some((Tf::H1, BASKET.iter().filter(|&&s| s != self.symbol).map(|s| s.to_string()).collect()))
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "z_entry" => self.z_entry = v,
            "z_window" => self.z_window = whole(key, v)?,
            "sl_atr_mult" => self.sl_atr_mult = v,
            "tp_atr_mult" => self.tp_atr_mult = v,
            "max_signals_per_day" => self.max_signals_per_day = whole(key, v)? as u32,
            _ => return Err(format!("{key}: not a tuning parameter of STATISTICAL_ARBITRAGE")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        if !in_basket(&self.symbol) {
            return Signal::hold(0.0);
        }
        let h1 = &v.frames[0];
        // missing_runtime_inputs keeps every H1 window at 259 bars: all kept, own series last.
        assert!(h1.len() >= CORR_WINDOW + 5 && v.others.iter().all(|o| o.1.len() >= CORR_WINDOW + 5));
        let mut series: Vec<(&[i64], Vec<f64>)> = v.others.iter().map(|o| returns(&o.1)).collect();
        series.push(returns(h1));
        let Some(z) = z_scores(&series, self.z_window) else { return Signal::hold(0.0) };
        let z_now = *z.last().unwrap();
        let abs_z: Vec<f64> = z.iter().map(|x| x.abs()).collect();
        let basket_mean_abs_z = pairwise_sum(&abs_z) / abs_z.len() as f64;
        if z_now.abs() < self.z_entry {
            return Signal::hold(pyfloat::max(0.0, z_now.abs() / self.z_entry * 30.0));
        }

        let entry = v.m15.bars.close[v.j];
        let atr = *rolling_mean(&true_range(h1.high(), h1.low(), h1.close()), 14).last().unwrap();
        assert!(!atr.is_nan(), "259 H1 bars keep the 14-bar mean defined");
        let (side, sl, tp) = if z_now > 0.0 {
            (Side::Sell, entry + atr * self.sl_atr_mult, entry - atr * self.tp_atr_mult)
        } else {
            (Side::Buy, entry - atr * self.sl_atr_mult, entry + atr * self.tp_atr_mult)
        };
        let z_strength_bonus = pyfloat::min(z_now.abs() * 12.0, 30.0);
        let basket_conf_bonus = pyfloat::min(basket_mean_abs_z * 5.0, 10.0);
        let multi_sym_bonus = if z.len() >= 3 { 5.0 } else { 0.0 };
        let confidence =
            pyfloat::round(pyfloat::min(40.0 + z_strength_bonus + basket_conf_bonus + multi_sym_bonus, 92.0), 1);
        if confidence < MIN_CONF {
            return Signal::hold(confidence);
        }
        let day = clock::server_day(v.m15.bars.t[v.j]);
        if self.daily.count(day) >= self.max_signals_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(v.m15.bars.close[v.j]), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

#[cfg(test)]
mod tests {
    use super::in_basket;

    #[test]
    fn basket_membership_follows_the_prefix_rule() {
        for s in ["EURUSD", "US100.cash", "XAGUSD"] {
            assert!(in_basket(s), "{s}");
        }
        // US30.cash too, as Python's `_basket_for` gives (checked in the image): "US30.CASH" != "US30.cash".
        for s in ["US30.cash", "BTCUSD", "US500.cash", "USDCAD", "AUDJPY", "UKOIL.cash"] {
            assert!(!in_basket(s), "{s}");
        }
    }
}

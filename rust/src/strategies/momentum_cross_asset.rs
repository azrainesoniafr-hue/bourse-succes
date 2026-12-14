//! MOMENTUM_CROSS_ASSET (12-1 month momentum ranking of a D1 basket, first weekday of the month at 01:00):
//! backend/strategies/implementations/momentum_cross_asset_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::pyfloat;
use chrono::{DateTime, Datelike, Timelike};

/// `_RUNTIME_SPECS["MOMENTUM_CROSS_ASSET"]["basket"]["symbols"]`.
const BASKET: &[&str] = &[
    "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAUUSD", "XAGUSD", "US100.cash", "US30.cash",
];
const MOMENTUM_DAYS: usize = 252;
const SKIP_DAYS: usize = 21;
const REBALANCE_HOUR: u32 = 1;
const MIN_DAYS: usize = 80;
const SL_PCT: f64 = 0.03;
const TP_PCT: f64 = 0.09;
const MIN_CONF: f64 = 50.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 1;

/// `_momentum_score`: close 21 bars back against close 252 bars back.
fn score(close: &[f64]) -> Option<f64> {
    let n = close.len();
    if n < MIN_DAYS {
        return None;
    }
    let p_ref = close[n - MOMENTUM_DAYS.min(n - 1)];
    let p_cur = close[n - SKIP_DAYS.min(n - 1)];
    if p_ref <= 0.0 {
        return None;
    }
    Some((p_cur - p_ref) / p_ref)
}

pub struct MomentumCrossAsset {
    symbol: String,
    daily: Daily,
}

impl MomentumCrossAsset {
    pub fn new(symbol: &str) -> MomentumCrossAsset {
        MomentumCrossAsset { symbol: symbol.to_string(), daily: Daily::default() }
    }
}

impl Strategy for MomentumCrossAsset {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::D1]
    }

    fn others(&self) -> Option<(Tf, Vec<String>)> {
        Some((Tf::D1, BASKET.iter().filter(|&&s| s != self.symbol).map(|s| s.to_string()).collect()))
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let t = v.m15.bars.t[v.j];
        let now = DateTime::from_timestamp(t, 0).unwrap().naive_utc();
        let first = now.with_day(1).unwrap().weekday().num_days_from_monday();
        let first_weekday = 1 + match first {
            5 => 2,
            6 => 1,
            _ => 0,
        };
        if now.day() != first_weekday {
            return Signal::hold(5.0);
        }
        // A daily bar carries hour 0 (the backtest page's D1): two gaps of a day or more waive the hour.
        let bt = &v.m15.bars.t;
        let daily_bars = v.j >= 2 && (bt[v.j] - bt[v.j - 1]).min(bt[v.j - 1] - bt[v.j - 2]) >= clock::D1;
        if now.hour() != REBALANCE_HOUR && !daily_bars {
            return Signal::hold(5.0);
        }
        // last_rebalance_date: live's month for this symbol, None in a simulation.
        let month = format!("{}-{:02}", now.year(), now.month());
        if v.live.and_then(|l| l.last_rebalance) == Some(month.as_str()) {
            return Signal::hold(5.0);
        }

        // Own D1 bars first, then the basket's, in the dict's order: the ranking's ties keep it.
        let d1 = &v.frames[0];
        assert!(d1.len() >= MIN_DAYS, "missing_runtime_inputs keeps the D1 window at 309 bars");
        let mut data: Vec<(&str, &[f64])> = vec![(self.symbol.as_str(), d1.close())];
        data.extend(v.others.iter().filter(|o| o.1.len() >= MIN_DAYS).map(|o| (o.0, o.1.close())));
        if data.len() < 3 {
            return Signal::hold(10.0);
        }
        let scores: Vec<(&str, f64)> = data.iter().filter_map(|(s, c)| score(c).map(|x| (*s, x))).collect();
        let Some(&(_, own)) = scores.iter().find(|s| s.0 == self.symbol) else { return Signal::hold(0.0) };
        if scores.len() < 3 {
            return Signal::hold(0.0);
        }
        let mut sorted = scores.clone();
        sorted.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap()); // stable, as Python's sorted
        let total = sorted.len();
        let rank = sorted.iter().position(|s| s.0 == self.symbol).unwrap() + 1;
        let in_long = rank > total - 2;
        let in_short = rank <= 2;

        let entry = v.m15.bars.close[v.j];
        if in_long && in_short {
            return Signal::hold(20.0);
        }
        let (side, sl, tp) = if in_long {
            (Side::Buy, entry * (1.0 - SL_PCT), entry * (1.0 + TP_PCT))
        } else if in_short {
            (Side::Sell, entry * (1.0 + SL_PCT), entry * (1.0 - TP_PCT))
        } else {
            return Signal::hold(20.0);
        };
        let share = rank as f64 / total as f64;
        let rank_extreme = if side == Side::Buy { share } else { 1.0 - share };
        let score_bonus = pyfloat::min(own.abs() * 100.0, 20.0);
        let data_bonus = ((scores.len() as i64 - 3) * 3).min(9) as f64;
        let confidence = pyfloat::round(pyfloat::min(45.0 + rank_extreme * 35.0 + score_bonus + data_bonus, 92.0), 1);
        if confidence < MIN_CONF {
            return Signal::hold(confidence);
        }
        let day = clock::server_day(t);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(entry), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

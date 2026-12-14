//! LONDON_BREAKOUT_XAU (breakout of the 03:00-08:00 gold range, closed the same day):
//! backend/strategies/implementations/london_breakout_xau_strategy.py, line for line, with the break-even and
//! time exits its signal carries in its metadata.

use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::{clock, pyfloat};
use chrono::{Datelike, NaiveTime, Timelike};

const RANGE_START_HOUR: u32 = 3;
const ENTRY_START_HOUR: u32 = 8;
const ENTRY_END_HOUR: u32 = 21;
const MIN_RANGE_BARS: usize = 16;
const MIN_RANGE_PCT: f64 = 0.003;
const MAX_RANGE_PCT: f64 = 0.016;
const BREAKOUT_BUFFER: f64 = 0.2;
const MAX_STOP_PCT: f64 = 0.006;
const RR: f64 = 2.5;
const BREAKEVEN_R: f64 = 1.5;
const MAX_DAILY: u32 = 1;

#[derive(Default)]
pub struct LondonBreakoutXau {
    daily: Daily,
    /// `exit_server_time` of the last signal
    exit_at: Option<i64>,
}

impl Strategy for LondonBreakoutXau {
    fn frames(&self) -> &'static [Tf] {
        &[]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (Some(BREAKEVEN_R), self.exit_at)
    }

    fn analyze(&mut self, v: &View) -> Signal {
        if !v.symbol.to_uppercase().contains("XAU") {
            return Signal::hold(0.0);
        }
        let b = &v.m15.bars;
        let bar = clock::naive(b.t[v.j]);
        if bar.weekday().num_days_from_monday() >= 5 || !(ENTRY_START_HOUR..ENTRY_END_HOUR).contains(&bar.hour()) {
            return Signal::hold(0.0);
        }
        if self.daily.count(bar.date()) >= MAX_DAILY {
            return Signal::hold(0.0);
        }
        // tail = df.iloc[-80:]: 20 hours, back past 03:00 from the last entry bar
        let (mut high, mut low, mut rows) = (f64::NEG_INFINITY, f64::INFINITY, 0);
        for k in (v.j + 1).saturating_sub(80)..=v.j {
            let t = clock::naive(b.t[k]);
            if t.date() == bar.date() && (RANGE_START_HOUR..ENTRY_START_HOUR).contains(&t.hour()) {
                high = high.max(b.high[k]);
                low = low.min(b.low[k]);
                rows += 1;
            }
        }
        if rows < MIN_RANGE_BARS {
            return Signal::hold(0.0);
        }
        let close = b.close[v.j];
        if !(MIN_RANGE_PCT..=MAX_RANGE_PCT).contains(&((high - low) / close)) {
            return Signal::hold(0.0);
        }
        let buying = close > high + BREAKOUT_BUFFER;
        if !buying && !(close < low - BREAKOUT_BUFFER) {
            return Signal::hold(0.0);
        }
        let risk = pyfloat::min((close - if buying { low } else { high }).abs(), MAX_STOP_PCT * close);
        self.daily.increment(bar.date());
        let exit = bar.date().and_time(NaiveTime::from_hms_opt(21, 15, 0).unwrap());
        self.exit_at = Some(exit.and_utc().timestamp());
        Signal {
            entry: Some(close),
            side: Some(if buying { Side::Buy } else { Side::Sell }),
            confidence: 60.0,
            stop_loss: Some(if buying { close - risk } else { close + risk }),
            take_profit: Some(if buying { close + RR * risk } else { close - RR * risk }),
        }
    }
}

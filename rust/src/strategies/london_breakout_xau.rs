//! LONDON_BREAKOUT_XAU (breakout of the 03:00-08:00 gold range, closed the same day):
//! backend/strategies/implementations/london_breakout_xau_strategy.py, line for line, with the break-even and
//! time exits its signal carries in its metadata.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View};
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

/// The module constants are fields: the lab's tuning (tune_params.json) sets them.
pub struct LondonBreakoutXau {
    daily: Daily,
    /// `exit_server_time` of the last signal
    exit_at: Option<i64>,
    range_start_hour: u32,
    entry_start_hour: u32,
    entry_end_hour: u32,
    min_range_pct: f64,
    breakout_buffer: f64,
    max_stop_pct: f64,
    rr: f64,
    breakeven_r: f64,
}

impl Default for LondonBreakoutXau {
    fn default() -> Self {
        LondonBreakoutXau {
            daily: Daily::default(),
            exit_at: None,
            range_start_hour: RANGE_START_HOUR,
            entry_start_hour: ENTRY_START_HOUR,
            entry_end_hour: ENTRY_END_HOUR,
            min_range_pct: MIN_RANGE_PCT,
            breakout_buffer: BREAKOUT_BUFFER,
            max_stop_pct: MAX_STOP_PCT,
            rr: RR,
            breakeven_r: BREAKEVEN_R,
        }
    }
}

impl Strategy for LondonBreakoutXau {
    fn frames(&self) -> &'static [Tf] {
        &[]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "range_start_hour" => self.range_start_hour = whole(key, v)? as u32,
            "entry_start_hour" => self.entry_start_hour = whole(key, v)? as u32,
            "entry_end_hour" => self.entry_end_hour = whole(key, v)? as u32,
            "min_range_pct" => self.min_range_pct = v,
            "breakout_buffer" => self.breakout_buffer = v,
            "max_stop_pct" => self.max_stop_pct = v,
            "rr" => self.rr = v,
            "breakeven_r" => self.breakeven_r = v,
            _ => return Err(format!("{key}: not a tuning parameter of LONDON_BREAKOUT_XAU")),
        }
        Ok(())
    }

    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (Some(self.breakeven_r), self.exit_at)
    }

    fn analyze(&mut self, v: &View) -> Signal {
        if !v.symbol.to_uppercase().contains("XAU") {
            return Signal::hold(0.0);
        }
        let b = &v.m15.bars;
        let bar = clock::naive(b.t[v.j]);
        if bar.weekday().num_days_from_monday() >= 5 || !(self.entry_start_hour..self.entry_end_hour).contains(&bar.hour()) {
            return Signal::hold(0.0);
        }
        if self.daily.count(bar.date()) >= MAX_DAILY {
            return Signal::hold(0.0);
        }
        // tail = df.iloc[-80:]: 20 hours, back past 03:00 from the last entry bar
        let (mut high, mut low, mut rows) = (f64::NEG_INFINITY, f64::INFINITY, 0);
        for k in (v.j + 1).saturating_sub(80)..=v.j {
            let t = clock::naive(b.t[k]);
            if t.date() == bar.date() && (self.range_start_hour..self.entry_start_hour).contains(&t.hour()) {
                high = high.max(b.high[k]);
                low = low.min(b.low[k]);
                rows += 1;
            }
        }
        if rows < MIN_RANGE_BARS {
            return Signal::hold(0.0);
        }
        let close = b.close[v.j];
        if !(self.min_range_pct..=MAX_RANGE_PCT).contains(&((high - low) / close)) {
            return Signal::hold(0.0);
        }
        let buying = close > high + self.breakout_buffer;
        if !buying && !(close < low - self.breakout_buffer) {
            return Signal::hold(0.0);
        }
        let risk = pyfloat::min((close - if buying { low } else { high }).abs(), self.max_stop_pct * close);
        self.daily.increment(bar.date());
        let exit = bar.date().and_time(NaiveTime::from_hms_opt(21, 15, 0).unwrap());
        self.exit_at = Some(exit.and_utc().timestamp());
        Signal {
            entry: Some(close),
            side: Some(if buying { Side::Buy } else { Side::Sell }),
            confidence: 60.0,
            stop_loss: Some(if buying { close - risk } else { close + risk }),
            take_profit: Some(if buying { close + self.rr * risk } else { close - self.rr * risk }),
        }
    }
}

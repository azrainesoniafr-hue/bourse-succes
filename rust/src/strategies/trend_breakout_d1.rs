//! TREND_BREAKOUT_D1 (20-day Donchian breakout with the 200-day trend, entered at 10:00):
//! backend/strategies/implementations/trend_breakout_d1_strategy.py, line for line.

use super::{Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::{pairwise_sum, true_range};
use chrono::{Datelike, Timelike};

const CHANNEL_DAYS: usize = 20;
const TREND_DAYS: usize = 200;
const ATR_DAYS: usize = 20;
const SL_ATR: f64 = 2.0;
const RR: f64 = 3.0;
const ENTRY_HOUR: u32 = 10;
const MAX_DAILY: u32 = 1;

/// `daily_setup`: (side, channel level, daily ATR) when yesterday's close broke the channel for the first time.
fn daily_setup(d1: &Window) -> Option<(Side, f64, f64)> {
    let (high, low, close) = (d1.high(), d1.low(), d1.close());
    let n = close.len();
    if n < TREND_DAYS + 2 {
        return None;
    }
    let max = |s: &[f64]| s.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let min = |s: &[f64]| s.iter().copied().fold(f64::INFINITY, f64::min);
    let channel_high = max(&high[n - CHANNEL_DAYS - 1..n - 1]);
    let channel_low = min(&low[n - CHANNEL_DAYS - 1..n - 1]);
    let previous_high = max(&high[n - CHANNEL_DAYS - 2..n - 2]);
    let previous_low = min(&low[n - CHANNEL_DAYS - 2..n - 2]);
    let (last, before) = (close[n - 1], close[n - 2]);
    let sma = pairwise_sum(&close[n - TREND_DAYS..]) / TREND_DAYS as f64;
    let tr = true_range(high, low, close);
    let atr = pairwise_sum(&tr[n - ATR_DAYS..]) / ATR_DAYS as f64;
    if !(atr > 0.0) {
        return None;
    }
    if last > channel_high && before <= previous_high && last > sma {
        return Some((Side::Buy, channel_high, atr));
    }
    if last < channel_low && before >= previous_low && last < sma {
        return Some((Side::Sell, channel_low, atr));
    }
    None
}

/// Its cap is keyed on the bar's date and the symbol, never cleaned; asks only move forward, so one day is enough.
#[derive(Default)]
pub struct TrendBreakoutD1 {
    daily: Daily,
}

impl Strategy for TrendBreakoutD1 {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::D1]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let bar = clock::naive(v.m15.bars.t[v.j]);
        if bar.hour() != ENTRY_HOUR || bar.minute() != 0 || bar.weekday().num_days_from_monday() >= 5 {
            return Signal::hold(0.0);
        }
        let day = bar.date();
        if self.daily.count(day) >= MAX_DAILY {
            return Signal::hold(0.0);
        }
        let Some((side, level, atr)) = daily_setup(&v.frames[0]) else { return Signal::hold(0.0) };

        let entry = v.m15.bars.close[v.j];
        let back_inside = match side {
            Side::Buy => entry <= level,
            Side::Sell => entry >= level,
        };
        if back_inside {
            return Signal::hold(0.0);
        }
        let risk = atr * SL_ATR;
        let (stop, target) = match side {
            Side::Buy => (entry - risk, entry + risk * RR),
            Side::Sell => (entry + risk, entry - risk * RR),
        };
        self.daily.increment(day);
        Signal { entry: Some(entry), side: Some(side), confidence: 60.0, stop_loss: Some(stop), take_profit: Some(target) }
    }
}

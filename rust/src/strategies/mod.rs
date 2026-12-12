//! Strategies: backend/strategies/implementations/, one module each, and what live hands them
//! (StrategyFactory._RUNTIME_SPECS, _RUNTIME_BAR_COUNTS, BaseStrategy).

use crate::clock;
use crate::data::{Bars, Frame};
use chrono::NaiveDate;

pub mod rsi;

/// Other timeframes a strategy reads, with live's bar count (`_RUNTIME_BAR_COUNTS`) and bar length.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tf {
    H4,
}

impl Tf {
    pub fn seconds(self) -> i64 {
        match self {
            Tf::H4 => clock::H4,
        }
    }

    /// Bars live fetches, the forming one included.
    pub fn runtime_bar_count(self) -> usize {
        match self {
            Tf::H4 => 500,
        }
    }
}

/// The closed bars of one other timeframe handed to the strategy: `bars[start..end]`.
pub struct Window<'a> {
    pub bars: &'a Bars,
    pub start: usize,
    pub end: usize,
}

impl<'a> Window<'a> {
    pub fn len(&self) -> usize {
        self.end - self.start
    }
    pub fn is_empty(&self) -> bool {
        self.end == self.start
    }
    pub fn close(&self) -> &'a [f64] {
        &self.bars.close[self.start..self.end]
    }
    pub fn high(&self) -> &'a [f64] {
        &self.bars.high[self.start..self.end]
    }
    pub fn low(&self) -> &'a [f64] {
        &self.bars.low[self.start..self.end]
    }
}

/// What `strategy.analyze(df=df_m15.iloc[:j + 1], symbol, index=j, **kwargs)` receives.
pub struct View<'a> {
    /// M15 bars and the loader's columns; the strategy sees rows 0..=j only.
    pub m15: &'a Frame,
    pub j: usize,
    /// One window per `Strategy::frames()` entry, same order.
    pub frames: Vec<Window<'a>>,
    pub symbol: &'a str,
    /// `date.today()` inside a simulation: the bar's UTC day.
    pub today: NaiveDate,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Buy,
    Sell,
}

#[derive(Clone, Debug)]
pub struct Signal {
    /// None: HOLD.
    pub side: Option<Side>,
    pub confidence: f64,
    pub stop_loss: Option<f64>,
    pub take_profit: Option<f64>,
}

impl Signal {
    pub fn hold(confidence: f64) -> Signal {
        Signal { side: None, confidence, stop_loss: None, take_profit: None }
    }
}

pub trait Strategy {
    /// Other timeframes, as `_RUNTIME_SPECS[name]["timeframes"]`.
    fn frames(&self) -> &'static [Tf];
    fn analyze(&mut self, view: &View) -> Signal;
    /// `StrategyFactory.reset_strategy_daily_state`.
    fn reset_daily_state(&mut self);
}

/// `StrategyFactory.create`, for the strategies ported so far.
pub fn create(name: &str, symbol: &str) -> Option<Box<dyn Strategy>> {
    match name {
        "RSI" | "RSI_STRATEGY" | "RSI_MEAN_REVERSION" => Some(Box::new(rsi::Rsi::new(symbol))),
        _ => None,
    }
}

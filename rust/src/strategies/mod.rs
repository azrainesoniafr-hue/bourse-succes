//! Strategies: backend/strategies/implementations/, one module each, and what live hands them
//! (StrategyFactory._RUNTIME_SPECS, _RUNTIME_BAR_COUNTS, BaseStrategy).

use crate::clock;
use crate::data::Frame;
use chrono::NaiveDate;

pub mod asian_range;
pub mod bb_squeeze;
pub mod choon_scalp;
pub mod ema_pullback;
pub mod ichimoku_xau_h1;
pub mod ict_killzone_judas;
pub mod intraday_momentum;
pub mod juan_swing_fib;
pub mod killzone_ob;
pub mod lab;
pub mod liquidity_sweep;
pub mod london_breakout_xau;
pub mod macro_news_sniper;
pub mod momentum_cross_asset;
pub mod moving_average;
pub mod orb_london_open;
pub mod paul_cot;
pub mod pepijn_pyramid;
pub mod qnn_regime;
pub mod research;
pub mod rsi;
pub mod silver_bullet;
pub mod smc_ict;
pub mod stat_arb;
pub mod tjr;
pub mod trading_sasha;
pub mod trend_breakout_d1;
pub mod trend_rsi_pullback;
pub mod triple_rsi;
pub mod volume_profile;
pub mod vwap_reversal;

/// `StrategyFactory._ALIASES`: the UI/API name of a strategy and the name it is registered under.
pub const ALIASES: &[(&str, &str)] = &[
    ("RSI_STRATEGY", "RSI"), ("RSI_MEAN_REVERSION", "RSI"), ("MOVING_AVERAGE", "MovingAverage"),
    ("VOLUME_PROFILE", "VolumeProfile_FTMO"), ("VOLUME_PROFILE_FTMO", "VolumeProfile_FTMO"),
    ("GAMMA_SCALPING", "BB_SQUEEZE_SCALPING"), ("SILVER_BULLET", "ICT_SILVER_BULLET"), ("TJR_STRATEGY", "TJR"),
    ("ASIAN_RANGE", "ASIAN_RANGE_BREAKOUT"), ("EMA_PULLBACK", "EMA_PULLBACK_TREND"),
    ("EMA_TREND_PULLBACK_EDGE", "EMA_PULLBACK_TREND"), ("RSI2_MEAN_REVERSION_EDGE", "TREND_RSI_PULLBACK"),
    ("BOLLINGER_REVERSION_EDGE", "SMC_ICT_BEST"), ("LIQUIDITY_SWEEP", "LIQUIDITY_SWEEP_REVERSAL"),
    ("VWAP_REVERSAL", "VWAP_INSTITUTIONAL_REVERSAL"), ("KILLZONE_OB", "KILLZONE_ORDER_BLOCK"),
    ("SMC_ICT_BOOST", "SMC_ICT_BOOST"), ("BB_SQUEEZE", "BB_SQUEEZE_SCALPING"), ("STAT_ARB", "STATISTICAL_ARBITRAGE"),
    ("TRIPLE_RSI", "TRIPLE_RSI_MEAN_REVERSION"), ("ORB", "ORB_LONDON_OPEN"), ("Swing", "TRADING_SASHA"),
    ("MACD", "TREND_RSI_PULLBACK"), ("SupportResistance", "SMC_ICT"), ("PriceAction", "TRADING_SASHA"),
    ("SupplyDemand", "SMC_ICT_LIQUIDITY"),
];

/// `StrategyFactory.resolve_name`.
pub fn resolve_name(name: &str) -> &str {
    ALIASES.iter().find(|(alias, _)| *alias == name).map_or(name, |(_, target)| target)
}

/// Other timeframes a strategy reads, with live's bar count (`_RUNTIME_BAR_COUNTS`) and bar length.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tf {
    M1,
    M5,
    H1,
    H4,
    D1,
}

impl Tf {
    pub fn seconds(self) -> i64 {
        match self {
            Tf::M1 => clock::MINUTE,
            Tf::M5 => 5 * clock::MINUTE,
            Tf::H1 => 3600,
            Tf::H4 => clock::H4,
            Tf::D1 => clock::D1,
        }
    }

    /// Bars live fetches, the forming one included.
    pub fn runtime_bar_count(self) -> usize {
        match self {
            Tf::M1 => 2000, // the research rules' M1_BARS
            Tf::M5 => 300,
            Tf::H1 => 260,
            Tf::H4 => 500,
            Tf::D1 => 310,
        }
    }

    /// The frame of this timeframe built from M1 bars. M1 itself carries no indicator columns: only the research
    /// rules read it, and only its prices.
    pub fn frame(self, m1: &crate::data::Bars) -> Frame {
        if self == Tf::M1 {
            Frame::bare(m1.clone())
        } else {
            Frame::new(crate::data::resample(m1, self.seconds()), self.runtime_bar_count())
        }
    }
}

/// The closed bars of one other timeframe handed to the strategy: rows `start..end`, with the loader's columns.
pub struct Window<'a> {
    pub frame: &'a Frame,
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
        &self.frame.bars.close[self.start..self.end]
    }
    pub fn high(&self) -> &'a [f64] {
        &self.frame.bars.high[self.start..self.end]
    }
    pub fn low(&self) -> &'a [f64] {
        &self.frame.bars.low[self.start..self.end]
    }
    pub fn open(&self) -> &'a [f64] {
        &self.frame.bars.open[self.start..self.end]
    }
    pub fn atr(&self) -> &'a [f64] {
        &self.frame.atr[self.start..self.end]
    }
    /// Last value of one of the frame's columns, as `df[col].iloc[-1]` on the window.
    pub fn last(&self, col: &'a [f64]) -> f64 {
        col[self.end - 1]
    }
    /// An EMA column over the window, or without it (the backtest page's frames) `close.ewm(span, adjust=False)`
    /// computed on the window itself, as the strategies fall back to.
    pub fn ema(&self, col: &'a [f64], span: u32) -> std::borrow::Cow<'a, [f64]> {
        if col.is_empty() {
            std::borrow::Cow::Owned(crate::indicators::ewm_mean(self.close(), crate::indicators::com_from_span(f64::from(span))))
        } else {
            std::borrow::Cow::Borrowed(&col[self.start..self.end])
        }
    }
    pub fn ema_last(&self, col: &'a [f64], span: u32) -> f64 {
        *self.ema(col, span).last().expect("a window is never empty")
    }
    /// ema_pullback `_adx`: the adx column's last value, else ADX(14) on the window (0.0 under 33 bars or NaN).
    pub fn adx_last(&self) -> f64 {
        if !self.frame.adx.is_empty() {
            return self.last(&self.frame.adx);
        }
        if self.len() < 14 * 2 + 5 {
            return 0.0;
        }
        let v = *crate::indicators::adx14(self.high(), self.low(), self.close()).last().unwrap();
        if v.is_nan() { 0.0 } else { v }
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
    /// The other symbols' windows of `Strategy::others()` (basket or SMT pair), same order.
    pub others: Vec<(&'a str, Window<'a>)>,
    /// What live adds (crate::live); None in a simulation. With it the frames are live's own windows, rebuilt at
    /// every bar: nothing computed on them may be kept for the next call.
    pub live: Option<&'a Live<'a>>,
}

/// A high-impact release as live hands it to the strategies (`_normalize_news_events_for_strategies`).
pub struct News {
    pub title: String,
    pub country: String,
    /// UTC epoch microseconds.
    pub at_us: i64,
}

/// `_build_strategy_runtime_kwargs`' extras: `wall_clock_utc`, `news_events`, `last_rebalance_date`.
pub struct Live<'a> {
    /// UTC epoch seconds.
    pub now: i64,
    pub news: &'a [News],
    /// MOMENTUM_CROSS_ASSET's month, "YYYY-MM".
    pub last_rebalance: Option<&'a str>,
    /// The `_daily_signals` dicts keyed by the day alone, by module: one process runs every symbol in live.
    pub shared: &'a std::cell::RefCell<std::collections::HashMap<&'static str, Daily>>,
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
    /// `entry_price`: the price the strategy quotes; the live lot is sized on it. Some HOLDs carry one too.
    pub entry: Option<f64>,
    pub stop_loss: Option<f64>,
    pub take_profit: Option<f64>,
}

impl Signal {
    pub fn hold(confidence: f64) -> Signal {
        Signal { side: None, confidence, entry: None, stop_loss: None, take_profit: None }
    }
    /// A HOLD that quotes a price (SMC's and TRADING_SASHA's).
    pub fn hold_at(confidence: f64, price: f64) -> Signal {
        Signal { entry: Some(price), ..Signal::hold(confidence) }
    }
}

/// A module's `_daily_signals` dict: an increment deletes every other day's key, so one (day, count) is the same state.
#[derive(Default)]
pub struct Daily(Option<(NaiveDate, u32)>);

impl Daily {
    pub fn count(&self, day: NaiveDate) -> u32 {
        match self.0 {
            Some((d, n)) if d == day => n,
            _ => 0,
        }
    }
    pub fn increment(&mut self, day: NaiveDate) {
        self.0 = Some((day, self.count(day) + 1));
    }
    pub fn reset(&mut self) {
        self.0 = None;
    }
    /// A count keyed by the day alone: the instance's own in a simulation (one symbol a run), the module's in live,
    /// where every symbol adds to it.
    pub fn count_in(&self, v: &View, module: &'static str) -> u32 {
        match v.live {
            Some(l) => l.shared.borrow().get(module).map_or(0, |d| d.count(v.today)),
            None => self.count(v.today),
        }
    }
    pub fn increment_in(&mut self, v: &View, module: &'static str) {
        match v.live {
            Some(l) => l.shared.borrow_mut().entry(module).or_default().increment(v.today),
            None => self.increment(v.today),
        }
    }
}

pub trait Strategy {
    /// Other timeframes, as `_RUNTIME_SPECS[name]["timeframes"]`.
    fn frames(&self) -> &'static [Tf];
    /// Other symbols' bars, as the spec's "basket" (its symbols but this one) or "smt" pair: their timeframe and
    /// names, in the order the kwargs dict holds them.
    fn others(&self) -> Option<(Tf, Vec<String>)> {
        None
    }
    /// The runtime context's "whole_prefix" (QNN_REGIME): every closed bar of the other timeframes, not live's window.
    fn whole_prefix(&self) -> bool {
        false
    }
    fn analyze(&mut self, view: &View) -> Signal;
    /// Exits the last signal asked for in its metadata: `breakeven_r` and `exit_server_time` (server clock).
    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (None, None)
    }
    /// Whether the last signal's stop_loss and take_profit are np.float64 in Python (true) or floats: the validator
    /// rounds a P&L at a numpy level with numpy's round (research/rust_port/py_types.py says which strategies do).
    fn numpy_levels(&self) -> (bool, bool) {
        (false, false)
    }
    /// The research rules' metadata `entry_bar` of the last signal (server clock): paper's rule exit reads it.
    fn entry_bar(&self) -> Option<i64> {
        None
    }
    /// Paper's exit on a research rule's own signal (`_research_exit_due`) for the open position, M15 bars up to `i`
    /// closed. Only research rules have one; the Python validator has none (research/prop_rules_ftmo_2026_12_18).
    fn rule_exit(&self, _symbol: &str, _m15: &crate::data::Bars, _i: usize, _buy: bool) -> bool {
        false
    }
    /// `StrategyFactory.reset_strategy_daily_state`.
    fn reset_daily_state(&mut self);
    /// A tuning parameter of strategy_lab/tune_params.json set to a value, as tune.py's patched copy of the file has
    /// it. Err for a parameter this strategy does not take.
    fn tune(&mut self, key: &str, _value: f64) -> Result<(), String> {
        Err(format!("{key}: not a tuning parameter of this strategy in Rust"))
    }
}

/// `s.iloc[-a:-b]` (`b` 0: to the end) with Python's clamping: a start before the first row is the first row.
pub fn back(s: &[f64], a: usize, b: usize) -> &[f64] {
    let n = s.len();
    let start = n.saturating_sub(a);
    &s[start..n.saturating_sub(b).max(start)]
}

/// A tuning value that the file holds as a whole number (tune.check refuses fractions for those).
pub fn whole(key: &str, v: f64) -> Result<usize, String> {
    if v >= 0.0 && v.fract() == 0.0 { Ok(v as usize) } else { Err(format!("{key}: {v} is not a whole number")) }
}

/// `tune.variant(name, setting)`: the strategy with the setting's values.
pub fn create_tuned(name: &str, symbol: &str, setting: &[(String, f64)]) -> Result<Box<dyn Strategy>, String> {
    let mut s = create(name, symbol).ok_or_else(|| format!("{name} not ported"))?;
    for (k, v) in setting {
        s.tune(k, *v).map_err(|e| format!("{name}: {e}"))?;
    }
    Ok(s)
}

/// `StrategyFactory.create`, for the strategies ported so far.
pub fn create(name: &str, symbol: &str) -> Option<Box<dyn Strategy>> {
    match name {
        "RSI" | "RSI_STRATEGY" | "RSI_MEAN_REVERSION" => Some(Box::new(rsi::Rsi::new(symbol))),
        "TREND_RSI_PULLBACK" | "RSI2_MEAN_REVERSION_EDGE" | "MACD" => {
            Some(Box::new(trend_rsi_pullback::TrendRsiPullback::new(symbol)))
        }
        "MovingAverage" | "MOVING_AVERAGE" => Some(Box::new(moving_average::MovingAverage::new(symbol))),
        "ASIAN_RANGE_BREAKOUT" | "ASIAN_RANGE" => Some(Box::new(asian_range::AsianRange::new(symbol))),
        "EMA_PULLBACK_TREND" | "EMA_PULLBACK" => Some(Box::new(ema_pullback::EmaPullback::new(symbol))),
        "VWAP_INSTITUTIONAL_REVERSAL" | "VWAP_REVERSAL" => Some(Box::new(vwap_reversal::VwapReversal::new(symbol))),
        "KILLZONE_ORDER_BLOCK" | "KILLZONE_OB" => Some(Box::new(killzone_ob::KillzoneOb::new(symbol))),
        "ICT_SILVER_BULLET" | "SILVER_BULLET" => Some(Box::new(silver_bullet::SilverBullet::new(symbol))),
        "JUAN_SWING_FIB" => Some(Box::new(juan_swing_fib::JuanSwingFib::default())),
        "PAUL_COT_FUNDAMENTAL" => Some(Box::new(paul_cot::PaulCot::default())),
        "PEPIJN_PYRAMID" => Some(Box::new(pepijn_pyramid::PepijnPyramid::default())),
        "CHOON_SCALP" => Some(Box::new(choon_scalp::ChoonScalp::new(symbol))),
        "BB_SQUEEZE_SCALPING" | "BB_SQUEEZE" | "GAMMA_SCALPING" => Some(Box::new(bb_squeeze::BbSqueeze::new(symbol))),
        "LIQUIDITY_SWEEP_REVERSAL" | "LIQUIDITY_SWEEP" => Some(Box::new(liquidity_sweep::LiquiditySweep::new(symbol))),
        "ICT_KILLZONE_JUDAS" => Some(Box::new(ict_killzone_judas::IctKillzoneJudas::new(symbol))),
        "MOMENTUM_CROSS_ASSET" => Some(Box::new(momentum_cross_asset::MomentumCrossAsset::new(symbol))),
        "STATISTICAL_ARBITRAGE" | "STAT_ARB" => Some(Box::new(stat_arb::StatArb::new(symbol))),
        "MACRO_NEWS_SNIPER" => Some(Box::new(macro_news_sniper::MacroNewsSniper::new(symbol))),
        "ICHIMOKU_XAU_H1" => Some(Box::new(ichimoku_xau_h1::IchimokuXauH1::default())),
        "LONDON_BREAKOUT_XAU" => Some(Box::new(london_breakout_xau::LondonBreakoutXau::default())),
        "TJR" | "TJR_STRATEGY" => Some(Box::new(tjr::Tjr::new(symbol))),
        "QNN_REGIME" => Some(Box::new(qnn_regime::QnnRegime::new(symbol))),
        "ORB_LONDON_OPEN" | "ORB" => Some(Box::new(orb_london_open::OrbLondonOpen::new(symbol))),
        "SMC_ICT_LIQUIDITY" | "SupplyDemand" | "SMC_ICT" | "SupportResistance" => {
            Some(Box::new(smc_ict::SmcIct::new(symbol, 40.0)))
        }
        "SMC_ICT_BOOST" => Some(Box::new(smc_ict::SmcIct::new(symbol, 35.0))),
        "SMC_ICT_BEST" | "BOLLINGER_REVERSION_EDGE" => Some(Box::new(smc_ict::SmcIct::new(symbol, 50.0))),
        "TRADING_SASHA" | "Swing" | "PriceAction" => Some(Box::new(trading_sasha::TradingSasha::new(symbol))),
        "TREND_BREAKOUT_D1" => Some(Box::new(trend_breakout_d1::TrendBreakoutD1::default())),
        // research 2026-12-17 (research/web_sweep_2026_12_17/PLAN.md), Rust only
        "INTRADAY_MOMENTUM" => Some(Box::new(intraday_momentum::IntradayMomentum::new(false))),
        "INTRADAY_MOMENTUM_NOWED" => Some(Box::new(intraday_momentum::IntradayMomentum::new(true))),
        "TRIPLE_RSI_MEAN_REVERSION" | "TRIPLE_RSI" => Some(Box::new(triple_rsi::TripleRsi::default())),
        "VolumeProfile_FTMO" | "VOLUME_PROFILE" | "VOLUME_PROFILE_FTMO" => {
            Some(Box::new(volume_profile::VolumeProfile::new(symbol)))
        }
        _ => research::create(name).map(|r| Box::new(r) as Box<dyn Strategy>),
    }
}

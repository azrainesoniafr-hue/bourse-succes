//! The backtest page's engine: backend/backtesting/engine.py `BacktestEngine` (run_backtest, the data it loads,
//! `_simulate_trading` and its execution helpers) and backend/backtesting/metrics.py `BacktestMetrics`.
//!
//! It differs from the validator's loop (sim.rs) on purpose, as in Python: flat spread, random slippage on entry and
//! exit from `random.Random(seed)`, fill at the open `execution_delay_bars` later, stop first when both levels are in
//! one bar, indicators computed on the requested dates only, no EMA/ADX/SMC/QNN columns, no break-even or time exit.
//! Without those columns SMC ×4 and QNN take their live path, on copies of what they get (see `LIVE_PATH`).

use crate::clock;
use crate::costs::{self, CostData, MAX_COST_SHARE_OF_STOP};
use crate::data::{self, Bars, Frame};
use crate::pyfloat;
use crate::sizing::live_lots;
use crate::sklearn_rf::Mt19937;
use crate::strategies::{self, Live, Side, Strategy, Tf, View, Window};
use crate::validation::{np_mean, np_std};
use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::path::Path;

const M15_MAX_RISK_PCT: f64 = 1.0; // config/risk_config.py
const M15_RISK_DRAWDOWN_PCT: f64 = 0.5;
const MIN_PERIOD: usize = 50; // `_calculate_min_period`: the indicators dict holds scalars, so always 50
const MIN_CONFIDENCE: f64 = 40.0;

/// They take the live path in Python's backtest: no precomputed column, so SMC (`get_signal`'s other branch,
/// `calculate_indicators` on copies) and QNN compute everything on the M15 prefix and the H4/M5 slices they get, at
/// every bar. QNN's model is kept 24 h of wall clock (`_MODEL_TTL`): trained at the first fit, it serves the run.
/// Python keeps that model in a module dict by symbol, shared with live and earlier backtests of the same process
/// for 24 h; a run here starts without one, as in a fresh process.
const LIVE_PATH: &[&str] = &["SMC_ICT_LIQUIDITY", "SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "QNN_REGIME"];

fn yes() -> bool {
    true
}

/// `BacktestConfig`, with its defaults.
#[derive(Deserialize, Clone, Debug)]
pub struct Config {
    pub strategy_name: String,
    pub symbol: String,
    pub timeframe: String,
    pub start_date: String,
    pub end_date: String,
    #[serde(default = "default_capital")]
    pub initial_capital: f64,
    #[serde(default = "default_risk")]
    pub risk_per_trade: f64,
    /// shortcut: the Rust strategies take no parameters; a config with any is refused until they do.
    #[serde(default)]
    pub parameters: Option<serde_json::Map<String, Value>>,
    #[serde(default = "yes")]
    pub enable_spread: bool,
    #[serde(default = "yes")]
    pub enable_slippage: bool,
    #[serde(default = "default_slippage_mode")]
    pub slippage_mode: String,
    #[serde(default = "default_delay")]
    pub execution_delay_bars: i64,
    #[serde(default = "yes")]
    pub enable_commission: bool,
    #[serde(default = "yes")]
    pub enable_swap: bool,
    /// shortcut: seeds 0..2**32 only (one-word `init_by_array`); others raise here.
    #[serde(default = "default_seed")]
    pub seed: u32,
}

fn default_capital() -> f64 {
    10_000.0
}
fn default_risk() -> f64 {
    0.5
}
fn default_slippage_mode() -> String {
    "random".into()
}
fn default_delay() -> i64 {
    1
}
fn default_seed() -> u32 {
    42
}

/// engine.py `Trade`, fields in its order.
#[derive(Serialize, Clone, Debug)]
pub struct Trade {
    pub entry_time: String,
    pub exit_time: String,
    pub entry_price: f64,
    pub exit_price: f64,
    pub lot_size: f64,
    pub pnl: f64,
    pub return_pct: f64,
    pub exit_reason: &'static str,
    pub signal_type: &'static str,
    pub spread_cost: f64,
    pub slippage_cost: f64,
    pub commission_cost: f64,
    pub swap: f64,
}

/// One answer of the strategy: (bar time, BUY / SELL / HOLD, confidence, stop, target).
pub type Answer = (i64, &'static str, f64, Option<f64>, Option<f64>);

pub struct Output {
    pub trades: Vec<Trade>,
    pub metrics: Value,
    /// `BacktestResult.to_dict()` without id, job_id and created_at (random and the clock).
    pub result: Value,
    pub answers: Vec<Answer>,
}

/// `_TF_BAR_DURATION` of a timeframe name, seconds.
fn tf_seconds(name: &str) -> Option<i64> {
    Some(match name {
        "M1" => 60,
        "M5" => 300,
        "M15" => 900,
        "M30" => 1800,
        "H1" => 3600,
        "H4" => 4 * 3600,
        "D1" => 86_400,
        "W1" => 7 * 86_400,
        _ => return None,
    })
}

fn tf_name(tf: Tf) -> &'static str {
    match tf {
        Tf::M1 => "M1",
        Tf::M5 => "M5",
        Tf::H1 => "H1",
        Tf::H4 => "H4",
        Tf::D1 => "D1",
    }
}

/// `StrategyFactory.get_runtime_bar_count` (300 for a name it does not list, M1 included).
fn runtime_bar_count(name: &str) -> usize {
    match name {
        "M5" | "M15" => 300,
        "H1" => 260,
        "H4" => 500,
        "D1" => 310,
        _ => 300,
    }
}

/// CPython's `timedelta(minutes=x)` in microseconds: whole minutes, then the fraction's whole microseconds, then
/// the leftover rounded half to even.
fn timedelta_minutes_us(x: f64) -> i64 {
    let whole = x.trunc();
    let mut us = whole as i64 * 60_000_000;
    let frac = x - whole;
    if frac != 0.0 {
        let d = frac * 60_000_000.0;
        let ip = d.trunc();
        us += ip as i64;
        us += (d - ip).round_ties_even() as i64;
    }
    us
}

/// `_load_context_dataframe`'s first bar: the start minus the larger of its lookback and the bars live reads
/// (x 1.5 x 1.4), in microseconds.
fn context_start_us(start_us: i64, tf: &str) -> i64 {
    let lookback_days = match tf {
        "M5" => 7,
        "M15" => 14,
        "H1" => 30,
        "H4" => 60,
        "D1" => 400,
        _ => 30,
    };
    let minutes = match tf {
        "M1" => 1,
        "M5" => 5,
        "M15" => 15,
        "H1" => 60,
        "H4" => 240,
        "D1" => 1440,
        _ => 60,
    };
    let needed = timedelta_minutes_us((minutes * runtime_bar_count(tf) as i64) as f64 * 1.5 * 1.4);
    start_us - (lookback_days * 86_400_000_000).max(needed)
}

/// `CSVDataProvider.get_data`: the loader's bars of that timeframe with start <= time <= end (microseconds).
fn slice_bars(bars: &Bars, start_us: i64, end_us: i64) -> Bars {
    let first = bars.t.partition_point(|&t| t * 1_000_000 < start_us);
    let last = bars.t.partition_point(|&t| t * 1_000_000 <= end_us);
    let r = first..last.max(first);
    Bars {
        t: bars.t[r.clone()].to_vec(),
        open: bars.open[r.clone()].to_vec(),
        high: bars.high[r.clone()].to_vec(),
        low: bars.low[r.clone()].to_vec(),
        close: bars.close[r.clone()].to_vec(),
        volume: bars.volume[r].to_vec(),
    }
}

/// The M1 file of each symbol, read once.
pub struct M1Cache<'a> {
    data_dir: &'a Path,
    files: HashMap<String, Bars>,
}

impl<'a> M1Cache<'a> {
    pub fn new(data_dir: &'a Path) -> Self {
        M1Cache { data_dir, files: HashMap::new() }
    }
    fn get(&mut self, symbol: &str) -> Result<&Bars, String> {
        if !self.files.contains_key(symbol) {
            let bars = data::load_m1(self.data_dir, symbol)?;
            self.files.insert(symbol.to_string(), bars);
        }
        Ok(&self.files[symbol])
    }
    /// The loader's bars of a timeframe, cut to [start, end].
    fn frame(&mut self, symbol: &str, tf_secs: i64, start_us: i64, end_us: i64) -> Result<Bars, String> {
        let m1 = self.get(symbol)?;
        let bars = if tf_secs == 60 { m1.clone() } else { data::resample(m1, tf_secs) };
        Ok(slice_bars(&bars, start_us, end_us))
    }
}

struct Position {
    buy: bool,
    entry_price: f64,
    entry_time: i64,
    lots: f64,
    sl: f64,
    tp: f64,
    risk_amount: f64,
    spread_cost: f64,
    slippage_cost: f64,
    ask_shift: f64,
    active_from: usize,
    signal_bar: usize,
}

/// How the other symbols' bars reach the strategy.
enum Others {
    None,
    /// "basket": each symbol's own closed bars.
    Basket(Tf, Vec<(String, Frame)>),
    /// "smt": the pair's frame cut at the position the strategy's own frame of that timeframe reached (engine.py
    /// slices it with the shared `tf_positions`), or whole when the strategy has no frame of that timeframe.
    Smt { name: String, frame: Frame, tf: &'static str, own: Option<usize> },
}

struct Engine<'a> {
    cfg: &'a Config,
    costs: &'a CostData,
    spec: costs::Execution,
    primary: Frame,
    primary_secs: i64,
    frames: Vec<(Tf, Frame)>,
    others: Others,
    positions: Vec<usize>,
    rng: Mt19937,
    answers: Vec<Answer>,
    /// The strategy is one of `LIVE_PATH`.
    live_path: bool,
}

/// Rows `start..end` of the bars, as a new frame with its own columns (`calculate_indicators` on a copy).
fn copy_frame(b: &Bars, start: usize, end: usize) -> Frame {
    Frame::backtest(Bars {
        t: b.t[start..end].to_vec(),
        open: b.open[start..end].to_vec(),
        high: b.high[start..end].to_vec(),
        low: b.low[start..end].to_vec(),
        close: b.close[start..end].to_vec(),
        volume: b.volume[start..end].to_vec(),
    })
}

impl<'a> Engine<'a> {
    /// `ask(j)`: the strategy's signal at the close of bar j and the H4 window it read, or None where it is not asked.
    fn ask(&mut self, strategy: &mut dyn Strategy, j: usize) -> Option<(strategies::Signal, Option<(usize, usize)>)> {
        let current_time = self.primary.bars.t[j];
        let closed_at = current_time + self.primary_secs;
        let mut windows = Vec::with_capacity(self.frames.len());
        let mut missing = false;
        for (k, (tf, frame)) in self.frames.iter().enumerate() {
            let bars = &frame.bars;
            let mut pos = self.positions[k];
            let secs = tf.seconds();
            while pos < bars.len() && bars.t[pos] + secs <= closed_at {
                pos += 1;
            }
            self.positions[k] = pos;
            let count = runtime_bar_count(tf_name(*tf));
            let window = Window { frame, start: pos.saturating_sub(count - 1), end: pos };
            // missing_runtime_inputs: no bar, or fewer closed bars than live reads
            missing |= window.is_empty() || window.len() < count - 1;
            windows.push(window);
        }
        let mut others: Vec<(&str, Window)> = Vec::new();
        match &self.others {
            Others::None => {}
            &Others::Basket(tf, ref list) => {
                let count = runtime_bar_count(tf_name(tf));
                for (name, frame) in list {
                    let closed = frame.bars.t.partition_point(|&t| t + tf.seconds() <= closed_at);
                    let window = Window { frame, start: closed.saturating_sub(count - 1), end: closed };
                    missing |= window.len() < count - 1;
                    others.push((name.as_str(), window));
                }
            }
            Others::Smt { name, frame, tf, own } => {
                let count = runtime_bar_count(tf);
                let (start, end) = match own {
                    Some(k) => {
                        let pos = self.positions[*k];
                        (pos.saturating_sub(count - 1).min(frame.bars.len()), pos.min(frame.bars.len()))
                    }
                    None => (0, frame.bars.len()),
                };
                let window = Window { frame, start, end };
                missing |= window.len() < count - 1;
                others.push((name.as_str(), window));
            }
        }
        if missing {
            return None;
        }
        // live_lots reads kwargs["df_h4"]: the strategy's H4 frame
        let h4 = self.frames.iter().position(|(tf, _)| *tf == Tf::H4).map(|k| (windows[k].start, windows[k].end));
        let view = View {
            m15: &self.primary,
            j,
            frames: windows,
            symbol: &self.cfg.symbol,
            today: clock::utc_day(current_time),
            others,
            live: None,
        };
        let signal = if self.live_path {
            // the prefix and the slices as Python hands them over: new frames, indicators computed on them
            let m15 = copy_frame(&self.primary.bars, 0, j + 1);
            let copies: Vec<Frame> = view.frames.iter().map(|w| copy_frame(&w.frame.bars, w.start, w.end)).collect();
            let shared = RefCell::new(HashMap::new());
            let live = Live { now: 0, news: &[], last_rebalance: None, shared: &shared }; // a clock that never reaches 24 h
            strategy.analyze(&View {
                m15: &m15,
                j,
                frames: copies.iter().map(|f| Window { frame: f, start: 0, end: f.bars.len() }).collect(),
                symbol: view.symbol,
                today: view.today,
                others: Vec::new(),
                live: Some(&live),
            })
        } else {
            strategy.analyze(&view)
        };
        let side = match signal.side {
            Some(Side::Buy) => "BUY",
            Some(Side::Sell) => "SELL",
            None => "HOLD",
        };
        self.answers.push((current_time, side, signal.confidence, signal.stop_loss, signal.take_profit));
        Some((signal, h4))
    }

    /// `_apply_spread`: a buy fills at the Ask (Bid plus the spread), a sell at the Bid. (price, cost per lot).
    fn apply_spread(&self, price: f64, buy: bool) -> (f64, f64) {
        if !self.cfg.enable_spread || !buy {
            return (price, 0.0);
        }
        (price + self.spec.spread_pips * self.spec.pip_size, self.spec.spread_pips * self.spec.pip_value_per_lot)
    }

    /// `_apply_slippage`, always against the trade. (price, cost per lot).
    fn apply_slippage(&mut self, price: f64, buy: bool) -> (f64, f64) {
        let mode = if self.cfg.enable_slippage { self.cfg.slippage_mode.as_str() } else { "none" };
        if mode == "none" {
            return (price, 0.0);
        }
        let max_slip = self.spec.slippage_pips * self.spec.pip_size;
        let slip = if mode == "worst_case" { max_slip } else { max_slip * self.rng.random() };
        let cost = slip / self.spec.pip_size * self.spec.pip_value_per_lot;
        (if buy { price + slip } else { price - slip }, cost)
    }

    /// `_close_position_realistic`: spread and slippage on the way out too.
    fn close(&mut self, p: &Position, exit_price: f64, exit_time: i64, reason: &'static str) -> (Trade, f64) {
        let close_buy = !p.buy;
        let (adj, exit_spread) = self.apply_spread(exit_price, close_buy);
        let (adj, exit_slip) = self.apply_slippage(adj, close_buy);
        let price_diff = if p.buy { adj - p.entry_price } else { p.entry_price - adj };
        let pips = price_diff / self.spec.pip_size;
        let mut pnl = pips * p.lots * self.spec.pip_value_per_lot;
        let symbol = &self.cfg.symbol;
        let commission = if self.cfg.enable_commission { costs::commission_per_lot(symbol, p.entry_price) * p.lots } else { 0.0 };
        pnl -= commission;
        let swap = if self.cfg.enable_swap {
            self.costs.swap_amount(symbol, p.buy, p.lots, p.entry_time, exit_time, p.entry_price)
        } else {
            0.0
        };
        pnl += swap;
        let return_pct = if p.risk_amount > 0.0 { (pnl / p.risk_amount) * 100.0 } else { 0.0 };
        let trade = Trade {
            entry_time: clock::iso(p.entry_time),
            exit_time: clock::iso(exit_time),
            entry_price: p.entry_price,
            exit_price: adj,
            lot_size: p.lots,
            pnl,
            return_pct,
            exit_reason: reason,
            signal_type: if p.buy { "buy" } else { "sell" },
            spread_cost: p.spread_cost + exit_spread * p.lots,
            slippage_cost: p.slippage_cost + exit_slip * p.lots,
            commission_cost: commission,
            swap,
        };
        (trade, pnl)
    }

    /// `_check_exit_realistic`: the stop first when the bar reaches both; a gap through the stop fills at the open.
    fn check_exit(&mut self, p: &Position, i: usize) -> Option<(Trade, f64)> {
        let b = &self.primary.bars;
        let (high, low) = (b.high[i] + p.ask_shift, b.low[i] + p.ask_shift);
        let (sl_hit, tp_hit) = if p.buy { (low <= p.sl, high >= p.tp) } else { (high >= p.sl, low <= p.tp) };
        let t = b.t[i];
        if sl_hit {
            let sl = p.sl - p.ask_shift;
            let fill = if p.buy { pyfloat::min(b.open[i], sl) } else { pyfloat::max(b.open[i], sl) };
            return Some(self.close(p, fill, t, "stop_loss"));
        }
        if tp_hit {
            return Some(self.close(p, p.tp - p.ask_shift, t, "take_profit"));
        }
        None
    }

    /// `_open_position_realistic`: None when live would refuse the size.
    fn open(&mut self, buy: bool, open_price: f64, time: i64, sl: f64, tp: f64, capital: f64, h4: Option<(usize, usize)>) -> Option<Position> {
        let (entry, spread_cost) = self.apply_spread(open_price, buy);
        let (entry, slippage_cost) = self.apply_slippage(entry, buy);
        let mut risk_pct = pyfloat::min(self.cfg.risk_per_trade, M15_MAX_RISK_PCT);
        if capital < self.cfg.initial_capital {
            risk_pct = pyfloat::min(risk_pct, M15_RISK_DRAWDOWN_PCT);
        }
        let risk_amount = pyfloat::min(capital, self.cfg.initial_capital) * (risk_pct / 100.0);
        let h4 = h4.map(|(s, e)| {
            let f = &self.frames.iter().find(|(tf, _)| *tf == Tf::H4).unwrap().1.bars;
            (&f.high[s..e], &f.low[s..e], &f.close[s..e])
        });
        let lots = live_lots(&self.cfg.symbol, entry, sl, risk_amount, self.spec.pip_value_per_lot / self.spec.pip_size, h4);
        if lots <= 0.0 {
            return None;
        }
        Some(Position {
            buy,
            entry_price: entry,
            entry_time: time,
            lots,
            sl,
            tp,
            risk_amount,
            spread_cost: spread_cost * lots,
            slippage_cost: slippage_cost * lots,
            ask_shift: if !buy && self.cfg.enable_spread { self.spec.spread_pips * self.spec.pip_size } else { 0.0 },
            active_from: 0,
            signal_bar: 0,
        })
    }

    /// `_simulate_trading`.
    fn simulate(&mut self, strategy: &mut dyn Strategy) -> Vec<Trade> {
        let n = self.primary.bars.len();
        let mut trades = Vec::new();
        let mut capital = self.cfg.initial_capital;
        let mut position: Option<Position> = None;
        let (mut last_sim_date, mut last_utc_day) = (None, None);
        let mut last_entry: Option<(usize, bool)> = None;
        let (mut server_day_start, mut utc_day_start) = (MIN_PERIOD, MIN_PERIOD);
        strategy.reset_daily_state();
        let symbol = self.cfg.symbol.clone();

        for i in MIN_PERIOD..n {
            let current_time = self.primary.bars.t[i];
            let sim_date = clock::server_day(current_time);
            let day_utc = clock::utc_day(current_time);
            if last_sim_date != Some(sim_date) {
                last_sim_date = Some(sim_date);
                server_day_start = i;
            }
            if last_utc_day != Some(day_utc) {
                last_utc_day = Some(day_utc);
                utc_day_start = i;
            }
            let day_start = server_day_start.min(utc_day_start);

            if position.as_ref().is_some_and(|p| i >= p.active_from) {
                let p = position.take().unwrap();
                match self.check_exit(&p, i) {
                    Some((trade, pnl)) => {
                        trades.push(trade);
                        capital += pnl;
                        if capital <= 0.0 {
                            // engine.py breaks with the position still set: it is closed again at the end
                            position = Some(p);
                            break;
                        }
                        // the exit day's bars asked in a position, in order (live's daily caps)
                        for j in (p.signal_bar + 1).max(day_start)..i {
                            self.ask(strategy, j);
                        }
                    }
                    None => {
                        position = Some(p);
                        continue;
                    }
                }
            } else if position.is_some() {
                continue;
            }

            let Some((sig, h4)) = self.ask(strategy, i) else { continue };
            let Some(side) = sig.side else { continue };
            if sig.confidence < MIN_CONFIDENCE {
                continue;
            }
            let (Some(sl), Some(tp)) = (sig.stop_loss, sig.take_profit) else { continue };
            let buy = side == Side::Buy;
            if last_entry == Some((i - 1, buy)) {
                continue; // live's SignalValidator: same side under 900 s after an order
            }
            // FTMO gap trading at the bar's close: engine.py adds 15 minutes whatever the timeframe
            if clock::pre_close_block(&symbol, current_time + clock::M15) {
                continue;
            }
            let exec_bar = i + self.cfg.execution_delay_bars.max(1) as usize;
            if exec_bar >= n {
                continue;
            }
            let (exec_time, exec_price) = (self.primary.bars.t[exec_bar], self.primary.bars.open[exec_bar]);
            // `_is_signal_geometry_valid`, on the open before spread and slippage
            let geometry_ok = if buy { !(sl >= exec_price || tp <= exec_price) } else { !(sl <= exec_price || tp >= exec_price) };
            if !geometry_ok || (exec_price - sl).abs() < 2.0 * self.spec.pip_size {
                continue;
            }
            if self.costs.cost_share_of_stop(&symbol, exec_price, sl, clock::hour(exec_time)) > MAX_COST_SHARE_OF_STOP {
                continue;
            }
            let Some(mut p) = self.open(buy, exec_price, exec_time, sl, tp, capital, h4) else { continue };
            p.active_from = exec_bar;
            p.signal_bar = i;
            position = Some(p);
            last_entry = Some((i, buy));
        }

        if let Some(p) = position {
            let last = n - 1;
            let (price, time) = (self.primary.bars.close[last], self.primary.bars.t[last]);
            let (trade, _) = self.close(&p, price, time, "end_of_period");
            trades.push(trade);
        }
        trades
    }
}

/// `BacktestMetrics.calculate()`; keys and rounding as Python (numpy's round where the value is a numpy float).
pub fn metrics(pnls: &[f64], initial: f64, period_years: f64) -> Value {
    if pnls.is_empty() {
        return json!({"final_capital": initial, "total_trades": 0, "winning_trades": 0, "losing_trades": 0,
                      "win_rate": 0.0, "profit_factor": 1.0, "max_drawdown": 0.0, "sharpe_ratio": 0.0,
                      "total_return": 0.0, "total_profit": 0.0, "total_loss": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                      "expectancy": 0.0});
    }
    // Python's sum: left to right from 0
    let py_sum = |v: &[f64]| v.iter().fold(0.0, |a, x| a + x);
    let total = pnls.len();
    let wins: Vec<f64> = pnls.iter().copied().filter(|&p| p > 0.0).collect();
    let losses: Vec<f64> = pnls.iter().copied().filter(|&p| p < 0.0).collect();
    let win_rate = wins.len() as f64 / total as f64 * 100.0;
    let total_profit = if wins.is_empty() { 0.0 } else { py_sum(&wins) };
    let total_loss = if losses.is_empty() { 0.0 } else { py_sum(&losses).abs() };
    let profit_factor = if total_loss > 0.0 {
        total_profit / total_loss
    } else if total_profit > 0.0 {
        total_profit
    } else {
        1.0
    };
    let net = py_sum(pnls);
    let final_capital = initial + net;
    let total_return = ((final_capital - initial) / initial) * 100.0;

    let mut equity = vec![initial];
    for &p in pnls {
        equity.push(equity[equity.len() - 1] + p);
    }
    // `_calculate_max_drawdown`: a numpy float once any drawdown is found, Python's 0.0 otherwise
    let (mut peak, mut max_dd, mut numpy_dd) = (equity[0], 0.0, false);
    for &value in &equity {
        if value > peak {
            peak = value;
        }
        let dd = if peak > 0.0 { ((peak - value) / peak) * 100.0 } else { 0.0 };
        if dd > max_dd {
            max_dd = dd;
            numpy_dd = true;
        }
    }
    // `_calculate_sharpe_ratio`
    let returns: Vec<f64> = (1..equity.len())
        .map(|k| {
            let d = equity[k - 1];
            (equity[k] - d) / if d == 0.0 { 1.0 } else { d }
        })
        .filter(|r| r.is_finite())
        .collect();
    let sharpe = if returns.is_empty() || np_std(&returns, 0) == 0.0 {
        None
    } else {
        let per_year = if period_years != 0.0 { returns.len() as f64 / period_years } else { 252.0 };
        Some((np_mean(&returns) / np_std(&returns, 0)) * per_year.sqrt())
    };
    let avg_win = if wins.is_empty() { 0.0 } else { total_profit / wins.len() as f64 };
    let avg_loss = if losses.is_empty() { 0.0 } else { total_loss / losses.len() as f64 };
    let r = |x: f64| pyfloat::round(x, 2);
    json!({
        "final_capital": r(final_capital),
        "total_trades": total,
        "winning_trades": wins.len(),
        "losing_trades": losses.len(),
        "win_rate": r(win_rate),
        "profit_factor": r(profit_factor),
        "max_drawdown": if numpy_dd { pyfloat::np_round(max_dd, 2) } else { r(max_dd) },
        "sharpe_ratio": sharpe.map_or(0.0, |s| pyfloat::np_round(s, 2)),
        "total_return": r(total_return),
        "total_profit": r(total_profit),
        "total_loss": r(total_loss),
        "avg_win": r(avg_win),
        "avg_loss": r(avg_loss),
        "expectancy": r((avg_win * win_rate / 100.0) - (avg_loss * (100.0 - win_rate) / 100.0)),
    })
}

fn parse_day(s: &str) -> Result<NaiveDate, String> {
    NaiveDate::parse_from_str(s, "%Y-%m-%d").map_err(|e| format!("date {s}: {e}"))
}

/// `BacktestEngine.run_backtest`: Err with Python's message where it raises.
pub fn run(cfg: &Config, m1: &mut M1Cache, costs: &CostData) -> Result<Output, String> {
    let name = strategies::resolve_name(&cfg.strategy_name);
    if cfg.parameters.as_ref().is_some_and(|p| !p.is_empty()) {
        return Err("strategy parameters are not ported".into());
    }
    let (start, end) = (parse_day(&cfg.start_date)?, parse_day(&cfg.end_date)?);
    let us = |d: NaiveDate| d.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp() * 1_000_000;
    let (start_us, end_us) = (us(start), us(end));
    // shortcut: the timeframes the page offers (M5 to D1); M30 and W1 have no Rust loader frame yet.
    let primary_secs = match cfg.timeframe.as_str() {
        "M5" | "M15" | "H1" | "H4" | "D1" => tf_seconds(&cfg.timeframe).unwrap(),
        other => return Err(format!("timeframe {other} not ported")),
    };
    let primary = m1.frame(&cfg.symbol, primary_secs, start_us, end_us)?;
    if primary.is_empty() {
        return Err("No historical data available for M15".into());
    }
    let mut strategy = strategies::create(name, &cfg.symbol).ok_or_else(|| format!("Strategy not found: {}", cfg.strategy_name))?;

    let context = |m1: &mut M1Cache, symbol: &str, tf: &str| -> Result<Frame, String> {
        let bars = m1.frame(symbol, tf_seconds(tf).unwrap(), context_start_us(start_us, tf), end_us)?;
        // indicators only past 20 bars; fewer never reach the strategy (missing_runtime_inputs)
        Ok(Frame::backtest(bars))
    };
    let mut frames = Vec::new();
    for &tf in strategy.frames() {
        frames.push((tf, context(m1, &cfg.symbol, tf_name(tf))?));
    }
    let others = match strategy.others() {
        None => Others::None,
        // the "smt" spec (TJR): its pair, cut with the strategy's own frame of that timeframe
        Some((tf, names)) if name == "TJR" => {
            let pair = names.into_iter().next().expect("one SMT pair");
            let own = frames.iter().position(|(f, _)| *f == tf);
            Others::Smt { frame: context(m1, &pair, tf_name(tf))?, name: pair, tf: tf_name(tf), own }
        }
        Some((tf, names)) => {
            let mut list = Vec::new();
            for other in names {
                let frame = context(m1, &other, tf_name(tf))?;
                if !frame.bars.is_empty() {
                    list.push((other, frame));
                }
            }
            Others::Basket(tf, list)
        }
    };

    let mut engine = Engine {
        cfg,
        costs,
        spec: costs::execution(&cfg.symbol),
        primary: Frame::backtest(primary),
        primary_secs,
        positions: vec![0; frames.len()],
        frames,
        others,
        rng: Mt19937::python(cfg.seed),
        answers: Vec::new(),
        live_path: LIVE_PATH.contains(&name),
    };
    let trades = engine.simulate(strategy.as_mut());

    let years = (end - start).num_days() as f64 / 365.25;
    let pnls: Vec<f64> = trades.iter().map(|t| t.pnl).collect();
    let m = metrics(&pnls, cfg.initial_capital, years);
    let sum = |f: fn(&Trade) -> f64| trades.iter().map(f).fold(0.0, |a, x| a + x);
    let result = json!({
        "strategy_name": cfg.strategy_name, "symbol": cfg.symbol, "timeframe": cfg.timeframe,
        "initial_capital": cfg.initial_capital, "final_capital": m["final_capital"], "total_trades": m["total_trades"],
        "winning_trades": m["winning_trades"], "losing_trades": m["losing_trades"], "win_rate": m["win_rate"],
        "profit_factor": m["profit_factor"], "max_drawdown": m["max_drawdown"], "sharpe_ratio": m["sharpe_ratio"],
        "total_return": m["total_return"], "trades": &trades[..trades.len().min(200)], "result_type": "backtest",
        "error": null,
        "total_spread_cost": pyfloat::round(sum(|t| t.spread_cost), 2),
        "total_slippage_cost": pyfloat::round(sum(|t| t.slippage_cost), 2),
        "total_commission_cost": pyfloat::round(sum(|t| t.commission_cost), 2),
        "total_swap": pyfloat::round(sum(|t| t.swap), 2),
        "metadata": null,
    });
    Ok(Output { trades, metrics: m, result, answers: engine.answers })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_timedelta_minutes() {
        // timedelta(minutes=240 * 500 * 1.5 * 1.4): 175 days, the float's 3e-11 shortfall rounded away
        assert_eq!(timedelta_minutes_us(240.0 * 500.0 * 1.5 * 1.4), 175 * 86_400_000_000);
        assert_eq!(timedelta_minutes_us(1.5), 90_000_000);
    }

    #[test]
    fn metrics_of_no_trade_and_one_loss() {
        assert_eq!(metrics(&[], 10_000.0, 1.0)["profit_factor"], 1.0);
        let m = metrics(&[-50.0], 10_000.0, 1.0);
        assert_eq!((m["max_drawdown"].as_f64(), m["final_capital"].as_f64()), (Some(0.5), Some(9950.0)));
    }
}

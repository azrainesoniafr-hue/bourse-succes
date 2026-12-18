//! The validator's simulation loop: backend/strategy_validation/validator.py `StrategyValidator._simulate`,
//! with `_check_exit`, `_first_hit_on_m1`, `_close_at`, `_calc_pnl` and `_slice_named_dataframe_until`.

use crate::clock::{self, M15};
use crate::costs::{self, CostData, MAX_COST_SHARE_OF_STOP};
use crate::data::{self, Bars, Frame};
use crate::pyfloat;
use crate::sizing::live_lots;
use crate::strategies::{Side, Strategy, Tf, View, Window};
use serde::Serialize;

pub const INITIAL_CAPITAL: f64 = 10_000.0;
const WARMUP_BARS: usize = 50;
const M15_RISK_NORMAL_PCT: f64 = 1.0;
const M15_RISK_DRAWDOWN_PCT: f64 = 0.5;
const MIN_CONFIDENCE: f64 = 40.0; // BaseStrategy.validate_signal, as live refuses before any order

#[derive(Serialize, Clone, Debug)]
pub struct Trade {
    pub entry_time: String,
    pub exit_time: String,
    pub entry_price: f64,
    pub exit_price: f64,
    pub pnl: f64,
    pub return_pct: f64,
    pub exit_reason: &'static str,
    pub lot_size: f64,
    pub symbol: String,
    pub direction: &'static str,
    pub stop_loss: f64,
    pub initial_stop: f64,
    pub take_profit: f64,
    pub spread: f64,
}

struct Position {
    side: Side,
    entry_price: f64,
    sl: f64,
    tp: f64,
    lots: f64,
    entry_time: i64,
    pip: f64,
    exit_cost: f64,
    ask_shift: f64,
    spread: f64,
    commission: f64,
    signal_bar: usize,
    /// "sl" moves at break-even
    initial_stop: f64,
    /// Exits the signal asked for: break-even at this many R, and the time it closes at (`exit_server_time`).
    breakeven_r: Option<f64>,
    initial_risk: Option<f64>,
    exit_at: Option<i64>,
    /// The strategy's stop and target are numpy numbers (Strategy::numpy_levels): a P&L at them rounds numpy's way.
    sl_np: bool,
    tp_np: bool,
}

/// Everything one symbol's simulation reads.
pub struct Market<'a> {
    pub symbol: &'a str,
    pub m15: &'a Frame,
    /// Bars and loader columns of each `Strategy::frames()` timeframe, same order.
    pub frames: Vec<&'a Frame>,
    /// `Strategy::others()`: each other symbol's frame on that timeframe, same order.
    pub others: Vec<(&'a str, &'a Frame)>,
    pub m1: &'a Bars,
    pub costs: &'a CostData,
}

/// One answer of the strategy: (bar time, BUY / SELL / HOLD, confidence, stop, target), as py_ref.py records it.
pub type Answer = (i64, &'static str, f64, Option<f64>, Option<f64>);

pub struct Simulator<'a> {
    market: &'a Market<'a>,
    strategy: &'a mut dyn Strategy,
    positions: Vec<usize>,
    /// Every answer, in the order asked, when `record` is set.
    pub record: bool,
    pub answers: Vec<Answer>,
}

impl<'a> Simulator<'a> {
    pub fn new(market: &'a Market<'a>, strategy: &'a mut dyn Strategy) -> Self {
        let positions = vec![0; market.frames.len() + market.others.len()];
        Simulator { market, strategy, positions, record: false, answers: Vec::new() }
    }

    /// `ask(j)`: the strategy's signal at the close of bar j, or None where live does not ask.
    fn ask(&mut self, j: usize) -> Option<(crate::strategies::Signal, Option<(usize, usize)>)> {
        let m = self.market;
        let current_time = m.m15.bars.t[j];
        let closed_at = current_time + M15; // other frames are read up to the M15 bar's close
        let others_tf = self.strategy.others().map(|(tf, _)| tf);
        let tfs = self.strategy.frames().iter().copied().chain(m.others.iter().map(|_| others_tf.unwrap()));
        let frames = m.frames.iter().copied().chain(m.others.iter().map(|o| o.1));
        let whole_prefix = self.strategy.whole_prefix();
        let mut windows = Vec::with_capacity(m.frames.len() + m.others.len());
        for (k, (tf, frame)) in tfs.zip(frames).enumerate() {
            let bars = &frame.bars;
            let mut pos = self.positions[k];
            while pos < bars.len() && bars.t[pos] + tf.seconds() <= closed_at {
                pos += 1;
            }
            self.positions[k] = pos;
            // live's last closed bars, or all of them for a whole-prefix strategy
            let start = if whole_prefix { 0 } else { pos.saturating_sub(tf.runtime_bar_count() - 1) };
            let window = Window { frame, start, end: pos };
            // missing_runtime_inputs: absent or fewer closed bars than live reads
            if window.is_empty() || window.len() < tf.runtime_bar_count() - 1 {
                return None;
            }
            windows.push(window);
        }
        let others = m.others.iter().map(|o| o.0).zip(windows.split_off(m.frames.len())).collect();
        // live_lots reads kwargs["df_h4"], the H4 bars handed over, when the strategy has them
        let h4_range = self.strategy.frames().iter().position(|&tf| tf == Tf::H4).map(|k| (windows[k].start, windows[k].end));
        let view = View { m15: m.m15, j, frames: windows, symbol: m.symbol, today: clock::utc_day(current_time), others, live: None };
        let signal = self.strategy.analyze(&view);
        if self.record {
            let side = match signal.side {
                Some(Side::Buy) => "BUY",
                Some(Side::Sell) => "SELL",
                None => "HOLD",
            };
            self.answers.push((current_time, side, signal.confidence, signal.stop_loss, signal.take_profit));
        }
        Some((signal, h4_range))
    }

    /// `np`: the exit price is a np.float64, so is the P&L, and round() is numpy's (x * 10**n, rint, divided back).
    fn calc_pnl(&self, p: &Position, exit_price: f64, np: bool, pip_value: f64, exit_time: i64) -> (f64, f64) {
        let pip = p.pip.max(1e-12);
        let pips = match p.side {
            Side::Buy => (exit_price - p.exit_cost - p.entry_price) / pip,
            Side::Sell => (p.entry_price - exit_price - p.exit_cost) / pip,
        };
        let mut pnl = pips * pip_value * p.lots - p.commission;
        // The file's clock is the server's: its midnights are the rollovers.
        pnl += self.market.costs.swap_amount(
            self.market.symbol,
            p.side == Side::Buy,
            p.lots,
            p.entry_time,
            exit_time,
            p.entry_price,
        );
        let ret = pnl / INITIAL_CAPITAL * 100.0;
        if np {
            (pyfloat::np_round(pnl, 4), pyfloat::np_round(ret, 6))
        } else {
            (pyfloat::round(pnl, 4), pyfloat::round(ret, 6))
        }
    }

    fn trade(&self, p: &Position, exit_time: i64, exit_price: f64, pnl: f64, ret: f64, reason: &'static str) -> Trade {
        Trade {
            entry_time: clock::iso(p.entry_time),
            exit_time: clock::iso(exit_time),
            entry_price: p.entry_price,
            exit_price,
            pnl,
            return_pct: ret,
            exit_reason: reason,
            lot_size: p.lots,
            symbol: self.market.symbol.to_string(),
            direction: if p.side == Side::Buy { "buy" } else { "sell" },
            stop_loss: p.sl,
            initial_stop: p.initial_stop,
            take_profit: p.tp,
            spread: p.spread,
        }
    }

    /// `_check_exit`: stop, target, the signal's time exit, or None; moves the stop to the entry at break-even.
    fn check_exit(&self, p: &mut Position, i: usize) -> Option<&'static str> {
        let b = &self.market.m15.bars;
        let (hi, lo) = (b.high[i] + p.ask_shift, b.low[i] + p.ask_shift);
        let (sl_hit, tp_hit) = match p.side {
            Side::Buy => (lo <= p.sl, hi >= p.tp),
            Side::Sell => (hi >= p.sl, lo <= p.tp),
        };
        match (sl_hit, tp_hit) {
            (true, true) => return Some(self.first_hit_on_m1(p, b.t[i])),
            (true, false) => return Some("stop_loss"),
            (false, true) => return Some("take_profit"),
            _ => {}
        }
        if let Some(r) = p.breakeven_r.filter(|&r| r != 0.0) {
            // The bar is over when this runs: the new stop only counts from the next bar.
            let entry = p.entry_price;
            let reach = r * *p.initial_risk.get_or_insert((entry - p.sl).abs());
            let reached = match p.side {
                Side::Buy => hi >= entry + reach,
                Side::Sell => lo <= entry - reach,
            };
            if reached {
                p.sl = entry;
                p.sl_np = false; // the entry price is a float
            }
        }
        if let Some(at) = p.exit_at {
            if b.t[i] + M15 >= at {
                return Some("time_exit");
            }
        }
        // closed at this bar's close, as paper closes at market once the rule says so
        if self.strategy.rule_exit(self.market.symbol, b, i, p.side == Side::Buy) {
            return Some("rule_exit");
        }
        None
    }

    /// `_first_hit_on_m1`: the M1 bars say which came first; the stop when they cannot or in the same minute.
    fn first_hit_on_m1(&self, p: &Position, bar_time: i64) -> &'static str {
        let Some((highs, lows)) = data::m1_extremes(self.market.m1, bar_time, bar_time + M15) else {
            return "stop_loss";
        };
        let buying = p.side == Side::Buy;
        let stop_hit = |k: usize| {
            if buying { lows[k] + p.ask_shift <= p.sl } else { highs[k] + p.ask_shift >= p.sl }
        };
        let target_hit = |k: usize| {
            if buying { highs[k] + p.ask_shift >= p.tp } else { lows[k] + p.ask_shift <= p.tp }
        };
        let first_target = (0..highs.len()).find(|&k| target_hit(k));
        let first_stop = (0..highs.len()).find(|&k| stop_hit(k));
        match (first_target, first_stop) {
            (None, _) => "stop_loss",
            (Some(_), None) => "take_profit",
            (Some(t), Some(s)) => {
                if t < s { "take_profit" } else { "stop_loss" }
            }
        }
    }

    /// `_simulate(start_idx, end_idx=None)` over the whole M15 frame.
    pub fn run(&mut self, start_idx: usize) -> Vec<Trade> {
        self.run_range(start_idx, self.market.m15.bars.len())
    }

    /// `_simulate(start_idx, end_idx)`.
    pub fn run_range(&mut self, start_idx: usize, end_idx: usize) -> Vec<Trade> {
        let m = self.market;
        let bars = &m.m15.bars;
        let spec = costs::execution(m.symbol);
        let (pip, pv) = (spec.pip_size, spec.pip_value_per_lot);
        // MT5 bars are Bid prices: a buy fills at the Ask and leaves at the Bid; a sell's exits go off on the Ask.
        let hour_spread: Vec<f64> = (0..24).map(|h| m.costs.spread_at(m.symbol, h)).collect();
        let bar_spread: Vec<f64> = bars.t.iter().map(|&t| hour_spread[clock::hour(t) as usize]).collect();
        let slippage = spec.slippage_pips * pip / 2.0;

        let mut trades = Vec::new();
        let mut capital = INITIAL_CAPITAL;
        let mut position: Option<Position> = None;
        let mut last_entry: Option<(usize, Side)> = None;
        let actual_start = start_idx.max(WARMUP_BARS);
        let (mut last_sim_date, mut last_utc_day) = (None, None);
        self.strategy.reset_daily_state();
        let (mut server_day_start, mut utc_day_start) = (actual_start, actual_start);

        for i in actual_start..end_idx {
            let current_time = bars.t[i];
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
            // Caps keyed on the bar's (server) day or on date.today()'s UTC day: both days' bars count.
            let day_start = server_day_start.min(utc_day_start);

            if let Some(mut p) = position.take() {
                let spread = bar_spread[i];
                if p.side == Side::Sell {
                    p.ask_shift = spread; // watched on this bar's Ask
                }
                match self.check_exit(&mut p, i) {
                    Some(reason) => {
                        let (exit_price, np) = match reason {
                            "take_profit" => (p.tp, p.tp_np),
                            // A stop is a market order: a gap through it fills at the open (a float: min and max
                            // keep their first argument on a tie).
                            "stop_loss" => match p.side {
                                Side::Buy => (pyfloat::min(bars.open[i], p.sl), p.sl_np && p.sl < bars.open[i]),
                                Side::Sell => {
                                    (pyfloat::max(bars.open[i] + spread, p.sl), p.sl_np && p.sl > bars.open[i] + spread)
                                }
                            },
                            _ => match p.side {
                                Side::Buy => (bars.close[i], false),
                                Side::Sell => (bars.close[i] + spread, false),
                            },
                        };
                        let (pnl, ret) = self.calc_pnl(&p, exit_price, np, pv, current_time);
                        trades.push(self.trade(&p, current_time, exit_price, pnl, ret, reason));
                        capital += pnl;
                        // Live asks at every closed bar in a position too; only the exit day's caps can still
                        // matter, so those bars are asked now, in order, before this one.
                        for j in (p.signal_bar + 1).max(day_start)..i {
                            self.ask(j);
                        }
                        // flat now: this bar is analysed at its close below
                    }
                    None => {
                        position = Some(p);
                        continue;
                    }
                }
            }

            if i + 1 >= end_idx {
                continue; // needs a next bar to fill on
            }
            let Some((sig, h4_range)) = self.ask(i) else { continue };
            let (breakeven_r, exit_at) = self.strategy.signal_exits();
            let (sl_np, tp_np) = self.strategy.numpy_levels();
            let Some(side) = sig.side else { continue };
            if sig.confidence < MIN_CONFIDENCE {
                continue;
            }
            let (Some(stop), Some(target)) = (sig.stop_loss, sig.take_profit) else { continue };
            // Live's SignalValidator: same side under 900 s after an order.
            if last_entry == Some((i - 1, side)) {
                continue;
            }
            if clock::pre_close_block(m.symbol, bars.t[i + 1]) {
                continue;
            }
            let next_open = bars.open[i + 1];
            let spread = bar_spread[i + 1];
            let entry = match side {
                Side::Buy => next_open + spread + slippage,
                Side::Sell => next_open - slippage,
            };
            let geometry_ok = match side {
                Side::Buy => stop < entry && entry < target,
                Side::Sell => target < entry && entry < stop,
            };
            if !geometry_ok {
                continue;
            }
            if (entry - stop).abs() < pip * 2.0 {
                continue;
            }
            if m.costs.cost_share_of_stop(m.symbol, entry, stop, clock::hour(bars.t[i + 1])) > MAX_COST_SHARE_OF_STOP {
                continue;
            }
            let risk_pct = if capital >= INITIAL_CAPITAL { M15_RISK_NORMAL_PCT } else { M15_RISK_DRAWDOWN_PCT };
            let risk_amount = pyfloat::min(capital, INITIAL_CAPITAL) * (risk_pct / 100.0);
            let h4 = h4_range.map(|(s, e)| {
                let k = self.strategy.frames().iter().position(|&tf| tf == Tf::H4).unwrap();
                let b = &m.frames[k].bars;
                (&b.high[s..e], &b.low[s..e], &b.close[s..e])
            });
            let lots = live_lots(m.symbol, entry, stop, risk_amount, pv / pip, h4);
            if lots <= 0.0 {
                continue;
            }
            position = Some(Position {
                side,
                entry_price: entry,
                sl: stop,
                tp: target,
                lots,
                entry_time: current_time,
                pip,
                exit_cost: slippage,
                ask_shift: if side == Side::Buy { 0.0 } else { spread },
                spread,
                commission: costs::commission_per_lot(m.symbol, entry) * lots,
                signal_bar: i,
                initial_stop: stop,
                breakeven_r,
                initial_risk: None,
                exit_at,
                sl_np,
                tp_np,
            });
            last_entry = Some((i, side));
        }

        if let Some(p) = position {
            if end_idx > 0 {
                // `_close_at(end_idx - 1, "end_of_period")`
                let i = end_idx - 1;
                let exit_price = bars.close[i] + p.ask_shift;
                let (pnl, ret) = self.calc_pnl(&p, exit_price, false, pv, bars.t[i]);
                trades.push(self.trade(&p, bars.t[i], exit_price, pnl, ret, "end_of_period"));
            }
        }
        trades
    }
}

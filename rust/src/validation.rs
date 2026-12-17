//! The validation around the simulation: backend/strategy_validation/performance_calculator.py and the parts of
//! validator.py `StrategyValidator.validate` that read only the trades (walk-forward windows, stress costs, years).
//!
//! numpy's sums are pairwise (`np_sum`), as add.reduce does on a contiguous float64 array: same order, same bits.

use crate::clock;
use crate::costs;
use crate::costs::CostData;
use crate::data::{self, Bars, Frame};
use crate::normal;
use crate::nprandom::Generator;
use crate::pyfloat::{self, round};
use crate::sklearn_rf::Mt19937;
use crate::sim::{Market, Simulator, Trade, INITIAL_CAPITAL};
use crate::strategies::Strategy;
use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime};
use std::collections::BTreeMap;

pub const TRADING_DAYS_PER_YEAR: f64 = 252.0;
pub const N_PERMUTATIONS_DEFAULT: usize = 1000;
pub const MIN_TRADES_FOR_SHARPE: usize = 10;
const WF_TRAIN_MONTHS: i32 = 3;
const WF_TEST_MONTHS: i32 = 1;
const RANDOM_DRAWS: usize = 200;
const FTMO_PATHS: usize = 2_000;
const WEEK: i64 = 7 * 86_400;
// Approval thresholds (validator.py)
pub(crate) const THRESHOLD_IS_SHARPE: f64 = 0.5;
pub(crate) const THRESHOLD_IS_PVALUE: f64 = 0.05;
const THRESHOLD_WF_PVALUE: f64 = 0.05;
pub(crate) const THRESHOLD_DEFLATED_SHARPE: f64 = 0.95;
const THRESHOLD_WF_PASS_RATE: f64 = 0.50;
// Criterion 3 counts only the windows with 2 trades or more, and needs 12 of them (owner, 2026-12-16).
const WF_MIN_WINDOW_TRADES: usize = 2;
const WF_MIN_TRADED_WINDOWS: usize = 12;
pub(crate) const THRESHOLD_YEARS_POSITIVE: f64 = 0.6;
const THRESHOLD_RANDOM_P: f64 = 0.05;
const THRESHOLD_EXITS_POSITIVE: f64 = 0.75;
const THRESHOLD_FTMO_BREACH: f64 = 0.05;
// p99 of the loss from the starting balance, as FTMO counts its max loss (owner, 2026-12-16), not from the peak.
const THRESHOLD_FTMO_LOSS_P99: f64 = 8.0;
/// `FTMO_RISKS_PCT` (owner, 2026-12-17): risk a trade tried in order, the pair judged at the first that passes.
pub const FTMO_RISKS_PCT: [f64; 3] = [1.0, 0.5, 0.25];

/// numpy's pairwise sum (`DOUBLE_pairwise_sum`), plus the 0.0 identity add.reduce starts from.
pub fn np_sum(a: &[f64]) -> f64 {
    0.0 + pairwise(a)
}

fn pairwise(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = -0.0;
        for &x in a {
            res += x;
        }
        res
    } else if n <= 128 {
        let mut r = [0.0; 8];
        r.copy_from_slice(&a[..8]);
        let mut i = 8;
        while i < n - n % 8 {
            for k in 0..8 {
                r[k] += a[i + k];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        pairwise(&a[..n2]) + pairwise(&a[n2..])
    }
}

pub fn np_mean(a: &[f64]) -> f64 {
    np_sum(a) / a.len() as f64
}

/// `a.std(ddof=ddof)`: numpy's `_var` (mean, squared deviations, their sum over n - ddof), then the root.
pub fn np_std(a: &[f64], ddof: usize) -> f64 {
    let mean = np_mean(a);
    let sq: Vec<f64> = a.iter().map(|&x| (x - mean) * (x - mean)).collect();
    (np_sum(&sq) / a.len().saturating_sub(ddof) as f64).sqrt()
}

/// Share of `true` (np.mean of a bool array).
pub(crate) fn share(flags: impl Iterator<Item = bool>) -> f64 {
    let (mut yes, mut n) = (0usize, 0usize);
    for f in flags {
        yes += f as usize;
        n += 1;
    }
    yes as f64 / n as f64
}

/// `compute_sharpe`: mean / std(ddof=1) * sqrt(annualize_factor), finite values only.
pub fn compute_sharpe(returns: &[f64], annualize_factor: f64) -> f64 {
    let arr: Vec<f64> = returns.iter().copied().filter(|x| x.is_finite()).collect();
    if arr.len() < 2 {
        return 0.0;
    }
    let std = np_std(&arr, 1);
    if std == 0.0 {
        return 0.0;
    }
    np_mean(&arr) / std * annualize_factor.sqrt()
}

/// `compute_max_drawdown`: positive percentage.
pub fn compute_max_drawdown(equity: &[f64]) -> f64 {
    if equity.len() < 2 {
        return 0.0;
    }
    let mut peak = f64::NEG_INFINITY;
    let mut worst = f64::NEG_INFINITY;
    for &e in equity {
        peak = if e > peak || peak.is_nan() { e } else { peak };
        let dd = (peak - e) / pyfloat::max(peak, 1e-10) * 100.0;
        worst = if dd > worst { dd } else { worst };
    }
    worst
}

/// `compute_metrics` (the keys the validation reads).
pub struct Metrics {
    pub sharpe: f64,
    pub max_drawdown: f64,
    pub win_rate: f64,
    pub profit_factor: f64,
    pub total_return: f64,
    pub total_trades: usize,
    pub winning_trades: usize,
    pub losing_trades: usize,
    pub final_capital: f64,
    pub equity_curve: Vec<f64>,
    pub trade_returns: Vec<f64>,
}

pub fn compute_metrics(pnls: &[f64], rets: &[f64], initial: f64, period_years: Option<f64>) -> Metrics {
    if pnls.is_empty() {
        return Metrics {
            sharpe: 0.0,
            max_drawdown: 0.0,
            win_rate: 0.0,
            profit_factor: 0.0,
            total_return: 0.0,
            total_trades: 0,
            winning_trades: 0,
            losing_trades: 0,
            final_capital: initial,
            equity_curve: vec![initial],
            trade_returns: Vec::new(),
        };
    }
    let wins: Vec<f64> = pnls.iter().copied().filter(|&p| p > 0.0).collect();
    let losses: Vec<f64> = pnls.iter().copied().filter(|&p| p < 0.0).collect();
    let mut equity = Vec::with_capacity(pnls.len() + 1);
    equity.push(initial);
    let mut cum = 0.0;
    for (k, &p) in pnls.iter().enumerate() {
        cum = if k == 0 { p } else { cum + p };
        equity.push(cum + initial);
    }
    let gross_profit = if wins.is_empty() { 0.0 } else { np_sum(&wins) };
    let gross_loss = if losses.is_empty() { 0.0 } else { np_sum(&losses).abs() };
    let profit_factor = if gross_loss > 0.0 {
        gross_profit / gross_loss
    } else if gross_profit > 0.0 {
        999.0
    } else {
        0.0
    };
    let final_capital = *equity.last().unwrap();
    let total_return = (final_capital - initial) / initial * 100.0;
    let n = pnls.len();
    // per-trade returns: annualised by trades per year (`if period_years`: None or 0 gives 252)
    let af = match period_years {
        Some(y) if y != 0.0 => n as f64 / y,
        _ => TRADING_DAYS_PER_YEAR,
    };
    Metrics {
        sharpe: round(compute_sharpe(rets, af), 4),
        max_drawdown: round(compute_max_drawdown(&equity), 4),
        win_rate: round(wins.len() as f64 / n as f64 * 100.0, 2),
        profit_factor: round(profit_factor, 4),
        total_return: round(total_return, 4),
        total_trades: n,
        winning_trades: wins.len(),
        losing_trades: losses.len(),
        final_capital: round(final_capital, 2),
        equity_curve: equity,
        trade_returns: rets.to_vec(),
    }
}

pub fn trade_metrics(trades: &[Trade], period_years: Option<f64>) -> Metrics {
    let pnls: Vec<f64> = trades.iter().map(|t| t.pnl).collect();
    let rets: Vec<f64> = trades.iter().map(|t| t.return_pct).collect();
    compute_metrics(&pnls, &rets, INITIAL_CAPITAL, period_years)
}

/// `run_permutation_test`: circular block bootstrap of the trade returns, runs of about n^(1/3) trades.
pub struct Permutation {
    pub actual_sharpe: f64,
    pub p_value: f64,
    pub permuted_mean: f64,
    pub permuted_std: f64,
}

pub fn run_permutation_test(trade_returns: &[f64], n_permutations: usize, rng_seed: u32) -> Permutation {
    let arr: Vec<f64> = trade_returns.iter().copied().filter(|x| x.is_finite()).collect();
    let actual = compute_sharpe(&arr, TRADING_DAYS_PER_YEAR);
    if arr.len() < 2 {
        return Permutation { actual_sharpe: 0.0, p_value: 1.0, permuted_mean: 0.0, permuted_std: 0.0 };
    }
    let mut rng = Generator::new(rng_seed);
    let n = arr.len();
    // round(n ** (1/3)): never near a half for an integer n, so the platform's pow cannot change it
    let run = ((n as f64).powf(1.0 / 3.0).round() as usize).max(1);
    let k = n.div_ceil(run);
    let mut sharpes = Vec::with_capacity(n_permutations);
    let mut sample = Vec::with_capacity(k * run);
    for _ in 0..n_permutations {
        sample.clear();
        for _ in 0..k {
            let s = rng.integers(0, n as i64) as usize;
            for o in 0..run {
                sample.push(arr[(s + o) % n]);
            }
        }
        sample.truncate(n);
        sharpes.push(compute_sharpe(&sample, TRADING_DAYS_PER_YEAR));
    }
    let below = sharpes.iter().filter(|&&s| s <= 0.0).count();
    let p_value = (below + 1) as f64 / (n_permutations + 1) as f64;
    Permutation {
        actual_sharpe: round(actual, 4),
        p_value: round(p_value, 4),
        permuted_mean: round(np_mean(&sharpes), 4),
        permuted_std: round(np_std(&sharpes, 0), 4),
    }
}

/// x**k correctly rounded (k = 3 or 4), as glibc's pow gives it.
/// shortcut: numpy on this AVX-512 CPU takes Intel SVML's pow, 1 ULP off in about 3 % of the values; only the
/// Deflated Sharpe reads these, rounded to 4 decimals, where an ULP never shows. Port SVML if a result ever differs.
fn pow_cr(x: f64, k: u32) -> f64 {
    let h = x * x;
    let l = x.mul_add(x, -h); // x*x = h + l exactly
    match k {
        3 => {
            let h3 = h * x;
            let l3 = h.mul_add(x, -h3);
            h3 + (l3 + l * x)
        }
        4 => {
            let h4 = h * h;
            let l4 = h.mul_add(h, -h4);
            h4 + (l4 + 2.0 * h * l)
        }
        _ => unreachable!("only cubes and fourth powers"),
    }
}

/// `deflated_sharpe` (Bailey & Lopez de Prado), per-trade Sharpe against the best of n_trials strategies without edge.
pub fn deflated_sharpe(returns: &[f64], n_trials: u64) -> f64 {
    let arr: Vec<f64> = returns.iter().copied().filter(|x| x.is_finite()).collect();
    let n = arr.len();
    if n < 30 || n_trials < 2 {
        return 0.0;
    }
    let std = np_std(&arr, 1);
    if std == 0.0 {
        return 0.0;
    }
    let mean = np_mean(&arr);
    let sr = mean / std;
    let z: Vec<f64> = arr.iter().map(|&x| (x - mean) / std).collect();
    let z3: Vec<f64> = z.iter().map(|&v| pow_cr(v, 3)).collect();
    let z4: Vec<f64> = z.iter().map(|&v| pow_cr(v, 4)).collect();
    let (skew, kurtosis) = (np_mean(&z3), np_mean(&z4));
    let gamma = 0.5772156649;
    let nt = n_trials as f64;
    let e_max = (1.0 / (n - 1) as f64).sqrt()
        * ((1.0 - gamma) * normal::inv_cdf(1.0 - 1.0 / nt) + gamma * normal::inv_cdf(1.0 - 1.0 / (nt * std::f64::consts::E)));
    let se = (pyfloat::max(1.0 - skew * sr + (kurtosis - 1.0) / 4.0 * sr * sr, 1e-12) / (n - 1) as f64).sqrt();
    round(normal::cdf((sr - e_max) / se), 4)
}

pub fn parse_time(iso: &str) -> NaiveDateTime {
    NaiveDateTime::parse_from_str(&iso[..19], "%Y-%m-%dT%H:%M:%S").expect("trade time")
}

/// `weekly_returns`: percent return per week, by the Monday of each exit.
pub fn weekly_returns(trades: &[Trade]) -> BTreeMap<String, f64> {
    let mut weeks: BTreeMap<String, f64> = BTreeMap::new();
    for t in trades {
        let day = parse_time(&t.exit_time).date();
        let monday = day - Duration::days(day.weekday().num_days_from_monday() as i64);
        *weeks.entry(monday.format("%Y-%m-%d").to_string()).or_insert(0.0) += t.return_pct;
    }
    weeks.into_iter().map(|(k, v)| (k, round(v, 4))).collect()
}

/// `pack_trades`: entry and exit (epoch seconds), side and percent return of each trade.
pub fn pack_trades(trades: &[Trade]) -> serde_json::Value {
    let epoch = |s: &str| parse_time(s).and_utc().timestamp();
    serde_json::json!({
        "entry": trades.iter().map(|t| epoch(&t.entry_time)).collect::<Vec<_>>(),
        "exit": trades.iter().map(|t| epoch(&t.exit_time)).collect::<Vec<_>>(),
        "buy": trades.iter().map(|t| t.direction == "buy").collect::<Vec<_>>(),
        "ret": trades.iter().map(|t| round(t.return_pct, 6)).collect::<Vec<_>>(),
    })
}

/// `_finite`: rounded to 4, None for NaN or infinity.
pub(crate) fn finite(x: f64) -> Option<f64> {
    x.is_finite().then(|| round(x, 4))
}

/// `stop_value_per_lot`: (what the stop distance is worth on one lot, its round-trip commission); 1 R is their sum.
pub fn stop_value_per_lot(symbol: &str, entry: f64, stop: f64) -> (f64, f64) {
    let e = costs::execution(symbol);
    ((entry - stop).abs() / e.pip_size * e.pip_value_per_lot, costs::commission_per_lot(symbol, entry))
}

/// The part of `_trade_controls` read from the trades alone: return per trade, R per trade and `year_controls`.
pub fn trade_controls_base(trades: &[Trade]) -> serde_json::Value {
    let returns: Vec<f64> = trades.iter().map(|t| t.return_pct).collect();
    let rs: Vec<f64> = trades
        .iter()
        .map(|t| {
            let (stop, commission) = stop_value_per_lot(&t.symbol, t.entry_price, t.initial_stop);
            t.pnl / (t.lot_size * (stop + commission))
        })
        .collect();
    let rows: Vec<(i32, f64, f64)> = trades.iter().map(|t| (parse_time(&t.entry_time).year(), t.return_pct, t.pnl)).collect();
    let mut out = year_controls(&rows);
    out["return_per_trade"] = serde_json::json!([returns.len(),
                                                 if returns.is_empty() { None } else { finite(np_mean(&returns)) },
                                                 if returns.len() > 1 { finite(np_std(&returns, 1)) } else { None }]);
    out["r_per_trade"] = serde_json::json!([rs.len(),
                                            if rs.is_empty() { None } else { finite(np_mean(&rs)) },
                                            if rs.len() > 1 { finite(np_std(&rs, 1)) } else { None }]);
    out
}

/// `year_controls` on (entry year, return %, P&L) rows: mean trade a year, the share of years (10 trades or more)
/// above zero, P&L without the 5 best trades.
pub fn year_controls(rows: &[(i32, f64, f64)]) -> serde_json::Value {
    let mut by_year: Vec<(i32, Vec<f64>)> = Vec::new(); // dict order: first entry of each year
    for &(y, ret, _) in rows {
        match by_year.iter_mut().find(|(k, _)| *k == y) {
            Some((_, v)) => v.push(ret),
            None => by_year.push((y, vec![ret])),
        }
    }
    let year_means: Vec<f64> = by_year.iter().filter(|(_, v)| v.len() >= 10).map(|(_, v)| np_mean(v)).collect();
    let mut years: Vec<&(i32, Vec<f64>)> = by_year.iter().collect();
    years.sort_by_key(|(y, _)| *y);
    let years: serde_json::Map<String, serde_json::Value> = years
        .iter()
        .map(|(y, v)| (y.to_string(), serde_json::json!([v.len(), round(np_mean(v), 6)])))
        .collect();
    let mut pnl: Vec<f64> = rows.iter().map(|r| r.2).collect();
    pnl.sort_by(|a, b| a.partial_cmp(b).expect("finite P&L"));
    let without_best5 = if pnl.len() > 5 { round(pnl[..pnl.len() - 5].iter().fold(0.0, |s, &p| s + p), 2) } else { 0.0 };
    serde_json::json!({
        "years": years,
        "years_positive_share": if year_means.is_empty() { 0.0 } else { round(share(year_means.iter().map(|&m| m > 0.0)), 4) },
        "without_best5_pnl": without_best5,
    })
}

/// `np.nanmean`: NaN counted as 0 in the (pairwise) sum, divided by the number of values that are not NaN.
fn nanmean(a: &[f64]) -> f64 {
    let zeroed: Vec<f64> = a.iter().map(|&x| if x.is_nan() { 0.0 } else { x }).collect();
    np_sum(&zeroed) / a.iter().filter(|x| !x.is_nan()).count() as f64
}

/// `_replay` for one trade: R with its stop and target only, filled at the open of bar `f` plus `side_cost`; out at
/// the stop (the open when it gaps through; the stop wins a bar holding both), the target, or the last close before
/// `cap` bars or the end of the data. NaN when `f` is past the data.
fn replay_one(b: &Bars, f: usize, d: f64, stop_frac: f64, target_frac: f64, cap: usize, side_cost: f64) -> f64 {
    let end = cap.min(b.len().saturating_sub(f));
    if end == 0 {
        return f64::NAN;
    }
    let price = b.open[f] + d * side_cost;
    let risk = stop_frac * price;
    let stop = price - d * risk;
    let target = price + d * target_frac * price;
    let buy = d > 0.0;
    let mut exit = b.close[f + end - 1];
    for k in f..f + end {
        if if buy { b.low[k] <= stop } else { b.high[k] >= stop } {
            exit = if buy { pyfloat::min(b.open[k], stop) } else { pyfloat::max(b.open[k], stop) };
            break;
        }
        if if buy { b.high[k] >= target } else { b.low[k] <= target } {
            exit = target;
            break;
        }
    }
    (d * (exit - price) - side_cost) / risk
}

/// `_trade_controls`: years, without the 5 best trades, random entries (200 draws of whole-week shifts), stop and
/// target ±20 %.
pub fn trade_controls(trades: &[Trade], bars: &Bars, symbol: &str) -> serde_json::Value {
    let mut out = trade_controls_base(trades);
    out["random_entries_p_value"] = serde_json::json!(1.0);
    out["exits_20pct_positive_share"] = serde_json::json!(0.0);
    if trades.len() < MIN_TRADES_FOR_SHARPE {
        return out;
    }
    let t = &bars.t;
    let n = t.len();
    let index_of = |s: &str| t.binary_search(&parse_time(s).and_utc().timestamp()).map_or(-1, |i| i as i64);
    let spec = costs::execution(symbol);
    struct Row {
        fill: usize,
        d: f64,
        stop: f64,
        target: f64,
        cost: f64,
        held: i64,
    }
    let rows: Vec<Row> = trades
        .iter()
        .filter_map(|tr| {
            let fill = index_of(&tr.entry_time) + 1;
            let stop = (tr.entry_price - tr.initial_stop).abs() / tr.entry_price;
            let target = (tr.take_profit - tr.entry_price).abs() / tr.entry_price;
            let ok = fill > 0 && (fill as usize) < n && stop > 0.0 && target > 0.0;
            ok.then(|| Row {
                fill: fill as usize,
                d: if tr.direction == "buy" { 1.0 } else { -1.0 },
                stop,
                target,
                cost: (tr.spread + spec.slippage_pips * spec.pip_size) / 2.0,
                held: index_of(&tr.exit_time) - fill + 1,
            })
        })
        .collect();
    if rows.len() < MIN_TRADES_FOR_SHARPE {
        return out;
    }
    let cap = rows.iter().map(|r| r.held).max().unwrap().clamp(16, 2880) as usize;
    let mean_r = |a: f64, b: f64| -> f64 {
        let r: Vec<f64> = rows.iter().map(|r| replay_one(bars, r.fill, r.d, r.stop * a, r.target * b, cap, r.cost)).collect();
        nanmean(&r)
    };
    let observed = mean_r(1.0, 1.0);
    let moved: Vec<f64> = [(0.8, 0.8), (1.2, 1.2), (0.8, 1.2), (1.2, 0.8)].iter().map(|&(a, b)| mean_r(a, b)).collect();
    let mut draws = Vec::new();
    // int(Timedelta / Timedelta): nanoseconds as floats, divided
    let weeks = ((t[n - 1] - t[0]) as f64 * 1e9 / (WEEK as f64 * 1e9)) as i64;
    if weeks > 8 && observed.is_finite() {
        let mut rng = Generator::new(7);
        let span = weeks * WEEK;
        for _ in 0..RANDOM_DRAWS {
            let shift = rng.integers(4, weeks - 4) * WEEK;
            let r: Vec<f64> = rows
                .iter()
                .filter_map(|r| {
                    let at = t[0] + (t[r.fill] - t[0] + shift).rem_euclid(span);
                    let k = t.binary_search(&at).ok()?;
                    Some(replay_one(bars, k, r.d, r.stop, r.target, cap, r.cost))
                })
                .collect();
            if !r.is_empty() && r.iter().any(|x| x.is_finite()) {
                draws.push(nanmean(&r));
            }
        }
    }
    out["replay_mean_r"] = serde_json::json!(finite(observed));
    out["random_mean_r"] = serde_json::json!(if draws.is_empty() { None } else { finite(np_mean(&draws)) });
    out["random_draws"] = serde_json::json!(draws.len());
    out["exits_20pct_mean_r"] = serde_json::json!(moved.iter().map(|&m| finite(m)).collect::<Vec<_>>());
    out["exits_20pct_positive_share"] = serde_json::json!(share(moved.iter().map(|&m| m > 0.0)));
    if !draws.is_empty() {
        let above = draws.iter().filter(|&&d| d >= observed).count();
        out["random_entries_p_value"] = serde_json::json!(round((above + 1) as f64 / (draws.len() + 1) as f64, 4));
    }
    out
}

/// `np.percentile(a, q)`, linear method.
fn percentile(sorted: &[f64], q: f64) -> f64 {
    let n = sorted.len();
    let vi = (n - 1) as f64 * (q / 100.0);
    if vi >= (n - 1) as f64 {
        return sorted[n - 1];
    }
    let prev = vi.floor();
    let (a, b) = (sorted[prev as usize], sorted[prev as usize + 1]);
    let g = vi - prev;
    let diff = b - a;
    if g >= 0.5 { b - diff * (1.0 - g) } else { a + diff * g }
}

/// `ftmo_risk_paths(day_r, n_paths, target_pct=10, risk_pct, drawdown_risk_pct=risk_pct / 2)`: accounts rebuilt from
/// circular blocks of trading days, sized like live, with the daily stop, the 5 % daily and 10 % total limits.
pub fn ftmo_risk_paths(day_r: &[Vec<f64>], n_paths: usize, target_pct: f64, risk_pct: f64) -> serde_json::Value {
    let days: Vec<&Vec<f64>> = day_r.iter().filter(|d| !d.is_empty()).collect();
    let n = days.len();
    if n < 20 {
        return serde_json::json!({"paths": 0, "days": n});
    }
    let width = days.iter().map(|d| d.len()).max().unwrap();
    let (drawdown_risk_pct, daily_stop_pct, daily_loss_pct, max_loss_pct) = (risk_pct / 2.0, 4.0, 5.0, 10.0);
    let horizon = n;
    let block = ((n as f64).powf(1.0 / 3.0).round() as usize).max(1);
    let cols = horizon.div_ceil(block);
    let mut rng = Generator::new(0);
    let starts: Vec<usize> = (0..n_paths * cols).map(|_| rng.integers(0, n as i64) as usize).collect();
    let (mut bal_all, mut dd_all) = (Vec::with_capacity(n_paths), Vec::with_capacity(n_paths));
    let mut loss_all = Vec::with_capacity(n_paths);
    let (mut daily_n, mut total_n, mut breach_n, mut passed_n) = (0usize, 0usize, 0usize, 0usize);
    for p in 0..n_paths {
        let (mut bal, mut peak, mut max_dd, mut worst) = (1.0f64, 1.0f64, 0.0f64, 1.0f64);
        let mut alive = true;
        let (mut daily_hit, mut total_hit, mut passed) = (false, false, false);
        for d in 0..horizon {
            let row = days[(starts[p * cols + d / block] + d % block) % n];
            let (start, mut low) = (bal, bal);
            for j in 0..width {
                let r = row.get(j).copied().unwrap_or(0.0);
                let trading = alive && start - bal < daily_stop_pct / 100.0;
                let pct = if bal >= 1.0 { risk_pct } else { drawdown_risk_pct } / 100.0;
                if trading {
                    bal = bal + r * pct * pyfloat::min(bal, 1.0);
                }
                low = pyfloat::min(low, bal);
                peak = pyfloat::max(peak, bal);
                max_dd = pyfloat::max(max_dd, peak - bal);
                worst = pyfloat::min(worst, bal);
            }
            let day_breach = alive && start - low >= daily_loss_pct / 100.0;
            let total_breach = alive && low <= 1.0 - max_loss_pct / 100.0;
            daily_hit |= day_breach;
            total_hit |= total_breach;
            alive &= !(day_breach || total_breach);
            let done = alive && bal >= 1.0 + target_pct / 100.0;
            passed |= done;
            alive &= !done;
        }
        bal_all.push(bal - 1.0);
        dd_all.push(max_dd);
        loss_all.push(1.0 - worst);
        daily_n += daily_hit as usize;
        total_n += total_hit as usize;
        breach_n += (daily_hit || total_hit) as usize;
        passed_n += passed as usize;
    }
    bal_all.sort_by(|a, b| a.partial_cmp(b).unwrap());
    dd_all.sort_by(|a, b| a.partial_cmp(b).unwrap());
    loss_all.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let pct_of = |a: &[f64], q: f64| round(percentile(a, q) * 100.0, 2);
    let rate = |k: usize| round(k as f64 / n_paths as f64, 4);
    serde_json::json!({
        "paths": n_paths,
        "days": horizon,
        "block_days": block,
        "max_dd_pct": {"p50": pct_of(&dd_all, 50.0), "p95": pct_of(&dd_all, 95.0), "p99": pct_of(&dd_all, 99.0)},
        "loss_from_start_pct": {"p50": pct_of(&loss_all, 50.0), "p95": pct_of(&loss_all, 95.0), "p99": pct_of(&loss_all, 99.0)},
        "p_daily_limit": rate(daily_n),
        "p_total_limit": rate(total_n),
        "p_breach": rate(breach_n),
        "p_target": rate(passed_n),
        "final_return_pct": {"p5": pct_of(&bal_all, 5.0), "p50": pct_of(&bal_all, 50.0), "p95": pct_of(&bal_all, 95.0)},
    })
}

/// `_ftmo_paths`: each trade's R (net P&L over the dollars at its first stop), booked on its FTMO exit day (server
/// clock - 1 h).
pub fn ftmo_paths(trades: &[Trade], symbol: &str, risk_pct: f64) -> serde_json::Value {
    let spec = costs::execution(symbol);
    let mut sorted: Vec<&Trade> = trades.iter().collect();
    sorted.sort_by(|a, b| a.exit_time.cmp(&b.exit_time)); // stable, like sorted()
    let mut day_r: Vec<(NaiveDate, Vec<f64>)> = Vec::new();
    for t in sorted {
        let stop = (t.entry_price - t.initial_stop).abs();
        let risk = stop / spec.pip_size * spec.pip_value_per_lot * t.lot_size;
        if risk > 0.0 {
            let day = (parse_time(&t.exit_time) - Duration::hours(1)).date();
            match day_r.iter_mut().find(|(d, _)| *d == day) {
                Some((_, v)) => v.push(t.pnl / risk),
                None => day_r.push((day, vec![t.pnl / risk])),
            }
        }
    }
    let days: Vec<Vec<f64>> = day_r.into_iter().map(|(_, v)| v).collect();
    ftmo_risk_paths(&days, FTMO_PATHS, 10.0, risk_pct)
}

fn mc_equity(pnls: &[f64]) -> Vec<f64> {
    let mut eq = Vec::with_capacity(pnls.len() + 1);
    eq.push(INITIAL_CAPITAL);
    for &p in pnls {
        eq.push(eq[eq.len() - 1] + p);
    }
    eq
}

/// `MonteCarloSimulator._calc_sharpe`: returns on the running equity, ddof 1, sqrt(252).
fn mc_sharpe(pnls: &[f64]) -> f64 {
    if pnls.len() < 2 {
        return 0.0;
    }
    let mut returns = Vec::with_capacity(pnls.len());
    let mut eq = INITIAL_CAPITAL;
    for &p in pnls {
        if eq > 0.0 {
            returns.push(p / eq);
        }
        eq += p;
    }
    if returns.is_empty() {
        return 0.0;
    }
    let std = np_std(&returns, 1);
    if std == 0.0 {
        return 0.0;
    }
    np_mean(&returns) / std * 252f64.sqrt()
}

/// `MonteCarloSimulator._calc_max_dd`: the worst (negative) fraction below the peak.
fn mc_max_dd(equity: &[f64]) -> f64 {
    let mut peak = f64::NEG_INFINITY;
    let mut worst = f64::INFINITY;
    for &e in equity {
        peak = if e > peak { e } else { peak };
        let dd = (e - peak) / if peak > 0.0 { peak } else { 1.0 };
        worst = if dd < worst { dd } else { worst };
    }
    worst
}

/// `np.median`: the middle value, or the mean of the two middle values.
fn median(sorted: &[f64]) -> f64 {
    let n = sorted.len();
    if n % 2 == 1 { sorted[n / 2] } else { np_mean(&sorted[n / 2 - 1..n / 2 + 1]) }
}

fn sorted(a: &[f64]) -> Vec<f64> {
    let mut v = a.to_vec();
    v.sort_by(|x, y| x.partial_cmp(y).expect("no NaN"));
    v
}

/// `MonteCarloSimulator(seed=42).run_simulations(trades, n_sim, ["block_bootstrap"])` without its histogram, as the
/// validation stores it (information only).
pub fn monte_carlo(trades: &[Trade], n_sim: usize) -> serde_json::Value {
    if trades.len() < 5 {
        return serde_json::json!({
            "n_simulations": n_sim, "methods": [], "n_trades": 0, "original_sharpe": 0.0,
            "sharpe_distribution": {"mean": 0, "median": 0, "std": 0, "p10": 0, "p50": 0, "p90": 0},
            "max_drawdown_distribution": {"original": 0, "mean": 0, "p5": 0, "p95": 0, "worst_case": 0},
            "final_equity_distribution": {"p5": 0, "p50": 0, "p95": 0},
            "loss_probability": 0.0, "ruin_probability": 0.0,
        });
    }
    let pnls: Vec<f64> = trades.iter().map(|t| t.pnl).collect();
    let n = pnls.len();
    let run = ((n as f64).powf(1.0 / 3.0).round() as usize).max(1);
    let mut rng = Mt19937::python(42);
    let (mut sharpes, mut dds, mut finals) = (Vec::new(), Vec::new(), Vec::new());
    let mut sim = Vec::with_capacity(n + run);
    for _ in 0..n_sim {
        rng.randbelow(1); // choice(methods), one method
        sim.clear();
        while sim.len() < n {
            let start = rng.randbelow(n as u32) as usize;
            sim.extend((0..run).map(|k| pnls[(start + k) % n]));
        }
        sim.truncate(n);
        let eq = mc_equity(&sim);
        sharpes.push(mc_sharpe(&sim));
        dds.push(mc_max_dd(&eq));
        finals.push(eq[n]);
    }
    let (ss, ds, fs) = (sorted(&sharpes), sorted(&dds), sorted(&finals));
    serde_json::json!({
        "n_simulations": n_sim,
        "methods": ["block_bootstrap"],
        "n_trades": n,
        "original_sharpe": round(mc_sharpe(&pnls), 4),
        "sharpe_distribution": {
            "mean": round(np_mean(&sharpes), 4), "median": round(median(&ss), 4), "std": round(np_std(&sharpes, 0), 4),
            "p10": round(percentile(&ss, 10.0), 4), "p50": round(percentile(&ss, 50.0), 4),
            "p90": round(percentile(&ss, 90.0), 4),
        },
        "max_drawdown_distribution": {
            "original": round(mc_max_dd(&mc_equity(&pnls)), 4), "mean": round(np_mean(&dds), 4),
            "p5": round(percentile(&ds, 5.0), 4), "p95": round(percentile(&ds, 95.0), 4), "worst_case": round(ds[0], 4),
        },
        "final_equity_distribution": {
            "p5": round(percentile(&fs, 5.0), 2), "p50": round(percentile(&fs, 50.0), 2), "p95": round(percentile(&fs, 95.0), 2),
        },
        "loss_probability": round(share(finals.iter().map(|&f| f < INITIAL_CAPITAL)), 4),
        "ruin_probability": round(dds.iter().filter(|&&d| d < -0.30).count() as f64 / n_sim as f64, 4),
    })
}

/// FTMO's day of a server-clock stamp (`ftmo_simulation.cest_days`): server - 7 h is New York's wall clock (its
/// missing spring hour shifted forward, its repeated autumn hour read as summer time), then the Prague date.
pub fn cest_day(server: i64) -> NaiveDate {
    let wall = clock::naive(server) - Duration::hours(7);
    let y = wall.year();
    let nth_sunday = |month: u32, n: u32| {
        let first = NaiveDate::from_ymd_opt(y, month, 1).unwrap();
        first + Duration::days(((7 - first.weekday().num_days_from_sunday()) % 7 + 7 * (n - 1)) as i64)
    };
    let last_sunday = |month: u32| {
        let last = NaiveDate::from_ymd_opt(y, month + 1, 1).unwrap() - Duration::days(1);
        last - Duration::days(last.weekday().num_days_from_sunday() as i64)
    };
    let at = |d: NaiveDate, h: u32| d.and_hms_opt(h, 0, 0).unwrap();
    let (spring, autumn) = (nth_sunday(3, 2), nth_sunday(11, 1));
    let utc = if wall >= at(spring, 2) && wall < at(spring, 3) {
        at(spring, 7) // shift_forward: 03:00 EDT
    } else if wall >= at(spring, 3) && wall < at(autumn, 2) {
        wall + Duration::hours(4)
    } else {
        wall + Duration::hours(5)
    };
    let summer = utc >= at(last_sunday(3), 1) && utc < at(last_sunday(10), 1);
    (utc + Duration::hours(if summer { 2 } else { 1 })).date()
}

/// The FTMO account `challenge_attempts` reads (config/ftmo_rules.py `build_rules` on the backend's settings).
/// shortcut: the 2-Step challenge of 10 000 the backend's settings gave on 2026-12-13; read them from the settings
/// when this code is wired into the bot.
const FTMO_CAPITAL: f64 = 10_000.0;
const FTMO_DAILY_LIMIT: f64 = 500.0;
const FTMO_TOTAL_LIMIT: f64 = 1_000.0;
const FTMO_PROFIT_TARGET: f64 = 1_000.0;
const FTMO_MIN_TRADING_DAYS: usize = 4;

/// `challenge_attempts` on the pair's M15 bars: a fresh account at each month, floating losses at each bar's worst
/// price, days at midnight CE(S)T. Information only.
pub fn challenge_attempts(trades: &[Trade], bars: &Bars, symbol: &str) -> serde_json::Value {
    if trades.is_empty() {
        return serde_json::json!({"attempts": 0});
    }
    let spec = costs::execution(symbol);
    let t = &bars.t;
    let mut sorted: Vec<&Trade> = trades.iter().collect();
    sorted.sort_by(|a, b| a.entry_time.cmp(&b.entry_time));
    let stamp = |s: &str| parse_time(s).and_utc().timestamp();
    // `_account_path`: every bar from a trade's entry to its exit, closed P&L at the exit bar, floating before it
    let mut on_grid = vec![false; t.len()];
    for tr in &sorted {
        let (a, b) = (t.partition_point(|&x| x < stamp(&tr.entry_time)), t.partition_point(|&x| x <= stamp(&tr.exit_time)));
        on_grid[a..b].iter_mut().for_each(|g| *g = true);
    }
    let grid: Vec<usize> = (0..t.len()).filter(|&i| on_grid[i]).collect();
    let row_of = |i: usize| grid.partition_point(|&g| g < i);
    let (mut closed, mut floating) = (vec![0.0; grid.len()], vec![0.0; grid.len()]);
    for tr in &sorted {
        let (entry, exit) = (stamp(&tr.entry_time), stamp(&tr.exit_time));
        let buying = tr.direction == "buy";
        for i in t.partition_point(|&x| x < entry)..t.partition_point(|&x| x < exit) {
            let mv = if buying { bars.low[i] - tr.entry_price } else { tr.entry_price - bars.high[i] };
            floating[row_of(i)] += mv / spec.pip_size * spec.pip_value_per_lot * tr.lot_size;
        }
        closed[grid.partition_point(|&g| t[g] < exit)] += tr.pnl;
    }
    let days: Vec<NaiveDate> = grid.iter().map(|&g| cest_day(t[g])).collect();
    let entries: Vec<(i64, NaiveDate)> = sorted.iter().map(|tr| (stamp(&tr.entry_time), cest_day(stamp(&tr.entry_time)))).collect();
    let first = clock::naive(t[grid[0]]).date();
    let last = t[*grid.last().unwrap()];
    let (mut passed, mut failed, mut unfinished) = (0usize, 0usize, 0usize);
    let mut durations: Vec<i64> = Vec::new();
    let mut month = NaiveDate::from_ymd_opt(first.year(), first.month(), 1).unwrap().and_hms_opt(0, 0, 0).unwrap();
    while month.and_utc().timestamp() <= last {
        let m = month.and_utc().timestamp();
        month = add_months(month, 1);
        let from = grid.partition_point(|&g| t[g] < m);
        if from == grid.len() {
            continue;
        }
        let rows = from..grid.len();
        let mut cum = 0.0;
        let mut balance = Vec::with_capacity(rows.len());
        for (k, r) in rows.clone().enumerate() {
            cum = if k == 0 { closed[r] } else { cum + closed[r] };
            balance.push(FTMO_CAPITAL + cum);
        }
        let mut first_breach = None;
        let (mut day, mut day_start) = (None, 0.0);
        for (k, r) in rows.clone().enumerate() {
            if day != Some(days[r]) {
                day = Some(days[r]);
                day_start = balance[k] - closed[r];
            }
            let low = balance[k] + floating[r];
            if low <= FTMO_CAPITAL - FTMO_TOTAL_LIMIT || day_start - low >= FTMO_DAILY_LIMIT {
                first_breach = Some(k);
                break;
            }
        }
        let mut outcome = 0; // unfinished
        for (k, &b) in balance.iter().enumerate() {
            if b - FTMO_CAPITAL < FTMO_PROFIT_TARGET {
                continue;
            }
            if first_breach.is_some_and(|f| k >= f) {
                break;
            }
            let moment = t[grid[from + k]];
            let mut opened: Vec<NaiveDate> = entries.iter().filter(|(e, _)| *e >= m && *e <= moment).map(|(_, d)| *d).collect();
            opened.dedup(); // chronological, so equal days are adjacent
            if opened.len() >= FTMO_MIN_TRADING_DAYS {
                outcome = 1;
                durations.push((moment - m).div_euclid(86_400));
                break;
            }
        }
        match outcome {
            1 => passed += 1,
            _ if first_breach.is_some() => failed += 1,
            _ => unfinished += 1,
        }
    }
    durations.sort();
    let median = (!durations.is_empty()).then(|| {
        let n = durations.len();
        let mid = if n % 2 == 1 { durations[n / 2] as f64 } else { np_mean(&[durations[n / 2 - 1] as f64, durations[n / 2] as f64]) };
        mid as i64
    });
    serde_json::json!({"attempts": passed + failed + unfinished, "passed": passed, "failed": failed,
                       "unfinished": unfinished, "median_days_to_pass": median})
}

/// `shuffled_bars` on the bars from index `from`: each bar moved at random among the bars of the same clock time,
/// then chained again (its gap, range and body relative to the previous close kept).
/// shortcut: numpy's log and exp are Intel SVML's on this CPU, Rust's are the platform's, and the gaps add up along
/// the chained closes: 39 to 97 % of the prices bit-identical, up to 47 ULP apart (2026-12-13). Trades and p-values
/// were identical on 33 pairs all the same, every strategy that trades (P&L rounded to 4 decimals); port SVML if a pair
/// ever differs.
pub fn shuffled_bars(b: &Bars, from: usize, seed: u32) -> Bars {
    let n = b.len() - from;
    let row = |i: usize| [b.open[from + i], b.high[from + i], b.low[from + i], b.close[from + i]];
    let o0 = b.open[from];
    let moves: Vec<[f64; 4]> = (0..n)
        .map(|i| {
            let prev = if i == 0 { o0 } else { b.close[from + i - 1] };
            row(i).map(|x| (x / prev).ln())
        })
        .collect();
    let slot: Vec<u32> = (0..n)
        .map(|i| {
            let t = clock::naive(b.t[from + i]);
            chrono::Timelike::hour(&t) * 60 + chrono::Timelike::minute(&t)
        })
        .collect();
    let mut rng = Generator::new(seed);
    let rand: Vec<f64> = (0..n).map(|_| rng.random()).collect();
    let mut by_time: Vec<usize> = (0..n).collect();
    by_time.sort_by_key(|&i| slot[i]); // stable: time order within a slot
    let mut by_rand: Vec<usize> = (0..n).collect();
    by_rand.sort_by(|&a, &c| slot[a].cmp(&slot[c]).then(rand[a].partial_cmp(&rand[c]).unwrap()));
    let mut order = vec![0usize; n];
    for (k, &i) in by_time.iter().enumerate() {
        order[i] = by_rand[k];
    }
    let log_o0 = o0.ln();
    let mut out = Bars { t: b.t[from..].to_vec(), open: vec![], high: vec![], low: vec![], close: vec![], volume: vec![] };
    let (mut cum, mut log_prev) = (0.0, log_o0);
    for (i, &k) in order.iter().enumerate() {
        let m = moves[k];
        let px = m.map(|x| (log_prev + x).exp());
        out.open.push(px[0]);
        out.high.push(px[1]);
        out.low.push(px[2]);
        out.close.push(px[3]);
        out.volume.push(b.volume[from + k]);
        cum = if i == 0 { m[3] } else { cum + m[3] };
        log_prev = log_o0 + cum;
    }
    out
}

/// The symbol's M1 prices shuffled as `ShuffledLoader` does (seed 11), from three years (SHUFFLED_YEARS 2 + one of
/// warm-up) before `real_last`, the last real M15 bar before the forward period, to the end of the data.
pub fn shuffled_m1(m1: &Bars, real_last: i64) -> Option<Bars> {
    let since = add_months(clock::naive(real_last), -36).and_utc().timestamp();
    let from = m1.t.partition_point(|&x| x < since);
    (from < m1.len()).then(|| shuffled_bars(m1, from, 11))
}

/// `_shuffled_prices` on the bars of `shuffled_m1`: bootstrap p-value of the in-sample test, simulated after one year
/// of warm-up, with the trades. None when it cannot run.
/// shortcut: a new strategy object; Python's QNN_REGIME keeps the model it trained on the real prices (module cache)
/// and Rust's trains on the shuffled ones, so QNN's figure differs; mirror the cache if QNN is ever approved.
pub fn shuffled_prices(
    name: &str,
    symbol: &str,
    fine: &Bars,
    forward_start: i64,
    others: Vec<(&str, &Frame)>,
    costs: &CostData,
) -> Option<(f64, Vec<Trade>)> {
    let m15 = Frame::new(data::resample(fine, clock::M15).before(forward_start), 300);
    let n = m15.bars.len();
    if n < 50 + 20 {
        return None; // "Insufficient M15 data"
    }
    let mut strategy = crate::strategies::create(name, symbol)?;
    let frames: Vec<Frame> =
        strategy.frames().iter().map(|tf| tf.frame(fine)).collect();
    let market = Market { symbol, m15: &m15, frames: frames.iter().collect(), others, m1: fine, costs };
    let t = &m15.bars.t;
    let start = t.partition_point(|&x| x < add_months(clock::naive(t[0]), 12).and_utc().timestamp());
    if start + 50 >= n {
        return None;
    }
    let trades = Simulator::new(&market, strategy.as_mut()).run_range(start, n);
    let years = pyfloat::max((t[n - 1] - t[start]).div_euclid(86_400) as f64 / 365.25, 1.0 / 12.0);
    let m = trade_metrics(&trades, Some(years));
    Some((run_permutation_test(&m.trade_returns, N_PERMUTATIONS_DEFAULT, 42).p_value, trades))
}

/// After `validate`: the shuffled-prices result and the final verdict of a pair nothing else rejected
/// (`approved_before_shuffled_prices`), or of any pair run with `--shuffled` (a check against Python).
/// shortcut: Python skips the control when the pair's time limit is near (then not approved); Rust always has time.
pub fn finish_with_shuffled(out: &mut serde_json::Value, p: Option<f64>) {
    out["controls"]["shuffled_prices_p_value"] = serde_json::json!(p);
    out["tests"]["shuffled_prices_p_value"] = serde_json::json!(p);
    if let Some(before) = out["tests"].as_object_mut().unwrap().remove("approved_before_shuffled_prices") {
        out["tests"]["approved"] = serde_json::json!(before.as_bool().unwrap() && p.unwrap_or(0.0) >= 0.05);
    }
}

/// `_stress_costs`: the same trades with spread and slippage paid twice.
pub fn stress_costs(trades: &[Trade], symbol: &str, period_years: f64) -> serde_json::Value {
    let spec = costs::execution(symbol);
    let (pnls, rets): (Vec<f64>, Vec<f64>) = trades
        .iter()
        .map(|t| {
            let extra_pips = t.spread / spec.pip_size + spec.slippage_pips;
            let pnl = t.pnl - extra_pips * spec.pip_value_per_lot * t.lot_size;
            (pnl, pnl / INITIAL_CAPITAL * 100.0)
        })
        .unzip();
    let m = compute_metrics(&pnls, &rets, INITIAL_CAPITAL, Some(period_years));
    serde_json::json!({"total_return": m.total_return, "profit_factor": m.profit_factor, "sharpe": m.sharpe})
}

/// `relativedelta(months=k)`: same day, cut to the month's last day.
pub fn add_months(t: NaiveDateTime, k: i32) -> NaiveDateTime {
    let m0 = t.year() * 12 + t.month0() as i32 + k;
    let (y, m) = (m0.div_euclid(12), m0.rem_euclid(12) as u32 + 1);
    let last = (28..=31).rev().find(|&d| NaiveDate::from_ymd_opt(y, m, d).is_some()).unwrap();
    NaiveDate::from_ymd_opt(y, m, t.day().min(last)).unwrap().and_time(t.time())
}

/// `_walk_forward`'s OOS windows: (start_idx, end_idx) of each month tested, 3 months after its cursor.
pub fn wf_windows(t: &[i64]) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let (Some(&first), Some(&last)) = (t.first(), t.last()) else { return out };
    let (start, end) = (clock::naive(first), clock::naive(last));
    let total_months = (end.year() - start.year()) * 12 + end.month() as i32 - start.month() as i32;
    if total_months < WF_TRAIN_MONTHS + WF_TEST_MONTHS {
        return out;
    }
    let mut cursor = start;
    loop {
        let oos_start = add_months(cursor, WF_TRAIN_MONTHS);
        let oos_end = add_months(oos_start, WF_TEST_MONTHS);
        if oos_end > end {
            break;
        }
        let (a, b) = (oos_start.and_utc().timestamp(), oos_end.and_utc().timestamp());
        let (s, e) = (t.partition_point(|&x| x < a), t.partition_point(|&x| x < b));
        if e - s >= 20 {
            out.push((s, e));
        }
        cursor = add_months(cursor, 1);
    }
    out
}

/// What `_walk_forward` returns from the trades of each window.
pub struct WalkForward {
    pub wf_sharpe: f64,
    pub pass_rate: f64,
    pub windows_traded: usize,
    pub window_sharpes: Vec<f64>,
    pub oos_returns: Vec<f64>,
}

pub fn walk_forward(windows: &[Vec<Trade>]) -> WalkForward {
    let period = WF_TEST_MONTHS as f64 / 12.0;
    let mut window_sharpes = Vec::new();
    let mut oos_returns = Vec::new();
    let mut traded = Vec::new(); // a window with enough trades: profitable when its trades sum above zero
    for trades in windows {
        let m = trade_metrics(trades, Some(period));
        window_sharpes.push(m.sharpe);
        if m.trade_returns.len() >= WF_MIN_WINDOW_TRADES {
            traded.push(m.trade_returns.iter().fold(0.0, |a, &r| a + r) > 0.0); // Python's sum(), left to right
        }
        oos_returns.extend(m.trade_returns);
    }
    let n = windows.len();
    if n == 0 {
        return WalkForward { wf_sharpe: 0.0, pass_rate: 0.0, windows_traded: 0, window_sharpes, oos_returns };
    }
    let oos_years = (n as i64 * WF_TEST_MONTHS as i64) as f64 / 12.0;
    let wf_sharpe = if oos_returns.len() >= MIN_TRADES_FOR_SHARPE {
        compute_sharpe(&oos_returns, oos_returns.len() as f64 / oos_years)
    } else {
        0.0
    };
    WalkForward {
        wf_sharpe: round(wf_sharpe, 4),
        pass_rate: if traded.is_empty() { 0.0 } else { round(share(traded.iter().copied()), 4) },
        windows_traded: traded.len(),
        window_sharpes: window_sharpes.iter().map(|&s| round(s, 4)).collect(),
        oos_returns,
    }
}

/// `validate`: in-sample run, bootstrap, walk-forward and its bootstrap, Deflated Sharpe, trade controls, FTMO paths,
/// Monte Carlo, FTMO attempts, optimiser, stress costs, weekly returns and packed trades, under the keys the stored
/// result has (no strategy_name, symbol, validated_at or error). The shuffled prices come after: `shuffled_prices`.
/// The walk-forward reuses the in-sample strategy object: Python creates one per window, but its module caches (QNN's
/// model, the SMC swings) carry over, and every other state of the ported strategies is reset at each simulation.
pub fn validate(market: &Market, strategy: &mut dyn Strategy, n_trials: u64) -> serde_json::Value {
    let t = &market.m15.bars.t;
    let n = t.len();
    let is_trades = Simulator::new(market, &mut *strategy).run_range(0, n);
    let is_years = pyfloat::max((t[n - 1] - t[0]).div_euclid(86_400) as f64 / 365.25, 1.0 / 12.0);
    let is = trade_metrics(&is_trades, Some(is_years));
    let perm = run_permutation_test(&is.trade_returns, N_PERMUTATIONS_DEFAULT, 42);
    let windows: Vec<Vec<Trade>> =
        wf_windows(t).into_iter().map(|(s, e)| Simulator::new(market, &mut *strategy).run_range(s, e)).collect();
    let wf = walk_forward(&windows);
    let wf_p = run_permutation_test(&wf.oos_returns, N_PERMUTATIONS_DEFAULT, 99).p_value;
    let dsr = deflated_sharpe(&is.trade_returns, n_trials);
    let mut controls = trade_controls(&is_trades, &market.m15.bars, market.symbol);
    let f = |v: &serde_json::Value| v.as_f64().expect("number");
    let (mut ftmo, mut ftmo_risk_pct) = (serde_json::json!({}), None);
    for risk_pct in FTMO_RISKS_PCT {
        ftmo = ftmo_paths(&is_trades, market.symbol, risk_pct);
        // under 20 trading days gives no p_breach: not approved
        if ftmo.get("p_breach").map_or(1.0, f) < THRESHOLD_FTMO_BREACH
            && ftmo.get("loss_from_start_pct").and_then(|m| m.get("p99")).map_or(100.0, f) < THRESHOLD_FTMO_LOSS_P99
        {
            ftmo_risk_pct = Some(risk_pct);
            break;
        }
    }
    let approved_before_shuffle = is.sharpe >= THRESHOLD_IS_SHARPE
        && perm.p_value < THRESHOLD_IS_PVALUE
        && wf.pass_rate >= THRESHOLD_WF_PASS_RATE
        && wf.windows_traded >= WF_MIN_TRADED_WINDOWS
        && wf_p < THRESHOLD_WF_PVALUE
        && dsr >= THRESHOLD_DEFLATED_SHARPE
        && f(&controls["years_positive_share"]) >= THRESHOLD_YEARS_POSITIVE
        && f(&controls["without_best5_pnl"]) > 0.0
        && f(&controls["random_entries_p_value"]) < THRESHOLD_RANDOM_P
        && f(&controls["exits_20pct_positive_share"]) >= THRESHOLD_EXITS_POSITIVE
        && ftmo_risk_pct.is_some();
    // the shuffled-prices control runs after this, for a pair nothing else rejects: `finish_with_shuffled`
    controls["shuffled_prices_p_value"] = serde_json::Value::Null;
    let step = is.equity_curve.len().div_ceil(500).max(1);
    let mut out = serde_json::json!({
        "data_rows_used": n,
        "walk_forward_windows": windows.len(),
        "tests": {
            "in_sample_sharpe": if is.total_trades >= MIN_TRADES_FOR_SHARPE { is.sharpe } else { 0.0 },
            "in_sample_p_value": perm.p_value,
            "in_sample_max_dd": is.max_drawdown,
            "in_sample_win_rate": is.win_rate,
            "in_sample_trades": is.total_trades,
            "walk_forward_sharpe": wf.wf_sharpe,
            "walk_forward_pass_rate": wf.pass_rate,
            "walk_forward_windows_traded": wf.windows_traded,
            "walk_forward_p_value": wf_p,
            "deflated_sharpe": dsr,
            "max_drawdown": is.max_drawdown,
            "years_positive_share": controls["years_positive_share"],
            "without_best5_pnl": controls["without_best5_pnl"],
            "random_entries_p_value": controls["random_entries_p_value"],
            "exits_20pct_positive_share": controls["exits_20pct_positive_share"],
            "shuffled_prices_p_value": serde_json::Value::Null,
        },
        "ftmo_risk_paths": ftmo,
        "ftmo_risk_pct": ftmo_risk_pct,
        "monte_carlo": monte_carlo(&is_trades, 1000),
        "ftmo_challenge": challenge_attempts(&is_trades, &market.m15.bars, market.symbol),
        "optimizer": crate::optimizer::optimise_trades(&is_trades, &market.m15.bars, market.symbol),
        "controls": controls,
        "wf_window_sharpes": wf.window_sharpes,
        "equity_curve": is.equity_curve.iter().step_by(step).collect::<Vec<_>>(),
        "equity_curve_step": step,
        "stress_costs": stress_costs(&is_trades, market.symbol, is_years),
        "weekly_returns": weekly_returns(&is_trades),
        "portfolio_trades": pack_trades(&is_trades),
        "data_range": [clock::iso(t[0]), clock::iso(t[n - 1])],
    });
    // the final verdict needs the shuffled prices when everything else passes: not known here then
    out["tests"][if approved_before_shuffle { "approved_before_shuffled_prices" } else { "approved" }] =
        serde_json::json!(approved_before_shuffle);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pairwise_sum_order() {
        // 0.1 * k summed: pairwise and sequential orders give different last bits from 9 values up
        let a: Vec<f64> = (0..300).map(|k| 0.1 * k as f64 + 1e-3 / (k + 1) as f64).collect();
        let seq = a.iter().fold(0.0, |s, &x| s + x);
        assert!((np_sum(&a) - seq).abs() < 1e-9);
        assert_eq!(np_sum(&[1.0, 2.0]), 3.0);
        assert_eq!(np_std(&[1.0, 2.0, 3.0, 4.0], 1), (5.0f64 / 3.0).sqrt());
    }

    #[test]
    fn months_cut_to_month_end() {
        let t = NaiveDate::from_ymd_opt(2020, 1, 31).unwrap().and_hms_opt(5, 0, 0).unwrap();
        assert_eq!(add_months(t, 1), NaiveDate::from_ymd_opt(2020, 2, 29).unwrap().and_hms_opt(5, 0, 0).unwrap());
        assert_eq!(add_months(t, 11), NaiveDate::from_ymd_opt(2020, 12, 31).unwrap().and_hms_opt(5, 0, 0).unwrap());
        assert_eq!(add_months(t, 13), NaiveDate::from_ymd_opt(2021, 2, 28).unwrap().and_hms_opt(5, 0, 0).unwrap());
    }

    fn trade(ret: f64) -> Trade {
        let t = String::from("2024-01-02T10:00:00+00:00");
        Trade {
            entry_time: t.clone(), exit_time: t, entry_price: 1.1, exit_price: 1.1, pnl: ret * 100.0, return_pct: ret,
            exit_reason: "tp", lot_size: 0.1, symbol: "EURUSD".into(), direction: "buy", stop_loss: 1.0,
            initial_stop: 1.0, take_profit: 1.2, spread: 0.0,
        }
    }

    #[test]
    fn walk_forward_counts_only_months_with_two_trades() {
        // 10 months with one winning trade (left out), 4 losing months, 7 winning ones: 7 / 11
        let mut windows: Vec<Vec<Trade>> = (0..10).map(|_| vec![trade(1.0)]).collect();
        windows.extend((0..4).map(|_| vec![trade(-1.0), trade(0.5)]));
        windows.extend((0..7).map(|_| vec![trade(1.0), trade(1.0)])); // identical: Sharpe 0, still profitable
        windows.push(vec![]);
        let wf = walk_forward(&windows);
        assert_eq!((wf.windows_traded, wf.pass_rate), (11, 0.6364));
        assert_eq!(walk_forward(&[vec![trade(1.0)]]).pass_rate, 0.0); // no month counted
    }

    #[test]
    fn ftmo_loss_counts_from_the_start_not_the_peak() {
        // +2 % then -1 % (risk on min(balance, capital)) every day: 1 % below the peak each day, never below the start
        let up = ftmo_risk_paths(&vec![vec![2.0, -1.0]; 40], 100, 10.0, 1.0);
        assert_eq!((up["max_dd_pct"]["p99"].as_f64(), up["loss_from_start_pct"]["p99"].as_f64()), (Some(1.0), Some(0.0)));
        let down = ftmo_risk_paths(&vec![vec![-1.0]; 40], 50, 10.0, 1.0);
        assert_eq!(down["loss_from_start_pct"], down["max_dd_pct"]); // the peak is the start
        // half the risk, about half the loss: 20 days of -1 R lose 1 - 0.99 x 0.995^19 = 9.99 % at 1 %, 5.12 % at 0.5 %
        let (full, half) = (ftmo_risk_paths(&vec![vec![-1.0]; 20], 50, 10.0, 1.0), ftmo_risk_paths(&vec![vec![-1.0]; 20], 50, 10.0, 0.5));
        assert_eq!((full["loss_from_start_pct"]["p99"].as_f64(), half["loss_from_start_pct"]["p99"].as_f64()), (Some(9.99), Some(5.12)));
    }

    #[test]
    fn correctly_rounded_powers() {
        assert_eq!(pow_cr(3.0, 3), 27.0);
        assert_eq!(pow_cr(-1.5, 4), 5.0625);
        assert_eq!(pow_cr(1.1, 3), 1.3310000000000004); // Python: 1.1 ** 3
    }
}

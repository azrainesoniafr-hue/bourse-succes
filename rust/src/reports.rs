//! The reports of the validation page, from the stored documents:
//! - the PBO over the stored pairs' weekly returns (validation_routes.get_pbo, performance_calculator.compute_pbo);
//! - Benjamini-Hochberg over the optimiser's p-values (validation_routes._optimizer_bh, optimizer.benjamini_hochberg);
//! - the forward test with its drift, followed signals and MAE/MFE (forward_test.forward_report), and the forward
//!   verdict of one pair that approval needs (forward_test.forward_gate);
//! - each strategy's pairs replayed as one paper account (portfolio.py, with the paper account's position rule,
//!   correlation_manager.can_open_position_advanced);
//! - the best strategy a symbol (best_per_symbol.py).
//!
//! The database stays with the caller: each function takes what its query returns, in that order, as stored. What
//! the reports read from the Python strategy registry and the settings comes in a `Registry`.

use crate::pyfloat::{self, round};
use crate::sim::INITIAL_CAPITAL;
use crate::strategies::{resolve_name, ALIASES};
use crate::validation::{
    self, compute_metrics, deflated_sharpe, finite, np_sum, run_permutation_test, MIN_TRADES_FOR_SHARPE,
    N_PERMUTATIONS_DEFAULT, THRESHOLD_DEFLATED_SHARPE, THRESHOLD_IS_PVALUE, THRESHOLD_IS_SHARPE,
    THRESHOLD_YEARS_POSITIVE,
};
use chrono::{DateTime, Datelike, NaiveDate, NaiveDateTime};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};

/// What the reports read from the strategy registry and the settings.
/// shortcut: given by the Python side (py_reports.py writes it); the registry, the freeze manifest's file hashes and
/// LIVE_DISABLED_STRATEGIES move here when the strategies run in Rust, which changes what a fingerprint hashes.
pub struct Registry {
    /// frozen_strategies.json: name -> code fingerprint at the freeze
    pub frozen: Map<String, Value>,
    /// strategy_fingerprint(name) now; a name missing here is not registered (None)
    pub fingerprints: Map<String, Value>,
    /// live_available_strategies: the registered strategies live may run
    pub available: Vec<String>,
    /// validator.N_VALIDATION_TRIALS
    pub n_validation_trials: u64,
}

impl Registry {
    fn fingerprint(&self, name: &str) -> Option<&str> {
        self.fingerprints.get(name).and_then(Value::as_str)
    }

    /// strategy_report: `name not in frozen or frozen[name] != strategy_fingerprint(name)`.
    fn modified(&self, name: &str) -> bool {
        self.frozen.get(name).map_or(true, |f| f.as_str() != self.fingerprint(name))
    }

    /// forward_gate: `load_manifest().get(name) != strategy_fingerprint(name)` (not frozen and not registered: same).
    fn modified_gate(&self, name: &str) -> bool {
        self.frozen.get(name).and_then(Value::as_str) != self.fingerprint(name)
    }
}

// ── Stored values read as Python reads them ─────────────────────────────────────────────────────────────────────

/// `str(doc.get(key, ""))` of a string field.
fn py_str(doc: &Value, key: &str) -> String {
    match doc.get(key) {
        None => String::new(),
        Some(Value::Null) => "None".into(),
        Some(Value::String(s)) => s.clone(),
        Some(v) => panic!("{key}: {v} is not a string"),
    }
}

/// `doc.get(key, "")` of a name. Anything but a string stops: Python would carry it on, this port does not.
fn name<'a>(doc: &'a Value, key: &str) -> &'a str {
    match doc.get(key) {
        None => "",
        Some(Value::String(s)) => s,
        Some(v) => panic!("{key}: {v} is not a string"),
    }
}

/// `float(doc.get(key, default))`.
fn num(doc: &Value, key: &str, default: f64) -> f64 {
    doc.get(key).map_or(default, |v| v.as_f64().unwrap_or_else(|| panic!("{key}: {v} is not a number")))
}

/// Python's truth value of a stored value (missing is None).
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// Builtin `sum` of floats (Python 3.11: left to right).
fn py_sum(xs: impl IntoIterator<Item = f64>) -> f64 {
    xs.into_iter().fold(0.0, |s, x| s + x)
}

/// Epoch seconds of a stored ISO time; without an offset it is read as UTC, as pandas' `.timestamp()` does.
fn epoch(iso: &str) -> i64 {
    let t = NaiveDateTime::parse_from_str(&iso[..19], "%Y-%m-%dT%H:%M:%S").expect("ISO time").and_utc().timestamp();
    match &iso[19..] {
        "" | "+00:00" | "Z" => t,
        rest => panic!("{iso}: {rest} not read"),
    }
}

/// Epoch microseconds of a UTC ISO time with a fraction (`datetime.isoformat()`).
pub fn epoch_micros(iso: &str) -> i64 {
    let naive = iso.trim_end_matches("+00:00").trim_end_matches('Z');
    NaiveDateTime::parse_from_str(naive, "%Y-%m-%dT%H:%M:%S%.f").expect("ISO time").and_utc().timestamp_micros()
}

/// `pd.Timestamp(seconds, unit="s", tz="UTC").isoformat()` of whole seconds.
fn iso_utc(seconds: i64) -> String {
    DateTime::from_timestamp(seconds, 0).expect("time").format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
}

/// `(v.get("controls") or {}).get("return_per_trade") or [0, None, None]`: trades, mean and sd of the return a trade.
fn return_per_trade(v: &Value) -> (f64, Option<f64>, Option<f64>) {
    let stored = v.get("controls").filter(|c| truthy(Some(c))).and_then(|c| c.get("return_per_trade"));
    match stored.filter(|r| truthy(Some(r))) {
        None => (0.0, None, None),
        Some(r) => (r[0].as_f64().expect("trade count"), r[1].as_f64(), r[2].as_f64()),
    }
}

/// The stored documents sorted on `str(validated_at)`, oldest first (stable).
fn by_validation_time(validations: &[Value]) -> Vec<&Value> {
    let mut sorted: Vec<&Value> = validations.iter().collect();
    sorted.sort_by_cached_key(|v| py_str(v, "validated_at"));
    sorted
}

// ── PBO ─────────────────────────────────────────────────────────────────────────────────────────────────────────

/// `get_pbo`'s matrix: one row a week (sorted), one column a stored pair's `weekly_returns`, 0 where it had none.
pub fn pbo_matrix(weekly: &[&Map<String, Value>]) -> Vec<Vec<f64>> {
    let mut weeks: Vec<&String> = weekly.iter().flat_map(|w| w.keys()).collect();
    weeks.sort();
    weeks.dedup();
    weeks
        .iter()
        .map(|week| weekly.iter().map(|w| w.get(*week).map_or(0.0, |v| v.as_f64().expect("weekly return"))).collect())
        .collect()
}

/// numpy's sum down the columns (`axis=0`): from 0, row after row.
fn column_sums<R: Iterator<Item = f64>>(rows: impl Iterator<Item = R>, width: usize) -> Vec<f64> {
    let mut acc = vec![0.0; width];
    for row in rows {
        for (a, x) in acc.iter_mut().zip(row) {
            *a += x;
        }
    }
    acc
}

/// `compute_pbo`: combinatorially symmetric cross-validation (Bailey, Borwein, Lopez de Prado, Zhu). `returns`: one
/// row a period, `trials` columns. Each half of the n_parts blocks picks its best column by Sharpe: how often does
/// it land in the lower half on the other half (pbo), and how often does it lose there.
pub fn compute_pbo(returns: &[Vec<f64>], trials: usize, n_parts: usize) -> Value {
    let periods = returns.len();
    if trials < 2 || periods < 2 * n_parts {
        return json!({"pbo": null, "best_loses_out_of_sample": null, "trials": trials, "periods": periods, "splits": 0});
    }
    // np.array_split: the first periods % n_parts blocks are one period longer
    let (each, longer) = (periods / n_parts, periods % n_parts);
    let (mut count, mut total, mut squares) = (Vec::new(), Vec::new(), Vec::new());
    let mut start = 0;
    for k in 0..n_parts {
        let rows = &returns[start..start + each + usize::from(k < longer)];
        start += rows.len();
        count.push(rows.len() as f64);
        total.push(column_sums(rows.iter().map(|r| r.iter().copied()), trials));
        squares.push(column_sums(rows.iter().map(|r| r.iter().map(|&x| x * x)), trials));
    }
    let sharpe = |mask: u32, inside: bool| -> Vec<f64> {
        let parts: Vec<usize> = (0..n_parts).filter(|&k| (mask >> k & 1 == 1) == inside).collect();
        let n = np_sum(&parts.iter().map(|&k| count[k]).collect::<Vec<f64>>());
        let tot = column_sums(parts.iter().map(|&k| total[k].iter().copied()), trials);
        let sq = column_sums(parts.iter().map(|&k| squares[k].iter().copied()), trials);
        (0..trials)
            .map(|j| {
                let mean = tot[j] / n;
                let var = sq[j] / n - mean * mean;
                if var > 1e-18 { mean / var.sqrt() } else { 0.0 }
            })
            .collect()
    };
    let (mut below, mut losing, mut splits) = (0usize, 0usize, 0usize);
    for mask in 0u32..1 << n_parts {
        if mask.count_ones() as usize != n_parts / 2 {
            continue;
        }
        let chosen = sharpe(mask, true);
        let best = (0..trials).fold(0, |b, j| if chosen[j] > chosen[b] { j } else { b }); // np.argmax: first
        let other = sharpe(mask, false);
        let o = other[best];
        let lower = other.iter().filter(|&&x| x < o).count() as f64;
        let equal = other.iter().filter(|&&x| x == o).count() as f64;
        let rank = lower + 0.5 * (equal - 1.0) + 1.0;
        below += usize::from(rank / (trials + 1) as f64 <= 0.5);
        losing += usize::from(o <= 0.0);
        splits += 1;
    }
    json!({
        "pbo": round(below as f64 / splits as f64, 4),
        "best_loses_out_of_sample": round(losing as f64 / splits as f64, 4),
        "trials": trials,
        "periods": periods,
        "splits": splits,
    })
}

// ── Benjamini-Hochberg over the optimiser's p-values ────────────────────────────────────────────────────────────

/// `benjamini_hochberg`: which p-values survive a false discovery rate of q.
pub fn benjamini_hochberg(p: &[f64], q: f64) -> Vec<bool> {
    let n = p.len();
    let mut order: Vec<usize> = (0..n).collect();
    // numpy's argsort puts NaN last; ties may come in any order without changing the kept set
    order.sort_by(|&a, &b| p[a].partial_cmp(&p[b]).unwrap_or_else(|| p[a].is_nan().cmp(&p[b].is_nan())));
    let mut keep = vec![false; n];
    if let Some(last) = (0..n).rev().find(|&k| p[order[k]] <= q * ((k + 1) as f64 / n as f64)) {
        for &i in &order[..=last] {
            keep[i] = true;
        }
    }
    keep
}

/// `_optimizer_bh`: marks `optimizer.bh_survives` on each doc whose optimiser has a p-value, and counts over every
/// pair the optimiser judged (`rows`: get_optimizer_p_values).
pub fn optimizer_bh(rows: &[Value], docs: &mut [Value]) -> Value {
    let p: Vec<f64> = rows.iter().map(|r| r["optimizer"]["p_value"].as_f64().expect("p-value")).collect();
    let keep = benjamini_hochberg(&p, 0.10);
    let pair = |r: &Value| (r.get("strategy_name").cloned().unwrap_or(Value::Null).to_string(),
                            r.get("symbol").cloned().unwrap_or(Value::Null).to_string());
    let survivors: HashSet<(String, String)> = rows.iter().zip(&keep).filter(|(_, &k)| k).map(|(r, _)| pair(r)).collect();
    let candidates: HashSet<(String, String)> = rows
        .iter()
        .filter(|r| r["optimizer"].get("verdict").and_then(Value::as_str) == Some("candidate"))
        .map(pair)
        .collect();
    for doc in docs.iter_mut() {
        let key = pair(doc);
        if let Some(optimizer) = doc.get_mut("optimizer").and_then(Value::as_object_mut) {
            if optimizer.get("p_value").is_some_and(|v| !v.is_null()) {
                optimizer.insert("bh_survives".into(), json!(survivors.contains(&key)));
            }
        }
    }
    json!({"pairs": rows.len(), "candidates": candidates.len(), "bh_survivors": survivors.len(),
           "candidates_surviving_bh": candidates.intersection(&survivors).count()})
}

// ── Forward test ────────────────────────────────────────────────────────────────────────────────────────────────

pub const FORWARD_START: &str = "2026-11-07T00:00:00+00:00";
// Written before the first forward trade (forward_test.py): changing them after seeing results would void the test.
const FORWARD_MIN_TRADES: usize = 30;
const MAX_P_VALUE: f64 = 0.05;
const MIN_DEFLATED_SHARPE: f64 = 0.95;
const DRIFT_MIN_TRADES: usize = 25;
const DRIFT_Z: f64 = 1.96;
// Criterion 13 since 2026-12-16 (forward_test.py): Wald's SPRT, H0 no gain a trade, H1 SPRT_HAIRCUT of the backtest's.
const SPRT_ALPHA: f64 = 0.05;
const SPRT_BETA: f64 = 0.20;
const SPRT_HAIRCUT: f64 = 0.5;
const SPRT_MIN_TRADES: usize = 30;
const SOLO_GATES: [&str; 3] = ["taken", "position_rule", "position_open"];

/// Paper accounts that take every strategy's signals (best strategy a symbol): their trades would count twice.
fn mixed_accounts(accounts: &[Value]) -> HashSet<&str> {
    accounts.iter().filter(|a| truthy(a.get("assignments"))).map(|a| name(a, "account_id")).collect()
}

/// `strategy_report`: forward statistics of one strategy, its closed paper trades oldest first.
fn strategy_report(strategy: &str, trades: &[&Value], initial: f64, n_trials: usize, years: f64, modified: bool) -> Value {
    let pnls: Vec<f64> = trades.iter().map(|t| num(t, "profit", 0.0)).collect();
    let rets: Vec<f64> = pnls.iter().map(|&p| p / initial * 100.0).collect();
    let m = compute_metrics(&pnls, &rets, initial, Some(years));
    let p_value =
        if m.trade_returns.len() >= 2 { run_permutation_test(&m.trade_returns, N_PERMUTATIONS_DEFAULT, 42).p_value } else { 1.0 };
    let dsr = deflated_sharpe(&m.trade_returns, n_trials as u64);
    let n = pnls.len();
    let status = if modified {
        "modified"
    } else if n < FORWARD_MIN_TRADES {
        "waiting"
    } else if m.total_return > 0.0 && p_value < MAX_P_VALUE && dsr >= MIN_DEFLATED_SHARPE {
        "passed"
    } else {
        "not_proven"
    };
    json!({
        "strategy": strategy,
        "trades": n,
        "win_rate": m.win_rate,
        "profit": round(py_sum(pnls.iter().copied()), 2),
        "max_drawdown": m.max_drawdown,
        "sharpe": if n >= MIN_TRADES_FOR_SHARPE { Some(m.sharpe) } else { None },
        "p_value": p_value,
        "deflated_sharpe": dsr,
        "status": status,
    })
}

/// `sprt`: the verdict of `returns` (oldest first) against the backtest's [trades, mean, sd] a trade
/// (`controls.return_per_trade`): the first bound crossed from the SPRT_MIN_TRADES-th trade on, for good.
pub fn sprt(returns: &[f64], reference: Option<&Value>) -> Value {
    let at = |k: usize| reference.and_then(|r| r.get(k)).and_then(Value::as_f64);
    let (n_bt, mean_bt, sd_bt) = (at(0).unwrap_or(0.0), at(1), at(2).unwrap_or(0.0));
    let (mean_bt, sd_bt) = match mean_bt {
        Some(m) if n_bt != 0.0 && sd_bt != 0.0 && m > 0.0 => (m, sd_bt),
        _ => return json!({"verdict": "no_backtest", "decided_at_trade": null, "llr": null, "expected_trades": null}),
    };
    let (upper, lower) = (((1.0 - SPRT_BETA) / SPRT_ALPHA).ln(), (SPRT_BETA / (1.0 - SPRT_ALPHA)).ln());
    let mu1 = SPRT_HAIRCUT * mean_bt;
    let theta = mu1 / sd_bt;
    let expected =
        (((1.0 - SPRT_BETA) * upper + SPRT_BETA * lower) / (theta * theta / 2.0)).ceil().max(SPRT_MIN_TRADES as f64) as i64;
    let (mut total, mut squares, mut llr) = (0.0f64, 0.0f64, 0.0f64);
    for (k, &r) in returns.iter().enumerate() {
        let n = k + 1;
        total += r;
        squares += r * r;
        let mean = total / n as f64;
        let var = if n > 1 { pyfloat::max((squares - n as f64 * mean * mean) / (n - 1) as f64, 0.0) } else { 0.0 };
        let sigma = pyfloat::max(sd_bt, var.sqrt());
        let sigma2 = sigma * sigma;
        llr = mu1 / sigma2 * total - n as f64 * mu1 * mu1 / (2.0 * sigma2);
        if n >= SPRT_MIN_TRADES && (llr >= upper || llr <= lower) {
            let verdict = if llr >= upper { "approved" } else { "rejected" };
            return json!({"verdict": verdict, "decided_at_trade": n, "llr": round(llr, 4), "expected_trades": expected});
        }
    }
    json!({"verdict": "waiting", "decided_at_trade": null, "llr": round(llr, 4), "expected_trades": expected})
}

/// `pair_forward`: forward verdict of one strategy on one symbol from its paper returns (% of the account), oldest
/// first, judged by `sprt` against the backtest's `reference`.
pub fn pair_forward(returns: &[f64], modified: bool, reference: Option<&Value>) -> Value {
    let n = returns.len();
    let mean = if n > 0 { py_sum(returns.iter().copied()) / n as f64 } else { 0.0 };
    let sd = if n > 1 { (py_sum(returns.iter().map(|&r| (r - mean) * (r - mean))) / (n - 1) as f64).sqrt() } else { 0.0 };
    let t = if sd > 0.0 { mean / sd * (n as f64).sqrt() } else { 0.0 };
    let mut out = json!({"trades": n, "mean_r": round(mean, 4), "t": round(t, 2), "modified": modified});
    let test = sprt(returns, reference);
    let passed = !modified && test["verdict"] == "approved";
    for (k, v) in test.as_object().unwrap() {
        out[k] = v.clone();
    }
    out["passed"] = json!(passed);
    out
}

/// `forward_gate` (audit P8): the validation result with `tests.approved` also needing the pair's forward verdict,
/// the backtest's own verdict kept in `tests.backtest_approved`. `signals`: followed paper signals
/// (paper_signal_outcomes), as the query returns them; `accounts`: every paper account.
/// shortcut: a stored value Python would turn into `forward = {"passed": False, "error": ...}` stops here instead.
pub fn forward_gate(result: &mut Value, accounts: &[Value], signals: &[Value], reg: &Registry) {
    if !truthy(result.get("tests")) || truthy(result.get("error")) {
        return;
    }
    let backtest = truthy(result["tests"].get("approved"));
    result["tests"]["backtest_approved"] = json!(backtest);
    let strategy = result["strategy_name"].as_str().expect("strategy_name");
    let reference = result.get("controls").and_then(|c| c.get("r_per_trade")).cloned();
    let forward =
        pair_forward_of(strategy, result["symbol"].as_str().expect("symbol"), accounts, signals, reg, reference.as_ref());
    let passed = forward["passed"] == json!(true);
    result["forward"] = forward;
    result["tests"]["approved"] = json!(backtest && passed);
}

/// `solo_r`: R of each trade the pair would have made alone, from its followed signals sorted by opening: one taken
/// when none of its own is open, net of commission, over what one lot loses at its stop.
pub fn solo_r(symbol: &str, signals: &[&Value]) -> Vec<f64> {
    let mut returns = Vec::new();
    let mut free_at = String::new();
    for s in signals {
        let Some(r) = s.get("r").and_then(Value::as_f64) else { continue };
        let opened = s["opened_at"].as_str().expect("opened_at");
        if opened < free_at.as_str() {
            continue;
        }
        free_at = s["closed_at"].as_str().expect("closed_at").to_string();
        let (stop, commission) =
            validation::stop_value_per_lot(symbol, num(s, "entry_price", f64::NAN), num(s, "initial_stop", f64::NAN));
        returns.push((r * stop - commission) / (stop + commission));
    }
    returns
}

/// The pair's followed signals under all the strategy's names (forward_gate's query: SOLO_GATES, closed, opened
/// since FORWARD_START), without the mixed accounts, traded alone (`solo_r`) and judged by `pair_forward`.
fn pair_forward_of(
    strategy_name: &str,
    symbol: &str,
    accounts: &[Value],
    signals: &[Value],
    reg: &Registry,
    reference: Option<&Value>,
) -> Value {
    let canonical = resolve_name(strategy_name);
    let mut names: HashSet<&str> = [strategy_name, canonical].into();
    names.extend(ALIASES.iter().filter(|(_, target)| *target == canonical).map(|(alias, _)| *alias));
    let mixed = mixed_accounts(accounts);
    let mut pair: Vec<&Value> = signals
        .iter()
        .filter(|t| names.contains(name(t, "strategy")) && t.get("symbol").and_then(Value::as_str) == Some(symbol))
        .filter(|t| SOLO_GATES.contains(&name(t, "gate")) && t.get("closed_at").is_some_and(|c| !c.is_null()))
        .filter(|t| name(t, "opened_at") >= FORWARD_START)
        .filter(|t| !mixed.contains(name(t, "account_id")))
        .collect();
    // the order they opened, then _id, as forward_gate sorts them (stable: the input order for the rest)
    let id = |t: &Value| match t.get("_id") {
        Some(Value::String(s)) => s.clone(),
        Some(v) => v.get("$oid").and_then(Value::as_str).unwrap_or("").to_string(),
        None => String::new(),
    };
    let opened = |t: &Value| t.get("opened_at").and_then(Value::as_str).unwrap_or("").to_string(); // str(... or "")
    pair.sort_by(|a, b| (opened(a), id(a)).cmp(&(opened(b), id(b))));
    pair_forward(&solo_r(symbol, &pair), reg.modified_gate(canonical), reference)
}

/// `drift`: paper trades against what the backtest of the same pairs expects (`reference`: symbol -> mean and sd of
/// the backtest's return a trade).
fn drift(trades: &[&Value], initial: f64, reference: Option<&HashMap<String, (f64, f64)>>) -> Value {
    let used: Vec<(f64, (f64, f64))> = trades
        .iter()
        .filter_map(|t| {
            let symbol = t.get("symbol").and_then(Value::as_str)?;
            reference?.get(symbol).map(|&r| (num(t, "profit", 0.0) / initial * 100.0, r))
        })
        .collect();
    if used.is_empty() {
        return json!({"trades": 0, "status": "no_backtest"});
    }
    let n = used.len();
    let observed = py_sum(used.iter().map(|u| u.0));
    let expected = py_sum(used.iter().map(|u| u.1 .0));
    let sd = py_sum(used.iter().map(|u| u.1 .1 * u.1 .1)).sqrt();
    let z = if sd > 0.0 { (observed - expected) / sd } else { 0.0 };
    let status = if n < DRIFT_MIN_TRADES {
        "waiting"
    } else if z < -DRIFT_Z {
        "worse"
    } else if z > DRIFT_Z {
        "better"
    } else {
        "in_line"
    };
    json!({"trades": n, "mean": round(observed / n as f64, 4), "expected": round(expected / n as f64, 4),
           "z": round(z, 2), "status": status})
}

/// `backtest_references`: registered strategy -> symbol -> (mean, sd) of the latest validation that has them.
fn backtest_references(validations: &[Value]) -> HashMap<String, HashMap<String, (f64, f64)>> {
    let mut refs: HashMap<String, HashMap<String, (f64, f64)>> = HashMap::new();
    for v in by_validation_time(validations) {
        if let (n, Some(mean), Some(sd)) = return_per_trade(v) {
            if n >= MIN_TRADES_FOR_SHARPE as f64 && sd != 0.0 {
                let strategy = resolve_name(v["strategy_name"].as_str().expect("strategy_name")).to_string();
                refs.entry(strategy).or_default().insert(v["symbol"].as_str().expect("symbol").to_string(), (mean, sd));
            }
        }
    }
    refs
}

/// `signal_outcomes`: followed paper signals by gate, the taken ones first.
fn signal_outcomes(docs: &[Value]) -> Value {
    struct Group {
        gate: Value,
        signals: usize,
        open: usize,
        r: Vec<f64>,
    }
    let mut groups: Vec<Group> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    for d in docs {
        let gate = d.get("gate").cloned().unwrap_or(json!("?"));
        let k = *index.entry(gate.to_string()).or_insert_with(|| {
            groups.push(Group { gate: gate.clone(), signals: 0, open: 0, r: Vec::new() });
            groups.len() - 1
        });
        let g = &mut groups[k];
        g.signals += 1;
        if d.get("closed_at").map_or(true, Value::is_null) {
            g.open += 1;
        } else if let Some(r) = d.get("r").filter(|r| !r.is_null()) {
            g.r.push(r.as_f64().expect("r"));
        }
    }
    groups.sort_by_key(|g| (g.gate != json!("taken"), std::cmp::Reverse(g.signals)));
    let rows: Vec<Value> = groups
        .iter()
        .map(|g| {
            let n = g.r.len();
            let total = py_sum(g.r.iter().copied());
            json!({
                "gate": g.gate, "signals": g.signals, "open": g.open, "closed": n,
                "mean_r": if n > 0 { Some(round(total / n as f64, 3)) } else { None },
                "win_rate": if n > 0 { Some(round(100.0 * g.r.iter().filter(|&&x| x > 0.0).count() as f64 / n as f64, 1)) } else { None },
                "total_r": round(total, 2),
            })
        })
        .collect();
    json!(rows)
}

/// `excursion_summary`: MAE/MFE of a strategy's closed trades, in R of the first stop.
fn excursion_summary(docs: &[&Value]) -> Map<String, Value> {
    let rows: Vec<&Value> = docs.iter().copied().filter(|d| d.get("mae_r").is_some_and(|v| !v.is_null())).collect();
    let mean = |xs: Vec<f64>| -> Value {
        if xs.is_empty() { Value::Null } else { json!(round(py_sum(xs.iter().copied()) / xs.len() as f64, 2)) }
    };
    let f = |d: &Value, k: &str| d[k].as_f64().unwrap_or_else(|| panic!("{k} not a number"));
    let winners: Vec<&Value> = rows.iter().copied().filter(|d| f(d, "r") > 0.0).collect();
    let losers: Vec<&Value> = rows.iter().copied().filter(|d| f(d, "r") < 0.0).collect();
    let past = losers.iter().filter(|d| f(d, "mfe_r") >= 1.0).count();
    let mut out = Map::new();
    out.insert("trades".into(), json!(rows.len()));
    out.insert("missing".into(), json!(docs.len() - rows.len()));
    out.insert("mae".into(), mean(rows.iter().map(|d| f(d, "mae_r")).collect()));
    out.insert("mfe".into(), mean(rows.iter().map(|d| f(d, "mfe_r")).collect()));
    out.insert("winners_mae".into(), mean(winners.iter().map(|d| f(d, "mae_r")).collect()));
    out.insert("losers_past_1r".into(),
               if losers.is_empty() { Value::Null } else { json!(round((100 * past) as f64 / losers.len() as f64, 1)) });
    out
}

/// `forward_report` from its queries' results: paper accounts, paper trades opened since FORWARD_START (oldest
/// close first), validations with a return per trade, followed signals, trade excursions. `now`: epoch microseconds.
pub fn forward_report(accounts: &[Value], trades: &[Value], validations: &[Value], followed: &[Value],
                      excursions: &[Value], reg: &Registry, now: i64) -> Value {
    let start = epoch(FORWARD_START) * 1_000_000;
    // timedelta.days, then a week at least
    let years = pyfloat::max((now - start).div_euclid(86_400_000_000) as f64 / 365.25, 1.0 / 52.0);
    let mixed = mixed_accounts(accounts);
    let accounts: Vec<&Value> = accounts.iter().filter(|a| !mixed.contains(name(a, "account_id"))).collect();
    let refs = backtest_references(validations);

    let mut excursion_keys: Vec<(&str, &str)> = Vec::new();
    let mut excursion_docs: HashMap<(&str, &str), Vec<&Value>> = HashMap::new();
    for d in excursions.iter().filter(|d| !mixed.contains(name(d, "account_id"))) {
        let key = (d["source"].as_str().expect("source"), name(d, "strategy"));
        excursion_docs.entry(key).or_insert_with(|| {
            excursion_keys.push(key);
            Vec::new()
        }).push(d);
    }

    // the accounts' strategies, then the others that traded, in order of first trade
    let mut by_strategy: Vec<(&str, Vec<&Value>)> = Vec::new();
    let mut index: HashMap<&str, usize> = HashMap::new();
    for a in &accounts {
        let strategy = name(a, "strategy");
        index.entry(strategy).or_insert_with(|| {
            by_strategy.push((strategy, Vec::new()));
            by_strategy.len() - 1
        });
    }
    for t in trades.iter().filter(|t| !mixed.contains(name(t, "account_id"))) {
        let strategy = name(t, "strategy");
        let k = *index.entry(strategy).or_insert_with(|| {
            by_strategy.push((strategy, Vec::new()));
            by_strategy.len() - 1
        });
        by_strategy[k].1.push(t);
    }
    let initial: HashMap<&str, f64> =
        accounts.iter().map(|a| (name(a, "strategy"), num(a, "initial_balance", 10_000.0))).collect();
    let n_trials = by_strategy.len().max(2);

    let mut rows: Vec<Value> = by_strategy
        .iter()
        .map(|(strategy, trades)| {
            let initial = initial.get(strategy).copied().unwrap_or(10_000.0);
            let mut row = strategy_report(strategy, trades, initial, n_trials, years, reg.modified(strategy));
            row["drift"] = drift(trades, initial, refs.get(*strategy));
            let none = Vec::new();
            row["excursions"] = Value::Object(excursion_summary(excursion_docs.get(&("paper", *strategy)).unwrap_or(&none)));
            row
        })
        .collect();
    rows.sort_by(|a, b| {
        b["trades"].as_u64().cmp(&a["trades"].as_u64()).then_with(|| a["strategy"].as_str().cmp(&b["strategy"].as_str()))
    });
    excursion_keys.sort();
    let live: Vec<Value> = excursion_keys
        .iter()
        .filter(|(source, _)| *source == "live")
        .map(|key| {
            let mut row = Map::new();
            row.insert("strategy".into(), json!(key.1));
            row.extend(excursion_summary(&excursion_docs[key]));
            Value::Object(row)
        })
        .collect();
    json!({
        "forward_start": FORWARD_START,
        "started": now >= start,
        "rule": {"min_trades": FORWARD_MIN_TRADES, "max_p_value": MAX_P_VALUE, "min_deflated_sharpe": MIN_DEFLATED_SHARPE},
        "drift_rule": {"min_trades": DRIFT_MIN_TRADES, "z": DRIFT_Z},
        "strategies": rows,
        "signals": signal_outcomes(followed),
        "live_excursions": live,
    })
}

// ── Each strategy's pairs replayed as one paper account ─────────────────────────────────────────────────────────

const YEAR_SECONDS: f64 = 365.25 * 86400.0;
const MAX_POSITIONS: usize = 3; // PaperPositionMonitor.PAPER_MAX_POSITIONS
const MAX_JPY: usize = 2;
const MAX_GBP: usize = 1;
const HIGH_CORRELATION: f64 = 0.70;

/// correlation_manager.CORRELATION_MATRIX as written, one pair twice (GBPUSD/NZDUSD: the later value holds).
const CORRELATION: &[(&str, &str, f64)] = &[
    ("EURUSD", "GBPUSD", 0.85), ("EURUSD", "AUDUSD", 0.75), ("EURUSD", "NZDUSD", 0.7), ("EURUSD", "USDCHF", -0.9),
    ("EURUSD", "USDJPY", -0.6), ("EURUSD", "EURJPY", 0.95), ("EURUSD", "EURGBP", 0.6), ("EURUSD", "EURCAD", 0.78),
    ("EURUSD", "EURAUD", 0.72), ("GBPUSD", "GBPJPY", 0.93), ("GBPUSD", "AUDUSD", 0.7), ("GBPUSD", "NZDUSD", 0.65),
    ("GBPUSD", "USDCHF", -0.8), ("GBPUSD", "USDJPY", -0.55), ("GBPUSD", "EURGBP", -0.7), ("GBPUSD", "GBPAUD", 0.85),
    ("GBPUSD", "GBPCAD", 0.88), ("GBPUSD", "GBPCHF", 0.91), ("GBPUSD", "GBPNZD", 0.82), ("GBPJPY", "EURJPY", 0.92),
    ("GBPJPY", "USDJPY", 0.85), ("GBPJPY", "AUDJPY", 0.83), ("GBPJPY", "GBPAUD", 0.87), ("GBPJPY", "GBPCAD", 0.86),
    ("GBPJPY", "GBPCHF", 0.89), ("GBPJPY", "GBPNZD", 0.84), ("GBPAUD", "GBPCAD", 0.92), ("GBPAUD", "GBPCHF", 0.88),
    ("GBPAUD", "GBPNZD", 0.95), ("GBPCAD", "GBPCHF", 0.9), ("GBPCAD", "GBPNZD", 0.87), ("GBPCHF", "GBPNZD", 0.86),
    ("USDJPY", "EURJPY", 0.88), ("USDJPY", "AUDJPY", 0.82), ("USDJPY", "NZDJPY", 0.8), ("USDJPY", "CADJPY", 0.79),
    ("USDJPY", "CHFJPY", 0.83), ("EURJPY", "AUDJPY", 0.85), ("EURJPY", "NZDJPY", 0.82), ("EURJPY", "CADJPY", 0.81),
    ("EURJPY", "CHFJPY", 0.86), ("AUDJPY", "NZDJPY", 0.93), ("AUDJPY", "CADJPY", 0.84), ("AUDJPY", "CHFJPY", 0.81),
    ("NZDJPY", "CADJPY", 0.82), ("NZDJPY", "CHFJPY", 0.79), ("CADJPY", "CHFJPY", 0.77), ("AUDUSD", "NZDUSD", 0.95),
    ("AUDUSD", "AUDJPY", 0.9), ("AUDUSD", "AUDCAD", 0.88), ("AUDUSD", "AUDCHF", 0.86), ("AUDUSD", "AUDNZD", 0.92),
    ("NZDUSD", "AUDJPY", 0.85), ("NZDUSD", "NZDJPY", 0.89), ("NZDUSD", "AUDNZD", -0.91), ("NZDUSD", "NZDCAD", 0.87),
    ("NZDUSD", "NZDCHF", 0.84), ("AUDCAD", "NZDCAD", 0.93), ("AUDNZD", "AUDJPY", 0.75), ("AUDNZD", "NZDJPY", -0.73),
    ("USDCHF", "USDJPY", 0.75), ("USDCHF", "AUDCHF", -0.82), ("USDCHF", "NZDCHF", -0.79),
    ("USDCHF", "CADCHF", -0.77), ("USDCHF", "CHFJPY", 0.8), ("AUDCHF", "NZDCHF", 0.93), ("AUDCHF", "CADCHF", 0.85),
    ("NZDCHF", "CADCHF", 0.84), ("USDCAD", "EURCAD", -0.85), ("USDCAD", "AUDCAD", -0.8), ("USDCAD", "NZDCAD", -0.78),
    ("USDCAD", "CADCHF", -0.82), ("USDCAD", "CADJPY", 0.73), ("EURCAD", "AUDCAD", 0.86), ("EURCAD", "NZDCAD", 0.83),
    ("XAUUSD", "EURUSD", 0.5), ("XAUUSD", "GBPUSD", 0.45), ("XAUUSD", "USDJPY", -0.4), ("XAUUSD", "GBPJPY", 0.35),
    ("XAUUSD", "EURJPY", 0.4), ("XAUUSD", "USDCHF", -0.55), ("XAUUSD", "AUDUSD", 0.52), ("XAGUSD", "XAUUSD", 0.92),
    ("XAGUSD", "EURUSD", 0.48), ("XAGUSD", "GBPUSD", 0.42), ("XAGUSD", "USDJPY", -0.38), ("XAGUSD", "GBPJPY", 0.32),
    ("XAGUSD", "EURJPY", 0.38), ("US100", "US500", 0.95), ("US100.cash", "US500.cash", 0.95),
    ("US30.cash", "US100.cash", 0.77), ("US30.cash", "US500.cash", 0.9), ("USOIL.cash", "UKOIL.cash", 0.97),
    ("GBPUSD", "NZDUSD", 0.75), ("US100", "EURUSD", 0.35), ("US100", "GBPUSD", 0.3), ("US100", "USDJPY", 0.55),
    ("US100", "GBPJPY", 0.5), ("US100", "EURJPY", 0.45), ("US100", "XAUUSD", 0.25), ("US100", "XAGUSD", 0.2),
    ("US100.cash", "EURUSD", 0.35), ("US100.cash", "GBPUSD", 0.3), ("US100.cash", "USDJPY", 0.55),
    ("US100.cash", "GBPJPY", 0.5), ("US100.cash", "EURJPY", 0.45), ("US100.cash", "XAUUSD", 0.25),
    ("US100.cash", "XAGUSD", 0.2), ("US500", "EURUSD", 0.32), ("US500", "GBPUSD", 0.28), ("US500", "USDJPY", 0.52),
    ("US500", "GBPJPY", 0.48), ("US500", "EURJPY", 0.42), ("US500", "XAUUSD", 0.22), ("US500", "XAGUSD", 0.18),
    ("US500.cash", "EURUSD", 0.32), ("US500.cash", "GBPUSD", 0.28), ("US500.cash", "USDJPY", 0.52),
    ("US500.cash", "GBPJPY", 0.48), ("US500.cash", "EURJPY", 0.42), ("US500.cash", "XAUUSD", 0.22),
    ("US500.cash", "XAGUSD", 0.18), ("US30", "USDJPY", 0.65), ("US30", "XAUUSD", 0.3), ("US30", "SPX500", 0.98),
    ("US30", "NAS100", 0.92), ("SPX500", "NAS100", 0.95),
];

/// `get_correlation`: 1 for the same symbol, else the table's last entry for the pair in either order (the
/// symmetric dict is filled in the table's order), 0 if none.
pub fn correlation(a: &str, b: &str) -> f64 {
    if a == b {
        return 1.0;
    }
    CORRELATION.iter().rev().find(|(x, y, _)| (*x == a && *y == b) || (*x == b && *y == a)).map_or(0.0, |e| e.2)
}

/// `can_open_position_advanced` with the paper account's limits: None if allowed, else the reason. Its last check
/// (the same symbol held the other way) never fires: the same symbol has correlation 1 and is refused before.
pub fn position_rule(symbol: &str, held: &[&str]) -> Option<String> {
    if held.len() >= MAX_POSITIONS {
        return Some(format!("Max total positions ({MAX_POSITIONS})"));
    }
    if symbol.contains("JPY") && held.iter().filter(|h| h.contains("JPY")).count() >= MAX_JPY {
        return Some(format!("Max JPY positions ({MAX_JPY}) - Risk intervention BoJ"));
    }
    if symbol.contains("GBP") && held.iter().filter(|h| h.contains("GBP")).count() >= MAX_GBP {
        return Some(format!("Max GBP positions ({MAX_GBP})"));
    }
    held.iter().find_map(|h| {
        let c = correlation(symbol, h);
        (c.abs() >= HIGH_CORRELATION).then(|| format!("High correlation with {h} ({c:.2})"))
    })
}

/// A paper account's run over its pairs' trades: signals in the window, the trades taken (entry, exit, return %),
/// and the refused ones by the first three words of the reason, in order of first refusal.
pub struct Replay {
    pub signals: usize,
    pub taken: Vec<(i64, i64, f64)>,
    pub refused: Vec<(String, usize)>,
}

/// `replay_account`: pairs are (symbol, pack_trades of its stored trades); start, end: the window in epoch seconds.
pub fn replay_account(pairs: &[(&str, &Value)], start: i64, end: i64) -> Replay {
    let mut signals: Vec<(i64, &str, i64, bool, f64)> = Vec::new();
    for &(symbol, p) in pairs {
        let col = |k: &str| p[k].as_array().unwrap_or_else(|| panic!("portfolio_trades.{k}"));
        let (entry, exit, buy, ret) = (col("entry"), col("exit"), col("buy"), col("ret"));
        for k in 0..entry.len().min(exit.len()).min(buy.len()).min(ret.len()) {
            let (e, x) = (entry[k].as_i64().expect("entry"), exit[k].as_i64().expect("exit"));
            if e >= start && x <= end {
                signals.push((e, symbol, x, buy[k].as_bool().expect("buy"), ret[k].as_f64().expect("ret")));
            }
        }
    }
    signals.sort_by(|a, b| {
        (a.0, a.1, a.2, a.3).cmp(&(b.0, b.1, b.2, b.3)).then_with(|| a.4.partial_cmp(&b.4).expect("finite return"))
    });
    let mut held: Vec<(&str, i64)> = Vec::new();
    let (mut taken, mut refused) = (Vec::new(), Vec::<(String, usize)>::new());
    for &(entry, symbol, exit, _buy, ret) in &signals {
        held.retain(|h| h.1 > entry); // a position closed at or before this entry frees its slot
        let symbols: Vec<&str> = held.iter().map(|h| h.0).collect();
        match position_rule(symbol, &symbols) {
            None => {
                held.push((symbol, exit));
                taken.push((entry, exit, ret));
            }
            Some(reason) => {
                let key = reason.split_whitespace().take(3).collect::<Vec<_>>().join(" ");
                match refused.iter_mut().find(|r| r.0 == key) {
                    Some(r) => r.1 += 1,
                    None => refused.push((key, 1)),
                }
            }
        }
    }
    Replay { signals: signals.len(), taken, refused }
}

/// `judge`: the account's trades held to the pair thresholds a trade list can be held to.
pub fn judge(taken: &[(i64, i64, f64)], start: i64, end: i64, n_trials: u64) -> Map<String, Value> {
    let rets: Vec<f64> = taken.iter().map(|t| t.2).collect();
    let pnls: Vec<f64> = rets.iter().map(|&r| r * INITIAL_CAPITAL / 100.0).collect();
    let years_span = pyfloat::max((end - start) as f64 / YEAR_SECONDS, 1.0 / 12.0);
    let m = compute_metrics(&pnls, &rets, INITIAL_CAPITAL, Some(years_span));
    let p_value = run_permutation_test(&m.trade_returns, N_PERMUTATIONS_DEFAULT, 42).p_value;
    let dsr = deflated_sharpe(&m.trade_returns, n_trials);
    let rows: Vec<(i32, f64, f64)> =
        taken.iter().zip(&pnls).map(|(t, &p)| (DateTime::from_timestamp(t.0, 0).expect("entry").year(), t.2, p)).collect();
    let years = validation::year_controls(&rows);
    let mut worst_day = 0.0;
    if !taken.is_empty() {
        // closed trades on FTMO's day, summed as pandas' groupby does (Kahan, in trade order)
        let mut days: HashMap<NaiveDate, (f64, f64)> = HashMap::new();
        for t in taken {
            let (sum, comp) = days.entry(validation::cest_day(t.1)).or_insert((0.0, 0.0));
            let y = t.2 - *comp;
            let s = *sum + y;
            *comp = s - *sum - y;
            *sum = s;
        }
        worst_day = days.values().map(|d| d.0).fold(f64::INFINITY, f64::min);
    }
    let sharpe = if taken.len() >= MIN_TRADES_FOR_SHARPE { m.sharpe } else { 0.0 };
    let f = |k: &str| years[k].as_f64().expect("year control");
    let passes = sharpe >= THRESHOLD_IS_SHARPE
        && p_value < THRESHOLD_IS_PVALUE
        && dsr >= THRESHOLD_DEFLATED_SHARPE
        && f("years_positive_share") >= THRESHOLD_YEARS_POSITIVE
        && f("without_best5_pnl") > 0.0;
    let mut out = Map::new();
    out.insert("trades".into(), json!(taken.len()));
    out.insert("return_pct".into(), json!(m.total_return));
    out.insert("max_drawdown_pct".into(), json!(m.max_drawdown));
    out.insert("worst_day_closed_pct".into(), json!(finite(pyfloat::min(worst_day, 0.0))));
    out.insert("win_rate".into(), json!(m.win_rate));
    out.insert("sharpe".into(), json!(sharpe));
    out.insert("p_value".into(), json!(p_value));
    out.insert("deflated_sharpe".into(), json!(dsr));
    out.extend(years.as_object().expect("year controls").clone());
    out.insert("passes".into(), json!(passes));
    out
}

/// `account`: one strategy's stored pairs replayed as one account, over the window all its symbols cover.
fn account(docs: &[&Value], n_trials: u64) -> Value {
    let range = |d: &Value, k: usize| epoch(d["data_range"][k].as_str().expect("data_range"));
    let start = docs.iter().map(|d| range(d, 0)).max().expect("pairs");
    let end = docs.iter().map(|d| range(d, 1)).min().expect("pairs");
    let pairs: Vec<(&str, &Value)> = docs.iter().map(|d| (name(d, "symbol"), &d["portfolio_trades"])).collect();
    let replay = replay_account(&pairs, start, end);
    let mut symbols: Vec<&str> = docs.iter().map(|d| name(d, "symbol")).collect();
    symbols.sort();
    let validated_at = docs.iter().map(|d| d.get("validated_at").and_then(Value::as_str).unwrap_or("")).min().unwrap_or("");
    let mut out = Map::new();
    out.insert("strategy_name".into(), docs[0]["strategy_name"].clone());
    out.insert("symbols".into(), json!(symbols));
    out.insert("window".into(), json!([iso_utc(start), iso_utc(end)]));
    out.insert("validated_at".into(), json!(validated_at));
    out.insert("signals".into(), json!(replay.signals));
    out.insert("refused".into(), Value::Object(replay.refused.into_iter().map(|(k, n)| (k, json!(n))).collect()));
    out.extend(judge(&replay.taken, start, end, n_trials));
    Value::Object(out)
}

/// `portfolio_report` from its query's documents (pairs with portfolio_trades and no error).
pub fn portfolio_report(docs: &[Value], n_trials: u64) -> Value {
    let mut groups: Vec<(&str, Vec<&Value>)> = Vec::new();
    for doc in docs {
        let strategy = name(doc, "strategy_name");
        match groups.iter_mut().find(|g| g.0 == strategy) {
            Some(g) => g.1.push(doc),
            None => groups.push((strategy, vec![doc])),
        }
    }
    let mut accounts: Vec<Value> = groups.iter().map(|g| account(&g.1, n_trials)).collect();
    accounts.sort_by(|a, b| b["sharpe"].as_f64().partial_cmp(&a["sharpe"].as_f64()).expect("finite Sharpe"));
    json!({
        "rule": {"max_positions": MAX_POSITIONS, "max_jpy": MAX_JPY, "max_gbp": MAX_GBP, "max_correlation": HIGH_CORRELATION,
                 "min_sharpe": THRESHOLD_IS_SHARPE, "max_p_value": THRESHOLD_IS_PVALUE,
                 "min_deflated_sharpe": THRESHOLD_DEFLATED_SHARPE, "min_years_positive": THRESHOLD_YEARS_POSITIVE},
        "accounts": accounts,
    })
}

// ── Best strategy a symbol ──────────────────────────────────────────────────────────────────────────────────────

const BEST_MIN_TRADES: f64 = 30.0;
const BEST_RULE: &str = "Latest validation of each strategy on the symbol, approved (backtest controls and forward \
paper trades), at least 30 trades and a positive net gain a trade; the highest t of that gain wins. Symbols without \
one are not traded.";

/// `best_per_symbol`: one row a symbol, strongest first. `available`: the registered strategies live may run.
pub fn best_per_symbol(validations: &[Value], available: &HashSet<&str>) -> Vec<Value> {
    let mut latest: Vec<((&str, &str), &Value)> = Vec::new(); // dict: first position, last value
    for v in by_validation_time(validations) {
        let key = (resolve_name(v["strategy_name"].as_str().expect("strategy_name")), v["symbol"].as_str().expect("symbol"));
        match latest.iter_mut().find(|l| l.0 == key) {
            Some(l) => l.1 = v,
            None => latest.push((key, v)),
        }
    }
    let mut best: Vec<Value> = Vec::new();
    for ((strategy, symbol), v) in latest {
        let (n, mean, sd) = return_per_trade(v);
        let tests = v.get("tests").filter(|t| truthy(Some(t)));
        if !truthy(tests.and_then(|t| t.get("approved"))) {
            continue; // audit P8
        }
        let (Some(mean), Some(sd)) = (mean, sd) else { continue };
        if !available.contains(strategy) || n == 0.0 || n < BEST_MIN_TRADES || mean <= 0.0 || sd == 0.0 {
            continue;
        }
        let t = mean / sd * n.sqrt();
        let held = best.iter().position(|b| b["symbol"] == symbol);
        if held.is_some_and(|i| best[i]["t"].as_f64().expect("t") >= t) {
            continue;
        }
        let test = |k: &str| tests.and_then(|t| t.get(k)).cloned().unwrap_or(Value::Null);
        let row = json!({
            "symbol": symbol,
            "strategy": strategy,
            "validated_as": v["strategy_name"],
            "trades": n as i64,
            "gain_per_trade_pct": round(mean, 4),
            "total_pct": round(mean * n, 2),
            "t": round(t, 2),
            "max_drawdown_pct": test("max_drawdown"),
            "walk_forward_p": test("walk_forward_p_value"),
            "random_entries_p": test("random_entries_p_value"),
            "approved": true,
            "validated_at": py_str(v, "validated_at"),
        });
        match held {
            Some(i) => best[i] = row,
            None => best.push(row),
        }
    }
    best.sort_by(|a, b| (-a["t"].as_f64().unwrap()).partial_cmp(&-b["t"].as_f64().unwrap()).expect("finite t"));
    best
}

/// `load_best_per_symbol` from its query's documents, with the validated symbols left without a strategy.
pub fn load_best_per_symbol(validations: &[Value], reg: &Registry) -> Value {
    let available: HashSet<&str> = reg.available.iter().map(String::as_str).collect();
    let pairs = best_per_symbol(validations, &available);
    let mapped: HashSet<&str> = pairs.iter().map(|p| p["symbol"].as_str().unwrap()).collect();
    let mut without: Vec<&str> =
        validations.iter().map(|v| v["symbol"].as_str().expect("symbol")).filter(|s| !mapped.contains(s)).collect();
    without.sort();
    without.dedup();
    let assignments: Map<String, Value> =
        pairs.iter().map(|p| (p["symbol"].as_str().unwrap().to_string(), json!([p["strategy"]]))).collect();
    json!({"rule": BEST_RULE, "min_trades": BEST_MIN_TRADES as i64, "pairs": pairs, "without": without,
           "assignments": assignments})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn solo_r_as_python_gives_it() {
        // forward_test.solo_r on the same signals (2026-12-17): a signal opened while the last taken is open is
        // skipped, one without R too; commission in R (EURUSD 5 $ a lot since 2026-12-18, BTC a share of the price, US500 none)
        let sig = |o: &str, c: &str, r: Value, e: f64, s: f64| {
            json!({"opened_at": o, "closed_at": c, "r": r, "entry_price": e, "initial_stop": s})
        };
        let eur = [
            sig("a1", "a3", json!(1.0), 1.1, 1.099),
            sig("a2", "a4", json!(5.0), 1.1, 1.099),
            sig("a3", "a5", json!(-1.0), 1.1, 1.099),
            sig("a6", "a7", Value::Null, 1.1, 1.099),
            sig("a8", "a9", json!(0.5), 1.1, 1.099),
        ];
        assert_eq!(solo_r("EURUSD", &eur.iter().collect::<Vec<_>>()), vec![0.9047619047619149, -1.0, 0.4285714285714362]);
        let btc = sig("a1", "a2", json!(2.0), 90000.0, 89400.0);
        assert_eq!(solo_r("BTCUSD", &[&btc]), vec![1.7334851936218678]);
        let us500 = sig("a1", "a2", json!(1.5), 6000.0, 5990.0);
        assert_eq!(solo_r("US500.cash", &[&us500]), vec![1.5]);
    }

    #[test]
    fn sprt_verdicts_as_python_gives_them() {
        // values from forward_test.sprt on the same streams (2026-12-16)
        let bt = json!([300, 0.4, 0.8]);
        let alt: Vec<f64> = (0..100).map(|k| if k % 2 == 0 { 1.0 } else { -0.6 }).collect();
        let v = sprt(&alt, Some(&bt));
        assert_eq!(v, json!({"verdict": "approved", "decided_at_trade": 83, "llr": 2.8099, "expected_trades": 62}));
        assert_eq!(sprt(&alt[..28], Some(&bt))["verdict"], "waiting");
        assert_eq!(sprt(&alt[..28], Some(&bt))["llr"], json!(0.8438));
        let losing: Vec<f64> = (0..100).map(|k| if k % 2 == 0 { 0.5 } else { -0.9 }).collect();
        assert_eq!(sprt(&losing, Some(&bt)), json!({"verdict": "rejected", "decided_at_trade": 30, "llr": -2.8125, "expected_trades": 62}));
        let wide: Vec<f64> = (0..120).map(|k| if k % 2 == 0 { 3.0 } else { -2.4 }).collect();
        assert_eq!(sprt(&wide, Some(&bt))["llr"], json!(0.6529)); // the forward's sd, larger, slows it down
        for none in [Some(json!([300, -0.1, 0.8])), Some(json!([0, null, null])), None] {
            assert_eq!(sprt(&alt, none.as_ref())["verdict"], "no_backtest");
        }
        let gate = pair_forward(&alt, true, Some(&bt)); // approved by the test, but the code changed since the freeze
        assert_eq!((gate["verdict"].as_str(), gate["passed"].as_bool()), (Some("approved"), Some(false)));
    }

    #[test]
    fn correlation_reads_the_table_both_ways() {
        assert_eq!(correlation("GBPUSD", "NZDUSD"), 0.75); // listed twice: the later value
        assert_eq!(correlation("NZDUSD", "GBPUSD"), 0.75);
        assert_eq!(correlation("USDCHF", "EURUSD"), -0.9);
        assert_eq!(correlation("EURUSD", "EURUSD"), 1.0);
        assert_eq!(correlation("EURUSD", "BTCUSD"), 0.0);
    }

    #[test]
    fn position_rule_order() {
        assert_eq!(position_rule("XAUUSD", &["EURUSD", "USDJPY", "US30.cash"]).unwrap(), "Max total positions (3)");
        assert_eq!(position_rule("GBPJPY", &["USDJPY", "EURJPY"]).unwrap(), "Max JPY positions (2) - Risk intervention BoJ");
        assert_eq!(position_rule("GBPJPY", &["GBPUSD"]).unwrap(), "Max GBP positions (1)");
        assert_eq!(position_rule("EURJPY", &["EURUSD"]).unwrap(), "High correlation with EURUSD (0.95)");
        assert_eq!(position_rule("EURUSD", &["EURUSD"]).unwrap(), "High correlation with EURUSD (1.00)");
        assert!(position_rule("XAUUSD", &["EURUSD"]).is_none());
    }

    #[test]
    fn benjamini_hochberg_keeps_up_to_the_last_rank_under_the_line() {
        // q = 0.10 over 4: lines 0.025, 0.05, 0.075, 0.1
        // 0.06 is over its line (rank 2) but 0.07 is under its own (rank 3): both kept
        assert_eq!(benjamini_hochberg(&[0.07, 0.2, 0.01, 0.06], 0.10), vec![true, false, true, true]);
        assert_eq!(benjamini_hochberg(&[0.09, 0.2, 0.01, 0.06], 0.10), vec![false, false, true, false]);
        assert_eq!(benjamini_hochberg(&[0.5, f64::NAN], 0.10), vec![false, false]);
    }
}

/// Every report of the validation page from what its queries read (research/rust_port/reports_dump.sh's files: weekly,
/// bh_rows, results, accounts, fwd_trades, rpt, outcomes, excursions, portfolio), at `now` (micros): pbo,
/// optimizer_summary and bh_marks (the results' marks, in their order), forward, portfolio, best_per_symbol.
pub fn page(files: &Map<String, Value>, reg: &Registry, now: i64) -> Map<String, Value> {
    let rows = |k: &str| files.get(k).and_then(Value::as_array).cloned().unwrap_or_default();
    let mut out = Map::new();
    let weekly = rows("weekly");
    let empty = Map::new();
    let weeks: Vec<&Map<String, Value>> = weekly.iter().map(|d| d["weekly_returns"].as_object().unwrap_or(&empty)).collect();
    out.insert("pbo".into(), compute_pbo(&pbo_matrix(&weeks), weeks.len(), 16));
    let mut docs = rows("results");
    out.insert("optimizer_summary".into(), optimizer_bh(&rows("bh_rows"), &mut docs));
    let marks: Vec<Value> = docs
        .iter()
        .map(|d| d.get("optimizer").and_then(Value::as_object).and_then(|o| o.get("bh_survives")).cloned().unwrap_or(Value::Null))
        .collect();
    out.insert("bh_marks".into(), json!(marks));
    let rpt = rows("rpt");
    out.insert("forward".into(),
               forward_report(&rows("accounts"), &rows("fwd_trades"), &rpt, &rows("outcomes"), &rows("excursions"), reg, now));
    out.insert("portfolio".into(), portfolio_report(&rows("portfolio"), reg.n_validation_trials));
    out.insert("best_per_symbol".into(), load_best_per_symbol(&rpt, reg));
    out
}

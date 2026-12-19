//! H4/D1 swing pairs as one FTMO account (research/swing_hf_2026_12_19/PLAN.md, axis 1). Research only: nothing in
//! the bot reads it.
//!
//! swing_portfolio <n_trials> <file>...   (each file: one stored validation, or a JSON array of them)
//!
//! Pairs of the plan's strategies are kept on their trades before CUT (>= 10, mean return > 0); the kept pairs' trades
//! after CUT are replayed as one paper account with the house rule (reports::replay_account: 3 positions, 2 JPY,
//! 1 GBP, correlation 0.70) and held to the house account judge. FTMO challenge attempts on closed trades only.

use botcore::reports::{epoch_micros, judge, replay_account};
use botcore::validation::cest_day;
use chrono::{DateTime, Datelike, NaiveDate};
use serde_json::{json, Value};
use std::collections::HashSet;

const UNIVERSE: [&str; 4] = ["TREND_BREAKOUT_D1", "EMA_PULLBACK", "MOMENTUM_CROSS_ASSET", "PROP_DONCHIAN"];
const CUT: &str = "2024-10-17T00:00:00+00:00";
const MIN_IS_TRADES: usize = 10;
const TARGET: f64 = 10.0;
const DAILY: f64 = 5.0;
const OVERALL: f64 = 10.0;
const MIN_DAYS: usize = 4;

fn secs(iso: &str) -> i64 {
    epoch_micros(iso).div_euclid(1_000_000)
}

/// FTMO attempts started at each month start in [start, end): +10 % on closed trades with 4 trading days before a
/// closed day of -5 % or a closed balance of -10 %. `scale` resizes each trade's return (1.0 = the pair's own sizing).
fn challenges(taken: &[(i64, i64, f64)], start: i64, end: i64, scale: f64) -> Value {
    let mut by_exit: Vec<&(i64, i64, f64)> = taken.iter().collect();
    by_exit.sort_by_key(|t| (t.1, t.0));
    let first = DateTime::from_timestamp(start, 0).unwrap().date_naive();
    let mut month = NaiveDate::from_ymd_opt(first.year(), first.month(), 1).unwrap();
    if month.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp() < start {
        month = month.checked_add_months(chrono::Months::new(1)).unwrap();
    }
    let (mut passed, mut failed, mut unfinished, mut days) = (0, 0, 0, Vec::new());
    loop {
        let m0 = month.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
        if m0 >= end {
            break;
        }
        let (mut bal, mut day, mut day_pnl, mut outcome) = (0.0, None, 0.0, None);
        let mut entry_days: HashSet<NaiveDate> = HashSet::new();
        for t in by_exit.iter().filter(|t| t.0 >= m0) {
            let d = cest_day(t.1);
            if day != Some(d) {
                day = Some(d);
                day_pnl = 0.0;
            }
            bal += t.2 * scale;
            day_pnl += t.2 * scale;
            entry_days.extend(taken.iter().filter(|u| u.0 >= m0 && u.0 <= t.1).map(|u| cest_day(u.0)));
            if day_pnl <= -DAILY || bal <= -OVERALL {
                outcome = Some(false);
                break;
            }
            if bal >= TARGET && entry_days.len() >= MIN_DAYS {
                days.push((t.1 - m0) / 86_400);
                outcome = Some(true);
                break;
            }
        }
        match outcome {
            Some(true) => passed += 1,
            Some(false) => failed += 1,
            None => unfinished += 1,
        }
        month = month.checked_add_months(chrono::Months::new(1)).unwrap();
    }
    days.sort();
    json!({"attempts": passed + failed + unfinished, "passed": passed, "failed": failed, "unfinished": unfinished,
           "median_days_to_pass": days.get(days.len() / 2)})
}

fn profit_factor(taken: &[(i64, i64, f64)]) -> f64 {
    let win: f64 = taken.iter().map(|t| t.2.max(0.0)).sum();
    let loss: f64 = -taken.iter().map(|t| t.2.min(0.0)).sum::<f64>();
    if loss > 0.0 { win / loss } else { f64::INFINITY }
}

fn account(label: &str, pairs: &[(&str, &Value)], start: i64, end: i64, n_trials: u64) -> Value {
    let replay = replay_account(pairs, start, end);
    let mut out = judge(&replay.taken, start, end, n_trials);
    out.insert("label".into(), json!(label));
    out.insert("pairs".into(), json!(pairs.len()));
    out.insert("signals".into(), json!(replay.signals));
    out.insert("refused".into(), json!(replay.refused));
    out.insert("profit_factor".into(), json!(profit_factor(&replay.taken)));
    out.insert("ftmo_1pct".into(), challenges(&replay.taken, start, end, 1.0));
    out.insert("ftmo_0_5pct".into(), challenges(&replay.taken, start, end, 0.5));
    Value::Object(out)
}

fn as_pairs<'a>(ds: &[&'a Value]) -> Vec<(&'a str, &'a Value)> {
    ds.iter().map(|d| (d["symbol"].as_str().unwrap(), &d["portfolio_trades"])).collect()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    assert!(args.len() >= 3, "usage: swing_portfolio <n_trials> <file>...");
    let n_trials: u64 = args[1].parse().expect("n_trials");
    let mut docs: Vec<Value> = Vec::new();
    for f in &args[2..] {
        let v: Value = serde_json::from_str(&std::fs::read_to_string(f).expect("file")).expect("json");
        match v {
            Value::Array(a) => docs.extend(a),
            one => docs.push(one),
        }
    }
    docs.retain(|d| {
        UNIVERSE.contains(&d["strategy_name"].as_str().unwrap_or("")) && d["error"].is_null() && d["portfolio_trades"].is_object()
    });
    let cut = secs(CUT);
    let start = docs.iter().map(|d| secs(d["data_range"][0].as_str().unwrap())).max().expect("pairs");
    let end = docs.iter().map(|d| secs(d["data_range"][1].as_str().unwrap())).min().expect("pairs");
    let mut kept = Vec::new();
    let mut rows = Vec::new();
    for d in &docs {
        let p = &d["portfolio_trades"];
        let (entry, ret) = (p["entry"].as_array().unwrap(), p["ret"].as_array().unwrap());
        let is: Vec<f64> = entry.iter().zip(ret).filter(|(e, _)| e.as_i64().unwrap() < cut).map(|(_, r)| r.as_f64().unwrap()).collect();
        let mean = if is.is_empty() { 0.0 } else { is.iter().sum::<f64>() / is.len() as f64 };
        let keep = is.len() >= MIN_IS_TRADES && mean > 0.0;
        rows.push(json!({"strategy": d["strategy_name"], "symbol": d["symbol"], "is_trades": is.len(), "is_mean_ret": mean, "kept": keep}));
        if keep {
            kept.push(d);
        }
    }
    // the house rule reads the symbol: a symbol held by one strategy blocks it for the others, as one paper account
    let all: Vec<&Value> = docs.iter().collect();
    let (kept_p, all_p) = (as_pairs(&kept), as_pairs(&all));
    let out = json!({
        "universe": UNIVERSE, "cut": CUT, "window": [start, end], "n_trials": n_trials,
        "pairs": rows,
        "oos_kept": account("OOS, pairs kept on IS", &kept_p, cut, end, n_trials),
        "oos_all": account("OOS, every pair (no selection)", &all_p, cut, end, n_trials),
        "is_kept": account("IS, pairs kept on IS (selection's own period)", &kept_p, start, cut, n_trials),
    });
    println!("{}", serde_json::to_string_pretty(&out).unwrap());
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn challenge_passes_fails_and_waits() {
        let day = 86_400;
        let m0 = secs("2025-01-01T00:00:00+00:00");
        // four winning days of +3 % from the 2nd: target on the 4th day of trading
        let wins: Vec<(i64, i64, f64)> = (1..5).map(|k| (m0 + k * day + 3600, m0 + k * day + 7200, 3.0)).collect();
        let r = challenges(&wins, m0, m0 + 20 * day, 1.0);
        assert_eq!((r["passed"].as_i64(), r["median_days_to_pass"].as_i64()), (Some(1), Some(4)), "{r}");
        // the same at half size: +6 %, never reached
        assert_eq!(challenges(&wins, m0, m0 + 20 * day, 0.5)["unfinished"].as_i64(), Some(1));
        // a -5 % closed day fails
        let bad = vec![(m0 + day, m0 + day + 60, -2.5), (m0 + day + 120, m0 + day + 180, -2.5)];
        assert_eq!(challenges(&bad, m0, m0 + 20 * day, 1.0)["failed"].as_i64(), Some(1));
        assert!((profit_factor(&bad) - 0.0).abs() < 1e-12);
    }
}

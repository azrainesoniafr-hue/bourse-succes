//! The validation page's reports (botcore::reports) on a read-only export: research/rust_port/reports_dump.sh, plus
//! the context.json py_reports.py writes there (registry, settings, report time).
//!     reports <dump dir> <out.json>
//! research/rust_port/py_reports.py compare checks the output against the backend's Python on the same export.

use botcore::reports::{self, Registry};
use serde_json::{json, Map, Value};
use std::path::Path;
use std::time::Instant;

/// mongoexport's relaxed extended JSON back to plain values (the export holds only `$oid` tags).
fn plain(v: Value) -> Value {
    match v {
        Value::Object(o) if o.len() == 1 && o.contains_key("$oid") => o["$oid"].clone(),
        Value::Object(o) => {
            assert!(!o.keys().any(|k| k.starts_with('$')), "extended JSON tag not read: {o:?}");
            Value::Object(o.into_iter().map(|(k, x)| (k, plain(x))).collect())
        }
        Value::Array(a) => Value::Array(a.into_iter().map(plain).collect()),
        other => other,
    }
}

fn load(dir: &Path, file: &str) -> Vec<Value> {
    let text = std::fs::read_to_string(dir.join(format!("{file}.json"))).unwrap_or_else(|e| panic!("{file}: {e}"));
    match plain(serde_json::from_str(&text).expect("JSON")) {
        Value::Array(a) => a,
        _ => panic!("{file}: not an array"),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 {
        eprintln!("usage: reports <dump dir> <out.json>");
        std::process::exit(2);
    }
    let dir = Path::new(&args[1]);
    let context: Value = serde_json::from_str(&std::fs::read_to_string(dir.join("context.json")).expect("context.json")).unwrap();
    let object = |k: &str| context[k].as_object().cloned().unwrap_or_default();
    let reg = Registry {
        frozen: object("frozen"),
        fingerprints: object("fingerprints"),
        available: context["available"].as_array().unwrap().iter().map(|s| s.as_str().unwrap().to_string()).collect(),
        n_validation_trials: context["n_validation_trials"].as_u64().unwrap(),
    };
    let now = reports::epoch_micros(context["now"].as_str().unwrap());
    let started = Instant::now();
    let mut out = Map::new();

    let weekly = load(dir, "weekly");
    let weeks: Vec<&Map<String, Value>> = weekly.iter().map(|d| d["weekly_returns"].as_object().expect("weekly_returns")).collect();
    out.insert("pbo".into(), reports::compute_pbo(&reports::pbo_matrix(&weeks), weeks.len(), 16));

    let mut docs = load(dir, "results");
    out.insert("optimizer_summary".into(), reports::optimizer_bh(&load(dir, "bh_rows"), &mut docs));
    let marks: Vec<Value> = docs
        .iter()
        .map(|d| d.get("optimizer").and_then(Value::as_object).and_then(|o| o.get("bh_survives")).cloned().unwrap_or(Value::Null))
        .collect();
    out.insert("bh_marks".into(), json!(marks));

    let (accounts, trades, rpt) = (load(dir, "accounts"), load(dir, "fwd_trades"), load(dir, "rpt"));
    out.insert("forward".into(),
               reports::forward_report(&accounts, &trades, &rpt, &load(dir, "outcomes"), &load(dir, "excursions"), &reg, now));
    out.insert("portfolio".into(), reports::portfolio_report(&load(dir, "portfolio"), reg.n_validation_trials));
    out.insert("best_per_symbol".into(), reports::load_best_per_symbol(&rpt, &reg));
    let mut approved = rpt.clone();
    for v in approved.iter_mut() {
        if !v.get("tests").is_some_and(Value::is_object) {
            v["tests"] = json!({});
        }
        v["tests"]["approved"] = json!(true);
    }
    out.insert("best_per_symbol_all_approved".into(), reports::load_best_per_symbol(&approved, &reg));
    // every stored pair through the gate, half of them approved by their backtest (as py_reports.py)
    let gates: Vec<Value> = rpt
        .iter()
        .enumerate()
        .map(|(k, v)| {
            let mut result = json!({"strategy_name": v["strategy_name"], "symbol": v["symbol"], "tests": {"approved": k % 2 == 0}});
            reports::forward_gate(&mut result, &accounts, &trades, &reg);
            result
        })
        .collect();
    out.insert("pair_forward".into(), json!(gates));

    std::fs::write(&args[2], serde_json::to_string(&Value::Object(out)).unwrap()).expect("write");
    eprintln!("rust reports written in {:.2} s", started.elapsed().as_secs_f64());
}

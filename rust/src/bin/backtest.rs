//! The backtest page's engine (botcore::backtest) on a list of configs, written as JSON like
//! research/rust_port/py_backtest.py writes Python's.
//!
//! backtest <cases.json> <backtest-data dir> <backend dir> <out.json>
//! cases.json: [{"id": "...", "config": {BacktestConfig fields}}, ...]

use botcore::backtest::{self, M1Cache};
use botcore::costs::CostData;
use serde_json::{json, Map, Value};
use std::path::Path;
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 5 {
        eprintln!("usage: backtest <cases.json> <backtest-data dir> <backend dir> <out.json>");
        std::process::exit(2);
    }
    let read = std::fs::read_to_string(&args[1]).unwrap_or_else(|e| fail(&e.to_string()));
    let cases: Vec<Value> = serde_json::from_str(&read).unwrap_or_else(|e| fail(&e.to_string()));
    let costs = CostData::load(Path::new(&args[3])).unwrap_or_else(|e| fail(&e));
    let mut m1 = M1Cache::new(Path::new(&args[2]));
    let mut out = Map::new();
    let t0 = Instant::now();
    for case in &cases {
        let id = case["id"].as_str().expect("case id").to_string();
        let cfg: backtest::Config = serde_json::from_value(case["config"].clone()).unwrap_or_else(|e| fail(&format!("{id}: {e}")));
        let t = Instant::now();
        let answer = match backtest::run(&cfg, &mut m1, &costs) {
            Ok(o) => json!({"result": o.result, "metrics": o.metrics, "trades": o.trades, "answers": o.answers}),
            Err(e) => json!({"error": e}),
        };
        println!("{id}: {:.2}s {}", t.elapsed().as_secs_f64(), answer.get("error").map_or(String::new(), |e| e.to_string()));
        out.insert(id, answer);
    }
    std::fs::write(&args[4], Value::Object(out).to_string()).unwrap_or_else(|e| fail(&e.to_string()));
    println!("{} cases in {:.1}s", cases.len(), t0.elapsed().as_secs_f64());
}

fn fail(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(1);
}

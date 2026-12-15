//! tune_judge <units.json> <out.json>
//! The strategy lab's tuning judge (rust/src/tune.rs) on the units research/rust_port/py_tune.py recorded from
//! Python's tune.run_unit; that script compares the two files. The trades are read from the snapshot next to
//! units.json (header "runs").

use botcore::tune::{run_unit, Runs, Setting, Unit};
use serde_json::{json, Value};
use std::path::Path;

/// [[name, value], ...] in the strategy's own order
fn setting(v: &Value) -> Setting {
    v.as_array().unwrap().iter().map(|kv| (kv[0].as_str().unwrap().to_string(), kv[1].as_f64().unwrap())).collect()
}

fn floats(v: &Value) -> Vec<f64> {
    v.as_array().unwrap().iter().map(|x| x.as_f64().unwrap()).collect()
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() != 3 {
        eprintln!("usage: tune_judge <units.json> <out.json>");
        std::process::exit(2);
    }
    let path = Path::new(&a[1]);
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).expect("units.json")).expect("json");
    let h = &doc["header"];
    let runs = path.parent().unwrap().join(h["runs"].as_str().unwrap());
    let (family, lab) = (floats(&h["family"]), floats(&h["lab_p_values"]));
    let hold = chrono::DateTime::parse_from_rfc3339(h["holdout_start"].as_str().unwrap()).unwrap();
    let hold_ns = hold.timestamp() * 1_000_000_000;
    let started = std::time::Instant::now();
    let mut out = Vec::new();
    for u in doc["units"].as_array().unwrap() {
        let (name, symbol) = (u["name"].as_str().unwrap(), u["symbol"].as_str().unwrap());
        let axes = u["axes"].as_array().unwrap().iter().map(|kv| (kv[0].as_str().unwrap().to_string(), floats(&kv[1]))).collect();
        let mut unit = Unit {
            runs: Runs::new(runs.clone(), name, symbol),
            axes,
            own: setting(&u["own"]),
            family: &family,
            lab_p_values: &lab,
            validation_trials: h["validation_trials"].as_u64().unwrap(),
            holdout_start: hold_ns,
            random_entries_p: None,
        };
        let got = match run_unit(&mut unit) {
            Ok(entry) => json!({"name": name, "symbol": symbol, "entry": entry}),
            Err(e) if e.starts_with("MISSING ") => json!({"name": name, "symbol": symbol, "missing": &e[8..]}),
            Err(e) => panic!("{name} x {symbol}: {e}"),
        };
        out.push(got);
    }
    std::fs::write(&a[2], serde_json::to_string(&out).unwrap()).expect("write out");
    println!("{} units in {:.1}s", out.len(), started.elapsed().as_secs_f64());
}

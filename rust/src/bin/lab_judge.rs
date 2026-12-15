//! The lab's verdict on each sheet (lab_search::judge) against Python's param_search.judge on the same trades.
//!
//! lab_judge <cases.json> <runs dir>
//! cases.json: research/rust_port/py_lab.py judge's, each case a sheet (registry name and version), a shift added
//! to every return, the prior trials, the p-value family and Python's verdict. Exit 1 on any difference.

use botcore::lab_search::{judge, SheetTrades};
use serde_json::Value;
use std::path::PathBuf;

fn fail(e: &str) -> ! {
    eprintln!("{e}");
    std::process::exit(2);
}

/// The first place where a and b differ (numbers bit for bit), None when they are the same.
fn diff(a: &Value, b: &Value, at: &str) -> Option<String> {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) if x.as_f64().map(f64::to_bits) == y.as_f64().map(f64::to_bits) => None,
        (Value::Array(x), Value::Array(y)) if x.len() == y.len() => {
            x.iter().zip(y).enumerate().find_map(|(i, (p, q))| diff(p, q, &format!("{at}[{i}]")))
        }
        (Value::Object(x), Value::Object(y)) if x.len() == y.len() && x.keys().all(|k| y.contains_key(k)) => {
            x.iter().find_map(|(k, v)| diff(v, &y[k], &format!("{at}.{k}")))
        }
        _ if a == b && !a.is_number() => None,
        _ => Some(format!("{at}: Python {a} | Rust {b}")),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        fail("usage: lab_judge <cases.json> <runs dir>");
    }
    let cases: Value = serde_json::from_str(&std::fs::read_to_string(&args[1]).unwrap_or_else(|e| fail(&e.to_string())))
        .unwrap_or_else(|e| fail(&e.to_string()));
    let runs = PathBuf::from(&args[2]);
    let holdout = cases["holdout_start"].as_i64().unwrap_or_else(|| fail("holdout_start"));
    let (mut same, mut off) = (0, 0);
    for c in cases["cases"].as_array().unwrap() {
        let sheet = &c["sheet"];
        let mut trades = SheetTrades::read(&runs, sheet, c["version"].as_u64().unwrap() as usize)
            .unwrap_or_else(|e| fail(&e));
        let shift = c["shift"].as_f64().unwrap();
        trades.t.ret.iter_mut().for_each(|x| *x += shift);
        trades.t.stress.iter_mut().for_each(|x| *x += shift);
        let family: Vec<f64> = c["family"].as_array().unwrap().iter().map(|x| x.as_f64().unwrap()).collect();
        let rust = judge(&trades, sheet, c["prior"].as_u64().unwrap(), &family, holdout).unwrap_or_else(|e| fail(&e));
        let label = format!("{} shift {} prior {} family {}", sheet["name"], shift, c["prior"], family.len());
        match diff(&c["verdict"], &rust, "verdict") {
            None => {
                same += 1;
                println!("SAME {label}: {} reasons, final {}", rust["reasons"].as_array().unwrap().len(), rust["final"]);
            }
            Some(d) => {
                off += 1;
                println!("DIFFERENCE {label}: {d}");
            }
        }
    }
    println!("{same} identical, {off} different");
    if off > 0 {
        std::process::exit(1);
    }
}

//! The trades of each tuning setting, simulated in Rust, against the file Python's strategy lab saved for it.
//!
//! tune_rows <units.json> <fresh.txt> <runs dir> <backtest-data dir> <backend dir> [NAME,NAME..] [--threads N]
//! units.json: research/rust_port/py_tune.py's, each unit with "settings" {fp12: [[param, value], ..]}.
//! fresh.txt: NAME/fp12_SYMBOL.json lines, the files written by the validator as it is today (older ones differ).
//! Prints one line per difference or refusal and the counts; exit 1 on any difference.

use botcore::costs::CostData;
use botcore::tune::Bars;
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

fn fail(e: &str) -> ! {
    eprintln!("{e}");
    std::process::exit(2);
}

type Job = (String, String, String, Vec<(String, f64)>); // name, symbol, fp12, setting

fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64().map(f64::to_bits) == y.as_f64().map(f64::to_bits),
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q)),
        _ => a == b,
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 6 {
        fail("usage: tune_rows <units.json> <fresh.txt> <runs dir> <backtest-data dir> <backend dir> [NAMES] [--threads N]");
    }
    let units: Value = serde_json::from_str(&std::fs::read_to_string(&args[1]).unwrap_or_else(|e| fail(&e.to_string())))
        .unwrap_or_else(|e| fail(&e.to_string()));
    let fresh: HashSet<String> = std::fs::read_to_string(&args[2]).unwrap_or_else(|e| fail(&e.to_string()))
        .lines().map(|l| l.trim().to_string()).collect();
    let (runs, data_dir, backend) = (PathBuf::from(&args[3]), PathBuf::from(&args[4]), PathBuf::from(&args[5]));
    let only: Option<HashSet<&str>> = args.get(6).filter(|a| !a.starts_with("--")).map(|a| a.split(',').collect());
    let threads: usize = args.iter().position(|a| a == "--threads").map_or(1, |k| args[k + 1].parse().expect("--threads N"));
    let costs = CostData::load(&backend).unwrap_or_else(|e| fail(&e));
    let holdout = chrono::DateTime::parse_from_rfc3339(units["header"]["holdout_start"].as_str().unwrap_or_else(|| fail("holdout_start")))
        .unwrap_or_else(|e| fail(&e.to_string())).timestamp();

    // One job per (name, symbol, setting) with a fresh file, grouped by symbol: the bars are read once a group.
    let mut groups: BTreeMap<String, Vec<Job>> = BTreeMap::new();
    let mut seen = HashSet::new();
    for u in units["units"].as_array().unwrap() {
        let (name, symbol) = (u["name"].as_str().unwrap(), u["symbol"].as_str().unwrap());
        if only.as_ref().is_some_and(|o| !o.contains(name)) {
            continue;
        }
        for (fp, pairs) in u["settings"].as_object().unwrap_or_else(|| fail("units.json without settings")) {
            let file = format!("{name}/{fp}_{symbol}.json");
            if !fresh.contains(&file) || !seen.insert(file) {
                continue;
            }
            let setting = pairs.as_array().unwrap().iter()
                .map(|p| (p[0].as_str().unwrap().to_string(), p[1].as_f64().unwrap())).collect();
            groups.entry(symbol.to_string()).or_default().push((name.into(), symbol.into(), fp.clone(), setting));
        }
    }
    let groups = Mutex::new(groups.into_values().collect::<Vec<_>>());
    let counts = Mutex::new(BTreeMap::<String, [usize; 3]>::new()); // name -> identical, different, refused
    let total_trades = Mutex::new(0usize);
    let t0 = std::time::Instant::now();
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| loop {
                let Some(jobs) = groups.lock().unwrap().pop() else { return };
                let mut bars = Bars::new(data_dir.clone(), holdout);
                for (name, symbol, fp, setting) in jobs {
                    let k = match bars.rows(&name, &symbol, &setting, &costs) {
                        Err(e) => {
                            println!("REFUSED {name} {symbol} {fp}: {e}");
                            2
                        }
                        Ok(rows) => {
                            let path: &Path = &runs.join(&name).join(format!("{fp}_{symbol}.json"));
                            let py: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
                            let py = py.as_array().unwrap();
                            *total_trades.lock().unwrap() += py.len();
                            if py.len() == rows.len() && py.iter().zip(&rows).all(|(a, b)| same(a, b)) {
                                0
                            } else {
                                let at = py.iter().zip(&rows).position(|(a, b)| !same(a, b)).unwrap_or(py.len().min(rows.len()));
                                let rows_off = py.iter().zip(&rows).filter(|(a, b)| !same(a, b)).count();
                                println!("DIFFERENCE {name} {symbol} {fp} {setting:?}: {} trades in Python, {} in Rust, {rows_off} rows differ; first at {at}: {} | {}",
                                         py.len(), rows.len(), py.get(at).map_or("-".into(), |v| v.to_string()),
                                         rows.get(at).map_or("-".into(), |v| v.to_string()));
                                1
                            }
                        }
                    };
                    counts.lock().unwrap().entry(name).or_default()[k] += 1;
                }
            });
        }
    });
    let counts = counts.into_inner().unwrap();
    let mut all = [0usize; 3];
    for (name, c) in &counts {
        println!("{name}: {} identical, {} different, {} refused", c[0], c[1], c[2]);
        (0..3).for_each(|i| all[i] += c[i]);
    }
    println!("all: {} identical, {} different, {} refused, {} Python trades, {:.0}s",
             all[0], all[1], all[2], total_trades.into_inner().unwrap(), t0.elapsed().as_secs_f64());
    if all[1] > 0 {
        std::process::exit(1);
    }
}

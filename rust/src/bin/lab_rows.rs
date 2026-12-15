//! The trades of each lab sheet setting, simulated in Rust (strategies::lab), against the file Python's strategy lab
//! saved for it (param_search.simulate_one): runs/<NAME>/v<n>/<fingerprint[:12]>_<SYMBOL>.json.
//!
//! lab_rows <registry dir> <runs dir> <backtest-data dir> <backend dir> [--threads N]
//! Every setting of every market of each registered sheet's last version whose file is in the runs dir.
//! Prints one line per difference or refusal and the counts; exit 1 on any difference.

use botcore::costs::CostData;
use botcore::strategies::lab::{settings, Lab};
use botcore::tune::{fingerprint, rows, Bars};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Mutex;

fn fail(e: &str) -> ! {
    eprintln!("{e}");
    std::process::exit(2);
}

fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64().map(f64::to_bits) == y.as_f64().map(f64::to_bits),
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q)),
        _ => a == b,
    }
}

fn read(p: &std::path::Path) -> Value {
    serde_json::from_str(&std::fs::read_to_string(p).unwrap_or_else(|e| fail(&format!("{}: {e}", p.display()))))
        .unwrap_or_else(|e| fail(&format!("{}: {e}", p.display())))
}

type Job = (String, Value, Vec<(String, f64)>, PathBuf); // name, sheet, setting, Python's file

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 5 {
        fail("usage: lab_rows <registry dir> <runs dir> <backtest-data dir> <backend dir> [--threads N]");
    }
    let (registry, runs, data_dir) = (PathBuf::from(&args[1]), PathBuf::from(&args[2]), PathBuf::from(&args[3]));
    let threads: usize = args.iter().position(|a| a == "--threads").map_or(1, |k| args[k + 1].parse().expect("--threads N"));
    let costs = CostData::load(&PathBuf::from(&args[4])).unwrap_or_else(|e| fail(&e));
    // param_search.HOLDOUT_START
    let holdout = chrono::NaiveDate::from_ymd_opt(2025, 11, 7).unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();

    // One group of jobs per symbol: its bars are read once.
    let mut groups: BTreeMap<String, Vec<Job>> = BTreeMap::new();
    let mut records: Vec<PathBuf> = std::fs::read_dir(&registry).unwrap_or_else(|e| fail(&e.to_string()))
        .filter_map(|e| e.ok().map(|e| e.path())).filter(|p| p.extension().is_some_and(|x| x == "json")).collect();
    records.sort();
    for path in records {
        let record = read(&path);
        let versions = record["versions"].as_array().unwrap_or_else(|| fail("record without versions"));
        let sheet = versions.last().unwrap()["sheet"].clone();
        let name = sheet["name"].as_str().unwrap().to_string();
        let dir = runs.join(&name).join(format!("v{}", versions.len()));
        for setting in settings(&sheet).unwrap_or_else(|e| fail(&e)) {
            let fp = &fingerprint(&setting)[..12];
            for m in sheet["markets"].as_array().unwrap() {
                let symbol = m.as_str().unwrap();
                let file = dir.join(format!("{fp}_{symbol}.json"));
                if file.exists() {
                    groups.entry(symbol.to_string()).or_default().push((name.clone(), sheet.clone(), setting.clone(), file));
                }
            }
        }
    }
    let groups = Mutex::new(groups.into_iter().collect::<Vec<_>>());
    let counts = Mutex::new(BTreeMap::<String, [usize; 3]>::new()); // name -> identical, different, refused
    let total_trades = Mutex::new(0usize);
    let t0 = std::time::Instant::now();
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| loop {
                let Some((symbol, jobs)) = groups.lock().unwrap().pop() else { return };
                let mut bars = Bars::new(data_dir.clone(), holdout);
                for (name, sheet, setting, file) in jobs {
                    let got = Lab::new(&sheet, &setting).and_then(|lab| bars.run(Box::new(lab), &symbol, &costs));
                    let k = match got {
                        Err(e) => {
                            println!("REFUSED {name} {symbol} {setting:?}: {e}");
                            2
                        }
                        Ok(trades) => {
                            let rust = rows(&symbol, &trades);
                            let py = read(&file);
                            let py = py.as_array().unwrap();
                            *total_trades.lock().unwrap() += py.len();
                            if py.len() == rust.len() && py.iter().zip(&rust).all(|(a, b)| same(a, b)) {
                                0
                            } else {
                                let at = py.iter().zip(&rust).position(|(a, b)| !same(a, b)).unwrap_or(py.len().min(rust.len()));
                                let off = py.iter().zip(&rust).filter(|(a, b)| !same(a, b)).count();
                                println!("DIFFERENCE {name} {symbol} {setting:?}: {} trades in Python, {} in Rust, {off} rows differ; first at {at}: {} | {}",
                                         py.len(), rust.len(), py.get(at).map_or("-".into(), |v| v.to_string()),
                                         rust.get(at).map_or("-".into(), |v| v.to_string()));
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

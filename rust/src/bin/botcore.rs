//! The bot's entry point to the Rust core: one job per call, the result as JSON on stdout, errors on stderr with exit 1.
//!
//! botcore validate <STRATEGY> <SYMBOL> <N_TRIALS> <backtest-data dir> <backend dir>
//!     StrategyValidator.validate(STRATEGY, SYMBOL) as the nightly validation stores it, with the shuffled-prices
//!     control when nothing else rejects the pair (Python skips it, and the optimiser, when its time limit is near:
//!     Rust always has the time). N_TRIALS is the night's N_VALIDATION_TRIALS. stderr ends with the seconds taken
//!     and the peak memory.

use botcore::costs::CostData;
use botcore::data::{self, Frame};
use botcore::sim::Market;
use botcore::strategies;
use chrono::NaiveDate;
use std::path::Path;
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("validate") if args.len() == 7 => validate(&args[2], &args[3], &args[4], Path::new(&args[5]), Path::new(&args[6])),
        _ => fail("usage: botcore validate <STRATEGY> <SYMBOL> <N_TRIALS> <backtest-data dir> <backend dir>"),
    }
}

fn validate(name: &str, symbol: &str, n_trials: &str, data_dir: &Path, backend_dir: &Path) {
    let started = Instant::now();
    let n_trials: u64 = n_trials.parse().unwrap_or_else(|_| fail("N_TRIALS: a whole number"));
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    // validator.FORWARD_START: the forward period stays unseen by the validation.
    let forward_start = NaiveDate::from_ymd_opt(2026, 11, 7).unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
    let m1 = data::load_m1(data_dir, symbol).unwrap_or_else(|e| fail(&e));
    let m15 = Frame::new(data::resample(&m1, botcore::clock::M15).before(forward_start), 300); // _RUNTIME_BAR_COUNTS M15
    let mut strategy = strategies::create(name, symbol).unwrap_or_else(|| fail(&format!("{name} not ported")));
    let frames: Vec<Frame> = strategy.frames().iter().map(|tf| tf.frame(&m1)).collect();
    let other_frames: Vec<(String, Frame)> = strategy.others().map_or(Vec::new(), |(tf, names)| {
        names.iter().map(|o| (o.clone(), tf.frame(&data::load_m1(data_dir, o).unwrap_or_else(|e| fail(&e))))).collect()
    });
    let others: Vec<(&str, &Frame)> = other_frames.iter().map(|(o, f)| (o.as_str(), f)).collect();
    let market = Market { symbol, m15: &m15, frames: frames.iter().collect(), others, m1: &m1, costs: &costs };

    let mut out = botcore::validation::validate(&market, strategy.as_mut(), n_trials);
    if out["tests"]["approved_before_shuffled_prices"].as_bool() == Some(true) {
        let p = botcore::validation::shuffled_m1(&m1, *m15.bars.t.last().unwrap()).and_then(|fine| {
            botcore::validation::shuffled_prices(name, symbol, &fine, forward_start, market.others.clone(), &costs)
        });
        botcore::validation::finish_with_shuffled(&mut out, p.map(|x| x.0));
    }
    // the keys validator.validate adds around the computed ones
    out["strategy_name"] = name.into();
    out["symbol"] = symbol.into();
    out["validated_at"] = now_iso().into();
    out["tests"]["leaderboard_rank"] = serde_json::Value::Null;
    out["error"] = serde_json::Value::Null;
    println!("{out}");
    eprintln!("botcore validate {name} {symbol}: {:.2}s, peak memory {} MB", started.elapsed().as_secs_f64(), peak_mb());
}

/// datetime.now(timezone.utc).isoformat(): microseconds, left out when they are 0 (chrono has no clock feature here).
fn now_iso() -> String {
    let d = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap();
    let t = chrono::DateTime::from_timestamp(d.as_secs() as i64, d.subsec_micros() * 1000).unwrap();
    t.format(if d.subsec_micros() == 0 { "%Y-%m-%dT%H:%M:%S+00:00" } else { "%Y-%m-%dT%H:%M:%S%.6f+00:00" }).to_string()
}

/// VmHWM of /proc/self/status (Linux); 0 elsewhere.
fn peak_mb() -> u64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| s.lines().find(|l| l.starts_with("VmHWM:")).and_then(|l| l.split_whitespace().nth(1)?.parse::<u64>().ok()))
        .map_or(0, |kb| kb / 1024)
}

fn fail(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(1);
}

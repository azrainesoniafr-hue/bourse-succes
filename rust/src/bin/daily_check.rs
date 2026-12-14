//! daily_check <tape.json> <backend dir>
//! Replays a tape research/rust_port/py_daily.py recorded from the Python daily check through
//! rust/src/daily_check.rs; exits 1 at the first read, call, stored document or Telegram summary that differs.

use botcore::costs::CostData;
use botcore::daily_check::{replay, Setup};
use botcore::live::Tape;
use botcore::reports::Registry;
use std::path::Path;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() != 3 {
        eprintln!("usage: daily_check <tape.json> <backend dir>");
        std::process::exit(2);
    }
    let costs = CostData::load(Path::new(&a[2])).expect("cost tables");
    let mut tape = Tape::open(Path::new(&a[1])).unwrap_or_else(|e| panic!("{e}"));
    let h = tape.header.clone();
    let object = |k: &str| h[k].as_object().cloned().unwrap_or_default();
    // only the freeze manifest and the fingerprints matter to forward_report
    let registry = Registry { frozen: object("frozen"), fingerprints: object("fingerprints"), available: Vec::new(), n_validation_trials: 0 };
    let setup = Setup {
        costs: &costs,
        registry: &registry,
        ftmo_initial_capital: h["ftmo_initial_capital"].as_f64().expect("ftmo_initial_capital"),
        telegram_chat_id: h["telegram_chat_id"].clone(),
    };
    let started = std::time::Instant::now();
    match replay(&mut tape, &setup) {
        Ok(n) => println!("identical: {n} checks replayed in {:.1}s ({} tape events)", started.elapsed().as_secs_f64(), tape.read),
        Err(e) => {
            println!("DIFFERENCE ({} tape events read):\n{e}", tape.read);
            std::process::exit(1);
        }
    }
}

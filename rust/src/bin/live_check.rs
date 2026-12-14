//! live_check <tape.json> <backtest-data dir> <backend dir>
//! Replays a tape research/rust_port/py_live.py recorded from the Python live engine through rust/src/live.rs;
//! exits 1 at the first answer, document, order or call that differs.

use botcore::costs::CostData;
use botcore::live::{Engine, Tape};
use std::path::Path;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    // live_check --scan <backtest-data dir> <NAME> <SYM,...> <from YYYY-MM-DD> <to YYYY-MM-DD>: where NAME signals.
    if a.len() == 7 && a[1] == "--scan" {
        let day = |s: &str| chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d").expect("YYYY-MM-DD").and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
        for sym in a[4].split(',') {
            for (now, s) in botcore::live::scan(Path::new(&a[2]), &a[3], sym, day(&a[5]), day(&a[6])).unwrap_or_else(|e| panic!("{e}")) {
                let at = chrono::DateTime::from_timestamp(now, 0).unwrap();
                println!("{sym} {at} {:?} {:.1}", s.side.unwrap(), s.confidence);
            }
        }
        return;
    }
    if a.len() != 4 {
        eprintln!("usage: live_check <tape.json> <backtest-data dir> <backend dir>");
        std::process::exit(2);
    }
    let costs = CostData::load(Path::new(&a[3])).expect("cost tables");
    let tape = Tape::open(Path::new(&a[1])).unwrap_or_else(|e| panic!("{e}"));
    let mut engine = Engine::new(tape, Path::new(&a[2]), &costs).unwrap_or_else(|e| panic!("{e}"));
    let started = std::time::Instant::now();
    let result = engine.run();
    println!("{:?}", engine.counts);
    match result {
        Ok(()) => println!("identical: the whole tape replayed in {:.1}s", started.elapsed().as_secs_f64()),
        Err(e) => {
            println!("DIFFERENCE at {} ({} tape events read):\n{e}", engine.now(), engine.events_read());
            std::process::exit(1);
        }
    }
}

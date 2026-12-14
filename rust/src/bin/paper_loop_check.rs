//! paper_loop_check <tape.json> <backtest-data dir> <backend dir>
//! Replays a tape research/rust_port/py_paperloop.py recorded from the Python paper monitor through
//! rust/src/paper_loop.rs; exits 1 at the first strategy answer, document, message or call that differs.

use botcore::costs::CostData;
use botcore::live::Tape;
use botcore::paper_loop::Engine;
use std::path::Path;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() != 4 {
        eprintln!("usage: paper_loop_check <tape.json> <backtest-data dir> <backend dir>");
        std::process::exit(2);
    }
    let costs = CostData::load(Path::new(&a[3])).expect("cost tables");
    let tape = Tape::open(Path::new(&a[1])).unwrap_or_else(|e| panic!("{e}"));
    let mut engine = Engine::new(tape, Path::new(&a[2]), &costs).unwrap_or_else(|e| panic!("{e}"));
    let started = std::time::Instant::now();
    let result = engine.run();
    println!("{:#?}", engine.counts);
    match result {
        Ok(()) => println!("identical: the whole tape replayed in {:.1}s", started.elapsed().as_secs_f64()),
        Err(e) => {
            println!("DIFFERENCE at {} ({} tape events read):\n{e}", engine.now(), engine.events_read());
            std::process::exit(1);
        }
    }
}

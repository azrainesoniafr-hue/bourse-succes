//! In-sample simulation of the validator for one strategy on some symbols, written as JSON like
//! research/rust_port/py_ref.py writes Python's, for research/rust_port/compare.py.
//!
//! simulate <STRATEGY> <SYM1,SYM2,..> <backtest-data dir> <backend dir> <out dir> [--dump-cols]

use botcore::costs::CostData;
use botcore::data::{self, Frame};
use botcore::sim::{Market, Simulator};
use botcore::strategies::{self, Tf};
use chrono::NaiveDate;
use std::io::Write;
use std::path::Path;
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 6 {
        eprintln!("usage: simulate <STRATEGY> <SYM1,SYM2,..> <backtest-data dir> <backend dir> <out dir> [--dump-cols]");
        std::process::exit(2);
    }
    let (name, data_dir, backend_dir, out_dir) = (&args[1], Path::new(&args[3]), Path::new(&args[4]), Path::new(&args[5]));
    let dump_cols = args.iter().any(|a| a == "--dump-cols");
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    // FORWARD_START: the forward period stays unseen by the validation.
    let forward_start = NaiveDate::from_ymd_opt(2026, 11, 7).unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();

    for symbol in args[2].split(',') {
        let t0 = Instant::now();
        let m1 = data::load_m1(data_dir, symbol).unwrap_or_else(|e| fail(&e));
        let mut m15 = Frame::new(data::resample(&m1, botcore::clock::M15));
        let n = m15.bars.t.partition_point(|&t| t < forward_start);
        m15.bars = m15.bars.before(forward_start);
        m15.rsi.truncate(n);
        m15.atr.truncate(n);
        let mut strategy = strategies::create(name, symbol).unwrap_or_else(|| fail(&format!("{name} not ported")));
        let frames: Vec<data::Bars> = strategy.frames().iter().map(|tf| match tf {
            Tf::H4 => data::resample(&m1, tf.seconds()),
        }).collect();
        let load_s = t0.elapsed().as_secs_f64();

        let t1 = Instant::now();
        let market = Market { symbol, m15: &m15, frames: frames.iter().collect(), m1: &m1, costs: &costs };
        let trades = Simulator::new(&market, strategy.as_mut()).run(0);
        let simulate_s = t1.elapsed().as_secs_f64();

        let out = serde_json::json!({"bars": m15.bars.len(), "load_s": load_s, "simulate_s": simulate_s, "trades": trades});
        std::fs::write(out_dir.join(format!("{name}_{symbol}.json")), out.to_string()).unwrap_or_else(|e| fail(&e.to_string()));
        if dump_cols {
            let mut f = std::fs::File::create(out_dir.join(format!("{name}_{symbol}_cols.bin"))).unwrap();
            let h4 = &frames[0];
            for col in [&m15.bars.open, &m15.bars.high, &m15.bars.low, &m15.bars.close, &m15.rsi, &m15.atr, &h4.close] {
                f.write_all(&(col.len() as u64).to_le_bytes()).unwrap();
                for v in col.iter() {
                    f.write_all(&v.to_le_bytes()).unwrap();
                }
            }
            for col in [&m15.bars.t, &h4.t] {
                f.write_all(&(col.len() as u64).to_le_bytes()).unwrap();
                for v in col.iter() {
                    f.write_all(&v.to_le_bytes()).unwrap();
                }
            }
        }
        println!("{symbol}: bars={} trades={} load={load_s:.2}s simulate={simulate_s:.2}s", m15.bars.len(), trades.len());
    }
}

fn fail(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(1);
}

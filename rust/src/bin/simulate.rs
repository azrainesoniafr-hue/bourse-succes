//! In-sample simulation of the validator for one strategy on some symbols, written as JSON like
//! research/rust_port/py_ref.py writes Python's, for research/rust_port/compare.py.
//!
//! simulate <STRATEGY> <SYM1,SYM2,..> <backtest-data dir> <backend dir> <out dir> [--dump-cols] [--days N]
//! --days N: the last N days of the in-sample history only, with every answer of the strategy (the quick check).
//! --from YYYY-MM-DD --to YYYY-MM-DD: that period instead (bars from midnight of --from to before midnight of --to).
//! --validate N_TRIALS: the whole validation up to the trade controls (botcore::validation::validate) instead,
//! written as STRATEGY_SYMBOL_validation.json; N_TRIALS is the night's N_VALIDATION_TRIALS.
//! --shuffled: with --validate, run the shuffled-prices control on every pair, not only those nothing else rejects,
//! and write SYMBOL_shuffled.bin (time and OHLC of the shuffled M1, f64 rows) and STRATEGY_SYMBOL_shuffled.json.

use botcore::costs::CostData;
use botcore::data::{self, Frame};
use botcore::sim::{Market, Simulator};
use botcore::strategies;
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
    let days: i64 = args.iter().position(|a| a == "--days").map_or(0, |k| args[k + 1].parse().expect("--days N"));
    let date_arg = |flag: &str| {
        args.iter().position(|a| a == flag).map(|k| {
            let d = chrono::NaiveDate::parse_from_str(&args[k + 1], "%Y-%m-%d").expect("date YYYY-MM-DD");
            d.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp()
        })
    };
    let (from, to) = (date_arg("--from"), date_arg("--to"));
    let record = days > 0 || from.is_some();
    let validate: Option<u64> = args.iter().position(|a| a == "--validate").map(|k| args[k + 1].parse().expect("--validate N_TRIALS"));
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    // FORWARD_START: the forward period stays unseen by the validation.
    let forward_start = NaiveDate::from_ymd_opt(2026, 11, 7).unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();

    // Other symbols' frames (baskets, SMT pairs), loaded once for the whole run.
    let mut other_frames: std::collections::HashMap<(String, i64), Frame> = std::collections::HashMap::new();

    for symbol in args[2].split(',') {
        let t0 = Instant::now();
        let m1 = data::load_m1(data_dir, symbol).unwrap_or_else(|e| fail(&e));
        let m15 = Frame::new(data::resample(&m1, botcore::clock::M15).before(forward_start), 300); // _RUNTIME_BAR_COUNTS M15
        let mut strategy = strategies::create(name, symbol).unwrap_or_else(|| fail(&format!("{name} not ported")));
        let frames: Vec<Frame> =
            strategy.frames().iter().map(|tf| Frame::new(data::resample(&m1, tf.seconds()), tf.runtime_bar_count())).collect();
        let others = strategy.others();
        if let Some((tf, names)) = &others {
            for other in names {
                let key = (other.clone(), tf.seconds());
                if !other_frames.contains_key(&key) {
                    let bars = data::load_m1(data_dir, other).unwrap_or_else(|e| fail(&e));
                    other_frames.insert(key, Frame::new(data::resample(&bars, tf.seconds()), tf.runtime_bar_count()));
                }
            }
        }
        let others: Vec<(&str, &Frame)> = others.as_ref().map_or(Vec::new(), |(tf, names)| {
            names.iter().map(|o| (o.as_str(), &other_frames[&(o.clone(), tf.seconds())])).collect()
        });
        let load_s = t0.elapsed().as_secs_f64();

        let t1 = Instant::now();
        let market = Market { symbol, m15: &m15, frames: frames.iter().collect(), others, m1: &m1, costs: &costs };
        if let Some(n_trials) = validate {
            let mut out = botcore::validation::validate(&market, strategy.as_mut(), n_trials);
            if args.iter().any(|a| a == "--shuffled") || out["tests"]["approved_before_shuffled_prices"].as_bool() == Some(true) {
                let check = args.iter().any(|a| a == "--shuffled");
                let fine = botcore::validation::shuffled_m1(&m1, *m15.bars.t.last().unwrap());
                let p = fine.as_ref().and_then(|fine| {
                    botcore::validation::shuffled_prices(name, symbol, fine, forward_start, market.others.clone(), &costs)
                });
                if check {
                    if let Some(fine) = &fine {
                        let rows = (0..fine.len()).flat_map(|i| [fine.t[i] as f64, fine.open[i], fine.high[i], fine.low[i], fine.close[i]]);
                        let bytes: Vec<u8> = rows.flat_map(f64::to_le_bytes).collect();
                        std::fs::write(out_dir.join(format!("{symbol}_shuffled.bin")), bytes).unwrap_or_else(|e| fail(&e.to_string()));
                    }
                    let trades = p.as_ref().map(|(_, tr)| tr.iter().map(|t| (t.entry_time.clone(), t.pnl)).collect::<Vec<_>>());
                    let json = serde_json::json!({"p": p.as_ref().map(|x| x.0), "trades": trades});
                    std::fs::write(out_dir.join(format!("{name}_{symbol}_shuffled.json")), json.to_string())
                        .unwrap_or_else(|e| fail(&e.to_string()));
                }
                println!("{symbol}: shuffled prices p={:?} trades={:?}", p.as_ref().map(|x| x.0), p.as_ref().map(|x| x.1.len()));
                botcore::validation::finish_with_shuffled(&mut out, p.map(|x| x.0));
            }
            out["load_s"] = serde_json::json!(load_s);
            out["validate_s"] = serde_json::json!(t1.elapsed().as_secs_f64());
            std::fs::write(out_dir.join(format!("{name}_{symbol}_validation.json")), out.to_string())
                .unwrap_or_else(|e| fail(&e.to_string()));
            println!("{symbol}: trades={} windows={} load={load_s:.2}s validate={:.2}s", out["tests"]["in_sample_trades"],
                     out["walk_forward_windows"], t1.elapsed().as_secs_f64());
            continue;
        }
        // py_ref.py's cutoff: midnight after the last bar, minus N days.
        let (start_idx, end_idx) = if let (Some(f), Some(t)) = (from, to) {
            (m15.bars.t.partition_point(|&x| x < f), m15.bars.t.partition_point(|&x| x < t))
        } else if days > 0 {
            let last = *m15.bars.t.last().unwrap();
            let cutoff = last - last.rem_euclid(86_400) + 86_400 - days * 86_400;
            (m15.bars.t.partition_point(|&t| t < cutoff), m15.bars.len())
        } else {
            (0, m15.bars.len())
        };
        let mut sim = Simulator::new(&market, strategy.as_mut());
        sim.record = record;
        let trades = sim.run_range(start_idx, end_idx);
        let simulate_s = t1.elapsed().as_secs_f64();

        let mut out = serde_json::json!({"bars": m15.bars.len(), "start_idx": start_idx, "end_idx": end_idx, "load_s": load_s,
                                         "simulate_s": simulate_s, "trades": trades});
        if record {
            out["signals"] = serde_json::json!(sim.answers);
        }
        std::fs::write(out_dir.join(format!("{name}_{symbol}.json")), out.to_string()).unwrap_or_else(|e| fail(&e.to_string()));
        if dump_cols {
            let mut f = std::fs::File::create(out_dir.join(format!("{name}_{symbol}_cols.bin"))).unwrap();
            let h4 = &frames[0].bars;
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
        println!("{symbol}: bars={} start={start_idx} trades={} load={load_s:.2}s simulate={simulate_s:.2}s", m15.bars.len(), trades.len());
    }
}

fn fail(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(1);
}

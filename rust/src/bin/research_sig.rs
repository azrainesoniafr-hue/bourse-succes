//! research_sig <RULE> <SYMBOL> <backtest-data dir> <out.json> --from YYYY-MM-DD --to YYYY-MM-DD --every K
//! The research rule's raw signal arrays (entries, stops, targets, time exits, exit flags) on the windows the bot's
//! adapter hands it at every K-th M15 close of the period: research/rust_port/research_sig.py writes Python's.
//! Checks what the validator never reads (exit flags, entries that never fall on the last bars).

use botcore::data::{self, Bars};
use botcore::strategies::research;
use serde_json::{json, Value};
use std::path::Path;

fn num(x: f64) -> Value {
    if x.is_nan() { Value::Null } else { json!(x) }
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let opt = |flag: &str| a.iter().position(|x| x == flag).map(|k| a[k + 1].clone()).expect(flag);
    let day = |s: String| chrono::NaiveDate::parse_from_str(&s, "%Y-%m-%d").unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
    let (name, symbol, out) = (&a[1], &a[2], Path::new(&a[4]));
    let (from, to, every): (i64, i64, usize) = (day(opt("--from")), day(opt("--to")), opt("--every").parse().unwrap());
    let m1: Bars = data::load_m1(Path::new(&a[3]), symbol).expect("M1 bars");
    let m15 = data::resample(&m1, 900);
    let mut calls = vec![];
    let (j0, j1) = (m15.t.partition_point(|&x| x < from), m15.t.partition_point(|&x| x < to));
    let mut pos = 0;
    for j in (j0..j1).step_by(every) {
        let closed_at = m15.t[j] + 900;
        while pos < m1.len() && m1.t[pos] + 60 <= closed_at {
            pos += 1;
        }
        let rows1 = pos.saturating_sub(1999)..pos; // live's 2 000 M1 bars, the forming one excluded
        let rows15 = (j + 1).saturating_sub(24_000)..j + 1;
        let Some((sig, m, n)) = research::run_rule(name, symbol, &m15, rows15, Some((&m1, rows1))) else {
            panic!("{name} is not a research rule")
        };
        let entries: Vec<Value> = (0..m.n)
            .filter(|&k| sig.entry[k] != 0)
            .map(|k| json!([m.t[k], sig.entry[k], num(sig.entry_px[k]), num(sig.sl[k]), num(sig.tp[k]), sig.exit_at[k]]))
            .collect();
        let flags = |f: &[bool]| (0..m.n).filter(|&k| f[k]).map(|k| m.t[k]).collect::<Vec<i64>>();
        calls.push(json!({"t": m15.t[j], "n": n, "mn": m.n, "max_per_day": sig.max_per_day, "entries": entries,
                          "exit_long": flags(&sig.exit_long), "exit_short": flags(&sig.exit_short)}));
    }
    std::fs::write(out, serde_json::to_string(&calls).unwrap()).unwrap();
    println!("{name} {symbol}: {} calls", calls.len());
}

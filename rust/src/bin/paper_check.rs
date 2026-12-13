//! paper_check <cases.json> <backtest-data dir> <backend dir> <out.json>
//! The Rust answers (rust/src/paper.rs and the strategies' paper exits) to the cases research/rust_port/py_paper.py
//! wrote with Python's; that script compares the two files.

use botcore::clock;
use botcore::costs::CostData;
use botcore::data::{self, Bars};
use botcore::paper;
use botcore::reports;
use botcore::strategies::{ichimoku_xau_h1, research};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::ops::Range;
use std::path::Path;

fn f(c: &Value, k: &str) -> f64 {
    c[k].as_f64().unwrap_or_else(|| panic!("{k}: {} is not a number", c[k]))
}

fn i(c: &Value, k: &str) -> i64 {
    c[k].as_i64().unwrap_or_else(|| panic!("{k}: {} is not an integer", c[k]))
}

fn s<'a>(c: &'a Value, k: &str) -> &'a str {
    c[k].as_str().unwrap_or_else(|| panic!("{k}: {} is not a string", c[k]))
}

fn list(c: &Value, k: &str) -> Vec<f64> {
    c[k].as_array().expect("list").iter().map(|x| x.as_f64().expect("number")).collect()
}

/// The rows of `from <= t < to`.
fn rows(b: &Bars, from: i64, to: i64) -> Range<usize> {
    b.t.partition_point(|&t| t < from)..b.t.partition_point(|&t| t < to)
}

fn slice(b: &Bars, r: Range<usize>) -> Bars {
    Bars {
        t: b.t[r.clone()].to_vec(),
        open: b.open[r.clone()].to_vec(),
        high: b.high[r.clone()].to_vec(),
        low: b.low[r.clone()].to_vec(),
        close: b.close[r.clone()].to_vec(),
        volume: b.volume[r].to_vec(),
    }
}

fn reason(r: Option<impl Into<String>>) -> Value {
    r.map_or(Value::Null, |x| json!(x.into()))
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let cases: Value = serde_json::from_str(&std::fs::read_to_string(&a[1]).expect("cases.json")).expect("JSON");
    let data_dir = Path::new(&a[2]);
    let costs = CostData::load(Path::new(&a[3])).expect("cost tables");
    let mut m1s: HashMap<String, Bars> = HashMap::new();
    let mut m15s: HashMap<String, Bars> = HashMap::new();
    let mut out = Map::new();
    for (section, list_) in cases.as_object().expect("sections") {
        let started = std::time::Instant::now();
        let mut answers = vec![];
        for c in list_.as_array().expect("cases") {
            let mut bars = |c: &Value| -> (Bars, Range<usize>) {
                let sym = s(c, "symbol");
                let m1 = m1s.entry(sym.to_string()).or_insert_with(|| data::load_m1(data_dir, sym).expect("M1 bars"));
                let r = rows(m1, i(c, "from"), i(c, "to"));
                (slice(m1, r.clone()), 0..r.len())
            };
            let answer = match section.as_str() {
                "pnl" => {
                    let (sym, act, rate) = (s(c, "symbol"), s(c, "action"), f(c, "usdjpy"));
                    let (entry, exit, vol) = (f(c, "entry"), f(c, "exit"), f(c, "volume"));
                    let (ps, pv) = paper::spec(sym);
                    json!([paper::calc_pips(entry, exit, act, sym), paper::calc_profit(entry, exit, act, vol, sym, rate),
                           paper::pip_value_per_lot(sym, exit, rate), [ps, pv]])
                }
                "open" => {
                    let (doc, bal) = paper::open_position(&c["account"], s(c, "account_id"), i(c, "ticket"), &c["signal"], i(c, "now"));
                    json!([doc, bal])
                }
                "close" => {
                    let remaining = c["remaining"].as_array().expect("remaining");
                    let (doc, bal, eq) = paper::close_position(&costs, &c["pos"], &c["account"], remaining, f(c, "exit"),
                                                               s(c, "reason"), i(c, "closed_at"), f(c, "usdjpy"));
                    json!([doc, bal, eq])
                }
                "unrealized" => json!(paper::unrealized_pnl(&costs, &c["pos"], f(c, "price"), i(c, "now"), f(c, "usdjpy"))),
                "stats" => paper::account_stats(&c["account"], c["open"].as_array().unwrap(), c["trades"].as_array().unwrap()),
                "replay" => {
                    let (b, r) = bars(c);
                    match paper::replay_exit(&c["pos"], &b, r, f(c, "spread")) {
                        None => Value::Null,
                        Some((why, price, t)) => json!([why, price, t]),
                    }
                }
                "excursions" => {
                    let (b, _) = bars(c);
                    let (mae, mfe) = paper::excursions(s(c, "action"), f(c, "entry"), f(c, "stop"), f(c, "exit"), &b.high, &b.low);
                    json!([mae, mfe])
                }
                "followed" => {
                    let (b, _) = bars(c);
                    let ups = paper::followed_updates(c["docs"].as_array().unwrap(), &b, c["before"].as_i64());
                    Value::Array(ups.into_iter().map(|(id, fields)| json!([id, fields])).collect())
                }
                "excursion_rows" => {
                    let (b, _) = bars(c);
                    Value::Array(paper::excursion_rows(c["trades"].as_array().unwrap(), &b))
                }
                "volume" => {
                    let h4 = (!c["h4"].is_null()).then(|| (list(&c["h4"], "h"), list(&c["h4"], "l"), list(&c["h4"], "c")));
                    json!(paper::calc_volume(&c["account"], s(c, "symbol"), f(c, "entry"), f(c, "actual"), f(c, "stop"),
                                             h4.as_ref().map(|(h, l, cl)| (&h[..], &l[..], &cl[..])), f(c, "usdjpy")))
                }
                "ichimoku" => json!(ichimoku_xau_h1::exit_due(&list(c, "h"), &list(c, "l"), s(c, "action").to_uppercase() == "BUY")),
                "rsi" => json!(paper::triple_rsi_exit_due(&list(c, "close"))),
                "closed" => {
                    let (sym, now) = (s(c, "symbol"), i(c, "now"));
                    let server = clock::server_time_us(now);
                    json!([server, paper::market_closed(sym, now), reason(clock::pre_close_reason(sym, server.div_euclid(1_000_000)))])
                }
                "from_server" => json!(paper::iso_us(clock::utc_from_server(i(c, "t")) * 1_000_000)),
                "news" => reason(paper::ftmo_entry_block(s(c, "symbol"), c["events"].as_array().unwrap(), i(c, "now"))),
                "validate" => json!(paper::validate_signal(s(c, "action"), f(c, "confidence"), f(c, "entry"), c["sl"].as_f64(), c["tp"].as_f64())),
                "fill" => reason(paper::fill_refusal(s(c, "action"), f(c, "entry"), f(c, "sl"), f(c, "tp"))),
                "cost" => reason(paper::cost_refusal(&costs, s(c, "symbol"), f(c, "entry"), f(c, "sl"), f(c, "bid"), f(c, "ask"), i(c, "now"))),
                "sentiment" => json!(paper::sentiment_volume(f(c, "volume"), f(c, "mult"))),
                "rr" => json!(paper::rr_ratio(f(c, "entry"), f(c, "sl"), f(c, "tp"))),
                "rule" => {
                    let held: Vec<&str> = c["held"].as_array().unwrap().iter().map(|h| h.as_str().unwrap()).collect();
                    reason(reports::position_rule(s(c, "symbol"), &held))
                }
                "sltp" => {
                    let (pos, bid, ask) = (&c["pos"], f(c, "bid"), f(c, "ask"));
                    json!([reason(paper::check_sl_tp(pos, bid, ask)), paper::time_exit_due(pos, i(c, "now")),
                           paper::breakeven_due(pos, bid, ask)])
                }
                "gap_start" => paper::gap_replay_start(&c["pos"]).map_or(Value::Null, |t| json!(t)),
                "follow" => {
                    json!([paper::follow_next_bar(i(c, "now")),
                           paper::follow_levels_ok(c["buy"].as_bool().unwrap(), f(c, "entry"), f(c, "stop"), f(c, "target"))])
                }
                "fresh" => json!(paper::bars_fresh(i(c, "last"), i(c, "now"))),
                "research" => {
                    let sym = s(c, "symbol");
                    let m1 = m1s.entry(sym.to_string()).or_insert_with(|| data::load_m1(data_dir, sym).expect("M1 bars"));
                    let m15 = m15s.entry(sym.to_string()).or_insert_with(|| data::resample(m1, 900));
                    let t = i(c, "T");
                    // what paper hands exit_due: the long M15 history (24 010 bars here) and the last 1 999 closed M1 bars
                    let e15 = m15.t.partition_point(|&x| x + 900 <= t);
                    let e1 = m1.t.partition_point(|&x| x + 60 <= t);
                    let entry_bar = c["entry_bar"].as_str().map(|e| paper::parse_iso(e).expect("entry_bar").0.div_euclid(1_000_000));
                    json!(research::exit_due(s(c, "name"), sym, s(c, "action") == "BUY", entry_bar, m15,
                                             e15.saturating_sub(24_010)..e15, Some((m1, e1.saturating_sub(1999)..e1))))
                }
                other => panic!("unknown section {other}"),
            };
            answers.push(answer);
        }
        println!("{section}: {} cases in {:.2} s", answers.len(), started.elapsed().as_secs_f64());
        out.insert(section.clone(), Value::Array(answers));
    }
    std::fs::write(&a[4], serde_json::to_string(&out).unwrap()).expect("write answers");
}

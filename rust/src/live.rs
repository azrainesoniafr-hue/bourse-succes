//! The live engine's decisions: backend/trading/live_trading_engine.py (`_trading_loop`, `_check_signals`,
//! `_process_signal`, `_monitor_positions`, `_flatten_before_close`, `_log_signal`) with what it calls:
//! trading/risk_manager.py, trading/trade_executor.py, trading/signal_validator.py, mt5/order_executor.py,
//! mt5/position_manager.py, config/ftmo_rules.py, mitnick-economic_calendar.py, correlation_manager.py and the
//! strategies on live's own windows (`_get_market_data`, `_build_strategy_runtime_kwargs`, missing_runtime_inputs).
//!
//! It runs against a tape research/rust_port/py_live.py records from the Python engine: every answer of the
//! engine's edges (MT5 bridge, Mongo, calendar download, sentiment, Telegram), in the order the engine asked. The
//! replay asks the same questions in the same order, takes the recorded answers, and must produce the same strategy
//! answers, signal and trade documents, orders, closed positions and messages. Bars are rebuilt here from FTMO's
//! M1 files and checked against the tape's digest of Python's.
//!
//! Not replayed: the asyncio loop, logging, files (risk_state.json), the Telegram trade card (off in this setup:
//! a sent one would show on the tape), the strategies' reasons and metadata (not on the tape).

use crate::clock;
use crate::costs::{CostData, MAX_COST_SHARE_OF_STOP};
use crate::data::{self, Bars, Frame};
use crate::paper::{self, MAX_SPREAD_SHARE_OF_STOP};
use crate::pyfloat::{self, repr};
use crate::reports;
use crate::sizing;
use crate::strategies::{self, Live, News, Side, Signal, Strategy, Tf, View, Window};
use chrono::{DateTime, Datelike, NaiveDate, Timelike, Weekday};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::rc::Rc;

use std::io::Write;

type R<T> = Result<T, String>;

// ── the tape ────────────────────────────────────────────────────────────────────────────────────────────────────

/// JSON equality with numbers compared as floats: Python writes 20 where Rust holds 20.0.
pub fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64().is_some() && x.as_f64() == y.as_f64(),
        (Value::Array(x), Value::Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q)),
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| same(v, w)))
        }
        _ => a == b,
    }
}

/// py_live's `num`: NaN and infinities as strings.
pub(crate) fn num(x: f64) -> Value {
    if x.is_nan() {
        json!("nan")
    } else if x.is_infinite() {
        json!(if x > 0.0 { "inf" } else { "-inf" })
    } else {
        json!(x)
    }
}

pub(crate) fn opt(x: Option<f64>) -> Value {
    x.map_or(Value::Null, num)
}

/// The bot's side of a tape in pipe mode: the engine's questions go out one JSON line each, the answers come back.
pub struct Pipe {
    pub input: Box<dyn std::io::BufRead>,
    pub output: Box<dyn std::io::Write>,
}

pub struct Tape {
    /// Pipe mode (production): no file, the bot answers every question as it comes (`Tape::pipe`).
    pipe: Option<Pipe>,
    dir: PathBuf,
    parts: Vec<String>,
    next_part: usize,
    events: std::vec::IntoIter<Value>,
    /// An event read ahead by `peek`, not yet taken.
    ahead: Option<Value>,
    /// Events read so far.
    pub read: u64,
    pub header: Value,
}

impl Tape {
    pub fn open(path: &Path) -> R<Tape> {
        let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let head: Value = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
        let parts = head["parts"].as_array().ok_or("tape.json: no parts")?.iter().map(|p| p.as_str().unwrap().to_string()).collect();
        Ok(Tape {
            pipe: None,
            dir: path.parent().unwrap().to_path_buf(),
            parts,
            next_part: 0,
            events: Vec::new().into_iter(),
            ahead: None,
            read: 0,
            header: head["header"].clone(),
        })
    }

    /// Pipe mode: the engine runs on the bot's real edges. `call` asks {"k": "call", "fn", "args"} and takes the
    /// answer's "res"; `expect` sends {"k": "emit", "event"} and waits for nothing; the events a replay reads (a
    /// case, a sleep) are asked with {"k": "next"}, {"k": "end"} closing the run; `call_set` asks in its own order.
    pub fn pipe(header: Value, pipe: Pipe) -> Tape {
        Tape { pipe: Some(pipe), dir: PathBuf::new(), parts: Vec::new(), next_part: 0, events: Vec::new().into_iter(),
               ahead: None, read: 0, header }
    }

    pub fn is_pipe(&self) -> bool {
        self.pipe.is_some()
    }

    fn send(&mut self, msg: &Value) -> R<()> {
        let p = self.pipe.as_mut().expect("pipe mode");
        writeln!(p.output, "{msg}").and_then(|_| p.output.flush()).map_err(|e| format!("the bot's pipe: {e}"))
    }

    fn ask(&mut self, msg: Value) -> R<Value> {
        self.send(&msg)?;
        let p = self.pipe.as_mut().expect("pipe mode");
        let mut line = String::new();
        if p.input.read_line(&mut line).map_err(|e| format!("the bot's pipe: {e}"))? == 0 {
            return Err("the bot closed the pipe".into());
        }
        self.read += 1;
        serde_json::from_str(&line).map_err(|e| format!("the bot's answer {line:.200}: {e}"))
    }

    fn next(&mut self) -> R<Option<Value>> {
        if let Some(e) = self.ahead.take() {
            return Ok(Some(e));
        }
        if self.is_pipe() {
            let e = self.ask(json!({"k": "next"}))?;
            return Ok(if e["k"] == "end" { None } else { Some(e) });
        }
        loop {
            if let Some(e) = self.events.next() {
                self.read += 1;
                return Ok(Some(e));
            }
            let Some(name) = self.parts.get(self.next_part) else { return Ok(None) };
            let path = self.dir.join(name);
            let text = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
            let v: Vec<Value> = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
            self.events = v.into_iter();
            self.next_part += 1;
        }
    }

    pub fn take(&mut self) -> R<Value> {
        self.next()?.ok_or_else(|| "the tape ends here, Rust goes on".to_string())
    }

    /// One edge call: the tape must hold this call next; its answer.
    pub fn call(&mut self, f: &str, args: Value) -> R<Value> {
        if self.is_pipe() {
            let mut a = self.ask(json!({"k": "call", "fn": f, "args": args}))?;
            return Ok(a["res"].take());
        }
        let e = self.take()?;
        if e["k"] != "call" || e["fn"] != f || !same(&e["args"], &args) {
            return Err(format!("Rust calls {f}{args}, the tape has {e}"));
        }
        Ok(e["res"].clone())
    }

    /// One output of the engine: the tape must hold the same next.
    pub fn expect(&mut self, want: Value) -> R<()> {
        if self.is_pipe() {
            return self.send(&json!({"k": "emit", "event": want}));
        }
        let e = self.take()?;
        if !same(&e, &want) {
            return Err(format!("Rust gives {want}\n   the tape has {e}"));
        }
        Ok(())
    }

    /// Edge calls Python made in an order Rust cannot know (a set's, which follows the string hash seed): the
    /// tape's next `calls.len()` events, each marked "unordered", matched to the calls by their arguments.
    pub fn call_set(&mut self, f: &str, calls: &[Value]) -> R<Vec<Value>> {
        if self.is_pipe() {
            return calls.iter().map(|a| self.call(f, a.clone())).collect();
        }
        let mut events = (0..calls.len()).map(|_| self.take()).collect::<R<Vec<Value>>>()?;
        calls
            .iter()
            .map(|args| {
                let i = events
                    .iter()
                    .position(|e| e["k"] == "call" && e["fn"] == f && e["unordered"] == true && same(&e["args"], args))
                    .ok_or_else(|| format!("Rust calls {f}{args}, not among the tape's next {} calls", calls.len()))?;
                Ok(events.swap_remove(i)["res"].clone())
            })
            .collect()
    }

    /// The next event, None at the tape's end.
    pub fn next_event(&mut self) -> R<Option<Value>> {
        self.next()
    }

    /// The next event without taking it.
    pub fn peek(&mut self) -> R<Option<&Value>> {
        if self.ahead.is_none() {
            self.ahead = self.next()?;
        }
        Ok(self.ahead.as_ref())
    }

    pub fn at_end(&mut self) -> R<bool> {
        if self.is_pipe() {
            return Ok(true);   // the bot ended the run
        }
        Ok(self.next()?.is_none())
    }
}

// ── times ───────────────────────────────────────────────────────────────────────────────────────────────────────

fn naive_utc(t: i64) -> chrono::NaiveDateTime {
    DateTime::from_timestamp(t, 0).expect("time in range").naive_utc()
}

fn iso(t: i64) -> String {
    paper::iso_us(t * 1_000_000)
}

/// `server_time(now)` in server seconds.
fn server(now: i64) -> i64 {
    clock::server_time_us(now * 1_000_000).div_euclid(1_000_000)
}

/// `cest_day`: the Prague date. shortcut: the EU summer-time rule in force since 1996 (last Sundays of March and
/// October at 01:00 UTC); the data starts in 2020.
fn cest_day(now: i64) -> String {
    let year = naive_utc(now).year();
    let last_sunday = |month: u32| {
        let next = if month == 12 { NaiveDate::from_ymd_opt(year + 1, 1, 1) } else { NaiveDate::from_ymd_opt(year, month + 1, 1) };
        let last = next.unwrap().pred_opt().unwrap();
        let back = last.weekday().num_days_from_sunday() as i64;
        (last - chrono::Duration::days(back)).and_hms_opt(1, 0, 0).unwrap().and_utc().timestamp()
    };
    let summer = (last_sunday(3)..last_sunday(10)).contains(&now);
    naive_utc(now + if summer { 7200 } else { 3600 }).format("%Y-%m-%d").to_string()
}

// ── bars ────────────────────────────────────────────────────────────────────────────────────────────────────────

/// MT5's timeframe constant, bar length and live's bar count (`_RUNTIME_BAR_COUNTS`).
fn mt5_tf(tf: Option<Tf>) -> (i64, i64, usize) {
    match tf {
        None => (15, 900, 300), // M15, the strategies' own
        Some(Tf::M5) => (5, 300, 300),
        Some(Tf::H1) => (16385, 3600, 260),
        Some(Tf::H4) => (16388, 14400, 500),
        Some(Tf::D1) => (16408, 86400, 310),
        Some(Tf::M1) => panic!("no live strategy reads M1"),
    }
}

fn tf_name(tf: Tf) -> &'static str {
    match tf {
        Tf::M1 => "M1",
        Tf::M5 => "M5",
        Tf::H1 => "H1",
        Tf::H4 => "H4",
        Tf::D1 => "D1",
    }
}

/// A symbol's M1 bars, and per bar length its buckets with the M1 row each starts at.
pub(crate) struct Series {
    m1: Bars,
    buckets: HashMap<i64, (Vec<i64>, Vec<usize>)>,
}

impl Series {
    pub(crate) fn new(m1: Bars) -> Series {
        Series { m1, buckets: HashMap::new() }
    }

    /// `copy_rates_from_pos(symbol, tf, start, n)` as py_live serves it: n buckets of the M1 bars opened before `now`
    /// (server clock), ending `start` buckets back from the forming one (0), built from the rows so far.
    pub(crate) fn rates(&mut self, secs: i64, start: usize, n: usize, now: i64) -> Bars {
        let m1 = &self.m1;
        let (starts_t, starts) = self.buckets.entry(secs).or_insert_with(|| {
            let mut t = Vec::new();
            let mut s = Vec::new();
            for (i, &x) in m1.t.iter().enumerate() {
                let b = x - x.rem_euclid(secs);
                if t.last() != Some(&b) {
                    t.push(b);
                    s.push(i);
                }
            }
            (t, s)
        });
        let k = m1.t.partition_point(|&x| x < now);
        let mut out = Bars::default();
        if k == 0 {
            return out;
        }
        let last = starts_t.partition_point(|&b| b <= m1.t[k - 1]) - 1;
        if start > last || n == 0 {
            return out;
        }
        let newest = last - start;
        for b in (newest + 1).saturating_sub(n)..=newest {
            let (lo, hi) = (starts[b], if b == last { k } else { starts[b + 1] });
            out.t.push(starts_t[b]);
            out.open.push(m1.open[lo]);
            out.high.push(m1.high[lo..hi].iter().copied().fold(f64::NEG_INFINITY, f64::max));
            out.low.push(m1.low[lo..hi].iter().copied().fold(f64::INFINITY, f64::min));
            out.close.push(m1.close[hi - 1]);
            out.volume.push(m1.volume[lo..hi].iter().sum::<f64>().trunc());
        }
        out
    }
}

/// py_live's `fnv`: FNV-1a 64 over time, open, high, low, close, tick_volume of each bar, little-endian.
/// Pipe mode: the bridge's bars as the bot sends them, {"bars": [[time, open, high, low, close, tick_volume], ...]};
/// None for a tape's {"n", "fnv"} digest.
pub(crate) fn bars_of(res: &Value) -> Option<R<Bars>> {
    let rows = res.get("bars")?.as_array()?;
    let read = || -> R<Bars> {
        let mut b = Bars::default();
        for r in rows {
            let r = r.as_array().filter(|r| r.len() == 6).ok_or("a bar: [time, open, high, low, close, volume]")?;
            let x = |i: usize| r[i].as_f64().ok_or_else(|| format!("a bar value: {}", r[i]));
            b.t.push(r[0].as_i64().ok_or("a bar time")?);
            b.open.push(x(1)?);
            b.high.push(x(2)?);
            b.low.push(x(3)?);
            b.close.push(x(4)?);
            b.volume.push(x(5)?);
        }
        Ok(b)
    };
    Some(read())
}

pub(crate) fn fnv(b: &Bars) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    let mut eat = |bytes: [u8; 8]| {
        for x in bytes {
            h = (h ^ x as u64).wrapping_mul(0x100000001b3);
        }
    };
    for i in 0..b.len() {
        eat(b.t[i].to_le_bytes());
        for v in [b.open[i], b.high[i], b.low[i], b.close[i]] {
            eat(v.to_le_bytes());
        }
        eat((b.volume[i] as i64).to_le_bytes());
    }
    format!("{h:016x}")
}

pub(crate) fn slice(b: &Bars, n: usize) -> Bars {
    Bars {
        t: b.t[..n].to_vec(),
        open: b.open[..n].to_vec(),
        high: b.high[..n].to_vec(),
        low: b.low[..n].to_vec(),
        close: b.close[..n].to_vec(),
        volume: b.volume[..n].to_vec(),
    }
}

/// `_get_market_data`: the bars with the forming one, and the closed ones with live's columns (`_closed_bars_only`).
struct Market {
    all: Bars,
    closed: Option<Frame>,
}

/// A closed frame as the strategy gets it: the whole of live's window.
fn whole(m: &Rc<Market>) -> Window<'_> {
    full(m.closed.as_ref().unwrap())
}

fn full(f: &Frame) -> Window<'_> {
    Window { frame: f, start: 0, end: f.bars.len() }
}

// ── the calendar ────────────────────────────────────────────────────────────────────────────────────────────────

struct Event {
    title: String,
    currency: String,
    at_us: i64,
    impact: String,
}

const FOREX_CURRENCIES: [&str; 8] = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"];

/// EconomicCalendar: its cache, refreshed every 30 minutes, five minutes' wait after a failed download.
#[derive(Default)]
struct Calendar {
    events: Vec<Event>,
    /// `_events_by_currency`, in first-seen order.
    by_currency: Vec<(String, Vec<usize>)>,
    last_update: Option<i64>,
    retry_after: Option<i64>,
}

fn capitalize(s: &str) -> String {
    let mut c = s.chars();
    c.next().map_or(String::new(), |f| f.to_uppercase().chain(c.flat_map(char::to_lowercase)).collect())
}

/// `_parse_event` of one downloaded item at `now` (UTC seconds).
fn parse_event(item: &Value, now: i64) -> Option<Event> {
    let text = |k: &str, d: &str| item.get(k).and_then(Value::as_str).unwrap_or(d).trim().to_string();
    let title = text("title", "");
    let mut country = text("country", "").to_uppercase();
    if country == "ALL" {
        country = "All".into();
    }
    let date = text("date", "");
    let impact = text("impact", "Low");
    if title.is_empty() || date.is_empty() {
        return None;
    }
    let (at_us, _) = paper::parse_iso(&date)?;
    let hours = (at_us - now * 1_000_000) as f64 / 1e6 / 3600.0;
    if !(-1.0..=168.0).contains(&hours) {
        return None;
    }
    if !FOREX_CURRENCIES.contains(&country.as_str()) && country != "All" {
        return None;
    }
    let mut impact = capitalize(&impact);
    if !["High", "Medium", "Low"].contains(&impact.as_str()) {
        impact = "Low".into();
    }
    Some(Event { title, currency: country, at_us, impact })
}

// ── FTMO rules ──────────────────────────────────────────────────────────────────────────────────────────────────

struct Rules {
    phase: String,
    style: String,
    initial_capital: f64,
    daily_loss_pct: f64,
    max_loss_pct: f64,
    trailing_max_loss: bool,
    profit_target_pct: Option<f64>,
    min_trading_days: i64,
    daily_kill_fraction: f64,
    total_kill_fraction: f64,
    stop_at_target: bool,
}

/// What `check_drawdown_limits` returns: allowed, reason, and the room the sizing reads.
struct Status {
    allowed: bool,
    reason: String,
    room_to_limit: f64,
}

impl Rules {
    fn from_header(h: &Value) -> Rules {
        let f = |k: &str| h[k].as_f64().unwrap_or_else(|| panic!("rules.{k}"));
        Rules {
            phase: h["phase"].as_str().unwrap().into(),
            style: h["style"].as_str().unwrap().into(),
            initial_capital: f("initial_capital"),
            daily_loss_pct: f("daily_loss_pct"),
            max_loss_pct: f("max_loss_pct"),
            trailing_max_loss: h["trailing_max_loss"].as_bool().unwrap(),
            profit_target_pct: h["profit_target_pct"].as_f64(),
            min_trading_days: h["min_trading_days"].as_i64().unwrap(),
            daily_kill_fraction: f("daily_kill_fraction"),
            total_kill_fraction: f("total_kill_fraction"),
            stop_at_target: h["stop_at_target"].as_bool().unwrap(),
        }
    }

    fn daily_limit(&self) -> f64 {
        self.initial_capital * self.daily_loss_pct / 100.0
    }

    fn total_limit(&self) -> f64 {
        self.initial_capital * self.max_loss_pct / 100.0
    }

    fn must_flatten_before_close(&self) -> bool {
        self.phase == "funded" && self.style == "standard"
    }

    /// `FtmoRules.evaluate`.
    fn evaluate(&self, balance: f64, equity: f64, day_start: f64, high: Option<f64>, trading_days: usize) -> Status {
        let mut total_reference = self.initial_capital;
        if self.trailing_max_loss {
            if let Some(h) = high {
                total_reference = pyfloat::max(total_reference, h);
            }
        }
        let (daily_limit, total_limit) = (self.daily_limit(), self.total_limit());
        let daily_floor = day_start - daily_limit;
        let total_floor = total_reference - total_limit;
        let daily_loss = pyfloat::max(0.0, day_start - equity);
        let total_loss = pyfloat::max(0.0, total_reference - equity);
        let profit = balance - self.initial_capital;
        let target = self.profit_target_pct.map(|p| self.initial_capital * p / 100.0);
        let reason = if daily_loss >= daily_limit * self.daily_kill_fraction {
            Some(format!(
                "Kill switch: daily loss {daily_loss:.2} reached {:.0}% of the {daily_limit:.2} limit (day start {day_start:.2}, equity {equity:.2})",
                self.daily_kill_fraction * 100.0
            ))
        } else if total_loss >= total_limit * self.total_kill_fraction {
            Some(format!(
                "Kill switch: total loss {total_loss:.2} reached {:.0}% of the {total_limit:.2} limit (reference {total_reference:.2}, equity {equity:.2})",
                self.total_kill_fraction * 100.0
            ))
        } else {
            match target {
                Some(t) if self.stop_at_target && profit >= t && trading_days as i64 >= self.min_trading_days => Some(format!(
                    "Objective reached: profit {profit:.2} >= target {t:.2} on {trading_days} trading days"
                )),
                _ => None,
            }
        };
        Status {
            allowed: reason.is_none(),
            reason: reason.unwrap_or_else(|| "FTMO limits OK".into()),
            room_to_limit: pyfloat::round(pyfloat::min(equity - daily_floor, equity - total_floor), 2),
        }
    }
}

// ── positions, specs ────────────────────────────────────────────────────────────────────────────────────────────

/// `get_open_positions`' dict, the fields the engine reads.
struct Position {
    ticket: i64,
    symbol: String,
    kind: i64,
    volume: f64,
    price_open: f64,
    price_current: f64,
    sl: f64,
    tp: f64,
    comment: String,
}

fn positions_of(res: &Value) -> R<Option<Vec<Position>>> {
    if res.is_null() {
        return Ok(None);
    }
    let list = res.as_array().ok_or_else(|| format!("positions_get answered {res}"))?;
    let f = |p: &Value, k: &str| p[k].as_f64().unwrap_or_else(|| panic!("position {k}: {p}"));
    Ok(Some(
        list.iter()
            .map(|p| Position {
                ticket: p["ticket"].as_i64().unwrap(),
                symbol: p["symbol"].as_str().unwrap().into(),
                kind: p["type"].as_i64().unwrap(),
                volume: f(p, "volume"),
                price_open: f(p, "price_open"),
                price_current: f(p, "price_current"),
                sl: f(p, "sl"),
                tp: f(p, "tp"),
                comment: p["comment"].as_str().unwrap_or("").into(),
            })
            .collect(),
    ))
}

/// `_get_symbol_info`'s dict.
#[derive(Clone, Copy)]
struct Spec {
    tick_value: f64,
    tick_size: f64,
    volume_min: f64,
    volume_max: f64,
    volume_step: f64,
}

/// FALLBACK_SYMBOL_SPECS and `_get_fallback_specs`: (tick value, tick size, pip size).
fn fallback_specs(symbol: &str) -> (f64, f64, f64) {
    let sym = symbol.to_uppercase().replace(".CASH", "").replace(".SPOT", "");
    match sym.as_str() {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" | "USDCAD" => return (1.0, 0.00001, 0.0001),
        "USDCHF" => return (1.218, 0.00001, 0.0001),
        "USDJPY" | "GBPJPY" | "EURJPY" | "AUDJPY" => return (0.655, 0.001, 0.01),
        "XAUUSD" => return (1.0, 0.01, 0.10),
        "XAGUSD" => return (5.0, 0.001, 0.01),
        "US30" | "US100" => return (0.01, 0.01, 1.0),
        "BTCUSD" => return (1.0, 0.01, 1.0),
        _ => {} // "USOIL.cash" and "UKOIL.cash" keys are never matched once ".CASH" is dropped
    }
    if sym.contains("JPY") {
        (0.655, 0.001, 0.01)
    } else if sym.contains("OIL") {
        (1.0, 0.01, 0.10)
    } else if sym.contains("XAU") {
        (1.0, 0.01, 0.10)
    } else if sym.contains("XAG") {
        (5.0, 0.001, 0.01)
    } else if sym.contains("US30") || sym.contains("US100") || sym.contains("US500") {
        (0.01, 0.01, 1.0)
    } else {
        (1.0, 0.00001, 0.0001)
    }
}

/// `_get_safety_lot_cap` (SAFETY_LOT_CAP), on fallback specs only.
fn safety_lot_cap(symbol: &str) -> f64 {
    let s = symbol.to_uppercase();
    if s.contains("XAU") {
        0.50
    } else if s.contains("XAG") {
        0.20
    } else if s.contains("OIL") {
        0.20
    } else if s.contains("US30") || s.contains("US100") || s.contains("US500") {
        10.0
    } else if s.contains("BTC") || s.contains("ETH") || s.contains("LTC") {
        0.10
    } else {
        2.0
    }
}

const SAFETY_LOT_CAP_GLOBAL: f64 = 10.0;
const RISK_NORMAL_PCT: f64 = 1.0;
const RISK_DRAWDOWN_PCT: f64 = 0.5;
const MAX_RISK_PCT: f64 = 1.0;
const MAX_TRADES_PER_HOUR: usize = 3;
const MAX_TRADES_PER_DAY: usize = 8;
const MAX_SIMULTANEOUS: i64 = 3;
const CAPITAL_MISMATCH_FRACTION: f64 = 0.5;
const SIGNAL_COOLDOWN: i64 = 300;
const DUPLICATE_WINDOW: i64 = 900;

// ── strategies ──────────────────────────────────────────────────────────────────────────────────────────────────

struct Slot {
    name: String,
    strategy: Box<dyn Strategy>,
    /// `getattr(strategy, 'min_confidence', 0)`, read for the refusal text.
    min_confidence: f64,
}

fn min_confidence(name: &str) -> f64 {
    match name {
        "SMC_ICT_LIQUIDITY" | "SMC_ICT" | "TRADING_SASHA" => 40.0,
        "SMC_ICT_BOOST" => 35.0,
        "SMC_ICT_BEST" => 50.0,
        "VolumeProfile_FTMO" => 65.0,
        _ => 0.0,
    }
}

fn side_name(s: Side) -> &'static str {
    match s {
        Side::Buy => "BUY",
        Side::Sell => "SELL",
    }
}

/// What the replay counts, for the summary.
#[derive(Default, Debug)]
pub struct Counts {
    pub cycles: u64,
    pub answers: u64,
    pub buy_sell: u64,
    pub missing: u64,
    pub refused: u64,
    pub executed: u64,
    pub closed: u64,
    pub telegram: u64,
    pub refusals: std::collections::BTreeMap<String, u64>,
}

// ── the engine ──────────────────────────────────────────────────────────────────────────────────────────────────

/// An order's result, `execute_order` then `execute_signal`'s additions.
struct OrderResult {
    success: bool,
    error: Option<String>,
    ticket: Option<i64>,
    volume: Option<f64>,
    price: Option<f64>,
    fill_price: Option<f64>,
    slippage: Option<f64>,
}

pub struct Engine<'c> {
    tape: Tape,
    costs: &'c CostData,
    data_dir: PathBuf,
    series: HashMap<String, Series>,
    now: i64,
    end: i64,
    check_interval: i64,
    dry_run: bool,
    rules: Rules,
    symbols: Vec<String>,
    pub counts: Counts,
    // LiveTradingEngine
    armed: bool,
    last_analyzed: HashMap<(String, String), i64>,
    last_signal_time: HashMap<String, i64>,
    processed: HashSet<String>,
    halt_reason: Option<String>,
    tracked: Vec<(i64, Value)>,
    momentum_month: HashMap<String, String>,
    shared: std::cell::RefCell<HashMap<&'static str, strategies::Daily>>,
    // SignalValidator
    executed_signals: Vec<(String, i64)>,
    // RiskManager
    state_login: Option<i64>,
    day_start_balance: Option<f64>,
    day_start_date: Option<String>,
    last_balance: Option<f64>,
    high_balance: Option<f64>,
    trading_days: Vec<String>,
    trade_times: Vec<i64>,
    spec_cache: HashMap<String, (Spec, i64)>,
    calendar: Calendar,
}

impl<'c> Engine<'c> {
    pub fn new(tape: Tape, data_dir: &Path, costs: &'c CostData) -> R<Engine<'c>> {
        let h = tape.header.clone();
        let t = |k: &str| paper::parse_iso(h[k].as_str().unwrap()).map(|x| x.0.div_euclid(1_000_000)).ok_or(format!("header {k}"));
        assert!(h["max_positions"].as_i64().unwrap() >= MAX_SIMULTANEOUS, "reports::position_rule holds max_total 3");
        // risk_manager's risk_state.json when the bot has one (pipe mode); the tapes start without
        let rs = &h["risk_state"];
        let strings = |k: &str| rs[k].as_array().into_iter().flatten().filter_map(|x| x.as_str().map(str::to_string)).collect::<Vec<_>>();
        Ok(Engine {
            costs,
            data_dir: data_dir.to_path_buf(),
            series: HashMap::new(),
            now: t("start")?,
            end: t("end")?,
            check_interval: h["check_interval"].as_i64().unwrap(),
            dry_run: h["dry_run"].as_bool().unwrap(),
            rules: Rules::from_header(&h["rules"]),
            symbols: h["symbols"].as_array().unwrap().iter().map(|s| s.as_str().unwrap().to_string()).collect(),
            counts: Counts::default(),
            armed: false,
            last_analyzed: HashMap::new(),
            last_signal_time: HashMap::new(),
            processed: HashSet::new(),
            halt_reason: None,
            tracked: Vec::new(),
            momentum_month: HashMap::new(),
            shared: Default::default(),
            executed_signals: Vec::new(),
            state_login: rs["login"].as_i64(),
            day_start_balance: rs["day_start_balance"].as_f64(),
            day_start_date: rs["day_start_date"].as_str().map(str::to_string),
            last_balance: rs["last_balance"].as_f64(),
            high_balance: rs["high_balance"].as_f64(),
            trading_days: strings("trading_days"),
            trade_times: strings("trades").iter().filter_map(|t| paper::parse_iso(t)).map(|x| x.0.div_euclid(1_000_000)).collect(),
            spec_cache: HashMap::new(),
            calendar: Calendar::default(),
            tape,
        })
    }

    pub fn now(&self) -> String {
        iso(self.now)
    }

    pub fn events_read(&self) -> u64 {
        self.tape.read
    }

    /// `start` then `_trading_loop` until the clock passes the end, then the tape must be done.
    pub fn run(&mut self) -> R<()> {
        let names: Vec<String> = self.tape.header["strategies"].as_array().unwrap().iter().map(|s| s.as_str().unwrap().to_string()).collect();
        let mut active: Vec<(String, Vec<Slot>)> = Vec::new();
        for symbol in self.symbols.clone() {
            let slots = names
                .iter()
                .map(|n| {
                    let strategy = strategies::create(n, &symbol).ok_or(format!("{n}: no Rust strategy"))?;
                    Ok(Slot { name: n.clone(), strategy, min_confidence: min_confidence(n) })
                })
                .collect::<R<Vec<Slot>>>()?;
            active.push((symbol, slots));
        }
        if !self.set_arming()? {
            return Err("arming refused at start: Python raises".into());
        }
        self.update_events(true)?;
        loop {
            self.counts.cycles += 1;
            self.set_arming()?;
            let status = self.check_drawdown_limits()?;
            if !status.allowed && Some(&status.reason) != self.halt_reason.as_ref() {
                self.telegram(format!("🛑 FTMO: new trades stopped\n{}", status.reason))?;
            }
            self.halt_reason = (!status.allowed).then_some(status.reason);
            self.flatten_before_close()?;
            self.update_events(false)?;
            self.check_signals(&mut active)?;
            self.monitor_positions()?;
            self.tape.expect(json!({"k": "sleep", "s": self.check_interval}))?;
            if self.tape.is_pipe() {
                // pipe mode: the bot's clock after its own sleep, or the end of the run
                match self.tape.next_event()? {
                    Some(e) if e["k"] == "clock" => self.now = e["now"].as_i64().ok_or("clock without now")?,
                    Some(e) => return Err(format!("a clock expected, the bot sends {e}")),
                    None => return Ok(()),
                }
                continue;
            }
            self.now += self.check_interval;
            if self.now > self.end {
                break;
            }
        }
        if !self.tape.at_end()? {
            return Err("the tape goes on after the end".into());
        }
        Ok(())
    }

    fn telegram(&mut self, text: String) -> R<()> {
        self.counts.telegram += 1;
        self.tape.expect(json!({"k": "telegram", "text": text}))
    }

    /// `_set_order_arming(True)`.
    fn set_arming(&mut self) -> R<bool> {
        let res = self.tape.call("set_arming", json!([true]))?;
        let ok = res["success"].as_bool().unwrap_or(false);
        self.armed = ok;
        Ok(ok)
    }

    // ── bars ────────────────────────────────────────────────────────────────────────────────────────────────────

    /// `_get_cached_market_data`: one fetch per symbol and timeframe a cycle.
    fn market(&mut self, cache: &mut HashMap<(String, i64), Option<Rc<Market>>>, symbol: &str, tf: Option<Tf>) -> R<Option<Rc<Market>>> {
        let (code, secs, n) = mt5_tf(tf);
        if let Some(m) = cache.get(&(symbol.to_string(), code)) {
            return Ok(m.clone());
        }
        let res = self.tape.call("copy_rates_from_pos", json!([symbol, code, 0, n]))?;
        let bars = match bars_of(&res) {
            Some(b) => b?,                          // pipe mode: the bridge's own bars
            None if res.is_null() => Bars::default(), // pipe mode: the bridge gave nothing
            None => {
                if !self.series.contains_key(symbol) {
                    let m1 = data::load_m1(&self.data_dir, symbol)?;
                    self.series.insert(symbol.to_string(), Series::new(m1));
                }
                let bars = self.series.get_mut(symbol).unwrap().rates(secs, 0, n, server(self.now));
                if res["n"].as_u64() != Some(bars.len() as u64) || res["fnv"].as_str() != Some(fnv(&bars).as_str()) {
                    return Err(format!("{symbol} tf {code} at {}: Rust has {} bars {}, Python {res}", self.now(), bars.len(), fnv(&bars)));
                }
                bars
            }
        };
        let m = (!bars.is_empty()).then(|| {
            let closed = (bars.len() >= 2).then(|| Frame::backtest(slice(&bars, bars.len() - 1)));
            Rc::new(Market { all: bars, closed })
        });
        cache.insert((symbol.to_string(), code), m.clone());
        Ok(m)
    }

    // ── _check_signals ──────────────────────────────────────────────────────────────────────────────────────────

    fn check_signals(&mut self, active: &mut [(String, Vec<Slot>)]) -> R<()> {
        let mut cache = HashMap::new();
        for (symbol, slots) in active.iter_mut() {
            if !self.cooldown_ok(symbol) {
                continue;
            }
            for slot in slots.iter_mut() {
                let Some(md) = self.market(&mut cache, symbol, None)? else { continue };
                if md.all.len() < 2 {
                    continue;
                }
                let candle = md.all.t[md.all.len() - 2];
                let key = (symbol.clone(), slot.name.clone());
                if self.last_analyzed.get(&key) == Some(&candle) {
                    continue;
                }
                self.last_analyzed.insert(key.clone(), candle);
                let month = if slot.name == "MOMENTUM_CROSS_ASSET" { self.momentum_month(symbol)? } else { None };

                // _build_strategy_runtime_kwargs
                let tfs = slot.strategy.frames();
                let mut frames: Vec<Option<Rc<Market>>> = Vec::new();
                for &tf in tfs {
                    frames.push(self.market(&mut cache, symbol, Some(tf))?);
                }
                let mut others: Vec<(String, Option<Rc<Market>>)> = Vec::new();
                let others_tf = slot.strategy.others();
                if let Some((tf, names)) = &others_tf {
                    for other in names {
                        let m = self.market(&mut cache, other, Some(*tf))?;
                        others.push((other.clone(), m));
                    }
                }
                let news = if slot.name == "MACRO_NEWS_SNIPER" { self.upcoming_news() } else { Vec::new() };

                // missing_runtime_inputs
                let lacks = |m: &Option<Rc<Market>>, tf: Tf| {
                    m.as_ref().and_then(|m| m.closed.as_ref()).is_none_or(|f| f.bars.len() < mt5_tf(Some(tf)).2 - 1)
                };
                let mut missing: Vec<String> = tfs.iter().zip(&frames).filter(|(tf, m)| lacks(m, **tf)).map(|(tf, _)| tf_name(*tf).to_string()).collect();
                if let Some((tf, _)) = &others_tf {
                    missing.extend(others.iter().filter(|(_, m)| lacks(m, *tf)).map(|(s, _)| format!("{s} {}", tf_name(*tf))));
                }
                if !missing.is_empty() {
                    self.counts.missing += 1;
                    self.tape.expect(json!({"k": "missing", "symbol": symbol, "strategy": slot.name, "missing": missing}))?;
                    self.last_analyzed.remove(&key);
                    continue;
                }

                let m15 = md.closed.as_ref().expect("two bars or more");
                let live = Live { now: self.now, news: &news, last_rebalance: month.as_deref(), shared: &self.shared };
                let view = View {
                    m15,
                    j: m15.bars.len() - 1,
                    frames: frames.iter().map(|m| whole(m.as_ref().unwrap())).collect(),
                    symbol,
                    today: naive_utc(self.now).date(),
                    others: others.iter().map(|(s, m)| (s.as_str(), whole(m.as_ref().unwrap()))).collect(),
                    live: Some(&live),
                };
                let mut signal = slot.strategy.analyze(&view);
                let exits: Vec<&str> = if signal.side.is_some() {
                    let (be, ex) = slot.strategy.signal_exits();
                    [("breakeven_r", be.is_some()), ("exit_server_time", ex.is_some())].iter().filter(|e| e.1).map(|e| e.0).collect()
                } else {
                    Vec::new()
                };
                self.counts.answers += 1;
                self.tape.expect(json!({
                    "k": "answer", "symbol": symbol, "strategy": slot.name, "bar": candle,
                    "signal": signal.side.map_or("HOLD", side_name), "confidence": num(signal.confidence),
                    "entry": opt(signal.entry), "sl": opt(signal.stop_loss), "tp": opt(signal.take_profit), "exits": exits,
                }))?;

                if signal.side.is_some() {
                    self.counts.buy_sell += 1;
                    let h4 = tfs.iter().position(|&tf| tf == Tf::H4).map(|k| frames[k].as_ref().unwrap().closed.as_ref().unwrap());
                    let executed = self.process_signal(symbol, slot, &signal, &exits, candle, h4)?;
                    if executed && slot.name == "MOMENTUM_CROSS_ASSET" {
                        let d = naive_utc(self.now);
                        self.momentum_month.insert(symbol.clone(), format!("{}-{:02}", d.year(), d.month()));
                    }
                } else {
                    if signal.entry.is_none() {
                        signal.entry = md.all.close.last().copied(); // the forming bar's close
                    }
                    self.log_signal(symbol, slot, &signal, false, None)?;
                }
            }
        }
        Ok(())
    }

    /// `_check_cooldown`.
    fn cooldown_ok(&self, symbol: &str) -> bool {
        self.last_signal_time.get(symbol).is_none_or(|&t| self.now - t >= SIGNAL_COOLDOWN)
    }

    /// `_get_last_momentum_rebalance_month`.
    fn momentum_month(&mut self, symbol: &str) -> R<Option<String>> {
        if let Some(m) = self.momentum_month.get(symbol) {
            return Ok(Some(m.clone()));
        }
        let doc = self.tape.call("trades.find_one", json!([{"strategy": "MOMENTUM_CROSS_ASSET", "symbol": symbol}]))?;
        let Some(stamp) = doc.get("timestamp").and_then(Value::as_str).filter(|s| !s.is_empty()) else { return Ok(None) };
        let (us, aware) = paper::parse_iso(&stamp.replace('Z', "+00:00")).ok_or(format!("timestamp {stamp}"))?;
        // the stored stamp's own clock: its month as written (the engine writes UTC)
        let offset_us = if aware { iso_offset_us(stamp) } else { 0 };
        let d = naive_utc((us + offset_us).div_euclid(1_000_000));
        let m = format!("{}-{:02}", d.year(), d.month());
        self.momentum_month.insert(symbol.to_string(), m.clone());
        Ok(Some(m))
    }

    /// `get_upcoming_events(hours=48, min_impact="High")` normalised for the strategies.
    fn upcoming_news(&self) -> Vec<News> {
        let now = self.now * 1_000_000;
        let mut events: Vec<&Event> =
            self.calendar.events.iter().filter(|e| now <= e.at_us && e.at_us <= now + 48 * 3_600_000_000 && e.impact == "High").collect();
        events.sort_by_key(|e| e.at_us);
        events.iter().map(|e| News { title: e.title.clone(), country: e.currency.to_uppercase(), at_us: e.at_us }).collect()
    }

    // ── _process_signal ─────────────────────────────────────────────────────────────────────────────────────────

    fn refuse(&mut self, symbol: &str, slot: &Slot, signal: &Signal, reason: String) -> R<bool> {
        let head: String = reason.split([':', '(']).next().unwrap_or("").chars().take(40).collect();
        *self.counts.refusals.entry(head).or_default() += 1;
        self.counts.refused += 1;
        self.log_signal(symbol, slot, signal, false, Some(reason))?;
        Ok(false)
    }

    fn process_signal(&mut self, symbol: &str, slot: &Slot, signal: &Signal, exits: &[&str], candle: i64, h4: Option<&Frame>) -> R<bool> {
        let side = signal.side.unwrap();
        let value = side_name(side);
        let signal_id = format!("{symbol}_{}_{value}_{candle}", slot.name);
        if self.processed.contains(&signal_id) {
            return Ok(false);
        }
        let unmanaged: Vec<&str> = ["exit_server_time", "breakeven_r"].into_iter().filter(|k| exits.contains(k)).collect();
        if !unmanaged.is_empty() {
            let reason = format!("Live cannot apply {} (paper and validation do): signal refused", unmanaged.join(" and "));
            return self.refuse(symbol, slot, signal, reason);
        }
        if paper::market_closed(symbol, self.now * 1_000_000) {
            return self.refuse(symbol, slot, signal, format!("Rejected: market closed for {symbol}"));
        }
        match self.positions()? {
            None => {
                let reason = "Open positions unavailable (MT5 returned no position data): blocked by precaution".to_string();
                return self.refuse(symbol, slot, signal, reason);
            }
            Some(ps) => {
                if let Some(p) = ps.iter().find(|p| p.symbol == symbol) {
                    let reason = format!("Position already open on {symbol} (ticket: {})", p.ticket);
                    return self.refuse(symbol, slot, signal, reason);
                }
            }
        }
        if let Some(reason) = self.news_block(symbol) {
            return self.refuse(symbol, slot, signal, reason);
        }
        let approved = self.tape.call("is_strategy_approved", json!([slot.name, symbol]))?;
        if let Some(err) = approved.get("error") {
            let reason = format!("Validation gate check failed for {} on {symbol}: {}", slot.name, err.as_str().unwrap());
            return self.refuse(symbol, slot, signal, reason);
        }
        // `approved_risk_pct` since 2026-12-17: the risk % the pair was approved at, null when not approved; the
        // tapes recorded before answer a bool (an approval then was at live's 1 %)
        let approved_pct = match &approved {
            Value::Null => None,
            Value::Bool(b) => b.then_some(RISK_NORMAL_PCT),
            v => Some(v.as_f64().ok_or(format!("is_strategy_approved answered {v}"))?),
        };
        if approved_pct.is_none() && !(self.dry_run && self.armed) {
            return self.refuse(symbol, slot, signal, format!("Strategy {} not validated for {symbol}", slot.name));
        }
        let risk_scale = approved_pct.map_or(1.0, |pct| pct / RISK_NORMAL_PCT);
        let entry = signal.entry.expect("a BUY or SELL quotes its entry");
        if !paper::validate_signal(value, signal.confidence, entry, signal.stop_loss, signal.take_profit) {
            let mut reason = "Validation failed".to_string();
            if signal.stop_loss.is_none() {
                reason += " (missing SL)";
            }
            if signal.take_profit.is_none() {
                reason += " (missing TP)";
            }
            if signal.confidence < slot.min_confidence {
                reason += &format!(" (low confidence: {:.1}%)", signal.confidence);
            }
            return self.refuse(symbol, slot, signal, reason);
        }
        // SignalValidator.validate
        let key = format!("{symbol}_{value}_{}", slot.name);
        if let Some(&(_, at)) = self.executed_signals.iter().find(|(k, _)| *k == key) {
            let elapsed = self.now - at;
            if elapsed < DUPLICATE_WINDOW {
                let reason = format!("Already executed {elapsed}s ago (cooldown: {DUPLICATE_WINDOW}s)");
                return self.refuse(symbol, slot, signal, reason);
            }
        }
        let cutoff = self.now - DUPLICATE_WINDOW * 2;
        self.executed_signals.retain(|(_, at)| *at >= cutoff);

        if let Some(reason) = self.check_new_position(symbol)? {
            return self.refuse(symbol, slot, signal, reason);
        }
        let sentiment = self.tape.call("sentiment", json!([symbol, value, slot.name]))?;
        if let Some(err) = sentiment.get("error") {
            let reason = format!("Sentiment filter error ({}): blocked by precaution", err.as_str().unwrap());
            return self.refuse(symbol, slot, signal, reason);
        }
        if sentiment["decision"] == "BLOCK" {
            let reason = format!(
                "Sentiment filter BLOCK: score={:+.2} ({})",
                sentiment["score"].as_f64().unwrap(),
                sentiment["reason"].as_str().unwrap()
            );
            return self.refuse(symbol, slot, signal, reason);
        }
        let multiplier = sentiment["volume_multiplier"].as_f64().ok_or("volume_multiplier")?;

        let result = self.execute_signal(symbol, &slot.name, signal, h4, multiplier, risk_scale)?;
        if !result.success {
            return self.refuse(symbol, slot, signal, result.error.unwrap_or_default());
        }
        self.counts.executed += 1;
        self.last_signal_time.insert(symbol.to_string(), self.now);
        self.processed.insert(signal_id);
        self.record_trade();
        match self.executed_signals.iter_mut().find(|(k, _)| *k == key) {
            Some(e) => e.1 = self.now,
            None => self.executed_signals.push((key, self.now)),
        }
        self.log_signal(symbol, slot, signal, true, None)?;
        if let Some(ticket) = result.ticket.filter(|&t| t != 0) {
            let tracked = json!({
                "ticket": ticket, "symbol": symbol, "action": value, "entry_price": opt(signal.entry),
                "fill_price": opt(result.fill_price.or(result.price)), "slippage": opt(result.slippage),
                "stop_loss": opt(signal.stop_loss), "take_profit": opt(signal.take_profit),
                "volume": opt(result.volume), "strategy": slot.name, "confidence": num(signal.confidence),
                "open_time": iso(self.now),
            });
            match self.tracked.iter_mut().find(|t| t.0 == ticket) {
                Some(t) => t.1 = tracked,
                None => self.tracked.push((ticket, tracked)),
            }
        }
        Ok(true)
    }

    /// `_log_signal`: the document saved, without the strategy's own texts (not on the tape).
    fn log_signal(&mut self, symbol: &str, slot: &Slot, signal: &Signal, executed: bool, reason: Option<String>) -> R<()> {
        let value = signal.side.map_or("HOLD", side_name);
        let mut doc = json!({
            "timestamp": iso(self.now), "symbol": symbol, "signal": value, "strategy_name": slot.name,
            "timeframe": "M15", "confidence": num(signal.confidence), "current_price": opt(signal.entry),
            "entry_price": opt(signal.entry), "stop_loss": opt(signal.stop_loss), "stop_loss_price": opt(signal.stop_loss),
            "take_profit": opt(signal.take_profit), "take_profit_price": opt(signal.take_profit),
            "signal_executed": executed, "has_position": false, "position_count": 0,
        });
        if value != "HOLD" {
            let text = if executed {
                match signal.entry {
                    Some(e) => format!("Trade executed successfully - {value} at {e:.5}"),
                    None => format!("Trade executed successfully - {value}"),
                }
            } else {
                reason.unwrap_or_default()
            };
            doc["reason"] = json!(text);
        }
        self.tape.expect(json!({"k": "signal", "doc": doc}))
    }

    // ── positions ───────────────────────────────────────────────────────────────────────────────────────────────

    /// `get_open_positions(strict=True)`: None where it raises PositionsUnavailableError.
    fn positions(&mut self) -> R<Option<Vec<Position>>> {
        let res = self.tape.call("positions_get", json!([null]))?;
        positions_of(&res)
    }

    /// `_monitor_positions`: positions met for the first time are tracked; tracked ones gone are logged closed.
    fn monitor_positions(&mut self) -> R<()> {
        let Some(ps) = self.positions()? else { return Ok(()) };
        for p in &ps {
            if p.ticket != 0 && !self.tracked.iter().any(|t| t.0 == p.ticket) {
                let doc = json!({
                    "ticket": p.ticket, "symbol": p.symbol, "action": if p.kind == 0 { "BUY" } else { "SELL" },
                    "entry_price": num(p.price_open), "stop_loss": num(p.sl), "take_profit": num(p.tp),
                    "volume": num(p.volume), "strategy": p.comment, "confidence": 0, "open_time": iso(self.now),
                });
                self.tracked.push((p.ticket, doc));
            }
        }
        let current: HashSet<i64> = ps.iter().map(|p| p.ticket).filter(|&t| t != 0).collect();
        // Python walks a set of tickets: compared as a set, not in its hash order.
        let mut mine: Vec<(i64, Value)> = Vec::new();
        self.tracked.retain(|t| {
            let gone = !current.contains(&t.0);
            if gone {
                mine.push(t.clone());
            }
            !gone
        });
        if self.tape.is_pipe() {
            mine.sort_by_key(|m| m.0);
            for (ticket, doc) in &mine {
                self.tape.expect(json!({"k": "closed", "ticket": ticket, "tracked": doc}))?;
            }
            self.counts.closed += mine.len() as u64;
            return Ok(());
        }
        let mut theirs = Vec::new();
        for _ in 0..mine.len() {
            let e = self.tape.take()?;
            if e["k"] != "closed" {
                return Err(format!("Rust logs {} closed positions, the tape has {e}", mine.len()));
            }
            theirs.push(e);
        }
        mine.sort_by_key(|m| m.0);
        theirs.sort_by_key(|e| e["ticket"].as_i64());
        for ((ticket, doc), e) in mine.iter().zip(&theirs) {
            let want = json!({"k": "closed", "ticket": ticket, "tracked": doc});
            if !same(&want, e) {
                return Err(format!("Rust gives {want}\n   the tape has {e}"));
            }
        }
        self.counts.closed += mine.len() as u64;
        Ok(())
    }

    /// `_flatten_before_close`: a funded Standard account closes everything from Friday 23:30 server time.
    fn flatten_before_close(&mut self) -> R<()> {
        let s = clock::naive(server(self.now));
        if !self.rules.must_flatten_before_close() || s.weekday() != Weekday::Fri || (s.hour(), s.minute()) < (23, 30) {
            return Ok(());
        }
        let Some(ps) = self.positions()? else { return Ok(()) };
        for p in ps {
            if self.dry_run && !self.armed {
                continue; // `_dry_run_block`: not sent
            }
            self.tape.call("close_position", json!([p.ticket]))?;
        }
        Ok(())
    }

    // ── the calendar ────────────────────────────────────────────────────────────────────────────────────────────

    /// `update_events`.
    fn update_events(&mut self, force: bool) -> R<()> {
        let c = &self.calendar;
        if !force {
            if let Some(last) = c.last_update {
                if ((self.now - last) as f64 / 60.0) < 30.0 {
                    return Ok(());
                }
            }
            if c.retry_after.is_some_and(|r| self.now < r) {
                return Ok(());
            }
        }
        let raw = self.tape.call("calendar.fetch", json!([]))?;
        let events: Vec<Event> = raw.as_array().ok_or("calendar.fetch")?.iter().filter_map(|i| parse_event(i, self.now)).collect();
        if events.is_empty() {
            self.calendar.retry_after = Some(self.now + 300);
            return Ok(());
        }
        let mut by: Vec<(String, Vec<usize>)> = Vec::new();
        for (i, e) in events.iter().enumerate() {
            if e.currency.is_empty() {
                continue;
            }
            match by.iter_mut().find(|b| b.0 == e.currency) {
                Some(b) => b.1.push(i),
                None => by.push((e.currency.clone(), vec![i])),
            }
        }
        self.calendar = Calendar { events, by_currency: by, last_update: Some(self.now), retry_after: self.calendar.retry_after };
        Ok(())
    }

    /// `can_trade_now`: the refusal, or None.
    fn news_block(&self, symbol: &str) -> Option<String> {
        let now = naive_utc(self.now);
        let wd = now.weekday().num_days_from_monday();
        if wd == 5 || (wd == 6 && now.hour() < 21) {
            return None;
        }
        let Some(last) = self.calendar.last_update else {
            return Some("⛔ No calendar data loaded - blocked by precaution".into());
        };
        let age = (self.now - last) as f64 / 3600.0;
        if age > 2.0 {
            return Some(format!("⛔ Stale calendar data ({age:.1}h) - blocked by precaution"));
        }
        let currencies = paper::extract_currencies(symbol);
        if currencies.is_empty() {
            return None;
        }
        let of = |c: &str| self.calendar.by_currency.iter().find(|b| b.0 == c).map_or(&[][..], |b| &b.1[..]);
        let order: Vec<usize> = currencies.iter().flat_map(|c| of(c).iter().copied()).chain(of("All").iter().copied()).collect();
        for i in order {
            let e = &self.calendar.events[i];
            if e.impact != "High" {
                continue; // Medium and Low do not block in this setup
            }
            let minutes = (e.at_us - self.now * 1_000_000) as f64 / 1e6 / 60.0;
            if (-15.0..=15.0).contains(&minutes) {
                return Some(if minutes > 0.0 {
                    format!("🚨 NEWS BLOCK: {} ({}) in {}min - {} impact event approaching", e.title, e.currency, minutes as i64, e.impact)
                } else {
                    format!(
                        "🚨 NEWS BLOCK: {} ({}) occurred {}min ago - waiting for market stabilization",
                        e.title, e.currency, minutes.abs() as i64
                    )
                });
            }
        }
        None
    }

    // ── RiskManager ─────────────────────────────────────────────────────────────────────────────────────────────

    fn sync_account(&mut self, login: Option<i64>) {
        if let Some(l) = login {
            if Some(l) != self.state_login {
                self.state_login = Some(l);
                self.day_start_balance = None;
                self.day_start_date = None;
                self.last_balance = None;
                self.high_balance = None;
                self.trading_days.clear();
                self.trade_times.clear();
            }
        }
    }

    /// `account_info()`: (balance, equity, login), None when the bridge gives none.
    fn account(&mut self) -> R<Option<(f64, f64, Option<i64>)>> {
        let a = self.tape.call("account_info", json!([]))?;
        if a.is_null() {
            return Ok(None);
        }
        let balance = a["balance"].as_f64().unwrap_or(0.0);
        Ok(Some((balance, a["equity"].as_f64().unwrap_or(balance), a["login"].as_i64())))
    }

    /// `check_drawdown_limits`.
    fn check_drawdown_limits(&mut self) -> R<Status> {
        let blocked = |reason: String| Status { allowed: false, reason, room_to_limit: 0.0 };
        let Some((balance, equity, login)) = self.account()? else {
            return Ok(blocked("DD check: account info unavailable — blocked by precaution".into()));
        };
        if balance <= 0.0 {
            return Ok(blocked(format!("DD check: invalid balance ({}) — blocked by precaution", repr(balance))));
        }
        self.sync_account(login);
        let capital = self.rules.initial_capital;
        if (balance / capital - 1.0).abs() > CAPITAL_MISMATCH_FRACTION {
            return Ok(blocked(format!(
                "Balance {balance:.2} is too far from FTMO_INITIAL_CAPITAL {capital:.2}: check the setting — blocked by precaution"
            )));
        }
        // _roll_day
        let today = cest_day(self.now);
        if self.day_start_date.as_deref() != Some(&today) {
            let reference = self.last_balance.map_or(balance, |last| pyfloat::max(balance, last));
            self.day_start_date = Some(today);
            self.day_start_balance = Some(reference);
            let last = self.last_balance.filter(|&x| x != 0.0).unwrap_or(balance);
            self.high_balance = Some(pyfloat::max(self.high_balance.unwrap_or(0.0), last));
        }
        self.last_balance = Some(balance);
        Ok(self.rules.evaluate(balance, equity, self.day_start_balance.unwrap(), self.high_balance, self.trading_days.len()))
    }

    /// `check_new_position`: the refusal, or None.
    fn check_new_position(&mut self, symbol: &str) -> R<Option<String>> {
        let dd = self.check_drawdown_limits()?;
        if !dd.allowed {
            return Ok(Some(dd.reason));
        }
        if let Some(gap) = clock::pre_close_reason(symbol, server(self.now)) {
            return Ok(Some(gap));
        }
        // _check_trade_frequency
        let now = self.now;
        self.trade_times.retain(|&t| now - t < 86_400);
        let hour = self.trade_times.iter().filter(|&&t| t > now - 3600).count();
        if hour >= MAX_TRADES_PER_HOUR {
            return Ok(Some(format!("Hourly limit reached ({hour}/{MAX_TRADES_PER_HOUR})")));
        }
        let midnight = now - now.rem_euclid(86_400);
        let day = self.trade_times.iter().filter(|&&t| t > midnight).count();
        if day >= MAX_TRADES_PER_DAY {
            return Ok(Some(format!("Daily limit reached ({day}/{MAX_TRADES_PER_DAY})")));
        }
        let Some(ps) = self.positions()? else {
            return Ok(Some("Open positions unavailable (MT5 returned no position data): blocked by precaution".into()));
        };
        if ps.len() as i64 >= MAX_SIMULTANEOUS {
            return Ok(Some(format!("Maximum positions reached ({}/{MAX_SIMULTANEOUS})", ps.len())));
        }
        if ps.iter().any(|p| p.symbol.to_uppercase() == symbol.to_uppercase()) {
            return Ok(Some(format!("Already have position on {symbol}")));
        }
        let held: Vec<&str> = ps.iter().map(|p| p.symbol.as_str()).collect();
        Ok(reports::position_rule(symbol, &held))
    }

    /// `record_trade`.
    fn record_trade(&mut self) {
        self.trade_times.push(self.now);
        let day = cest_day(self.now);
        if !self.trading_days.contains(&day) {
            self.trading_days.push(day);
        }
    }

    /// `_get_symbol_info`: MT5's specs, kept five minutes once valid.
    fn spec(&mut self, symbol: &str) -> R<Option<Spec>> {
        if let Some(&(s, at)) = self.spec_cache.get(symbol) {
            if self.now - at < 300 {
                return Ok(Some(s));
            }
        }
        let info = self.tape.call("symbol_info", json!([symbol]))?;
        if info.is_null() {
            return Ok(None);
        }
        let f = |k: &str, d: f64| info.get(k).and_then(Value::as_f64).unwrap_or(d);
        let s = Spec {
            tick_value: f("trade_tick_value", 0.0),
            tick_size: f("trade_tick_size", 0.0),
            volume_min: f("volume_min", 0.01),
            volume_max: f("volume_max", 100.0),
            volume_step: f("volume_step", 0.01),
        };
        if s.tick_value > 0.0 && s.tick_size > 0.0 {
            self.spec_cache.insert(symbol.to_string(), (s, self.now));
            return Ok(Some(s));
        }
        Ok(None)
    }

    /// `_fits_ftmo_room`: every open stop hit plus this one stays above the FTMO floors.
    fn fits_ftmo_room(&mut self, new_risk: f64) -> R<bool> {
        let status = self.check_drawdown_limits()?;
        if !status.allowed {
            return Ok(false);
        }
        let Some(ps) = self.positions()? else { return Ok(false) };
        let mut total = 0.0;
        for p in &ps {
            let (tick_value, tick_size) = match self.spec(&p.symbol)? {
                Some(s) => (s.tick_value, s.tick_size),
                None => {
                    let f = fallback_specs(&p.symbol);
                    (f.0, f.1)
                }
            };
            if p.sl == 0.0 {
                return Ok(false); // raises: "position has no stop"
            }
            total += (p.price_current - p.sl).abs() / tick_size * tick_value * p.volume;
        }
        Ok(new_risk + total <= status.room_to_limit)
    }

    /// `calculate_position_size`.
    fn position_size(&mut self, symbol: &str, sl_distance: f64, h4: Option<&Frame>, price: f64, risk_scale: f64) -> R<f64> {
        // _get_adaptive_risk
        let (risk_pct, balance) = match self.account()? {
            None => (0.0, 0.0),
            Some((balance, _, login)) => {
                self.sync_account(login);
                let pct = if balance < self.rules.initial_capital { RISK_DRAWDOWN_PCT } else { RISK_NORMAL_PCT };
                (pyfloat::min(pct, MAX_RISK_PCT) * risk_scale, balance)
            }
        };
        if balance <= 0.0 || !sl_distance.is_finite() || sl_distance <= 0.0 {
            return Ok(0.0);
        }
        let (tick_value, tick_size, vol_min, vol_max, vol_step, fallback) = match self.spec(symbol)? {
            Some(s) => (s.tick_value, s.tick_size, s.volume_min, s.volume_max, s.volume_step, false),
            None => {
                let f = fallback_specs(symbol);
                (f.0, f.1, 0.01, 50.0, 0.01, true)
            }
        };
        let mut sl_ticks = sl_distance / tick_size;
        let pip_size = fallback_specs(symbol).2;
        let min_sl_ticks = (sizing::min_sl_pips(symbol) * pip_size) / tick_size;
        if sl_ticks < min_sl_ticks {
            sl_ticks = min_sl_ticks;
        }
        let risk_amount = pyfloat::min(balance, self.rules.initial_capital) * (risk_pct / 100.0);
        let mut risk_per_lot = sl_ticks * tick_value;
        if risk_per_lot <= 0.0 {
            return Ok(0.0);
        }
        risk_per_lot += crate::costs::commission_per_lot(symbol, price);
        let mut lot = risk_amount / risk_per_lot;
        let regime = h4.map_or(1.0, |f| sizing::regime_multiplier(&f.bars.high, &f.bars.low, &f.bars.close));
        lot *= pyfloat::min(regime, 1.0);
        lot = pyfloat::min(pyfloat::max(vol_min, lot), vol_max);
        if fallback {
            lot = pyfloat::min(pyfloat::min(lot, safety_lot_cap(symbol)), SAFETY_LOT_CAP_GLOBAL);
        }
        if vol_step > 0.0 {
            lot = pyfloat::round(lot / vol_step, 8).floor() * vol_step;
        }
        lot = pyfloat::round(pyfloat::max(vol_min, lot), 2);
        let pct = |lot: f64| risk_per_lot * lot / balance * 100.0;
        while pct(lot) > risk_pct + 1e-6 && lot > vol_min {
            lot = pyfloat::round(lot - vol_step, 2);
            if lot < vol_min {
                lot = vol_min;
                break;
            }
        }
        lot = pyfloat::round(pyfloat::max(vol_min, lot), 2);
        if pct(lot) > risk_pct + 1e-6 {
            return Ok(0.0);
        }
        if !self.fits_ftmo_room(risk_per_lot * lot)? {
            return Ok(0.0);
        }
        Ok(lot)
    }

    // ── TradeExecutor, MT5OrderExecutor ─────────────────────────────────────────────────────────────────────────

    fn execute_signal(&mut self, symbol: &str, strategy: &str, signal: &Signal, h4: Option<&Frame>, multiplier: f64, risk_scale: f64) -> R<OrderResult> {
        let refused = |error: String| OrderResult {
            success: false,
            error: Some(error),
            ticket: None,
            volume: None,
            price: None,
            fill_price: None,
            slippage: None,
        };
        let buy = signal.side == Some(Side::Buy);
        let (entry, sl) = (signal.entry.unwrap_or(0.0), signal.stop_loss.unwrap_or(0.0));
        let mut sl_distance = (entry - sl).abs();
        if !(sl != 0.0 && entry != 0.0 && sl_distance > 0.0) {
            return Ok(refused(format!("Refused {symbol}: no valid SL or risk manager")));
        }
        let tick = self.tape.call("symbol_info_tick", json!([symbol]))?;
        let px = |k: &str| tick.get(k).and_then(Value::as_f64).unwrap_or(0.0);
        let market = px(if buy { "ask" } else { "bid" });
        if market <= 0.0 {
            return Ok(refused(format!("Refused {symbol}: no live price")));
        }
        if if buy { market <= sl } else { market >= sl } {
            return Ok(refused(format!("Refused {symbol}: market {} already past SL {}", repr(market), repr(sl))));
        }
        sl_distance = pyfloat::max(sl_distance, (market - sl).abs());
        let real_stop = (market - sl).abs();
        let spread = px("ask") - px("bid");
        if spread > MAX_SPREAD_SHARE_OF_STOP * real_stop {
            return Ok(refused(format!(
                "Refused {symbol}: spread {} over {:.0}% of the stop {}",
                paper::py_g5(spread),
                MAX_SPREAD_SHARE_OF_STOP * 100.0,
                paper::py_g5(real_stop)
            )));
        }
        let hour = clock::naive(server(self.now)).hour();
        let share = self.costs.cost_share_of_stop(symbol, market, sl, hour);
        if share > MAX_COST_SHARE_OF_STOP {
            return Ok(refused(format!(
                "Refused {symbol}: costs are {:.0}% of the stop (max {:.0}%)",
                share * 100.0,
                MAX_COST_SHARE_OF_STOP * 100.0
            )));
        }
        let mut volume = self.position_size(symbol, sl_distance, h4, market, risk_scale)?;
        if volume <= 0.0 {
            return Ok(refused(format!("Refused {symbol}: risk cap exceeded at minimum lot")));
        }
        volume = paper::sentiment_volume(volume, multiplier);
        let mut result = self.execute_order(symbol, buy, volume, entry, sl, signal.take_profit.unwrap_or(0.0), strategy)?;
        if result.volume.is_none_or(|v| v == 0.0) {
            result.volume = Some(volume);
        }
        if result.success {
            if let Some(fill) = result.price.filter(|&p| p != 0.0) {
                result.fill_price = Some(fill);
                result.slippage = Some((fill - entry) * if buy { 1.0 } else { -1.0 });
            }
            let doc = json!({
                "timestamp": iso(self.now), "symbol": symbol, "strategy": strategy, "action": if buy { "BUY" } else { "SELL" },
                "ticket": result.ticket, "volume": opt(result.volume), "price": num(entry), "theoretical_price": num(entry),
                "fill_price": opt(result.fill_price.or(result.price)), "slippage": opt(result.slippage),
                "quote_price": num(market), "spread_at_send": num(spread), "stop_loss": opt(signal.stop_loss),
                "take_profit": opt(signal.take_profit), "confidence": num(signal.confidence), "pnl": 0.0,
            });
            self.tape.expect(json!({"k": "trade", "doc": doc}))?;
        }
        Ok(result)
    }

    /// `execute_order`: a market order with its stop and target.
    #[allow(clippy::too_many_arguments)]
    fn execute_order(&mut self, symbol: &str, buy: bool, volume: f64, price: f64, sl: f64, tp: f64, comment: &str) -> R<OrderResult> {
        let fail = |error: String| OrderResult {
            success: false,
            error: Some(error),
            ticket: None,
            volume: None,
            price: None,
            fill_price: None,
            slippage: None,
        };
        let volume = pyfloat::round(pyfloat::max(0.01, volume), 2);
        // _validate_order_request
        if volume < 0.01 {
            return Ok(fail(format!("Volume too small: {} (min 0.01)", repr(volume))));
        }
        if price <= 0.0 {
            return Ok(fail(format!("Invalid price: {}", repr(price))));
        }
        if sl < 0.0 {
            return Ok(fail(format!("Invalid stop loss: {}", repr(sl))));
        }
        if tp < 0.0 {
            return Ok(fail(format!("Invalid take profit: {}", repr(tp))));
        }
        if sl <= 0.0 {
            return Ok(fail("New entry without stop loss refused".into()));
        }
        if (buy && sl >= price) || (!buy && sl <= price) {
            return Ok(fail(format!("Stop loss {} on the wrong side of price {}", repr(sl), repr(price))));
        }
        if tp > 0.0 && ((buy && tp <= price) || (!buy && tp >= price)) {
            return Ok(fail(format!("Take profit {} on the wrong side of price {}", repr(tp), repr(price))));
        }
        let action = if buy { "BUY" } else { "SELL" };
        if self.dry_run && !self.armed {
            return Ok(fail(format!(
                "DRY_RUN=true: not sent to MT5 ({action} {} {symbol} @ {} SL={} TP={})",
                repr(volume),
                repr(price),
                repr(sl),
                repr(tp)
            )));
        }
        let request = json!({
            "action": 1, "symbol": symbol, "volume": volume, "type": if buy { 0 } else { 1 }, "price": price, "sl": sl,
            "tp": tp, "deviation": 10, "magic": 123456, "comment": comment, "type_time": 0, "type_filling": 1,
        });
        let res = self.tape.call("order_send", json!([request]))?;
        let retcode = res["retcode"].as_i64().ok_or("retcode")?;
        if retcode != 10009 && retcode != 10010 {
            return Ok(fail(format!("Order rejected (retcode: {retcode})")));
        }
        Ok(OrderResult {
            success: true,
            error: None,
            ticket: res["order"].as_i64(),
            volume: res["volume"].as_f64(),
            price: res["price"].as_f64(),
            fill_price: None,
            slippage: None,
        })
    }
}

/// Where a strategy says BUY or SELL on live's windows, with no tape: a cycle at 30 s past every quarter from
/// `from` (a UTC midnight) to `to`, as a tape started then asks it, without news or MOMENTUM's month. QNN retrains
/// 24 h after its last training, and weekends shift that hour: a tape started later can see other confidences.
/// Only for choosing the days of a targeted tape; the tape is the proof.
pub fn scan(data_dir: &Path, name: &str, symbol: &str, from: i64, to: i64) -> R<Vec<(i64, Signal)>> {
    let mut strategy = strategies::create(name, symbol).ok_or(format!("{name}: no Rust strategy"))?;
    let mut series: HashMap<String, Series> = HashMap::new();
    let mut closed = |sym: &str, tf: Option<Tf>, now: i64| -> R<Option<Frame>> {
        if !series.contains_key(sym) {
            series.insert(sym.to_string(), Series { m1: data::load_m1(data_dir, sym)?, buckets: HashMap::new() });
        }
        let (_, secs, n) = mt5_tf(tf);
        let bars = series.get_mut(sym).unwrap().rates(secs, 0, n, server(now));
        Ok((bars.len() >= 2).then(|| Frame::backtest(slice(&bars, bars.len() - 1))))
    };
    let shared = std::cell::RefCell::default();
    let (mut out, mut last_bar) = (Vec::new(), None);
    let mut now = from + 30;
    while now <= to {
        let Some(m15) = closed(symbol, None, now)? else {
            now += 900;
            continue;
        };
        let bar = *m15.bars.t.last().unwrap();
        if last_bar == Some(bar) {
            now += 900;
            continue;
        }
        last_bar = Some(bar);
        let need = |tf: Tf| mt5_tf(Some(tf)).2 - 1;
        let mut frames = Vec::new();
        for &tf in strategy.frames() {
            frames.push((tf, closed(symbol, Some(tf), now)?));
        }
        let mut others = Vec::new();
        if let Some((tf, names)) = strategy.others() {
            for o in names {
                others.push((o.clone(), tf, closed(&o, Some(tf), now)?));
            }
        }
        let short = |f: &Option<Frame>, tf: Tf| f.as_ref().is_none_or(|f| f.bars.len() < need(tf));
        if frames.iter().any(|(tf, f)| short(f, *tf)) || others.iter().any(|(_, tf, f)| short(f, *tf)) {
            now += 900;
            continue;
        }
        let live = Live { now, news: &[], last_rebalance: None, shared: &shared };
        let view = View {
            m15: &m15,
            j: m15.bars.len() - 1,
            frames: frames.iter().map(|(_, f)| full(f.as_ref().unwrap())).collect(),
            symbol,
            today: naive_utc(now).date(),
            others: others.iter().map(|(o, _, f)| (o.as_str(), full(f.as_ref().unwrap()))).collect(),
            live: Some(&live),
        };
        let signal = strategy.analyze(&view);
        if signal.side.is_some() {
            out.push((now, signal));
        }
        now += 900;
    }
    Ok(out)
}

/// The offset of an aware ISO stamp in microseconds (+HH:MM), 0 for Z.
fn iso_offset_us(s: &str) -> i64 {
    let s = s.replace('Z', "+00:00");
    let b = s.as_bytes();
    if b.len() > 6 && matches!(b[b.len() - 6], b'+' | b'-') && b[b.len() - 3] == b':' {
        let (h, m): (i64, i64) = (s[s.len() - 5..s.len() - 3].parse().unwrap(), s[s.len() - 2..].parse().unwrap());
        (if b[b.len() - 6] == b'-' { -1 } else { 1 }) * (h * 3600 + m * 60) * 1_000_000
    } else {
        0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prague_days() {
        let t = |s: &str| chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M").unwrap().and_utc().timestamp();
        assert_eq!(cest_day(t("2026-10-12 21:59")), "2026-10-12"); // summer: UTC+2
        assert_eq!(cest_day(t("2026-10-12 22:00")), "2026-10-13");
        assert_eq!(cest_day(t("2026-10-25 00:59")), "2026-10-25"); // last Sunday of October, 01:00 UTC
        assert_eq!(cest_day(t("2026-11-02 22:59")), "2026-11-02"); // winter: UTC+1
        assert_eq!(cest_day(t("2026-11-02 23:00")), "2026-11-03");
    }

    #[test]
    fn fnv_of_python_bars() {
        // py_live.fnv([60, 1.5, 2.0, 1.0, 1.25, 7]) in Python
        let b = Bars { t: vec![60], open: vec![1.5], high: vec![2.0], low: vec![1.0], close: vec![1.25], volume: vec![7.0] };
        assert_eq!(fnv(&b), "f68564d3cb2516ff");
    }
}

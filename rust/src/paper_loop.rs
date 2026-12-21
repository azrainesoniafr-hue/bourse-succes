//! The paper monitor's loop: backend/paper_trading/paper_monitor.py `PaperPositionMonitor._loop` (`_check_all_positions`
//! with the M1 gap replay and the stop, target, RSI, time, Tenkan/Kijun, rule and breakeven exits, `_resolve_followed`,
//! `_record_excursions`, `_purge_hold_logs`, `_check_signals` with every gate) and what it calls in paper_engine.py
//! (open, close, unrealised P&L, stop moves, the ticket counter).
//!
//! It runs against a tape research/rust_port/py_paperloop.py records from the Python monitor: every answer of its
//! edges (Mongo, the MT5 bridge, the calendar downloads, the bridge's deals, FinBERT, the notifier, Telegram), in the
//! order the monitor asked. The replay asks the same questions in the same order, takes the recorded answers (the
//! database's documents among them), and must write the same documents, send the same messages and get the same
//! strategy answers. Bars are rebuilt here from FTMO's M1 files and checked against the tape's digest of Python's.
//! The pure parts are crate::paper's, checked on their own (research/rust_port/py_paper.py).
//!
//! Not replayed: asyncio, logging, the notifier's own message and files, the AI scheduler, the strategies' reasons
//! and their metadata but breakeven_r, exit_server_time and entry_bar (the recorder cuts them).

use crate::clock;
use crate::costs::CostData;
use crate::data::{self, Bars, Frame};
use crate::indicators::{com_from_alpha, rsi};
use crate::live::{bars_of, fnv, num, opt, slice, Series, Tape};
use crate::paper;
use crate::pyfloat;
use crate::reports;
use crate::strategies::{self, research, Daily, Live, News, Side, Signal, Strategy, Tf, View, Window};
use chrono::{DateTime, Datelike};
use serde_json::{json, Map, Value};
use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::rc::Rc;

type R<T> = Result<T, String>;

/// Microseconds, as Python's datetimes: the monitor's clock and its delays.
const SEC: i64 = 1_000_000;
const SIGNAL_INTERVAL: i64 = 60 * SEC;
const DUPLICATE_WINDOW: i64 = 900 * SEC;
const FOLLOW_EVERY: i64 = 300 * SEC;
const EXCURSION_SYMBOLS: usize = 3;
const PURGE_EVERY: i64 = 86_400 * SEC;
const HOLD_LOG_DAYS: i64 = 7;
const CATCH_UP_AFTER: i64 = 180 * SEC;
const BRIDGE_MAX_BARS: i64 = 5000;
const NEWS_TTL: i64 = 1800 * SEC;
const TICKET_OFFSET: i64 = 900_000;
const FF_URL: &str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json";
const LOCAL_URL: &str = "http://127.0.0.1:8000/api/economic-calendar/events";
const NO_SETUP: &str = "No setup detected";

/// `server_time(now)` in server seconds.
fn server(now: i64) -> i64 {
    clock::server_time_us(now).div_euclid(SEC)
}

/// MT5's timeframe constant, bar length and `_RUNTIME_BAR_COUNTS` (None: M15).
fn mt5_tf(tf: Option<Tf>) -> (i64, i64, usize) {
    match tf {
        None => (15, 900, 300),
        Some(Tf::M1) => (1, 60, research::M1_BARS),
        Some(Tf::M5) => (5, 300, 300),
        Some(Tf::H1) => (16385, 3600, 260),
        Some(Tf::H4) => (16388, 14400, 500),
        Some(Tf::D1) => (16408, 86400, 310),
    }
}

fn code_secs(code: i64) -> R<i64> {
    Ok(match code {
        1 => 60,
        5 => 300,
        15 => 900,
        16385 => 3600,
        16388 => 14400,
        16408 => 86400,
        _ => return Err(format!("timeframe {code} not served")),
    })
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

/// `StrategyFactory.base_name`.
fn base_name(name: &str) -> &str {
    name.split("__").next().unwrap().split("_CHALOM_").next().unwrap()
}

/// `StrategyFactory.get_strategy_timeframes`.
fn strategy_timeframes(name: &str) -> Vec<&'static str> {
    let of = |n: &str| -> Option<&'static [&'static str]> {
        Some(match n {
            "SMC_ICT" | "SMC_ICT_BOOST" | "SMC_ICT_BEST" | "SMC_ICT_LIQUIDITY" | "TRADING_SASHA" | "BB_SQUEEZE_SCALPING" | "TJR"
            | "EMA_PULLBACK_TREND" | "KILLZONE_ORDER_BLOCK" | "LIQUIDITY_SWEEP_REVERSAL" | "VWAP_INSTITUTIONAL_REVERSAL"
            | "QNN_REGIME" | "ICT_KILLZONE_JUDAS" => &["M15", "H4", "M5"],
            "RSI" | "MovingAverage" | "VolumeProfile_FTMO" | "ASIAN_RANGE_BREAKOUT" | "TREND_RSI_PULLBACK" => &["M15", "H4"],
            "TRIPLE_RSI_MEAN_REVERSION" => &["M15", "D1", "H4"],
            "TREND_BREAKOUT_D1" | "MOMENTUM_CROSS_ASSET" => &["M15", "D1"],
            "LONDON_BREAKOUT_XAU" => &["M15"],
            "ICHIMOKU_XAU_H1" | "STATISTICAL_ARBITRAGE" => &["M15", "H1"],
            "CHOON_SCALP" => &["M15", "H1", "H4", "M5"],
            "JUAN_SWING_FIB" => &["M15", "H1", "D1", "H4"],
            "PEPIJN_PYRAMID" => &["M15", "H4", "H1", "M5"],
            "PAUL_COT_FUNDAMENTAL" => &["M15", "H4", "H1"],
            "MACRO_NEWS_SNIPER" => &["M15", "H1", "M5", "H4"],
            "ICT_SILVER_BULLET" => &["M15", "H4", "D1", "M5"],
            "ORB_LONDON_OPEN" => &["M5", "H4", "M5"],
            _ => return None,
        })
    };
    of(name).or_else(|| of(base_name(name))).unwrap_or(&["M15"]).to_vec()
}

fn side_name(s: Option<Side>) -> &'static str {
    match s {
        Some(Side::Buy) => "BUY",
        Some(Side::Sell) => "SELL",
        None => "HOLD",
    }
}

fn s<'a>(v: &'a Value, k: &str, default: &'a str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or(default)
}

fn f(v: &Value, k: &str) -> f64 {
    v.get(k).and_then(Value::as_f64).unwrap_or_else(|| panic!("{k}: no number in {v}"))
}

fn raised(v: &Value) -> bool {
    v.get("raise").is_some()
}

/// Python's truth value of a stored value.
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// A ticket as a key, whatever its JSON number form.
fn ticket_key(v: &Value) -> i64 {
    v.as_f64().map(|x| x as i64).unwrap_or_else(|| panic!("ticket {v}"))
}

/// Builtin `sum`: left to right from 0.
fn py_sum(xs: impl IntoIterator<Item = f64>) -> f64 {
    xs.into_iter().fold(0.0, |a, x| a + x)
}

/// `str.capitalize`.
fn capitalize(s: &str) -> String {
    let mut c = s.chars();
    c.next().map_or(String::new(), |h| h.to_uppercase().collect::<String>() + &c.as_str().to_lowercase())
}

/// The news cache `_check_signals` keeps.
struct NewsCache {
    events: Vec<Value>,
    fetched_at: i64,
    retry_after: i64,
}

#[derive(PartialEq)]
enum Replay {
    Closed,
    None,
    Unknown,
}

#[derive(Default, Debug)]
pub struct Counts {
    pub cycles: u64,
    pub aborted: u64,
    pub answers: u64,
    pub buy_sell: u64,
    pub missing: u64,
    pub opened: u64,
    pub closed: u64,
    pub gap_closed: u64,
    pub followed: u64,
    pub followed_updates: u64,
    pub excursion_rows: u64,
    pub telegram: u64,
    pub logs: BTreeMap<String, u64>,
    pub exits: BTreeMap<String, u64>,
}

/// One cycle's bars, `_get_cached_candles_for_runtime`'s cache: (symbol, timeframe) -> closed bars with the columns.
type Cache = HashMap<(String, i64), Option<Rc<Frame>>>;

pub struct Engine<'c> {
    tape: Tape,
    costs: &'c CostData,
    data_dir: PathBuf,
    series: HashMap<String, Series>,
    now: i64,
    end: i64,
    poll: i64,
    forward_start: String,
    pub counts: Counts,
    // paper_engine's globals
    usdjpy: f64,
    ticket_counter: Option<i64>,
    // PaperPositionMonitor
    last_analyzed_bar: HashMap<(String, String, String), i64>,
    last_signal_check: i64,
    research_long: HashMap<String, (i64, Rc<Frame>)>,
    research_exit_seen: HashMap<i64, i64>,
    gap_tries: HashMap<i64, u32>,
    executed_at: HashMap<(String, String, String, String), i64>,
    followed_at: HashMap<(String, String, String, String, String), i64>,
    followed_checked: i64,
    excursions_checked: i64,
    purged_at: i64,
    news: NewsCache,
    /// One instance per (account, strategy, symbol): Python makes a new one per call, and no strategy keeps state on
    /// its instance outside its daily caps, which paper scopes per account (`paper_caps`).
    strategies: HashMap<(String, String, String), Box<dyn Strategy>>,
    /// The module dicts keyed by the day alone, per account.
    shared: HashMap<String, RefCell<HashMap<&'static str, Daily>>>,
}

impl<'c> Engine<'c> {
    pub fn new(tape: Tape, data_dir: &Path, costs: &'c CostData) -> R<Engine<'c>> {
        let h = tape.header.clone();
        let t = |k: &str| paper::parse_iso(h[k].as_str().unwrap_or("")).map(|x| x.0).ok_or(format!("header {k}"));
        if h["telegram"] != json!(true) {
            return Err("the replay sends Telegram messages: record with telegram on".into());
        }
        let mut engine = Engine {
            costs,
            data_dir: data_dir.to_path_buf(),
            series: HashMap::new(),
            now: t("start")?,
            end: t("end")?,
            poll: h["poll"].as_i64().ok_or("header poll")?,
            forward_start: h["forward_start"].as_str().ok_or("header forward_start")?.to_string(),
            counts: Counts::default(),
            usdjpy: paper::DEFAULT_USDJPY,
            ticket_counter: None,
            last_analyzed_bar: HashMap::new(),
            last_signal_check: 0,
            research_long: HashMap::new(),
            research_exit_seen: HashMap::new(),
            gap_tries: HashMap::new(),
            executed_at: HashMap::new(),
            followed_at: HashMap::new(),
            followed_checked: 0,
            excursions_checked: 0,
            purged_at: -PURGE_EVERY,
            news: NewsCache { events: Vec::new(), fetched_at: 0, retry_after: 0 },
            strategies: HashMap::new(),
            shared: HashMap::new(),
            tape,
        };
        engine.join(&h)?;
        Ok(engine)
    }

    /// Pipe mode: the database is Python's again (paper_trading/rust_paper.py `_restore`), and so is what the monitor
    /// remembers of it: [account, strategy, symbol, bar] and [account, strategy, symbol, side, when]. The daily caps
    /// stay Rust's own.
    fn join(&mut self, m: &Value) -> R<()> {
        let text = |v: &Value| v.as_str().unwrap_or("").to_string();
        let rows = |k: &str| m[k].as_array().cloned().unwrap_or_default();
        let bar = |x: &Value| Some(((text(&x[0]), text(&x[1]), text(&x[2])), x[3].as_i64()?));
        self.last_analyzed_bar = rows("analyzed").iter().map(bar).collect::<Option<_>>().ok_or("analyzed")?;
        let done = |x: &Value| Some(((text(&x[0]), text(&x[1]), text(&x[2]), text(&x[3])), x[4].as_i64()?));
        self.executed_at = rows("executed").iter().map(done).collect::<Option<_>>().ok_or("executed")?;
        self.ticket_counter = None;
        self.research_exit_seen.clear();
        self.gap_tries.clear();
        Ok(())
    }

    pub fn now(&self) -> String {
        paper::iso_us(self.now)
    }

    pub fn events_read(&self) -> u64 {
        self.tape.read
    }

    /// `_loop` until the clock passes the end, then the tape must be done.
    pub fn run(&mut self) -> R<()> {
        loop {
            self.counts.cycles += 1;
            if !self.cycle()? {
                self.counts.aborted += 1; // "[PAPER] Monitor loop error": the rest of the cycle is skipped
            }
            let e = match self.tape.next_event()? {
                Some(e) => e,
                None if self.tape.is_pipe() => return Ok(()), // the bot stopped the run
                None => return Err("the tape ends here, Rust goes on".into()),
            };
            if e["k"] != "sleep" || e["asked"].as_i64() != Some(self.poll) {
                return Err(format!("Rust sleeps {} s, the tape has {e}", self.poll));
            }
            self.now = match e["at"].as_i64() {
                Some(at) => at, // pipe mode: the start of Python's next cycle
                None => self.now + e["s"].as_i64().ok_or("sleep without s")? * SEC,
            };
            if e.get("analyzed").is_some() {
                self.join(&e)?;
            }
            if self.now > self.end {
                break;
            }
        }
        if !self.tape.at_end()? {
            return Err("the tape goes on after the end".into());
        }
        Ok(())
    }

    /// One pass of `_loop`'s body; false when Python raised out of it.
    fn cycle(&mut self) -> R<bool> {
        if !self.check_all_positions()? {
            return Ok(false);
        }
        self.resolve_followed()?;
        self.record_excursions()?;
        self.purge_hold_logs()?;
        if self.due("signals", self.last_signal_check, SIGNAL_INTERVAL)? {
            self.last_signal_check = self.now;
            self.check_signals()?;
        }
        Ok(true)
    }

    /// Pipe mode: the time Python read at this step of the same cycle (paper_monitor's `_clock`), so that both decide
    /// at the same instant. Its answer: that time, null when Python did not go through this step in its cycle, or
    /// true: keep this clock (a tape's clock only moves between two cycles).
    fn clock(&mut self, step: Value) -> R<Value> {
        if !self.tape.is_pipe() {
            return Ok(json!(true));
        }
        let at = self.tape.call("clock", step)?;
        self.now = at.as_i64().unwrap_or(self.now);
        Ok(at)
    }

    /// A step done every `every`; in pipe mode, in the cycles where Python did it.
    fn due(&mut self, step: &str, last: i64, every: i64) -> R<bool> {
        Ok(match self.clock(json!([step]))? {
            Value::Null => false,
            Value::Bool(_) => self.now - last >= every,
            _ => true,
        })
    }

    fn telegram(&mut self, text: String) -> R<()> {
        self.counts.telegram += 1;
        self.tape.expect(json!({"k": "telegram", "text": text}))
    }

    // ── bars and ticks ──────────────────────────────────────────────────────────────────────────────────────────

    /// `_get_candles`: None when the bridge gives nothing, else the bars, the forming one dropped from the newest
    /// page.
    fn candles(&mut self, symbol: &str, code: i64, count: i64, start: i64) -> R<Option<Bars>> {
        let secs = code_secs(code)?;
        let res = self.tape.call("copy_rates_from_pos", json!([symbol, code, start, count]))?;
        if res.is_null() {
            return Ok(None);
        }
        let bars = match bars_of(&res) {
            Some(b) => b?, // pipe mode: the bridge's own bars
            None => {
                if !self.series.contains_key(symbol) {
                    let m1 = data::load_m1(&self.data_dir, symbol)?;
                    self.series.insert(symbol.to_string(), Series::new(m1));
                }
                let bars = self.series.get_mut(symbol).unwrap().rates(secs, start.max(0) as usize, count.max(0) as usize, server(self.now));
                if res["n"].as_u64() != Some(bars.len() as u64) || res["fnv"].as_str() != Some(fnv(&bars).as_str()) {
                    return Err(format!("{symbol} tf {code} from {start} at {}: Rust has {} bars {}, Python {res}", self.now(), bars.len(), fnv(&bars)));
                }
                bars
            }
        };
        let n = bars.len();
        Ok(match n {
            0 => None,
            _ if n >= 2 && start == 0 => Some(slice(&bars, n - 1)),
            _ => Some(bars),
        })
    }

    /// `_get_candles_long`: pages of 5 000 from the newest back, oldest first, the last `count`.
    fn candles_long(&mut self, symbol: &str, code: i64, count: i64) -> R<Option<Bars>> {
        let mut pages: Vec<Bars> = Vec::new();
        let mut start = 0;
        while start < count + 1 {
            let want = BRIDGE_MAX_BARS.min(count + 1 - start);
            let Some(page) = self.candles(symbol, code, want, start)? else { break };
            let short = (page.len() as i64) < want - 1;
            pages.push(page);
            if short {
                break; // the terminal has no older bars
            }
            start += BRIDGE_MAX_BARS;
        }
        if pages.is_empty() {
            return Ok(None);
        }
        let all = join_pages(&pages);
        let n = all.len();
        let keep = if count == 0 { n } else { (count.max(0) as usize).min(n) };
        Ok(Some(if keep == n { all } else { tail(&all, keep) }))
    }

    /// `_get_tick`: (bid, ask); None when the bridge does not answer, else the M5 close's synthetic tick after
    /// `retries` invalid quotes.
    fn get_tick(&mut self, symbol: &str, retries: usize) -> R<Option<(f64, f64)>> {
        for _ in 0..retries {
            let res = self.tape.call("symbol_info_tick", json!([symbol]))?;
            if res.is_null() {
                return Ok(None); // unanswered: checked next cycle
            }
            let (bid, ask) = (f(&res, "bid"), f(&res, "ask"));
            if bid > 0.0 && ask > 0.0 {
                return Ok(Some((bid, ask)));
            }
        }
        if let Some(b) = self.candles(symbol, 5, 2, 0)? {
            let close = *b.close.last().unwrap();
            let spread = pyfloat::max(paper::pip_size(symbol) * 2.0, close * 0.00002);
            let (bid, ask) = (close - spread / 2.0, close + spread / 2.0);
            if bid > 0.0 && ask > 0.0 {
                return Ok(Some((bid, ask)));
            }
        }
        Ok(None)
    }

    /// `_get_cached_candles_for_runtime`.
    fn runtime(&mut self, cache: &mut Cache, symbol: &str, tf: Option<Tf>) -> R<Option<Rc<Frame>>> {
        let (code, _, count) = mt5_tf(tf);
        if let Some(m) = cache.get(&(symbol.to_string(), code)) {
            return Ok(m.clone());
        }
        let m = self.candles(symbol, code, count as i64, 0)?.map(|b| Rc::new(Frame::backtest(b)));
        cache.insert((symbol.to_string(), code), m.clone());
        Ok(m)
    }

    /// `_research_m15`: the research rules' long M15 history, read again only once a new M15 bar has closed.
    fn research_m15(&mut self, symbol: &str, m15: &Bars) -> R<Option<Rc<Frame>>> {
        let last = *m15.t.last().unwrap();
        if let Some((at, df)) = self.research_long.get(symbol) {
            if *at == last {
                return Ok(Some(df.clone()));
            }
        }
        let prev = self.research_long.get(symbol).map(|h| h.1.clone());
        let df = match prev.filter(|p| m15.t.contains(p.bars.t.last().unwrap())) {
            Some(p) => {
                // closed bars do not change: append the new ones
                let mut b = p.bars.clone();
                let from = m15.t.partition_point(|&t| t <= *p.bars.t.last().unwrap());
                for i in from..m15.len() {
                    b.t.push(m15.t[i]);
                    b.open.push(m15.open[i]);
                    b.high.push(m15.high[i]);
                    b.low.push(m15.low[i]);
                    b.close.push(m15.close[i]);
                    b.volume.push(m15.volume[i]);
                }
                let n = b.len();
                if n > research::M15_BARS { tail(&b, research::M15_BARS) } else { b }
            }
            None => match self.candles_long(symbol, 15, research::M15_BARS as i64)? {
                Some(b) if b.t.last() == Some(&last) => b,
                _ => return Ok(None),
            },
        };
        let df = Rc::new(Frame::bare(df));
        self.research_long.insert(symbol.to_string(), (last, df.clone()));
        Ok(Some(df))
    }

    // ── Mongo writes ────────────────────────────────────────────────────────────────────────────────────────────

    fn find(&mut self, c: &str, q: Value, proj: Value, sort: Value) -> R<Value> {
        self.tape.call("db.find", json!([c, q, proj, sort]))
    }

    fn find_one(&mut self, c: &str, q: Value) -> R<Value> {
        self.tape.call("db.find_one", json!([c, q, null]))
    }

    fn insert_one(&mut self, c: &str, doc: &Value) -> R<Value> {
        self.tape.call("db.insert_one", json!([c, doc]))
    }

    fn update_one(&mut self, c: &str, q: Value, set: Value, upsert: bool) -> R<()> {
        self.tape.call("db.update_one", json!([c, q, {"$set": set}, upsert])).map(|_| ())
    }

    /// `_log_paper_signal`; a failed write is dropped.
    #[allow(clippy::too_many_arguments)]
    fn log(&mut self, a: &Scan, signal: &str, confidence: f64, entry: f64, executed: bool, reason: String, opened: Option<&Opened>) -> R<()> {
        let head: String = reason.split([':', '(', '|']).next().unwrap_or("").trim().chars().take(40).collect();
        *self.counts.logs.entry(format!("{signal} {head}")).or_default() += 1;
        let mut doc = json!({
            "account_id": a.account_id, "strategy_name": a.name, "symbol": a.symbol, "signal": signal,
            "confidence": num(pyfloat::round(confidence, 2)), "entry_price": num(entry), "executed": executed,
            "reason": reason, "reasons": [], "timestamp": paper::iso_us(self.now), "is_paper": true,
            "stop_loss": 0, "take_profit": 0, "rr_ratio": 0, "volume": 0, "timeframe": "M15", "timeframes": a.timeframes,
        });
        if let Some(o) = opened {
            doc["stop_loss"] = num(o.sl);
            doc["take_profit"] = num(o.tp);
            doc["rr_ratio"] = if o.rr != 0.0 { num(pyfloat::round(o.rr, 2)) } else { json!(0) };
            doc["volume"] = num(o.volume);
            if !o.meta.is_empty() {
                doc["signal_metadata"] = Value::Object(o.meta.clone());
            }
        }
        self.insert_one("paper_signal_logs", &doc)?;
        Ok(())
    }

    // ── _check_all_positions ────────────────────────────────────────────────────────────────────────────────────

    /// False when the positions could not be read (Python raises out of the cycle).
    fn check_all_positions(&mut self) -> R<bool> {
        let res = self.find("paper_positions", json!({}), json!({"_id": 0}), Value::Null)?;
        if raised(&res) {
            return Ok(false);
        }
        let positions = res.as_array().cloned().unwrap_or_default();
        if positions.is_empty() {
            return Ok(true);
        }
        // a set's order (the string hash seed's): the tape's next tick call says which symbol comes next
        let mut want: Vec<String> = Vec::new();
        for p in &positions {
            let sym = s(p, "symbol", "").to_string();
            if !want.contains(&sym) {
                want.push(sym);
            }
        }
        let mut prices: HashMap<String, (f64, f64)> = HashMap::new();
        while !want.is_empty() {
            let sym = if self.tape.is_pipe() {
                want[0].clone() // pipe mode: no order to follow
            } else {
                let next = self.tape.peek()?.cloned().ok_or("the tape ends before a tick")?;
                if next["fn"] != "symbol_info_tick" {
                    return Err(format!("Rust asks ticks of {want:?}, the tape has {next}"));
                }
                next["args"][0].as_str().unwrap_or("").to_string()
            };
            let Some(k) = want.iter().position(|w| *w == sym) else {
                return Err(format!("Rust asks ticks of {want:?}, the tape has a tick of {sym}"));
            };
            want.swap_remove(k);
            if let Some(t) = self.get_tick(&sym, 3)? {
                prices.insert(sym, t);
            }
        }
        if let Some(&(bid, _)) = prices.get("USDJPY") {
            self.usdjpy = paper::usdjpy_rate(self.usdjpy, bid);
        }
        if prices.is_empty() {
            return Ok(true);
        }
        let mut m1_cache: HashMap<String, (i64, Option<Bars>)> = HashMap::new();
        for pos in &positions {
            let sym = s(pos, "symbol", "").to_string();
            let Some(&(bid, ask)) = prices.get(&sym) else { continue };
            let mark = if s(pos, "action", "BUY").to_uppercase() == "BUY" { bid } else { ask };
            let acct = s(pos, "account_id", "").to_string();
            let ticket = pos["ticket"].clone();
            self.clock(json!(["position", pos["account_id"], sym]))?; // the check's instant, for all of it
            let replay = self.replay_bars(pos, bid, ask, &mut m1_cache)?;
            if replay == Replay::Closed {
                continue;
            }
            if replay == Replay::Unknown && self.gap_tries.get(&ticket_key(&ticket)).is_some_and(|&n| n > 0) {
                continue; // a gap whose bars are not readable yet
            }
            self.update_unrealized_pnl(&ticket, mark, &acct)?;
            let name = s(pos, "strategy", "").to_string();
            let mut reason: Option<&str> = paper::check_sl_tp(pos, bid, ask);
            if reason.is_none() && name == "TRIPLE_RSI_MEAN_REVERSION" && self.triple_rsi_exit(pos)? {
                reason = Some("RSI4_ABOVE_60");
            }
            if reason.is_none() && paper::time_exit_due(pos, self.now) {
                reason = Some("TIME_EXIT");
            }
            if reason.is_none() && name == "ICHIMOKU_XAU_H1" && self.ichimoku_exit(pos)? {
                reason = Some("TK_CROSS");
            }
            if reason.is_none() && research::is_rule(&name) && self.research_exit(pos)? {
                reason = Some("RULE_EXIT");
            }
            if reason.is_none() && paper::breakeven_due(pos, bid, ask) {
                self.update_one("paper_positions", ticket_query(&ticket, &acct), json!({"stop_loss": pos["entry_price"]}), false)?;
            }
            if let Some(reason) = reason {
                let mut exit = if pos["action"] == "BUY" { bid } else { ask };
                let fresh = m1_cache.get(&sym).and_then(|h| h.1.as_ref()).is_some_and(|b| paper::bars_fresh(*b.t.last().unwrap(), self.now));
                if matches!(reason, "SL" | "TP") && fresh {
                    exit = f(pos, if reason == "SL" { "stop_loss" } else { "take_profit" });
                }
                self.close_and_notify(pos, exit, reason, None)?;
            }
        }
        Ok(true)
    }

    fn update_unrealized_pnl(&mut self, ticket: &Value, price: f64, acct: &str) -> R<()> {
        let q = ticket_query(ticket, acct);
        let pos = self.find_one("paper_positions", q.clone())?;
        if pos.is_null() {
            return Ok(());
        }
        let upnl = paper::unrealized_pnl(self.costs, &pos, price, self.now, self.usdjpy);
        self.update_one("paper_positions", q, json!({"unrealized_pnl": num(upnl), "current_price": num(price), "checked_at": paper::iso_us(self.now)}), false)
    }

    /// `_replay_bars`: the M1 bars closed since the position's last check.
    fn replay_bars(&mut self, pos: &Value, bid: f64, ask: f64, m1_cache: &mut HashMap<String, (i64, Option<Bars>)>) -> R<Replay> {
        let read = |k: &str| pos.get(k).and_then(Value::as_str).and_then(paper::parse_iso).map(|x| x.0);
        let Some(_opened) = read("opened_at") else { return Ok(Replay::None) };
        let since = match pos.get("checked_at").filter(|v| truthy(Some(v))) {
            Some(_) => read("checked_at"),
            None => read("opened_at"),
        };
        let Some(since) = since else { return Ok(Replay::None) };
        let symbol = s(pos, "symbol", "").to_string();
        let now_us = self.now;
        let count = ((now_us - since).div_euclid(60_000_000) + 3).min(99_000);
        if m1_cache.get(&symbol).is_none_or(|h| h.0 < count) {
            let df = self.candles_long(&symbol, 1, count)?;
            m1_cache.insert(symbol.clone(), (count, df));
        }
        let elapsed = now_us - since;
        let ticket = ticket_key(&pos["ticket"]);
        let Some(df) = m1_cache[&symbol].1.as_ref() else {
            if elapsed < CATCH_UP_AFTER {
                return Ok(Replay::Unknown);
            }
            let tries = self.gap_tries.entry(ticket).or_insert(0);
            *tries += 1;
            return Ok(if *tries > 20 { Replay::None } else { Replay::Unknown });
        };
        let start = paper::gap_replay_start(pos).expect("times read above");
        let from = df.t.partition_point(|&t| t < start);
        let Some((reason, price, at)) = paper::replay_exit(pos, df, from..df.len(), pyfloat::max(ask - bid, 0.0)) else {
            return Ok(Replay::None);
        };
        let late = elapsed >= CATCH_UP_AFTER;
        let reason = if late { format!("{reason}_GAP") } else { reason.to_string() };
        self.counts.gap_closed += 1;
        self.close_and_notify(pos, price, &reason, Some(clock::utc_from_server(at)))?;
        Ok(Replay::Closed)
    }

    /// `_check_triple_rsi_exit`: RSI(4) of the D1 closes (H4 when D1 is short) over 60.
    fn triple_rsi_exit(&mut self, pos: &Value) -> R<bool> {
        let sym = s(pos, "symbol", "").to_string();
        let mut df = self.candles(&sym, 16408, 60, 0)?;
        if df.as_ref().is_none_or(|b| b.len() < 10) {
            df = self.candles(&sym, 16388, 60, 0)?;
        }
        let Some(b) = df.filter(|b| b.len() >= 10) else { return Ok(false) };
        let v = *rsi(&b.close, com_from_alpha(0.25)).last().unwrap();
        if v > 60.0 {
            let ticket = pos.get("ticket").map_or("?".to_string(), |t| t.to_string());
            self.telegram(format!(
                "✅ <b>[PAPER] TRIPLE_RSI closed</b>\n📊 {sym} | RSI(4) crossed 60\nRSI(4) = <b>{v:.1}</b> > 60\nTicket: #{ticket}"
            ))?;
            return Ok(true);
        }
        Ok(false)
    }

    /// `_ichimoku_exit_due`.
    fn ichimoku_exit(&mut self, pos: &Value) -> R<bool> {
        let sym = s(pos, "symbol", "").to_string();
        let buy = s(pos, "action", "BUY").to_uppercase() == "BUY";
        Ok(self.candles(&sym, 16385, 60, 0)?.is_some_and(|b| strategies::ichimoku_xau_h1::exit_due(&b.high, &b.low, buy)))
    }

    /// `_research_exit_due`: the rule's own exit, read once per closed bar.
    fn research_exit(&mut self, pos: &Value) -> R<bool> {
        let name = s(pos, "strategy", "").to_string();
        let symbol = s(pos, "symbol", "").to_string();
        let m1_rule = research::is_m1(&name);
        let m15 = self.candles(&symbol, 15, 300, 0)?;
        let m1 = if m1_rule { self.candles(&symbol, 1, research::M1_BARS as i64, 0)? } else { None };
        let Some(m15) = m15 else { return Ok(false) };
        let last = match if m1_rule { m1.as_ref() } else { Some(&m15) } {
            Some(b) => *b.t.last().unwrap(),
            None => return Ok(false),
        };
        let ticket = ticket_key(&pos["ticket"]);
        if self.research_exit_seen.get(&ticket) == Some(&last) {
            return Ok(false);
        }
        let long = if research::is_long_m15(&name) {
            match self.research_m15(&symbol, &m15)? {
                Some(f) => Some(f),
                None => return Ok(false),
            }
        } else {
            None
        };
        self.research_exit_seen.insert(ticket, last);
        let entry_bar = paper_meta(pos, "entry_bar").and_then(Value::as_str).filter(|x| !x.is_empty()).map(|x| {
            let (us, aware) = paper::parse_iso(x).unwrap_or_else(|| panic!("entry_bar {x}"));
            assert!(!aware, "an aware entry_bar against naive bars");
            us.div_euclid(1_000_000)
        });
        let buy = s(pos, "action", "BUY").to_uppercase() == "BUY";
        let m15b = long.as_ref().map_or(&m15, |f| &f.bars);
        Ok(research::exit_due(&name, &symbol, buy, entry_bar, m15b, 0..m15b.len(), m1.as_ref().map(|b| (b, 0..b.len()))))
    }

    // ── paper_engine.close_position and the notice ──────────────────────────────────────────────────────────────

    fn close_and_notify(&mut self, pos: &Value, exit_price: f64, reason: &str, closed_at: Option<i64>) -> R<()> {
        let ticket = pos["ticket"].clone();
        let fresh = self.find_one("paper_positions", ticket_query(&ticket, s(pos, "account_id", "")))?;
        if fresh.is_null() {
            return Ok(());
        }
        let account_id = fresh["account_id"].clone();
        let account = self.find_one("paper_accounts", json!({"account_id": account_id}))?;
        if account.is_null() {
            return Ok(());
        }
        let closed_us = closed_at.map_or(self.now, |t| t * SEC);
        let (trade, balance, _) = paper::close_position(self.costs, &fresh, &account, &[], exit_price, reason, closed_us, self.usdjpy);
        self.insert_one("paper_trades", &trade)?;
        self.tape.call("db.delete_one", json!(["paper_positions", {"ticket": ticket, "account_id": account_id}]))?;
        let remaining = self.find("paper_positions", json!({"account_id": account_id}), json!({"unrealized_pnl": 1}), Value::Null)?;
        let open_pnl = py_sum(remaining.as_array().into_iter().flatten().map(|p| p.get("unrealized_pnl").and_then(Value::as_f64).unwrap_or(0.0)));
        let equity = pyfloat::round(balance + open_pnl, 2);
        self.update_one("paper_accounts", json!({"account_id": account_id}), json!({"balance": num(balance), "equity": num(equity)}), false)?;
        self.counts.closed += 1;
        *self.counts.exits.entry(reason.to_string()).or_default() += 1;

        let g = |k: &str, d: Value| pos.get(k).cloned().unwrap_or(d);
        let t = |k: &str, d: Value| trade.get(k).cloned().unwrap_or(d);
        let trade_data = json!({
            "ticket": pos["ticket"], "symbol": pos["symbol"], "action": pos["action"], "entry_price": pos["entry_price"],
            "exit_price": t("exit_price", json!(0)), "stop_loss": pos["stop_loss"], "take_profit": pos["take_profit"],
            "profit": t("profit", json!(0)), "volume": pos["volume"], "deal_reason": t("deal_reason", json!(0)),
            "open_time": g("opened_at", Value::Null), "close_time": t("closed_at", json!(paper::iso_us(self.now))),
            "strategy": g("strategy", json!("PAPER")), "confidence": g("confidence", json!(0)),
            "signal_metadata": g("signal_metadata", json!({})), "signal_reasons": g("signal_reasons", json!([])),
            "is_paper": true, "paper_account": g("account_id", json!("")), "commission": t("commission", json!(0)),
            "swap": t("swap", json!(0.0)),
        });
        let res = self.tape.call("send_detailed_analysis", json!([trade_data]))?;
        if raised(&res) {
            // `_fallback_close_notification`
            let profit = trade.get("profit").and_then(Value::as_f64).unwrap_or(0.0);
            let (result, p) = if profit >= 0.0 { ("TP ✅", format!("+{profit:.2}")) } else { ("SL ❌", format!("{profit:.2}")) };
            let shown = |k: &str| trade.get(k).map_or("?".to_string(), |v| v.as_str().map_or(v.to_string(), str::to_string));
            self.telegram(format!(
                "<b>[PAPER] Trade fermé — {}</b>\n{} | {result} | P&L: <b>{p}$</b>\nTicket: #{}",
                shown("symbol"),
                shown("action"),
                shown("ticket")
            ))?;
        }
        Ok(())
    }

    // ── _resolve_followed, _record_excursions, _purge_hold_logs ─────────────────────────────────────────────────

    fn resolve_followed(&mut self) -> R<()> {
        if !self.due("followed", self.followed_checked, FOLLOW_EVERY)? {
            return Ok(());
        }
        self.followed_checked = self.now;
        let docs = self.find("paper_signal_outcomes", json!({"closed_at": null}), Value::Null, Value::Null)?;
        let mut by_symbol: Vec<(String, Vec<Value>)> = Vec::new();
        for d in docs.as_array().into_iter().flatten() {
            let sym = s(d, "symbol", "").to_string();
            match by_symbol.iter_mut().find(|e| e.0 == sym) {
                Some(e) => e.1.push(d.clone()),
                None => by_symbol.push((sym, vec![d.clone()])),
            }
        }
        let now = server(self.now);
        for (symbol, docs) in by_symbol {
            let first = docs
                .iter()
                .map(|d| paper::parse_iso(s(d, "next_bar", "")).expect("next_bar").0.div_euclid(1_000_000))
                .min()
                .unwrap();
            let count = ((now - first).div_euclid(60) + 3).min(99_000);
            let Some(df) = self.candles_long(&symbol, 1, count)? else { continue };
            let updates = paper::followed_updates(&docs, &df, Some(now - now.rem_euclid(60)));
            if !updates.is_empty() {
                self.counts.followed_updates += updates.len() as u64;
                let ops: Vec<Value> = updates.into_iter().map(|(id, set)| json!([{"_id": id}, {"$set": set}])).collect();
                self.tape.call("db.bulk_write", json!(["paper_signal_outcomes", ops]))?;
            }
        }
        Ok(())
    }

    fn record_excursions(&mut self) -> R<()> {
        if !self.due("excursions", self.excursions_checked, FOLLOW_EVERY)? {
            return Ok(());
        }
        self.excursions_checked = self.now;
        let rows = self.find("trade_excursions", json!({}), json!({"source": 1, "account_id": 1, "ticket": 1, "_id": 0}), Value::Null)?;
        let key = |src: &Value, acc: &Value, t: &Value| format!("{src}|{acc}|{:?}", t.as_f64());
        let done: HashSet<String> = rows.as_array().into_iter().flatten().map(|d| key(&d["source"], &d["account_id"], &d["ticket"])).collect();
        let trades = self.find(
            "paper_trades",
            json!({"opened_at": {"$gte": self.forward_start}, "closed_at": {"$ne": null}}),
            json!({"signal_metadata": 0, "signal_reasons": 0}),
            Value::Null,
        )?;
        let mut pending: Vec<Value> = Vec::new();
        for t in trades.as_array().into_iter().flatten() {
            if done.contains(&key(&json!("paper"), &t["account_id"], &t["ticket"])) {
                continue;
            }
            let stop = t.get("initial_stop").or_else(|| t.get("stop_loss")).cloned().unwrap_or(Value::Null);
            pending.push(json!({
                "source": "paper", "account_id": t["account_id"], "ticket": t["ticket"],
                "strategy": t.get("strategy").cloned().unwrap_or(json!("")), "symbol": t["symbol"], "action": t["action"],
                "entry": t["entry_price"], "stop": stop, "exit": t["exit_price"], "opened_at": t["opened_at"],
                "closed_at": t["closed_at"],
            }));
        }
        if let Some(live) = self.live_closed(&done, &key)? {
            pending.extend(live);
        }
        let mut by_symbol: Vec<(String, Vec<Value>)> = Vec::new();
        for t in pending {
            let sym = s(&t, "symbol", "").to_string();
            match by_symbol.iter_mut().find(|e| e.0 == sym) {
                Some(e) => e.1.push(t),
                None => by_symbol.push((sym, vec![t])),
            }
        }
        let now = clock::server_time_us(self.now);
        let oldest = |ts: &[Value]| ts.iter().map(|t| s(t, "opened_at", "").to_string()).min().unwrap();
        by_symbol.sort_by_key(|e| oldest(&e.1)); // stable, as sorted()
        for (symbol, trades) in by_symbol.into_iter().take(EXCURSION_SYMBOLS) {
            let first = trades.iter().map(|t| clock::server_time_us(paper::parse_iso(s(t, "opened_at", "")).expect("opened_at").0)).min().unwrap();
            let count = ((now - first).div_euclid(60_000_000) + 3).min(99_000);
            let Some(df) = self.candles_long(&symbol, 1, count)? else { continue };
            let rows = paper::excursion_rows(&trades, &df);
            if !rows.is_empty() {
                self.counts.excursion_rows += rows.len() as u64;
                self.tape.call("db.insert_many", json!(["trade_excursions", rows]))?;
            }
        }
        Ok(())
    }

    /// `_live_closed`: None when a deals request raised (the pass drops every live trade).
    fn live_closed(&mut self, done: &HashSet<String>, key: &dyn Fn(&Value, &Value, &Value) -> String) -> R<Option<Vec<Value>>> {
        let mut out = Vec::new();
        let es = self.find("executed_trades", json!({"ticket": {"$exists": true}}), Value::Null, Value::Null)?;
        for e in es.as_array().into_iter().flatten() {
            if done.contains(&key(&json!("live"), &json!(""), &e["ticket"])) {
                continue;
            }
            let res = self.tape.call("http.post", json!(["/mt5/history_deals", {"position_ticket": e["ticket"]}]))?;
            if raised(&res) {
                return Ok(None);
            }
            let deals: Vec<Value> = if res["status"].as_i64() == Some(200) {
                res["json"].get("deals").and_then(Value::as_array).cloned().unwrap_or_default()
            } else {
                Vec::new()
            };
            let ins: Vec<&Value> = deals.iter().filter(|d| d.get("entry").and_then(Value::as_i64) == Some(0)).collect();
            let outs: Vec<&Value> = deals.iter().filter(|d| matches!(d.get("entry").and_then(Value::as_i64), Some(1 | 3))).collect();
            let vol = |ds: &[&Value]| py_sum(ds.iter().map(|d| f(d, "volume")));
            if ins.is_empty() || outs.is_empty() || vol(&outs) < vol(&ins) - 1e-9 {
                continue; // still open, partly closed, or not in the terminal's history
            }
            let at = |d: &Value| paper::iso_us(clock::utc_from_server(d["time"].as_i64().expect("deal time")) * SEC);
            let exit = py_sum(outs.iter().map(|d| f(d, "price") * f(d, "volume"))) / vol(&outs);
            out.push(json!({
                "source": "live", "account_id": "", "ticket": e["ticket"], "strategy": e.get("strategy").cloned().unwrap_or(json!("")),
                "symbol": e["symbol"], "action": e["action"], "entry": ins[0]["price"],
                "stop": e.get("stop_loss").cloned().unwrap_or(Value::Null), "opened_at": at(ins[0]),
                "closed_at": at(outs[outs.len() - 1]), "exit": num(exit),
            }));
        }
        Ok(Some(out))
    }

    fn purge_hold_logs(&mut self) -> R<()> {
        if self.now - self.purged_at < PURGE_EVERY {
            return Ok(());
        }
        self.purged_at = self.now;
        let cutoff = paper::iso_us(self.now - HOLD_LOG_DAYS * 86_400 * SEC);
        self.tape.call("db.delete_many", json!(["paper_signal_logs", {"signal": "HOLD", "timestamp": {"$lt": cutoff}}]))?;
        Ok(())
    }

    // ── _check_signals ──────────────────────────────────────────────────────────────────────────────────────────

    /// The news cache: ForexFactory, else the local calendar; high impact only.
    fn news_events(&mut self) -> R<Vec<Value>> {
        self.clock(json!(["news"]))?;
        let now = self.now;
        if now - self.news.fetched_at > NEWS_TTL && now > self.news.retry_after {
            let high = |all: &Value| -> Vec<Value> {
                all.as_array().into_iter().flatten().filter(|e| e.get("impact").and_then(Value::as_str) == Some("High")).cloned().collect()
            };
            let mut fetched = false;
            let res = self.tape.call("http.get", json!([FF_URL]))?;
            if !raised(&res) && res["status"].as_i64() == Some(200) {
                self.news = NewsCache { events: high(&res["json"]), fetched_at: now, retry_after: 0 };
                fetched = true;
            }
            if !fetched {
                let res = self.tape.call("http.get", json!([LOCAL_URL]))?;
                if !raised(&res) && res["status"].as_i64() == Some(200) {
                    let all = res["json"].get("events").cloned().unwrap_or(json!([]));
                    self.news = NewsCache { events: high(&all), fetched_at: now, retry_after: 0 };
                    fetched = true;
                }
            }
            if !fetched {
                self.news.retry_after = now + 300 * SEC;
            }
        }
        Ok(self.news.events.clone())
    }

    fn check_signals(&mut self) -> R<()> {
        let res = self.find("paper_accounts", json!({}), json!({"_id": 0}), Value::Null)?;
        if raised(&res) {
            return Ok(()); // "Cannot load accounts"
        }
        let running: Vec<Value> = res.as_array().into_iter().flatten().filter(|a| truthy(a.get("is_running"))).cloned().collect();
        if running.is_empty() {
            return Ok(());
        }
        if let Some(b) = self.candles("USDJPY", 5, 5, 0)? {
            self.usdjpy = paper::usdjpy_rate(self.usdjpy, *b.close.last().unwrap());
        }
        let normalized = normalize_news(&self.news_events()?);
        let news: Vec<News> = normalized
            .iter()
            .filter_map(|e| {
                let (at_us, _) = paper::parse_iso(e["date"].as_str()?)?;
                Some(News { title: s(e, "title", "").to_string(), country: s(e, "country", "").to_string(), at_us })
            })
            .collect();
        let mut cache: Cache = HashMap::new();
        for account in &running {
            let account_id = s(account, "account_id", "").to_string();
            let default = s(account, "strategy", "").to_string();
            let symbols: Vec<String> = account.get("symbols").and_then(Value::as_array).into_iter().flatten().filter_map(|x| x.as_str().map(str::to_string)).collect();
            for symbol in symbols {
                let name = account.get("assignments").and_then(|a| a.get(&symbol)).and_then(Value::as_str).unwrap_or(&default).to_string();
                if base_name(&name) == "STATISTICAL_ARBITRAGE" {
                    continue; // PAPER_DISABLED_STRATEGIES
                }
                let a = Scan { account_id: account_id.clone(), name: name.clone(), symbol: symbol.clone(), timeframes: strategy_timeframes(&name) };
                self.scan(account, &a, &normalized, &news, &mut cache)?;
            }
        }
        Ok(())
    }

    /// One account and symbol of `_check_signals`.
    fn scan(&mut self, account: &Value, a: &Scan, normalized: &[Value], news: &[News], cache: &mut Cache) -> R<()> {
        let (account_id, name, symbol) = (a.account_id.as_str(), a.name.as_str(), a.symbol.as_str());
        let Some(m15) = self.runtime(cache, symbol, None)? else {
            let msg = format!(
                "No M15 candle data for {symbol}. Check: 1) symbol name matches MT5 exactly, 2) MT5 bridge is running, 3) symbol is in Market Watch."
            );
            return self.log(a, "HOLD", 0.0, 0.0, false, msg, None);
        };
        let key = (account_id.to_string(), name.to_string(), symbol.to_string());
        let mut bar_stamp = *m15.bars.t.last().unwrap();
        if research::is_m1(name) {
            let Some(m1) = self.runtime(cache, symbol, Some(Tf::M1))? else { return Ok(()) };
            bar_stamp = *m1.bars.t.last().unwrap();
        }
        if self.last_analyzed_bar.get(&key) == Some(&bar_stamp) {
            return Ok(());
        }
        self.last_analyzed_bar.insert(key.clone(), bar_stamp);
        let df = if research::is_long_m15(name) || name.starts_with("LAB_") {
            match self.research_m15(symbol, &m15.bars)? {
                Some(long) => long,
                None => {
                    self.last_analyzed_bar.remove(&key);
                    return Ok(());
                }
            }
        } else {
            m15.clone()
        };

        let mut strategy = match self.strategies.remove(&key) {
            Some(st) => st,
            None => strategies::create(name, symbol).ok_or(format!("{name}: no Rust strategy"))?,
        };
        // _build_strategy_runtime_kwargs
        self.clock(json!(["scan", account_id, symbol]))?;
        let tfs = strategy.frames();
        let mut frames: Vec<Option<Rc<Frame>>> = Vec::new();
        for &tf in tfs {
            frames.push(self.runtime(cache, symbol, Some(tf))?);
        }
        let others_tf = strategy.others();
        let mut others: Vec<(String, Option<Rc<Frame>>)> = Vec::new();
        if let Some((tf, names)) = &others_tf {
            for other in names {
                let m = self.runtime(cache, other, Some(*tf))?;
                others.push((other.clone(), m));
            }
        }
        let month = if base_name(name) == "MOMENTUM_CROSS_ASSET" {
            let doc = self.find_one("paper_momentum_rebalance", json!({"account_id": account_id, "symbol": symbol}))?;
            doc.get("last_rebalance_month").and_then(Value::as_str).map(str::to_string)
        } else {
            None
        };
        let lacks = |m: &Option<Rc<Frame>>, tf: Tf| m.as_ref().is_none_or(|f| f.bars.len() < mt5_tf(Some(tf)).2 - 1);
        let mut missing: Vec<String> = tfs.iter().zip(&frames).filter(|(tf, m)| lacks(m, **tf)).map(|(tf, _)| tf_name(*tf).to_string()).collect();
        if let Some((tf, _)) = &others_tf {
            missing.extend(others.iter().filter(|(_, m)| lacks(m, *tf)).map(|(o, _)| format!("{o} {}", tf_name(*tf))));
        }
        if !missing.is_empty() {
            self.strategies.insert(key.clone(), strategy);
            self.counts.missing += 1;
            self.last_analyzed_bar.remove(&key);
            return self.tape.expect(json!({"k": "missing", "symbol": symbol, "strategy": name, "missing": missing}));
        }

        let macro_news: &[News] = if base_name(name) == "MACRO_NEWS_SNIPER" { news } else { &[] };
        let shared = self.shared.entry(account_id.to_string()).or_default();
        let live = Live { now: self.now.div_euclid(SEC), news: macro_news, last_rebalance: month.as_deref(), shared };
        let view = View {
            m15: df.as_ref(),
            j: df.bars.len() - 1,
            frames: frames.iter().map(|m| full(m.as_ref().unwrap())).collect(),
            symbol,
            today: DateTime::from_timestamp_micros(self.now).unwrap().naive_utc().date(),
            others: others.iter().map(|(o, m)| (o.as_str(), full(m.as_ref().unwrap()))).collect(),
            live: Some(&live),
        };
        let signal = strategy.analyze(&view);
        let mut meta = Map::new();
        if signal.side.is_some() {
            let (be, exit_at) = strategy.signal_exits();
            if let Some(be) = be {
                meta.insert("breakeven_r".into(), num(be));
            }
            if let Some(t) = exit_at {
                meta.insert("exit_server_time".into(), json!(paper::iso_naive(t)));
            }
            if let Some(t) = strategy.entry_bar() {
                meta.insert("entry_bar".into(), json!(paper::iso_naive(t)));
            }
        }
        let h4 = tfs.iter().position(|&tf| tf == Tf::H4).map(|k| frames[k].clone().unwrap());
        self.strategies.insert(key, strategy);
        self.counts.answers += 1;
        let side = side_name(signal.side);
        self.tape.expect(json!({
            "k": "answer", "account": account_id, "symbol": symbol, "strategy": name, "bar": *df.bars.t.last().unwrap(),
            "signal": side, "confidence": num(signal.confidence), "entry": opt(signal.entry), "sl": opt(signal.stop_loss),
            "tp": opt(signal.take_profit), "meta": meta,
        }))?;

        let confidence = signal.confidence;
        let entry_price = signal.entry.filter(|&e| e != 0.0).unwrap_or(*df.bars.close.last().unwrap());
        if signal.side.is_none() {
            return self.log(a, "HOLD", confidence, entry_price, false, NO_SETUP.into(), None);
        }
        self.counts.buy_sell += 1;
        self.process_signal(account, a, &signal, side, confidence, entry_price, &meta, normalized, h4)
    }

    #[allow(clippy::too_many_arguments)]
    fn process_signal(
        &mut self,
        account: &Value,
        a: &Scan,
        signal: &Signal,
        side: &str,
        confidence: f64,
        entry_price: f64,
        meta: &Map<String, Value>,
        normalized: &[Value],
        h4: Option<Rc<Frame>>,
    ) -> R<()> {
        let (account_id, name, symbol) = (a.account_id.as_str(), a.name.as_str(), a.symbol.as_str());
        self.clock(json!(["gates", account_id, symbol]))?;
        let now_us = self.now;
        let Some(signal_entry) = signal.entry else { return Err(format!("{name}: a {side} without entry, Python raises")) };
        if !paper::validate_signal(side, confidence, signal_entry, signal.stop_loss, signal.take_profit) {
            let r = "Rejected: invalid signal (SL or TP missing or on the wrong side, or confidence under 40)".to_string();
            return self.log(a, side, confidence, entry_price, false, r, None);
        }
        let (regime_refusal, regime_mult) = paper::ai_regime_gate(account, symbol, side, now_us);
        if let Some(r) = regime_refusal {
            self.log(a, side, confidence, entry_price, false, r, None)?;
            return self.follow(a, signal, side, meta, "ai_regime", None);
        }
        if paper::market_closed(symbol, now_us) {
            return self.log(a, side, confidence, entry_price, false, format!("Rejected: market closed for {symbol}"), None);
        }
        if let Some(block) = paper::ftmo_entry_block(symbol, normalized, now_us) {
            self.log(a, side, confidence, entry_price, false, format!("Rejected: {block}"), None)?;
            return self.follow(a, signal, side, meta, "news", None);
        }
        let sig_key = (account_id.to_string(), name.to_string(), symbol.to_string(), side.to_string());
        if let Some(&done) = self.executed_at.get(&sig_key) {
            if self.now - done < DUPLICATE_WINDOW {
                let r = format!("Duplicate signal: executed {} s ago (live waits {} s)", (self.now - done) / SEC, DUPLICATE_WINDOW / SEC);
                return self.log(a, side, confidence, entry_price, false, r, None);
            }
        }
        let open = self.find("paper_positions", json!({"account_id": account_id}), json!({"_id": 0}), json!([["opened_at", -1]]))?;
        let held: Vec<&str> = open.as_array().into_iter().flatten().map(|p| s(p, "symbol", "")).collect();
        if held.contains(&symbol) {
            self.log(a, side, confidence, entry_price, false, format!("Position already open on {symbol} (DB check)"), None)?;
            return self.follow(a, signal, side, meta, "position_open", None);
        }
        if let Some(reason) = reports::position_rule(symbol, &held) {
            self.log(a, side, confidence, entry_price, false, format!("Rejected by the position rule: {reason}"), None)?;
            return self.follow(a, signal, side, meta, "position_rule", None);
        }
        let Some((bid, ask)) = self.get_tick(symbol, 3)? else {
            return self.log(a, side, confidence, entry_price, false, format!("Rejected: no live price for {symbol}"), None);
        };
        let actual = if side == "BUY" { ask } else { bid };
        let (sl, tp) = (signal.stop_loss.filter(|&x| x != 0.0).unwrap_or(0.0), signal.take_profit.filter(|&x| x != 0.0).unwrap_or(0.0));
        if let Some(r) = paper::fill_refusal(side, actual, sl, tp) {
            return self.log(a, side, confidence, actual, false, r, None);
        }
        let sent = self.tape.call("sentiment", json!([symbol, side, name]))?;
        if raised(&sent) {
            return Ok(()); // "trade bloqué par précaution", not logged
        }
        if sent["decision"] == "BLOCK" {
            let r = format!("Sentiment filter BLOCK: score={:+.2} ({})", f(&sent, "score"), s(&sent, "reason", ""));
            self.log(a, side, confidence, actual, false, r, None)?;
            return self.follow(a, signal, side, meta, "sentiment", Some((bid, ask)));
        }
        let multiplier = f(&sent, "volume_multiplier") * regime_mult;
        if let Some(r) = paper::cost_refusal(self.costs, symbol, actual, sl, bid, ask, now_us) {
            self.log(a, side, confidence, actual, false, r, None)?;
            return self.follow(a, signal, side, meta, "cost", Some((bid, ask)));
        }
        let hlc = h4.as_ref().map(|f| (&f.bars.high[..], &f.bars.low[..], &f.bars.close[..]));
        let volume = paper::calc_volume(account, symbol, signal_entry, actual, sl, hlc, self.usdjpy);
        if volume <= 0.0 {
            let r = "Rejected: minimum lot above the risk limit, or size unknown".to_string();
            return self.log(a, side, confidence, actual, false, r, None);
        }
        let volume = paper::sentiment_volume(volume, multiplier);

        // paper_engine.open_position
        let acc = self.find_one("paper_accounts", json!({"account_id": account_id}))?;
        if acc.is_null() {
            return self.log(a, side, confidence, entry_price, false, "Failed to open paper position".into(), None);
        }
        let ticket = self.next_ticket()?;
        self.clock(json!(["opened", account_id, symbol]))?;
        let sig_data = json!({
            "symbol": symbol, "action": side, "entry_price": num(actual), "stop_loss": num(sl), "take_profit": num(tp),
            "volume": num(volume), "strategy": name, "confidence": num(confidence), "signal_metadata": meta, "signal_reasons": [],
        });
        let (doc, balance) = paper::open_position(&acc, account_id, ticket, &sig_data, self.now);
        self.insert_one("paper_positions", &doc)?;
        self.update_one("paper_accounts", json!({"account_id": account_id}), json!({"balance": num(balance)}), false)?;
        self.counts.opened += 1;
        self.executed_at.insert((account_id.to_string(), name.to_string(), symbol.to_string(), side.to_string()), self.now);
        self.follow(a, signal, side, meta, "taken", Some((bid, ask)))?;
        let acc = self.find_one("paper_accounts", json!({"account_id": account_id}))?;
        let shown_balance = if acc.is_null() { 0.0 } else { acc.get("balance").and_then(Value::as_f64).unwrap_or(0.0) };
        self.telegram(open_notice(&doc, shown_balance))?;
        let rr = paper::rr_ratio(actual, sl, tp);
        let opened = Opened { sl, tp, rr, volume, meta: meta.clone() };
        self.log(a, side, confidence, actual, true, format!("Order opened | {NO_SETUP}"), Some(&opened))?;
        if base_name(name) == "MOMENTUM_CROSS_ASSET" {
            let d = DateTime::from_timestamp_micros(self.now).unwrap().naive_utc();
            self.update_one(
                "paper_momentum_rebalance",
                json!({"account_id": account_id, "symbol": symbol}),
                json!({"last_rebalance_month": format!("{}-{:02}", d.year(), d.month()), "updated_at": paper::iso_us(self.now)}),
                true,
            )?;
        }
        Ok(())
    }

    /// `_init_ticket_counter` once, then `_next_ticket`.
    fn next_ticket(&mut self) -> R<i64> {
        if self.ticket_counter.is_none() {
            let mut max_ticket = TICKET_OFFSET as f64;
            for c in ["paper_positions", "paper_trades"] {
                let res = self.tape.call("db.aggregate", json!([c, [{"$group": {"_id": null, "max_t": {"$max": "$ticket"}}}]]))?;
                for d in res.as_array().into_iter().flatten() {
                    if let Some(m) = d.get("max_t").and_then(Value::as_f64) {
                        if m != 0.0 && m >= TICKET_OFFSET as f64 && m > max_ticket {
                            max_ticket = m;
                        }
                    }
                }
            }
            self.ticket_counter = Some(((max_ticket - TICKET_OFFSET as f64) as i64).max(0));
        }
        let n = self.ticket_counter.unwrap() + 1;
        self.ticket_counter = Some(n);
        Ok(TICKET_OFFSET + n)
    }

    /// `_follow_signal`: the signal followed to its exit on M1 bars, taken or refused by a gate.
    fn follow(&mut self, a: &Scan, signal: &Signal, side: &str, meta: &Map<String, Value>, gate: &str, tick: Option<(f64, f64)>) -> R<()> {
        let key = (a.account_id.clone(), a.name.clone(), a.symbol.clone(), side.to_string(), gate.to_string());
        if self.followed_at.get(&key).is_some_and(|&last| self.now - last < DUPLICATE_WINDOW) {
            return Ok(());
        }
        let tick = match tick {
            Some(t) => Some(t),
            None => self.get_tick(&a.symbol, 1)?,
        };
        let Some((bid, ask)) = tick else { return Ok(()) };
        let buy = side == "BUY";
        let entry = if buy { ask } else { bid };
        let (stop, target) = (signal.stop_loss.unwrap_or(0.0), signal.take_profit.unwrap_or(0.0));
        if !paper::follow_levels_ok(buy, entry, stop, target) {
            return Ok(());
        }
        self.followed_at.insert(key, self.now);
        let kept: Map<String, Value> =
            ["breakeven_r", "exit_server_time"].iter().filter(|k| truthy(meta.get(**k))).map(|k| (k.to_string(), meta[*k].clone())).collect();
        let doc = json!({
            "account_id": a.account_id, "strategy": a.name, "symbol": a.symbol, "action": side, "gate": gate,
            "entry_price": num(entry), "stop_loss": num(stop), "initial_stop": num(stop), "take_profit": num(target),
            "spread": num(pyfloat::max(ask - bid, 0.0)), "signal_metadata": kept, "opened_at": paper::iso_us(self.now),
            "next_bar": paper::follow_next_bar(self.now), "closed_at": null,
        });
        self.counts.followed += 1;
        self.insert_one("paper_signal_outcomes", &doc)?;
        Ok(())
    }
}

/// The account and symbol being scanned, and its log's timeframes.
struct Scan {
    account_id: String,
    name: String,
    symbol: String,
    timeframes: Vec<&'static str>,
}

/// An opened trade's log fields.
struct Opened {
    sl: f64,
    tp: f64,
    rr: f64,
    volume: f64,
    meta: Map<String, Value>,
}

fn ticket_query(ticket: &Value, acct: &str) -> Value {
    if acct.is_empty() {
        json!({"ticket": ticket})
    } else {
        json!({"ticket": ticket, "account_id": acct})
    }
}

fn full(f: &Rc<Frame>) -> Window<'_> {
    Window { frame: f.as_ref(), start: 0, end: f.bars.len() }
}

/// `pos.get("signal_metadata") or {}`, then a key.
fn paper_meta<'a>(pos: &'a Value, k: &str) -> Option<&'a Value> {
    pos.get("signal_metadata").filter(|m| truthy(Some(m))).and_then(|m| m.get(k))
}

fn tail(b: &Bars, n: usize) -> Bars {
    let from = b.len() - n;
    Bars {
        t: b.t[from..].to_vec(),
        open: b.open[from..].to_vec(),
        high: b.high[from..].to_vec(),
        low: b.low[from..].to_vec(),
        close: b.close[from..].to_vec(),
        volume: b.volume[from..].to_vec(),
    }
}

/// `_normalize_news_events_for_strategies`: high-impact items as {title, country, impact, date (UTC ISO)}.
fn normalize_news(events: &[Value]) -> Vec<Value> {
    let mut out = Vec::new();
    for e in events {
        let impact = capitalize(e.get("impact").and_then(Value::as_str).unwrap_or(""));
        if impact != "High" {
            continue;
        }
        let raw = [e.get("date"), e.get("time")].into_iter().flatten().find(|v| truthy(Some(v)));
        let Some(raw) = raw.and_then(Value::as_str) else { continue };
        let date = match paper::parse_iso(&raw.replace('Z', "+00:00")) {
            Some((us, _)) => paper::iso_us(us),
            None => raw.to_string(),
        };
        let country = [e.get("country"), e.get("currency")].into_iter().flatten().find(|v| truthy(Some(v)));
        out.push(json!({
            "title": e.get("title").cloned().unwrap_or(json!("")),
            "country": country.and_then(Value::as_str).unwrap_or("").to_uppercase(),
            "impact": impact,
            "date": date,
        }));
    }
    out
}

/// `_send_paper_open_notification` of a position whose metadata holds no H4/M15 scores (paper's cut metadata).
fn open_notice(pos: &Value, balance: f64) -> String {
    let symbol = s(pos, "symbol", "?");
    let action = s(pos, "action", "?");
    let up = symbol.to_uppercase();
    let dp = if up.contains("JPY") { 3 } else if up.contains("XAU") { 2 } else { 5 };
    let (entry, sl, tp) = (f(pos, "entry_price"), f(pos, "stop_loss"), f(pos, "take_profit"));
    let sl_dist = (entry - sl).abs();
    let rr = if sl_dist != 0.0 { format!("1:{:.1}", (tp - entry).abs() / sl_dist) } else { "N/A".into() };
    let emoji = if action == "BUY" { "🟢" } else { "🔴" };
    format!(
        "<b>[PAPER] 🔵 TRADE OUVERT — {symbol}</b>\n📊 {emoji} {action} | {} lots | R:R {rr} | #{}\n📍 Entry: <code>{entry:.dp$}</code> | SL: <code>{sl:.dp$}</code> | TP: <code>{tp:.dp$}</code>\n🧠 H4: N/A | Conf: 0 | Opp: 0 (0%)\n📊 M15: Conf: 0 | Opp: 0 (0%)\n💰 Virtual Balance: <b>${balance:.2}</b>",
        pyfloat::repr(f(pos, "volume")),
        pos["ticket"],
    )
}

/// `_get_candles_long`'s join of its pages (newest first).
fn join_pages(pages: &[Bars]) -> Bars {
    // pd.concat(pages[::-1]).sort_index(), then keep="last" on repeated times. A bar formed between two requests
    // shifts the pages by one: the older page's newest bar is the newer page's oldest. The concat is then still
    // monotonic, so pandas keeps the order and the later copy. shortcut: pages out of order get a stable sort here
    // where pandas' quicksort is not stable; the copies of one closed bar are the same bar, so only differing
    // copies of one time could differ, which the bridge's paging never gave.
    let mut rows: Vec<(usize, usize)> = pages.iter().enumerate().rev().flat_map(|(k, p)| (0..p.len()).map(move |i| (k, i))).collect();
    rows.sort_by_key(|&(k, i)| pages[k].t[i]);
    let mut all = Bars::default();
    for (j, &(k, i)) in rows.iter().enumerate() {
        let p = &pages[k];
        if rows.get(j + 1).is_some_and(|&(k2, i2)| pages[k2].t[i2] == p.t[i]) {
            continue; // keep="last"
        }
        all.t.push(p.t[i]);
        all.open.push(p.open[i]);
        all.high.push(p.high[i]);
        all.low.push(p.low[i]);
        all.close.push(p.close[i]);
        all.volume.push(p.volume[i]);
    }
    all
}

#[cfg(test)]
mod join_tests {
    use super::*;

    fn page(t: &[i64], c: &[f64]) -> Bars {
        let mut b = Bars::default();
        for (&t, &c) in t.iter().zip(c) {
            b.t.push(t);
            b.open.push(c);
            b.high.push(c);
            b.low.push(c);
            b.close.push(c);
            b.volume.push(1.0);
        }
        b
    }

    #[test]
    fn a_bar_formed_between_two_pages_keeps_the_newer_copy() {
        // newest page first, as fetched; the older page's newest bar (3) is the newer page's oldest
        let all = join_pages(&[page(&[3, 4, 5], &[30.0, 4.0, 5.0]), page(&[1, 2, 3], &[1.0, 2.0, 3.0])]);
        assert_eq!(all.t, vec![1, 2, 3, 4, 5]);
        assert_eq!(all.close, vec![1.0, 2.0, 30.0, 4.0, 5.0]); // pandas: concat, no sort (monotonic), keep="last"
        let plain = join_pages(&[page(&[3, 4], &[3.0, 4.0]), page(&[1, 2], &[1.0, 2.0])]);
        assert_eq!(plain.t, vec![1, 2, 3, 4]);
    }
}

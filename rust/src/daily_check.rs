//! The daily consistency check: backend/trading/daily_check.py (`run` and what it calls: twin_report, _paper_lots,
//! risk_at_stop, risk_limit, lot_report, _runs, live_silences, _drift, slippage_report, summary, _telegram), with
//! api/routes/live_trading_routes.py `live_trade_rows`/`_live_trade_row` (each live order's MT5 deals) and
//! strategy_validation/forward_test.py `forward_report` (reports.rs) for the drift.
//!
//! It runs against a tape research/rust_port/py_daily.py records from the Python check: every Mongo read and write,
//! HTTP call (MT5 bridge, Telegram) and the lab and validation progress, in the order Python asked. The replay asks
//! the same in the same order, takes the recorded answers, and must store the same document and send the same
//! Telegram summary.
//!
//! Not ported: the 21:30 UTC scheduler, the running flag, logging, and _drift's error path (Python stores
//! `drift: not computed ({e!r})`, a Python exception's repr; reports::forward_report has no error to report).
//! shortcut: the edges are the tape's; a Mongo/HTTP client takes its place when this runs in the bot (owner's go).

use crate::costs::{self, CostData};
use crate::live::{same, Tape};
use crate::reports::{self, Registry, FORWARD_START};
use crate::{clock, paper, pyfloat};
use chrono::DateTime;
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};

type R<T> = Result<T, String>;

const COLLECTION: &str = "daily_checks";
const MINUTE: i64 = 60_000_000; // µs
const WINDOW: i64 = 24 * 60 * MINUTE;
const TWIN_GAP: i64 = 20 * MINUTE;
const RISK_SLACK: f64 = 1.10;
const MIN_GROSS: f64 = 5.0;
const STALE_VALIDATION: i64 = 26 * 60 * MINUTE;
const QUIET_MINUTES: i64 = 60;
const LIVE_DAYS: i64 = 7 * 24 * 60 * MINUTE;
const SLIPPAGE_MIN_ORDERS: u64 = 10;
const M15_MAX_RISK_PCT: f64 = 1.0; // config/risk_config.py
const M15_RISK_DRAWDOWN_PCT: f64 = 0.5;
/// paper_monitor.PAPER_DISABLED_STRATEGIES
const PAPER_DISABLED_STRATEGIES: &[&str] = &["STATISTICAL_ARBITRAGE"];
const LIVE_RUN_KEY: &str = "live_run"; // live_trading_engine.LIVE_RUN_KEY
const VALIDATION_RUN_KEY: &str = "validation_run"; // validation_engine.RUN_KEY
const LAB_RUN_KEY: &str = "lab_run"; // strategy_lab.job.RUN_KEY

// ── stored values read as Python reads them ─────────────────────────────────────────────────────────────────────

/// `doc.get(key)`: a stored null is None as a missing key is.
fn get<'a>(d: &'a Value, k: &str) -> Option<&'a Value> {
    d.get(k).filter(|v| !v.is_null())
}

/// `doc.get(key, default)`.
fn get_or<'a>(d: &'a Value, k: &str, default: &'a Value) -> Option<&'a Value> {
    match d.get(k) {
        None => Some(default),
        Some(v) => Some(v).filter(|v| !v.is_null()),
    }
}

/// `doc[key]`: Python raises on a missing key, the port stops.
fn key<'a>(d: &'a Value, k: &str) -> Option<&'a Value> {
    assert!(d.get(k).is_some(), "{k} missing in {d}");
    get(d, k)
}

/// Python's `==` of two stored values (None equal to None).
fn eq(a: Option<&Value>, b: Option<&Value>) -> bool {
    match (a, b) {
        (None, None) => true,
        (Some(x), Some(y)) => same(x, y),
        _ => false,
    }
}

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

/// A stored number (None stays None).
fn num(v: Option<&Value>) -> Option<f64> {
    v.map(|x| x.as_f64().unwrap_or_else(|| panic!("{x}: not a number")))
}

/// Python's `str()` of a stored value, as an f-string writes it.
fn pystr(v: Option<&Value>) -> String {
    match v {
        None | Some(Value::Null) => "None".into(),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) if n.is_f64() => pyfloat::repr(n.as_f64().unwrap()),
        Some(Value::Number(n)) => n.to_string(),
        Some(v) => panic!("{v}: str() of a list or dict not ported"),
    }
}

/// `str(x or "")`.
fn pystr_or_empty(v: Option<&Value>) -> String {
    if truthy(v) { pystr(v) } else { String::new() }
}

/// `s[:n]`: n characters.
fn cut(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `html.escape(s)` (quote=True).
fn escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&#x27;")
}

fn py_sum(xs: impl IntoIterator<Item = f64>) -> f64 {
    xs.into_iter().fold(0.0, |s, x| s + x)
}

// ── times ───────────────────────────────────────────────────────────────────────────────────────────────────────

/// A time as `_t` returns it: the instant (epoch µs) and the UTC offset it was written with (seconds), which
/// `_hm` and `isoformat` keep.
#[derive(Clone, Copy, Debug)]
struct T {
    us: i64,
    off: i64,
}

impl T {
    fn utc(us: i64) -> T {
        T { us, off: 0 }
    }

    fn plus(self, d: i64) -> T {
        T { us: self.us + d, off: self.off }
    }

    fn wall(self) -> DateTime<chrono::Utc> {
        DateTime::from_timestamp_micros(self.us + self.off * 1_000_000).expect("time in range")
    }

    /// `_hm`: day/month hours:minutes on the time's own clock.
    fn hm(self) -> String {
        self.wall().format("%d/%m %H:%M").to_string()
    }

    /// `datetime.isoformat()`.
    fn iso(self) -> String {
        let frac = self.us.rem_euclid(1_000_000);
        let frac = if frac == 0 { String::new() } else { format!(".{frac:06}") };
        let (sign, off) = if self.off < 0 { ('-', -self.off) } else { ('+', self.off) };
        format!("{}{frac}{sign}{:02}:{:02}", self.wall().format("%Y-%m-%dT%H:%M:%S"), off / 3600, off % 3600 / 60)
    }
}

/// `_t`: None for a missing or empty value or a text fromisoformat refuses; a naive time is UTC.
fn t(v: Option<&Value>) -> Option<T> {
    match v {
        None | Some(Value::Null) | Some(Value::Bool(false)) => None,
        Some(Value::String(s)) if s.is_empty() => None,
        Some(Value::String(s)) => {
            let s = s.replace('Z', "+00:00");
            let (us, aware) = paper::parse_iso(&s)?;
            let off = if aware {
                let n = s.len();
                let (h, m): (i64, i64) = (s[n - 5..n - 3].parse().ok()?, s[n - 2..].parse().ok()?);
                if s.as_bytes()[n - 6] == b'-' { -(h * 3600 + m * 60) } else { h * 3600 + m * 60 }
            } else {
                0
            };
            Some(T { us, off })
        }
        Some(v) => panic!("{v}: not a stored time"),
    }
}

/// `_hm` of a value that may not be a time: "?".
fn hm(t: Option<T>) -> String {
    t.map_or_else(|| "?".into(), T::hm)
}

/// `_near`: both times read and at most TWIN_GAP apart.
fn near(a: Option<&Value>, b: Option<&Value>) -> bool {
    matches!((t(a), t(b)), (Some(x), Some(y)) if (x.us - y.us).abs() <= TWIN_GAP)
}

/// `_open_minutes`: minutes of [start, end] when forex trades, in 15-minute steps.
fn open_minutes(start: i64, end: i64) -> i64 {
    let (mut n, mut t) = (0, start);
    while t < end {
        if !paper::market_closed("EURUSD", t) {
            n += 15;
        }
        t += 15 * MINUTE;
    }
    n
}

// ── twins ───────────────────────────────────────────────────────────────────────────────────────────────────────

/// `follows`: the account takes this strategy's signals on this symbol.
fn follows(a: &Value, strategy: Option<&Value>, symbol: Option<&Value>) -> bool {
    if truthy(a.get("assignments")) {
        return eq(symbol.and_then(Value::as_str).and_then(|s| get(&a["assignments"], s)), strategy);
    }
    eq(get(a, "strategy"), strategy)
        && symbol.is_some_and(|s| a.get("symbols").and_then(Value::as_array).is_some_and(|l| l.iter().any(|x| same(x, s))))
}

/// `_seen`: what the side without a twin logged closest to the other's entry.
fn seen(logs: &[&Value], at: Option<&Value>) -> String {
    let at = t(at).expect("entry time").us;
    let dist = |l: &Value| (t(get(l, "timestamp")).expect("log time").us - at).abs();
    let mut best = logs[0];
    for l in &logs[1..] {
        if dist(l) < dist(best) {
            best = l;
        }
    }
    format!("{} ({})", pystr(get(best, "signal")), cut(&pystr_or_empty(get(best, "reason")), 120))
}

fn twin_report(live_orders: &[&Value], live_logs: &[Value], paper_trades: &[Value], paper_logs: &[Value],
               accounts: &[Value], since: T) -> Value {
    let empty = json!("");
    let (mut matched, mut explained, mut unexplained) = (0u64, Vec::<String>::new(), Vec::<String>::new());
    for o in live_orders {
        let at = get(o, "timestamp");
        if t(at).is_none_or(|a| a.us < since.us) {
            continue;
        }
        let (s, x, side) = (get_or(o, "strategy", &empty), key(o, "symbol"), key(o, "action"));
        let label = format!("live {} {} {} {}", pystr(side), pystr(x), pystr(s), hm(t(at)));
        let followers: Vec<&Value> = accounts.iter().filter(|a| follows(a, s, x)).collect();
        let running: Vec<&Value> = followers.iter().copied().filter(|a| truthy(a.get("is_running"))).collect();
        if running.is_empty() {
            let why = if followers.is_empty() { "no paper account follows it" } else { "its paper account is stopped or paused" };
            explained.push(format!("{label}: {why}"));
            continue;
        }
        for a in running {
            let aid = key(a, "account_id");
            if paper_trades.iter().any(|p| {
                eq(get(p, "account_id"), aid) && eq(get(p, "symbol"), x) && eq(get(p, "action"), side) && near(get(p, "opened_at"), at)
            }) {
                matched += 1;
                continue;
            }
            let near_logs: Vec<&Value> = paper_logs
                .iter()
                .filter(|l| eq(get(l, "account_id"), aid) && eq(get(l, "symbol"), x) && near(get(l, "timestamp"), at))
                .collect();
            match near_logs.iter().find(|l| eq(get(l, "signal"), side) && !truthy(l.get("executed"))) {
                Some(r) => explained.push(format!("{label}, paper {}: {}", pystr(aid), pystr(get(r, "reason")))),
                None => unexplained.push(format!("{label}: paper {} {}", pystr(aid), if near_logs.is_empty() {
                    "logged nothing then".to_string()
                } else {
                    format!("saw {}", seen(&near_logs, at))
                })),
            }
        }
    }

    // the strategy's own account and the best one take the same signal
    let mut done: Vec<[Option<&Value>; 4]> = Vec::new();
    for p in paper_trades {
        let at = get(p, "opened_at");
        if t(at).is_none_or(|a| a.us < since.us) {
            continue;
        }
        let (s, x, side) = (get_or(p, "strategy", &empty), get(p, "symbol"), get(p, "action"));
        if done.iter().any(|d| eq(d[0], s) && eq(d[1], x) && eq(d[2], side) && near(d[3], at)) {
            continue;
        }
        done.push([s, x, side, at]);
        let near_logs: Vec<&Value> = live_logs
            .iter()
            .filter(|l| eq(get(l, "strategy_name"), s) && eq(get(l, "symbol"), x) && near(get(l, "timestamp"), at))
            .collect();
        if near_logs.is_empty() {
            continue; // live was not analysing this pair then: no twin to expect
        }
        if live_orders.iter().any(|o| {
            eq(get(o, "strategy"), s) && eq(get(o, "symbol"), x) && eq(get(o, "action"), side) && near(get(o, "timestamp"), at)
        }) {
            continue; // counted from the live side
        }
        let label = format!("paper {} {} {} {}", pystr(side), pystr(x), pystr(s), hm(t(at)));
        match near_logs.iter().find(|l| eq(get(l, "signal"), side) && !truthy(l.get("signal_executed"))) {
            Some(r) => explained.push(format!("{label}, live: {}", pystr(get(r, "reason")))),
            None => unexplained.push(format!("{label}: live saw {}", seen(&near_logs, at))),
        }
    }
    json!({"matched": matched, "explained": explained, "unexplained": unexplained})
}

// ── lots ────────────────────────────────────────────────────────────────────────────────────────────────────────

struct LotRow {
    label: String,
    entry: Option<f64>,
    exit: Option<f64>,
    stop: Option<f64>,
    gross: Option<f64>,
    commission: Option<f64>,
    limit: f64,
}

/// `risk_at_stop`: $ the trade would have lost at its first stop, from its own P&L per price unit, plus the
/// commission; None when the trade cannot tell it.
fn risk_at_stop(r: &LotRow) -> Option<f64> {
    let (Some(entry), Some(exit), Some(stop), Some(gross)) = (r.entry, r.exit, r.stop, r.gross) else { return None };
    if gross.abs() < MIN_GROSS || exit == entry || stop == entry {
        return None;
    }
    Some((gross / (exit - entry)).abs() * (entry - stop).abs() + r.commission.unwrap_or(0.0).abs())
}

/// `risk_limit`: min(risk %, 1 %) of min(balance, initial), 0.5 % in drawdown; without the balance, 1 % of initial.
fn risk_limit(risk_pct: Option<f64>, initial: f64, balance: Option<f64>) -> f64 {
    let mut pct = pyfloat::min(risk_pct.filter(|p| *p != 0.0).unwrap_or(M15_MAX_RISK_PCT), M15_MAX_RISK_PCT);
    let Some(balance) = balance else { return pct / 100.0 * initial };
    if balance < initial {
        pct = pyfloat::min(pct, M15_RISK_DRAWDOWN_PCT);
    }
    pct / 100.0 * pyfloat::min(balance, initial)
}

fn lot_report(rows: &[LotRow]) -> Value {
    let (mut checked, mut not_measurable, mut over) = (0u64, 0u64, Vec::<String>::new());
    for r in rows {
        let Some(risk) = risk_at_stop(r) else {
            not_measurable += 1;
            continue;
        };
        checked += 1;
        if risk > r.limit * RISK_SLACK {
            over.push(format!("{}: {risk:.0} $ at its stop, the rule allows {:.0} $", r.label, r.limit));
        }
    }
    json!({"checked": checked, "not_measurable": not_measurable, "over": over})
}

/// `_live_trade_row` of a closed position: opened, closed, entry, exit, gross, commission from its MT5 deals.
fn live_closed(deals: Option<&Vec<Value>>) -> Option<(T, T, Option<f64>, f64, f64, f64)> {
    let none = Vec::new();
    let deals = deals.unwrap_or(&none);
    let entry_in = |d: &Value, flags: &[f64]| num(get(d, "entry")).is_some_and(|e| flags.contains(&e));
    let ins: Vec<&Value> = deals.iter().filter(|d| entry_in(d, &[0.0])).collect();
    let outs: Vec<&Value> = deals.iter().filter(|d| entry_in(d, &[1.0, 3.0])).collect();
    // deal time: the server clock
    let at = |d: &Value| T::utc(clock::utc_from_server(num(key(d, "time")).expect("deal time").trunc() as i64) * 1_000_000);
    let first = ins.first()?;
    let opened = at(first);
    let f = |d: &Value, k: &str| num(key(d, k)).unwrap_or_else(|| panic!("deal {k} None"));
    let volume_out = py_sum(outs.iter().map(|d| f(d, "volume")));
    #[allow(clippy::neg_cmp_op_on_partial_ord)] // Python's `>=`: a NaN volume is not closed
    if outs.is_empty() || !(volume_out >= py_sum(ins.iter().map(|d| f(d, "volume"))) - 1e-9) {
        return None;
    }
    let exit = py_sum(outs.iter().map(|d| f(d, "price") * f(d, "volume"))) / volume_out;
    let gross = pyfloat::round(py_sum(deals.iter().map(|d| f(d, "profit"))), 2);
    let commission = pyfloat::round(py_sum(deals.iter().map(|d| f(d, "commission"))), 2);
    Some((opened, at(outs[outs.len() - 1]), num(get(first, "price")), exit, gross, commission))
}

// ── slippage ────────────────────────────────────────────────────────────────────────────────────────────────────

/// `slippage_report`: per symbol, means in R of the stop of the real slippage and spread against the validator's.
fn slippage_report(costs: &CostData, orders: &[Value]) -> (Value, Vec<String>, Vec<String>) {
    let mut rows: Vec<(String, u64, [f64; 4])> = Vec::new();
    for o in orders {
        let (fill, quote, stop) = (o.get("fill_price"), o.get("quote_price"), o.get("stop_loss"));
        let at = t(get(o, "timestamp"));
        if !truthy(fill) || !truthy(quote) || !truthy(stop) || at.is_none() || eq(fill, stop) {
            continue;
        }
        let (fill, quote, stop) = (num(fill).unwrap(), num(quote).unwrap(), num(stop).unwrap());
        let symbol = pystr(get_or(o, "symbol", &json!("")));
        let risk = (fill - stop).abs();
        let spec = costs::execution(&symbol);
        let sign = if pystr(get_or(o, "action", &json!(""))).to_uppercase() == "BUY" { 1.0 } else { -1.0 };
        let k = match rows.iter().position(|r| r.0 == symbol) {
            Some(k) => k,
            None => {
                rows.push((symbol.clone(), 0, [0.0; 4]));
                rows.len() - 1
            }
        };
        let hour = clock::hour(clock::server_time_us(at.unwrap().us).div_euclid(1_000_000));
        let r = &mut rows[k];
        r.1 += 1;
        r.2[0] += sign * (fill - quote) / risk;
        r.2[1] += spec.slippage_pips * spec.pip_size / 2.0 / risk;
        r.2[2] += num(get(o, "spread_at_send")).filter(|s| *s != 0.0).unwrap_or(0.0) / risk;
        r.2[3] += costs.spread_at(&symbol, hour) / risk;
    }
    for r in rows.iter_mut() {
        for x in r.2.iter_mut() {
            *x = pyfloat::round(*x / r.1 as f64, 4);
        }
    }
    let (mut alerts, mut info) = (Vec::new(), Vec::new());
    let mut sorted: Vec<&(String, u64, [f64; 4])> = rows.iter().collect();
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    for (symbol, orders, [slip, model_slip, spread, model_spread]) in sorted {
        let line = format!("{symbol}: {orders} orders, slippage {slip:+.3} R (backtest {model_slip:.3}), spread {spread:.3} R (backtest {model_spread:.3})");
        let worse = slip > model_slip || spread > model_spread;
        let text = format!("slippage: {line}{}", if worse { ": the backtest charges less" } else { "" });
        if worse && *orders >= SLIPPAGE_MIN_ORDERS { alerts.push(text) } else { info.push(text) }
    }
    let symbols: Map<String, Value> = rows
        .into_iter()
        .map(|(s, n, [a, b, c, d])| (s, json!({"orders": n, "slip_r": a, "model_slip_r": b, "spread_r": c, "model_spread_r": d})))
        .collect();
    (Value::Object(symbols), alerts, info)
}

/// `live_silences`: stretches of more than an hour of open market with no live log; an alert when live was on all
/// along, otherwise information.
fn live_silences(log_times: &[Option<T>], since: T, now: T, live_run: &Value) -> (Vec<String>, Vec<String>) {
    let on = truthy(live_run.get("running"));
    let changed = t(live_run.get("at")).unwrap_or(since);
    let mut logs: Vec<T> = log_times.iter().flatten().copied().collect();
    logs.sort_by_key(|t| t.us);
    let mut points = vec![since];
    points.extend(logs);
    if on {
        points.push(now);
    }
    let (mut alerts, mut info) = (Vec::new(), Vec::new());
    for w in points.windows(2) {
        let (a, b) = (w[0], w[1]);
        let minutes = open_minutes(a.us, b.us);
        if minutes <= QUIET_MINUTES {
            continue;
        }
        let text = format!("live analysed nothing from {} to {} UTC ({:.1} h of open market)", a.hm(), b.hm(), minutes as f64 / 60.0);
        if on && a.us >= changed.us - 15 * MINUTE {
            alerts.push(text);
        } else if on || b.us <= changed.us {
            info.push(text + ": live may have been stopped then");
        }
    }
    (alerts, info)
}

/// `summary`: the Telegram text of a check.
pub fn summary(doc: &Value) -> String {
    let alerts: Vec<&str> = doc["alerts"].as_array().unwrap().iter().map(|a| a.as_str().unwrap()).collect();
    let n = alerts.len();
    let head = if n > 0 { format!("{n} alert{}", if n > 1 { "s" } else { "" }) } else { "nothing abnormal".into() };
    let mut lines = vec![format!("🔎 <b>Daily check</b> {} UTC: {head}", hm(t(doc.get("at"))))];
    lines.extend(alerts.iter().take(12).map(|a| format!("⚠️ {}", escape(&cut(a, 300)))));
    if n > 12 {
        lines.push(format!("… {} more on the Dashboard", n - 12));
    }
    let (tw, lots) = (&doc["twins"], &doc["lots"]);
    let len = |v: &Value| v.as_array().unwrap().len();
    lines.push(format!(
        "Live/paper twins: {} matched, {} explained, {} unexplained. Lots: {} checked, {} over.",
        tw["matched"], len(&tw["explained"]), len(&tw["unexplained"]), lots["checked"], len(&lots["over"])
    ));
    lines.join("\n")
}

// ── the check ───────────────────────────────────────────────────────────────────────────────────────────────────

/// What the check reads from the settings and the strategy registry.
pub struct Setup<'a> {
    pub costs: &'a CostData,
    pub registry: &'a Registry,
    pub ftmo_initial_capital: f64,
    pub telegram_chat_id: Value,
}

struct Check<'a, 'b> {
    tape: &'b mut Tape,
    setup: &'b Setup<'a>,
    now: T,
    telegram_enabled: bool,
}

impl Check<'_, '_> {
    fn find(&mut self, c: &str, q: Value, f: Value, sort: Value) -> R<Vec<Value>> {
        match self.tape.call("find", json!({"c": c, "q": q, "f": f, "sort": sort}))? {
            Value::Array(docs) => Ok(docs),
            other => Err(format!("find {c}: {other} is not a list")),
        }
    }

    fn find_one(&mut self, c: &str, q: Value, f: Value, sort: Value) -> R<Option<Value>> {
        let doc = self.tape.call("find_one", json!({"c": c, "q": q, "f": f, "sort": sort}))?;
        Ok(Some(doc).filter(|d| !d.is_null()))
    }

    fn http(&mut self, method: &str, path: &str, body: Value) -> R<Value> {
        self.tape.call("http", json!({"method": method, "path": path, "json": body}))
    }

    /// The JSON body of a 200 answer, None for another status or a failed call.
    fn ok_json(answer: &Value) -> Option<&Value> {
        Some(answer).filter(|a| a.get("raise").is_none() && a["status"] == 200).map(|a| &a["json"])
    }

    /// `run_state.load`.
    fn run_state(&mut self, k: &str) -> R<Option<Value>> {
        Ok(self.find_one("user_settings", json!({"key": k}), Value::Null, Value::Null)?.and_then(|d| get(&d, "value").cloned()))
    }

    fn run(&mut self, notify: bool) -> R<Value> {
        let now = self.now;
        let since = now.plus(-WINDOW);
        let early = since.plus(-TWIN_GAP).iso();
        let prev = self.find_one(COLLECTION, json!({}), json!({"_id": 0}), json!([["at", -1]]))?.unwrap_or(json!({}));
        let mut accounts = self.find("paper_accounts", json!({}), json!({
            "_id": 0, "account_id": 1, "strategy": 1, "symbols": 1, "is_running": 1, "assignments": 1,
            "initial_balance": 1, "balance": 1, "risk_pct": 1}), Value::Null)?;
        let empty = json!("");
        let paused: Vec<String> = accounts
            .iter()
            .filter(|a| {
                truthy(a.get("is_running")) && !truthy(a.get("assignments")) && {
                    let s = pystr(get_or(a, "strategy", &empty));
                    PAPER_DISABLED_STRATEGIES.contains(&s.split("__").next().unwrap().split("_CHALOM_").next().unwrap())
                }
            })
            .map(|a| pystr(key(a, "account_id")))
            .collect();
        for a in accounts.iter_mut() {
            if paused.contains(&pystr(key(a, "account_id"))) {
                a["is_running"] = json!(false); // paper_monitor skips its strategy whatever the account says
            }
        }
        let live_run = self
            .find_one("user_settings", json!({"key": LIVE_RUN_KEY}), Value::Null, Value::Null)?
            .and_then(|d| get(&d, "value").cloned())
            .filter(|v| truthy(Some(v)))
            .unwrap_or(json!({}));
        let orders = self.find("executed_trades", json!({"ticket": {"$exists": true}, "timestamp": {"$gte": now.plus(-LIVE_DAYS).iso()}}),
                               json!({"_id": 0, "ai_analysis": 0}), Value::Null)?;
        let live_logs = self.find("signal_logs", json!({"timestamp": {"$gte": early}}), json!({
            "_id": 0, "strategy_name": 1, "symbol": 1, "signal": 1, "signal_executed": 1, "reason": 1, "timestamp": 1}), Value::Null)?;
        let fields = json!({"_id": 0, "account_id": 1, "strategy": 1, "symbol": 1, "action": 1, "opened_at": 1});
        let mut paper = self.find("paper_trades", json!({"opened_at": {"$gte": early}}), fields.clone(), Value::Null)?;
        paper.extend(self.find("paper_positions", json!({"opened_at": {"$gte": early}}), fields, Value::Null)?);
        let mut paper_logs = Vec::new();
        for o in &orders {
            // the paper logs around each live order, account by account
            let Some(at) = t(get(o, "timestamp")).filter(|a| a.us >= since.us) else { continue };
            for a in &accounts {
                if truthy(a.get("is_running")) && follows(a, get_or(o, "strategy", &empty), key(o, "symbol")) {
                    paper_logs.extend(self.find("paper_signal_logs", json!({
                        "account_id": a["account_id"], "symbol": o["symbol"],
                        "timestamp": {"$gte": at.plus(-TWIN_GAP).iso(), "$lte": at.plus(TWIN_GAP).iso()}}), json!({
                        "_id": 0, "account_id": 1, "symbol": 1, "signal": 1, "executed": 1, "reason": 1, "timestamp": 1}), Value::Null)?);
                }
            }
        }
        // `o.get("timestamp", "") >= early`: a text comparison
        let recent: Vec<&Value> = orders.iter().filter(|o| pystr(get_or(o, "timestamp", &empty)).as_str() >= early.as_str()).collect();
        let twins = twin_report(&recent, &live_logs, &paper, &paper_logs, &accounts, since);

        let health = self.http("GET", "bridge/health", Value::Null)?;
        let bridge = Self::ok_json(&health).filter(|j| !j.is_null()).cloned();
        let mut lot_rows = self.paper_lots(&accounts, since)?;
        let live_lots_read = truthy(bridge.as_ref());
        if live_lots_read {
            for o in &orders {
                let answer = self.http("POST", "bridge/mt5/history_deals", json!({"position_ticket": key(o, "ticket")}))?;
                let deals = Self::ok_json(&answer).and_then(|j| j.get("deals")).and_then(Value::as_array);
                let Some((opened, closed, entry, exit, gross, commission)) = live_closed(deals) else { continue };
                if closed.us >= since.us {
                    // shortcut (Python's): live is held to the 1 % cap, its 0.5 % drawdown step is not rebuilt
                    lot_rows.push(LotRow {
                        label: format!("live {} {} {} lot {} #{}", pystr(key(o, "action")), pystr(key(o, "symbol")),
                                       pystr(get(o, "volume")), opened.hm(), pystr(key(o, "ticket"))),
                        entry,
                        exit: Some(exit),
                        stop: num(get(o, "stop_loss")),
                        gross: Some(gross),
                        commission: Some(commission),
                        limit: risk_limit(Some(M15_MAX_RISK_PCT), self.setup.ftmo_initial_capital, None),
                    });
                }
            }
        }
        let lots = lot_report(&lot_rows);

        let (run_alerts, run_info, run_state) = self.runs(&prev, &accounts, &live_run, bridge.as_ref())?;
        let log_times: Vec<Option<T>> = live_logs.iter().filter(|l| truthy(l.get("timestamp"))).map(|l| t(get(l, "timestamp"))).collect();
        let (silence_alerts, silence_info) = live_silences(&log_times, since, now, &live_run);
        let (flagged, drift_alerts, drift_info) = self.drift(&prev)?;
        let (slippage, slip_alerts, slip_info) = slippage_report(self.setup.costs, &orders);

        let mut alerts: Vec<String> = twins["unexplained"].as_array().unwrap().iter().map(|u| format!("twin: {}", u.as_str().unwrap())).collect();
        alerts.extend(lots["over"].as_array().unwrap().iter().map(|o| format!("lot: {}", o.as_str().unwrap())));
        alerts.extend(run_alerts.into_iter().chain(silence_alerts).chain(drift_alerts).chain(slip_alerts));
        let mut info: Vec<String> = run_info.into_iter().chain(silence_info).chain(drift_info).chain(slip_info).collect();
        if !paused.is_empty() {
            info.push(format!("paper: {} is marked running but its strategy is paused in paper_monitor", paused.join(", ")));
        }
        if !live_lots_read {
            info.push("live lots not checked: MT5 bridge unreachable".into());
        }
        let mut doc = json!({"at": now.iso(), "since": since.iso(), "alerts": alerts, "info": info, "twins": twins,
                             "lots": lots, "runs": run_state, "drift": flagged, "slippage": slippage, "notified": false});
        if notify {
            doc["notified"] = json!(self.telegram(&summary(&doc))?);
        }
        self.tape.call("insert_one", json!({"c": COLLECTION, "doc": doc}))?;
        Ok(doc)
    }

    /// `_paper_lots`: each paper trade closed in the window with the risk its account's rule allowed then.
    fn paper_lots(&mut self, accounts: &[Value], since: T) -> R<Vec<LotRow>> {
        let closed = self.find("paper_trades", json!({"closed_at": {"$gte": since.iso()}}), json!({
            "_id": 0, "account_id": 1, "symbol": 1, "strategy": 1, "action": 1, "volume": 1, "entry_price": 1,
            "exit_price": 1, "initial_stop": 1, "stop_loss": 1, "gross_profit": 1, "commission": 1, "opened_at": 1}), Value::Null)?;
        let id = |d: &Value| pystr(key(d, "account_id"));
        let by_id: HashMap<String, &Value> = accounts.iter().map(|a| (id(a), a)).collect();
        let mut ids: Vec<String> = Vec::new();
        for c in &closed {
            if !ids.contains(&id(c)) {
                ids.push(id(c));
            }
        }
        // a set in Python: its order follows the string hash seed, the tape marks these reads unordered
        let calls: Vec<Value> = ids
            .iter()
            .map(|aid| json!({"c": "paper_trades", "q": {"account_id": aid}, "f": {"_id": 0, "profit": 1, "closed_at": 1}, "sort": null}))
            .collect();
        let answers = self.tape.call_set("find", &calls)?;
        let history: HashMap<&str, &Vec<Value>> =
            ids.iter().map(String::as_str).zip(answers.iter().map(|a| a.as_array().expect("history list"))).collect();
        let none = json!({});
        let mut rows = Vec::new();
        for c in &closed {
            let a = by_id.get(&id(c)).copied().unwrap_or(&none);
            let initial = num(get(a, "initial_balance")).filter(|x| *x != 0.0).unwrap_or(10_000.0);
            let past = history[id(c).as_str()];
            let profit = |p: &Value| num(get(p, "profit")).filter(|x| *x != 0.0).unwrap_or(0.0);
            let mut balance = None;
            // the balance before the trade, rebuilt from the closed trades; trusted when it lands on today's
            if (initial + py_sum(past.iter().map(profit)) - num(get(a, "balance")).filter(|x| *x != 0.0).unwrap_or(0.0)).abs() < 50.0 {
                let mut b = initial
                    + py_sum(past.iter().filter(|p| {
                        t(get(p, "closed_at")).is_some_and(|closed| closed.us < t(key(c, "opened_at")).expect("opened_at").us)
                    }).map(profit));
                if (b - initial).abs() < 10.0 {
                    b = initial; // within the rebuild's few $ of the 0.5 % line: the lenient side
                }
                balance = Some(b);
            }
            let stop = if truthy(c.get("initial_stop")) { get(c, "initial_stop") } else { get(c, "stop_loss") };
            rows.push(LotRow {
                label: format!("paper {} {} {} {} lot {}", pystr(key(c, "account_id")), pystr(key(c, "action")),
                               pystr(key(c, "symbol")), pystr(get(c, "volume")), hm(t(key(c, "opened_at")))),
                entry: num(get(c, "entry_price")),
                exit: num(get(c, "exit_price")),
                stop: num(stop),
                gross: num(get(c, "gross_profit")),
                commission: num(get(c, "commission")),
                limit: risk_limit(num(get(a, "risk_pct")), initial, balance),
            });
        }
        Ok(rows)
    }

    /// `_runs`: nightly validation, cut runs, the tuning, paper accounts logging, the bridge.
    fn runs(&mut self, prev: &Value, accounts: &[Value], live_run: &Value, bridge: Option<&Value>) -> R<(Vec<String>, Vec<String>, Value)> {
        let now = self.now;
        let (mut alerts, mut info) = (Vec::new(), Vec::new());
        let validating = truthy(self.tape.call("validation_progress", json!({}))?.get("running"));
        let last = self.find_one("strategy_validations", json!({}), json!({"_id": 0, "validated_at": 1}), json!([["validated_at", -1]]))?;
        let last_at = last.as_ref().and_then(|d| t(get(d, "validated_at")));
        if validating {
            info.push("validation: running".to_string());
        } else if last_at.is_none_or(|l| now.us - l.us > STALE_VALIDATION) {
            alerts.push(format!("validation: nothing saved since {}, the nightly run did not run", hm(last_at)));
        }
        let stale = now.plus(-STALE_VALIDATION);
        let failed = self.find("strategy_validations", json!({"validated_at": {"$gte": stale.iso()}, "error": {"$nin": [null, ""]}}),
                               json!({"_id": 0, "strategy_name": 1, "symbol": 1, "error": 1}), Value::Null)?;
        if !failed.is_empty() {
            let list: Vec<String> = failed
                .iter()
                .take(5)
                .map(|d| format!("{} {}: {}", pystr(get(d, "strategy_name")), pystr(get(d, "symbol")), cut(&pystr(get(d, "error")), 60)))
                .collect();
            alerts.push(format!("validation: {} tests failed since {}: {}", failed.len(), stale.hm(), list.join("; ")));
        }
        if truthy(self.run_state(VALIDATION_RUN_KEY)?.as_ref()) && !validating {
            alerts.push("validation: a run was cut by a restart and has not resumed".into());
        }

        let lab = self.tape.call("lab_progress", json!({}))?;
        let lab_running = truthy(lab.get("running"));
        if truthy(self.run_state(LAB_RUN_KEY)?.as_ref()) && !lab_running {
            alerts.push("strategy lab: a run was cut by a restart and has not resumed".into());
        }
        let sims = get(&lab, "simulations_total");
        let empty = json!({});
        let prev_runs = get(prev, "runs").filter(|r| truthy(Some(r))).unwrap_or(&empty);
        if lab_running && eq(get(&lab, "kind"), Some(&json!("tune"))) {
            let zero = json!(0);
            info.push(format!("tuning: {}/{} searches, {} settings saved in all", pystr(get_or(&lab, "done", &zero)),
                              pystr(get_or(&lab, "total", &zero)), pystr(sims)));
            if truthy(prev_runs.get("lab_running")) && eq(get(prev_runs, "lab_simulations"), sims) {
                alerts.push(format!("strategy lab: the tuning saved no setting since the last check ({} in all)", pystr(sims)));
            }
        }
        let text = |v: &Value| v.as_str().unwrap_or_else(|| panic!("{v}: a lab error not a text")).to_string();
        let list = |v: Option<&Value>| -> Vec<String> {
            if truthy(v) { v.unwrap().as_array().expect("errors list").iter().map(text).collect() } else { Vec::new() }
        };
        let old: HashSet<String> = list(prev_runs.get("lab_errors")).into_iter().collect();
        let errors = list(lab.get("errors"));
        let new_errors: Vec<&String> = errors.iter().filter(|e| !old.contains(*e)).collect();
        if !new_errors.is_empty() {
            let shown: Vec<String> = new_errors.iter().take(3).map(|e| cut(e, 80)).collect();
            alerts.push(format!("strategy lab: {} new errors: {}", new_errors.len(), shown.join("; ")));
        }

        let running: Vec<&Value> = accounts.iter().filter(|a| truthy(a.get("is_running"))).collect();
        let mut quiet = Vec::new();
        for a in &running {
            let last_log = self.find_one("paper_signal_logs", json!({"account_id": a["account_id"]}), json!({"_id": 0, "timestamp": 1}),
                                         json!([["timestamp", -1]]))?;
            let last_log_at = last_log.as_ref().and_then(|d| t(get(d, "timestamp")));
            if last_log_at.is_none_or(|l| open_minutes(l.us, now.us) > QUIET_MINUTES) {
                quiet.push(pystr(key(a, "account_id")));
            }
        }
        if !quiet.is_empty() {
            alerts.push(format!("paper: {} of {} running accounts logged nothing for over an hour of open market: {}",
                                quiet.len(), running.len(), quiet.iter().take(6).cloned().collect::<Vec<_>>().join(", ")));
        }
        let live_on = truthy(live_run.get("running"));
        match bridge {
            None => {
                if !running.is_empty() || live_on {
                    alerts.push("MT5 bridge unreachable: paper and live get no prices".into());
                }
            }
            Some(b) => {
                if !truthy(b.get("mt5_connected")) || b.get("mt5_terminal") == Some(&json!(false)) {
                    alerts.push("MT5 bridge up but MT5 not connected".into());
                }
            }
        }
        info.push(format!("live: {} since {}", if live_on { "on" } else { "stopped" }, hm(t(live_run.get("at")))));
        let kept: Vec<String> = errors.iter().skip(errors.len().saturating_sub(50)).cloned().collect();
        let state = json!({"lab_running": lab_running, "lab_simulations": sims, "lab_errors": kept});
        Ok((alerts, info, state))
    }

    /// `_drift`: strategies whose paper runs worse or better than the backtest of their pairs; newly flagged alert.
    fn drift(&mut self, prev: &Value) -> R<(Value, Vec<String>, Vec<String>)> {
        let accounts = self.find("paper_accounts", json!({}), json!({"strategy": 1, "initial_balance": 1, "account_id": 1, "assignments": 1}), Value::Null)?;
        let trades = self.find("paper_trades", json!({"opened_at": {"$gte": FORWARD_START}}),
                               json!({"strategy": 1, "symbol": 1, "profit": 1, "closed_at": 1, "account_id": 1}), json!([["closed_at", 1]]))?;
        let validations = self.find("strategy_validations", json!({"controls.return_per_trade": {"$exists": true}}),
                                    json!({"strategy_name": 1, "symbol": 1, "validated_at": 1, "controls.return_per_trade": 1}), Value::Null)?;
        let followed = self.find("paper_signal_outcomes", json!({}), json!({"gate": 1, "closed_at": 1, "r": 1, "_id": 0}), Value::Null)?;
        let excursions = self.find("trade_excursions", json!({}),
                                   json!({"source": 1, "strategy": 1, "mae_r": 1, "mfe_r": 1, "r": 1, "account_id": 1, "_id": 0}), Value::Null)?;
        let report = reports::forward_report(&accounts, &trades, &validations, &followed, &excursions, self.setup.registry, self.now.us);
        let mut flagged: Vec<(String, Value, Value)> = Vec::new();
        for r in report["strategies"].as_array().unwrap() {
            let status = r.get("drift").filter(|d| truthy(Some(d))).and_then(|d| get(d, "status"));
            if status.is_some_and(|s| s == "worse" || s == "better") {
                let z = get(&r["drift"], "z").cloned().unwrap_or(Value::Null);
                flagged.push((pystr(get(r, "strategy")), status.unwrap().clone(), z));
            }
        }
        let empty = json!({});
        let before = get(prev, "drift").filter(|d| truthy(Some(d))).unwrap_or(&empty);
        let alerts = flagged
            .iter()
            .filter(|(name, status, _)| !eq(get(before, name).filter(|b| truthy(Some(b))).and_then(|b| get(b, "status")), Some(status)))
            .map(|(name, status, z)| format!("drift: {name} paper now runs {} than the backtest of its pairs (z {})", pystr(Some(status)), pystr(Some(z))))
            .collect();
        let mut sorted: Vec<&(String, Value, Value)> = flagged.iter().collect();
        sorted.sort_by(|a, b| a.0.cmp(&b.0));
        let info = if flagged.is_empty() {
            Vec::new()
        } else {
            let names: Vec<String> = sorted.iter().map(|(n, s, _)| format!("{n} {}", pystr(Some(s)))).collect();
            vec![format!("drift flagged on {} strategies: {}", flagged.len(), names.join(", "))]
        };
        let doc: Map<String, Value> = flagged.into_iter().map(|(n, s, z)| (n, json!({"status": s, "z": z}))).collect();
        Ok((Value::Object(doc), alerts, info))
    }

    /// `_telegram`: sent when the settings hold a token and a chat; True on a 200.
    fn telegram(&mut self, text: &str) -> R<bool> {
        if !self.telegram_enabled {
            return Ok(false);
        }
        let answer = self.http("POST", "telegram/sendMessage", json!({
            "chat_id": self.setup.telegram_chat_id, "text": cut(text, 4000), "parse_mode": "HTML", "disable_web_page_preview": true}))?;
        Ok(Self::ok_json(&answer).is_some())
    }
}

/// Replays a tape of py_daily.py: each case is one check of the Python's, at its time, with its settings.
/// The number of cases replayed, or the first difference.
pub fn replay(tape: &mut Tape, setup: &Setup) -> R<usize> {
    let mut cases = 0;
    while let Some(case) = tape.next_event()? {
        if case["k"] != "case" {
            return Err(format!("a case expected, the tape has {case}"));
        }
        let name = case["name"].as_str().unwrap().to_string();
        let now = t(case.get("now")).ok_or("case time")?;
        let mut check = Check { tape: &mut *tape, setup, now: T::utc(now.us), telegram_enabled: case["telegram_enabled"] == true };
        let doc = check.run(case["notify"] == true).map_err(|e| format!("case {cases} ({name}): {e}"))?;
        tape.expect(json!({"k": "doc", "doc": doc, "summary": summary(&doc)})).map_err(|e| format!("case {cases} ({name}): {e}"))?;
        cases += 1;
    }
    Ok(cases)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_as_python_writes_them() {
        // datetime.fromisoformat(...).isoformat() and strftime("%d/%m %H:%M"), computed with Python 3.11
        let x = t(Some(&json!("2026-12-04T16:00:00.1+01:00"))).unwrap();
        assert_eq!((x.iso(), x.hm()), ("2026-12-04T16:00:00.100000+01:00".to_string(), "04/12 16:00".to_string()));
        let y = t(Some(&json!("2026-12-04T15:00:00.1Z"))).unwrap();
        assert_eq!(y.us, x.us);
        assert_eq!(t(Some(&json!("2026-12-04T15:00:00"))).unwrap().iso(), "2026-12-04T15:00:00+00:00");
        assert!(t(Some(&json!("nonsense"))).is_none() && t(Some(&json!(""))).is_none());
        assert_eq!(x.plus(-TWIN_GAP).iso(), "2026-12-04T15:40:00.100000+01:00");
    }

    #[test]
    fn fixed_formats_round_half_to_even_like_python() {
        // f"{x:.1f}", f"{x:.0f}", f"{x:+.3f}" in Python 3.11
        assert_eq!(format!("{:.1}", 1.25), "1.2");
        assert_eq!(format!("{:.1}", 1.75), "1.8");
        assert_eq!(format!("{:.0}", 100.5), "100");
        assert_eq!(format!("{:.0}", 101.5), "102");
        assert_eq!(format!("{:+.3}", -0.0004), "-0.000");
        assert_eq!(format!("{:+.3}", 0.0), "+0.000");
        assert_eq!(format!("{:+.3}", 0.0125), "+0.013"); // 0.0125 is 0.01250000000000000069 in binary
    }

    #[test]
    fn risk_rule() {
        assert_eq!(risk_limit(None, 10_000.0, None), 100.0);
        assert_eq!(risk_limit(Some(2.0), 10_000.0, Some(9_000.0)), 45.0);
        assert_eq!(risk_limit(Some(0.25), 10_000.0, Some(12_000.0)), 25.0);
        let row = LotRow { label: String::new(), entry: Some(1.1), exit: Some(1.2), stop: Some(1.05), gross: Some(200.0), commission: Some(-7.0), limit: 0.0 };
        assert!((risk_at_stop(&row).unwrap() - 107.0).abs() < 1e-9);
    }
}

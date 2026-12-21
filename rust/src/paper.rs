//! Paper trading's computing core, line for line (research/rust_port/py_paper.py checks it against Python):
//! backend/paper_trading/paper_engine.py (symbol specs, P&L, open, close, unrealised P&L, account statistics) and the
//! pure parts of paper_monitor.py (lot, entry gates, exits, the M1 gap replay, followed signals, MAE/MFE rows).
//! The 15 s asyncio loop, MongoDB, the bridge (candles, ticks), the news feed, FinBERT, the ticket counter and
//! Telegram stay in Python: running them from Rust needs new crates (database, HTTP, async) and the owner's go.
//!
//! Instants are epoch microseconds (`_us`, UTC); bar times are seconds of the naive server clock, as in data.rs.
//! Stored documents are serde_json Values, read as Python reads them; a value Python would raise on stops here.

use crate::clock;
use crate::costs::{commission_per_lot, CostData, MAX_COST_SHARE_OF_STOP};
use crate::data::Bars;
use crate::indicators::{com_from_alpha, rolling_mean, rsi, true_range};
use crate::pyfloat;
use crate::sizing;
use chrono::{DateTime, NaiveDateTime, Timelike};
use serde_json::{json, Map, Value};
use std::ops::Range;

// ── Times ───────────────────────────────────────────────────────────────────────────────────────────────────────

/// `datetime.fromisoformat(s)` of the forms the bot stores: date, `T` or space, hours and minutes, optional seconds
/// and fraction, optional `Z` or ±HH:MM. (epoch microseconds, aware); a naive time is read as UTC by the caller.
/// shortcut: Python 3.11 also reads ±HHMM offsets and week dates; none is stored, add them if one ever is.
pub fn parse_iso(s: &str) -> Option<(i64, bool)> {
    let (body, offset) = if let Some(b) = s.strip_suffix('Z') {
        (b, Some(0))
    } else if s.len() > 6 && matches!(&s.as_bytes()[s.len() - 6], b'+' | b'-') && s.as_bytes()[s.len() - 3] == b':' {
        let (b, off) = s.split_at(s.len() - 6);
        let (h, m): (i64, i64) = (off[1..3].parse().ok()?, off[4..6].parse().ok()?);
        (b, Some(if off.starts_with('-') { -1 } else { 1 } * (h * 3600 + m * 60)))
    } else {
        (s, None)
    };
    let naive = ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"]
        .iter()
        .find_map(|f| NaiveDateTime::parse_from_str(body, f).ok())
        .or_else(|| chrono::NaiveDate::parse_from_str(body, "%Y-%m-%d").ok().map(|d| d.and_hms_opt(0, 0, 0).unwrap()))?;
    let us = naive.and_utc().timestamp_micros();
    Some((us - offset.unwrap_or(0) * 1_000_000, offset.is_some()))
}

/// `fromisoformat` of a stored instant, naive read as UTC (the container's local zone); panics where Python raises.
fn instant(s: &str) -> i64 {
    parse_iso(s).unwrap_or_else(|| panic!("{s}: not an ISO time")).0
}

/// `datetime.isoformat()` of an aware UTC instant.
pub fn iso_us(us: i64) -> String {
    let t = DateTime::from_timestamp_micros(us).expect("time in range");
    let frac = if us.rem_euclid(1_000_000) == 0 { String::new() } else { format!(".{:06}", us.rem_euclid(1_000_000)) };
    format!("{}{frac}+00:00", t.format("%Y-%m-%dT%H:%M:%S"))
}

/// `pd.Timestamp(...).isoformat()` of a naive server-clock time in whole seconds.
pub fn iso_naive(t: i64) -> String {
    clock::naive(t).format("%Y-%m-%dT%H:%M:%S").to_string()
}

/// `server_time(x).replace(second=0, microsecond=0)` (or `.floor("min")`), in server seconds.
fn server_minute(utc_us: i64) -> i64 {
    let s = clock::server_time_us(utc_us).div_euclid(1_000_000);
    s - s.rem_euclid(60)
}

// ── Stored values ───────────────────────────────────────────────────────────────────────────────────────────────

/// `float(doc.get(key, default))`.
fn num(doc: &Value, key: &str, default: f64) -> f64 {
    match doc.get(key) {
        None => default,
        Some(v) => v.as_f64().unwrap_or_else(|| panic!("{key}: {v} is not a number")),
    }
}

/// `float(doc.get(key) or 0.0)`.
fn num_or_zero(doc: &Value, key: &str) -> f64 {
    match doc.get(key) {
        None | Some(Value::Null) => 0.0,
        Some(v) => v.as_f64().unwrap_or_else(|| panic!("{key}: {v} is not a number")),
    }
}

/// Python's truth value of a stored value (missing is None).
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

fn text<'a>(doc: &'a Value, key: &str, default: &'a str) -> &'a str {
    match doc.get(key) {
        None => default,
        Some(v) => v.as_str().unwrap_or_else(|| panic!("{key}: {v} is not a string")),
    }
}

fn buying(doc: &Value) -> bool {
    text(doc, "action", "BUY").to_uppercase() == "BUY"
}

/// `pos.get("signal_metadata") or {}`, then a key of it.
fn meta<'a>(doc: &'a Value, key: &str) -> Option<&'a Value> {
    doc.get("signal_metadata").filter(|m| truthy(Some(m))).and_then(|m| m.get(key))
}

/// Builtin `sum` (Python 3.11: left to right from 0).
fn py_sum(xs: impl IntoIterator<Item = f64>) -> f64 {
    xs.into_iter().fold(0.0, |s, x| s + x)
}

// ── paper_engine: specs and P&L ─────────────────────────────────────────────────────────────────────────────────

/// `SYMBOL_SPECS` with upper-case keys, in its order (the prefix match takes the first that fits):
/// (key, pip size, dollars a pip a lot; 0 = 1000 / USDJPY).
const SPECS: [(&str, f64, f64); 22] = [
    ("EURUSD", 0.0001, 10.0),
    ("GBPUSD", 0.0001, 10.0),
    ("AUDUSD", 0.0001, 10.0),
    ("NZDUSD", 0.0001, 10.0),
    ("USDCAD", 0.0001, 7.14),
    ("USDCHF", 0.0001, 12.18),
    ("USDJPY", 0.01, 0.0),
    ("GBPJPY", 0.01, 0.0),
    ("EURJPY", 0.01, 0.0),
    ("AUDJPY", 0.01, 0.0),
    ("NZDJPY", 0.01, 0.0),
    ("XAUUSD", 0.01, 1.0),
    ("XAGUSD", 0.001, 5.0),
    ("USOIL.CASH", 0.01, 1.0),
    ("UKOIL.CASH", 0.01, 1.0),
    ("US30.CASH", 1.0, 1.0),
    ("US30", 1.0, 1.0),
    ("US100.CASH", 1.0, 1.0),
    ("US100", 1.0, 1.0),
    ("US500.CASH", 1.0, 1.0),
    ("US500", 1.0, 1.0),
    ("BTCUSD", 1.0, 1.0),
];

/// `_usdjpy_rate` before any USDJPY tick.
pub const DEFAULT_USDJPY: f64 = 155.0;

/// `update_usdjpy_rate`: the rate kept for JPY pip values takes a tick only between 100 and 250.
pub fn usdjpy_rate(held: f64, tick: f64) -> f64 {
    if 100.0 < tick && tick < 250.0 { tick } else { held }
}

/// `_get_spec`: (pip size, dollars a pip a lot) by exact name, then prefix either way, then JPY, then EURUSD's.
pub fn spec(symbol: &str) -> (f64, f64) {
    let s = symbol.to_uppercase().replace(' ', "");
    let found = SPECS.iter().find(|r| r.0 == s).or_else(|| SPECS.iter().find(|r| s.starts_with(r.0) || r.0.starts_with(&s)));
    match found {
        Some(&(_, ps, pv)) => (ps, pv),
        None if s.contains("JPY") => (0.01, 0.0),
        None => (0.0001, 10.0),
    }
}

/// `_pip_value_per_lot(symbol, price)` with the USDJPY rate the engine holds.
pub fn pip_value_per_lot(symbol: &str, price: f64, usdjpy: f64) -> f64 {
    let (_, pv) = spec(symbol);
    if pv > 0.0 {
        return pv;
    }
    let s = symbol.to_uppercase();
    if s.contains("JPY") {
        if s == "USDJPY" && price > 0.0 {
            return pyfloat::round(1000.0 / price, 3);
        }
        return pyfloat::round(1000.0 / usdjpy, 3);
    }
    10.0
}

pub fn pip_size(symbol: &str) -> f64 {
    spec(symbol).0
}

/// `_calc_pips`.
pub fn calc_pips(entry: f64, exit: f64, action: &str, symbol: &str) -> f64 {
    let diff = if action.to_uppercase() == "BUY" { exit - entry } else { entry - exit };
    pyfloat::round(diff / pip_size(symbol), 1)
}

/// `_calc_profit`: dollars, the pip value read at the exit price.
pub fn calc_profit(entry: f64, exit: f64, action: &str, volume: f64, symbol: &str, usdjpy: f64) -> f64 {
    pyfloat::round(calc_pips(entry, exit, action, symbol) * pip_value_per_lot(symbol, exit, usdjpy) * volume, 2)
}

/// `_position_swap`: the swap a position owes at `now`; none without a readable open time.
pub fn position_swap(costs: &CostData, pos: &Value, now_us: i64) -> f64 {
    let Some((opened, _)) = pos.get("opened_at").and_then(Value::as_str).and_then(parse_iso) else { return 0.0 };
    let server = |us| clock::server_time_us(us).div_euclid(1_000_000);
    costs.swap_amount(
        text(pos, "symbol", ""),
        text(pos, "action", "").to_lowercase() == "buy",
        num(pos, "volume", f64::NAN),
        server(opened),
        server(now_us),
        num(pos, "entry_price", f64::NAN),
    )
}

/// `_duration_secs`: whole seconds from the open; 0 when the open time is missing, unreadable or naive.
fn duration_secs(open: Option<&Value>, close_us: i64) -> i64 {
    match open.and_then(Value::as_str).and_then(parse_iso) {
        Some((o, true)) => (close_us - o) / 1_000_000,
        _ => 0,
    }
}

// ── paper_engine: open, close, unrealised P&L, stats ────────────────────────────────────────────────────────────

/// `open_position` without the database: the position document and the balance once the opening half of the
/// commission is paid. `ticket`: the counter's next one; `now_us`: the opening instant.
pub fn open_position(account: &Value, account_id: &str, ticket: i64, signal: &Value, now_us: i64) -> (Value, f64) {
    let symbol = text(signal, "symbol", "UNKNOWN");
    let entry = num(signal, "entry_price", 0.0);
    let sl = num(signal, "stop_loss", 0.0);
    let volume = num(signal, "volume", 0.01);
    let commission_open = pyfloat::round(commission_per_lot(symbol, entry) * volume / 2.0, 2);
    let now_iso = iso_us(now_us);
    let or_empty = |key: &str, empty: Value| signal.get(key).filter(|v| truthy(Some(v))).cloned().unwrap_or(empty);
    let doc = json!({
        "account_id": account_id,
        "ticket": ticket,
        "symbol": symbol,
        "action": text(signal, "action", "BUY").to_uppercase(),
        "entry_price": entry,
        "stop_loss": sl,
        "initial_stop": sl,
        "take_profit": num(signal, "take_profit", 0.0),
        "volume": volume,
        "strategy": text(signal, "strategy", "UNKNOWN"),
        "confidence": signal.get("confidence").cloned().unwrap_or(json!(0)),
        "signal_metadata": or_empty("signal_metadata", json!({})),
        "signal_reasons": or_empty("signal_reasons", json!([])),
        "opened_at": now_iso,
        "checked_at": now_iso,
        "commission": commission_open,
        "unrealized_pnl": 0.0,
        "current_price": entry,
        "is_paper": true,
    });
    (doc, pyfloat::round(num(account, "balance", 10_000.0) - commission_open, 2))
}

/// `close_position` without the database: the trade document, then the account's balance and equity after it.
/// `remaining`: the account's other open positions; `closed_at_us`: when the exit happened.
pub fn close_position(
    costs: &CostData,
    pos: &Value,
    account: &Value,
    remaining: &[Value],
    exit_price: f64,
    reason: &str,
    closed_at_us: i64,
    usdjpy: f64,
) -> (Value, f64, f64) {
    let symbol = text(pos, "symbol", "");
    let action = text(pos, "action", "");
    let entry = num(pos, "entry_price", f64::NAN);
    let volume = num(pos, "volume", f64::NAN);
    let commission_close = pyfloat::round(commission_per_lot(symbol, exit_price) * volume / 2.0, 2);
    let gross_profit = calc_profit(entry, exit_price, action, volume, symbol, usdjpy);
    let pips = calc_pips(entry, exit_price, action, symbol);
    let swap = position_swap(costs, pos, closed_at_us);
    let balance_change = pyfloat::round(gross_profit - commission_close + swap, 2);
    let commission_open = num(pos, "commission", 0.0);
    let net_profit = pyfloat::round(balance_change - commission_open, 2);
    let closed_iso = iso_us(closed_at_us);
    let upper = reason.to_uppercase();
    let deal_reason = match upper.strip_suffix("_GAP").unwrap_or(&upper) {
        "SL" => 4,
        "TP" => 5,
        _ => 0,
    };
    let mut trade = pos.as_object().expect("position document").clone();
    for (k, v) in [
        ("exit_price", json!(exit_price)),
        ("gross_profit", json!(gross_profit)),
        ("swap", json!(swap)),
        ("commission", json!(pyfloat::round(commission_open + commission_close, 2))),
        ("profit", json!(net_profit)),
        ("pips", json!(pips)),
        ("result", json!(upper)),
        ("close_reason", json!(reason)),
        ("deal_reason", json!(deal_reason)),
        ("closed_at", json!(closed_iso)),
        ("duration_secs", json!(duration_secs(pos.get("opened_at"), closed_at_us))),
    ] {
        trade.insert(k.into(), v);
    }
    for k in ["_id", "unrealized_pnl", "current_price"] {
        trade.remove(k);
    }
    let balance = pyfloat::round(num(account, "balance", 10_000.0) + balance_change, 2);
    let open_pnl = py_sum(remaining.iter().map(|p| num(p, "unrealized_pnl", 0.0)));
    (Value::Object(trade), balance, pyfloat::round(balance + open_pnl, 2))
}

/// `update_unrealized_pnl`'s figure: P&L at `price` (bid for a buy, ask for a sell) plus the swap owed.
pub fn unrealized_pnl(costs: &CostData, pos: &Value, price: f64, now_us: i64, usdjpy: f64) -> f64 {
    let profit = calc_profit(
        num(pos, "entry_price", f64::NAN),
        price,
        text(pos, "action", ""),
        num(pos, "volume", f64::NAN),
        text(pos, "symbol", ""),
        usdjpy,
    );
    pyfloat::round(profit + position_swap(costs, pos, now_us), 2)
}

/// `get_account_stats` on what its queries return: `open_positions` by opened_at descending, `trades` by
/// closed_at descending (at most 10 000).
pub fn account_stats(account: &Value, open_positions: &[Value], trades: &[Value]) -> Value {
    let open_pnl = py_sum(open_positions.iter().map(|p| num(p, "unrealized_pnl", 0.0)));
    let balance = num(account, "balance", 0.0);
    let profit = |t: &Value| num(t, "profit", 0.0);
    let (wins, losses): (Vec<&Value>, Vec<&Value>) = trades.iter().partition(|t| profit(t) >= 0.0);
    let total = trades.len();
    let win_rate = if total > 0 { pyfloat::round(wins.len() as f64 / total as f64 * 100.0, 1) } else { 0.0 };
    let stored = |t: &&Value| t.get("profit").and_then(Value::as_f64).expect("trade without profit");
    let gross_win = py_sum(wins.iter().map(stored));
    let gross_loss = py_sum(losses.iter().map(stored)).abs();
    let profit_factor = if gross_loss != 0.0 {
        pyfloat::round(gross_win / gross_loss, 2)
    } else if gross_win != 0.0 {
        999.0
    } else {
        0.0
    };
    let initial = num(account, "initial_balance", 10_000.0);
    let (mut peak, mut running, mut max_dd) = (initial, initial, 0.0);
    for t in trades.iter().rev() {
        running += profit(t);
        if running > peak {
            peak = running;
        }
        if peak > 0.0 {
            let dd = (peak - running) / peak * 100.0;
            if dd > max_dd {
                max_dd = pyfloat::round(dd, 2);
            }
        }
    }
    let raw = |key: &str, default: Value| account.get(key).cloned().unwrap_or(default);
    json!({
        "account_id": raw("account_id", Value::Null),
        "strategy": raw("strategy", json!("")),
        "initial_balance": initial,
        "balance": pyfloat::round(balance, 2),
        "equity": pyfloat::round(balance + open_pnl, 2),
        "open_pnl": pyfloat::round(open_pnl, 2),
        "total_pnl": pyfloat::round(balance - initial, 2),
        "open_positions": open_positions.len(),
        "total_trades": total,
        "wins": wins.len(),
        "losses": losses.len(),
        "win_rate": win_rate,
        "profit_factor": profit_factor,
        "max_drawdown_pct": pyfloat::round(max_dd, 2),
        "is_running": raw("is_running", json!(false)),
        "symbols": raw("symbols", json!([])),
        "risk_pct": raw("risk_pct", json!(0.5)),
    })
}

// ── paper_monitor: lot ──────────────────────────────────────────────────────────────────────────────────────────

/// config/risk_config.py M15_MAX_RISK_PCT and M15_RISK_DRAWDOWN_PCT.
const MAX_RISK_PCT: f64 = 1.0;
const DRAWDOWN_RISK_PCT: f64 = 0.5;

/// `_calc_volume`: lots that lose the account's risk at the stop, round-trip commission included; 0.0 refuses
/// (the minimum lot over the limit, no stop distance, or anything Python's blanket except would catch).
/// `stop`: `signal.stop_loss or 0`; `h4`: the strategy's H4 bars (high, low, close), for the regime filter and the
/// stop of a signal without one.
pub fn calc_volume(
    account: &Value,
    symbol: &str,
    signal_entry: f64,
    actual_entry: f64,
    stop: f64,
    h4: Option<(&[f64], &[f64], &[f64])>,
    usdjpy: f64,
) -> f64 {
    let field = |key: &str, default: f64| match account.get(key) {
        None => Some(default),
        Some(v) => v.as_f64(),
    };
    let (Some(balance), Some(risk_pct)) = (field("balance", 10_000.0), field("risk_pct", 1.0)) else { return 0.0 };
    // legacy accounts have no initial_balance: no drawdown can be seen on them
    let initial = match account.get("initial_balance").filter(|v| truthy(Some(v))) {
        None => balance,
        Some(v) => match v.as_f64() {
            Some(x) => x,
            None => return 0.0,
        },
    };
    let mut risk_pct = pyfloat::min(risk_pct, MAX_RISK_PCT) / 100.0;
    if balance < initial {
        risk_pct = pyfloat::min(risk_pct, DRAWDOWN_RISK_PCT / 100.0);
    }
    let risk_usd = pyfloat::min(balance, initial) * risk_pct;
    let entry = if actual_entry > 0.0 { actual_entry } else { signal_entry };

    let sl_dist = if stop <= 0.0 {
        let mut d = 0.0;
        if let Some((h, l, c)) = h4.filter(|b| b.0.len() >= 14 && entry > 0.0) {
            let atr = *rolling_mean(&true_range(h, l, c), 14).last().unwrap();
            if atr > 0.0 {
                d = atr * 2.0;
            }
        }
        if d <= 0.0 && entry > 0.0 {
            d = entry * 0.01;
        }
        d
    } else {
        pyfloat::max((entry - stop).abs(), sizing::min_sl_pips(symbol) * sizing::fallback_pip_size(symbol))
    };
    if sl_dist < 1e-8 {
        return 0.0;
    }
    let stop_usd = sl_dist / pip_size(symbol) * pip_value_per_lot(symbol, entry, usdjpy);
    let per_lot = stop_usd + commission_per_lot(symbol, entry);
    let mut raw = if stop_usd > 0.0 { risk_usd / per_lot } else { 0.01 };
    let regime = h4.map_or(1.0, |(h, l, c)| sizing::regime_multiplier(h, l, c));
    raw *= pyfloat::min(regime, 1.0);
    let hundredths = pyfloat::round(raw * 100.0, 8).floor();
    if !hundredths.is_finite() {
        return 0.0; // math.floor raises on NaN and infinity
    }
    let lots = pyfloat::max(0.01, hundredths / 100.0);
    if lots * per_lot > risk_usd * (1.0 + 1e-6) { 0.0 } else { lots }
}

/// The sentiment filter's REDUCE on a sized lot (`_check_signals`).
pub fn sentiment_volume(volume: f64, multiplier: f64) -> f64 {
    if multiplier == 1.0 { volume } else { pyfloat::max(0.01, pyfloat::round(volume * multiplier, 2)) }
}

// ── paper_monitor: entry gates, in `_check_signals`' order ──────────────────────────────────────────────────────

/// `ai_pilot.regime_agent.gate`: (refusal, risk multiplier) of a BUY or SELL on the AI regime pilot's account;
/// (None, 1.0) on any other account. The multiplier goes into the sentiment one.
pub fn ai_regime_gate(account: &Value, symbol: &str, side: &str, now_us: i64) -> (Option<String>, f64) {
    if account.get("account_id").and_then(Value::as_str) != Some("AI_REGIME_PILOT") {
        return (None, 1.0);
    }
    let r = account.get("ai_regime").and_then(|m| m.get(symbol)).cloned().unwrap_or(Value::Null);
    let regime = r.get("regime").and_then(Value::as_str).unwrap_or("NO_TRADE");
    let until = r.get("valid_until").and_then(Value::as_str).filter(|u| !u.is_empty()).and_then(parse_iso);
    if until.is_none_or(|(us, _)| now_us >= us) {
        return (Some(format!("Rejected: AI regime of {symbol} expired or missing")), 0.0);
    }
    let cap = if regime == "RANGE" { 0.5 } else { 1.0 };
    let mult = r.get("risk_multiplier").and_then(Value::as_f64).unwrap_or(0.0).min(cap);
    if !matches!(regime, "BULL" | "BEAR" | "RANGE") || mult <= 0.0 {
        return (Some(format!("Rejected: AI regime {regime} on {symbol}, no new entry")), 0.0);
    }
    if (regime == "BULL" && side != "BUY") || (regime == "BEAR" && side != "SELL") {
        return (Some(format!("Rejected: AI regime {regime} on {symbol} allows no {side}")), 0.0);
    }
    (None, mult)
}

/// `BaseStrategy.validate_signal`: confidence 40 or more, a side, stop and target on the right sides of the entry.
pub fn validate_signal(action: &str, confidence: f64, entry: f64, stop: Option<f64>, target: Option<f64>) -> bool {
    let (Some(sl), Some(tp)) = (stop, target) else { return false };
    if confidence < 40.0 {
        return false;
    }
    match action {
        "BUY" => !(sl >= entry || tp <= entry),
        "SELL" => !(sl <= entry || tp >= entry),
        _ => false,
    }
}

/// `market_closed`: the weekend, server Saturday and Sunday; crypto trades on.
pub fn market_closed(symbol: &str, now_us: i64) -> bool {
    let sym = symbol.to_uppercase();
    if ["BTC", "ETH", "LTC"].iter().any(|s| sym.contains(s)) {
        return false;
    }
    let server = clock::naive(clock::server_time_us(now_us).div_euclid(1_000_000));
    chrono::Datelike::weekday(&server).num_days_from_monday() >= 5
}

/// mitnick-economic_calendar `_extract_currencies`.
pub fn extract_currencies(symbol: &str) -> Vec<&'static str> {
    const FOREX: [&str; 8] = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"];
    const USD_NEWS: [&str; 10] = ["US30", "US100", "US500", "US2000", "NAS100", "SPX500", "GER40", "USOIL", "UKOIL", "WTI"];
    let s = symbol.to_uppercase();
    let s = s.trim();
    if USD_NEWS.iter().any(|p| s.starts_with(p)) {
        return vec!["USD"];
    }
    if s.chars().count() == 6 {
        let halves: [String; 2] = [s.chars().take(3).collect(), s.chars().skip(3).collect()];
        return halves.iter().filter_map(|h| FOREX.iter().copied().find(|c| c == h)).collect();
    }
    FOREX.iter().copied().find(|c| s.contains(c)).into_iter().collect()
}

/// `_ftmo_entry_block`: no trade two hours or less before a closure, none 15 minutes either side of a high-impact
/// release in one of the symbol's currencies. `events`: the normalised news ({title, country, date}).
pub fn ftmo_entry_block(symbol: &str, events: &[Value], now_us: i64) -> Option<String> {
    if let Some(gap) = clock::pre_close_reason(symbol, clock::server_time_us(now_us).div_euclid(1_000_000)) {
        return Some(gap);
    }
    let currencies = extract_currencies(symbol);
    let shown = |e: &Value, k: &str| match e.get(k) {
        None | Some(Value::Null) => "None".to_string(),
        Some(Value::String(s)) => s.clone(),
        Some(v) => panic!("{k}: {v} is not a string"),
    };
    for event in events {
        let country = event.get("country").and_then(Value::as_str);
        if !country.is_some_and(|c| currencies.contains(&c)) && country != Some("ALL") {
            continue;
        }
        let Some(date) = event.get("date").and_then(Value::as_str) else { continue };
        let Some((at, true)) = parse_iso(date) else { continue }; // a naive date cannot be taken from an aware now
        let minutes = (at - now_us) as f64 / 1e6 / 60.0;
        if (-15.0..=15.0).contains(&minutes) {
            return Some(format!("News filter: {} ({}) at {date}", shown(event, "title"), shown(event, "country")));
        }
    }
    None
}

/// The fill at the live price must leave stop and target ahead (`_check_signals`): the refusal, or None.
pub fn fill_refusal(action: &str, entry: f64, stop: f64, target: f64) -> Option<String> {
    let buy = action == "BUY";
    if stop > 0.0 {
        if buy && entry <= stop {
            return Some(format!("Rejected: market {entry:.5} already at/below SL {stop:.5}"));
        }
        if action == "SELL" && entry >= stop {
            return Some(format!("Rejected: market {entry:.5} already at/above SL {stop:.5}"));
        }
    }
    if target > 0.0 {
        if buy && entry >= target {
            return Some(format!("Rejected: market {entry:.5} already at/above TP {target:.5}"));
        }
        if action == "SELL" && entry <= target {
            return Some(format!("Rejected: market {entry:.5} already at/below TP {target:.5}"));
        }
    }
    None
}

/// backtesting/engine.py MAX_SPREAD_SHARE_OF_STOP: a spread over this share of the stop is a spike (audit P2).
pub const MAX_SPREAD_SHARE_OF_STOP: f64 = 0.10;

/// Audit P2 and P3 at the order (`_check_signals`): a spread spike, or a round trip over 15 % of the stop.
pub fn cost_refusal(costs: &CostData, symbol: &str, entry: f64, stop: f64, bid: f64, ask: f64, now_us: i64) -> Option<String> {
    if !(stop > 0.0) {
        return None;
    }
    let real_stop = (entry - stop).abs();
    let spread = pyfloat::max(ask - bid, 0.0);
    let hour = clock::naive(clock::server_time_us(now_us).div_euclid(1_000_000)).hour();
    let share = costs.cost_share_of_stop(symbol, entry, stop, hour);
    (spread > MAX_SPREAD_SHARE_OF_STOP * real_stop || share > MAX_COST_SHARE_OF_STOP).then(|| {
        format!(
            "Rejected: spread {}, costs {:.0}% of the stop {} (max {:.0}% and {:.0}%)",
            py_g5(spread),
            share * 100.0,
            py_g5(real_stop),
            MAX_SPREAD_SHARE_OF_STOP * 100.0,
            MAX_COST_SHARE_OF_STOP * 100.0
        )
    })
}

/// Python's `format(x, ".5g")`.
pub fn py_g5(x: f64) -> String {
    const P: i32 = 5;
    if x == 0.0 {
        return if x.is_sign_negative() { "-0" } else { "0" }.into();
    }
    if !x.is_finite() {
        return if x.is_nan() { "nan".into() } else if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    let sci = format!("{:.*e}", (P - 1) as usize, x);
    let (mantissa, exp) = sci.split_once('e').unwrap();
    let exp: i32 = exp.parse().unwrap();
    let strip = |s: &str| if s.contains('.') { s.trim_end_matches('0').trim_end_matches('.').to_string() } else { s.to_string() };
    if (-4..P).contains(&exp) {
        strip(&format!("{:.*}", (P - 1 - exp) as usize, x))
    } else {
        format!("{}e{}{:02}", strip(mantissa), if exp < 0 { '-' } else { '+' }, exp.abs())
    }
}

/// The reward to risk logged with an opened trade.
pub fn rr_ratio(entry: f64, stop: f64, target: f64) -> f64 {
    if stop > 0.0 && target > 0.0 && entry > 0.0 {
        let sl_dist = (entry - stop).abs();
        if sl_dist > 0.0 {
            return pyfloat::round((target - entry).abs() / sl_dist, 2);
        }
    }
    0.0
}

// ── paper_monitor: exits ────────────────────────────────────────────────────────────────────────────────────────

/// `_check_sl_tp`: a buy leaves at the bid, a sell at the ask; the target is checked first.
pub fn check_sl_tp(pos: &Value, bid: f64, ask: f64) -> Option<&'static str> {
    let (sl, tp) = (num(pos, "stop_loss", 0.0), num(pos, "take_profit", 0.0));
    if sl == 0.0 && tp == 0.0 {
        return None;
    }
    if buying(pos) {
        if tp > 0.0 && bid >= tp {
            return Some("TP");
        }
        if sl > 0.0 && bid <= sl {
            return Some("SL");
        }
    } else {
        if tp > 0.0 && ask <= tp {
            return Some("TP");
        }
        if sl > 0.0 && ask >= sl {
            return Some("SL");
        }
    }
    None
}

/// `_time_exit_due`: has the server clock reached the signal's exit_server_time?
pub fn time_exit_due(pos: &Value, now_us: i64) -> bool {
    match meta(pos, "exit_server_time").filter(|v| truthy(Some(v))) {
        None => false,
        Some(at) => {
            let at = at.as_str().unwrap_or_else(|| panic!("exit_server_time {at} is not a string"));
            let (at, aware) = parse_iso(at).unwrap_or_else(|| panic!("{at}: not an ISO time"));
            assert!(!aware, "an aware exit_server_time cannot be compared with the server clock");
            clock::server_time_us(now_us) >= at
        }
    }
}

/// `_breakeven_due`: far enough in profit to move the stop to the entry, as the signal's breakeven_r asks.
pub fn breakeven_due(pos: &Value, bid: f64, ask: f64) -> bool {
    let r = meta(pos, "breakeven_r");
    let (entry, stop) = (num(pos, "entry_price", 0.0), num(pos, "stop_loss", 0.0));
    if !truthy(r) || stop == 0.0 || stop == entry {
        return false;
    }
    let r = r.and_then(Value::as_f64).expect("breakeven_r is a number");
    let gain = if buying(pos) { bid - entry } else { entry - ask };
    gain >= r * (entry - stop).abs()
}

/// `replay_exit`: first exit of an open position over bid bars `rows` (server clock): (reason, price, bar time).
/// Stop before target in one bar, a bar opening beyond a level fills at its open, the time exit at the open of
/// its bar; breakeven moves the stop to the entry after the bar that reached it. A sell is valued at bid + spread.
pub fn replay_exit(pos: &Value, bars: &Bars, rows: Range<usize>, spread: f64) -> Option<(&'static str, f64, i64)> {
    let buy = buying(pos);
    let entry = num_or_zero(pos, "entry_price");
    let (mut sl, tp) = (num_or_zero(pos, "stop_loss"), num_or_zero(pos, "take_profit"));
    let exit_at = meta(pos, "exit_server_time").filter(|v| truthy(Some(v))).map(|v| {
        let s = v.as_str().expect("exit_server_time is a string");
        let (us, aware) = parse_iso(s).unwrap_or_else(|| panic!("{s}: not an ISO time"));
        assert!(!aware, "an aware exit_server_time cannot be compared with naive bars");
        us
    });
    let be = meta(pos, "breakeven_r").filter(|v| truthy(Some(v))).map(|v| v.as_f64().expect("breakeven_r is a number"));
    let risk = if sl != 0.0 { (entry - sl).abs() } else { 0.0 };
    for i in rows {
        let (t, o, h, l) = (bars.t[i], bars.open[i], bars.high[i], bars.low[i]);
        if exit_at.is_some_and(|at| t * 1_000_000 >= at) {
            return Some(("TIME_EXIT", if buy { o } else { o + spread }, t));
        }
        let moves = |gain: f64| be.is_some_and(|be| risk != 0.0 && sl != entry && gain >= be * risk);
        if buy {
            if sl != 0.0 && l <= sl {
                return Some(("SL", pyfloat::min(o, sl), t));
            }
            if tp != 0.0 && h >= tp {
                return Some(("TP", pyfloat::max(o, tp), t));
            }
            if moves(h - entry) {
                sl = entry;
            }
        } else {
            if sl != 0.0 && h + spread >= sl {
                return Some(("SL", pyfloat::max(o + spread, sl), t));
            }
            if tp != 0.0 && l + spread <= tp {
                return Some(("TP", pyfloat::min(o + spread, tp), t));
            }
            if moves(entry - (l + spread)) {
                sl = entry;
            }
        }
    }
    None
}

/// `excursions`: (MAE, MFE) of a closed trade in R of its first stop, on the bars strictly inside it and its exit.
pub fn excursions(action: &str, entry: f64, stop: f64, exit_price: f64, high: &[f64], low: &[f64]) -> (f64, f64) {
    let buy = action.to_uppercase() == "BUY";
    let risk = (entry - stop).abs();
    let at_exit = if buy { exit_price - entry } else { -(exit_price - entry) };
    let (mut best, mut worst) = (0.0, 0.0);
    if !high.is_empty() {
        // pandas' max and min skip NaN
        let hi = high.iter().copied().fold(f64::NAN, |m, v| if m.is_nan() || v > m { v } else { m });
        let lo = low.iter().copied().fold(f64::NAN, |m, v| if m.is_nan() || v < m { v } else { m });
        (best, worst) = if buy { (hi - entry, entry - lo) } else { (entry - lo, hi - entry) };
    }
    let mae = -pyfloat::max(pyfloat::max(worst, -at_exit), 0.0) / risk;
    let mfe = pyfloat::max(pyfloat::max(best, at_exit), 0.0) / risk;
    (pyfloat::round(mae, 4), pyfloat::round(mfe, 4))
}

/// `_follow_signal`'s check: a followed signal needs stop and target, both still ahead of the fill.
pub fn follow_levels_ok(buy: bool, entry: f64, stop: f64, target: f64) -> bool {
    let sign = if buy { 1.0 } else { -1.0 };
    !(stop == 0.0 || target == 0.0 || (entry - stop) * sign <= 0.0 || (target - entry) * sign <= 0.0)
}

/// `_follow_signal`'s next_bar: the server-clock minute after the one of `now`.
pub fn follow_next_bar(now_us: i64) -> String {
    iso_naive(server_minute(now_us) + 60)
}

/// `_followed_updates`: (id, fields to set) of open followed signals over a symbol's closed M1 bars (`before`: the
/// forming server minute, left whole to the next pass).
pub fn followed_updates(docs: &[Value], bars: &Bars, before: Option<i64>) -> Vec<(Value, Map<String, Value>)> {
    let end = before.map_or(bars.len(), |b| bars.t.partition_point(|&t| t < b));
    let mut out = vec![];
    for d in docs {
        let next_bar = instant(text(d, "next_bar", ""));
        let from = bars.t[..end].partition_point(|&t| t * 1_000_000 < next_bar);
        if from >= end {
            continue;
        }
        let entry = num(d, "entry_price", f64::NAN);
        let sign = if text(d, "action", "") == "BUY" { 1.0 } else { -1.0 };
        let risk = (entry - num(d, "initial_stop", f64::NAN)).abs();
        let spread = num(d, "spread", 0.0);
        let id = d.get("_id").cloned().expect("followed signal without _id");
        let mut fields = Map::new();
        if let Some((reason, price, at)) = replay_exit(d, bars, from..end, spread) {
            fields.insert("closed_at".into(), json!(iso_us(clock::utc_from_server(at) * 1_000_000)));
            fields.insert("exit_price".into(), json!(price));
            fields.insert("exit_reason".into(), json!(reason));
            fields.insert("r".into(), json!(pyfloat::round(sign * (price - entry) / risk, 4)));
            out.push((id, fields));
            continue;
        }
        fields.insert("next_bar".into(), json!(iso_naive(bars.t[end - 1] + 60)));
        let best = if sign > 0.0 {
            bars.high[from..end].iter().copied().fold(f64::NAN, |m, v| if m.is_nan() || v > m { v } else { m }) - entry
        } else {
            entry - (bars.low[from..end].iter().copied().fold(f64::NAN, |m, v| if m.is_nan() || v < m { v } else { m }) + spread)
        };
        let be = meta(d, "breakeven_r");
        if truthy(be) && num(d, "stop_loss", f64::NAN) != entry && best >= be.and_then(Value::as_f64).expect("breakeven_r") * risk {
            fields.insert("stop_loss".into(), json!(entry));
        }
        out.push((id, fields));
    }
    out
}

/// `_excursion_rows`: trade_excursions rows of one symbol's closed trades (UTC opened_at / closed_at) on its M1 bars.
pub fn excursion_rows(trades: &[Value], bars: &Bars) -> Vec<Value> {
    let mut out = vec![];
    for t in trades {
        let minute = |k: &str| server_minute(instant(text(t, k, "")));
        let (start, end) = (minute("opened_at"), minute("closed_at"));
        let mut row = Map::new();
        for k in ["source", "account_id", "ticket", "strategy", "symbol", "opened_at", "closed_at"] {
            row.insert(k.into(), t.get(k).cloned().unwrap_or_else(|| panic!("trade without {k}")));
        }
        let entry = num(t, "entry", f64::NAN);
        let stop = num_or_zero(t, "stop");
        let exit_price = num(t, "exit", f64::NAN);
        if stop == 0.0 || stop == entry || bars.t.is_empty() || bars.t[0] > start {
            for k in ["mae_r", "mfe_r", "r"] {
                row.insert(k.into(), Value::Null);
            }
            let missing = if stop == 0.0 || stop == entry { "first_stop" } else { "m1_bars" };
            row.insert("missing".into(), json!(missing));
            out.push(Value::Object(row));
            continue;
        }
        let inside = bars.t.partition_point(|&x| x <= start)..bars.t.partition_point(|&x| x < end);
        let inside = inside.start..inside.end.max(inside.start);
        let action = text(t, "action", "");
        let (mae, mfe) = excursions(action, entry, stop, exit_price, &bars.high[inside.clone()], &bars.low[inside]);
        let sign = if action.to_uppercase() == "BUY" { 1.0 } else { -1.0 };
        row.insert("mae_r".into(), json!(mae));
        row.insert("mfe_r".into(), json!(mfe));
        row.insert("r".into(), json!(pyfloat::round(sign * (exit_price - entry) / (entry - stop).abs(), 4)));
        out.push(Value::Object(row));
    }
    out
}

/// `_replay_bars`' first bar: the minute of the last price check, never one that began before the entry.
/// None when the stored times cannot be read (the replay is skipped).
pub fn gap_replay_start(pos: &Value) -> Option<i64> {
    let opened = parse_iso(pos.get("opened_at")?.as_str()?)?.0;
    let since = match pos.get("checked_at").filter(|v| truthy(Some(v))) {
        Some(v) => parse_iso(v.as_str()?)?.0,
        None => opened,
    };
    Some(server_minute(since).max(server_minute(opened) + 60))
}

/// `_bars_fresh`: did the symbol's last M1 bar open in the last 10 minutes of the server clock?
pub fn bars_fresh(last_bar: i64, now_us: i64) -> bool {
    clock::server_time_us(now_us) - last_bar * 1_000_000 <= 600_000_000
}

/// `_check_triple_rsi_exit`'s rule on the D1 (else H4) closes it fetched: RSI(4) over 60.
pub fn triple_rsi_exit_due(close: &[f64]) -> bool {
    close.len() >= 10 && *rsi(close, com_from_alpha(0.25)).last().unwrap() > 60.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn specs_match_by_prefix_then_jpy() {
        assert_eq!(spec("us100.cash"), (1.0, 1.0));
        assert_eq!(spec("XAUUSD.x"), (0.01, 1.0));
        assert_eq!(spec("CADJPY"), (0.01, 0.0));
        assert_eq!(spec("EUR"), (0.0001, 10.0));
        assert_eq!(pip_value_per_lot("USDJPY", 150.0, DEFAULT_USDJPY), 6.667);
        assert_eq!(pip_value_per_lot("GBPJPY", 190.0, 150.0), 6.667);
    }

    #[test]
    fn python_g_format() {
        assert_eq!(py_g5(0.00012), "0.00012");
        assert_eq!(py_g5(1.5e-5), "1.5e-05");
        assert_eq!(py_g5(99999.5), "1e+05");
        assert_eq!(py_g5(12.3456789), "12.346");
        assert_eq!(py_g5(123456.0), "1.2346e+05");
    }

    #[test]
    fn ai_regime_gate_as_python() {
        // The same cases and answers as backend/tests/test_ai_pilot.py::test_gate.
        let now = parse_iso("2026-12-21T08:00:00+00:00").unwrap().0;
        let acc = |regime: &str, mult: f64, until: &str| {
            json!({"account_id": "AI_REGIME_PILOT", "ai_regime": {"XAUUSD": {"regime": regime, "risk_multiplier": mult, "valid_until": until}}})
        };
        let later = "2026-12-21T13:15:00+00:00";
        let no = |m: &str| (Some(m.to_string()), 0.0);
        assert_eq!(ai_regime_gate(&json!({"account_id": "PAPER_X"}), "XAUUSD", "SELL", now), (None, 1.0));
        assert_eq!(ai_regime_gate(&json!({"account_id": "AI_REGIME_PILOT"}), "XAUUSD", "BUY", now), no("Rejected: AI regime of XAUUSD expired or missing"));
        assert_eq!(ai_regime_gate(&acc("BULL", 1.0, "2026-12-21T08:00:00+00:00"), "XAUUSD", "BUY", now), no("Rejected: AI regime of XAUUSD expired or missing"));
        assert_eq!(ai_regime_gate(&acc("BULL", 1.0, later), "XAUUSD", "BUY", now), (None, 1.0));
        assert_eq!(ai_regime_gate(&acc("BULL", 1.0, later), "XAUUSD", "SELL", now), no("Rejected: AI regime BULL on XAUUSD allows no SELL"));
        assert_eq!(ai_regime_gate(&acc("BEAR", 0.5, later), "XAUUSD", "SELL", now), (None, 0.5));
        assert_eq!(ai_regime_gate(&acc("BEAR", 0.5, later), "XAUUSD", "BUY", now), no("Rejected: AI regime BEAR on XAUUSD allows no BUY"));
        assert_eq!(ai_regime_gate(&acc("RANGE", 1.0, later), "XAUUSD", "SELL", now), (None, 0.5));
        assert_eq!(ai_regime_gate(&acc("BULL", 0.0, later), "XAUUSD", "BUY", now), no("Rejected: AI regime BULL on XAUUSD, no new entry"));
        assert_eq!(ai_regime_gate(&acc("NO_TRADE", 0.0, later), "XAUUSD", "BUY", now), no("Rejected: AI regime NO_TRADE on XAUUSD, no new entry"));
        assert_eq!(ai_regime_gate(&acc("BULL", 1.0, later), "EURUSD", "BUY", now), no("Rejected: AI regime of EURUSD expired or missing"));
    }

    #[test]
    fn currencies_of_symbols() {
        assert_eq!(extract_currencies("GBPUSD"), vec!["GBP", "USD"]);
        assert_eq!(extract_currencies("XAUUSD"), vec!["USD"]);
        assert_eq!(extract_currencies("US100.cash"), vec!["USD"]);
        assert_eq!(extract_currencies("BTCUSD"), vec!["USD"]);
        assert_eq!(extract_currencies("XAGUSD.x"), vec!["USD"]);
    }
}

//! MACRO_NEWS_SNIPER: backend/strategies/implementations/macro_news_sniper_strategy.py.
//!
//! In a simulation the validator hands it `news_events = []`, an empty list, so `_nearest_event` falls back to this
//! week's ForexFactory calendar (none without network): every answer is "no high-impact event in next 2h —
//! sleeping", HOLD 0.
//!
//! Live hands it `get_upcoming_events(hours=48)`, releases still to come only: the nearest one in its currencies
//! within -30 min to +2 h is at or after now, so the answer is "waiting until 2 minutes after the release", HOLD 20.
//! shortcut: the spike / EMA200 / retest steps after a release are not ported (no caller hands a past release);
//! port them if live ever passes released events.

use super::{Signal, Strategy, Tf, View};

/// After a release, the seconds FTMO's funded Standard accounts must wait.
const MIN_SECONDS_AFTER_NEWS: f64 = 120.0;

pub struct MacroNewsSniper {
    symbol: String,
}

impl MacroNewsSniper {
    pub fn new(symbol: &str) -> MacroNewsSniper {
        MacroNewsSniper { symbol: symbol.to_string() }
    }
}

/// `_symbol_currencies`: the first key of its table that holds the symbol or is held by it, else USD.
fn symbol_currencies(symbol: &str) -> &'static [&'static str] {
    const MAP: [(&str, &[&str]); 12] = [
        ("EURUSD", &["EUR", "USD"]),
        ("GBPUSD", &["GBP", "USD"]),
        ("USDJPY", &["USD", "JPY"]),
        ("XAUUSD", &["USD"]),
        ("XAGUSD", &["USD"]),
        ("NAS100", &["USD"]),
        ("US100", &["USD"]),
        ("US30", &["USD"]),
        ("GBPJPY", &["GBP", "JPY"]),
        ("EURJPY", &["EUR", "JPY"]),
        ("AUDUSD", &["AUD", "USD"]),
        ("NZDUSD", &["NZD", "USD"]),
    ];
    let s = symbol.to_uppercase();
    MAP.iter().find(|(k, _)| s.contains(k) || k.contains(s.as_str())).map_or(&["USD"], |e| e.1)
}

impl Strategy for MacroNewsSniper {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1, Tf::M5, Tf::H4]
    }

    fn reset_daily_state(&mut self) {}

    fn analyze(&mut self, v: &View) -> Signal {
        let Some(live) = v.live else { return Signal::hold(0.0) };
        // `_nearest_event`: the smallest |delta| in -30 min..+2 h, the first on a tie (events come sorted by time).
        let currencies = symbol_currencies(&self.symbol);
        let mut best: Option<f64> = None;
        for ev in live.news {
            if !currencies.contains(&ev.country.as_str()) {
                continue;
            }
            let delta = (ev.at_us - live.now * 1_000_000) as f64 / 1e6;
            if (-1800.0..=7200.0).contains(&delta) && best.is_none_or(|b| delta.abs() < b.abs()) {
                best = Some(delta);
            }
        }
        let Some(delta) = best else { return Signal::hold(0.0) };
        assert!(delta > -MIN_SECONDS_AFTER_NEWS, "a released event: the steps after a release are not ported");
        Signal::hold(20.0)
    }
}

//! MACRO_NEWS_SNIPER: backend/strategies/implementations/macro_news_sniper_strategy.py.
//!
//! In a simulation the validator hands it `news_events = []`, an empty list, so `_nearest_event` falls back to this
//! week's ForexFactory calendar (none without network): every answer is "no high-impact event in next 2h —
//! sleeping", HOLD 0.
//!
//! Live hands it `get_upcoming_events(hours=48)`, releases still to come only: the nearest one in its currencies
//! within -30 min to +2 h is at or after now, so the answer is "waiting until 2 minutes after the release", HOLD 20.
//! Paper hands it the whole week's high-impact releases, past ones too: from 2 minutes after a release the H1 bias,
//! the M5 spike and the M5 FVG retest decide (steps 1 to 3), capped at 2 signals a day by `_with_daily_cap`.

use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_span, ewm_mean, pairwise_sum, rolling_mean};
use crate::pyfloat;

/// After a release, the seconds FTMO's funded Standard accounts must wait.
const MIN_SECONDS_AFTER_NEWS: f64 = 120.0;
const SL_PIPS: f64 = 15.0;
const MIN_CONFIDENCE: f64 = 60.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 2;

pub struct MacroNewsSniper {
    symbol: String,
    daily: Daily,
}

impl MacroNewsSniper {
    pub fn new(symbol: &str) -> MacroNewsSniper {
        MacroNewsSniper { symbol: symbol.to_string(), daily: Daily::default() }
    }
}

/// `_pip_size`: index prefixes 1, JPY 0.01, XAU 0.1, XAG 0.01, else 0.0001 (broker suffix dropped).
fn pip_size(symbol: &str) -> f64 {
    let up = symbol.to_uppercase();
    let s = up.split('.').next().unwrap_or("");
    if ["US30", "US100", "US500", "USTEC", "US2000"].iter().any(|p| s.starts_with(p)) {
        1.0
    } else if s.contains("JPY") {
        0.01
    } else if s.contains("XAU") {
        0.1
    } else if s.contains("XAG") {
        0.01
    } else {
        0.0001
    }
}

/// `_detect_spike(df, lookback=5)`: Some(true) for a bullish bar of the last 5 whose range passes 3 times the mean
/// range of the 5 before, Some(false) bearish, None without one.
fn detect_spike(open: &[f64], high: &[f64], low: &[f64], close: &[f64]) -> Option<bool> {
    const LOOKBACK: usize = 5;
    let n = high.len();
    if n < LOOKBACK + 5 {
        return None;
    }
    let ranges: Vec<f64> = (n - LOOKBACK - 5..n - LOOKBACK).map(|i| high[i] - low[i]).collect();
    let avg_range = pairwise_sum(&ranges) / ranges.len() as f64;
    (n - LOOKBACK..n).find(|&i| high[i] - low[i] > avg_range * 3.0).map(|i| close[i] - open[i] > 0.0)
}

/// `_find_fvg_m5(df, direction, lookback=10)`: the newest three-bar gap in the spike's direction, (low, high).
fn find_fvg(high: &[f64], low: &[f64], long: bool) -> Option<(f64, f64)> {
    const LOOKBACK: i64 = 10;
    let end = high.len() as i64 - 1;
    let stop = 2.max(end - LOOKBACK);
    (stop + 1..=end).rev().map(|i| i as usize).find_map(|i| {
        let (h1, l1, h3, l3) = (high[i - 2], low[i - 2], high[i], low[i]);
        if long && h1 < l3 {
            Some((h1, l3))
        } else if !long && l1 > h3 {
            Some((h3, l1))
        } else {
            None
        }
    })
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

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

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
        // FTMO: no opening while a release is pending, nor within 2 minutes of it.
        if delta > -MIN_SECONDS_AFTER_NEWS {
            return Signal::hold(20.0);
        }

        // Step 1: H1 pre-news bias (H4, then M15, when H1 holds under 210 bars).
        let b = &v.m15.bars;
        let (h1w, m5w, h4w) = (&v.frames[0], &v.frames[1], &v.frames[2]);
        let h1: &[f64] = if h1w.len() >= 210 {
            h1w.close()
        } else if h4w.len() >= 210 {
            h4w.close()
        } else {
            &b.close[..=v.j]
        };
        if h1.len() < 50 {
            return Signal::hold(10.0);
        }
        let ema200 = *ewm_mean(h1, com_from_span(200.0)).last().unwrap();
        let sma50 = *rolling_mean(h1, 50).last().unwrap();
        let close = h1[h1.len() - 1];
        if ema200.is_nan() {
            return Signal::hold(10.0);
        }
        let above = close > ema200 && close > sma50;
        let below = close < ema200 && close < sma50;
        if !above && !below {
            return Signal::hold(15.0);
        }

        // Step 2: a spike on M5 (M15 when M5 holds under 15 bars) in the bias' direction.
        let (open, high, low, close5) = if m5w.len() >= 15 {
            (m5w.open(), m5w.high(), m5w.low(), m5w.close())
        } else {
            (&b.open[..=v.j], &b.high[..=v.j], &b.low[..=v.j], &b.close[..=v.j])
        };
        let Some(long) = detect_spike(open, high, low, close5) else {
            return Signal::hold(if delta > 300.0 { 20.0 } else { 15.0 });
        };
        if long != above {
            return Signal::hold(10.0);
        }

        // Step 3: the M15 close back inside an M5 fair-value gap.
        let Some((fvg_low, fvg_high)) = find_fvg(high, low, long) else { return Signal::hold(30.0) };
        let current = b.close[v.j];
        if !(fvg_low <= current && current <= fvg_high) {
            return Signal::hold(35.0);
        }
        let entry = (fvg_high + fvg_low) / 2.0;
        let sl_dist = pip_size(v.symbol) * SL_PIPS;
        let (sl, tp) = if long { (entry - sl_dist, entry + sl_dist * 10.0) } else { (entry + sl_dist, entry - sl_dist * 10.0) };
        let confidence = pyfloat::round(pyfloat::min(85.0 + if delta.abs() < 900.0 { 5.0 } else { 0.0 }, 95.0), 1);
        if confidence < MIN_CONFIDENCE {
            return Signal::hold(confidence);
        }
        let day = clock::server_day(b.t[v.j]);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal {
            side: Some(if long { Side::Buy } else { Side::Sell }),
            confidence,
            entry: Some(entry),
            stop_loss: Some(sl),
            take_profit: Some(tp),
        }
    }
}

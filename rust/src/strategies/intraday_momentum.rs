//! INTRADAY_MOMENTUM (research, 2026-12-17, research/web_sweep_2026_12_17/PLAN.md, written before any simulation):
//! the first half-hour return of the session predicts its last half-hour (Gao et al. 2018; Wen et al. 2021 and 2023
//! on crude oil; Wen et al. on crypto). Rust only (owner's rule): no Python file. INTRADAY_MOMENTUM_NOWED is rule B,
//! no trade on Wednesdays (the EIA report day of the 2023 paper).

use super::{Side, Signal, Strategy, Tf, View};
use crate::clock::{self, M15};
use chrono::{Datelike, Duration, NaiveDate, NaiveTime, Weekday};

const STOP_ATR: f64 = 3.0;
const TARGET_ATR: f64 = 10.0;

pub struct IntradayMomentum {
    skip_wednesday: bool,
    exit_at: Option<i64>,
}

impl IntradayMomentum {
    pub fn new(skip_wednesday: bool) -> Self {
        IntradayMomentum { skip_wednesday, exit_at: None }
    }
}

/// Server seconds of a server-clock day and time.
fn at(day: NaiveDate, h: u32, m: u32) -> i64 {
    day.and_time(NaiveTime::from_hms_opt(h, m, 0).unwrap()).and_utc().timestamp()
}

/// Close of the bar that ends at `end` (server seconds), among the bars up to the signal's.
fn close_at(t: &[i64], close: &[f64], end: i64) -> Option<f64> {
    t.binary_search(&(end - M15)).ok().map(|k| close[k])
}

/// (r1, exit) of the session whose signal bar closes at `close_t`; None when this bar is not one or a price is missing.
fn session(symbol: &str, t: &[i64], close: &[f64], close_t: i64) -> Option<(f64, i64)> {
    let sym = symbol.to_uppercase();
    if sym.contains("BTC") {
        // UTC day: signal at 23:30 UTC, r1 = 00:00 -> 00:30 UTC of the same day, out at 24:00 UTC
        let utc = clock::utc_from_server(close_t);
        let day = clock::naive(utc).date();
        if utc != at(day, 23, 30) {
            return None;
        }
        let server = |u: i64| clock::server_time_us(u * 1_000_000) / 1_000_000;
        let (p0, p1) = (close_at(t, close, server(at(day, 0, 0)))?, close_at(t, close, server(at(day, 0, 30)))?);
        return Some((p1 / p0 - 1.0, server(at(day, 0, 0) + clock::D1)));
    }
    // (signal, first half-hour's end, previous session's close = exit), server clock = New York + 7 h
    let (signal, open_end, last) = if sym.contains("USOIL") || sym.contains("UKOIL") {
        ((21, 0), (16, 30), (21, 30))
    } else if sym.contains("XAG") {
        ((20, 0), (16, 0), (20, 30))
    } else {
        return None;
    };
    let day = clock::naive(close_t).date();
    if close_t != at(day, signal.0, signal.1) {
        return None;
    }
    let p_open = close_at(t, close, at(day, open_end.0, open_end.1))?;
    let p_prev = (1..=5).find_map(|n| close_at(t, close, at(day - Duration::days(n), last.0, last.1)))?;
    Some((p_open / p_prev - 1.0, at(day, last.0, last.1)))
}

impl Strategy for IntradayMomentum {
    fn frames(&self) -> &'static [Tf] {
        &[]
    }

    fn reset_daily_state(&mut self) {}

    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (None, self.exit_at)
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let b = &v.m15.bars;
        let close_t = b.t[v.j] + M15;
        if self.skip_wednesday && clock::naive(b.t[v.j]).weekday() == Weekday::Wed {
            return Signal::hold(0.0);
        }
        let Some((r1, exit)) = session(v.symbol, &b.t[..=v.j], &b.close[..=v.j], close_t) else {
            return Signal::hold(0.0);
        };
        let (close, atr) = (b.close[v.j], v.m15.atr[v.j]);
        if r1 == 0.0 || !r1.is_finite() || !(atr > 0.0) {
            return Signal::hold(0.0);
        }
        let side = if r1 > 0.0 { Side::Buy } else { Side::Sell };
        let dir = if side == Side::Buy { 1.0 } else { -1.0 };
        self.exit_at = Some(exit);
        Signal {
            side: Some(side),
            confidence: 60.0,
            entry: Some(close),
            stop_loss: Some(close - dir * STOP_ATR * atr),
            take_profit: Some(close + dir * TARGET_ATR * atr),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bars(day: NaiveDate, from: (u32, u32), closes: &[f64]) -> (Vec<i64>, Vec<f64>) {
        let start = at(day, from.0, from.1);
        ((0..closes.len() as i64).map(|k| start + k * M15).collect(), closes.to_vec())
    }

    #[test]
    fn oil_reads_the_first_half_hour_from_the_last_close_of_the_previous_session() {
        // Friday 2025-03-07 21:15 bar closes at 21:30 (100), Monday 16:15 bar closes at 16:30 (101): +1 %
        let (fri, mon) = (NaiveDate::from_ymd_opt(2025, 3, 7).unwrap(), NaiveDate::from_ymd_opt(2025, 3, 10).unwrap());
        let (mut t, mut c) = bars(fri, (21, 15), &[100.0]);
        let (t2, c2) = bars(mon, (16, 15), &[101.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]);
        t.extend(t2);
        c.extend(c2);
        let signal_close = at(mon, 21, 0);
        let (r1, exit) = session("USOIL.cash", &t, &c, signal_close).unwrap();
        assert!((r1 - 0.01).abs() < 1e-12 && exit == at(mon, 21, 30));
        assert!(session("USOIL.cash", &t, &c, signal_close - M15).is_none() && session("EURUSD", &t, &c, signal_close).is_none());
    }

    #[test]
    fn bitcoin_uses_the_utc_day_whatever_new_york_summer_time() {
        // 2025-07-01 (server = UTC + 3): 00:00 UTC = 03:00 server, signal 23:30 UTC = 02:30 server next day
        let day = NaiveDate::from_ymd_opt(2025, 7, 1).unwrap();
        let (t, c) = bars(day, (2, 45), &[200.0, 0.0, 198.0]); // closes at 03:00, 03:15, 03:30 server
        let (r1, exit) = session("BTCUSD", &t, &c, at(day + Duration::days(1), 2, 30)).unwrap();
        assert!((r1 - (198.0 / 200.0 - 1.0)).abs() < 1e-12 && exit == at(day + Duration::days(1), 3, 0));
    }
}

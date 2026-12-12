//! Server clock (New York + 7 h) helpers: backend/config/ftmo_rules.py.
//!
//! Bar times are seconds since 1970 of the naive server clock, as the data files and pandas' "UTC" index hold them.

use chrono::{DateTime, Datelike, NaiveDate, NaiveDateTime, Timelike, Weekday};

pub const MINUTE: i64 = 60;
pub const M15: i64 = 15 * MINUTE;
pub const H4: i64 = 4 * 3600;
pub const D1: i64 = 86_400;

pub fn naive(t: i64) -> NaiveDateTime {
    DateTime::from_timestamp(t, 0).expect("bar time in range").naive_utc()
}

pub fn hour(t: i64) -> u32 {
    naive(t).hour()
}

/// pandas' Timestamp.isoformat() of a bar stamped "UTC".
pub fn iso(t: i64) -> String {
    naive(t).format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
}

fn nth_sunday(year: i32, month: u32, n: u32) -> NaiveDate {
    let first = NaiveDate::from_ymd_opt(year, month, 1).unwrap();
    let to_sunday = (7 - first.weekday().num_days_from_sunday()) % 7;
    first + chrono::Duration::days((to_sunday + 7 * (n - 1)) as i64)
}

/// `_server_hours_ahead_of_utc`: 2 in New York winter, 3 in summer, read at New York 05:00 of the server day.
/// shortcut: the US rule in force since 2007 (second Sunday of March to first Sunday of November); the data starts in 2020.
pub fn server_hours_ahead_of_utc(day: NaiveDate) -> i64 {
    assert!(day.year() >= 2007, "US DST rule before 2007 not ported");
    let summer = day >= nth_sunday(day.year(), 3, 2) && day < nth_sunday(day.year(), 11, 1);
    if summer { 3 } else { 2 }
}

/// `utc_day`: the UTC day live's date.today() read at this server time.
pub fn utc_day(t: i64) -> NaiveDate {
    let server = naive(t);
    (server - chrono::Duration::hours(server_hours_ahead_of_utc(server.date()))).date()
}

pub fn server_day(t: i64) -> NaiveDate {
    naive(t).date()
}

const PRE_CLOSE_HOURS: f64 = 2.0;

/// `pre_close_block`: a new trade is gap trading two hours or less before a closure (UKOIL daily, the rest weekly).
pub fn pre_close_block(symbol: &str, t: i64) -> bool {
    let sym = symbol.to_uppercase();
    if sym.contains("BTC") {
        return false;
    }
    let at = naive(t);
    let late = at.hour() as f64 >= 24.0 - PRE_CLOSE_HOURS;
    (sym.contains("UKOIL") && late) || (at.weekday() == Weekday::Fri && late)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn new_york_dst_days() {
        // 2024: summer time from Sunday 10 March to Sunday 3 November.
        let d = |m, d| NaiveDate::from_ymd_opt(2024, m, d).unwrap();
        assert_eq!(server_hours_ahead_of_utc(d(3, 9)), 2);
        assert_eq!(server_hours_ahead_of_utc(d(3, 10)), 3);
        assert_eq!(server_hours_ahead_of_utc(d(11, 2)), 3);
        assert_eq!(server_hours_ahead_of_utc(d(11, 3)), 2);
    }

    #[test]
    fn utc_day_and_closures() {
        let t = |s: &str| NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M").unwrap().and_utc().timestamp();
        assert_eq!(utc_day(t("2024-07-01 02:30")), NaiveDate::from_ymd_opt(2024, 6, 30).unwrap()); // summer: -3 h
        assert_eq!(utc_day(t("2024-01-02 02:30")), NaiveDate::from_ymd_opt(2024, 1, 2).unwrap()); // winter: -2 h
        assert!(pre_close_block("EURUSD", t("2024-07-05 22:00"))); // Friday 22:00
        assert!(!pre_close_block("EURUSD", t("2024-07-04 22:00"))); // Thursday
        assert!(pre_close_block("UKOIL.cash", t("2024-07-04 23:45")));
        assert!(!pre_close_block("BTCUSD", t("2024-07-05 23:00")));
    }
}

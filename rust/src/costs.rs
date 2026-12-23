//! Execution costs and swaps: backend/backtesting/engine.py (SYMBOL_EXECUTION, commission, spread by hour, swaps).
//!
//! shortcut: the tables are copied from engine.py, so an edit there must be made here too until the Python side is
//! retired (step 3); research/rust_port/compare.py would show the drift as different trades.

use crate::clock;
use crate::pyfloat;
use chrono::{Datelike, NaiveDate, Weekday};
use std::collections::HashMap;
use std::path::Path;

#[derive(Clone, Copy, Debug)]
pub struct Execution {
    pub spread_pips: f64,
    pub slippage_pips: f64,
    pub pip_size: f64,
    pub pip_value_per_lot: f64,
}

const fn ex(spread_pips: f64, slippage_pips: f64, pip_size: f64, pip_value_per_lot: f64) -> Execution {
    Execution { spread_pips, slippage_pips, pip_size, pip_value_per_lot }
}

pub const DEFAULT_EXECUTION: Execution = ex(1.5, 0.5, 0.0001, 10.0);

/// `SYMBOL_EXECUTION`, or None for a symbol it lacks.
pub fn symbol_execution(symbol: &str) -> Option<Execution> {
    Some(match symbol {
        "EURUSD" => ex(0.1, 0.3, 0.0001, 10.0),
        "GBPUSD" => ex(0.41, 0.3, 0.0001, 10.0),
        "AUDUSD" => ex(0.34, 0.3, 0.0001, 10.0),
        "NZDUSD" => ex(0.46, 0.4, 0.0001, 10.0),
        "USDCAD" => ex(0.48, 0.4, 0.0001, 7.14),
        "USDCHF" => ex(0.51, 0.4, 0.0001, 12.18),
        "USDJPY" => ex(0.44, 0.3, 0.01, 6.3),
        "EURJPY" => ex(0.89, 0.4, 0.01, 6.3),
        "GBPJPY" => ex(2.04, 0.5, 0.01, 6.3),
        "AUDJPY" => ex(0.99, 0.4, 0.01, 6.3),
        "XAUUSD" => ex(4.49, 1.0, 0.1, 10.0),
        "XAGUSD" => ex(4.28, 1.0, 0.01, 50.0),
        "US30.cash" => ex(2.39, 1.0, 1.0, 1.0),
        "US100.cash" => ex(1.8, 1.0, 1.0, 1.0),
        "US500.cash" => ex(0.6, 0.5, 1.0, 1.0),
        "USOIL.cash" => ex(0.77, 1.0, 0.1, 10.0),
        "UKOIL.cash" => ex(0.7, 1.0, 0.1, 10.0),
        "BTCUSD" => ex(1.36, 2.0, 1.0, 1.0),
        _ => return None,
    })
}

pub fn execution(symbol: &str) -> Execution {
    symbol_execution(symbol).unwrap_or(DEFAULT_EXECUTION)
}

const FOREX_COMMISSION_PER_LOT: f64 = 5.0;
const COMMISSION_PER_LOT: f64 = 6.0;
const BTC_COMMISSION_RATE: f64 = 0.00065;
const FOREX_CURRENCIES: [&str; 8] = ["EUR", "USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF"];

/// `commission_per_lot`: round trip in dollars.
pub fn commission_per_lot(symbol: &str, price: f64) -> f64 {
    if price > 0.0 && symbol.to_uppercase().starts_with("BTC") {
        return price * BTC_COMMISSION_RATE;
    }
    if symbol.ends_with(".cash") {
        return 0.0;
    }
    let fx = |part: Option<&str>| part.is_some_and(|c| FOREX_CURRENCIES.contains(&c));
    if fx(symbol.get(..3)) && fx(symbol.get(3..)) { FOREX_COMMISSION_PER_LOT } else { COMMISSION_PER_LOT }
}

pub const MAX_COST_SHARE_OF_STOP: f64 = 0.15;

/// Data files the Python side reads, read from the same place.
pub struct CostData {
    spread_by_hour: HashMap<String, Vec<f64>>,
    /// area -> (months "YYYY-MM", rates as fractions)
    policy_rates: HashMap<String, (Vec<String>, Vec<f64>)>,
}

impl CostData {
    pub fn load(backend_dir: &Path) -> Result<CostData, String> {
        let spread_path = backend_dir.join("backtesting").join("spread_by_hour.json");
        let text = std::fs::read_to_string(&spread_path).map_err(|e| format!("{}: {e}", spread_path.display()))?;
        let spread_by_hour: HashMap<String, Vec<f64>> =
            serde_json::from_str(&text).map_err(|e| format!("{}: {e}", spread_path.display()))?;
        if let Some((sym, hours)) = spread_by_hour.iter().find(|(_, h)| h.len() != 24) {
            return Err(format!("{}: {sym} has {} hours", spread_path.display(), hours.len()));
        }

        let rates_path = backend_dir.join("config").join("policy_rates.csv");
        let text = std::fs::read_to_string(&rates_path).map_err(|e| format!("{}: {e}", rates_path.display()))?;
        let mut lines = text.lines().filter(|l| !l.starts_with('#'));
        let header: Vec<&str> = lines.next().ok_or("policy_rates.csv: no header")?.split(',').collect();
        let mut policy_rates: HashMap<String, (Vec<String>, Vec<f64>)> =
            header[1..].iter().map(|a| (a.to_string(), (Vec::new(), Vec::new()))).collect();
        for line in lines {
            let cells: Vec<&str> = line.split(',').collect();
            for (k, area) in header.iter().enumerate().skip(1) {
                let rate: f64 = cells[k].parse().map_err(|e| format!("policy_rates.csv {line:?}: {e}"))?;
                let entry = policy_rates.get_mut(*area).unwrap();
                entry.0.push(cells[0].to_string());
                entry.1.push(rate / 100.0);
            }
        }
        Ok(CostData { spread_by_hour, policy_rates })
    }

    /// `spread_at`: price units at a server-clock hour.
    pub fn spread_at(&self, symbol: &str, hour: u32) -> f64 {
        match self.spread_by_hour.get(symbol) {
            Some(hours) if !hours.is_empty() => hours[hour as usize],
            _ => {
                let spec = execution(symbol);
                spec.spread_pips * spec.pip_size
            }
        }
    }

    /// `cost_share_of_stop`: round trip as the validator charges it, over the stop.
    pub fn cost_share_of_stop(&self, symbol: &str, entry: f64, stop: f64, hour: u32) -> f64 {
        let spec = execution(symbol);
        let cost = self.spread_at(symbol, hour)
            + spec.slippage_pips * spec.pip_size
            + commission_per_lot(symbol, entry) * spec.pip_size / spec.pip_value_per_lot;
        cost / (entry - stop).abs().max(1e-12)
    }

    /// `_policy_rate`: a month's figure counts from the next month.
    pub fn policy_rate(&self, currency: Option<&str>, when: NaiveDate) -> Option<f64> {
        let area = match currency? {
            "USD" => "US",
            "EUR" => "XM",
            "GBP" => "GB",
            "JPY" => "JP",
            "AUD" => "AU",
            "NZD" => "NZ",
            "CAD" => "CA",
            "CHF" => "CH",
            _ => return None,
        };
        let (months, values) = &self.policy_rates[area];
        let (y, m) = if when.month() == 1 { (when.year() - 1, 12) } else { (when.year(), when.month() - 1) };
        let known = format!("{y:04}-{m:02}");
        let right = months.partition_point(|month| month.as_str() <= known.as_str()); // bisect_right
        Some(values[right.saturating_sub(1)])
    }

    /// `_rate_gap`: base minus quote rate; metals, indices and oil: minus the dollar rate.
    fn rate_gap(&self, symbol: &str, when: NaiveDate) -> f64 {
        let (base, quote) = if symbol.len() == 6 && symbol.chars().all(|c| c.is_alphabetic()) {
            (Some(&symbol[..3]), &symbol[3..6])
        } else {
            (None, "USD")
        };
        let Some(quote_rate) = self.policy_rate(Some(quote), when) else { return 0.0 };
        self.policy_rate(base, when).unwrap_or(0.0) - quote_rate
    }

    /// `swap_amount`: swap of a position in dollars, negative when it costs. opened, closed: server time.
    pub fn swap_amount(&self, symbol: &str, buying: bool, lots: f64, opened: i64, closed: i64, price: f64) -> f64 {
        let per_lot = if symbol == "BTCUSD" {
            price * BTC_SWAP_PCT_PER_YEAR / 100.0 / 360.0
        } else {
            let (long_swap, short_swap) = swap_per_lot(symbol).unwrap_or((0.0, 0.0));
            let mut per_lot = if buying { long_swap } else { short_swap };
            if let Some(ref_price) = swap_ref_price(symbol) {
                if price != 0.0 {
                    let spec = execution(symbol);
                    let notional = price * spec.pip_value_per_lot / spec.pip_size;
                    let gap = self.rate_gap(symbol, clock::server_day(opened)) - self.rate_gap(symbol, swap_ref_day());
                    let sign = if buying { 1.0 } else { -1.0 };
                    per_lot = per_lot * price / ref_price + sign * notional / 360.0 * gap;
                }
            }
            per_lot
        };
        pyfloat::round(rollover_charges(symbol, opened, closed) as f64 * per_lot * lots, 2)
    }
}

const BTC_SWAP_PCT_PER_YEAR: f64 = -30.0;

/// `SWAP_PER_LOT`: dollars per lot per night (long, short).
fn swap_per_lot(symbol: &str) -> Option<(f64, f64)> {
    Some(match symbol {
        "EURUSD" => (-10.11, 0.52),
        "GBPUSD" => (-5.17, -4.73),
        "AUDUSD" => (-3.38, -5.39),
        "NZDUSD" => (-4.72, -0.47),
        "USDCAD" => (0.71, -8.74),
        "USDCHF" => (4.55, -20.82),
        "USDJPY" => (1.81, -13.82),
        "EURJPY" => (0.93, -7.01),
        "GBPJPY" => (2.44, -15.47),
        "AUDJPY" => (1.71, -8.59),
        "XAUUSD" => (-65.00, -30.00),
        "XAGUSD" => (-69.60, -9.45),
        "US30.cash" => (-12.48, 0.39),
        "US100.cash" => (-6.37, 0.09),
        "US500.cash" => (-1.71, -0.03),
        "USOIL.cash" => (1.25, -6.62),
        "UKOIL.cash" => (2.46, -11.99),
        _ => return None,
    })
}

/// `SWAP_REF_PRICE`: prices of 2026-11-28, the day the swaps were read.
fn swap_ref_price(symbol: &str) -> Option<f64> {
    Some(match symbol {
        "EURUSD" => 1.09319,
        "GBPUSD" => 1.30919,
        "AUDUSD" => 0.66457,
        "NZDUSD" => 0.54648,
        "USDCAD" => 1.42483,
        "USDCHF" => 0.83610,
        "USDJPY" => 159.563,
        "EURJPY" => 174.436,
        "GBPJPY" => 208.897,
        "AUDJPY" => 106.042,
        "XAUUSD" => 3654.14,
        "XAGUSD" => 43.717,
        "US30.cash" => 50807.76,
        "US100.cash" => 26705.33,
        "US500.cash" => 7298.95,
        "USOIL.cash" => 84.177,
        "UKOIL.cash" => 93.301,
        _ => return None,
    })
}

fn swap_ref_day() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 11, 28).unwrap() // SWAP_REF_TIME
}

/// `rollover_charges`: nights charged between two server times, 3 on the triple day, none after Saturday or Sunday.
pub fn rollover_charges(symbol: &str, opened: i64, closed: i64) -> i64 {
    let triple = if symbol.ends_with(".cash") || symbol == "BTCUSD" { Weekday::Fri } else { Weekday::Wed };
    let (mut day, last) = (clock::server_day(opened), clock::server_day(closed));
    let mut charges = 0;
    while day < last {
        if day.weekday().num_days_from_monday() < 5 {
            charges += if day.weekday() == triple { 3 } else { 1 };
        }
        day = day.succ_opt().unwrap();
    }
    charges
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commission_and_rollovers() {
        assert_eq!(commission_per_lot("US100.cash", 20000.0), 0.0);
        assert_eq!(commission_per_lot("UKOIL.cash", 90.0), 0.0);
        assert_eq!(commission_per_lot("EURUSD", 1.1), 5.0);
        assert_eq!(commission_per_lot("XAUUSD", 3600.0), 6.0);
        assert_eq!(commission_per_lot("BTCUSD", 0.0), 6.0);
        assert_eq!(commission_per_lot("BTCUSD", 100_000.0), 65.0);
        let t = |s: &str| chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M").unwrap().and_utc().timestamp();
        // Tuesday to Thursday: Tuesday night 1, Wednesday night 3 (forex triple day).
        assert_eq!(rollover_charges("EURUSD", t("2024-07-02 10:00"), t("2024-07-04 10:00")), 4);
        // Friday to Monday on an index: Friday is its triple day, the weekend days count nothing.
        assert_eq!(rollover_charges("US100.cash", t("2024-07-05 10:00"), t("2024-07-08 10:00")), 3);
    }
}

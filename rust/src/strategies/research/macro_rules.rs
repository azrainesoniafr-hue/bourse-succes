//! Two macro rules on FRED data, Rust only, never in paper or live (research/macro_2026_12_19/PLAN.md). Every value
//! is read as known at the bar's open (`Series::known`: first release, from its publication on).

use super::market::{resample, weekday, Market, Sig, DAY};
use super::rules::atr;
use crate::macro_data::{series, Series};

const NY_10H: i64 = 600;
const NY_16H: i64 = 960;
const LAG: usize = 20;
const VIX_FLAT: f64 = 30.0;
const VIX_CALM: f64 = 20.0;

/// +1: the symbol rises when US yields and the dollar rise together, -1: it falls (fixed before any run).
pub fn usd_sign(symbol: &str) -> Option<i64> {
    match symbol.trim_end_matches(".cash") {
        "USDJPY" | "USDCAD" | "USDCHF" | "EURJPY" | "GBPJPY" | "AUDJPY" => Some(1),
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" | "XAUUSD" | "XAGUSD" | "US30" | "US100" | "US500" | "BTCUSD"
        | "USOIL" | "UKOIL" => Some(-1),
        _ => None,
    }
}

fn last(s: &Series, t: i64) -> Option<f64> {
    s.known(t).last().copied()
}

fn change(s: &Series, t: i64) -> Option<f64> {
    let v = s.known(t);
    (v.len() > LAG).then(|| v[v.len() - 1] - v[v.len() - 1 - LAG])
}

const H4: i64 = 4 * 3600;

/// ATR(14) of the last finished bar of `secs` (a server day or H4) before each bar (NaN before the first).
fn atr_before(m: &Market, secs: i64) -> Vec<f64> {
    let b = resample(m, secs);
    let a = atr(&b.h, &b.l, &b.c, 14);
    let mut out = vec![f64::NAN; m.n];
    let mut k = 0;
    for i in 0..m.n {
        while k < b.len() && b.nxt[k] <= i {
            k += 1;
        }
        if k > 0 {
            out[i] = a[k - 1];
        }
    }
    out
}

/// +1 when the 10-year yield and the broad dollar both rose over the last 20 releases, -1 when both fell, 0
/// otherwise or when the VIX is above 30.
pub fn regime(t: i64, dgs10: &Series, dollar: &Series, vix: &Series) -> i64 {
    match (change(dgs10, t), change(dollar, t), last(vix, t)) {
        (Some(dy), Some(dd), Some(v)) if v <= VIX_FLAT => {
            if dy > 0.0 && dd > 0.0 {
                1
            } else if dy < 0.0 && dd < 0.0 {
                -1
            } else {
                0
            }
        }
        _ => 0,
    }
}

/// MACRO_RATE_DOLLAR: each weekday at the first bar from 10:00 New York, the side of the regime for this symbol;
/// held until a 10:00 decision gives another side, stop 3 daily ATR(14), no target.
pub fn rate_dollar(m: &Market) -> Sig {
    rate_dollar_with(m, series("DGS10"), series("DTWEXBGS"), series("VIXCLS"))
}

pub fn rate_dollar_with(m: &Market, dgs10: &Series, dollar: &Series, vix: &Series) -> Sig {
    bias(m, |t| regime(t, dgs10, dollar, vix), DAY, 3.0)
}

/// MACRO_RATE_DOLLAR_H4 (2026-12-20): MACRO_RATE_DOLLAR with a stop of 1.5 ATR(14) of H4 bars.
pub fn rate_dollar_h4(m: &Market) -> Sig {
    let (dgs10, dollar, vix) = (series("DGS10"), series("DTWEXBGS"), series("VIXCLS"));
    bias(m, |t| regime(t, dgs10, dollar, vix), H4, 1.5)
}

/// +1 when the 10-year real yield (DFII10) is above its value 20 releases earlier, -1 below, 0 otherwise or when
/// the VIX is above 30.
pub fn real_regime(t: i64, dfii10: &Series, vix: &Series) -> i64 {
    match (change(dfii10, t), last(vix, t)) {
        (Some(d), Some(v)) if v <= VIX_FLAT => (d > 0.0) as i64 - (d < 0.0) as i64,
        _ => 0,
    }
}

/// MACRO_REAL_RATE (2026-12-20): as MACRO_RATE_DOLLAR_H4 on the real-yield regime alone.
pub fn real_rate(m: &Market) -> Sig {
    let (dfii10, vix) = (series("DFII10"), series("VIXCLS"));
    bias(m, |t| real_regime(t, dfii10, vix), H4, 1.5)
}

/// Each weekday at the first bar from 10:00 New York, the side of `regime_at` for this symbol; held until a 10:00
/// decision gives another side; stop `mult` ATR(14) of `secs` bars from the last close, no target.
fn bias(m: &Market, regime_at: impl Fn(i64) -> i64, secs: i64, mult: f64) -> Sig {
    let mut sig = Sig::blank(m.n);
    let Some(sign) = usd_sign(&m.name) else { return sig };
    let a = atr_before(m, secs);
    for k in 1..m.n {
        let first_from_10 = m.ny_min[k] >= NY_10H && (m.ny_day[k - 1] != m.ny_day[k] || m.ny_min[k - 1] < NY_10H);
        if !first_from_10 || m.ny_min[k] >= NY_16H || weekday(m.ny_t(k)) >= 5 {
            continue;
        }
        let side = regime_at(m.t[k]) * sign;
        sig.exit_long[k] = side != 1;
        sig.exit_short[k] = side != -1;
        if side != 0 && a[k].is_finite() {
            sig.place(k, side, m.c[k - 1] - side as f64 * mult * a[k], f64::NAN, m.n as i64, f64::NAN);
        }
    }
    sig
}

/// MACRO_RELEASE_DRIFT: on CPI and NFP days (08:30 New York, first release), the move of the 08:30 and 08:45 bars;
/// at the 09:00 bar, its side when the VIX is at most 20 and the 10y-2y curve not inverted, the other side when the
/// VIX is above 20 and the curve inverted, nothing otherwise. Stop 1 daily ATR(14), out at 16:00 New York.
pub fn release_drift(m: &Market) -> Sig {
    let events: Vec<i64> = ["CPIAUCSL", "PAYEMS"].iter().flat_map(|s| series(s).known_from.iter().copied()).collect();
    release_drift_with(m, &events, series("VIXCLS"), series("T10Y2Y"))
}

pub fn release_drift_with(m: &Market, events: &[i64], vix: &Series, curve: &Series) -> Sig {
    let mut sig = Sig::blank(m.n);
    let a = atr_before(m, DAY);
    for &e in events {
        let i0 = m.t.partition_point(|&x| x < e);
        // the 08:30, 08:45 and 09:00 bars, back to back
        if i0 + 2 >= m.n || m.t[i0] != e || m.t[i0 + 1] != e + 900 || m.t[i0 + 2] != e + 1800 {
            continue;
        }
        let k = i0 + 2;
        let (Some(v), Some(c)) = (last(vix, m.t[k]), last(curve, m.t[k])) else { continue };
        let mode = match (v <= VIX_CALM, c >= 0.0) {
            (true, true) => 1,
            (false, false) => -1,
            _ => continue,
        };
        let r = m.c[i0 + 1] - m.o[i0];
        if r == 0.0 || !a[k].is_finite() {
            continue;
        }
        let side = mode * if r > 0.0 { 1 } else { -1 };
        let out = (k + 1..m.n).find(|&j| m.ny_min[j] >= NY_16H || m.ny_day[j] != m.ny_day[k]).unwrap_or(m.n);
        sig.place(k, side, m.c[i0 + 1] - side as f64 * a[k], f64::NAN, out as i64, f64::NAN);
    }
    sig
}

#[cfg(test)]
mod tests {
    use super::*;

    const H: i64 = 3600;
    const NY: i64 = 7 * H; // server = New York + 7 h

    /// M15 bars on the server clock from `start`, rising by 1 a bar from 100.
    fn market(name: &str, start: i64, n: usize) -> Market {
        let t: Vec<i64> = (0..n as i64).map(|k| start + k * 900).collect();
        let c: Vec<f64> = (0..n).map(|k| 100.0 + k as f64).collect();
        let o: Vec<f64> = c.iter().map(|x| x - 1.0).collect();
        Market::new(name, t, o, c.iter().map(|x| x + 0.5).collect(), c.iter().map(|x| x - 1.5).collect(), c)
    }

    fn flat(from: i64, v: f64) -> Series {
        Series::new(vec![from], vec![v])
    }

    #[test]
    fn every_validation_symbol_has_a_side() {
        for s in ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash",
            "AUDUSD", "NZDUSD", "US500.cash", "USDCAD", "USDCHF", "AUDJPY", "BTCUSD", "USOIL.cash", "UKOIL.cash"]
        {
            assert!(usd_sign(s).is_some(), "{s}");
        }
    }

    #[test]
    fn the_regime_counts_from_publication_only() {
        // 21 releases rising by 0.1, the 21st published at t = 1000
        let mut from: Vec<i64> = (0..21).map(|k| k * 10).collect();
        from[20] = 1000;
        let up = Series::new(from.clone(), (0..21).map(|k| k as f64 / 10.0).collect());
        let vix = flat(0, 15.0);
        assert_eq!(regime(999, &up, &up, &vix), 0); // only 20 releases known yet
        assert_eq!(regime(1000, &up, &up, &vix), 1);
        let down = Series::new(from, (0..21).map(|k| -(k as f64)).collect());
        assert_eq!(regime(1000, &down, &down, &vix), -1);
        assert_eq!(regime(1000, &up, &down, &vix), 0);
        assert_eq!(regime(1000, &up, &up, &flat(0, 31.0)), 0);
    }

    #[test]
    fn the_real_rate_regime_is_the_sign_of_its_20_release_change() {
        let up = Series::new((0..21).collect(), (0..21).map(|k| k as f64 / 100.0).collect());
        let down = Series::new((0..21).collect(), (0..21).map(|k| -(k as f64)).collect());
        let vix = flat(0, 15.0);
        assert_eq!(real_regime(20, &up, &vix), 1);
        assert_eq!(real_regime(19, &up, &vix), 0); // 20 releases known only
        assert_eq!(real_regime(20, &down, &vix), -1);
        assert_eq!(real_regime(20, &flat(0, 1.0), &vix), 0);
        assert_eq!(real_regime(20, &up, &flat(0, 30.5)), 0);
    }

    #[test]
    fn an_h4_stop_is_tighter_than_three_daily_atr() {
        let m = market("XAUUSD", 1_704_672_000 + NY, 5 * 96);
        let up = Series::new((0..21).collect(), (0..21).map(|k| k as f64).collect());
        let (d, h) = (bias(&m, |t| regime(t, &up, &up, &flat(0, 15.0)), DAY, 3.0), bias(&m, |t| regime(t, &up, &up, &flat(0, 15.0)), H4, 1.5));
        let k = (0..m.n).rev().find(|&i| d.entry[i] != 0).unwrap();
        assert_eq!((d.entry[k], h.entry[k]), (-1, -1)); // gold short when rates and dollar rise
        assert!(m.c[k - 1] < h.sl[k] && h.sl[k] < d.sl[k]);
    }

    #[test]
    fn rate_dollar_decides_once_a_day_at_ten_new_york() {
        // 2024-01-08 (a Monday) 00:00 New York, 5 days of M15 bars
        let monday = 1_704_672_000 + NY;
        let m = market("EURUSD", monday, 5 * 96);
        let from: Vec<i64> = (0..21).map(|k| k).collect();
        let up = Series::new(from, (0..21).map(|k| k as f64).collect());
        let sig = rate_dollar_with(&m, &up, &up, &flat(0, 15.0));
        let entries: Vec<usize> = (0..m.n).filter(|&i| sig.entry[i] != 0).collect();
        assert_eq!(entries.len(), 4, "Tue-Fri: on the first Monday no server day has finished for the ATR");
        for &k in &entries {
            assert_eq!(m.ny_min[k], NY_10H);
            assert_eq!(sig.entry[k], -1); // rates and dollar up: EURUSD short
            assert!(sig.sl[k] > m.c[k - 1]);
            assert!(sig.exit_long[k] && !sig.exit_short[k]);
        }
        assert!(rate_dollar_with(&market("XYZ", monday, 96), &flat(0, 1.0), &flat(0, 1.0), &flat(0, 1.0)).entry.iter().all(|&x| x == 0));
    }

    #[test]
    fn release_drift_follows_in_calm_fades_in_stress_and_skips_mixed() {
        let monday = 1_704_672_000 + NY; // 2024-01-08 00:00 New York
        let m = market("US500.cash", monday, 3 * 96);
        let release = monday + DAY + 8 * H + 30 * 60; // Tuesday 08:30 New York
        let at = |vix: f64, curve: f64| {
            let s = release_drift_with(&m, &[release], &flat(0, vix), &flat(0, curve));
            (0..m.n).find(|&i| s.entry[i] != 0).map(|k| (k, s.entry[k], s.exit_at[k]))
        };
        let (k, side, out) = at(15.0, 0.5).expect("an entry");
        assert_eq!((m.t[k], side), (release + 1800, 1)); // 09:00 bar, the bars rise
        assert_eq!(m.ny_min[out as usize], NY_16H);
        assert_eq!(at(25.0, -0.2).map(|x| x.1), Some(-1));
        assert_eq!(at(15.0, -0.2), None);
        assert_eq!(at(25.0, 0.5), None);
        // a VIX published after the entry bar is not known yet
        let late = release_drift_with(&m, &[release], &flat(release + 1801, 15.0), &flat(0, 0.5));
        assert!(late.entry.iter().all(|&x| x == 0));
    }
}

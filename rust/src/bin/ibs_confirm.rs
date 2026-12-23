//! Confirmation test of the daily IBS rule on indices never read before (research/ibs_confirm_2026_12_23/PLAN.md).
//! Research only: nothing in the bot reads it.
//!
//! ibs_confirm <folder of <SYMBOL>_D1.csv> <costs.json> <SYM1,SYM2,..>
//!
//! After a daily close in the low 20 % of its range, buy the next daily open, stop 2 ATR(14) under that close, out at
//! that day's close. One line per index and per year on stdout, then the plan's five conditions and the verdict.

use botcore::costs::MAX_COST_SHARE_OF_STOP;
use botcore::indicators::{com_from_alpha, ewm_mean};
use chrono::{Datelike, NaiveDate, Weekday};
use std::collections::BTreeMap;
use std::path::Path;

const IBS_MAX: f64 = 0.2;
const STOP_ATR: f64 = 2.0;
const WARMUP: usize = 14;
const MAX_GAP_DAYS: i64 = 5; // the next bar further away than a long weekend is a hole in the data, not the next day
const MIN_TRADES: usize = 30; // an index with fewer counts as not positive

const T_DAY_MIN: f64 = 2.5;
const NET_MIN: f64 = 0.03;
const POSITIVE_MIN: usize = 5;

#[derive(Default)]
struct Daily {
    day: Vec<NaiveDate>,
    o: Vec<f64>,
    h: Vec<f64>,
    l: Vec<f64>,
    c: Vec<f64>,
}

/// Price units: spread paid at the entry, slippage of the round trip, a long's swap a night (never a credit).
#[derive(Clone, Copy)]
struct Cost {
    spread: f64,
    slip: f64,
    swap: f64,
}

struct Trade {
    day: NaiveDate,
    gross: f64,
    net: f64,
    stress: f64,
    stopped: bool,
}

/// Weekend bars and bars without a range are not trading days.
fn load(path: &Path) -> Result<Daily, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut b = Daily::default();
    for (n, line) in text.lines().enumerate().skip(1) {
        let bad = || format!("{} line {}: {line:?}", path.display(), n + 1);
        let f: Vec<&str> = line.split(',').collect();
        let [day, o, h, l, c] = f[..] else { return Err(bad()) };
        let day = NaiveDate::parse_from_str(day, "%Y-%m-%d").map_err(|_| bad())?;
        let num = |s: &str| s.parse::<f64>().ok().filter(|x| *x > 0.0).ok_or_else(bad);
        let (o, h, l, c) = (num(o)?, num(h)?, num(l)?, num(c)?);
        if matches!(day.weekday(), Weekday::Sat | Weekday::Sun) || h <= l {
            continue;
        }
        if b.day.last().is_some_and(|last| *last >= day) {
            return Err(format!("{}: days not increasing at {day}", path.display()));
        }
        b.day.push(day);
        b.o.push(o);
        b.h.push(h);
        b.l.push(l);
        b.c.push(c);
    }
    Ok(b)
}

/// Wilder's ATR(14), as the research rules compute it (strategies::research::rules::atr, private to them).
fn atr14(b: &Daily) -> Vec<f64> {
    let tr: Vec<f64> = (0..b.c.len())
        .map(|i| {
            let prev = b.c[i.saturating_sub(1)];
            (b.h[i] - b.l[i]).max((b.h[i] - prev).abs()).max((b.l[i] - prev).abs())
        })
        .collect();
    ewm_mean(&tr, com_from_alpha(1.0 / 14.0))
}

fn trades(b: &Daily, cost: Cost) -> Vec<Trade> {
    let a = atr14(b);
    let mut out = Vec::new();
    for k in WARMUP..b.day.len().saturating_sub(1) {
        let i = k + 1;
        if (b.c[k] - b.l[k]) / (b.h[k] - b.l[k]) >= IBS_MAX || (b.day[i] - b.day[k]).num_days() > MAX_GAP_DAYS {
            continue;
        }
        let stop = b.c[k] - STOP_ATR * a[k];
        let paid = cost.spread + cost.slip;
        let risk = b.o[i] + cost.spread + cost.slip / 2.0 - stop;
        if b.o[i] <= stop || paid / risk > MAX_COST_SHARE_OF_STOP {
            continue; // opened through the stop, or costs over the bot's share of the stop
        }
        let stopped = b.l[i] <= stop;
        let moved = (if stopped { stop } else { b.c[i] }) - b.o[i];
        let nights = if b.day[i].weekday() == Weekday::Fri { 3.0 } else { 1.0 };
        out.push(Trade {
            day: b.day[i],
            gross: moved / risk,
            net: (moved - paid) / risk,
            stress: (moved - 2.0 * paid + nights * cost.swap) / risk,
            stopped,
        });
    }
    out
}

fn mean(x: &[f64]) -> f64 {
    x.iter().sum::<f64>() / x.len().max(1) as f64
}

fn t_stat(x: &[f64]) -> f64 {
    if x.len() < 2 {
        return 0.0;
    }
    let (n, m) = (x.len() as f64, mean(x));
    let var = x.iter().map(|v| (v - m).powi(2)).sum::<f64>() / (n - 1.0);
    if var > 0.0 { m / (var / n).sqrt() } else { 0.0 }
}

/// t of the daily means: the indices bought on the same day are one observation.
fn t_by_day(trades: &[Trade], value: fn(&Trade) -> f64) -> (usize, f64) {
    let mut days: BTreeMap<NaiveDate, Vec<f64>> = BTreeMap::new();
    for t in trades {
        days.entry(t.day).or_default().push(value(t));
    }
    let means: Vec<f64> = days.values().map(|v| mean(v)).collect();
    (means.len(), t_stat(&means))
}

fn cost_of(costs: &serde_json::Value, sym: &str) -> Result<Cost, String> {
    let get = |k: &str| costs[sym][k].as_f64().ok_or_else(|| format!("costs: {sym} has no {k}"));
    let day = get("day")?;
    Ok(Cost { spread: get("open15")?.max(get("first")?).max(day), slip: day, swap: get("swap_long_points")?.min(0.0) })
}

fn run(dir: &Path, costs: &Path, symbols: &[&str]) -> Result<(), String> {
    let text = std::fs::read_to_string(costs).map_err(|e| format!("{}: {e}", costs.display()))?;
    let costs: serde_json::Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    let mut all: Vec<Trade> = Vec::new();
    let mut positive = 0;
    println!("| Index | Bars from | Trades | Stopped | Gross R | Cost R | Net R | t | Net R, stress |");
    println!("|---|---|---|---|---|---|---|---|---|");
    for sym in symbols {
        let b = load(&dir.join(format!("{sym}_D1.csv")))?;
        let tr = trades(&b, cost_of(&costs, sym)?);
        let of = |f: fn(&Trade) -> f64| tr.iter().map(f).collect::<Vec<f64>>();
        let (g, n, s) = (of(|t| t.gross), of(|t| t.net), of(|t| t.stress));
        positive += usize::from(tr.len() >= MIN_TRADES && mean(&n) > 0.0);
        println!(
            "| {sym} | {} | {} | {} | {:+.4} | {:.4} | {:+.4} | {:+.2} | {:+.4} |",
            b.day[0],
            tr.len(),
            tr.iter().filter(|t| t.stopped).count(),
            mean(&g),
            mean(&g) - mean(&n),
            mean(&n),
            t_stat(&n),
            mean(&s)
        );
        all.extend(tr);
    }
    let mut years: BTreeMap<i32, Vec<f64>> = BTreeMap::new();
    for t in &all {
        years.entry(t.day.year()).or_default().push(t.net);
    }
    println!("\n| Year | Trades | Net R |\n|---|---|---|");
    for (y, v) in &years {
        println!("| {y} | {} | {:+.4} |", v.len(), mean(v));
    }

    let of = |f: fn(&Trade) -> f64| all.iter().map(f).collect::<Vec<f64>>();
    let (gross, net, stress) = (of(|t| t.gross), of(|t| t.net), of(|t| t.stress));
    let early: Vec<f64> = all.iter().filter(|t| t.day.year() < 2025).map(|t| t.net).collect();
    let (days, t) = t_by_day(&all, |t| t.net);
    let (_, t_gross) = t_by_day(&all, |t| t.gross);
    println!("\npooled: {} trades on {days} days, gross {:+.4} R (t by day {t_gross:+.2})", all.len(), mean(&gross));
    let checks = [
        (format!("1. t by day {t:+.3} >= {T_DAY_MIN}"), t >= T_DAY_MIN),
        (format!("2. net {:+.4} R >= +{NET_MIN}", mean(&net)), mean(&net) >= NET_MIN),
        (format!("3. net without 2025-2026 {:+.4} R > 0 ({} trades)", mean(&early), early.len()), mean(&early) > 0.0),
        (format!("4. net under stress {:+.4} R > 0", mean(&stress)), mean(&stress) > 0.0),
        (format!("5. positive indices {positive} >= {POSITIVE_MIN} of {}", symbols.len()), positive >= POSITIVE_MIN),
    ];
    for (line, ok) in &checks {
        println!("{line}: {}", if *ok { "PASS" } else { "FAIL" });
    }
    println!("VERDICT: {}", if checks.iter().all(|c| c.1) { "CONFIRMED" } else { "REJECTED" });
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 4 {
        eprintln!("usage: ibs_confirm <folder of D1 csv> <costs.json> <SYM1,SYM2,..>");
        std::process::exit(2);
    }
    if let Err(e) = run(Path::new(&args[1]), Path::new(&args[2]), &args[3].split(',').collect::<Vec<_>>()) {
        eprintln!("{e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn push(b: &mut Daily, day: NaiveDate, (o, h, l, c): (f64, f64, f64, f64)) {
        b.day.push(day);
        b.o.push(o);
        b.h.push(h);
        b.l.push(l);
        b.c.push(c);
    }

    /// 20 days of range 10 closing at the middle, a weak close at 101, then the traded day `gap` days later.
    fn bars(next: (f64, f64, f64, f64), gap: i64) -> Daily {
        let mut b = Daily::default();
        let start = NaiveDate::from_ymd_opt(2024, 1, 1).unwrap();
        for i in 0..20 {
            push(&mut b, start + chrono::Duration::days(i), (105.0, 110.0, 100.0, 105.0));
        }
        push(&mut b, start + chrono::Duration::days(20), (105.0, 110.0, 100.0, 101.0));
        push(&mut b, start + chrono::Duration::days(20 + gap), next);
        b
    }

    #[test]
    fn entry_stop_exit_and_costs() {
        let cost = Cost { spread: 0.5, slip: 0.2, swap: -0.1 };
        // stop = 101 - 2 x 10 = 81; bought at 102 + 0.5 + 0.1 = 102.6, risk 21.6; closed at 106 on a Monday
        let t = trades(&bars((102.0, 107.0, 95.0, 106.0), 1), cost);
        assert_eq!(t.len(), 1);
        assert!((t[0].gross - 4.0 / 21.6).abs() < 1e-12 && !t[0].stopped);
        assert!((t[0].net - 3.3 / 21.6).abs() < 1e-12);
        assert!((t[0].stress - (4.0 - 1.4 - 0.1) / 21.6).abs() < 1e-12);
        let t = trades(&bars((102.0, 103.0, 80.0, 90.0), 1), cost);
        assert!(t[0].stopped && (t[0].gross + 21.0 / 21.6).abs() < 1e-12); // out at the stop, not at the close
        assert!(trades(&bars((80.0, 90.0, 79.0, 85.0), 1), cost).is_empty()); // opened through the stop
        assert!(trades(&bars((102.0, 107.0, 95.0, 106.0), 6), cost).is_empty()); // hole in the data
        assert!(trades(&bars((102.0, 107.0, 95.0, 106.0), 1), Cost { spread: 4.0, ..cost }).is_empty()); // cost gate
    }

    #[test]
    fn same_day_trades_are_one_observation() {
        let tr = |n, net| Trade { day: NaiveDate::from_ymd_opt(2024, 1, n).unwrap(), gross: net, net, stress: net, stopped: false };
        let (days, t) = t_by_day(&[tr(1, 1.0), tr(1, 3.0), tr(2, 1.0), tr(3, 0.0)], |t| t.net);
        assert_eq!(days, 3); // means 2, 1, 0: mean 1, sd 1
        assert!((t - 3f64.sqrt()).abs() < 1e-12);
    }
}

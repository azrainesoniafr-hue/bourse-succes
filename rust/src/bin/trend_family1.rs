//! Edge campaign, family 1: Turtle System 2 on daily bars, 47 FTMO instruments
//! (research/edge_campaign_2026_12_23/PLAN_FAMILY1.md). Research only: nothing in the bot reads it.
//!
//! trend_family1 <folder of <SYMBOL>_D1.csv> <costs_family1.json> <backend dir> <trades.csv to write>
//!
//! Prints the plan's tables, its three gates and the verdict; the trades go to the csv for an independent check.

use botcore::costs::CostData;
use botcore::indicators::{com_from_alpha, ewm_mean, true_range};
use botcore::nprandom::Generator;
use botcore::reports::{judge, replay_account};
use botcore::sim::Trade as Booked;
use botcore::validation as val;
use chrono::{Datelike, NaiveDate, Weekday};
use serde_json::Value;
use std::collections::BTreeSet;
use std::path::Path;

const UNIVERSE: [(&str, &[&str]); 6] = [
    ("FX", &["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "USDJPY"]),
    ("Indices", &["US30.cash", "US100.cash", "US500.cash", "US2000.cash", "GER40.cash", "UK100.cash", "FRA40.cash",
                  "EU50.cash", "SPN35.cash", "N25.cash", "JP225.cash", "AUS200.cash", "HK50.cash"]),
    ("Metals", &["XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD", "XCUUSD"]),
    ("Energy", &["USOIL.cash", "UKOIL.cash", "NATGAS.cash", "HEATOIL.c"]),
    ("Agriculture", &["COCOA.c", "COFFEE.c", "CORN.c", "SOYBEAN.c", "WHEAT.c", "COTTON.c", "SUGAR.c"]),
    ("Crypto", &["BTCUSD", "ETHUSD", "LTCUSD", "XRPUSD", "ADAUSD", "DASHUSD", "DOTUSD", "BCHUSD", "SOLUSD", "AVAUSD", "ETCUSD"]),
];
/// Already in this project's trend tests; the 31 others are shown apart.
const KNOWN: [&str; 16] = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "USDJPY", "US30.cash", "US100.cash",
                           "US500.cash", "XAUUSD", "XAGUSD", "USOIL.cash", "UKOIL.cash", "BTCUSD", "ETHUSD"];

const ENTRY_DAYS: usize = 55;
const EXIT_DAYS: usize = 20;
const STOP_ATR: f64 = 2.0;
const WARMUP: usize = 75;
const MAX_GAP_DAYS: i64 = 5;
const DRAWS: usize = 1_000;
const SEED: u32 = 7;
const N_TRIALS: u64 = 59_069;
const WEEKS_A_YEAR: f64 = 365.25 / 7.0;

// per instrument and week
const GROSS: usize = 0;
const NET: usize = 1;
const STRESS: usize = 2;
const GROSS_LONG: usize = 3;
const NET_LONG: usize = 4;
type Week = [f64; 5];

fn cut() -> NaiveDate {
    NaiveDate::from_ymd_opt(2024, 10, 17).unwrap()
}

/// The day the costs were measured: the swaps' carry is the policy-rate gap of that day.
fn measured() -> NaiveDate {
    NaiveDate::from_ymd_opt(2026, 12, 23).unwrap()
}

/// Weeks since a Monday, Monday first.
fn week(day: NaiveDate) -> i64 {
    (i64::from(day.num_days_from_ce()) - 1).div_euclid(7)
}

#[derive(Default)]
struct Daily {
    day: Vec<NaiveDate>,
    o: Vec<f64>,
    h: Vec<f64>,
    l: Vec<f64>,
    c: Vec<f64>,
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
    if b.day.len() <= WARMUP + 1 {
        return Err(format!("{}: {} bars", path.display(), b.day.len()));
    }
    Ok(b)
}

/// Shares of the price, but `flat`, in price units; swaps are a night's, signed (minus = paid).
struct Cost {
    spread_slip: f64,
    commission: f64,
    flat: f64,
    swap_long: f64,
    swap_short: f64,
    /// (base, quote) whose policy-rate gap moves the carry; None: a fixed rate (crypto)
    carry: Option<(Option<String>, String)>,
}

impl Cost {
    fn of(costs: &Value, sym: &str, fx: bool) -> Result<Cost, String> {
        let c = &costs[sym];
        let num = |k: &str| c[k].as_f64().ok_or_else(|| format!("costs: {sym} has no {k}"));
        let text = |k: &str| c[k].as_str().ok_or_else(|| format!("costs: {sym} has no {k}"));
        let (price, quote) = (num("ref_price")?, text("currency")?);
        let (commission, flat) = match (text("commission_type")?, num("commission")?) {
            ("percent", pct) => (pct / 100.0, 0.0),
            ("flat_USD", 0.0) => (0.0, 0.0),
            ("flat_USD", usd) if fx && quote == "USD" => (0.0, usd / num("contract")?),
            ("flat_USD", usd) if fx => (usd / num("contract")?, 0.0), // one lot is a number of dollars
            other => return Err(format!("costs: {sym} commission {other:?}")),
        };
        let fixed = text("swap_type")? == "percentage";
        let night = |k: &str| num(k).map(|s| if fixed { s / 100.0 / 360.0 } else { s * c["point"].as_f64().unwrap() / price });
        // the Hong Kong dollar is pegged to the US dollar
        let quote = if quote == "HKD" { "USD" } else { quote }.to_string();
        Ok(Cost {
            spread_slip: (num("open15")? + num("day")?) / price,
            commission,
            flat,
            swap_long: night("swap_long")?,
            swap_short: night("swap_short")?,
            carry: (!fixed).then(|| (fx.then(|| sym[..3].to_string()), quote)),
        })
    }

    /// A night's swap, share of the price, for a position opened that day (as `CostData::swap_amount` moves it).
    fn night(&self, rates: &CostData, d: f64, day: NaiveDate) -> f64 {
        let swap = if d > 0.0 { self.swap_long } else { self.swap_short };
        let Some((base, quote)) = &self.carry else { return swap };
        let gap = |when| {
            rates.policy_rate(base.as_deref(), when).unwrap_or(0.0) - rates.policy_rate(Some(quote), when).expect("quote currency")
        };
        swap + d * (gap(day) - gap(measured())) / 360.0
    }
}

struct Trade {
    i: usize,
    j: usize,
    d: f64,
    entry: f64,
    exit: f64,
    risk: f64,
    stopped: bool,
    /// out at bar j's open; otherwise during it or at its close
    at_open: bool,
    // in R
    gross: f64,
    spread_slip: f64,
    commission: f64,
    night: f64,
    nights: f64,
}

impl Trade {
    fn swap(&self) -> f64 {
        self.night * self.nights
    }
    fn net(&self) -> f64 {
        self.gross - self.spread_slip - self.commission + self.swap()
    }
}

struct Instrument {
    sym: &'static str,
    class: usize,
    b: Daily,
    atr: Vec<f64>,
    cost: Cost,
}

impl Instrument {
    #[allow(clippy::too_many_arguments)]
    fn trade(&self, rates: &CostData, i: usize, j: usize, d: f64, exit: f64, stop_atr: f64, at_open: bool, stopped: bool) -> Trade {
        let (entry, risk) = (self.b.o[i], stop_atr * self.atr[i - 1]);
        Trade {
            i, j, d, entry, exit, risk, stopped, at_open,
            gross: d * (exit - entry) / risk,
            spread_slip: self.cost.spread_slip * entry / risk,
            commission: (self.cost.commission * entry + self.cost.flat) / risk,
            night: self.cost.night(rates, d, self.b.day[i]) * entry / risk,
            nights: (self.b.day[j] - self.b.day[i]).num_days() as f64,
        }
    }

    /// The rule on the bars [from, to): flat before `from`, a trade still open closed at the last close.
    fn trades(&self, rates: &CostData, from: usize, to: usize, stop_atr: f64) -> Vec<Trade> {
        let b = &self.b;
        let highest = |k: usize, n: usize| b.h[k - n..k].iter().fold(f64::MIN, |m, x| m.max(*x));
        let lowest = |k: usize, n: usize| b.l[k - n..k].iter().fold(f64::MAX, |m, x| m.min(*x));
        let mut out = Vec::new();
        let mut k = from.max(WARMUP);
        while k + 1 < to {
            let d = if b.c[k] > highest(k, ENTRY_DAYS) {
                1.0
            } else if b.c[k] < lowest(k, ENTRY_DAYS) {
                -1.0
            } else {
                0.0
            };
            if d == 0.0 || (b.day[k + 1] - b.day[k]).num_days() > MAX_GAP_DAYS {
                k += 1;
                continue;
            }
            let i = k + 1;
            let stop = b.o[i] - d * stop_atr * self.atr[k];
            let mut j = i;
            let (exit, at_open, stopped) = loop {
                if d > 0.0 && b.l[j] <= stop {
                    break (b.o[j].min(stop), false, true);
                }
                if d < 0.0 && b.h[j] >= stop {
                    break (b.o[j].max(stop), false, true);
                }
                if j + 1 == to {
                    break (b.c[j], false, false);
                }
                let out = if d > 0.0 { b.c[j] < lowest(j, EXIT_DAYS) } else { b.c[j] > highest(j, EXIT_DAYS) };
                j += 1;
                if out {
                    break (b.o[j], true, false);
                }
            };
            out.push(self.trade(rates, i, j, d, exit, stop_atr, at_open, stopped));
            k = j; // flat at that day's close
        }
        out
    }

    /// The same trade a random whole number of weeks away, same side, same number of bars.
    fn moved(&self, rates: &CostData, t: &Trade, rng: &mut Generator) -> Trade {
        let (day, held) = (&self.b.day, t.j - t.i);
        let last = day.len() - 1 - held;
        let weeks = |to: usize| (day[to] - day[t.i]).num_days().div_euclid(7);
        let first = -(day[t.i] - day[WARMUP + 1]).num_days().div_euclid(7);
        let at = day[t.i] + chrono::Duration::weeks(rng.integers(first, weeks(last) + 1));
        let i = day.partition_point(|x| *x < at);
        let j = i + held;
        self.trade(rates, i, j, t.d, if t.at_open { self.b.o[j] } else { self.b.c[j] }, STOP_ATR, t.at_open, t.stopped)
    }

    /// Adds the trade to the weeks (index 0 = week w0), open positions marked at each close.
    fn book(&self, t: &Trade, w0: i64, weeks: &mut [Week]) {
        for k in t.i..=t.j {
            let from = if k == t.i { t.entry } else { self.b.c[k - 1] };
            let to = if k == t.j { t.exit } else { self.b.c[k] };
            let gross = t.d * (to - from) / t.risk;
            let (cost, extra) = if k == t.i { (t.spread_slip + t.commission, t.spread_slip) } else { (0.0, 0.0) };
            let nights = if k == t.i { 0.0 } else { (self.b.day[k] - self.b.day[k - 1]).num_days() as f64 };
            let net = gross - cost + nights * t.night;
            let w = &mut weeks[(week(self.b.day[k]) - w0) as usize];
            w[GROSS] += gross;
            w[NET] += net;
            w[STRESS] += net - extra;
            if t.d > 0.0 {
                w[GROSS_LONG] += gross;
                w[NET_LONG] += net;
            }
        }
    }

    fn active(&self, w: i64) -> bool {
        w >= week(self.b.day[WARMUP]) && w <= week(*self.b.day.last().unwrap())
    }
}

/// Weight of each instrument each week: classes equal among those present, instruments equal within their class.
/// `keep`: the instruments of that portfolio.
fn weights(all: &[Instrument], w0: i64, n: usize, keep: impl Fn(&Instrument) -> bool) -> Vec<Vec<f64>> {
    let mut out = vec![vec![0.0; n]; all.len()];
    for w in 0..n {
        let mut count = [0usize; UNIVERSE.len()];
        let on: Vec<usize> = (0..all.len()).filter(|&s| keep(&all[s]) && all[s].active(w0 + w as i64)).collect();
        for &s in &on {
            count[all[s].class] += 1;
        }
        let classes = count.iter().filter(|c| **c > 0).count();
        for &s in &on {
            out[s][w] = 1.0 / (classes * count[all[s].class]) as f64;
        }
    }
    out
}

/// The portfolio's weekly series from its first week: (week index, value).
fn series(weights: &[Vec<f64>], books: &[Vec<Week>], value: impl Fn(&Week) -> f64) -> Vec<(usize, f64)> {
    (0..weights[0].len())
        .filter(|&w| weights.iter().any(|x| x[w] > 0.0))
        .map(|w| (w, weights.iter().zip(books).map(|(x, b)| x[w] * value(&b[w])).sum()))
        .collect()
}

fn mean(x: &[f64]) -> f64 {
    x.iter().sum::<f64>() / x.len().max(1) as f64
}

fn t_stat(x: &[f64]) -> f64 {
    let sd = val::np_std(x, 1);
    if x.len() > 1 && sd > 0.0 { mean(x) / sd * (x.len() as f64).sqrt() } else { 0.0 }
}

/// Total R, R a year, annual Sharpe and t of a weekly series.
fn line(s: &[(usize, f64)]) -> String {
    let x: Vec<f64> = s.iter().map(|p| p.1).collect();
    let t = t_stat(&x);
    format!("{:+.2} | {:+.2} | {:+.2} | {t:+.2}", x.iter().sum::<f64>(), mean(&x) * WEEKS_A_YEAR, t / (x.len() as f64 / WEEKS_A_YEAR).sqrt())
}

fn check(name: String, ok: bool) -> bool {
    println!("- {name}: **{}**", if ok { "PASS" } else { "FAIL" });
    ok
}

/// The trade as the validator books it: 1 R = 100 $ at the stop, 1 % of 10 000 $ (its default pip table, 0.1 lot).
fn booked(s: &Instrument, t: &Trade) -> Booked {
    let at = |k: usize, hour: &str| format!("{}T{hour}+00:00", s.b.day[k]);
    Booked {
        entry_time: at(t.i, "00:00:00"),
        exit_time: at(t.j, if t.at_open { "00:00:00" } else { "23:59:59" }),
        entry_price: 1.0,
        exit_price: 1.0,
        pnl: t.net() * 100.0,
        return_pct: t.net(),
        exit_reason: if t.stopped { "sl" } else { "signal" },
        lot_size: 0.1,
        symbol: s.sym.into(),
        direction: if t.d > 0.0 { "buy" } else { "sell" },
        stop_loss: 0.99,
        initial_stop: 0.99,
        take_profit: 2.0,
        spread: 0.0,
    }
}

/// Every instrument's trades in the order of their entries.
fn in_order(all: &[Instrument], trades: &[Vec<Trade>]) -> Vec<Booked> {
    let mut out: Vec<Booked> = all.iter().zip(trades).flat_map(|(s, tr)| tr.iter().map(|t| booked(s, t))).collect();
    out.sort_by(|a, b| a.entry_time.cmp(&b.entry_time)); // stable: the universe's order within a day
    out
}

/// The validator's criteria that read a trade list, thresholds of backend/strategy_validation/validator.py.
fn gate3(all: &[Instrument], rates: &CostData, trades: &[Vec<Trade>], random_p: f64) -> bool {
    let list = in_order(all, trades);
    let days: BTreeSet<NaiveDate> = all.iter().flat_map(|s| s.b.day.iter().copied()).collect();
    let days: Vec<NaiveDate> = days.into_iter().collect();
    let stamps: Vec<i64> = days.iter().map(|d| d.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp()).collect();
    let years = (*days.last().unwrap() - days[0]).num_days() as f64 / 365.25;
    let is = val::trade_metrics(&list, Some(years));
    let p = val::run_permutation_test(&is.trade_returns, val::N_PERMUTATIONS_DEFAULT, 42).p_value;
    let windows: Vec<Vec<Booked>> = val::wf_windows(&stamps)
        .into_iter()
        .map(|(s, e)| {
            let month: Vec<Vec<Trade>> = all
                .iter()
                .map(|x| {
                    let at = |k: usize| days.get(k).map_or(x.b.day.len(), |d| x.b.day.partition_point(|y| y < d));
                    x.trades(rates, at(s), at(e), STOP_ATR)
                })
                .collect();
            in_order(all, &month)
        })
        .collect();
    let wf = val::walk_forward(&windows);
    let wf_p = val::run_permutation_test(&wf.oos_returns, val::N_PERMUTATIONS_DEFAULT, 99).p_value;
    let dsr = val::deflated_sharpe(&is.trade_returns, N_TRIALS);
    let base = val::trade_controls_base(&list);
    let f = |v: &Value| v.as_f64().unwrap_or(f64::NAN);
    let other_stop = |k: f64| {
        let r: Vec<f64> = all.iter().flat_map(|s| s.trades(rates, 0, s.b.day.len(), STOP_ATR * k)).map(|t| t.net()).collect();
        mean(&r)
    };
    let (near, far) = (other_stop(0.8), other_stop(1.2));
    let paths: Vec<Value> = val::FTMO_RISKS_PCT.iter().map(|r| val::ftmo_paths(&list, "", *r)).collect();
    let figure = |v: &Value| (f(&v["p_breach"]), f(&v["loss_from_start_pct"]["p99"]));
    let judged = paths.iter().map(figure).find(|(b, l)| *b < 0.05 && *l < 8.0).unwrap_or_else(|| figure(&paths[2]));
    let shown: Vec<String> = paths.iter().map(figure).map(|(b, l)| format!("{:.1} % / {l:.1} %", b * 100.0)).collect();

    println!("\n## Gate 3: the validator's criteria ({} trades, net, 1 % a trade)", list.len());
    let ok = [
        check(format!("1. in-sample Sharpe {:+.2} >= 0.5", is.sharpe), is.sharpe >= 0.5),
        check(format!("2. in-sample p {p:.4} < 0.05"), p < 0.05),
        check(
            format!("3. walk-forward months in profit {:.1} % >= 50 % ({} months)", wf.pass_rate * 100.0, wf.windows_traded),
            wf.pass_rate >= 0.5 && wf.windows_traded >= 12,
        ),
        check(format!("4. walk-forward p {wf_p:.4} < 0.05 (Sharpe {:+.2})", wf.wf_sharpe), wf_p < 0.05),
        check(format!("5. Deflated Sharpe {dsr:.4} >= 0.95 at {N_TRIALS} trials"), dsr >= 0.95),
        check(format!("6. years positive {:.1} % >= 60 %", f(&base["years_positive_share"]) * 100.0), f(&base["years_positive_share"]) >= 0.6),
        check(format!("7. without the best 5 {:+.1} R > 0", f(&base["without_best5_pnl"]) / 100.0), f(&base["without_best5_pnl"]) > 0.0),
        check(format!("8. random entries p {random_p:.4} < 0.05"), random_p < 0.05),
        check(format!("9. stop 20 % nearer {near:+.4} R, further {far:+.4} R, both > 0"), near > 0.0 && far > 0.0),
        check(format!("11. FTMO breach {:.1} % < 5 %", judged.0 * 100.0), judged.0 < 0.05),
        check(format!("12. FTMO loss p99 {:.1} % < 8 %", judged.1), judged.1 < 8.0),
    ];
    println!("- 10. shuffled prices, 13. forward test: only if the 11 others pass");
    println!("\nFTMO breach / loss p99 at 1, 0.5 and 0.25 % a trade: {}", shown.join(", "));
    let passed = ok.iter().filter(|x| **x).count();
    println!("Criteria passed: {passed} of 11");
    passed == ok.len()
}

fn run(dir: &Path, costs: &Path, backend: &Path, csv: &Path) -> Result<(), String> {
    let text = std::fs::read_to_string(costs).map_err(|e| format!("{}: {e}", costs.display()))?;
    let costs: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    let rates = CostData::load(backend)?;
    let mut all: Vec<Instrument> = Vec::new();
    for (class, (name, symbols)) in UNIVERSE.iter().enumerate() {
        for &sym in *symbols {
            let b = load(&dir.join(format!("{sym}_D1.csv")))?;
            let atr = ewm_mean(&true_range(&b.h, &b.l, &b.c), com_from_alpha(1.0 / 20.0));
            all.push(Instrument { sym, class, b, atr, cost: Cost::of(&costs, sym, *name == "FX")? });
        }
    }
    let w0 = all.iter().map(|s| week(s.b.day[0])).min().unwrap();
    let n = (all.iter().map(|s| week(*s.b.day.last().unwrap())).max().unwrap() - w0 + 1) as usize;
    let trades: Vec<Vec<Trade>> = all.iter().map(|s| s.trades(&rates, 0, s.b.day.len(), STOP_ATR)).collect();
    let book = |s: &Instrument, tr: &[Trade]| {
        let mut weeks = vec![Week::default(); n];
        tr.iter().for_each(|t| s.book(t, w0, &mut weeks));
        weeks
    };
    let books: Vec<Vec<Week>> = all.iter().zip(&trades).map(|(s, tr)| book(s, tr)).collect();
    let port = weights(&all, w0, n, |_| true);
    let of = |w: &[Vec<f64>], k: usize| series(w, &books, |x| x[k]);

    let mut rows = String::from("symbol,entry_day,exit_day,side,entry,exit,risk,stopped,gross,spread_slip,commission,swap,net\n");
    for (s, tr) in all.iter().zip(&trades) {
        for t in tr {
            rows += &format!("{},{},{},{},{},{},{},{},{},{},{},{},{}\n", s.sym, s.b.day[t.i], s.b.day[t.j], t.d, t.entry, t.exit,
                             t.risk, t.stopped, t.gross, t.spread_slip, t.commission, t.swap(), t.net());
        }
    }
    std::fs::write(csv, rows).map_err(|e| format!("{}: {e}", csv.display()))?;

    println!("## Instruments (R a trade)\n");
    println!("| Class | Instrument | Bars from | Bars | Trades | Gross | Spread, slippage, commission | Swap | Net | Nights | Stopped |");
    println!("|---|---|---|---|---|---|---|---|---|---|---|");
    let avg = |tr: &[&Trade], f: &dyn Fn(&Trade) -> f64| mean(&tr.iter().map(|t| f(t)).collect::<Vec<_>>());
    let cells = |tr: &[&Trade]| {
        format!("{} | {:+.3} | {:.3} | {:+.3} | {:+.3} | {:.0} | {:.0} %", tr.len(), avg(tr, &|t| t.gross),
                avg(tr, &|t| t.spread_slip + t.commission), avg(tr, &|t| t.swap()), avg(tr, &|t| t.net()), avg(tr, &|t| t.nights),
                avg(tr, &|t| f64::from(u8::from(t.stopped))) * 100.0)
    };
    for (s, tr) in all.iter().zip(&trades) {
        println!("| {} | {} | {} | {} | {} |", UNIVERSE[s.class].0, s.sym, s.b.day[0], s.b.day.len(), cells(&tr.iter().collect::<Vec<_>>()));
    }
    let every: Vec<&Trade> = trades.iter().flatten().collect();
    let side = |d: f64| every.iter().copied().filter(|t| t.d == d).collect::<Vec<_>>();
    println!("| All | long | | | {} |\n| All | short | | | {} |\n| All | both | | | {} |", cells(&side(1.0)), cells(&side(-1.0)), cells(&every));

    println!("\n## Portfolios, weekly P&L in R\n\n| | Weeks | Gross R | a year | Sharpe | t | Net R | a year | Sharpe | t |");
    println!("|---|---|---|---|---|---|---|---|---|---|");
    let show = |name: &str, g: &[(usize, f64)], x: &[(usize, f64)]| println!("| {name} | {} | {} | {} |", g.len(), line(g), line(x));
    show("**Portfolio**", &of(&port, GROSS), &of(&port, NET));
    let mut classes_up = 0;
    for (c, (name, _)) in UNIVERSE.iter().enumerate() {
        let w = weights(&all, w0, n, |s| s.class == c);
        let g = of(&w, GROSS);
        classes_up += usize::from(g.iter().map(|x| x.1).sum::<f64>() > 0.0);
        show(name, &g, &of(&w, NET));
    }
    show("Long side", &of(&port, GROSS_LONG), &of(&port, NET_LONG));
    show("Short side", &series(&port, &books, |x| x[GROSS] - x[GROSS_LONG]), &series(&port, &books, |x| x[NET] - x[NET_LONG]));
    let new = weights(&all, w0, n, |s| !KNOWN.contains(&s.sym));
    show("31 new to trend tests", &of(&new, GROSS), &of(&new, NET));
    let coinless = weights(&all, w0, n, |s| UNIVERSE[s.class].0 != "Crypto");
    show("Without crypto", &of(&coinless, GROSS), &of(&coinless, NET));

    println!("\n| Year | Gross R | Net R |\n|---|---|---|");
    let year_of = |w: usize| NaiveDate::from_num_days_from_ce_opt(((w0 + w as i64) * 7 + 1) as i32).unwrap().year();
    let (gross, net, stress) = (of(&port, GROSS), of(&port, NET), of(&port, STRESS));
    for y in year_of(gross[0].0)..=year_of(n - 1) {
        let sum = |s: &[(usize, f64)]| s.iter().filter(|x| year_of(x.0) == y).map(|x| x.1).sum::<f64>();
        println!("| {y} | {:+.2} | {:+.2} |", sum(&gross), sum(&net));
    }

    let (mut above, mut above_net, mut drawn) = (0, 0, Vec::new());
    let total: f64 = gross.iter().map(|x| x.1).sum();
    let mean_net = avg(&every, &|t| t.net());
    let mut rng = Generator::new(SEED);
    for _ in 0..DRAWS {
        let moved: Vec<Vec<Trade>> = all.iter().zip(&trades).map(|(s, tr)| tr.iter().map(|t| s.moved(&rates, t, &mut rng)).collect()).collect();
        let b: Vec<Vec<Week>> = all.iter().zip(&moved).map(|(s, tr)| book(s, tr)).collect();
        let x: f64 = series(&port, &b, |x| x[GROSS]).iter().map(|x| x.1).sum();
        above += usize::from(x >= total);
        above_net += usize::from(avg(&moved.iter().flatten().collect::<Vec<_>>(), &|t| t.net()) >= mean_net);
        drawn.push(x);
    }
    let p = |k: usize| (k + 1) as f64 / (DRAWS + 1) as f64;

    // a week belongs to the side its Monday is on; 2024-10-17 is a Thursday
    let split = |s: &[(usize, f64)], after: bool| {
        s.iter().filter(|x| (w0 + x.0 as i64 > week(cut())) == after).map(|x| x.1).sum::<f64>()
    };
    let t = |s: &[(usize, f64)]| t_stat(&s.iter().map(|x| x.1).collect::<Vec<_>>());
    let (before, after) = (split(&gross, false), split(&gross, true));
    println!("\n## Gate 1: a real gross edge");
    let one = [
        check(format!("1. weekly gross t {:+.3} >= 2.0", t(&gross)), t(&gross) >= 2.0),
        check(format!("2. gross before 2024-10-17 {before:+.2} R, from it {after:+.2} R, both > 0"), before > 0.0 && after > 0.0),
        check(format!("3. against random weeks p {:.4} < 0.05 (drawn mean {:+.2} R, observed {total:+.2} R)", p(above), mean(&drawn)), p(above) < 0.05),
        check(format!("4. classes with gross > 0: {classes_up} >= 4 of 6"), classes_up >= 4),
    ];
    let (net_after, stressed) = (split(&net, true), stress.iter().map(|x| x.1).sum::<f64>());
    println!("\n## Gate 2: tradable at FTMO");
    let two = [
        check(format!("1. weekly net t {:+.3} >= 2.0", t(&net)), t(&net) >= 2.0),
        check(format!("2. net from 2024-10-17 {net_after:+.2} R > 0"), net_after > 0.0),
        check(format!("3. net with spread and slippage doubled {stressed:+.2} R > 0"), stressed > 0.0),
    ];
    let three = gate3(&all, &rates, &trades, p(above_net));
    println!("\nVERDICT: {}", match (one.iter().all(|x| *x), two.iter().all(|x| *x), three) {
        (false, ..) => "no real gross edge, REJECTED for good",
        (true, false, _) => "real gross edge, eaten by FTMO's costs: not traded",
        (true, true, false) => "edge confirmed, NOT APPROVED",
        (true, true, true) => "11 criteria passed: shuffled prices and forward test to run",
    });

    println!("\n## Shown only");
    let packed: Vec<(&str, Value)> = all
        .iter()
        .zip(&trades)
        .map(|(s, tr)| (s.sym, val::pack_trades(&tr.iter().map(|t| booked(s, t)).collect::<Vec<_>>())))
        .collect();
    let stamp = |d: NaiveDate| d.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
    let first = stamp(all.iter().map(|s| s.b.day[0]).min().unwrap());
    let end = stamp(all.iter().map(|s| *s.b.day.last().unwrap()).max().unwrap()) + 86_400;
    let account = replay_account(&packed.iter().map(|(s, v)| (*s, v)).collect::<Vec<_>>(), first, end);
    let j = judge(&account.taken, first, end, N_TRIALS);
    println!("- house rule (3 positions, correlation 0.70), 1 % a trade: {} of {} trades taken, net {} %, Sharpe {}, drawdown {} %",
             account.taken.len(), account.signals, j["return_pct"], j["sharpe"], j["max_drawdown_pct"]);
    // what 0.01 lot risks at the stop, in dollars at the rates of the day the costs were measured
    let usd = |c: &str| match c {
        "USD" => 1.0,
        "HKD" => 1.0 / 7.8,
        "EUR" | "GBP" | "AUD" => costs[format!("{c}USD")]["ref_price"].as_f64().unwrap(),
        _ => 1.0 / costs[format!("USD{c}")]["ref_price"].as_f64().unwrap(),
    };
    let sized = all.iter().zip(&trades).flat_map(|(s, tr)| {
        let lot = costs[s.sym]["contract"].as_f64().unwrap() * usd(costs[s.sym]["currency"].as_str().unwrap());
        tr.iter().map(move |t| t.risk * lot * 0.01 <= 100.0)
    });
    println!("- trades a 10 000 $ account can size (0.01 lot risks 1 % or less): {:.1} %", sized.filter(|x| *x).count() as f64 / every.len() as f64 * 100.0);
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 5 {
        eprintln!("usage: trend_family1 <folder of D1 csv> <costs.json> <backend dir> <trades.csv>");
        std::process::exit(2);
    }
    if let Err(e) = run(Path::new(&args[1]), Path::new(&args[2]), Path::new(&args[3]), Path::new(&args[4])) {
        eprintln!("{e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rates() -> CostData {
        CostData::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join("../backend")).unwrap()
    }

    /// 80 weekdays of range 98-102 closing at 100 (ATR 4), then the given (open, high, low, close) days.
    fn instrument(sym: &'static str, class: usize, next: &[(f64, f64, f64, f64)]) -> Instrument {
        let mut b = Daily::default();
        let mut day = NaiveDate::from_ymd_opt(2024, 1, 1).unwrap(); // a Monday
        for (o, h, l, c) in std::iter::repeat_n((100.0, 102.0, 98.0, 100.0), 80).chain(next.iter().copied()) {
            b.day.push(day);
            b.o.push(o);
            b.h.push(h);
            b.l.push(l);
            b.c.push(c);
            day += chrono::Duration::days(if day.weekday() == Weekday::Fri { 3 } else { 1 });
        }
        let atr = vec![4.0; b.day.len()];
        let cost = Cost { spread_slip: 0.001, commission: 0.0, flat: 0.08, swap_long: -0.0004, swap_short: 0.0, carry: None };
        Instrument { sym, class, b, atr, cost }
    }

    fn rule(next: &[(f64, f64, f64, f64)]) -> Vec<Trade> {
        let s = instrument("X", 0, next);
        s.trades(&rates(), 0, s.b.day.len(), STOP_ATR)
    }

    #[test]
    fn entry_exit_stop_and_costs() {
        // bar 80 closes over 102; bought at 104, stop 96; a close under the 20-day low of 98 sells the next open
        let t = &rule(&[(100.0, 103.5, 99.0, 103.0), (104.0, 105.0, 97.0, 97.5), (97.0, 98.0, 96.5, 97.0), (97.0, 98.0, 96.5, 97.0)])[0];
        assert_eq!((t.i, t.j, t.exit, t.at_open, t.stopped), (81, 82, 97.0, true, false));
        assert!((t.gross + 7.0 / 8.0).abs() < 1e-12);
        // spread and slippage 0.104, commission 0.08, one night at 0.0416, over 8
        assert!((t.net() - (-7.0 - 0.104 - 0.08 - 0.0416) / 8.0).abs() < 1e-12);
        let stopped = &rule(&[(100.0, 103.5, 99.0, 103.0), (104.0, 105.0, 95.0, 100.0)])[0];
        assert_eq!((stopped.exit, stopped.stopped), (96.0, true));
        let gapped = &rule(&[(100.0, 103.5, 99.0, 103.0), (104.0, 105.0, 99.0, 104.0), (90.0, 91.0, 89.0, 90.0)])[0];
        assert_eq!(gapped.exit, 90.0); // opened through the stop
        let short = &rule(&[(100.0, 101.0, 96.0, 97.0), (96.0, 97.0, 90.0, 91.0), (91.0, 92.0, 87.0, 88.0)])[0];
        assert_eq!((short.d, short.exit, short.gross), (-1.0, 88.0, 1.0)); // still open: out at the last close
        assert!(rule(&[(100.0, 102.0, 98.0, 102.0), (104.0, 105.0, 99.0, 104.0)]).is_empty()); // a close at the extreme is not beyond it
    }

    #[test]
    fn weeks_add_up_to_the_trade() {
        let s = instrument("X", 0, &[(100.0, 103.5, 99.0, 103.0), (104.0, 107.0, 103.0, 106.0), (106.0, 110.0, 105.0, 109.0),
                                     (109.0, 112.0, 108.0, 111.0), (111.0, 114.0, 110.0, 113.0), (113.0, 115.0, 112.0, 114.0)]);
        let tr = s.trades(&rates(), 0, s.b.day.len(), STOP_ATR);
        let w0 = week(s.b.day[0]);
        let mut weeks = vec![Week::default(); 20];
        s.book(&tr[0], w0, &mut weeks);
        let sum = |k: usize| weeks.iter().map(|w| w[k]).sum::<f64>();
        assert_eq!(tr[0].nights, 6.0); // Tuesday to the next Monday
        assert!((sum(GROSS) - tr[0].gross).abs() < 1e-12 && (sum(NET) - tr[0].net()).abs() < 1e-12);
        assert!((sum(NET) - sum(STRESS) - tr[0].spread_slip).abs() < 1e-12 && sum(GROSS_LONG) == sum(GROSS));
        assert!(weeks[17][GROSS] == 1.0 / 8.0 && weeks[16][GROSS] == 9.0 / 8.0); // Friday's close is the mark
    }

    #[test]
    fn classes_weigh_the_same_and_moved_trades_stay_inside() {
        let day = [(100.0, 103.5, 99.0, 103.0), (104.0, 107.0, 103.0, 106.0)];
        let all = [instrument("A", 0, &day), instrument("B", 0, &day), instrument("C", 1, &day)];
        let w = weights(&all, week(all[0].b.day[0]), 17, |_| true);
        assert_eq!((w[0][16], w[1][16], w[2][16], w[0][0]), (0.25, 0.25, 0.5, 0.0));
        let (r, mut rng) = (rates(), Generator::new(1));
        let long = instrument("A", 0, &[(100.0, 102.0, 98.0, 100.0); 60]);
        let t = long.trade(&r, 100, 103, 1.0, 100.0, STOP_ATR, true, false);
        let at: BTreeSet<usize> = (0..500).map(|_| long.moved(&r, &t, &mut rng)).map(|m| { assert_eq!(m.j - m.i, 3); m.i }).collect();
        assert_eq!(at, (80..=135).step_by(5).collect()); // whole weeks from bar 76 to 3 bars before the last, 139
    }

    #[test]
    fn swap_follows_the_policy_rates() {
        let text = std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("../research/edge_campaign_2026_12_23/costs_family1.json")).unwrap();
        let (costs, r) = (serde_json::from_str::<Value>(&text).unwrap(), rates());
        for (name, symbols) in UNIVERSE {
            for sym in symbols {
                assert!(Cost::of(&costs, sym, name == "FX").is_ok(), "{sym}");
            }
        }
        let c = Cost::of(&costs, "EURUSD", true).unwrap();
        assert!((c.night(&r, 1.0, measured()) - (-7.97e-5 / 1.0675)).abs() < 1e-12); // that day: FTMO's own figure
        let old = NaiveDate::from_ymd_opt(2021, 6, 15).unwrap(); // euro 0, dollar 0.125: the gap was -1.375 on 2026-12-23
        assert!((c.night(&r, 1.0, old) - c.night(&r, 1.0, measured()) - (-0.00125 + 0.01375) / 360.0).abs() < 1e-12);
        assert!((c.night(&r, 1.0, old) + c.night(&r, -1.0, old) - (c.swap_long + c.swap_short)).abs() < 1e-15); // the markup stays
        assert!((c.flat - 5e-5).abs() < 1e-18 && Cost::of(&costs, "USDJPY", true).unwrap().commission == 5e-5);
        let btc = Cost::of(&costs, "BTCUSD", false).unwrap();
        assert!((btc.night(&r, -1.0, old) + 0.3 / 360.0).abs() < 1e-15);
    }
}

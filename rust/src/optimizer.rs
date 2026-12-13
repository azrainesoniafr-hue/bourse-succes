//! Entry, stop and target optimiser: backend/strategy_validation/optimizer.py (research/optimizer/PLAN.md) and
//! validator.py `_optimise`. Information only: the approval does not read it.
//!
//! shortcut: no unusable bars (the validator passes none since it reads FTMO's bars, 2026-11-28); port the mask if a
//! caller ever passes one.

use crate::clock;
use crate::costs;
use crate::nprandom::Generator;
use crate::pyfloat::{self, round};
use crate::sim::Trade;
use crate::validation::{add_months, np_mean, np_sum, parse_time};
use chrono::NaiveDateTime;
use serde_json::{json, Value};
use std::collections::HashMap;

const ENTRIES: [&str; 4] = ["market", "limit_0.25", "limit_0.5", "confirm"];
const STOPS: [f64; 5] = [0.75, 1.0, 1.25, 1.5, 2.0];
const STOP_NAMES: [&str; 5] = ["0.75", "1.0", "1.25", "1.5", "2.0"];
const TARGETS: [Option<f64>; 5] = [None, Some(1.0), Some(1.5), Some(2.0), Some(3.0)];
const TARGET_NAMES: [&str; 5] = ["own", "1.0", "1.5", "2.0", "3.0"];
const MANAGEMENT: [&str; 3] = ["none", "breakeven_1r", "trail_1r"];

const LIMIT_BARS: usize = 4;
const TRAIN_MONTHS: i32 = 24;
const TEST_MONTHS: i32 = 6;
const MIN_GAIN: f64 = 0.02;
const MIN_TRADES: usize = 30;
const HALF_YEAR_SHARE: f64 = 2.0 / 3.0;
const HALF_YEAR_MIN_SIGNALS: usize = 10;
const MIN_TEST_SIGNALS: usize = 100;
const MIN_SEGMENTS: usize = 4;
const BOOTSTRAP: usize = 1_000;
const P_MAX: f64 = 0.05;
const SEGMENTS_BETTER: f64 = 0.6;
const PLACEBO_DRAWS: usize = 200;
const COST_STRESS: f64 = 1.5;
const TRANSFER_MIN_SIGNALS: usize = 30;
const WEEK: i64 = 7 * 86_400;

/// One setting, as indices into the axes above.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
struct Setting {
    entry: usize,
    stop: usize,
    target: usize,
    mgmt: usize,
}

const OWN: Setting = Setting { entry: 0, stop: 1, target: 0, mgmt: 0 };

#[derive(Clone, Copy, PartialEq)]
enum Axis {
    Stop,
    Target,
    Mgmt,
    Entry,
}

const ORDER: [Axis; 4] = [Axis::Stop, Axis::Target, Axis::Mgmt, Axis::Entry]; // also AXES' order

impl Axis {
    fn len(self) -> usize {
        match self {
            Axis::Stop => STOPS.len(),
            Axis::Target => TARGETS.len(),
            Axis::Mgmt => MANAGEMENT.len(),
            Axis::Entry => ENTRIES.len(),
        }
    }
    fn get(self, s: Setting) -> usize {
        match self {
            Axis::Stop => s.stop,
            Axis::Target => s.target,
            Axis::Mgmt => s.mgmt,
            Axis::Entry => s.entry,
        }
    }
    fn with(self, s: Setting, v: usize) -> Setting {
        let mut out = s;
        match self {
            Axis::Stop => out.stop = v,
            Axis::Target => out.target = v,
            Axis::Mgmt => out.mgmt = v,
            Axis::Entry => out.entry = v,
        }
        out
    }
    fn name(self, v: usize) -> &'static str {
        match self {
            Axis::Stop => STOP_NAMES[v],
            Axis::Target => TARGET_NAMES[v],
            Axis::Mgmt => MANAGEMENT[v],
            Axis::Entry => ENTRIES[v],
        }
    }
}

fn label(s: Setting) -> String {
    let target = if s.target == 0 { "own target".to_string() } else { format!("target {} R", TARGET_NAMES[s.target]) };
    format!("{} / stop x{} / {} / {}", ENTRIES[s.entry], STOP_NAMES[s.stop], target, MANAGEMENT[s.mgmt])
}

/// `Market`: the M15 bars, the per-side cost and the bars a trade may be held.
struct Mkt<'a> {
    t: &'a [i64],
    o: &'a [f64],
    h: &'a [f64],
    l: &'a [f64],
    c: &'a [f64],
    cost: f64,
    cap: usize,
}

/// `Signals`: fill bar of a market entry, side, stop and target levels, commission in price, signal bar time.
struct Sig {
    f: Vec<usize>,
    d: Vec<f64>,
    stop_level: Vec<f64>,
    target_level: Vec<f64>,
    comm: Vec<f64>,
    time: Vec<i64>,
}

fn first(n: usize, mut hit: impl FnMut(usize) -> bool, none: usize) -> usize {
    (0..n).find(|&k| hit(k)).unwrap_or(none)
}

/// `replay`: (R per signal, exit bar or -1) under one setting, one position at a time.
fn replay(set: Setting, m: &Mkt, s: &Sig, cost_mult: f64) -> (Vec<f64>, Vec<i64>) {
    let (n, k) = (m.o.len(), s.d.len());
    let (mut r, mut exit_bar) = (vec![0.0; k], vec![-1i64; k]);
    let cost = m.cost * cost_mult;
    let entry = ENTRIES[set.entry];
    let limit = entry.starts_with("limit");
    let mut fb = vec![-1i64; k];
    let mut fp = vec![0.0; k];
    for j in 0..k {
        let d = s.d[j];
        let mk = s.f[j].min(n - 1);
        let in_range = s.f[j] < n;
        let refp = m.o[mk] + d * cost;
        if limit {
            let q: f64 = entry["limit_".len()..].parse().unwrap();
            let lp = refp - d * q * (d * (refp - s.stop_level[j]));
            let idx = |k: usize| (mk + k).min(n - 1);
            let k_bad = first(LIMIT_BARS, |k| mk + k >= n, LIMIT_BARS);
            let usable = |k: usize| mk + k < n;
            let k_fill = first(
                LIMIT_BARS,
                |k| usable(k) && if d > 0.0 { m.l[idx(k)] <= lp - 2.0 * cost } else { m.h[idx(k)] >= lp + 2.0 * cost },
                LIMIT_BARS,
            );
            let k_seen = first(
                LIMIT_BARS,
                |k| usable(k) && if d > 0.0 { m.h[idx(k)] >= s.target_level[j] } else { m.l[idx(k)] <= s.target_level[j] },
                LIMIT_BARS,
            );
            fb[j] = if in_range && k_fill < k_bad && k_fill <= k_seen { (mk + k_fill) as i64 } else { -1 };
            fp[j] = lp + d * cost;
        } else if entry == "confirm" {
            let nxt = (mk + 1).min(n - 1);
            let ok = in_range && mk + 1 < n && d * (m.c[mk] - m.o[mk]) > 0.0;
            fb[j] = if ok { nxt as i64 } else { -1 };
            fp[j] = m.o[nxt] + d * cost;
        } else {
            fb[j] = if in_range { mk as i64 } else { -1 };
            fp[j] = refp;
        }
    }
    let mgmt = MANAGEMENT[set.mgmt];
    for j in 0..k {
        if fb[j] < 0 {
            continue;
        }
        let (d, p0) = (s.d[j], fp[j]);
        let level_dist = d * (p0 - s.stop_level[j]);
        if !(level_dist > 0.0) {
            continue;
        }
        let dist = STOPS[set.stop] * level_dist;
        let stop0 = p0 - d * dist;
        let target = match TARGETS[set.target] {
            None => {
                if !(d * (s.target_level[j] - p0) > 0.0) {
                    continue;
                }
                s.target_level[j]
            }
            Some(t) => p0 + d * t * dist,
        };
        let start = fb[j] as usize;
        let end = m.cap.min(n - start);
        let buy = d > 0.0;
        let (mut exit_k, mut exit_p) = (end - 1, m.c[start + end - 1]);
        let (mut best, mut best_prev) = (0.0, p0);
        for kk in 0..end {
            let i = start + kk;
            let stop_at = if mgmt == "none" {
                stop0
            } else {
                let reached = if buy { best_prev >= p0 + dist } else { best_prev <= p0 - dist };
                match (reached, mgmt) {
                    (false, _) => stop0,
                    (true, "breakeven_1r") => p0,
                    (true, _) => best_prev - d * dist,
                }
            };
            if if buy { m.l[i] <= stop_at } else { m.h[i] >= stop_at } {
                exit_p = if buy { pyfloat::min(m.o[i], stop_at) } else { pyfloat::max(m.o[i], stop_at) };
                exit_k = kk;
                break;
            }
            // on a limit's fill bar the target may have traded before the fill
            if !(limit && kk == 0) && if buy { m.h[i] >= target } else { m.l[i] <= target } {
                exit_p = target;
                exit_k = kk;
                break;
            }
            let ext = if limit && kk == 0 { p0 } else if buy { m.h[i] } else { m.l[i] };
            best = if kk == 0 { ext } else if buy { pyfloat::max(best, ext) } else { pyfloat::min(best, ext) };
            best_prev = best;
        }
        r[j] = (d * (exit_p - p0) - cost - s.comm[j] * cost_mult) / dist;
        exit_bar[j] = (start + exit_k) as i64;
    }
    let mut last_exit = -1i64;
    for j in 0..k {
        if exit_bar[j] < 0 {
            continue;
        }
        if fb[j] <= last_exit {
            r[j] = 0.0;
            exit_bar[j] = -1;
        } else {
            last_exit = exit_bar[j];
        }
    }
    (r, exit_bar)
}

/// `_Cache`: replays by setting and cost multiplier; counts the settings evaluated at normal costs.
struct Cache<'a> {
    m: &'a Mkt<'a>,
    s: &'a Sig,
    store: HashMap<(Setting, bool), (Vec<f64>, Vec<bool>)>,
}

impl<'a> Cache<'a> {
    fn get(&mut self, set: Setting, stressed: bool) -> &(Vec<f64>, Vec<bool>) {
        let (m, s) = (self.m, self.s);
        self.store.entry((set, stressed)).or_insert_with(|| {
            let (r, exit_bar) = replay(set, m, s, if stressed { COST_STRESS } else { 1.0 });
            (r, exit_bar.iter().map(|&e| e >= 0).collect())
        })
    }
    fn settings_evaluated(&self) -> usize {
        self.store.keys().filter(|(_, stressed)| !stressed).count()
    }
}

/// `_mean` of the values under a mask: NaN when none.
fn masked_mean(x: &[f64], mask: &[bool]) -> f64 {
    let v: Vec<f64> = x.iter().zip(mask).filter(|(_, &m)| m).map(|(&x, _)| x).collect();
    if v.is_empty() { f64::NAN } else { np_mean(&v) }
}

fn plain_mean(x: &[f64]) -> f64 {
    if x.is_empty() { f64::NAN } else { np_mean(x) }
}

fn round_opt(x: f64, k: usize) -> Option<f64> {
    x.is_finite().then(|| round(x, k))
}

/// Python's str() of an optional float rounded as `_round` gives it.
fn py_str(x: Option<f64>) -> String {
    x.map_or("None".to_string(), |v| format!("{v:?}"))
}

/// `_smoothed`: stops and targets scored with their neighbours on the axis.
fn smoothed(axis: Axis, plain: &[f64]) -> Vec<f64> {
    let ordered: Vec<usize> = match axis {
        Axis::Stop => (0..STOPS.len()).collect(),
        Axis::Target => (1..TARGETS.len()).collect(),
        _ => return plain.to_vec(),
    };
    let mut out = plain.to_vec();
    for (i, &v) in ordered.iter().enumerate() {
        let near: Vec<f64> = (i.saturating_sub(1)..=(i + 1).min(ordered.len() - 1)).map(|k| plain[ordered[k]]).collect();
        out[v] = if near.iter().any(|x| x.is_finite()) {
            let zeroed: Vec<f64> = near.iter().map(|&x| if x.is_nan() { 0.0 } else { x }).collect();
            np_sum(&zeroed) / near.iter().filter(|x| !x.is_nan()).count() as f64
        } else {
            f64::NAN
        };
    }
    out
}

fn halves_share(new: &[f64], cur: &[f64], halves: &[Vec<bool>]) -> f64 {
    let eligible: Vec<&Vec<bool>> = halves.iter().filter(|h| h.iter().filter(|&&x| x).count() >= HALF_YEAR_MIN_SIGNALS).collect();
    if eligible.is_empty() {
        return 0.0;
    }
    let better = eligible.iter().filter(|h| masked_mean(new, h) > masked_mean(cur, h)).count();
    better as f64 / eligible.len() as f64
}

/// `choose`: one axis at a time from the own setting, a change kept only if it clears every rule.
fn choose(cache: &mut Cache, train: &[bool], halves: &[Vec<bool>]) -> Setting {
    let mut cur = OWN;
    for axis in ORDER {
        let values: Vec<Setting> = (0..axis.len()).map(|v| axis.with(cur, v)).collect();
        let res: Vec<(Vec<f64>, Vec<bool>)> = values.iter().map(|&set| cache.get(set, false).clone()).collect();
        let plain: Vec<f64> = res.iter().map(|(r, _)| masked_mean(r, train)).collect();
        let smooth = smoothed(axis, &plain);
        let now = axis.get(cur);
        let (mut best, mut bar) = (None, smooth[now] + MIN_GAIN);
        for v in 0..axis.len() {
            if v == now || !smooth[v].is_finite() || !(smooth[v] >= bar) {
                continue;
            }
            let trades = res[v].1.iter().zip(train).filter(|(&t, &m)| t && m).count();
            if trades < MIN_TRADES || halves_share(&res[v].0, &res[now].0, halves) < HALF_YEAR_SHARE {
                continue;
            }
            best = Some(v);
            bar = smooth[v];
        }
        if let Some(v) = best {
            cur = axis.with(cur, v);
        }
    }
    cur
}

/// `_windows`: 24 months to choose, the next 6 to trade, stepping 6 months.
fn windows(t: &[i64]) -> Vec<(NaiveDateTime, NaiveDateTime, NaiveDateTime)> {
    let (mut out, mut a) = (Vec::new(), clock::naive(t[0]));
    let last = clock::naive(t[t.len() - 1]);
    while add_months(a, TRAIN_MONTHS) < last {
        let t0 = add_months(a, TRAIN_MONTHS);
        out.push((a, t0, add_months(t0, TEST_MONTHS)));
        a = add_months(a, TEST_MONTHS);
    }
    out
}

/// scipy's `rankdata` (average ranks for ties).
fn ranks(x: &[f64]) -> Vec<f64> {
    let mut order: Vec<usize> = (0..x.len()).collect();
    order.sort_by(|&a, &b| x[a].partial_cmp(&x[b]).unwrap());
    let mut out = vec![0.0; x.len()];
    let mut i = 0;
    while i < order.len() {
        let mut j = i;
        while j + 1 < order.len() && x[order[j + 1]] == x[order[i]] {
            j += 1;
        }
        let avg = (i + j + 2) as f64 / 2.0;
        for &o in &order[i..=j] {
            out[o] = avg;
        }
        i = j + 1;
    }
    out
}

/// `spearmanr(a, b).statistic`, as np.corrcoef of the ranks: centred ranks are multiples of 0.5, so the sums of
/// products are exact in any order.
fn spearman(a: &[f64], b: &[f64]) -> f64 {
    let (ra, rb) = (ranks(a), ranks(b));
    let n = a.len() as f64;
    let (ma, mb) = (np_mean(&ra), np_mean(&rb));
    let (mut sab, mut saa, mut sbb) = (0.0, 0.0, 0.0);
    for (x, y) in ra.iter().zip(&rb) {
        sab += (x - ma) * (y - mb);
        saa += (x - ma) * (x - ma);
        sbb += (y - mb) * (y - mb);
    }
    let f = 1.0 / (n - 1.0);
    let c = (sab * f) / (sbb * f).sqrt() / (saa * f).sqrt();
    c.clamp(-1.0, 1.0)
}

/// `_month_bootstrap`: one-sided p that the mean difference per signal is not above 0, resampling calendar months.
fn month_bootstrap(diff: &[f64], months: &[String]) -> f64 {
    if diff.is_empty() || diff.iter().all(|&x| x == 0.0) {
        return 1.0;
    }
    let mut labels: Vec<&String> = months.iter().collect();
    labels.sort();
    labels.dedup();
    let (mut sums, mut counts) = (vec![0.0; labels.len()], vec![0i64; labels.len()]);
    for (x, mo) in diff.iter().zip(months) {
        let k = labels.binary_search(&mo).unwrap();
        sums[k] += x;
        counts[k] += 1;
    }
    let mut rng = Generator::new(5);
    let l = labels.len();
    let pick: Vec<usize> = (0..BOOTSTRAP * l).map(|_| rng.integers(0, l as i64) as usize).collect();
    let below = (0..BOOTSTRAP)
        .filter(|&b| {
            let row = &pick[b * l..(b + 1) * l];
            let s: Vec<f64> = row.iter().map(|&k| sums[k]).collect();
            let c: i64 = row.iter().map(|&k| counts[k]).sum();
            np_sum(&s) / c.max(1) as f64 <= 0.0
        })
        .count();
    (below + 1) as f64 / (BOOTSTRAP + 1) as f64
}

/// `moved_signals`: the same signals filled on other bars, stop and target at the same relative distances.
fn moved_signals(s: &Sig, m: &Mkt, new_f: &[Option<usize>]) -> Sig {
    let n = m.o.len();
    let mut rows: Vec<(usize, usize)> = (0..s.d.len()).filter_map(|j| new_f[j].filter(|&f| f > 0 && f < n).map(|f| (f, j))).collect();
    rows.sort_by_key(|&(f, _)| f); // stable
    let mut out = Sig { f: vec![], d: vec![], stop_level: vec![], target_level: vec![], comm: vec![], time: vec![] };
    for (f, j) in rows {
        let d = s.d[j];
        let old = m.o[s.f[j].min(n - 1)] + d * m.cost;
        let (stop_frac, target_frac) = (d * (old - s.stop_level[j]) / old, d * (s.target_level[j] - old) / old);
        let refp = m.o[f] + d * m.cost;
        out.f.push(f);
        out.d.push(d);
        out.stop_level.push(refp - d * stop_frac * refp);
        out.target_level.push(refp + d * target_frac * refp);
        out.comm.push(s.comm[j]);
        out.time.push(m.t[f - 1]);
    }
    out
}

/// `_placebo`: share of random-entry draws (whole-week shifts) reaching the observed test mean.
fn placebo(set: Setting, m: &Mkt, s: &Sig, observed: f64, tests: &[(i64, i64)]) -> (f64, usize) {
    let t = m.t;
    let weeks = ((t[t.len() - 1] - t[0]) as f64 * 1e9 / (WEEK as f64 * 1e9)) as i64;
    if weeks <= 8 {
        return (1.0, 0);
    }
    let mut rng = Generator::new(7);
    let total = weeks * WEEK;
    let (mut hits, mut draws) = (0usize, 0usize);
    for _ in 0..PLACEBO_DRAWS {
        let shift = rng.integers(4, weeks - 4) * WEEK;
        let new_f: Vec<Option<usize>> = s
            .f
            .iter()
            .map(|&f| t.binary_search(&(t[0] + (t[f.min(t.len() - 1)] - t[0] + shift).rem_euclid(total))).ok())
            .collect();
        let moved = moved_signals(s, m, &new_f);
        if moved.d.is_empty() {
            continue;
        }
        let (r, _) = replay(set, m, &moved, 1.0);
        let in_test: Vec<bool> = moved.time.iter().map(|&x| tests.iter().any(|&(a, b)| x >= a && x < b)).collect();
        if in_test.iter().any(|&x| x) {
            draws += 1;
            hits += (masked_mean(&r, &in_test) >= observed) as usize;
        }
    }
    (if draws > 0 { (hits + 1) as f64 / (draws + 1) as f64 } else { 1.0 }, draws)
}

/// `axis_response`: one axis at a time around the own setting, whole history and year by year.
fn axis_response(cache: &mut Cache, s: &Sig) -> Value {
    let years: Vec<i32> = s.time.iter().map(|&x| chrono::Datelike::year(&clock::naive(x))).collect();
    let mut uniq = years.clone();
    uniq.sort();
    uniq.dedup();
    let mut out = serde_json::Map::new();
    for axis in ORDER {
        let mut rows = serde_json::Map::new();
        for v in 0..axis.len() {
            let (r, taken) = cache.get(axis.with(OWN, v), false).clone();
            let by_year: serde_json::Map<String, Value> = uniq
                .iter()
                .map(|&y| {
                    let mask: Vec<bool> = years.iter().map(|&x| x == y).collect();
                    (y.to_string(), json!(round_opt(masked_mean(&r, &mask), 4)))
                })
                .collect();
            rows.insert(
                axis.name(v).to_string(),
                json!({"mean_r": round_opt(plain_mean(&r), 4), "trades": taken.iter().filter(|&&x| x).count(), "years": by_year}),
            );
        }
        let key = match axis {
            Axis::Stop => "stop",
            Axis::Target => "target",
            Axis::Mgmt => "mgmt",
            Axis::Entry => "entry",
        };
        out.insert(key.to_string(), Value::Object(rows));
    }
    Value::Object(out)
}

fn optimise(m: &Mkt, s: &Sig) -> Value {
    if s.d.is_empty() {
        return json!({"verdict": "no_trades", "signals": 0, "reasons": ["no trade to replay"]});
    }
    let mut cache = Cache { m, s, store: HashMap::new() };
    let own_r = cache.get(OWN, false).0.clone();
    let k = s.d.len();
    let (mut segments, mut opt, mut own, mut stress, mut months, mut rhos) = (vec![], vec![], vec![], vec![], vec![], vec![]);
    let mut chosen_list = vec![];
    let (mut test_mask, mut tests) = (vec![false; k], vec![]);
    for (a, t0, t1) in windows(m.t) {
        let ts = |x: NaiveDateTime| x.and_utc().timestamp();
        let cut_i = (m.t.partition_point(|&x| x < ts(t0)) as i64 - m.cap as i64 - LIMIT_BARS as i64 - 1).max(0) as usize;
        let cut = m.t[cut_i];
        let train: Vec<bool> = s.time.iter().map(|&x| x >= ts(a) && x < cut).collect();
        let test: Vec<bool> = s.time.iter().map(|&x| x >= ts(t0) && x < ts(t1)).collect();
        let halves: Vec<Vec<bool>> = (0..(TRAIN_MONTHS / 6))
            .map(|i| {
                let (lo, hi) = (ts(add_months(a, 6 * i)), ts(add_months(a, 6 * (i + 1))));
                s.time.iter().zip(&train).map(|(&x, &tr)| tr && x >= lo && x < hi).collect()
            })
            .collect();
        let chosen = choose(&mut cache, &train, &halves);
        let opt_r = cache.get(chosen, false).0.clone();
        let n_test = test.iter().filter(|&&x| x).count();
        if n_test >= TRANSFER_MIN_SIGNALS {
            let grid: Vec<Setting> =
                (0..STOPS.len()).flat_map(|st| (0..TARGETS.len()).map(move |tg| Setting { entry: 0, stop: st, target: tg, mgmt: 0 })).collect();
            let (mut tr, mut te) = (vec![], vec![]);
            for g in grid {
                let r = &cache.get(g, false).0;
                tr.push(masked_mean(r, &train));
                te.push(masked_mean(r, &test));
            }
            let ptp = |v: &[f64]| v.iter().cloned().fold(f64::NEG_INFINITY, f64::max) - v.iter().cloned().fold(f64::INFINITY, f64::min);
            if tr.iter().all(|x| x.is_finite()) && ptp(&tr) > 0.0 && ptp(&te) > 0.0 {
                rhos.push(spearman(&tr, &te));
            }
        }
        let (om, wm) = (round_opt(masked_mean(&opt_r, &test), 4), round_opt(masked_mean(&own_r, &test), 4));
        segments.push(json!({"train_start": a.date().to_string(), "test_start": t0.date().to_string(),
                             "test_end": t1.date().to_string(), "setting": label(chosen), "own": chosen == OWN,
                             "signals": n_test, "optimised_mean_r": om, "own_mean_r": wm}));
        chosen_list.push(chosen);
        if n_test > 0 {
            let stressed = cache.get(chosen, true).0.clone();
            for j in (0..k).filter(|&j| test[j]) {
                opt.push(opt_r[j]);
                own.push(own_r[j]);
                stress.push(stressed[j]);
                months.push(clock::naive(s.time[j]).format("%Y-%m").to_string());
                test_mask[j] = true;
            }
            tests.push((ts(t0), ts(t1)));
        }
    }
    let used: Vec<&Value> = segments.iter().filter(|g| g["signals"].as_u64().unwrap() > 0).collect();
    let differ: Vec<&&Value> = used.iter().filter(|g| !g["own"].as_bool().unwrap()).collect();
    let better = if differ.is_empty() {
        0.0
    } else {
        // rounded figures, None compares as never better
        let b = differ.iter().filter(|g| match (g["optimised_mean_r"].as_f64(), g["own_mean_r"].as_f64()) {
            (Some(x), Some(y)) => x > y,
            _ => false,
        });
        b.count() as f64 / differ.len() as f64
    };
    let diff: Vec<f64> = opt.iter().zip(&own).map(|(a, b)| a - b).collect();
    let p_value = month_bootstrap(&diff, &months);
    let rho = if rhos.is_empty() { f64::NAN } else { np_mean(&rhos) };
    let last = chosen_list.last().copied().unwrap_or(OWN);
    let (mo, mw, ms) = (plain_mean(&opt), plain_mean(&own), plain_mean(&stress));

    let mut reasons: Vec<String> = vec![];
    if opt.len() < MIN_TEST_SIGNALS || used.len() < MIN_SEGMENTS {
        reasons.push(format!("V1: {} test signals in {} segments (needs {MIN_TEST_SIGNALS} and {MIN_SEGMENTS})", opt.len(), used.len()));
    }
    if differ.is_empty() {
        reasons.push("the strategy's own setting was kept in every window".to_string());
    }
    if !(mo > mw && p_value < P_MAX) {
        reasons.push(format!("V2: optimised {} vs own {} R per signal, p {:.3}", py_str(round_opt(mo, 4)), py_str(round_opt(mw, 4)), p_value));
    }
    if !(mo > 0.0 && ms > 0.0) {
        reasons.push(format!("V3: optimised mean {} R, {} with costs x{COST_STRESS:?}", py_str(round_opt(mo, 4)), py_str(round_opt(ms, 4))));
    }
    if !(rho > 0.0) {
        reasons.push(format!("V4: selection transfer rho {}", py_str(round_opt(rho, 3))));
    }
    if !differ.is_empty() && better < SEGMENTS_BETTER {
        reasons.push(format!("V5: better in {:.0}% of the segments where the setting changed", better * 100.0));
    }
    let (mut placebo_p, mut draws) = (None, 0);
    if reasons.is_empty() {
        let observed = masked_mean(&cache.get(last, false).0.clone(), &test_mask);
        let (p, d) = placebo(last, m, s, observed, &tests);
        placebo_p = Some(p);
        draws = d;
        if p >= P_MAX {
            reasons.push(format!("V6: random entries reach the result in {:.1}% of {d} draws", p * 100.0));
        }
    }
    let settings_evaluated = cache.settings_evaluated(); // before axis_response, as the dict is built
    json!({
        "verdict": if reasons.is_empty() { "candidate" } else { "keep" },
        "reasons": reasons,
        "signals": k,
        "test_signals": opt.len(),
        "segments": segments,
        "own_mean_r": round_opt(mw, 4),
        "optimised_mean_r": round_opt(mo, 4),
        "optimised_mean_r_costs_x1_5": round_opt(ms, 4),
        "p_value": round(p_value, 4),
        "selection_transfer_rho": round_opt(rho, 3),
        "segments_better_share": round(better, 3),
        "placebo_p": placebo_p,
        "placebo_draws": draws,
        "last_setting": label(last),
        "settings_evaluated": settings_evaluated,
        "axis_response": axis_response(&mut cache, s),
    })
}

/// validator `_optimise` + optimizer `prepare`: market and signals from the in-sample trades, then `optimise`.
pub fn optimise_trades(trades: &[Trade], bars: &crate::data::Bars, symbol: &str) -> Value {
    let spec = costs::execution(symbol);
    let spreads: Vec<f64> = if trades.is_empty() { vec![spec.spread_pips * spec.pip_size] } else { trades.iter().map(|t| t.spread).collect() };
    let cost = (np_mean(&spreads) + spec.slippage_pips * spec.pip_size) / 2.0;
    let per_price = spec.pip_value_per_lot / spec.pip_size;
    let t = &bars.t;
    let n = t.len();
    let index_of = |s: &str| t.binary_search(&parse_time(s).and_utc().timestamp()).map_or(-1, |i| i as i64);
    let mut sig = Sig { f: vec![], d: vec![], stop_level: vec![], target_level: vec![], comm: vec![], time: vec![] };
    let mut held = vec![];
    for tr in trades {
        let f = index_of(&tr.entry_time) + 1;
        let d = if tr.direction == "buy" { 1.0 } else { -1.0 };
        let ok = f > 0 && (f as usize) < n && d * (tr.entry_price - tr.initial_stop) > 0.0 && d * (tr.take_profit - tr.entry_price) > 0.0;
        if ok {
            sig.f.push(f as usize);
            sig.d.push(d);
            sig.stop_level.push(tr.initial_stop);
            sig.target_level.push(tr.take_profit);
            sig.comm.push(costs::commission_per_lot(symbol, tr.entry_price) / per_price);
            sig.time.push(t[f as usize - 1]);
            held.push(index_of(&tr.exit_time) - f + 1);
        }
    }
    let cap = held.iter().max().map_or(16, |&h| h.clamp(16, 2880) as usize);
    let m = Mkt { t, o: &bars.open, h: &bars.high, l: &bars.low, c: &bars.close, cost, cap };
    optimise(&m, &sig)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranks_and_spearman() {
        assert_eq!(ranks(&[3.0, 1.0, 3.0, 2.0]), vec![3.5, 1.0, 3.5, 2.0]);
        assert_eq!(spearman(&[1.0, 2.0, 3.0], &[10.0, 20.0, 30.0]), 1.0);
        assert_eq!(spearman(&[1.0, 2.0, 3.0], &[3.0, 2.0, 1.0]), -1.0);
    }

    #[test]
    fn labels_like_python() {
        assert_eq!(label(OWN), "market / stop x1.0 / own target / none");
        assert_eq!(label(Setting { entry: 1, stop: 0, target: 3, mgmt: 2 }), "limit_0.25 / stop x0.75 / target 2.0 R / trail_1r");
        assert_eq!(py_str(Some(-0.0559)), "-0.0559");
        assert_eq!(py_str(Some(2.0)), "2.0");
        assert_eq!(format!("{:.0}%", 0.125 * 100.0), "12%"); // Python f"{0.125:.0%}"
    }
}

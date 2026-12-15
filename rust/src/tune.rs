//! The strategy lab's tuning judge: backend/strategy_lab/tune.py `run_unit` (descend, walk-forward, plateau, PBO,
//! Benjamini-Hochberg, CPCV, Deflated Sharpe) and what it takes from param_search.py (`_p`, `pbo`, `cpcv`, `_r`,
//! `key`) and registry.py (`fingerprint`).
//!
//! It judges one strategy on one symbol from the trades of each setting, as tune.py saves them in
//! strategy_lab/runs/tune/<NAME>/<fingerprint[:12]>_<SYMBOL>.json. A setting whose file is not there stops the unit
//! (Python would simulate it). The axes and the strategy's own setting come with the unit (tune.py reads them from
//! the strategy's Python file); the validator's controls on a result nothing else rejects come from the caller.
//! Checked against Python's run_unit on the same files: research/rust_port/py_tune.py.

use crate::clock;
use crate::pyfloat;
use crate::reports::{benjamini_hochberg, compute_pbo};
use crate::validation::{add_months, deflated_sharpe, np_mean, np_std, np_sum, run_permutation_test};
use chrono::{Datelike, NaiveDateTime};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;

type R<T> = Result<T, String>;

const MAX_PASSES: usize = 4;
const MIN_GAIN: f64 = 0.005;
pub(crate) const MIN_TRADES: usize = 30;
pub(crate) const MIN_YEAR_TRADES: usize = 10;
pub(crate) const PLATEAU: f64 = 0.8;
pub(crate) const P_MAX: f64 = 0.05;
pub(crate) const BH_Q: f64 = 0.10;
pub(crate) const MAX_BEST_LOSES: f64 = 0.5;
const CPCV_GROUPS: usize = 6;
const CPCV_TEST_GROUPS: usize = 2;
const N_PERMUTATIONS: usize = 1000;
const PBO_PARTS: usize = 16;
pub(crate) const TRAIN_MONTHS: i32 = 24;
pub(crate) const TEST_MONTHS: i32 = 6;
pub(crate) const COST_STRESS: &str = "1.5";
pub(crate) const NS: i64 = 1_000_000_000;

/// A setting: (parameter, value) in the strategy's own order.
pub type Setting = Vec<(String, f64)>;

/// One saved simulation: entry and exit in nanoseconds (UTC), return and stressed return in % of the capital.
#[derive(Default, Clone)]
pub struct Trades {
    pub entry: Vec<i64>,
    pub exit: Vec<i64>,
    pub ret: Vec<f64>,
    pub stress: Vec<f64>,
}

impl Trades {
    pub(crate) fn len(&self) -> usize {
        self.ret.len()
    }

    pub(crate) fn keep(&self, mask: &[bool]) -> Trades {
        let mut out = Trades::default();
        for i in (0..self.len()).filter(|&i| mask[i]) {
            out.entry.push(self.entry[i]);
            out.exit.push(self.exit[i]);
            out.ret.push(self.ret[i]);
            out.stress.push(self.stress[i]);
        }
        out
    }

    pub(crate) fn extend(&mut self, o: &Trades) {
        self.entry.extend(&o.entry);
        self.exit.extend(&o.exit);
        self.ret.extend(&o.ret);
        self.stress.extend(&o.stress);
    }
}

// ── SHA-256 (registry.fingerprint), FIPS 180-4 ──────────────────────────────────────────────────────────────────

pub fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98,
        0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
        0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8,
        0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
        0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
        0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
        0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] =
        [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    let mut msg = data.to_vec();
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&((data.len() as u64) * 8).to_be_bytes());
    for block in msg.chunks(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([block[4 * i], block[4 * i + 1], block[4 * i + 2], block[4 * i + 3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let mut v = h;
        for i in 0..64 {
            let s1 = v[4].rotate_right(6) ^ v[4].rotate_right(11) ^ v[4].rotate_right(25);
            let ch = (v[4] & v[5]) ^ (!v[4] & v[6]);
            let t1 = v[7].wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0 = v[0].rotate_right(2) ^ v[0].rotate_right(13) ^ v[0].rotate_right(22);
            let maj = (v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]);
            let t2 = s0.wrapping_add(maj);
            v = [t1.wrapping_add(t2), v[0], v[1], v[2], v[3].wrapping_add(t1), v[4], v[5], v[6]];
        }
        for i in 0..8 {
            h[i] = h[i].wrapping_add(v[i]);
        }
    }
    h.iter().map(|x| format!("{x:08x}")).collect()
}

/// `registry.fingerprint(setting)`: sha256 of `json.dumps(setting, sort_keys=True, separators=(",", ":"))`.
pub fn fingerprint(setting: &Setting) -> String {
    let sorted: BTreeMap<&str, f64> = setting.iter().map(|(k, v)| (k.as_str(), *v)).collect();
    let body: Vec<String> =
        sorted.iter().map(|(k, v)| format!("{}:{}", Value::String(k.to_string()), pyfloat::repr(*v))).collect();
    sha256_hex(format!("{{{}}}", body.join(",")).as_bytes())
}

fn fp12(setting: &Setting) -> String {
    fingerprint(setting)[..12].to_string()
}

/// Python's `format(x, "g")`: 6 significant digits, trailing zeros dropped, exponent below 1e-4 or from 1e6.
pub fn fmt_g(x: f64) -> String {
    if x == 0.0 {
        return if x.is_sign_negative() { "-0".into() } else { "0".into() };
    }
    let sci = format!("{:.5e}", x);
    let (mant, exp) = sci.split_once('e').unwrap();
    let exp: i32 = exp.parse().unwrap();
    if (-4..6).contains(&exp) {
        let s = format!("{:.*}", (5 - exp) as usize, x);
        let s = if s.contains('.') { s.trim_end_matches('0').trim_end_matches('.').to_string() } else { s };
        return s;
    }
    let m = if mant.contains('.') { mant.trim_end_matches('0').trim_end_matches('.') } else { mant };
    format!("{}e{}{:02}", m, if exp < 0 { '-' } else { '+' }, exp.abs())
}

/// `param_search.key`: "name=value,..." in name order, values as `{:g}`.
pub fn key(setting: &Setting) -> String {
    let sorted: BTreeMap<&str, f64> = setting.iter().map(|(k, v)| (k.as_str(), *v)).collect();
    sorted.iter().map(|(k, v)| format!("{k}={}", fmt_g(*v))).collect::<Vec<_>>().join(",")
}

fn with(setting: &Setting, p: &str, v: f64) -> Setting {
    setting.iter().map(|(k, x)| (k.clone(), if k == p { v } else { *x })).collect()
}

fn same_setting(a: &Setting, b: &Setting) -> bool {
    a.len() == b.len() && a.iter().all(|(k, v)| b.iter().any(|(k2, v2)| k == k2 && v == v2))
}

fn setting_json(s: &Setting) -> Value {
    Value::Object(s.iter().map(|(k, v)| (k.clone(), json!(v))).collect())
}

/// `param_search._r`: round(x, 5), None when not finite.
pub(crate) fn r5(x: f64) -> Value {
    if x.is_finite() { json!(pyfloat::round(x, 5)) } else { Value::Null }
}

pub(crate) fn r5_str(x: f64) -> String {
    if x.is_finite() { pyfloat::repr(pyfloat::round(x, 5)) } else { "None".into() }
}

pub(crate) fn mean(x: &[f64]) -> f64 {
    if x.is_empty() { f64::NAN } else { np_mean(x) }
}

/// `param_search._p`: the validator's bootstrap share as (hits + 1) / (draws + 1).
pub(crate) fn p_value(returns: &[f64]) -> f64 {
    if returns.len() < 2 {
        return 1.0;
    }
    let share = run_permutation_test(returns, N_PERMUTATIONS, 42).p_value;
    ((share * N_PERMUTATIONS as f64).round_ties_even() + 1.0) / (N_PERMUTATIONS + 1) as f64
}

/// pandas' grouped sum and mean (cython group_sum / group_mean): Kahan-compensated, in row order.
#[derive(Default, Clone, Copy)]
pub(crate) struct Kahan {
    pub(crate) sum: f64,
    comp: f64,
    pub(crate) n: usize,
}

impl Kahan {
    pub(crate) fn add(&mut self, x: f64) {
        self.n += 1;
        let y = x - self.comp;
        let t = self.sum + y;
        self.comp = t - self.sum - y;
        if self.comp.is_nan() {
            self.comp = 0.0;
        }
        self.sum = t;
    }
}

pub(crate) fn parse_ns(iso: &str) -> R<i64> {
    let t = chrono::DateTime::parse_from_rfc3339(iso).map_err(|e| format!("{iso}: {e}"))?;
    Ok(t.timestamp() * NS + t.timestamp_subsec_nanos() as i64)
}

pub(crate) fn naive(ns: i64) -> NaiveDateTime {
    clock::naive(ns.div_euclid(NS))
}

pub(crate) fn ns_of(t: NaiveDateTime) -> i64 {
    t.and_utc().timestamp() * NS
}

/// A unit's trades as tune.trades() gives them, read once.
pub struct Runs {
    dir: PathBuf,
    name: String,
    symbol: String,
    cache: HashMap<String, Trades>,
}

impl Runs {
    pub fn new(dir: PathBuf, name: &str, symbol: &str) -> Runs {
        Runs { dir, name: name.into(), symbol: symbol.into(), cache: HashMap::new() }
    }

    fn get(&mut self, fp: &str) -> R<&Trades> {
        if !self.cache.contains_key(fp) {
            let path = self.dir.join(&self.name).join(format!("{fp}_{}.json", self.symbol));
            let text = std::fs::read_to_string(&path).map_err(|_| format!("MISSING {fp}"))?;
            let rows: Vec<Value> = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
            let mut t = Trades::default();
            for r in &rows {
                t.entry.push(parse_ns(r[1].as_str().ok_or("entry")?)?);
                t.exit.push(parse_ns(r[2].as_str().ok_or("exit")?)?);
                t.ret.push(r[3].as_f64().ok_or("ret")?);
                t.stress.push(r[4].as_f64().ok_or("stress")?);
            }
            self.cache.insert(fp.to_string(), t);
        }
        Ok(&self.cache[fp])
    }
}

/// What a unit needs from outside: the trades, the axes and the own setting, the trial counts and p-value families.
pub struct Unit<'a> {
    pub runs: Runs,
    pub axes: Vec<(String, Vec<f64>)>,
    pub own: Setting,
    pub family: &'a [f64],
    pub lab_p_values: &'a [f64],
    pub validation_trials: u64,
    pub holdout_start: i64,
    /// the validator's random_entries_p_value on the kept setting (tune.py: validator.validate(...)["tests"])
    pub random_entries_p: Option<f64>,
}

struct Search<'u, 'a> {
    unit: &'u mut Unit<'a>,
    /// tune.py's `seen`: fingerprint -> setting, in first-evaluation order
    seen: Vec<(String, Setting)>,
}

impl Search<'_, '_> {
    fn evaluate(&mut self, s: &Setting) -> R<String> {
        let fp = fp12(s);
        if !self.seen.iter().any(|(f, _)| *f == fp) {
            self.seen.push((fp.clone(), s.clone()));
        }
        if let Err(e) = self.unit.runs.get(&fp) {
            if std::env::var("TUNE_DEBUG").is_ok() {
                eprintln!("seen: {:?}", self.seen.iter().map(|(f, _)| f.as_str()).collect::<Vec<_>>());
                eprintln!("missing {} = {}", fp, key(s));
            }
            return Err(e);
        }
        Ok(fp)
    }

    fn trades(&mut self, fp: &str) -> &Trades {
        self.unit.runs.get(fp).expect("evaluated first")
    }

    /// tune._mean: the mean of the kept trades, NaN under MIN_TRADES.
    fn masked_mean(&mut self, fp: &str, mask: &[bool]) -> f64 {
        let t = self.trades(fp);
        let kept: Vec<f64> = (0..t.len()).filter(|&i| mask[i]).map(|i| t.ret[i]).collect();
        if kept.len() >= MIN_TRADES { np_mean(&kept) } else { f64::NAN }
    }

    fn descend(&mut self, start: &Setting, use_: &dyn Fn(&Trades) -> Vec<bool>) -> R<Setting> {
        let mut cur = start.clone();
        let axes = self.unit.axes.clone();
        for _ in 0..MAX_PASSES {
            let mut moved = false;
            for (p, values) in &axes {
                let now = cur.iter().find(|(k, _)| k == p).unwrap().1;
                let (mut plain, mut noise) = (Vec::with_capacity(values.len()), f64::NAN);
                for &v in values {
                    let fp = self.evaluate(&with(&cur, p, v))?;
                    let mask = use_(self.trades(&fp));
                    plain.push(self.masked_mean(&fp, &mask));
                    let n = mask.iter().filter(|&&m| m).count();
                    if v == now && n >= MIN_TRADES {
                        let t = self.trades(&fp);
                        let kept: Vec<f64> = (0..t.len()).filter(|&i| mask[i]).map(|i| t.ret[i]).collect();
                        noise = np_std(&kept, 1) / (n as f64).sqrt();
                    }
                }
                let smooth: Vec<f64> = (0..values.len())
                    .map(|i| {
                        if !plain[i].is_finite() {
                            return f64::NAN;
                        }
                        let near: Vec<f64> = [i.wrapping_sub(1), i, i + 1]
                            .iter()
                            .filter(|&&j| j < values.len())
                            .map(|&j| plain[j])
                            .collect();
                        // np.nanmean: NaN as 0 in the sum, divided by the finite count
                        let zeroed: Vec<f64> = near.iter().map(|&x| if x.is_nan() { 0.0 } else { x }).collect();
                        np_sum(&zeroed) / near.iter().filter(|x| !x.is_nan()).count() as f64
                    })
                    .collect();
                let at = values.iter().position(|&v| v == now).expect("own value on its axis");
                let gain = if noise.is_finite() { pyfloat::max(MIN_GAIN, noise) } else { MIN_GAIN };
                let (mut best, mut bar) = (now, (if smooth[at].is_finite() { smooth[at] } else { 0.0 }) + gain);
                for (i, &v) in values.iter().enumerate() {
                    if v != now && smooth[i].is_finite() && smooth[i] >= bar {
                        best = v;
                        bar = smooth[i];
                    }
                }
                if best != now {
                    cur = with(&cur, p, best);
                    moved = true;
                }
            }
            if !moved {
                break;
            }
        }
        Ok(cur)
    }
}

fn all(t: &Trades) -> Vec<bool> {
    vec![true; t.len()]
}

/// tune.run_unit's entry (without "at"): status, reason, settings, trials, details. Err("MISSING <fp>") when a
/// setting was never simulated.
pub fn run_unit(unit: &mut Unit) -> R<Value> {
    let own = unit.own.clone();
    let hold = unit.holdout_start;
    let mut s = Search { unit, seen: Vec::new() };
    let final_ = s.descend(&own, &all)?;
    let mut reasons: Vec<String> = Vec::new();
    let mut details = Map::new();
    details.insert("own".into(), setting_json(&own));
    details.insert("final".into(), setting_json(&final_));
    let (status, text);
    if same_setting(&final_, &own) {
        status = "kept";
        text = format!("the file's own setting stayed the best of {} settings tried", s.seen.len());
    } else {
        let own_fp = s.evaluate(&own)?;
        let start = s.trades(&own_fp).entry.iter().copied().min().unwrap_or(hold);
        let (mut oos, mut own_oos, mut windows) = (Trades::default(), Trades::default(), Vec::new());
        // optimizer._windows(pd.DatetimeIndex([start, HOLDOUT_START])), full test windows only
        let holdout = naive(hold);
        let mut spans = Vec::new();
        let mut a = naive(start);
        while add_months(a, TRAIN_MONTHS) < holdout {
            let t0 = add_months(a, TRAIN_MONTHS);
            spans.push((a, t0, add_months(t0, TEST_MONTHS)));
            a = add_months(a, TEST_MONTHS);
        }
        for (a, t0, t1) in spans {
            if t1 > holdout {
                break;
            }
            let (a_ns, t0_ns, t1_ns) = (ns_of(a), ns_of(t0), ns_of(t1));
            let train = move |t: &Trades| -> Vec<bool> {
                (0..t.len()).map(|i| t.entry[i] >= a_ns && t.exit[i] < t0_ns).collect()
            };
            let chosen = s.descend(&own, &train)?;
            let fp = s.evaluate(&chosen)?;
            let in_test = |t: &Trades| -> Vec<bool> {
                (0..t.len()).map(|i| t.entry[i] >= t0_ns && t.entry[i] < t1_ns).collect()
            };
            let test = { let t = s.trades(&fp); t.keep(&in_test(t)) };
            let own_part = { let t = s.trades(&own_fp); t.keep(&in_test(t)) };
            windows.push(json!({
                "test_start": t0.date().to_string(), "setting": key(&chosen), "own": same_setting(&chosen, &own),
                "trades": test.len(), "mean_pct": r5(mean(&test.ret)),
            }));
            oos.extend(&test);
            own_oos.extend(&own_part);
        }
        let m = mean(&oos.ret);
        let own_mean = if own_oos.len() > 0 { np_mean(&own_oos.ret) } else { 0.0 };
        let p = p_value(&oos.ret);
        let mut years: BTreeMap<i32, Kahan> = BTreeMap::new();
        for i in 0..oos.len() {
            years.entry(naive(oos.entry[i]).year()).or_default().add(oos.ret[i]);
        }
        let good_years =
            years.values().filter(|k| k.n >= MIN_YEAR_TRADES && k.sum / k.n as f64 > 0.0).count();
        let stress = mean(&oos.stress);
        let total_trials = s.unit.validation_trials + s.seen.len() as u64;
        let seen = s.seen.clone();
        let mut tried = Trades::default();
        let mut tried_config = Vec::new();
        for (k, (fp, _)) in seen.iter().enumerate() {
            let t = s.trades(fp);
            tried.extend(t);
            tried_config.extend(std::iter::repeat(k).take(t.len()));
        }
        let dsr = if oos.len() >= MIN_TRADES { deflated_sharpe(&oos.ret, total_trials) } else { 0.0 };
        if oos.len() < MIN_TRADES {
            reasons.push(format!("{} test trades (needs {MIN_TRADES})", oos.len()));
        }
        if good_years < 2 {
            reasons.push(format!("profitable in {good_years} year(s) (needs 2)"));
        }
        if !(m > 0.0 && p < P_MAX) {
            reasons.push(format!("test record {} % a trade, p {:.3}", r5_str(m), p));
        }
        if !(m > own_mean) {
            reasons.push(format!("no better than the file's own setting on the same months ({} %)", r5_str(own_mean)));
        }
        if !(stress > 0.0) {
            reasons.push(format!("with costs x{COST_STRESS}: {} % a trade", r5_str(stress)));
        }
        if dsr < crate::validation::THRESHOLD_DEFLATED_SHARPE {
            reasons.push(format!("Deflated Sharpe {:.3} at {} trials", dsr, total_trials));
        }
        let overfit = pbo(&tried, &tried_config, seen.len());
        let loses = overfit["best_loses_out_of_sample"].as_f64();
        if let Some(l) = loses.filter(|&l| l > MAX_BEST_LOSES) {
            reasons.push(format!(
                "the best of {} settings on half the weeks loses on the other half in {:.0}% of the splits (needs \
                 {:.0}% or less; PBO {})",
                seen.len(),
                l * 100.0,
                MAX_BEST_LOSES * 100.0,
                overfit["pbo"].as_f64().map(pyfloat::repr).unwrap_or_else(|| "None".into())
            ));
        }
        let final_fp = s.evaluate(&final_)?;
        let mask = all(s.trades(&final_fp));
        let best = s.masked_mean(&final_fp, &mask);
        let mut weak = 0;
        for (p, values) in s.unit.axes.clone() {
            let v = final_.iter().find(|(k, _)| *k == p).unwrap().1;
            let i = values.iter().position(|&x| x == v).expect("value on its axis");
            for j in [i.wrapping_sub(1), i + 1] {
                if j < values.len() {
                    let fp = s.evaluate(&with(&final_, &p, values[j]))?;
                    let mask = all(s.trades(&fp));
                    let nb = s.masked_mean(&fp, &mask);
                    if !(nb >= PLATEAU * best) {
                        weak += 1;
                    }
                }
            }
        }
        if !(best > 0.0) || weak > 0 {
            reasons.push(format!("not on a plateau: {weak} neighbour(s) under 80% of it"));
        }
        let seen = s.seen.clone(); // the neighbours may have added settings
        let mut p_values = Map::new();
        let mut ps = Vec::new();
        for (fp, _) in &seen {
            let pv = p_value(&s.trades(fp).ret.clone());
            p_values.insert(fp.clone(), json!(pv));
            ps.push(pv);
        }
        let fam: Vec<f64> = s.unit.family.iter().chain(s.unit.lab_p_values).copied().collect();
        let all_p: Vec<f64> = fam.iter().chain(&ps).copied().collect();
        let kept = benjamini_hochberg(&all_p, BH_Q);
        let final_at = seen.iter().position(|(f, _)| *f == final_fp).unwrap();
        if !kept[fam.len() + final_at] {
            reasons.push(format!(
                "p {:.4} dropped by Benjamini-Hochberg among {} p-values",
                ps[final_at],
                kept.len()
            ));
        }
        if reasons.is_empty() {
            let held = (0..tried.len()).map(|i| tried.exit[i] - tried.entry[i]).max().unwrap_or(0);
            let folds = cpcv(
                &mut |train| {
                    let chosen = s.descend(&own, train)?;
                    let fp = s.evaluate(&chosen)?;
                    Ok(s.trades(&fp).clone())
                },
                start,
                hold,
                held,
            )?;
            let (n, good) = (folds["paths"].as_array().unwrap().len(), folds["profitable"].as_u64().unwrap());
            details.insert("cpcv".into(), folds);
            if good as usize != n {
                reasons.push(format!("CPCV: {good} of {n} out-of-sample paths profitable (needs all {n})"));
            }
        }
        if reasons.is_empty() {
            let rp = s.unit.random_entries_p;
            details.insert("random_entries_p".into(), json!(rp));
            if !(rp.unwrap_or(1.0) < P_MAX) {
                reasons.push(format!(
                    "random entries reach the result (p {})",
                    rp.map(pyfloat::repr).unwrap_or_else(|| "None".into())
                ));
            }
        }
        if reasons.is_empty() {
            return Err("the final period and the copy need the validator: not ported".into());
        }
        details.insert("windows".into(), Value::Array(windows));
        details.insert("p_values".into(), Value::Object(p_values));
        details.insert("total_trials".into(), json!(total_trials));
        details.insert(
            "oos".into(),
            json!({
                "trades": oos.len(), "mean_pct": r5(m), "p_value": pyfloat::round(p, 4), "own_mean_pct": r5(own_mean),
                "stress_mean_pct": r5(stress), "deflated_sharpe": pyfloat::round(dsr, 4), "pbo": overfit["pbo"],
                "best_loses_out_of_sample": overfit["best_loses_out_of_sample"], "good_years": good_years,
            }),
        );
        status = "rejected";
        text = reasons.join("; ");
    }
    Ok(json!({
        "status": status, "reason": text, "setting": key(&final_), "own": key(&own), "trials": s.seen.len(),
        "copy": null, "details": Value::Object(details),
    }))
}

/// `param_search.pbo`: compute_pbo of the settings on their weekly returns (exit week, Monday to Sunday, UTC).
pub(crate) fn pbo(tried: &Trades, config: &[usize], n_configs: usize) -> Value {
    if tried.len() == 0 {
        return json!({"pbo": null, "best_loses_out_of_sample": null});
    }
    // pivot_table(index=week, columns=config, aggfunc="sum", fill_value=0.0), weeks in order
    let mut cells: BTreeMap<i64, Vec<Kahan>> = BTreeMap::new();
    for i in 0..tried.len() {
        let day = naive(tried.exit[i]).date();
        let monday = day - chrono::Duration::days(day.weekday().num_days_from_monday() as i64);
        let row = cells.entry(monday.num_days_from_ce() as i64).or_insert_with(|| vec![Kahan::default(); n_configs]);
        row[config[i]].add(tried.ret[i]);
    }
    let matrix: Vec<Vec<f64>> = cells.values().map(|r| r.iter().map(|k| k.sum).collect()).collect();
    compute_pbo(&matrix, n_configs, PBO_PARTS)
}

/// `param_search.cpcv`: the setting choice replayed on every purged, embargoed CPCV split of start..holdout.
/// pick(train) gives the trades of the setting chosen on the trades train keeps (nanoseconds throughout).
pub(crate) type Train<'t> = &'t dyn Fn(&Trades) -> Vec<bool>;

pub(crate) fn cpcv(pick: &mut dyn FnMut(Train) -> R<Trades>, start: i64, hold: i64, embargo: i64) -> R<Value> {
    // np.linspace(start.value, HOLDOUT_START.value, 7).astype("int64")
    let (a, b) = (start as f64, hold as f64);
    let step = (b - a) / CPCV_GROUPS as f64;
    let edges: Vec<i64> = (0..=CPCV_GROUPS)
        .map(|i| if i == CPCV_GROUPS { b as i64 } else { (i as f64 * step + a) as i64 })
        .collect();
    let combos = |n: usize, k: usize| -> Vec<Vec<usize>> {
        let mut out = Vec::new();
        let mut c: Vec<usize> = (0..k).collect();
        loop {
            out.push(c.clone());
            let mut i = k;
            while i > 0 && c[i - 1] == n - k + i - 1 {
                i -= 1;
            }
            if i == 0 {
                return out;
            }
            c[i - 1] += 1;
            for j in i..k {
                c[j] = c[j - 1] + 1;
            }
        }
    };
    let n_paths = combos(CPCV_GROUPS - 1, CPCV_TEST_GROUPS - 1).len();
    let mut paths: Vec<Trades> = (0..n_paths).map(|_| Trades::default()).collect();
    let mut seen_g = [0usize; CPCV_GROUPS];
    for test in combos(CPCV_GROUPS, CPCV_TEST_GROUPS) {
        let (e, t) = (edges.clone(), test.clone());
        let train = move |df: &Trades| -> Vec<bool> {
            (0..df.len())
                .map(|i| {
                    let mut keep = df.entry[i] >= e[0] && df.exit[i] < hold;
                    for &g in &t {
                        keep &= !(df.entry[i] < e[g + 1] + embargo && df.exit[i] >= e[g]);
                    }
                    keep
                })
                .collect()
        };
        let t = pick(&train)?;
        for &g in &test {
            let mask: Vec<bool> = (0..t.len()).map(|i| t.entry[i] >= edges[g] && t.entry[i] < edges[g + 1]).collect();
            let part = t.keep(&mask);
            paths[seen_g[g]].extend(&part);
            seen_g[g] += 1;
        }
    }
    let means: Vec<f64> = paths.iter().map(|p| mean(&p.ret)).collect();
    Ok(json!({
        "paths": paths.iter().zip(&means).map(|(p, &m)| json!([p.len(), r5(m)])).collect::<Vec<_>>(),
        "profitable": means.iter().filter(|&&m| m > 0.0).count(),
        "embargo_hours": pyfloat::round(embargo as f64 / (3600.0 * NS as f64), 1),
    }))
}

// ── the trades of one setting: param_search._trades + _row on CutLoader(HOLDOUT_START) ─────────────────────────

/// Bars cut at the final period's start, as param_search.CutLoader gives them, read once per symbol and timeframe.
pub struct Bars {
    data_dir: PathBuf,
    holdout: i64,
    m1: HashMap<String, crate::data::Bars>,
    m15: HashMap<String, crate::data::Frame>,
    frames: HashMap<(String, i64), crate::data::Frame>,
}

impl Bars {
    /// `holdout`: HOLDOUT_START in seconds.
    pub fn new(data_dir: PathBuf, holdout: i64) -> Bars {
        Bars { data_dir, holdout, m1: HashMap::new(), m15: HashMap::new(), frames: HashMap::new() }
    }

    fn load(&mut self, symbol: &str) -> R<()> {
        if !self.m1.contains_key(symbol) {
            let m1 = crate::data::load_m1(&self.data_dir, symbol)?.before(self.holdout);
            let m15 = crate::data::Frame::new(crate::data::resample(&m1, clock::M15), 300);
            self.m15.insert(symbol.to_string(), m15);
            self.m1.insert(symbol.to_string(), m1);
        }
        Ok(())
    }

    fn frame(&mut self, symbol: &str, tf: crate::strategies::Tf) -> R<()> {
        self.load(symbol)?;
        let key = (symbol.to_string(), tf.seconds());
        if !self.frames.contains_key(&key) {
            let f = tf.frame(&self.m1[symbol]);
            self.frames.insert(key, f);
        }
        Ok(())
    }

    /// The setting's trades on the symbol before HOLDOUT_START as tune.trades() saves them: symbol, entry, exit,
    /// return % of the capital, and the same with spread, slippage and commission x1.5 (param_search._row).
    pub fn rows(&mut self, name: &str, symbol: &str, setting: &[(String, f64)], costs: &crate::costs::CostData) -> R<Vec<Value>> {
        Ok(rows(symbol, &self.trades(name, symbol, setting, costs)?))
    }

    /// The setting's simulated trades on the symbol before HOLDOUT_START.
    pub fn trades(&mut self, name: &str, symbol: &str, setting: &[(String, f64)], costs: &crate::costs::CostData)
        -> R<Vec<crate::sim::Trade>> {
        self.run(crate::strategies::create_tuned(name, symbol, setting)?, symbol, costs)
    }

    /// A strategy's simulated trades on the symbol before HOLDOUT_START.
    pub fn run(&mut self, mut strategy: Box<dyn crate::strategies::Strategy>, symbol: &str, costs: &crate::costs::CostData)
        -> R<Vec<crate::sim::Trade>> {
        self.load(symbol)?;
        let tfs = strategy.frames().to_vec();
        for &tf in &tfs {
            self.frame(symbol, tf)?;
        }
        let others = strategy.others();
        if let Some((tf, names)) = &others {
            for o in names {
                self.frame(o, *tf)?;
            }
        }
        let frames: Vec<&crate::data::Frame> = tfs.iter().map(|tf| &self.frames[&(symbol.to_string(), tf.seconds())]).collect();
        let others: Vec<(&str, &crate::data::Frame)> = others.as_ref().map_or(Vec::new(), |(tf, names)| {
            names.iter().map(|o| (o.as_str(), &self.frames[&(o.clone(), tf.seconds())])).collect()
        });
        let market = crate::sim::Market { symbol, m15: &self.m15[symbol], frames, others, m1: &self.m1[symbol], costs };
        Ok(crate::sim::Simulator::new(&market, strategy.as_mut()).run(0))
    }
}

/// `param_search._row` of each trade: symbol, entry, exit, return % of the capital, and the same with spread,
/// slippage and commission x1.5.
pub fn rows(symbol: &str, trades: &[crate::sim::Trade]) -> Vec<Value> {
    let spec = crate::costs::execution(symbol);
    trades
        .iter()
        .map(|t| {
            let extra = (COST_STRESS_X - 1.0) * t.lot_size
                * ((spec.spread_pips + spec.slippage_pips) * spec.pip_value_per_lot
                    + crate::costs::commission_per_lot(symbol, t.entry_price));
            json!([symbol, t.entry_time, t.exit_time, t.return_pct, (t.pnl - extra) / crate::sim::INITIAL_CAPITAL * 100.0])
        })
        .collect()
}

const COST_STRESS_X: f64 = 1.5;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_known_vectors() {
        assert_eq!(sha256_hex(b""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert_eq!(sha256_hex(b"abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        let long = vec![b'a'; 1000];
        assert_eq!(sha256_hex(&long), "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3");
    }

    #[test]
    fn g_format() {
        assert_eq!(fmt_g(55.0), "55");
        assert_eq!(fmt_g(0.3), "0.3");
        assert_eq!(fmt_g(1.25), "1.25");
        assert_eq!(fmt_g(0.005), "0.005");
        assert_eq!(fmt_g(0.00001), "1e-05");
        assert_eq!(fmt_g(1234567.0), "1.23457e+06");
        assert_eq!(fmt_g(-2.0), "-2");
    }

    /// Every value of every parameter strategy_lab/tune_params.json lists is a setting the Rust strategy accepts.
    #[test]
    fn every_table_value_is_settable() {
        let table: Value = serde_json::from_str(
            &std::fs::read_to_string("../backend/strategy_lab/tune_params.json").expect("the backend's table"),
        )
        .unwrap();
        let mut n = 0;
        for (name, entry) in table.as_object().unwrap() {
            for (param, spec) in entry["params"].as_object().unwrap() {
                for v in spec["values"].as_array().unwrap() {
                    let setting = [(param.clone(), v.as_f64().unwrap())];
                    if let Err(e) = crate::strategies::create_tuned(name, "EURUSD", &setting) {
                        panic!("{e}");
                    }
                    n += 1;
                }
            }
        }
        assert!(n > 900, "{n} values");
    }
}

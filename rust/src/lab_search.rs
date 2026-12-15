//! The strategy lab's verdict on a sheet: backend/strategy_lab/param_search.py `judge` (with `choose`,
//! `walk_forward`, `neighbours`, `defaults`) on the trades of every setting of its grid, read from the files
//! `simulate_one` saves (`collect` without the simulation: a missing file is an error).
//!
//! What `run` adds after a verdict without reasons (the validator's controls on the kept setting, the final period)
//! and the registry's bookkeeping stay in Python. Checked against Python's judge: research/rust_port/py_lab.py judge.

use crate::reports::benjamini_hochberg;
use crate::strategies::lab::settings;
use crate::tune::{
    cpcv, fingerprint, key, mean, naive, ns_of, p_value, parse_ns, pbo, r5, r5_str, Kahan, Setting, Trades,
    BH_Q, COST_STRESS, MAX_BEST_LOSES, MIN_TRADES, MIN_YEAR_TRADES, NS, PLATEAU, P_MAX, TEST_MONTHS, TRAIN_MONTHS,
};
use crate::validation::{add_months, deflated_sharpe, THRESHOLD_DEFLATED_SHARPE};
use crate::pyfloat;
use chrono::Datelike;
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::path::Path;

type R<T> = Result<T, String>;

const MIN_GOOD: usize = 2;

/// `collect`'s frame: the trades of every setting (index into `settings(sheet)`) on every market (index into the
/// sheet's markets), setting by setting, market by market, as the files hold them.
#[derive(Default)]
pub struct SheetTrades {
    pub t: Trades,
    pub config: Vec<usize>,
    pub symbol: Vec<usize>,
}

impl SheetTrades {
    /// The trades of runs/<NAME>/v<version>/<fingerprint[:12]>_<SYMBOL>.json for every setting and market.
    pub fn read(runs: &Path, sheet: &Value, version: usize) -> R<SheetTrades> {
        let name = sheet["name"].as_str().ok_or("sheet without name")?;
        let dir = runs.join(name).join(format!("v{version}"));
        let mut out = SheetTrades::default();
        for (c, setting) in settings(sheet)?.iter().enumerate() {
            for (m, symbol) in markets(sheet)?.iter().enumerate() {
                let path = dir.join(format!("{}_{symbol}.json", &fingerprint(setting)[..12]));
                let text = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
                let rows: Vec<Value> = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
                for r in &rows {
                    out.t.entry.push(parse_ns(r[1].as_str().ok_or("entry")?)?);
                    out.t.exit.push(parse_ns(r[2].as_str().ok_or("exit")?)?);
                    out.t.ret.push(r[3].as_f64().ok_or("ret")?);
                    out.t.stress.push(r[4].as_f64().ok_or("stress")?);
                    out.config.push(c);
                    out.symbol.push(m);
                }
            }
        }
        Ok(out)
    }

    fn keep(&self, mask: &[bool]) -> SheetTrades {
        let pick = |v: &[usize]| (0..v.len()).filter(|&i| mask[i]).map(|i| v[i]).collect();
        SheetTrades { t: self.t.keep(mask), config: pick(&self.config), symbol: pick(&self.symbol) }
    }

    fn of_config(&self, c: usize) -> Vec<bool> {
        self.config.iter().map(|&k| k == c).collect()
    }
}

fn markets(sheet: &Value) -> R<Vec<String>> {
    sheet["markets"].as_array().ok_or("sheet without markets")?.iter()
        .map(|m| m.as_str().map(String::from).ok_or_else(|| "market not a string".to_string())).collect()
}

/// `neighbours`: the keys of the settings one step away on one parameter, inside its grid.
fn neighbours(setting: &Setting, sheet: &Value) -> Vec<String> {
    let mut out = vec![];
    for (name, p) in sheet["parameters"].as_object().unwrap() {
        let (step, lo, hi) = (p["step"].as_f64().unwrap(), p["min"].as_f64().unwrap(), p["max"].as_f64().unwrap());
        let now = setting.iter().find(|(k, _)| k == name).unwrap().1;
        for d in [-1.0, 1.0] {
            let v = now + d * step;
            if lo - 1e-9 <= v && v <= hi + 1e-9 {
                out.push(key(&setting.iter().map(|(k, x)| (k.clone(), if k == name { v } else { *x })).collect()));
            }
        }
    }
    out
}

/// Grouped (Kahan) mean and size of each setting's kept trades, settings in key order (pandas' groupby sort).
fn by_config(trades: &SheetTrades, mask: &[bool], keys: &[String]) -> BTreeMap<String, (f64, usize)> {
    let mut sums: BTreeMap<&str, Kahan> = BTreeMap::new();
    for i in (0..mask.len()).filter(|&i| mask[i]) {
        sums.entry(keys[trades.config[i]].as_str()).or_default().add(trades.t.ret[i]);
    }
    sums.into_iter().map(|(k, s)| (k.to_string(), (s.sum / s.n as f64, s.n))).collect()
}

/// `choose`: (setting key, on a plateau): the best mean of mask's trades among the settings with MIN_TRADES or more
/// whose neighbours all reach PLATEAU of it; the sheet's own setting, not on a plateau, when none qualifies.
fn choose(trades: &SheetTrades, near: &BTreeMap<String, Vec<String>>, mask: &[bool], keys: &[String], default: &str)
    -> (String, bool) {
    let stats = by_config(trades, mask, keys);
    let (mut best, mut best_mean) = (None, f64::NEG_INFINITY);
    for (k, &(m, n)) in &stats {
        if n >= MIN_TRADES && m > 0.0 && m > best_mean
            && near.get(k).is_none_or(|nb| nb.iter().all(|x| stats.get(x).map_or(f64::NEG_INFINITY, |s| s.0) >= PLATEAU * m))
        {
            best = Some(k.clone());
            best_mean = m;
        }
    }
    match best {
        Some(k) => (k, true),
        None => (default.to_string(), false),
    }
}

fn grouped(values: impl Iterator<Item = (String, f64)>) -> BTreeMap<String, (usize, f64)> {
    let mut g: BTreeMap<String, Kahan> = BTreeMap::new();
    for (k, x) in values {
        g.entry(k).or_default().add(x);
    }
    g.into_iter().map(|(k, s)| (k, (s.n, s.sum / s.n as f64))).collect()
}

/// `judge`: the verdict of the walk-forward and of the selection; reasons empty when every criterion passes.
/// prior_trials: every trial made before this run; family: the p-values Benjamini-Hochberg weighs this sheet's among.
pub fn judge(trades: &SheetTrades, sheet: &Value, prior_trials: u64, family: &[f64], holdout_start: i64) -> R<Value> {
    let all_settings = settings(sheet)?;
    let keys: Vec<String> = all_settings.iter().map(key).collect();
    let near: BTreeMap<String, Vec<String>> =
        all_settings.iter().map(|s| (key(s), neighbours(s, sheet))).collect();
    let defaults: Setting = {
        let mut d: Setting = sheet["parameters"].as_object().unwrap().iter()
            .map(|(k, p)| (k.clone(), p["default"].as_f64().unwrap())).collect();
        d.sort_by(|a, b| a.0.cmp(&b.0));
        d
    };
    let default = key(&defaults);
    let mkts = markets(sheet)?;
    let hold = holdout_start * NS;
    let n = trades.t.len();
    let start = trades.t.entry.iter().copied().min().unwrap_or(hold);

    // walk_forward: optimizer._windows(pd.DatetimeIndex([start, HOLDOUT_START])), full test windows only
    let mut oos = SheetTrades::default();
    let mut windows = vec![];
    let holdout = naive(hold);
    let mut a = naive(start);
    while add_months(a, TRAIN_MONTHS) < holdout {
        let t0 = add_months(a, TRAIN_MONTHS);
        let t1 = add_months(t0, TEST_MONTHS);
        if t1 > holdout {
            break;
        }
        let (a_ns, t0_ns, t1_ns) = (ns_of(a), ns_of(t0), ns_of(t1));
        let train: Vec<bool> = (0..n).map(|i| trades.t.entry[i] >= a_ns && trades.t.exit[i] < t0_ns).collect();
        let (chosen, plateau) = choose(trades, &near, &train, &keys, &default);
        let c = keys.iter().position(|k| *k == chosen).unwrap();
        let mask: Vec<bool> = (0..n)
            .map(|i| trades.config[i] == c && trades.t.entry[i] >= t0_ns && trades.t.entry[i] < t1_ns)
            .collect();
        let test = trades.keep(&mask);
        windows.push(json!({
            "train_start": a.date().to_string(), "test_start": t0.date().to_string(), "test_end": t1.date().to_string(),
            "setting": chosen, "own": chosen == default, "plateau": plateau, "trades": test.t.len(),
            "mean_pct": r5(mean(&test.t.ret)),
        }));
        oos.t.extend(&test.t);
        oos.config.extend(&test.config);
        oos.symbol.extend(&test.symbol);
        a = add_months(a, TEST_MONTHS);
    }
    let mut reasons: Vec<String> = windows.iter()
        .filter(|w| (w["trades"].as_u64().unwrap() as usize) < MIN_TRADES)
        .map(|w| format!("test window {} to {}: {} trades (needs {MIN_TRADES})",
                         w["test_start"].as_str().unwrap(), w["test_end"].as_str().unwrap(), w["trades"]))
        .collect();
    if windows.is_empty() {
        reasons.push("not one full walk-forward window before the final period".into());
    }

    let by_symbol = grouped((0..oos.t.len()).map(|i| (mkts[oos.symbol[i]].clone(), oos.t.ret[i])));
    let by_market: Vec<(&String, usize, f64)> =
        mkts.iter().map(|s| by_symbol.get(s).map_or((s, 0, f64::NAN), |&(k, m)| (s, k, m))).collect();
    for &(s, k, _) in &by_market {
        if k < MIN_TRADES {
            reasons.push(format!("{s}: {k} test trades (needs {MIN_TRADES})"));
        }
    }
    let m = mean(&oos.t.ret);
    let p = p_value(&oos.t.ret);
    if !(m > 0.0 && p < P_MAX) {
        reasons.push(format!("test record {} % a trade, bootstrap p {p:.3} (needs above 0 and p under {})",
                             r5_str(m), pyfloat::repr(P_MAX)));
    }
    let good_symbols = by_market.iter().filter(|&&(_, k, mm)| k >= MIN_TRADES && mm > 0.0).count();
    if good_symbols < MIN_GOOD {
        reasons.push(format!("profitable on {good_symbols} market(s) of {} (needs {MIN_GOOD})", mkts.len()));
    }
    let by_year = grouped((0..oos.t.len()).map(|i| (format!("{:04}", naive(oos.t.entry[i]).year()), oos.t.ret[i])));
    let good_years = by_year.values().filter(|&&(k, mm)| k >= MIN_YEAR_TRADES && mm > 0.0).count();
    if good_years < MIN_GOOD {
        reasons.push(format!("profitable in {good_years} year(s) (needs {MIN_GOOD}, years of {MIN_YEAR_TRADES} trades or more)"));
    }
    let stress = mean(&oos.t.stress);
    if !(stress > 0.0) {
        reasons.push(format!("with costs x{COST_STRESS}: {} % a trade", r5_str(stress)));
    }

    let trials = (all_settings.len() * mkts.len()) as u64;
    let total_trials = prior_trials + trials;
    let dsr = if oos.t.len() >= MIN_TRADES { deflated_sharpe(&oos.t.ret, total_trials) } else { 0.0 };
    if dsr < THRESHOLD_DEFLATED_SHARPE {
        reasons.push(format!("Deflated Sharpe {dsr:.3} at {total_trials} trials (needs {})",
                             pyfloat::repr(THRESHOLD_DEFLATED_SHARPE)));
    }
    let overfit = pbo(&trades.t, &trades.config, all_settings.len());
    if let Some(l) = overfit["best_loses_out_of_sample"].as_f64().filter(|&l| l > MAX_BEST_LOSES) {
        reasons.push(format!(
            "the best of {} settings on half the weeks loses on the other half in {:.0}% of the splits (needs {:.0}% or \
             less; PBO {})",
            all_settings.len(), l * 100.0, MAX_BEST_LOSES * 100.0,
            overfit["pbo"].as_f64().map(pyfloat::repr).unwrap_or_else(|| "None".into())
        ));
    }

    let held = (0..n).map(|i| trades.t.exit[i] - trades.t.entry[i]).max().unwrap_or(0); // embargo: longest trade
    let folds = cpcv(
        &mut |train| {
            let (chosen, _) = choose(trades, &near, &train(&trades.t), &keys, &default);
            let c = keys.iter().position(|k| *k == chosen).unwrap();
            Ok(trades.t.keep(&trades.of_config(c)))
        },
        start,
        hold,
        held,
    )?;
    let (n_paths, good) = (folds["paths"].as_array().unwrap().len(), folds["profitable"].as_u64().unwrap() as usize);
    if good != n_paths {
        reasons.push(format!("CPCV: {good} of {n_paths} out-of-sample paths profitable (needs all {n_paths})"));
    }

    let (final_, plateau) = choose(trades, &near, &vec![true; n], &keys, &default);
    if !plateau {
        reasons.push("no setting on a plateau over the whole search period (the sheet's own setting kept)".into());
    }
    // p of each setting with trades (key order), then 1.0 for those without (grid order)
    let mut p_list: Vec<(String, f64)> = vec![];
    let mut rets: BTreeMap<&str, Vec<f64>> = BTreeMap::new();
    for i in 0..n {
        rets.entry(keys[trades.config[i]].as_str()).or_default().push(trades.t.ret[i]);
    }
    for (k, r) in &rets {
        p_list.push((k.to_string(), p_value(r)));
    }
    for k in &keys {
        if !rets.contains_key(k.as_str()) {
            p_list.push((k.clone(), 1.0));
        }
    }
    let all_p: Vec<f64> = family.iter().copied().chain(p_list.iter().map(|x| x.1)).collect();
    let kept = benjamini_hochberg(&all_p, BH_Q);
    let at = p_list.iter().position(|(k, _)| *k == final_).unwrap();
    if !kept[family.len() + at] {
        reasons.push(format!("p {:.4} of {final_} dropped by Benjamini-Hochberg (q {}) among {} p-values",
                             p_list[at].1, pyfloat::repr(BH_Q), family.len() + p_list.len()));
    }
    Ok(json!({
        "reasons": reasons, "final": final_, "kept_default": final_ == default, "plateau": plateau,
        "windows": windows, "cpcv": folds, "trials": trials, "total_trials": total_trials,
        "p_values": Value::Object(p_list.into_iter().map(|(k, v)| (k, json!(v))).collect::<Map<_, _>>()),
        "oos": {
            "trades": oos.t.len(), "mean_pct": r5(m), "p_value": pyfloat::round(p, 4), "stress_mean_pct": r5(stress),
            "deflated_sharpe": pyfloat::round(dsr, 4), "pbo": overfit["pbo"],
            "best_loses_out_of_sample": overfit["best_loses_out_of_sample"],
            "good_markets": good_symbols, "good_years": good_years,
            "by_market": Value::Object(by_market.iter().map(|&(s, k, mm)| (s.clone(), json!([k, r5(mm)]))).collect()),
            "by_year": Value::Object(by_year.iter().map(|(y, &(k, mm))| (y.clone(), json!([k, r5(mm)]))).collect()),
        },
    }))
}

//! A strategy lab sheet's rules as a strategy: backend/strategy_lab/adapter.py (LabStrategy, series, met) and the
//! setting ingest.register gives it (sheet defaults, overridden by the setting, each value on its parameter's grid).
//!
//! The sheet is taken as ingest accepted it (registry/<NAME>.json, last version): its refusals and questions are not
//! re-checked here. In a simulation the series are computed once on the whole M15 frame, like prepare_frame; in live
//! (the window live hands over) at every call on that window, like `_last_two` without the columns: that path has no
//! tape yet, no lab strategy trades live or paper today.

use super::research::rules::{adx, atr, ema, rolling_max, rolling_min, rsi, sma};
use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use serde_json::Value;
use std::collections::HashMap;

const CONFIDENCE: f64 = 60.0;
const M15: i64 = clock::M15;

type R<T> = Result<T, String>;

#[derive(Clone, Copy, PartialEq)]
enum Fun {
    Price,
    Ema,
    Sma,
    Rsi,
    Atr,
    Adx,
    Highest,
    Lowest,
    WindowHigh,
    WindowLow,
}

struct Series {
    fun: Fun,
    /// 0 open, 1 high, 2 low, 3 close
    of: usize,
    n: usize,
    /// seconds; M15 for the bars themselves
    tf: i64,
    shift: usize,
    /// minutes of the server day, windows only
    start: i64,
    end: i64,
}

#[derive(Clone, Copy)]
enum Operand {
    Series(usize),
    Num(f64),
}

#[derive(Clone, Copy, PartialEq)]
enum Op {
    Gt,
    Lt,
    Ge,
    Le,
    CrossAbove,
    CrossBelow,
}

/// A stop or a target: a series per side (Level), or mult x an ATR series from the close (AtrDistance).
enum Level {
    Series { long: usize, short: usize },
    Atr { atr: usize, mult: f64 },
}

pub struct Lab {
    series: Vec<Series>,
    long: Vec<(Operand, Op, Operand)>,
    short: Vec<(Operand, Op, Operand)>,
    hours: Vec<(i64, i64)>,
    max_per_day: u32,
    stop: Level,
    target: Level,
    exit_after_bars: Option<i64>,
    daily: Daily,
    exit_at: Option<i64>,
    /// The series on the simulated frame: (its first bar time, its length, one column per series).
    columns: Option<(i64, usize, Vec<Vec<f64>>)>,
}

fn minutes(hhmm: &str) -> R<i64> {
    let (h, m) = hhmm.split_once(':').ok_or_else(|| format!("{hhmm}: not HH:MM"))?;
    Ok(h.parse::<i64>().map_err(|e| e.to_string())? * 60 + m.parse::<i64>().map_err(|e| e.to_string())?)
}

/// `np.arange(min, max + step / 2, step)` as numpy fills it: start + i * ((start + step) - start).
pub fn grid(p: &Value) -> R<Vec<f64>> {
    let f = |k: &str| p[k].as_f64().ok_or_else(|| format!("parameter without {k}"));
    let (start, stop, step) = (f("min")?, f("max")? + f("step")? / 2.0, f("step")?);
    let len = ((stop - start) / step).ceil().max(0.0) as usize;
    let delta = (start + step) - start;
    Ok((0..len).map(|i| if i == 0 { start } else if i == 1 { start + step } else { start + i as f64 * delta }).collect())
}

/// `param_search.settings`: every point of the grids, parameters in name order.
pub fn settings(sheet: &Value) -> R<Vec<Vec<(String, f64)>>> {
    let params = sheet["parameters"].as_object().ok_or("sheet without parameters")?;
    let mut names: Vec<&String> = params.keys().collect();
    names.sort();
    let mut out: Vec<Vec<(String, f64)>> = vec![vec![]];
    for n in names {
        let g = grid(&params[n.as_str()])?;
        out = out.iter().flat_map(|s| g.iter().map(move |&v| [s.clone(), vec![(n.clone(), v)]].concat())).collect();
    }
    Ok(out)
}

/// `np.isclose(a, b)`: rtol 1e-5, atol 1e-8.
fn isclose(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-8 + 1e-5 * b.abs()
}

impl Lab {
    /// `ingest.register(sheet, setting)`: the sheet's defaults, then the setting, each value on its grid.
    pub fn new(sheet: &Value, setting: &[(String, f64)]) -> R<Lab> {
        let name = sheet["name"].as_str().unwrap_or("?");
        let declared = sheet["parameters"].as_object().ok_or("sheet without parameters")?;
        let mut params: HashMap<String, f64> = HashMap::new();
        for (k, p) in declared {
            params.insert(k.clone(), p["default"].as_f64().ok_or_else(|| format!("{k} without default"))?);
        }
        for (k, v) in setting {
            if !declared.contains_key(k) || !grid(&declared[k])?.iter().any(|&g| isclose(g, *v)) {
                return Err(format!("{name}: {k}={v} is not on a declared parameter's grid"));
            }
            params.insert(k.clone(), *v);
        }
        let value = |x: &Value| -> R<f64> {
            match x {
                Value::String(s) if s.starts_with('$') => {
                    params.get(&s[1..]).copied().ok_or_else(|| format!("{s}: not a parameter"))
                }
                _ => x.as_f64().ok_or_else(|| format!("{x}: not a number")),
            }
        };
        let r = &sheet["rules"];
        let mut names: Vec<String> = vec![];
        let mut series = vec![];
        for (k, s) in r["series"].as_object().ok_or("rules without series")? {
            let fun = match s["fn"].as_str() {
                Some("price") => Fun::Price,
                Some("ema") => Fun::Ema,
                Some("sma") => Fun::Sma,
                Some("rsi") => Fun::Rsi,
                Some("atr") => Fun::Atr,
                Some("adx") => Fun::Adx,
                Some("highest") => Fun::Highest,
                Some("lowest") => Fun::Lowest,
                Some("window_high") => Fun::WindowHigh,
                Some("window_low") => Fun::WindowLow,
                other => return Err(format!("{k}: fn {other:?}")),
            };
            let of = match s.get("of").and_then(Value::as_str).unwrap_or("close") {
                "open" => 0,
                "high" => 1,
                "low" => 2,
                "close" => 3,
                o => return Err(format!("{k}: of {o}")),
            };
            let tf = match s.get("tf").and_then(Value::as_str).unwrap_or("M15") {
                "M15" => M15,
                "H1" => 3600,
                "H4" => clock::H4,
                "D1" => clock::D1,
                t => return Err(format!("{k}: tf {t}")),
            };
            let n = match s.get("n") {
                None | Some(Value::Null) => 0,
                Some(x) => value(x)?.trunc() as usize,
            };
            let window = |key: &str| s.get(key).and_then(Value::as_str).map_or(Ok(0), minutes);
            series.push(Series {
                fun,
                of,
                n,
                tf,
                shift: s.get("shift").and_then(Value::as_u64).unwrap_or(0) as usize,
                start: window("start")?,
                end: window("end")?,
            });
            names.push(k.clone());
        }
        let at = |name: &Value| -> R<usize> {
            let s = name.as_str().ok_or_else(|| format!("{name}: not a series name"))?;
            names.iter().position(|n| n == s).ok_or_else(|| format!("{s}: no such series"))
        };
        let operand = |x: &Value| -> R<Operand> {
            match x {
                Value::String(s) if !s.starts_with('$') => Ok(Operand::Series(at(x)?)),
                _ => Ok(Operand::Num(value(x)?)),
            }
        };
        let conds = |key: &str| -> R<Vec<(Operand, Op, Operand)>> {
            let Some(list) = r.get(key).and_then(Value::as_array) else { return Ok(vec![]) };
            list.iter()
                .map(|c| {
                    let op = match c[1].as_str() {
                        Some(">") => Op::Gt,
                        Some("<") => Op::Lt,
                        Some(">=") => Op::Ge,
                        Some("<=") => Op::Le,
                        Some("crosses_above") => Op::CrossAbove,
                        Some("crosses_below") => Op::CrossBelow,
                        o => return Err(format!("op {o:?}")),
                    };
                    Ok((operand(&c[0])?, op, operand(&c[2])?))
                })
                .collect()
        };
        let level = |x: &Value| -> R<Level> {
            if x.get("atr").is_some() {
                Ok(Level::Atr { atr: at(&x["atr"])?, mult: value(&x["mult"])? })
            } else {
                Ok(Level::Series { long: at(&x["long"])?, short: at(&x["short"])? })
            }
        };
        let hours = match r.get("hours").and_then(Value::as_array) {
            None => vec![],
            Some(h) => h.iter().map(|p| Ok((minutes(p[0].as_str().unwrap_or(""))?, minutes(p[1].as_str().unwrap_or(""))?)))
                .collect::<R<_>>()?,
        };
        Ok(Lab {
            series,
            long: conds("long")?,
            short: conds("short")?,
            hours,
            max_per_day: r["max_per_day"].as_u64().ok_or("rules without max_per_day")? as u32,
            stop: level(&r["stop"])?,
            target: level(&r["target"])?,
            exit_after_bars: match r.get("exit_after_bars") {
                None | Some(Value::Null) => None,
                Some(x) => Some(value(x)?.trunc() as i64),
            },
            daily: Daily::default(),
            exit_at: None,
            columns: None,
        })
    }
}

/// `_bars`: the timeframe's bars (resample label and closed left, empty bins dropped) and, for each M15 bar, the
/// position of the last one closed by its close (None: none yet).
fn bars(t: &[i64], ohlc: [&[f64]; 4], step: i64) -> ([Vec<f64>; 4], Vec<Option<usize>>) {
    if step == M15 {
        return (ohlc.map(<[f64]>::to_vec), (0..t.len()).map(Some).collect());
    }
    let mut bins: Vec<i64> = vec![];
    let mut b: [Vec<f64>; 4] = Default::default();
    for i in 0..t.len() {
        let bin = t[i] - t[i].rem_euclid(step);
        if bins.last() == Some(&bin) {
            let k = bins.len() - 1;
            if ohlc[1][i] > b[1][k] {
                b[1][k] = ohlc[1][i];
            }
            if ohlc[2][i] < b[2][k] {
                b[2][k] = ohlc[2][i];
            }
            b[3][k] = ohlc[3][i];
        } else {
            bins.push(bin);
            (0..4).for_each(|c| b[c].push(ohlc[c][i]));
        }
    }
    // searchsorted(bin + step, t + M15, side="right") - 1
    let mut k = 0;
    let pos = t
        .iter()
        .map(|&x| {
            while k < bins.len() && bins[k] + step <= x + M15 {
                k += 1;
            }
            k.checked_sub(1)
        })
        .collect();
    (b, pos)
}

/// `_window`: high (low) of today's bars in [start, end), from the bar that closes at the end until the day is over.
fn window(t: &[i64], x: &[f64], s: &Series) -> Vec<f64> {
    let high = s.fun == Fun::WindowHigh;
    let mut run = if high { f64::NEG_INFINITY } else { f64::INFINITY };
    let mut day = i64::MIN;
    (0..t.len())
        .map(|i| {
            let (d, minute) = (t[i].div_euclid(clock::D1), t[i].rem_euclid(clock::D1) / 60);
            if d != day {
                day = d;
                run = if high { f64::NEG_INFINITY } else { f64::INFINITY };
            }
            if minute >= s.start && minute < s.end {
                run = if high { run.max(x[i]) } else { run.min(x[i]) };
            }
            if minute + 15 >= s.end && run.is_finite() { run } else { f64::NAN }
        })
        .collect()
}

/// `_one`: one series on the M15 bars t, ohlc.
fn one(t: &[i64], ohlc: [&[f64]; 4], s: &Series) -> Vec<f64> {
    if matches!(s.fun, Fun::WindowHigh | Fun::WindowLow) {
        return window(t, ohlc[if s.fun == Fun::WindowHigh { 1 } else { 2 }], s);
    }
    let (b, pos) = bars(t, ohlc, s.tf);
    let (h, l, c, x) = (&b[1], &b[2], &b[3], &b[s.of]);
    let mut v = match s.fun {
        Fun::Price => x.clone(),
        Fun::Ema => ema(x, s.n),
        Fun::Sma => sma(x, s.n),
        Fun::Rsi => rsi(x, s.n),
        Fun::Atr => atr(h, l, c, s.n),
        Fun::Adx => adx(h, l, c, s.n).0,
        Fun::Highest => rolling_max(x, s.n),
        Fun::Lowest => rolling_min(x, s.n),
        Fun::WindowHigh | Fun::WindowLow => unreachable!(),
    };
    if s.shift > 0 {
        let k = s.shift.min(v.len());
        v = std::iter::repeat(f64::NAN).take(k).chain(v[..v.len() - k].iter().copied()).collect();
    }
    pos.iter().map(|p| p.map_or(f64::NAN, |k| v[k])).collect()
}

fn read(x: Operand, now: &[f64], prev: &[f64]) -> (f64, f64) {
    match x {
        Operand::Series(k) => (now[k], prev[k]),
        Operand::Num(v) => (v, v),
    }
}

/// `met`: every condition true at the last bar (crosses: against the bar before). No condition: false.
fn met(conds: &[(Operand, Op, Operand)], now: &[f64], prev: &[f64]) -> bool {
    !conds.is_empty()
        && conds.iter().all(|&(a, op, b)| {
            let ((x, x0), (y, y0)) = (read(a, now, prev), read(b, now, prev));
            if !(x.is_finite() && y.is_finite()) {
                return false;
            }
            match op {
                Op::CrossAbove | Op::CrossBelow if !(x0.is_finite() && y0.is_finite()) => false,
                Op::CrossAbove => x > y && x0 <= y0,
                Op::CrossBelow => x < y && x0 >= y0,
                Op::Gt => x > y,
                Op::Lt => x < y,
                Op::Ge => x >= y,
                Op::Le => x <= y,
            }
        })
}

impl Lab {
    /// `_level`: toward -1 for the stop, +1 for the target.
    fn level(spec: &Level, d: i64, toward: i64, close: f64, now: &[f64]) -> f64 {
        match *spec {
            Level::Series { long, short } => now[if d > 0 { long } else { short }],
            Level::Atr { atr, mult } => close + (toward * d) as f64 * mult * now[atr],
        }
    }

    fn columns(&self, t: &[i64], ohlc: [&[f64]; 4]) -> Vec<Vec<f64>> {
        self.series.iter().map(|s| one(t, ohlc, s)).collect()
    }
}

impl Strategy for Lab {
    fn frames(&self) -> &'static [Tf] {
        &[]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn signal_exits(&self) -> (Option<f64>, Option<i64>) {
        (None, self.exit_at)
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (b, j) = (&v.m15.bars, v.j);
        if j < 1 {
            return Signal::hold(0.0);
        }
        let t = b.t[j];
        let minute = t.rem_euclid(clock::D1) / 60;
        if !self.hours.is_empty() && !self.hours.iter().any(|&(a, e)| a <= minute && minute < e) {
            return Signal::hold(0.0);
        }
        let ohlc = |n: usize| [&b.open[..n], &b.high[..n], &b.low[..n], &b.close[..n]];
        let live_cols;
        let cols: &Vec<Vec<f64>> = if v.live.is_some() {
            live_cols = self.columns(&b.t[..=j], ohlc(j + 1));
            &live_cols
        } else {
            if self.columns.as_ref().is_none_or(|(t0, n, _)| *t0 != b.t[0] || *n != b.len()) {
                self.columns = Some((b.t[0], b.len(), self.columns(&b.t, ohlc(b.len()))));
            }
            &self.columns.as_ref().unwrap().2
        };
        let now: Vec<f64> = cols.iter().map(|c| c[j]).collect();
        let prev: Vec<f64> = cols.iter().map(|c| c[j - 1]).collect();
        let (long_ok, short_ok) = (met(&self.long, &now, &prev), met(&self.short, &now, &prev));
        if long_ok == short_ok {
            return Signal::hold(0.0);
        }
        let d: i64 = if long_ok { 1 } else { -1 };
        let close = b.close[j];
        let stop = Lab::level(&self.stop, d, -1, close, &now);
        let target = Lab::level(&self.target, d, 1, close, &now);
        let geometry = if d > 0 { stop < close && close < target } else { target < close && close < stop };
        if !(stop.is_finite() && target.is_finite()) || !geometry {
            return Signal::hold(0.0);
        }
        // base_strategy._with_daily_cap: MAX_SIGNALS_PER_DAY on the bar's own date, after analyze
        let day = clock::naive(t).date();
        if self.daily.count(day) >= self.max_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        self.exit_at = self.exit_after_bars.map(|n| t + M15 * (1 + n));
        Signal {
            side: Some(if d > 0 { Side::Buy } else { Side::Sell }),
            confidence: CONFIDENCE,
            entry: Some(close),
            stop_loss: Some(stop),
            take_profit: Some(target),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grids_as_numpy_fills_them() {
        let p = serde_json::json!({"min": 0.5, "max": 2.0, "step": 0.5});
        assert_eq!(grid(&p).unwrap(), vec![0.5, 1.0, 1.5, 2.0]);
        let p = serde_json::json!({"min": 50.0, "max": 200.0, "step": 50.0});
        assert_eq!(grid(&p).unwrap(), vec![50.0, 100.0, 150.0, 200.0]);
    }

    #[test]
    fn window_and_daily_bars() {
        // two days of M15 bars from 00:00; window 01:00-02:00 high
        let t: Vec<i64> = (0..192).map(|i| i * M15).collect();
        let x: Vec<f64> = (0..192).map(|i| i as f64).collect();
        let s = Series { fun: Fun::WindowHigh, of: 1, n: 0, tf: M15, shift: 0, start: 60, end: 120 };
        let w = window(&t, &x, &s);
        assert!(w[6].is_nan()); // 01:30 bar closes at 01:45, before the end
        assert_eq!(w[7], 7.0); // 01:45 bar closes at 02:00
        assert_eq!(w[95], 7.0);
        assert!(w[96].is_nan()); // next day
        let (b, pos) = bars(&t, [&x, &x, &x, &x], clock::D1);
        assert_eq!(b[1], vec![95.0, 191.0]);
        assert_eq!((pos[94], pos[95], pos[191]), (None, Some(0), Some(1)));
    }
}

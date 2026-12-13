//! The 15 prop-firm study rules at the setting the bot runs them (research_rules_strategy.py DEFAULTS), and their
//! indicators: backend/strategies/research/rules.py, operation for operation.

use super::market::{index_at, resample, to_m15, Htf, Market, Sig, DAY};
use crate::indicators::{com_from_alpha, com_from_span, ewm_mean, rolling_mean, rolling_std};
use crate::pyfloat;
use std::collections::{HashMap, HashSet};

// ── indicators ────────────────────────────────────────────────────────────

pub fn ema(x: &[f64], n: usize) -> Vec<f64> {
    ewm_mean(x, com_from_span(n as f64))
}

pub fn sma(x: &[f64], n: usize) -> Vec<f64> {
    rolling_mean(x, n)
}

pub fn rma(x: &[f64], n: usize) -> Vec<f64> {
    ewm_mean(x, com_from_alpha(1.0 / n as f64))
}

/// `np.maximum`: NaN wins.
pub fn np_max(a: f64, b: f64) -> f64 {
    if a >= b || a.is_nan() { a } else { b }
}

/// `np.minimum`: NaN wins.
pub fn np_min(a: f64, b: f64) -> f64 {
    if a <= b || a.is_nan() { a } else { b }
}

pub fn atr(h: &[f64], l: &[f64], c: &[f64], n: usize) -> Vec<f64> {
    let tr: Vec<f64> = (0..c.len())
        .map(|i| {
            let pc = c[if i == 0 { 0 } else { i - 1 }];
            np_max(h[i] - l[i], np_max((h[i] - pc).abs(), (l[i] - pc).abs()))
        })
        .collect();
    rma(&tr, n)
}

pub fn rsi(c: &[f64], n: usize) -> Vec<f64> {
    let d: Vec<f64> = (0..c.len()).map(|i| c[i] - c[if i == 0 { 0 } else { i - 1 }]).collect();
    let up = rma(&d.iter().map(|&x| np_max(x, 0.0)).collect::<Vec<_>>(), n);
    let dn = rma(&d.iter().map(|&x| np_max(-x, 0.0)).collect::<Vec<_>>(), n);
    up.iter().zip(&dn).map(|(&u, &v)| 100.0 - 100.0 / (1.0 + u / if v == 0.0 { 1e-12 } else { v })).collect()
}

/// (ADX, +DI, -DI)
pub fn adx(h: &[f64], l: &[f64], c: &[f64], n: usize) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let len = c.len();
    let (mut plus, mut minus) = (vec![0.0; len], vec![0.0; len]);
    for i in 0..len {
        let p = if i == 0 { 0 } else { i - 1 };
        let (upm, dnm) = (h[i] - h[p], l[p] - l[i]);
        if upm > dnm && upm > 0.0 {
            plus[i] = upm;
        }
        if dnm > upm && dnm > 0.0 {
            minus[i] = dnm;
        }
    }
    let a = atr(h, l, c, n);
    let (rp, rm) = (rma(&plus, n), rma(&minus, n));
    let pdi: Vec<f64> = (0..len).map(|i| 100.0 * rp[i] / a[i]).collect();
    let mdi: Vec<f64> = (0..len).map(|i| 100.0 * rm[i] / a[i]).collect();
    let dx: Vec<f64> = (0..len)
        .map(|i| {
            let s = pdi[i] + mdi[i];
            100.0 * (pdi[i] - mdi[i]).abs() / if s == 0.0 { 1e-12 } else { s }
        })
        .collect();
    (rma(&dx, n), pdi, mdi)
}

/// `_supertrend`: (trend, line)
pub fn supertrend(h: &[f64], l: &[f64], c: &[f64], a: &[f64], mult: f64) -> (Vec<i64>, Vec<f64>) {
    let n = c.len();
    let (mut trend, mut line) = (vec![1i64; n], vec![0.0; n]);
    if n == 0 {
        return (trend, line);
    }
    let mut up = (h[0] + l[0]) / 2.0 - mult * a[0];
    let mut dn = (h[0] + l[0]) / 2.0 + mult * a[0];
    line[0] = up;
    for i in 1..n {
        let mid = (h[i] + l[i]) / 2.0;
        let (nu, nd) = (mid - mult * a[i], mid + mult * a[i]);
        up = if c[i - 1] > up { pyfloat::max(nu, up) } else { nu };
        dn = if c[i - 1] < dn { pyfloat::min(nd, dn) } else { nd };
        trend[i] = if trend[i - 1] == 1 {
            if c[i] < up { -1 } else { 1 }
        } else if c[i] > dn {
            1
        } else {
            -1
        };
        line[i] = if trend[i] == 1 { up } else { dn };
    }
    (trend, line)
}

/// `Series(x).rolling(w).max()` / `.min()` (min_periods = w, NaN skipped).
fn rolling_extreme(x: &[f64], w: usize, max: bool) -> Vec<f64> {
    (0..x.len())
        .map(|i| {
            if i + 1 < w {
                return f64::NAN;
            }
            let vals: Vec<f64> = x[i + 1 - w..=i].iter().copied().filter(|v| !v.is_nan()).collect();
            if vals.len() < w {
                return f64::NAN;
            }
            vals[1..].iter().fold(vals[0], |acc, &v| if (max && v > acc) || (!max && v < acc) { v } else { acc })
        })
        .collect()
}

pub fn rolling_max(x: &[f64], w: usize) -> Vec<f64> {
    rolling_extreme(x, w, true)
}

pub fn rolling_min(x: &[f64], w: usize) -> Vec<f64> {
    rolling_extreme(x, w, false)
}

fn shift1(x: &[f64]) -> Vec<f64> {
    std::iter::once(f64::NAN).chain(x.iter().copied().take(x.len().saturating_sub(1))).collect()
}

pub fn prev_max(x: &[f64], n: usize) -> Vec<f64> {
    rolling_max(&shift1(x), n)
}

pub fn prev_min(x: &[f64], n: usize) -> Vec<f64> {
    rolling_min(&shift1(x), n)
}

/// `np.roll(x, 1)[k]`
fn roll1<T: Copy>(x: &[T], k: usize) -> T {
    x[if k == 0 { x.len() - 1 } else { k - 1 }]
}

// ── calendar helpers ──────────────────────────────────────────────────────

/// `daily`: server-day bars, and for each bar the row of the previous day (-1 for none).
pub fn daily(m: &Market) -> (Htf, Vec<i64>) {
    let b = resample(m, DAY);
    let mut row = 0usize;
    let prev = (0..m.n)
        .map(|i| {
            let midnight = m.t[i] - m.t[i].rem_euclid(DAY);
            while row < b.len() && b.t[row] < midnight {
                row += 1;
            }
            row as i64 - 1
        })
        .collect();
    (b, prev)
}

/// `_rr_tp`
pub fn rr_tp(entry_est: f64, sl: f64, d: i64, rr: Option<f64>) -> f64 {
    rr.map_or(f64::NAN, |rr| entry_est + d as f64 * rr * (entry_est - sl).abs())
}

/// `_first_touch`: first bar in [start, stop) whose range reaches `level` (up for d > 0), and its fill.
pub fn first_touch(m: &Market, start: usize, stop: usize, level: f64, d: i64) -> (i64, f64) {
    for j in start..stop.max(start) {
        if (d > 0 && m.h[j] >= level) || (d <= 0 && m.l[j] <= level) {
            let fill = if d > 0 { pyfloat::max(m.o[j], level) } else { pyfloat::min(m.o[j], level) };
            return (j as i64, fill);
        }
    }
    (-1, f64::NAN)
}

fn first_of_day(m: &Market) -> Vec<usize> {
    (0..m.n).filter(|&i| i == 0 || m.day_id[i] != m.day_id[i - 1]).collect()
}

// ── strategies ────────────────────────────────────────────────────────────

/// windows (10,), rr 2.0, wait 4, hold 16
pub fn silver_bullet(m: &Market) -> Sig {
    const WINDOWS: [i64; 1] = [10];
    const RR: f64 = 2.0;
    const WAIT: usize = 4;
    const HOLD: usize = 16;
    let n = m.n;
    let mut sig = Sig::blank(n);
    sig.max_per_day = WINDOWS.len() as i64;
    let win: Vec<bool> = m.ny_min.iter().map(|&t| WINDOWS.iter().any(|&w| t >= w * 60 && t < w * 60 + 60)).collect();
    let (h, l) = (&m.h, &m.l);
    for i in 2..n {
        if !win[i] {
            continue;
        }
        let mut end = (i + 1 + WAIT).min(n);
        if let Some(k) = win[i + 1..end].iter().position(|&w| !w) {
            end = end.min(i + 1 + k);
        }
        let (d, level, sl) = if l[i] > h[i - 2] {
            (1, l[i], l[i - 2])
        } else if h[i] < l[i - 2] {
            (-1, h[i], h[i - 2])
        } else {
            continue;
        };
        let (j, fill) = first_touch(m, i + 1, end, level, -d); // a buy limit fills on the way down
        if j < 0 || sig.entry[j as usize] != 0 {
            continue;
        }
        let j = j as usize;
        sig.place(j, d, sl, rr_tp(fill, sl, d, Some(RR)), (j + HOLD).min(n) as i64, fill);
    }
    sig
}

/// Previous-day levels of each bar, NaN on the first day.
fn previous_day(b: &Htf, prev: &[i64]) -> (Vec<f64>, Vec<f64>) {
    let at = |v: &[f64], k: i64| if k >= 0 { v[k as usize] } else { f64::NAN };
    (prev.iter().map(|&k| at(&b.h, k)).collect(), prev.iter().map(|&k| at(&b.l, k)).collect())
}

/// session (3, 6), rr 2.0, min_pen 0.0
pub fn turtle_soup(m: &Market) -> Sig {
    const RR: f64 = 2.0;
    const MIN_PEN: f64 = 0.0;
    let n = m.n;
    let mut sig = Sig::blank(n);
    let (b, prev) = daily(m);
    let (pdh, pdl) = previous_day(&b, &prev);
    let ses: Vec<bool> = m.ny_min.iter().map(|&t| (180..360).contains(&t)).collect();
    let day = &m.day_id;
    // groupby(key).cummax(): the session's running extremes per server day
    let (mut hi_by, mut lo_by): (HashMap<i64, f64>, HashMap<i64, f64>) = (HashMap::new(), HashMap::new());
    let (mut run_hi, mut run_lo) = (vec![0.0; n], vec![0.0; n]);
    for i in 0..n {
        let key = if ses[i] { day[i] } else { -1 };
        let (hv, lv) = if ses[i] { (m.h[i], m.l[i]) } else { (f64::NEG_INFINITY, f64::INFINITY) };
        let rh = hi_by.entry(key).or_insert(hv);
        if hv > *rh {
            *rh = hv;
        }
        let rl = lo_by.entry(key).or_insert(lv);
        if lv < *rl {
            *rl = lv;
        }
        run_hi[i] = *rh;
        run_lo[i] = *rl;
    }
    let end_of_day = index_at(m, 22 * 60 + 45, false);
    let mut used = HashSet::new();
    for i in 0..n {
        let pen = MIN_PEN * (pdh[i] - pdl[i]);
        let short = ses[i] && run_hi[i] > pdh[i] + pen && m.c[i] < pdh[i];
        let long = ses[i] && run_lo[i] < pdl[i] - pen && m.c[i] > pdl[i];
        if !(short || long) || used.contains(&day[i]) || i + 1 >= n || day[i + 1] != day[i] {
            continue;
        }
        used.insert(day[i]);
        let d = if short { -1 } else { 1 };
        let sl = if d < 0 { run_hi[i] } else { run_lo[i] };
        sig.place(i + 1, d, sl, rr_tp(m.c[i], sl, d, Some(RR)), end_of_day[i] as i64, f64::NAN);
    }
    sig
}

/// Highs and lows of each day's rows where `inside`, per bar of that day (NaN for a day without one).
fn range_of_day(m: &Market, day: &[i64], inside: impl Fn(usize) -> bool) -> (Vec<f64>, Vec<f64>) {
    let (mut hi, mut lo): (HashMap<i64, f64>, HashMap<i64, f64>) = (HashMap::new(), HashMap::new());
    for i in (0..m.n).filter(|&i| inside(i)) {
        let h = hi.entry(day[i]).or_insert(m.h[i]);
        if m.h[i] > *h {
            *h = m.h[i];
        }
        let l = lo.entry(day[i]).or_insert(m.l[i]);
        if m.l[i] < *l {
            *l = m.l[i];
        }
    }
    let get = |map: &HashMap<i64, f64>, d: &i64| map.get(d).copied().unwrap_or(f64::NAN);
    (day.iter().map(|d| get(&hi, d)).collect(), day.iter().map(|d| get(&lo, d)).collect())
}

/// range (3, 8), buffer 0.0, rr 2.0, sl "far"
pub fn asian_breakout(m: &Market) -> Sig {
    const RS: i64 = 3 * 60;
    const RE: i64 = 8 * 60;
    const CUT: i64 = 15 * 60;
    const BUFFER: f64 = 0.0;
    const RR: f64 = 2.0;
    let n = m.n;
    let mut sig = Sig::blank(n);
    let day = &m.day_id;
    let (hi, lo) = range_of_day(m, day, |i| (RS..RE).contains(&m.tod(i)));
    let end_of_day = index_at(m, 22 * 60 + 45, false);
    let mut used = HashSet::new();
    for i in 0..n {
        let (width, t) = (hi[i] - lo[i], m.tod(i));
        let win = (RE..CUT).contains(&t);
        let buf = BUFFER * width;
        let (up, dn) = (win && m.c[i] > hi[i] + buf, win && m.c[i] < lo[i] - buf);
        if !(up || dn) || used.contains(&day[i]) || i + 1 >= n || day[i + 1] != day[i] || !(width > 0.0) {
            continue;
        }
        used.insert(day[i]);
        let d = if up { 1 } else { -1 };
        let sl = if d > 0 { lo[i] } else { hi[i] };
        sig.place(i + 1, d, sl, rr_tp(m.c[i], sl, d, Some(RR)), end_of_day[i] as i64, f64::NAN);
    }
    sig
}

/// or_min 30, sl "far", rr 2.0
pub fn ny_orb(m: &Market) -> Sig {
    const O0: i64 = 9 * 60 + 30;
    const O1: i64 = O0 + 30;
    const RR: f64 = 2.0;
    let n = m.n;
    let mut sig = Sig::blank(n);
    let nyday = &m.ny_day;
    let (hi, lo) = range_of_day(m, nyday, |i| (O0..O1).contains(&m.ny_min[i]));
    let out = index_at(m, 15 * 60 + 45, true);
    let mut used = HashSet::new();
    for i in 0..n {
        let win = (O1..12 * 60).contains(&m.ny_min[i]);
        let (up, dn) = (win && m.c[i] > hi[i], win && m.c[i] < lo[i]);
        if !(up || dn) || used.contains(&nyday[i]) || i + 1 >= n || nyday[i + 1] != nyday[i] {
            continue;
        }
        used.insert(nyday[i]);
        let d = if up { 1 } else { -1 };
        let sl = if d > 0 { lo[i] } else { hi[i] };
        sig.place(i + 1, d, sl, rr_tp(m.c[i], sl, d, Some(RR)), out[i] as i64, f64::NAN);
    }
    sig
}

/// `_daily_stop_breakout` with rr None: stop orders at two levels of the day, the first one filled wins.
fn daily_stop_breakout(m: &Market, start_hour: i64, levels: impl Fn(&Htf, usize, f64) -> Option<(f64, f64, f64, f64)>) -> Sig {
    let mut sig = Sig::blank(m.n);
    let (b, prev) = daily(m);
    let start_idx = index_at(m, start_hour * 60, false);
    let end_of_day = index_at(m, 22 * 60 + 45, false);
    for i0 in first_of_day(m) {
        let k = prev[i0];
        if k < 1 {
            continue;
        }
        let Some((up, dn, sl_up, sl_dn)) = levels(&b, k as usize, m.o[i0]) else { continue };
        let (s, e) = (start_idx[i0], end_of_day[i0]);
        if s >= e {
            continue;
        }
        let (ju, fu) = first_touch(m, s, e, up, 1);
        let (jd, fd) = first_touch(m, s, e, dn, -1);
        if ju < 0 && jd < 0 {
            continue;
        }
        let (j, d, fill, sl) = if jd < 0 || (0 <= ju && ju < jd) {
            (ju, 1, fu, sl_up)
        } else if ju < 0 || jd < ju {
            (jd, -1, fd, sl_dn)
        } else {
            continue; // both in the same bar: order unknown
        };
        sig.place(j as usize, d, sl, f64::NAN, e as i64, fill);
    }
    sig
}

/// setup "nr7", sl "far", rr None, start 1
pub fn nr7(m: &Market) -> Sig {
    daily_stop_breakout(m, 1, |b, k, _| {
        let rng = |i: usize| b.h[i] - b.l[i];
        let lowest = (k.saturating_sub(6)..=k).map(rng).fold(f64::INFINITY, |a, v| if v < a { v } else { a });
        (k >= 6 && rng(k) <= lowest).then(|| (b.h[k], b.l[k], b.l[k], b.h[k]))
    })
}

/// k 0.5, sl "open", rr None, start 1
pub fn williams_vb(m: &Market) -> Sig {
    daily_stop_breakout(m, 1, |b, k, day_open| {
        let rng = b.h[k] - b.l[k];
        Some((day_open + 0.5 * rng, day_open - 0.5 * rng, day_open, day_open))
    })
}

/// `_htf_entries`
#[allow(clippy::too_many_arguments)]
fn htf_entries(m: &Market, sig: &mut Sig, nxt: &[usize], ks: &[usize], d: &[i64], sl: &[f64], tp: &[f64], hold: Option<usize>, max_per_day: i64) {
    sig.max_per_day = max_per_day;
    for (x, &k) in ks.iter().enumerate() {
        let i = nxt[k];
        if i >= m.n || sig.entry[i] != 0 || !sl[x].is_finite() {
            continue;
        }
        let exit_at = hold.map_or(m.n, |h| (i + h).min(m.n));
        sig.place(i, d[x], sl[x], tp[x], exit_at as i64, f64::NAN);
    }
}

/// Entries of a higher timeframe: bars k with a direction, stop `c - d * sl_atr * a`, no target.
fn atr_entries(c: &[f64], a: &[f64], dirs: &[(usize, i64)], sl_atr: f64) -> (Vec<usize>, Vec<i64>, Vec<f64>, Vec<f64>) {
    let ks: Vec<usize> = dirs.iter().map(|x| x.0).collect();
    let d: Vec<i64> = dirs.iter().map(|x| x.1).collect();
    let sl = dirs.iter().map(|&(k, d)| c[k] - d as f64 * sl_atr * a[k]).collect();
    (ks, d, sl, vec![f64::NAN; dirs.len()])
}

/// fast 20, slow 50, adx 22, sl_atr 2.0, rr None, on H1
pub fn ema_cross_adx(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let (f, s) = (ema(c, 20), ema(c, 50));
    let a = atr(h, l, c, 14);
    let ax = adx(h, l, c, 14).0;
    let len = c.len();
    let cross_up: Vec<bool> = (0..len).map(|k| k >= 50 && f[k] > s[k] && roll1(&f, k) <= roll1(&s, k)).collect();
    let cross_dn: Vec<bool> = (0..len).map(|k| k >= 50 && f[k] < s[k] && roll1(&f, k) >= roll1(&s, k)).collect();
    let dirs: Vec<(usize, i64)> =
        (0..len).filter(|&k| (cross_up[k] || cross_dn[k]) && ax[k] >= 22.0).map(|k| (k, if cross_up[k] { 1 } else { -1 })).collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 2.0);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, None, 2);
    sig.exit_long = to_m15(m.n, &b.nxt, &cross_dn);
    sig.exit_short = to_m15(m.n, &b.nxt, &cross_up);
    sig
}

/// adx 30, rr 2.0, on H1
pub fn holy_grail(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = Sig::blank(n);
    sig.max_per_day = 2;
    let b = resample(m, 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let e20 = ema(c, 20);
    let (ax, pdi, mdi) = adx(h, l, c, 14);
    let nxt = &b.nxt;
    for k in 0..c.len() {
        let up_trend = ax[k] > 30.0 && pdi[k] > mdi[k] && l[k] <= e20[k] && c[k] > e20[k] * 0.0 + l[k];
        let dn_trend = ax[k] > 30.0 && mdi[k] > pdi[k] && h[k] >= e20[k];
        if !(up_trend || dn_trend) || k + 1 >= nxt.len() || k < 30 {
            continue;
        }
        let (s, e) = (nxt[k], nxt[k + 1].min(n));
        if s >= n {
            continue;
        }
        let d = if up_trend { 1 } else { -1 };
        let (level, sl) = if d > 0 { (h[k], l[k]) } else { (l[k], h[k]) };
        let (j, fill) = first_touch(m, s, e, level, d);
        if j < 0 || sig.entry[j as usize] != 0 {
            continue;
        }
        let tp = rr_tp(fill, sl, d, Some(2.0));
        if !tp.is_finite() || (tp - fill) * d as f64 <= 0.0 {
            continue;
        }
        sig.place(j as usize, d, sl, tp, n as i64, fill);
    }
    sig
}

/// n 20, sl_atr 2.0, on H4
pub fn donchian(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, 4 * 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let (hi, lo) = (prev_max(h, 20), prev_min(l, 20));
    let a = atr(h, l, c, 20);
    let dirs: Vec<(usize, i64)> = (0..c.len())
        .filter_map(|k| if c[k] > hi[k] { Some((k, 1)) } else if c[k] < lo[k] { Some((k, -1)) } else { None })
        .collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 2.0);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, None, 2);
    let (lo10, hi10) = (prev_min(l, 10), prev_max(h, 10));
    sig.exit_long = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] < lo10[k]).collect::<Vec<_>>());
    sig.exit_short = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] > hi10[k]).collect::<Vec<_>>());
    sig
}

/// atr 10, mult 3.0, on H1
pub fn supertrend_rule(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let (tr, line) = supertrend(h, l, c, &atr(h, l, c, 10), 3.0);
    let flip: Vec<bool> = (0..tr.len()).map(|k| k > 0 && tr[k] != tr[k - 1]).collect();
    let ks: Vec<usize> = (0..tr.len()).filter(|&k| flip[k]).collect();
    let d: Vec<i64> = ks.iter().map(|&k| tr[k]).collect();
    let sl: Vec<f64> = ks.iter().map(|&k| line[k]).collect();
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &vec![f64::NAN; ks.len()], None, 2);
    sig.exit_long = to_m15(m.n, &b.nxt, &(0..tr.len()).map(|k| flip[k] && tr[k] == -1).collect::<Vec<_>>());
    sig.exit_short = to_m15(m.n, &b.nxt, &(0..tr.len()).map(|k| flip[k] && tr[k] == 1).collect::<Vec<_>>());
    sig
}

/// tf 1D, thr 10, sl_atr 3.0, sides "both"
pub fn rsi2(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, DAY);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let r = rsi(c, 2);
    let (s200, s5) = (sma(c, 200), sma(c, 5));
    let a = atr(h, l, c, 14);
    let dirs: Vec<(usize, i64)> = (0..c.len())
        .filter_map(|k| {
            if r[k] < 10.0 && c[k] > s200[k] {
                Some((k, 1))
            } else if r[k] > 90.0 && c[k] < s200[k] {
                Some((k, -1))
            } else {
                None
            }
        })
        .collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 3.0);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, Some(10 * 96), 2);
    sig.exit_long = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] > s5[k]).collect::<Vec<_>>());
    sig.exit_short = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] < s5[k]).collect::<Vec<_>>());
    sig
}

/// tf 1h, n 20, k 2.0, sl_atr 2.5, session "all"
pub fn bollinger_mr(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let (mid, sd) = (sma(c, 20), rolling_std(c, 20));
    let lower: Vec<f64> = (0..c.len()).map(|k| mid[k] - 2.0 * sd[k]).collect();
    let upper: Vec<f64> = (0..c.len()).map(|k| mid[k] + 2.0 * sd[k]).collect();
    let a = atr(h, l, c, 14);
    let dirs: Vec<(usize, i64)> = (0..c.len())
        .filter_map(|k| {
            let pc = roll1(c, k);
            let lo = pc < roll1(&lower, k) && c[k] > lower[k];
            let sh = pc > roll1(&upper, k) && c[k] < upper[k];
            ((lo || sh) && k > 20).then_some((k, if lo { 1 } else { -1 }))
        })
        .collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 2.5);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, Some(96), 3);
    sig.exit_long = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] >= mid[k]).collect::<Vec<_>>());
    sig.exit_short = to_m15(m.n, &b.nxt, &(0..c.len()).map(|k| c[k] <= mid[k]).collect::<Vec<_>>());
    sig
}

/// thr 0.2, exit "next", sl_atr 2.0, sides "long"
pub fn ibs(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, DAY);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let a = atr(h, l, c, 14);
    let dirs: Vec<(usize, i64)> = (0..c.len())
        .filter(|&k| {
            let range = if h[k] - l[k] == 0.0 { f64::NAN } else { h[k] - l[k] };
            (c[k] - l[k]) / range < 0.2
        })
        .map(|k| (k, 1))
        .collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 2.0);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, Some(96), 1);
    sig
}

/// n 20, k 2.0, sl_atr 2.0, window (1, 7)
pub fn night_mr(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = Sig::blank(n);
    sig.max_per_day = 3;
    let c = &m.c;
    let (mid, sd) = (sma(c, 20), rolling_std(c, 20));
    let a = atr(&m.h, &m.l, c, 14);
    let out = index_at(m, 7 * 60, false);
    for i in 0..n {
        let win = (1..7).contains(&m.hour[i]);
        let lo = win && c[i] < mid[i] - 2.0 * sd[i];
        let sh = win && c[i] > mid[i] + 2.0 * sd[i];
        if !(lo || sh) || i + 1 >= n || sig.entry[i + 1] != 0 || out[i] <= i + 1 {
            continue;
        }
        let d = if lo { 1 } else { -1 };
        sig.place(i + 1, d, c[i] - d as f64 * 2.0 * a[i], f64::NAN, out[i] as i64, f64::NAN);
    }
    for i in 1..n {
        sig.exit_long[i] = c[i - 1] >= mid[i - 1];
        sig.exit_short[i] = c[i - 1] <= mid[i - 1];
    }
    sig
}

/// kc 1.5, sl_atr 2.5, rr None, on H1
pub fn ttm_squeeze(m: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let b = resample(m, 3600);
    let (h, l, c) = (&b.h, &b.l, &b.c);
    let len = c.len();
    let (mid, sd) = (sma(c, 20), rolling_std(c, 20));
    let (a20, e20) = (atr(h, l, c, 20), ema(c, 20));
    let on: Vec<bool> = (0..len)
        .map(|k| mid[k] + 2.0 * sd[k] < e20[k] + 1.5 * a20[k] && mid[k] - 2.0 * sd[k] > e20[k] - 1.5 * a20[k])
        .collect();
    let (hi, lo) = (prev_max(h, 20), prev_min(l, 20));
    let mom: Vec<f64> = (0..len).map(|k| c[k] - (hi[k] + lo[k] + 2.0 * mid[k]) / 4.0).collect();
    let a = atr(h, l, c, 14);
    let dirs: Vec<(usize, i64)> = (0..len)
        .filter(|&k| k > 0 && on[k - 1] && !on[k] && mom[k].is_finite() && mom[k] != 0.0)
        .map(|k| (k, if mom[k] > 0.0 { 1 } else { -1 }))
        .collect();
    let (ks, d, sl, tp) = atr_entries(c, &a, &dirs, 2.5);
    htf_entries(m, &mut sig, &b.nxt, &ks, &d, &sl, &tp, None, 2);
    sig.exit_long = to_m15(m.n, &b.nxt, &mom.iter().map(|&x| x < 0.0).collect::<Vec<_>>());
    sig.exit_short = to_m15(m.n, &b.nxt, &mom.iter().map(|&x| x > 0.0).collect::<Vec<_>>());
    sig
}

//! The 3 US100 leads and the published M1 scalping rules: backend/strategies/research/extra.py, operation for
//! operation (the news block it builds is not read by the bot's adapter, so it is left out).

use super::market::{index_at, resample, weekday, Market, Sig, DAY};
use super::rules::{atr, ema, np_max, np_min, rolling_max, rolling_min, rsi, sma};
use crate::indicators::{rolling_mean, rolling_mean_min};

const OPEN: i64 = 600;
const SHUT: i64 = 1320;
const FLAT: i64 = 1380;

fn rth(m: &Market, i: usize) -> bool {
    (570..960).contains(&m.ny_min[i])
}

/// `rth_daily`'s sessions: one row per New York date with cash-session bars.
pub struct Sessions {
    pub day: Vec<i64>,
    pub o: Vec<f64>,
    pub h: Vec<f64>,
    pub l: Vec<f64>,
    pub c: Vec<f64>,
    pub first_min: Vec<i64>,
}

fn sessions(m: &Market) -> Sessions {
    let mut b = Sessions { day: vec![], o: vec![], h: vec![], l: vec![], c: vec![], first_min: vec![] };
    // New York dates only move forward: a date's bars are together, in the order groupby sorts them
    for i in (0..m.n).filter(|&i| rth(m, i)) {
        if b.day.last() == Some(&m.ny_day[i]) {
            let k = b.day.len() - 1;
            if m.h[i] > b.h[k] {
                b.h[k] = m.h[i];
            }
            if m.l[i] < b.l[k] {
                b.l[k] = m.l[i];
            }
            b.c[k] = m.c[i];
            b.first_min[k] = b.first_min[k].min(m.ny_min[i]);
        } else {
            b.day.push(m.ny_day[i]);
            b.o.push(m.o[i]);
            b.h.push(m.h[i]);
            b.l.push(m.l[i]);
            b.c.push(m.c[i]);
            b.first_min.push(m.ny_min[i]);
        }
    }
    b
}

/// For each bar of m, the last session closed (16:00 New York) before it, or -1.
fn last_closed(b: &Sessions, m: &Market) -> Vec<i64> {
    let ends: Vec<i64> = b.day.iter().map(|&d| (d + 10_957) * DAY + 16 * 3600).collect();
    (0..m.n).map(|i| ends.partition_point(|&e| e <= m.ny_t(i)) as i64 - 1).collect()
}

/// `rth_daily(m)` / `rth_daily_from(m, src)`
pub fn rth_daily(m: &Market, src: &Market) -> (Sessions, Vec<i64>) {
    let b = sessions(src);
    let last = last_closed(&b, m);
    (b, last)
}

/// `session_exit`: the first bar at or after `minute` New York on the bar's own date; without one, that date's
/// last cash-session bar (-1 when it has none).
pub fn session_exit(m: &Market, minute: i64) -> Vec<i64> {
    if m.n == 0 {
        return vec![];
    }
    let at = index_at(m, minute, true);
    let mut last_rth = vec![-1i64; m.n];
    let mut start = 0;
    for i in 0..=m.n {
        if i == m.n || m.ny_day[i] != m.ny_day[start] {
            let last = (start..i).rev().find(|&k| rth(m, k)).map_or(-1, |k| k as i64);
            last_rth[start..i].fill(last);
            start = i;
        }
    }
    (0..m.n)
        .map(|i| {
            let out = at[i].min(m.n - 1);
            if m.ny_day[out] == m.ny_day[i] { out as i64 } else { last_rth[i] }
        })
        .collect()
}

/// `_daily_ind`: (ATR 14, SMA 200, close) of the sessions.
fn daily_ind(b: &Sessions) -> (Vec<f64>, Vec<f64>, &[f64]) {
    (atr(&b.h, &b.l, &b.c, 14), sma(&b.c, 200), &b.c)
}

const CP: [i64; 12] = [600, 630, 660, 690, 720, 750, 780, 810, 840, 870, 900, 930];

/// L1 (M15): long above the upper noise band, short below the lower one, read every 30 min; flat at 16:00.
pub fn noise_area(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = Sig::blank(n);
    sig.max_per_day = CP.len() as i64 + 1;
    let (b, last) = rth_daily(m, m);
    let (a14, _, c) = daily_ind(&b);
    let nb = b.day.len();
    let row: Vec<i64> = m.ny_day.iter().map(|d| b.day.binary_search(d).map_or(-1, |r| r as i64)).collect();
    // bar length: the median gap of the first 200 bars, in minutes
    let k = n.min(200);
    let mut gaps: Vec<i64> = (1..k).map(|i| (m.ny_min[i] - m.ny_min[i - 1]).rem_euclid(1440)).collect();
    gaps.sort_unstable();
    let g = gaps.len();
    let step = if g % 2 == 1 { gaps[g / 2] } else { ((gaps[g / 2 - 1] + gaps[g / 2]) as f64 / 2.0) as i64 };
    let mut price = vec![[f64::NAN; 12]; nb]; // close of the bar ending at each checkpoint
    for i in 0..n {
        let end = m.ny_min[i] + step;
        if CP.contains(&end) && row[i] >= 0 {
            price[row[i] as usize][((end - 600) / 30) as usize] = m.c[i];
        }
    }
    // a session without its 09:30 bar is skipped
    let opn: Vec<f64> = (0..nb).map(|r| if b.first_min[r] == 570 { b.o[r] } else { f64::NAN }).collect();
    let mut ub = vec![[f64::NAN; 12]; nb];
    let mut lb = vec![[f64::NAN; 12]; nb];
    for j in 0..12 {
        let moves: Vec<f64> = (0..nb).map(|r| (price[r][j] / opn[r] - 1.0).abs()).collect();
        let shifted: Vec<f64> = std::iter::once(f64::NAN).chain(moves.iter().copied().take(nb.saturating_sub(1))).collect();
        let sigma = if nb > 0 { rolling_mean_min(&shifted, 14, 10) } else { vec![] };
        for r in 0..nb {
            let prevc = if r > 0 { c[r - 1] } else { f64::NAN };
            ub[r][j] = np_max(opn[r], prevc) * (1.0 + sigma[r]);
            lb[r][j] = np_min(opn[r], prevc) * (1.0 - sigma[r]);
        }
    }
    let out = session_exit(m, 960);
    for i in 0..n {
        if !CP.contains(&m.ny_min[i]) || row[i] < 0 {
            continue;
        }
        let (r, j) = (row[i] as usize, ((m.ny_min[i] - 600) / 30) as usize);
        let p = price[r][j];
        let w: i64 = if p > ub[r][j] { 1 } else if p < lb[r][j] { -1 } else { 0 };
        sig.exit_long[i] = w != 1;
        sig.exit_short[i] = w != -1;
        let k = last[i];
        if w == 0 || k < 14 || out[i] <= i as i64 {
            continue;
        }
        let fill = m.fill(i, w);
        sig.place(i, w, fill - w as f64 * 0.5 * a14[k as usize], f64::NAN, out[i], f64::NAN);
    }
    sig
}

/// L2 (cash-session M1, daily figures from the longer M15 `src`): first 5 minutes close up, previous close
/// above its 200-day average: long 09:35 to 15:55.
pub fn formed_orb(m: &Market, src: &Market) -> Sig {
    let mut sig = Sig::blank(m.n);
    let (b, last) = rth_daily(m, src);
    let (a14, s200, c) = daily_ind(&b);
    let out = session_exit(m, 955);
    for i in (0..m.n).filter(|&i| m.ny_min[i] == 575) {
        let k = last[i];
        if i < 5 || m.ny_min[i - 5] != 570 || m.day_id[i - 5] != m.day_id[i] || k < 199 || out[i] <= i as i64 {
            continue;
        }
        let k = k as usize;
        if !(c[k] > s200[k] && m.c[i - 1] > m.o[i - 5]) {
            continue;
        }
        let fill = m.fill(i, 1);
        sig.place(i, 1, fill - 0.05 * a14[k], f64::NAN, out[i], f64::NAN);
    }
    sig
}

/// L3 (M15): Sunday, Tuesday, Wednesday, Thursday 18:00 New York, last close above its 200-day average: long
/// to 09:30.
pub fn overnight(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = Sig::blank(n);
    let (b, last) = rth_daily(m, m);
    let (a14, s200, c) = daily_ind(&b);
    let ny_t: Vec<i64> = (0..n).map(|i| m.ny_t(i)).collect();
    let evening = |i: usize| m.ny_min[i] >= 1080;
    for i in 0..n {
        let first = evening(i) && (i == 0 || m.ny_day[i] != m.ny_day[i - 1] || !evening(i - 1));
        if !(first && m.ny_min[i] <= 1110 && [6, 1, 2, 3].contains(&weekday(ny_t[i]))) {
            continue;
        }
        let midnight = m.ny_midnight(i);
        let out = ny_t.partition_point(|&x| x < midnight + DAY + 9 * 3600 + 30 * 60);
        let k = last[i];
        if k < 199 || !(c[k as usize] > s200[k as usize]) || out >= n {
            continue;
        }
        if ny_t[out] > midnight + DAY + 16 * 3600 {
            continue; // no session the next day (holiday): no entry
        }
        let fill = m.fill(i, 1);
        sig.place(i, 1, fill - 0.5 * a14[k as usize], f64::NAN, out as i64, f64::NAN);
    }
    sig
}

/// `_start`: no daily cap to speak of.
fn start(n: usize) -> Sig {
    let mut sig = Sig::blank(n);
    sig.max_per_day = 10_000;
    sig
}

/// S1 (cash-session M1): long above the session's average price, short below, read at every close.
/// shortcut: with no closed session in `src`, Python raises IndexError (empty ATR); here no entry. 24 000 M15 bars
/// always hold sessions.
pub fn vwap_trend(m: &Market, src: &Market) -> Sig {
    let n = m.n;
    let mut sig = start(n);
    let (b, last) = rth_daily(m, src);
    if b.day.is_empty() {
        return sig;
    }
    let a14 = daily_ind(&b).0;
    // equal weights (the CFD has no volume); groupby cumsum adds with Kahan compensation
    let mut vwap = vec![0.0; n];
    let mut side = vec![0.0f64; n];
    let (mut sum, mut comp, mut count, mut held) = (0.0f64, 0.0f64, 0.0f64, f64::NAN);
    for i in 0..n {
        if i == 0 || m.ny_day[i] != m.ny_day[i - 1] {
            (sum, comp, count, held) = (0.0, 0.0, 0.0, f64::NAN);
        }
        let y = (m.h[i] + m.l[i] + m.c[i]) / 3.0 - comp;
        let t = sum + y;
        comp = t - sum - y;
        sum = t;
        count += 1.0;
        vwap[i] = sum / count;
        let s = m.c[i] - vwap[i];
        if s > 0.0 {
            held = 1.0;
        } else if s < 0.0 {
            held = -1.0;
        }
        side[i] = if held.is_nan() { 0.0 } else { held }; // ffill within the date, then 0
    }
    let out = session_exit(m, 960);
    for i in 0..n {
        let want: i64 = if i > 0 && m.ny_day[i] == m.ny_day[i - 1] { side[i - 1] as i64 } else { 0 };
        let ok = (571..=958).contains(&m.ny_min[i]) && want != 0 && last[i] >= 14 && out[i] > i as i64;
        sig.entry[i] = if ok { want as i8 } else { 0 };
        sig.sl[i] = m.fill(i, want) - want as f64 * a14[last[i].max(0) as usize];
        sig.exit_at[i] = out[i];
        sig.exit_long[i] = want != 1;
        sig.exit_short[i] = want != -1;
    }
    sig
}

/// S2 (cash-session M1): direction of the first five minutes, stop at their extreme, target 10 R.
pub fn orb5(m: &Market) -> Sig {
    let mut sig = start(m.n);
    sig.max_per_day = 1;
    let out = session_exit(m, 960);
    for i in (0..m.n).filter(|&i| m.ny_min[i] == 575) {
        if i < 5 || m.ny_min[i - 5] != 570 || m.day_id[i - 5] != m.day_id[i] || out[i] <= i as i64 {
            continue;
        }
        let x = m.c[i - 1] - m.o[i - 5];
        let d: i64 = if x > 0.0 { 1 } else if x < 0.0 { -1 } else { 0 };
        if d == 0 {
            continue;
        }
        let fill = m.fill(i, d);
        let fold = |v: &[f64], max: bool| v[1..].iter().fold(v[0], |a, &x| if (max && x > a) || (!max && x < a) { x } else { a });
        let sl = if d > 0 { fold(&m.l[i - 5..i], false) } else { fold(&m.h[i - 5..i], true) };
        let risk = d as f64 * (fill - sl);
        if risk > 0.0 {
            sig.entry[i] = d as i8;
            sig.sl[i] = sl;
            sig.tp[i] = fill + (d * 10) as f64 * risk;
            sig.exit_at[i] = out[i];
        }
    }
    sig
}

/// `day_end`: the first bar of the bar's server day at or after `minute`; without one, that day's last bar.
fn day_end(m: &Market, minute: i64) -> Vec<usize> {
    let at = index_at(m, minute, false);
    (0..m.n)
        .map(|i| {
            let out = at[i].min(m.n - 1);
            if m.day_id[out] == m.day_id[i] { out } else { out - 1 } // out > i there: no underflow
        })
        .collect()
}

/// S3 (M1): pullback to the EMA 50 in the direction of EMA 50 vs EMA 100, stochastic leaving 20 / 80.
pub fn ema_stoch(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = start(n);
    if n == 0 {
        return sig;
    }
    let (e50, e100) = (ema(&m.c, 50), ema(&m.c, 100));
    // stoch_k
    let (lo5, hi5) = (rolling_min(&m.l, 5), rolling_max(&m.h, 5));
    let raw: Vec<f64> = (0..n)
        .map(|i| {
            let rng = hi5[i] - lo5[i];
            if rng > 0.0 { 100.0 * (m.c[i] - lo5[i]) / rng } else { 50.0 }
        })
        .collect();
    let k = rolling_mean(&raw, 3);
    let flags = |f: &dyn Fn(usize) -> bool| -> Vec<bool> {
        let x: Vec<f64> = (0..n).map(|i| if f(i) { 1.0 } else { 0.0 }).collect();
        rolling_max(&x, 5).iter().map(|&v| v > 0.0).collect()
    };
    let back_l = flags(&|i| m.l[i] <= e50[i]);
    let back_s = flags(&|i| m.h[i] >= e50[i]);
    let s: Vec<i64> = (0..n)
        .map(|i| {
            let kp = if i > 0 { k[i - 1] } else { f64::NAN };
            if e50[i] > e100[i] && back_l[i] && kp < 20.0 && k[i] >= 20.0 {
                1
            } else if e50[i] < e100[i] && back_s[i] && kp > 80.0 && k[i] <= 80.0 {
                -1
            } else {
                0
            }
        })
        .collect();
    // prev(x): the signal bar is the one before the entry bar; x[0] * 0 first
    let prev = |x: &[f64], i: usize| if i == 0 { x[0] * 0.0 } else { x[i - 1] };
    let out = day_end(m, FLAT);
    let eurusd = m.name == "EURUSD";
    for i in 0..n {
        let d = if i == 0 { 0 } else { s[i - 1] };
        let fresh = i > 0 && m.t[i] - m.t[i - 1] <= 300;
        let t = m.tod(i);
        let ok = d != 0 && fresh && t >= OPEN && t < SHUT && out[i] > i && i >= 200;
        let reference = prev(&m.c, i);
        let (buf, tgt) = if eurusd { (3.0 * m.pip, 10.0 * m.pip) } else { (0.00027 * reference, 0.0009 * reference) };
        sig.entry[i] = if ok { d as i8 } else { 0 };
        sig.sl[i] = if d > 0 { prev(&lo5, i) - buf } else { prev(&hi5, i) + buf };
        sig.tp[i] = m.fill(i, d) + d as f64 * tgt;
        sig.exit_at[i] = out[i] as i64;
    }
    sig
}

/// S4 (M5 bars from M1): EMA 9 crossing EMA 21 with RSI 14 on the same side of 50; out on the opposite cross.
pub fn ema_rsi(m: &Market) -> Sig {
    let n = m.n;
    let mut sig = start(n);
    if n == 0 {
        return sig;
    }
    let b = resample(m, 300);
    let c = &b.c;
    let (e9, e21) = (ema(c, 9), ema(c, 21));
    let above: Vec<bool> = (0..c.len()).map(|k| e9[k] > e21[k]).collect();
    let up = |k: usize| k > 0 && above[k] && !above[k - 1];
    let dn = |k: usize| k > 0 && !above[k] && above[k - 1];
    let r = rsi(c, 14);
    let (lo10, hi10) = (rolling_min(&b.l, 10), rolling_max(&b.h, 10));
    let out = day_end(m, FLAT);
    for row in (0..c.len()).filter(|&k| b.nxt[k] < n && k >= 50) {
        let i = b.nxt[row];
        if dn(row) {
            sig.exit_long[i] = true;
        }
        if up(row) {
            sig.exit_short[i] = true;
        }
        let d: i64 = if up(row) && r[row] > 50.0 { 1 } else if dn(row) && r[row] < 50.0 { -1 } else { 0 };
        let fresh = m.t[i] - (b.t[row] + 300) <= 300;
        let t = m.tod(i);
        if d == 0 || !fresh || t < OPEN || t >= SHUT || out[i] <= i {
            continue;
        }
        let fill = m.fill(i, d);
        let sl = if d > 0 { lo10[row] } else { hi10[row] };
        let risk = d as f64 * (fill - sl);
        if risk > 0.0 {
            sig.entry[i] = d as i8;
            sig.sl[i] = sl;
            sig.tp[i] = fill + (d * 2) as f64 * risk;
        }
    }
    for i in 0..n {
        sig.exit_at[i] = out[i] as i64;
    }
    sig
}

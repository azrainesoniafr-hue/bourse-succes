//! The research engine's Market and its timeframe helpers: backend/strategies/research/market.py, and the signal
//! arrays of rules.py (`blank`, `_place`).

use crate::costs;

pub const DAY: i64 = 86_400;
/// 2000-01-01, the research code's day 0, in days since 1970-01-01.
const Y2000: i64 = 10_957;
const NY_BEHIND: i64 = 7 * 3600;

/// Bars of one symbol on the server clock (New York + 7 h), with the columns the rules read.
pub struct Market {
    pub name: String,
    pub t: Vec<i64>,
    pub o: Vec<f64>,
    pub h: Vec<f64>,
    pub l: Vec<f64>,
    pub c: Vec<f64>,
    pub n: usize,
    pub pip: f64,
    /// the same at every bar (`np.full`)
    pub spread: f64,
    pub slip: f64,
    pub hour: Vec<i64>,
    pub minute: Vec<i64>,
    pub day_id: Vec<i64>,
    pub ny_min: Vec<i64>,
    /// `ny_date`, in days since 2000-01-01
    pub ny_day: Vec<i64>,
}

pub fn weekday(t: i64) -> i64 {
    (t.div_euclid(DAY) + 3).rem_euclid(7) // 1970-01-01 was a Thursday; Monday is 0
}

pub fn ny_minute(t: i64) -> i64 {
    (t - NY_BEHIND).rem_euclid(DAY) / 60
}

impl Market {
    pub fn new(name: &str, t: Vec<i64>, o: Vec<f64>, h: Vec<f64>, l: Vec<f64>, c: Vec<f64>) -> Market {
        let spec = costs::symbol_execution(name).or_else(|| costs::symbol_execution(&name.replace(".cash", "")));
        let (pip, spread_pips, slip_pips) = spec.map_or((0.0001, 0.0, 0.0), |s| (s.pip_size, s.spread_pips, s.slippage_pips));
        let ny = |x: i64| x - NY_BEHIND;
        Market {
            name: name.to_string(),
            n: t.len(),
            pip,
            spread: spread_pips * pip,
            slip: slip_pips * pip,
            hour: t.iter().map(|&x| x.rem_euclid(DAY) / 3600).collect(),
            minute: t.iter().map(|&x| x.rem_euclid(3600) / 60).collect(),
            day_id: t.iter().map(|&x| x.div_euclid(DAY) - Y2000).collect(),
            ny_min: t.iter().map(|&x| ny_minute(x)).collect(),
            ny_day: t.iter().map(|&x| ny(x).div_euclid(DAY) - Y2000).collect(),
            t,
            o,
            h,
            l,
            c,
        }
    }

    /// `tod`: server minutes of the day.
    pub fn tod(&self, i: usize) -> i64 {
        self.hour[i] * 60 + self.minute[i]
    }

    /// Midnight starting the New York date of bar i, on the New York clock (seconds).
    pub fn ny_midnight(&self, i: usize) -> i64 {
        (self.ny_day[i] + Y2000) * DAY
    }

    pub fn ny_t(&self, i: usize) -> i64 {
        self.t[i] - NY_BEHIND
    }

    /// `(m.o + m.spread + m.slip / 2)` for a buy, `m.o - m.slip / 2` for a sell: the estimated market fill.
    pub fn fill(&self, i: usize, d: i64) -> f64 {
        if d > 0 { self.o[i] + self.spread + self.slip / 2.0 } else { self.o[i] - self.slip / 2.0 }
    }
}

/// `index_at`: for each bar, the first bar of its own day at or after `minutes` (server or New York clock).
pub fn index_at(m: &Market, minutes: i64, ny: bool) -> Vec<usize> {
    let shift = if ny { NY_BEHIND } else { 0 };
    let key: Vec<i64> = m.t.iter().map(|&x| (x - shift).div_euclid(60) - Y2000 * 1440).collect();
    let day = if ny { &m.ny_day } else { &m.day_id };
    let mut p = 0;
    (0..m.n)
        .map(|i| {
            let target = day[i] * 1440 + minutes; // never decreases: one pass
            while p < m.n && key[p] < target {
                p += 1;
            }
            p
        })
        .collect()
}

/// Bars of a higher timeframe (`resample`: left-closed, left-labelled, empty bins dropped), and for each the bar
/// where the next one starts (`nxt`).
pub struct Htf {
    pub t: Vec<i64>,
    pub o: Vec<f64>,
    pub h: Vec<f64>,
    pub l: Vec<f64>,
    pub c: Vec<f64>,
    pub nxt: Vec<usize>,
}

impl Htf {
    pub fn len(&self) -> usize {
        self.t.len()
    }
}

/// Bins of 5 min, 1 h, 4 h or 1 day divide a day: pandas' start_day origin lands on the same edges as these.
pub fn resample(m: &Market, secs: i64) -> Htf {
    let mut b = Htf { t: vec![], o: vec![], h: vec![], l: vec![], c: vec![], nxt: vec![] };
    for i in 0..m.n {
        let bin = m.t[i] - m.t[i].rem_euclid(secs);
        if b.t.last() == Some(&bin) {
            let k = b.t.len() - 1;
            // groupby max/min, exact; no NaN in these bars
            if m.h[i] > b.h[k] {
                b.h[k] = m.h[i];
            }
            if m.l[i] < b.l[k] {
                b.l[k] = m.l[i];
            }
            b.c[k] = m.c[i];
        } else {
            b.t.push(bin);
            b.o.push(m.o[i]);
            b.h.push(m.h[i]);
            b.l.push(m.l[i]);
            b.c.push(m.c[i]);
        }
    }
    let mut p = 0;
    b.nxt = b
        .t
        .iter()
        .map(|&x| {
            while p < m.n && m.t[p] < x + secs {
                p += 1;
            }
            p
        })
        .collect();
    b
}

/// `to_m15`: each higher-timeframe flag on the bar where it becomes tradable.
pub fn to_m15(n: usize, nxt: &[usize], values: &[bool]) -> Vec<bool> {
    let mut out = vec![false; n];
    for (k, &i) in nxt.iter().enumerate() {
        if i < n {
            out[i] = values[k];
        }
    }
    out
}

/// A rule's signal arrays (`blank`).
pub struct Sig {
    pub entry: Vec<i8>,
    pub entry_px: Vec<f64>,
    pub sl: Vec<f64>,
    pub tp: Vec<f64>,
    pub exit_at: Vec<i64>,
    pub exit_long: Vec<bool>,
    pub exit_short: Vec<bool>,
    pub max_per_day: i64,
}

impl Sig {
    pub fn blank(n: usize) -> Sig {
        Sig {
            entry: vec![0; n],
            entry_px: vec![f64::NAN; n],
            sl: vec![f64::NAN; n],
            tp: vec![f64::NAN; n],
            exit_at: vec![n as i64; n],
            exit_long: vec![false; n],
            exit_short: vec![false; n],
            max_per_day: 1,
        }
    }

    /// `_place`
    pub fn place(&mut self, i: usize, d: i64, sl: f64, tp: f64, exit_at: i64, px: f64) {
        self.entry[i] = d as i8;
        self.sl[i] = sl;
        self.tp[i] = tp;
        self.exit_at[i] = exit_at;
        self.entry_px[i] = px;
    }
}

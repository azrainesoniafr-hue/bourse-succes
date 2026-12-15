//! ICT_KILLZONE_JUDAS (New York kill zones, H4 EMA50 bias, M5 Judas sweep, structure shift, displacement, gap + OTE):
//! backend/strategies/implementations/ict_killzone_judas_strategy.py, line for line, with BaseStrategy's daily cap.
//!
//! New York time: the module takes server time minus 7 h as New York wall time, localises it and converts back.
//! That gives the same wall time, except 02:xx on the spring-forward day, shifted to 03:00: same date, and kill zone
//! LONDON (02-05) either way, and no other use of the hour (midnight rows are hour 0, the Asian window ends at 00:00
//! and starts at 20:00, where no offset change falls). So New York wall time here is server time - 7 h.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

const MIN_CONFIDENCE: f64 = 62.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own (server) date.
const MAX_SIGNALS_PER_DAY: u32 = 2;
const NY_FROM_SERVER: i64 = 7 * 3600;
const DAY: i64 = 86_400;

/// `SYMBOL_CONFIGS` (the supported symbols): (symbol, pip, sl_buffer, min_sl_pips). rr is 2.5 for all.
const CONFIGS: &[(&str, f64, f64, f64)] = &[
    ("EURUSD", 0.0001, 0.0005, 10.0),
    ("USDJPY", 0.01, 0.05, 10.0),
    ("XAUUSD", 0.1, 2.0, 25.0),
    ("XAGUSD", 0.01, 0.2, 20.0),
    ("GBPUSD", 0.0001, 0.0005, 12.0),
    ("GBPJPY", 0.01, 0.05, 18.0),
    ("US30.CASH", 1.0, 20.0, 40.0),
    ("EURJPY", 0.01, 0.05, 12.0),
];
const RR: f64 = 2.5;

#[derive(Clone, Copy, PartialEq)]
enum Zone {
    Asian,
    London,
    Ny,
    LondonClose,
}

fn killzone(ny_hour: i64) -> Option<Zone> {
    match ny_hour {
        19 | 20 => Some(Zone::Asian),
        2..=4 => Some(Zone::London),
        8..=10 => Some(Zone::Ny),
        11 | 12 => Some(Zone::LondonClose),
        _ => None,
    }
}

/// `_pick_reference_level`: the nearest level at or above the price (SELL) / at or below (BUY), in the dict's
/// order on ties; none: the highest (SELL) / lowest (BUY).
fn reference(side: Side, price: f64, levels: [f64; 4]) -> f64 {
    let first_best = |keep: &dyn Fn(f64) -> bool, better: &dyn Fn(f64, f64) -> bool| {
        levels.iter().copied().filter(|&l| keep(l)).fold(None, |b: Option<f64>, l| match b {
            Some(b) if !better(l, b) => Some(b),
            _ => Some(l),
        })
    };
    match side {
        Side::Sell => first_best(&|l| l >= price, &|l, b| l - price < b - price)
            .or_else(|| first_best(&|_| true, &|l, b| l > b))
            .unwrap(),
        Side::Buy => first_best(&|l| l <= price, &|l, b| l > b).or_else(|| first_best(&|_| true, &|l, b| l < b)).unwrap(),
    }
}

/// `_detect_sweep`: the latest of the last `lookback` M5 bars wicking through the level and closing back:
/// (row in the window, wick extreme).
fn sweep(m5: &Window, side: Side, level: f64, lookback: usize) -> Option<(usize, f64)> {
    let (h, l, c) = (m5.high(), m5.low(), m5.close());
    let n = c.len();
    if n < lookback + 3 {
        return None;
    }
    (1.max(n - lookback)..n).rev().find_map(|i| match side {
        Side::Sell if h[i] > level && c[i] < level => Some((i, h[i])),
        Side::Buy if l[i] < level && c[i] > level => Some((i, l[i])),
        _ => None,
    })
}

/// `_detect_mss`: the first close after the sweep beyond the 10 bars before it: (row, break level).
fn structure_shift(m5: &Window, side: Side, si: usize, pivot_lookback: usize) -> Option<(usize, f64)> {
    let (h, l, c) = (m5.high(), m5.low(), m5.close());
    if si < 5 || c.len() < si + 3 {
        return None;
    }
    let left = si.saturating_sub(pivot_lookback)..si;
    match side {
        Side::Sell => {
            let pivot = l[left].iter().copied().fold(f64::INFINITY, f64::min);
            (si + 1..c.len()).find(|&i| c[i] < pivot).map(|i| (i, pivot))
        }
        Side::Buy => {
            let pivot = h[left].iter().copied().fold(f64::NEG_INFINITY, f64::max);
            (si + 1..c.len()).find(|&i| c[i] > pivot).map(|i| (i, pivot))
        }
    }
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them. Its min_rr lines
/// are every config's "rr", the default's, and the 2.5 floor of the target: one value for all.
pub struct IctKillzoneJudas {
    /// (pip, sl_buffer, min_sl_pips); None: unsupported symbol.
    cfg: Option<(f64, f64, f64)>,
    daily: Daily,
    max_signals_per_day: u32,
    mss_pivot_lookback: usize,
    disp_atr_mult: f64,
    disp_window_bars: usize,
    fvg_retest_tol: f64,
    ote_shallow: f64,
    ote_deep: f64,
    min_rr: f64,
}

impl IctKillzoneJudas {
    pub fn new(symbol: &str) -> IctKillzoneJudas {
        let sym = symbol.to_uppercase().replace(' ', "");
        let cfg = CONFIGS.iter().find(|c| c.0 == sym).map(|c| (c.1, c.2, c.3));
        IctKillzoneJudas {
            cfg,
            daily: Daily::default(),
            max_signals_per_day: MAX_SIGNALS_PER_DAY,
            mss_pivot_lookback: 10,
            disp_atr_mult: 1.2,
            disp_window_bars: 8,
            fvg_retest_tol: 0.2,
            ote_shallow: 0.62,
            ote_deep: 0.79,
            min_rr: RR,
        }
    }
}

impl Strategy for IctKillzoneJudas {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "max_signals_per_day" => self.max_signals_per_day = whole(key, v)? as u32,
            "mss_pivot_lookback" => self.mss_pivot_lookback = whole(key, v)?,
            "disp_atr_mult" => self.disp_atr_mult = v,
            "disp_window_bars" => self.disp_window_bars = whole(key, v)?,
            "fvg_retest_tol" => self.fvg_retest_tol = v,
            "ote_shallow" => self.ote_shallow = v,
            "ote_deep" => self.ote_deep = v,
            "min_rr" => self.min_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of ICT_KILLZONE_JUDAS")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let Some((pip, sl_buffer, min_sl_pips)) = self.cfg else { return Signal::hold(0.0) };
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let j = v.j;
        // "insufficient M15 data": the validator's history always has 80, the backtest page's first bars do not
        if j + 1 < 80 {
            return Signal::hold(0.0);
        }
        assert!(h4.len() >= 60 && m5.len() >= 80, "missing_runtime_inputs keeps these");
        let bars = &v.m15.bars;
        let ny_now = bars.t[j] - NY_FROM_SERVER;
        let Some(zone) = killzone(ny_now.rem_euclid(DAY) / 3600) else { return Signal::hold(0.0) };

        // H4 bias on the frame's ema_50 column (live's window).
        let h4_close = *h4.close().last().unwrap();
        let h4_ema = h4.ema_last(&h4.frame.ema50, 50);
        assert!(!h4_ema.is_nan(), "the windowed ema_50 is defined on live's window");
        let side = if h4_close > h4_ema {
            Side::Buy
        } else if h4_close < h4_ema {
            Side::Sell
        } else {
            return Signal::hold(20.0);
        };

        // Liquidity map on the last 1000 M15 bars, in New York days.
        let first = (j + 1).saturating_sub(1000);
        let ny = |i: usize| bars.t[i] - NY_FROM_SERVER;
        let today = ny_now.div_euclid(DAY);
        let tail = first..=j;
        let prev_day = tail.clone().map(|i| ny(i).div_euclid(DAY)).filter(|&d| d < today).max();
        let max_high = |rows: &mut dyn Iterator<Item = usize>| rows.map(|i| bars.high[i]).fold(f64::NEG_INFINITY, f64::max);
        let min_low = |rows: &mut dyn Iterator<Item = usize>| rows.map(|i| bars.low[i]).fold(f64::INFINITY, f64::min);
        let (pdh, pdl) = match prev_day {
            Some(d) => {
                let rows = || tail.clone().filter(move |&i| ny(i).div_euclid(DAY) == d);
                (max_high(&mut rows()), min_low(&mut rows()))
            }
            None => {
                let k = (j + 1).saturating_sub(96).max(first);
                (max_high(&mut (k..=j)), min_low(&mut (k..=j)))
            }
        };
        let day_start = today * DAY;
        let asian: Vec<usize> = tail.clone().filter(|&i| ny(i) >= day_start - 4 * 3600 && ny(i) < day_start).collect();
        let asian: Vec<usize> = if asian.is_empty() { ((j + 1).saturating_sub(64).max(first)..=j).collect() } else { asian };
        let asian_high = max_high(&mut asian.iter().copied());
        let asian_low = min_low(&mut asian.iter().copied());
        let today_rows = || tail.clone().filter(|&i| ny(i).div_euclid(DAY) == today);
        let midnight_open = today_rows()
            .find(|&i| ny(i).rem_euclid(DAY) / 3600 == 0)
            .or_else(|| today_rows().next())
            .map_or(bars.close[j], |i| bars.close[i]);
        let k = (j + 1).saturating_sub(40).max(first);
        let mut rh = bars.high[k..=j].to_vec();
        let mut rl = bars.low[k..=j].to_vec();
        rh.sort_by(|a, b| a.partial_cmp(b).unwrap());
        rl.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let eq_high = pairwise_sum(&rh[rh.len() - 2..]) / 2.0;
        let eq_low = pairwise_sum(&rl[..2]) / 2.0;

        // Judas sweep of the nearest level, structure shift, displacement, gap.
        let price = *m5.close().last().unwrap();
        let level = match side {
            Side::Sell => reference(side, price, [asian_high, pdh, midnight_open, eq_high]),
            Side::Buy => reference(side, price, [asian_low, pdl, midnight_open, eq_low]),
        };
        let lookback = match zone {
            Zone::Asian | Zone::LondonClose => 36,
            Zone::London => 72,
            Zone::Ny => 48,
        };
        let Some((si, extreme)) = sweep(m5, side, level, lookback) else { return Signal::hold(32.0) };
        let vol = &m5.frame.bars.volume[m5.start..m5.end];
        let vol_spike = vol.len() > 25 && si >= 20 && {
            let baseline = pairwise_sum(&vol[si - 20..si]) / 20.0;
            baseline > 0.0 && vol[si] >= baseline * 1.3
        };
        let Some((mi, mss_level)) = structure_shift(m5, side, si, self.mss_pivot_lookback) else { return Signal::hold(40.0) };

        let (o, h, l, c) = (m5.open(), m5.high(), m5.low(), m5.close());
        let n = c.len();
        let min_body = m5.last(&m5.frame.atr) * self.disp_atr_mult; // `_atr` reads the M5 atr column
        let displaced = (mi.max(1)..n.min(mi + self.disp_window_bars)).any(|i| {
            let bullish = c[i] > o[i];
            let aligned = (side == Side::Buy && bullish) || (side == Side::Sell && !bullish);
            aligned && (c[i] - o[i]).abs() >= min_body
        });
        if !displaced {
            return Signal::hold(46.0);
        }
        let end = n - 1;
        let start = 2.max(mi + 2).max(end.saturating_sub(25));
        let Some((fvg_high, fvg_low)) = (start..=end).rev().find_map(|i| match side {
            Side::Buy if h[i - 2] < l[i] => Some((l[i], h[i - 2])),
            Side::Sell if l[i - 2] > h[i] => Some((l[i - 2], h[i])),
            _ => None,
        }) else {
            return Signal::hold(52.0);
        };

        let entry = c[end];
        let fvg_tol = (fvg_high - fvg_low) * self.fvg_retest_tol;
        let in_fvg = (fvg_low - fvg_tol) <= entry && entry <= (fvg_high + fvg_tol);
        let mv = (extreme - mss_level).abs();
        if mv <= 0.0 {
            return Signal::hold(40.0);
        }
        let (ote_low, ote_high) = match side {
            Side::Sell => (mss_level + mv * self.ote_shallow, mss_level + mv * self.ote_deep),
            Side::Buy => (mss_level - mv * self.ote_deep, mss_level - mv * self.ote_shallow),
        };
        if !in_fvg || !(ote_low <= entry && entry <= ote_high) {
            return Signal::hold(58.0);
        }

        let mut sl = match side {
            Side::Buy => extreme - sl_buffer,
            Side::Sell => extreme + sl_buffer,
        };
        let mut sl_dist = (entry - sl).abs();
        let min_sl = min_sl_pips * pip;
        if sl_dist < min_sl {
            sl_dist = min_sl;
            sl = match side {
                Side::Buy => entry - sl_dist,
                Side::Sell => entry + sl_dist,
            };
        }
        let rr_min = self.min_rr;
        let mut tp2 = match side {
            Side::Buy => {
                let liq = [asian_high, pdh, eq_high].into_iter().filter(|&x| x > entry);
                let tp1 = liq.fold(None, |m: Option<f64>, x| Some(m.map_or(x, |m| pyfloat::min(m, x))));
                let tp1 = tp1.unwrap_or(entry + sl_dist * rr_min);
                pyfloat::max(tp1, entry + sl_dist * rr_min)
            }
            Side::Sell => {
                let liq = [asian_low, pdl, eq_low].into_iter().filter(|&x| x < entry);
                let tp1 = liq.fold(None, |m: Option<f64>, x| Some(m.map_or(x, |m| pyfloat::max(m, x))));
                let tp1 = tp1.unwrap_or(entry - sl_dist * rr_min);
                pyfloat::min(tp1, entry - sl_dist * rr_min)
            }
        };
        let rr = if sl_dist > 0.0 { (tp2 - entry).abs() / sl_dist } else { rr_min };
        if rr < rr_min {
            tp2 = match side {
                Side::Buy => entry + sl_dist * rr_min,
                Side::Sell => entry - sl_dist * rr_min,
            };
        }

        let kz_bonus = match zone {
            Zone::Ny => 12.0,
            Zone::London => 10.0,
            Zone::LondonClose => 9.0,
            Zone::Asian => 6.0,
        };
        let conf = 44.0 + kz_bonus + 10.0 + 10.0 + 8.0 + 8.0 + if vol_spike { 5.0 } else { 0.0 };
        let conf = pyfloat::min(conf, 95.0);
        if conf < MIN_CONFIDENCE {
            return Signal::hold(conf);
        }
        let day = clock::server_day(bars.t[j]);
        if self.daily.count(day) >= self.max_signals_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal {
            entry: Some(pyfloat::round(entry, 6)),
            side: Some(side),
            confidence: pyfloat::round(conf, 1),
            stop_loss: Some(pyfloat::round(sl, 6)),
            take_profit: Some(pyfloat::round(tp2, 6)),
        }
    }
}

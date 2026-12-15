//! TRADING_SASHA v3 (H4 bias and premium/discount, M15 confluences, M5 confirmation, zone stop and target):
//! backend/strategies/implementations/trading_sasha_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, juan_swing_fib::swing_indices, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;

#[derive(Clone, Copy)]
enum Session {
    All,
    NewYork,
    LondonNewYork,
}

/// The `SYMBOL_CONFIGS` fields the strategy reads (swing lookback 5, 20 H4 bars, 50 M15 bars and 20 M5 bars for all).
#[derive(Clone, Copy)]
struct Cfg {
    pip: f64,
    min_confluence: u32,
    min_rr: f64,
    max_rr: f64,
    buffer_pct: f64,
    min_sl_pips: f64,
    ob_lookback: usize,
    fvg_lookback: usize,
    session: Session,
    // The literals tune_params.json names (same for every symbol): the lab's tuning sets them.
    h4_premium_block: f64,
    h4_discount_block: f64,
    m15_buy_max_pct: f64,
    m15_sell_min_pct: f64,
    opposing_ratio_max: f64,
    mss_min_confirmations: usize,
    london_ny_start: i64,
}

const fn cfg(pip: f64, mc: u32, max_rr: f64, buf: f64, min_sl: f64, ob: usize, fvg: usize, s: Session) -> Cfg {
    Cfg {
        pip,
        min_confluence: mc,
        min_rr: 2.0,
        max_rr,
        buffer_pct: buf,
        min_sl_pips: min_sl,
        ob_lookback: ob,
        fvg_lookback: fvg,
        session: s,
        h4_premium_block: 75.0,
        h4_discount_block: 25.0,
        m15_buy_max_pct: 55.0,
        m15_sell_min_pct: 45.0,
        opposing_ratio_max: 0.30,
        mss_min_confirmations: 3,
        london_ny_start: 10,
    }
}

/// Keyed upper-cased, as `__init__` matches them.
const CONFIGS: &[(&str, Cfg)] = &[
    ("EURUSD", cfg(0.0001, 2, 5.0, 0.15, 15.0, 25, 20, Session::LondonNewYork)),
    ("USDJPY", cfg(0.01, 2, 5.0, 0.15, 15.0, 30, 20, Session::LondonNewYork)),
    ("GBPJPY", cfg(0.01, 2, 6.0, 0.20, 25.0, 30, 20, Session::LondonNewYork)),
    ("XAUUSD", cfg(0.1, 3, 5.0, 0.20, 50.0, 30, 25, Session::All)),
    ("GBPUSD", cfg(0.0001, 3, 5.0, 0.15, 15.0, 25, 20, Session::LondonNewYork)),
    ("XAGUSD", cfg(0.01, 2, 5.0, 0.20, 30.0, 30, 25, Session::LondonNewYork)),
    ("US30.CASH", cfg(1.0, 2, 4.0, 0.20, 50.0, 30, 20, Session::NewYork)),
    ("EURJPY", cfg(0.01, 2, 5.0, 0.15, 20.0, 30, 20, Session::LondonNewYork)),
    ("AUDUSD", cfg(0.0001, 2, 5.0, 0.15, 15.0, 25, 20, Session::LondonNewYork)),
    ("NZDUSD", cfg(0.0001, 2, 5.0, 0.15, 15.0, 25, 20, Session::LondonNewYork)),
    ("US100.CASH", cfg(1.0, 2, 4.0, 0.20, 50.0, 30, 20, Session::NewYork)),
    ("BTCUSD", cfg(1.0, 2, 4.0, 0.20, 200.0, 30, 20, Session::All)),
];
const DEFAULT: Cfg = cfg(0.0001, 2, 5.0, 0.15, 15.0, 30, 20, Session::LondonNewYork);

fn mean(a: &[f64]) -> f64 {
    pairwise_sum(a) / a.len() as f64
}

fn max_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

fn min_of(a: &[f64]) -> f64 {
    a.iter().copied().fold(f64::INFINITY, f64::min)
}

/// Gate 1, `_gate1_h4_bias` on the last 20 H4 bars: the side, or None (NEUTRAL).
fn h4_bias(h4: &Window, price: f64, cfg: &Cfg) -> Option<Side> {
    let k = h4.len().saturating_sub(20);
    let (h, l, c) = (&h4.high()[k..], &h4.low()[k..], &h4.close()[k..]);
    let (sh, sl) = swing_indices(h, l, 2);
    let (mut bull, mut bear) = (false, false);
    if sh.len() >= 2 && sl.len() >= 2 {
        let (h1, h2, l1, l2) = (h[sh[sh.len() - 1]], h[sh[sh.len() - 2]], l[sl[sl.len() - 1]], l[sl[sl.len() - 2]]);
        if h1 > h2 && l1 > l2 {
            bull = true;
        } else if h1 < h2 && l1 < l2 {
            bear = true;
        }
    }
    if !bull && !bear && c.len() >= 20 {
        let (fast, slow) = (mean(&c[c.len() - 8..]), mean(&c[c.len() - 20..]));
        let momentum = c[c.len() - 1] - c[c.len() - 4];
        if fast > slow && momentum > 0.0 {
            bull = true;
        } else if fast < slow && momentum < 0.0 {
            bear = true;
        }
    }
    let (hi, lo) = (max_of(h), min_of(l));
    let range = hi - lo;
    let pd = if range > 0.0 { pyfloat::round((price - lo) / range * 100.0, 1) } else { 50.0 };
    if bull && pd <= cfg.h4_premium_block {
        Some(Side::Buy)
    } else if !bull && bear && pd >= cfg.h4_discount_block {
        Some(Side::Sell)
    } else {
        None
    }
}

/// An order block or fair value gap: (upper, lower).
type Zone = (f64, f64);

/// Gate 2, `_gate2_m15_structure` on M15 rows j-50..=j: (confluences, stop zones, target zones), or None.
fn m15_structure(side: Side, o: &[f64], h: &[f64], l: &[f64], c: &[f64], price: f64, atr: f64, cfg: &Cfg)
    -> Option<(u32, Vec<f64>, Vec<f64>)> {
    let n = c.len();
    if n < 20 {
        return None;
    }
    let (swing_h, swing_l) = swing_indices(h, l, 5);

    let (mut ob_bull, mut ob_bear): (Vec<Zone>, Vec<Zone>) = (Vec::new(), Vec::new());
    for i in 3.max(n.saturating_sub(cfg.ob_lookback))..n - 1 {
        if (c[i] - o[i]).abs() < atr * 0.3 {
            continue;
        }
        if c[i] < o[i] && (i + 1..(i + 6).min(n)).any(|k| c[k] > o[i]) {
            ob_bull.push((o[i], l[i]));
        }
        if c[i] > o[i] && (i + 1..(i + 6).min(n)).any(|k| c[k] < o[i]) {
            ob_bear.push((h[i], o[i]));
        }
    }
    let (mut fvg_bull, mut fvg_bear): (Vec<Zone>, Vec<Zone>) = (Vec::new(), Vec::new());
    for i in 2.max(n.saturating_sub(cfg.fvg_lookback))..n {
        if h[i - 2] < l[i] {
            let (lo, hi) = (h[i - 2], l[i]);
            if (i + 1..n).all(|k| l[k] > lo) && hi - lo > 0.0 {
                fvg_bull.push((hi, lo));
            }
        }
        if l[i - 2] > h[i] {
            let (hi, lo) = (l[i - 2], h[i]);
            if (i + 1..n).all(|k| h[k] < hi) && hi - lo > 0.0 {
                fvg_bear.push((hi, lo));
            }
        }
    }
    // (bullish, level)
    let mut sweeps: Vec<(bool, f64)> = Vec::new();
    for i in 10..n {
        let (wh, wl) = (max_of(&h[i - 10..i]), min_of(&l[i - 10..i]));
        if l[i] < wl && c[i] > wl {
            sweeps.push((true, wl));
        }
        if h[i] > wh && c[i] < wh {
            sweeps.push((false, wh));
        }
    }

    let k = n.saturating_sub(30);
    let (r_hi, r_lo) = (max_of(&h[k..]), min_of(&l[k..]));
    let range = r_hi - r_lo;
    if range <= 0.0 {
        return None;
    }
    let price_pct = (price - r_lo) / range * 100.0;
    let bull_bos = swing_h.last().is_some_and(|&i| c[n - 1] > h[i]);
    let bear_bos = swing_l.last().is_some_and(|&i| c[n - 1] < l[i]);
    let last3 = |v: &[Zone]| v[v.len().saturating_sub(3)..].to_vec();
    let recent_sweeps = &sweeps[sweeps.len().saturating_sub(5)..];

    let (mut confluence, mut opposing) = (0u32, 0u32);
    let (mut sl_zones, mut tp_zones) = (Vec::new(), Vec::new());
    match side {
        Side::Buy => {
            if price_pct > cfg.m15_buy_max_pct {
                return None;
            }
            if let Some(z) = last3(&ob_bull).into_iter().find(|z| z.1 <= price && price <= z.0 * 1.002) {
                confluence += 1;
                sl_zones.push(z.1);
            }
            if let Some(z) = last3(&fvg_bull).into_iter().find(|z| z.1 <= price && price <= z.0 * 1.002) {
                confluence += 1;
                sl_zones.push(z.1);
            }
            if let Some(s) = recent_sweeps.iter().find(|s| s.0) {
                confluence += 1;
                sl_zones.push(s.1);
            }
            if bull_bos {
                confluence += 1;
            }
            sl_zones.extend(swing_l[swing_l.len().saturating_sub(3)..].iter().map(|&i| l[i]));
            tp_zones.extend(swing_h[swing_h.len().saturating_sub(3)..].iter().map(|&i| h[i]));
            tp_zones.extend(last3(&ob_bear).iter().map(|z| z.1));
            tp_zones.extend(last3(&fvg_bear).iter().map(|z| z.1));
            opposing += bear_bos as u32 + recent_sweeps.iter().any(|s| !s.0) as u32;
        }
        Side::Sell => {
            if price_pct < cfg.m15_sell_min_pct {
                return None;
            }
            if let Some(z) = last3(&ob_bear).into_iter().find(|z| z.1 * 0.998 <= price && price <= z.0) {
                confluence += 1;
                sl_zones.push(z.0);
            }
            if let Some(z) = last3(&fvg_bear).into_iter().find(|z| z.1 * 0.998 <= price && price <= z.0) {
                confluence += 1;
                sl_zones.push(z.0);
            }
            if let Some(s) = recent_sweeps.iter().find(|s| !s.0) {
                confluence += 1;
                sl_zones.push(s.1);
            }
            if bear_bos {
                confluence += 1;
            }
            sl_zones.extend(swing_h[swing_h.len().saturating_sub(3)..].iter().map(|&i| h[i]));
            tp_zones.extend(swing_l[swing_l.len().saturating_sub(3)..].iter().map(|&i| l[i]));
            tp_zones.extend(last3(&ob_bull).iter().map(|z| z.0));
            tp_zones.extend(last3(&fvg_bull).iter().map(|z| z.0));
            opposing += bull_bos as u32 + recent_sweeps.iter().any(|s| s.0) as u32;
        }
    }
    if opposing > 0 && confluence > 0 && opposing as f64 / confluence as f64 > cfg.opposing_ratio_max {
        return None;
    }
    if opposing >= confluence && confluence > 0 {
        return None;
    }
    if confluence < cfg.min_confluence {
        return None;
    }
    // The last break of structure against the H4 side stops it (MIXED does not).
    let against = match side {
        Side::Buy => bear_bos && !bull_bos,
        Side::Sell => bull_bos && !bear_bos,
    };
    if against {
        return None;
    }
    Some((confluence, sl_zones, tp_zones))
}

/// `_check_mss_strong`: min_confirmations (3) of the last 4 steps higher lows (BUY) / lower highs (SELL).
fn strong_shift(l: &[f64], h: &[f64], side: Side, min_confirmations: usize) -> bool {
    let n = l.len();
    if n < 5 {
        return false;
    }
    let count = (n - 4..n)
        .filter(|&i| match side {
            Side::Buy => l[i] > l[i - 1],
            Side::Sell => h[i] < h[i - 1],
        })
        .count();
    count >= min_confirmations
}

/// Gate 3, `_gate3_m5_confirm` on the last 20 M5 bars.
fn m5_confirm(side: Side, m5: &Window, min_confirmations: usize) -> bool {
    if m5.len() < 22 {
        return false;
    }
    let k = m5.len() - 20;
    let (o, h, l, c) = (&m5.open()[k..], &m5.high()[k..], &m5.low()[k..], &m5.close()[k..]);
    let n = c.len();
    let bodies: Vec<f64> = (0..n).map(|i| (c[i] - o[i]).abs()).collect();
    let (lo, lh, ll, lc) = (o[n - 1], h[n - 1], l[n - 1], c[n - 1]);
    let (ph, pl) = (h[n - 2], l[n - 2]);
    let last_body = (lc - lo).abs();
    if last_body < mean(&bodies) * 0.2 {
        return false;
    }
    let (swing_high, swing_low) = (max_of(h), min_of(l));
    let swing_range = swing_high - swing_low;
    if swing_range <= 0.0 {
        return false;
    }
    let price = lc;
    let candle_range = lh - ll;
    let strong_body = candle_range > 0.0 && last_body > candle_range * 0.35;
    let mss = strong_shift(l, h, side, min_confirmations);
    let body = (lc - lo).abs();
    match side {
        Side::Buy => {
            let (ote_upper, ote_lower) = (swing_high - swing_range * 0.62, swing_high - swing_range * 0.79);
            let in_ote = ote_lower <= price && price <= ote_upper;
            let near_ote = price > ote_upper && pl <= ote_upper;
            let is_bull = lc > lo;
            let above_mid = price > (lh + ll) / 2.0;
            let engulfing = is_bull && lc > ph && lo < pl;
            let lower_wick = if is_bull { lo - ll } else { lc - ll };
            let pin_bar = candle_range > 0.0 && lower_wick > candle_range * 0.6;
            let rejection = body >= 1e-8 && lh - pyfloat::max(lo, lc) > body * 0.5;
            ((in_ote || near_ote) && mss && is_bull && strong_body && !rejection)
                || (is_bull && mss && above_mid && strong_body && !rejection)
                || (engulfing && mss && !rejection)
                || (pin_bar && is_bull && mss)
        }
        Side::Sell => {
            let (ote_lower, ote_upper) = (swing_low + swing_range * 0.62, swing_low + swing_range * 0.79);
            let in_ote = ote_lower <= price && price <= ote_upper;
            let near_ote = price < ote_lower && ph >= ote_lower;
            let is_bear = lc < lo;
            let below_mid = price < (lh + ll) / 2.0;
            let engulfing = is_bear && lc < pl && lo > ph;
            let upper_wick = if is_bear { lh - lo } else { lh - lc };
            let pin_bar = candle_range > 0.0 && upper_wick > candle_range * 0.6;
            let rejection = body >= 1e-8 && pyfloat::min(lo, lc) - ll > body * 0.5;
            ((in_ote || near_ote) && mss && is_bear && strong_body && !rejection)
                || (is_bear && mss && below_mid && strong_body && !rejection)
                || (engulfing && mss && !rejection)
                || (pin_bar && is_bear && mss)
        }
    }
}

pub struct TradingSasha {
    cfg: Cfg,
    daily: Daily,
    max_signals_per_day: u32,
}

impl TradingSasha {
    pub fn new(symbol: &str) -> TradingSasha {
        let up = symbol.to_uppercase();
        let cfg = CONFIGS.iter().find(|c| c.0 == up).map_or(DEFAULT, |c| c.1);
        TradingSasha { cfg, daily: Daily::default(), max_signals_per_day: MAX_SIGNALS_PER_DAY }
    }
}

impl Strategy for TradingSasha {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        let c = &mut self.cfg;
        match key {
            "max_signals_per_day" => self.max_signals_per_day = whole(key, v)? as u32,
            "h4_premium_block" => c.h4_premium_block = v,
            "h4_discount_block" => c.h4_discount_block = v,
            "m15_buy_max_pct" => c.m15_buy_max_pct = v,
            "m15_sell_min_pct" => c.m15_sell_min_pct = v,
            "opposing_ratio_max" => c.opposing_ratio_max = v,
            "mss_min_confirmations" => c.mss_min_confirmations = whole(key, v)?,
            "session_start_hour" => c.london_ny_start = whole(key, v)? as i64,
            _ => return Err(format!("{key}: not a tuning parameter of TRADING_SASHA")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let cfg = self.cfg;
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        let j = v.j;
        let bars = &v.m15.bars;
        let price = bars.close[j];
        let hour = bars.t[j].rem_euclid(86_400) / 3600;
        let in_session = match cfg.session {
            Session::All => true,
            Session::NewYork => (15..23).contains(&hour),
            Session::LondonNewYork => (cfg.london_ny_start..23).contains(&hour),
        };
        if !in_session {
            return Signal::hold_at(0.0, price);
        }
        // `indicators["atr"]`, the M15 atr column, defined after the warm-up.
        let atr = v.m15.atr[j];
        assert!(atr > 0.0, "the warm-up keeps the M15 atr defined and positive");
        // The H4 window holds closed bars only: `_safe_filter_by_time` keeps them all.
        assert!(h4.len() >= 20, "missing_runtime_inputs keeps the H4 window at 499 bars");
        let Some(side) = h4_bias(h4, price, &cfg) else { return Signal::hold_at(0.0, price) };

        let s = j.saturating_sub(50);
        let r = s..j + 1;
        let Some((confluence, sl_zones, tp_zones)) = m15_structure(
            side,
            &bars.open[r.clone()],
            &bars.high[r.clone()],
            &bars.low[r.clone()],
            &bars.close[r],
            price,
            atr,
            &cfg,
        ) else {
            return Signal::hold_at(0.0, price);
        };
        if !m5_confirm(side, m5, cfg.mss_min_confirmations) {
            return Signal::hold_at(0.0, price);
        }

        // `_calc_sl`
        let buffer = atr * cfg.buffer_pct;
        let min_sl_dist = cfg.min_sl_pips * cfg.pip;
        let sl = match side {
            Side::Buy => {
                let below = sl_zones.iter().copied().filter(|&z| z < price);
                let best = below.fold(None, |m: Option<f64>, z| Some(m.map_or(z, |m| pyfloat::max(m, z))));
                let mut sl = best.map_or(price - atr * 1.5, |b| b - buffer);
                if (price - sl).abs() < min_sl_dist {
                    sl = price - min_sl_dist;
                }
                if sl >= price {
                    sl = price - min_sl_dist;
                }
                sl
            }
            Side::Sell => {
                let above = sl_zones.iter().copied().filter(|&z| z > price);
                let best = above.fold(None, |m: Option<f64>, z| Some(m.map_or(z, |m| pyfloat::min(m, z))));
                let mut sl = best.map_or(price + atr * 1.5, |b| b + buffer);
                if (sl - price).abs() < min_sl_dist {
                    sl = price + min_sl_dist;
                }
                if sl <= price {
                    sl = price + min_sl_dist;
                }
                sl
            }
        };
        let sl_dist = (price - sl).abs();
        let sl_pips = if cfg.pip > 0.0 { sl_dist / cfg.pip } else { 0.0 };
        if sl_pips < cfg.min_sl_pips {
            return Signal::hold_at(0.0, price);
        }
        // `_calc_tp`
        let (min_tp_dist, max_tp_dist) = ((price - sl).abs() * cfg.min_rr, (price - sl).abs() * cfg.max_rr);
        let tp = match side {
            Side::Buy => {
                let (lo, hi) = (price + min_tp_dist, price + max_tp_dist);
                let inside = tp_zones.iter().copied().filter(|&z| lo <= z && z <= hi);
                inside.fold(None, |m: Option<f64>, z| Some(m.map_or(z, |m| pyfloat::min(m, z)))).unwrap_or(price + min_tp_dist)
            }
            Side::Sell => {
                let (hi, lo) = (price - min_tp_dist, price - max_tp_dist);
                let inside = tp_zones.iter().copied().filter(|&z| lo <= z && z <= hi);
                inside.fold(None, |m: Option<f64>, z| Some(m.map_or(z, |m| pyfloat::max(m, z)))).unwrap_or(price - min_tp_dist)
            }
        };
        let rr = if sl_dist > 0.0 { (tp - price).abs() / sl_dist } else { 0.0 };
        if rr < cfg.min_rr {
            return Signal::hold_at(0.0, price);
        }
        let confidence = (40 + confluence * 12).min(90) as f64;

        let day = clock::server_day(bars.t[j]);
        if self.daily.count(day) >= self.max_signals_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal {
            entry: Some(price),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 6)),
            take_profit: Some(pyfloat::round(tp, 6)),
        }
    }
}

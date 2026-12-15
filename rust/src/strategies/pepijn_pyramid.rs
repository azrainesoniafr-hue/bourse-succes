//! PEPIJN_PYRAMID (H4 break of structure, H1 fair value gap or order block, M5 change of character):
//! backend/strategies/implementations/pepijn_pyramid_strategy.py, line for line, with BaseStrategy's daily cap.

use super::{whole, juan_swing_fib::swing_indices, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

const MIN_CONFIDENCE: f64 = 58.0;
/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;

/// `_detect_bos_h4`: the last H4 close beyond the latest 4-bar swing of the last 50 bars: (side, swing level).
fn h4_break(h4: &Window, swing_lb: usize) -> Option<(Side, f64)> {
    let k = h4.len().saturating_sub(50);
    let (h, l) = (&h4.high()[k..], &h4.low()[k..]);
    let close = *h4.close().last().unwrap();
    let (highs, lows) = swing_indices(h, l, swing_lb);
    if let Some(&i) = highs.last() {
        if close > h[i] {
            return Some((Side::Buy, h[i]));
        }
    }
    if let Some(&i) = lows.last() {
        if close < l[i] {
            return Some((Side::Sell, l[i]));
        }
    }
    None
}

/// `_find_fvg`: the most recent 3-bar gap of the last 30 H1 bars: (low, high, mid).
fn fair_value_gap(h1: &Window, side: Side, lookback: usize) -> Option<(f64, f64, f64)> {
    let (h, l) = (h1.high(), h1.low());
    let end = h.len() - 1;
    for i in (2.max(end.saturating_sub(lookback)) + 1..=end).rev() {
        match side {
            Side::Buy if h[i - 2] < l[i] => return Some((h[i - 2], l[i], (h[i - 2] + l[i]) / 2.0)),
            Side::Sell if l[i - 2] > h[i] => return Some((h[i], l[i - 2], (l[i - 2] + h[i]) / 2.0)),
            _ => {}
        }
    }
    None
}

/// `_find_ob`: the most recent opposite candle followed by a close beyond it, last 30 H1 bars: (low, high, mid).
fn order_block(h1: &Window, side: Side, lookback: usize) -> Option<(f64, f64, f64)> {
    let (o, h, l, c) = (h1.open(), h1.high(), h1.low(), h1.close());
    let end = c.len() - 1;
    for i in (1.max(end.saturating_sub(lookback)) + 1..end).rev() {
        let hit = match side {
            Side::Buy => c[i] < o[i] && c[i + 1] > c[i],
            Side::Sell => c[i] > o[i] && c[i + 1] < c[i],
        };
        if hit {
            return Some((l[i], h[i], (h[i] + l[i]) / 2.0));
        }
    }
    None
}

/// The constants and the literals tune_params.json names are fields: the lab's tuning sets them.
pub struct PepijnPyramid {
    daily: Daily,
    min_confidence: f64,
    session_start_min: i64,
    h4_bos_swing_lb: usize,
    zone_lookback: usize,
    sl_atr_buffer: f64,
    tp_atr_beyond_bos: f64,
    rr_floor: f64,
    fallback_rr: f64,
}

impl Default for PepijnPyramid {
    fn default() -> Self {
        PepijnPyramid {
            daily: Daily::default(),
            min_confidence: MIN_CONFIDENCE,
            session_start_min: 615,
            h4_bos_swing_lb: 4,
            zone_lookback: 30,
            sl_atr_buffer: 0.2,
            tp_atr_beyond_bos: 2.0,
            rr_floor: 1.5,
            fallback_rr: 2.5,
        }
    }
}

impl Strategy for PepijnPyramid {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::H1, Tf::M5]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "session_start_min" => self.session_start_min = whole(key, v)? as i64,
            "h4_bos_swing_lb" => self.h4_bos_swing_lb = whole(key, v)?,
            "zone_lookback" => self.zone_lookback = whole(key, v)?,
            "sl_atr_buffer" => self.sl_atr_buffer = v,
            "tp_atr_beyond_bos" => self.tp_atr_beyond_bos = v,
            "rr_floor" => self.rr_floor = v,
            "fallback_rr" => self.fallback_rr = v,
            _ => return Err(format!("{key}: not a tuning parameter of PEPIJN_PYRAMID")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (h4, h1, m5) = (&v.frames[0], &v.frames[1], &v.frames[2]);
        assert!(h4.len() >= 20 && h1.len() >= 20 && m5.len() >= 20, "missing_runtime_inputs keeps windows full");
        let t = v.m15.bars.t[v.j];
        let minutes = t.rem_euclid(86_400) / 60;
        if !((self.session_start_min..1140).contains(&minutes) || (1005..1380).contains(&minutes)) {
            return Signal::hold(0.0);
        }

        let Some((side, level)) = h4_break(h4, self.h4_bos_swing_lb) else { return Signal::hold(0.0) };

        let current_price = v.m15.bars.close[v.j];
        let (fvg, ob) = (fair_value_gap(h1, side, self.zone_lookback), order_block(h1, side, self.zone_lookback));
        let inside = |z: &Option<(f64, f64, f64)>| z.filter(|&(lo, hi, _)| lo <= current_price && current_price <= hi);
        // (zone, a limit order: price not inside it)
        let (zone, limit) = match (inside(&fvg).or(inside(&ob)), fvg.or(ob)) {
            (Some(z), _) => (z, false),
            (None, Some(z)) => (z, true),
            (None, None) => return Signal::hold(15.0),
        };

        // M5 change of character: last close beyond the mean of the first 10 of the last 20 closes.
        let c5 = &m5.close()[m5.len() - 20..];
        let half1 = pairwise_sum(&c5[..10]) / 10.0;
        let choch = match side {
            Side::Buy => c5[19] > half1 * 1.001,
            Side::Sell => c5[19] < half1 * 0.999,
        };

        // `_atr(df)` on the M15 prefix is the loader's atr column at j.
        let atr = v.m15.atr[v.j];
        assert!(!atr.is_nan(), "the warm-up keeps the M15 atr defined");
        let entry = zone.2;
        let k = m5.len() - 20;
        let (mh, ml) = (&m5.high()[k..], &m5.low()[k..]);
        let (swing_h, swing_l) = swing_indices(mh, ml, 3);
        let (mut sl, mut tp) = match side {
            Side::Buy => (
                swing_l.last().map_or(entry - atr * 1.5, |&i| ml[i] - atr * self.sl_atr_buffer),
                level + atr * self.tp_atr_beyond_bos,
            ),
            Side::Sell => (
                swing_h.last().map_or(entry + atr * 1.5, |&i| mh[i] + atr * self.sl_atr_buffer),
                level - atr * self.tp_atr_beyond_bos,
            ),
        };
        let mut sl_dist = (entry - sl).abs();
        if sl_dist < 1e-9 {
            sl_dist = atr;
            sl = match side {
                Side::Buy => entry - sl_dist,
                Side::Sell => entry + sl_dist,
            };
        }
        let mut rr = (tp - entry).abs() / sl_dist;
        if rr < self.rr_floor {
            tp = match side {
                Side::Buy => entry + sl_dist * self.fallback_rr,
                Side::Sell => entry - sl_dist * self.fallback_rr,
            };
            rr = self.fallback_rr;
        }
        // Python adds the float term before the last 5: kept in that order.
        let confidence = 50.0 + if choch { 15.0 } else { 3.0 } + if limit { 5.0 } else { 10.0 };
        let confidence = confidence + pyfloat::min(rr * 3.0, 15.0) + 5.0;
        let confidence = pyfloat::round(pyfloat::min(confidence, 95.0), 1);

        let geometry_ok = |entry: f64| match side {
            Side::Buy => sl < entry && entry < tp,
            Side::Sell => tp < entry && entry < sl,
        };
        if !geometry_ok(entry) || confidence < self.min_confidence || !geometry_ok(current_price) {
            return Signal::hold(confidence);
        }

        let day = clock::server_day(t);
        if self.daily.count(day) >= MAX_SIGNALS_PER_DAY {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal { entry: Some(v.m15.bars.close[v.j]), side: Some(side), confidence, stop_loss: Some(sl), take_profit: Some(tp) }
    }
}

//! VOLUME_PROFILE (rejection at the value area's edge, target the point of control):
//! backend/strategies/implementations/volume_profile_strategy.py, line for line.

use super::{rsi::h4_trend, Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::pairwise_sum;
use crate::pyfloat;

const MAX_DAILY: u32 = 2;
const MIN_CONFIDENCE: f64 = 65.0;
const VP_LOOKBACK: usize = 100;
const MIN_RR: f64 = 2.0;
const BUCKETS: usize = 40;

/// `SYMBOL_CONFIGS` / `_DEFAULT_CFG`: (pip, min_sl_pips); min_rr is 2.0 everywhere.
fn cfg(sym: &str) -> (f64, f64) {
    match sym {
        "EURUSD" | "AUDUSD" | "NZDUSD" => (0.0001, 10.0),
        "GBPUSD" => (0.0001, 12.0),
        "USDJPY" => (0.01, 10.0),
        "GBPJPY" => (0.01, 18.0),
        "EURJPY" => (0.01, 12.0),
        "XAUUSD" => (0.1, 20.0),
        "XAGUSD" => (0.01, 15.0),
        "US30.CASH" | "US30" => (1.0, 30.0),
        "US100.CASH" | "US100" => (1.0, 25.0),
        "BTCUSD" => (1.0, 200.0),
        _ => (0.0001, 10.0),
    }
}

/// `_compute_volume_profile` on the last 100 bars up to j: (poc, vah, val). Volume is the bars' tick volume.
fn volume_profile(v: &View) -> Option<(f64, f64, f64)> {
    let b = &v.m15.bars;
    let n = VP_LOOKBACK.min(v.j + 1);
    if n < 20 {
        return None;
    }
    let rows = v.j + 1 - n..v.j + 1;
    let (highs, lows, vols) = (&b.high[rows.clone()], &b.low[rows.clone()], &b.volume[rows]);
    let price_high = highs.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let price_low = lows.iter().copied().fold(f64::INFINITY, f64::min);
    let price_range = price_high - price_low;
    if price_range <= 0.0 {
        return None;
    }

    let bucket_width = price_range / BUCKETS as f64;
    // np.linspace(low, high, 40): i * step + low, the last one set to high.
    let step = (price_high - price_low) / (BUCKETS - 1) as f64;
    let mut prices: Vec<f64> = (0..BUCKETS).map(|i| i as f64 * step + price_low).collect();
    prices[BUCKETS - 1] = price_high;

    let bucket = |p: f64| (((p - price_low) / bucket_width) as i64).clamp(0, BUCKETS as i64 - 1) as usize;
    let mut buckets = [0.0f64; BUCKETS];
    for k in 0..highs.len() {
        let (lo, hi) = (bucket(lows[k]), bucket(highs[k]));
        let per_bucket = pyfloat::max(vols[k], 0.01) / (hi - lo + 1) as f64; // hi >= lo: high >= low
        for x in &mut buckets[lo..=hi] {
            *x += per_bucket;
        }
    }

    // np.argmax: the first maximum.
    let poc_idx = (0..BUCKETS).fold(0, |best, i| if buckets[i] > buckets[best] { i } else { best });
    let total = pairwise_sum(&buckets);
    if total <= 0.0 {
        return None;
    }
    // Value area: 70 % of the volume, grown from the POC towards the heavier neighbour.
    let target = total * 0.70;
    let mut current = buckets[poc_idx];
    let (mut va_lo, mut va_hi) = (poc_idx, poc_idx);
    while current < target && (va_lo > 0 || va_hi < BUCKETS - 1) {
        let below = if va_lo > 0 { buckets[va_lo - 1] } else { 0.0 };
        let above = if va_hi < BUCKETS - 1 { buckets[va_hi + 1] } else { 0.0 };
        if below >= above && va_lo > 0 {
            va_lo -= 1;
            current += below;
        } else if va_hi < BUCKETS - 1 {
            va_hi += 1;
            current += above;
        } else {
            break;
        }
    }
    Some((prices[poc_idx], prices[va_hi], prices[va_lo]))
}

/// `_rejection_candle`: a wick at least 1.5 bodies long and a close in the trade's direction.
fn rejection_candle(o: f64, h: f64, l: f64, c: f64, side: Side) -> bool {
    let rng = h - l;
    if rng < 1e-10 {
        return false;
    }
    let mut body = (c - o).abs();
    if body < 1e-10 {
        body = rng * 0.05;
    }
    match side {
        Side::Buy => (o.min(c) - l) / body >= 1.5 && c > o,
        Side::Sell => (h - o.max(c)) / body >= 1.5 && c < o,
    }
}

/// Its cap is keyed on date.today() and the symbol; a simulation runs one symbol.
pub struct VolumeProfile {
    symbol: String,
    daily: Daily,
}

impl VolumeProfile {
    pub fn new(symbol: &str) -> VolumeProfile {
        VolumeProfile { symbol: symbol.to_string(), daily: Daily::default() }
    }
}

impl Strategy for VolumeProfile {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (pip, min_sl_pips) = cfg(&self.symbol.to_uppercase().replace(' ', ""));
        let j = v.j;
        if j + 1 < 30 {
            return Signal::hold(0.0);
        }
        if !(8..21).contains(&clock::hour(v.m15.bars.t[j])) {
            return Signal::hold(0.0);
        }
        if self.daily.count(v.today) >= MAX_DAILY {
            return Signal::hold(0.0);
        }

        let Some((poc, vah, val)) = volume_profile(v) else { return Signal::hold(0.0) };
        if vah - val < 1e-10 {
            return Signal::hold(0.0);
        }
        let b = &v.m15.bars;
        let atr = v.m15.atr[j]; // the loader's column, set long before bar 50
        let entry = b.close[j];
        let near_tol = atr * 0.5;

        let near_val = (entry - val).abs() <= near_tol || b.low[j] <= val + near_tol;
        let near_vah = (entry - vah).abs() <= near_tol || b.high[j] >= vah - near_tol;
        let side = if near_val && entry < poc {
            Side::Buy
        } else if near_vah && entry > poc {
            Side::Sell
        } else {
            return Signal::hold(10.0);
        };

        let mut confidence = 52.0;
        confidence += if rejection_candle(b.open[j], b.high[j], b.low[j], entry, side) { 15.0 } else { -5.0 };
        match (h4_trend(v.frames[0].close()), side) {
            (1, Side::Buy) | (-1, Side::Sell) => confidence += 12.0,
            (0, _) => confidence += 3.0,
            _ => return Signal::hold(confidence), // no counter-trend trade
        }
        if confidence < MIN_CONFIDENCE {
            return Signal::hold(confidence);
        }

        let min_sl = min_sl_pips * pip;
        let (sl, sl_dist, tp) = match side {
            Side::Buy => {
                let sl = val - pyfloat::max(atr * 1.5, min_sl);
                let d = (entry - sl).abs();
                let tp = if (poc - entry).abs() / d >= MIN_RR {
                    poc
                } else if (vah - entry).abs() / d >= MIN_RR {
                    vah
                } else {
                    entry + d * MIN_RR
                };
                (sl, d, tp)
            }
            Side::Sell => {
                let sl = vah + pyfloat::max(atr * 1.5, min_sl);
                let d = (sl - entry).abs();
                let tp = if (entry - poc).abs() / d >= MIN_RR {
                    poc
                } else if (entry - val).abs() / d >= MIN_RR {
                    val
                } else {
                    entry - d * MIN_RR
                };
                (sl, d, tp)
            }
        };
        // Python raises on d == 0 (no signal, no count); the check below holds then too.
        let geometry_ok = match side {
            Side::Buy => sl < entry && entry < tp,
            Side::Sell => tp < entry && entry < sl,
        };
        if sl_dist < min_sl || !geometry_ok {
            return Signal::hold(confidence);
        }

        self.daily.increment(v.today);
        Signal {
            entry: Some(v.m15.bars.close[v.j]),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 6)),
            take_profit: Some(pyfloat::round(tp, 6)),
        }
    }
}

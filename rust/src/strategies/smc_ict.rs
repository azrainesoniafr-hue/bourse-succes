//! SMC_ICT_LIQUIDITY and its three variants: backend/strategies/implementations/smc_ict_strategy.py, which hands
//! the bar to backend/smc_ict_liquidity_strategy.py (`get_signal`, `calculate_sl_tp`), built on FTMO_SMC_ICT_BEST.py
//! (`calculate_indicators`, `analyze_signal`, `check_m5_confirmation`), line for line, as the validator runs them:
//! SMC columns computed once on the whole frames (`_ensure_smc_columns`), the M15 structure of the last 5 bars
//! recomputed from the swings known at t-5 (`_smc_prefix_tail_fix`), BaseStrategy's daily cap.
//! Live (`View::live`) takes get_signal's other branch: `calculate_indicators` on live's windows at every bar, the
//! M15 swings found on the window itself, no tail fix.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;
use crate::indicators::pairwise_sum;
use chrono::Datelike;

/// MAX_SIGNALS_PER_DAY: `_with_daily_cap`, per symbol on the bar's own date.
const MAX_SIGNALS_PER_DAY: u32 = 3;
/// `calculate_sl_tp`'s ceiling on the reward to risk.
const MAX_RR: f64 = 6.0;

const fn hours(list: &[u32]) -> u32 {
    let (mut mask, mut k) = (0, 0);
    while k < list.len() {
        mask |= 1 << list[k];
        k += 1;
    }
    mask
}
const ALL: u32 = (1 << 24) - 1;
const US100_HOURS: u32 = hours(&[4, 7, 10, 11, 12, 14, 16, 17, 18, 20]);

/// One direction of a `SYMBOL_CONFIGS` entry: its hours as a bit mask (0 when disabled) and its minimum score.
/// Every config allows all five premium/discount zones and has no bad zone, so the zone check never refuses.
#[derive(Clone, Copy)]
struct Dir {
    hours: u32,
    min_score: i32,
}

#[derive(Clone, Copy)]
struct Cfg {
    sl_buffer: f64,
    rr_ratio: f64,
    buy: Dir,
    sell: Dir,
}

const fn cfg(sl_buffer: f64, rr_ratio: f64, buy: (u32, i32), sell: (u32, i32)) -> Cfg {
    Cfg {
        sl_buffer,
        rr_ratio,
        buy: Dir { hours: buy.0, min_score: buy.1 },
        sell: Dir { hours: sell.0, min_score: sell.1 },
    }
}

/// FTMO_SMC_ICT_BEST.SYMBOL_CONFIGS, keyed like `get_signal` (".cash" dropped). Other symbols: HOLD.
fn config(symbol_key: &str) -> Option<Cfg> {
    Some(match symbol_key {
        "XAUUSD" | "GBPJPY" | "GBPUSD" => cfg(0.15, 2.0, (ALL, 6), (ALL, 6)),
        "EURJPY" => cfg(0.15, 2.0, (ALL, 8), (ALL, 8)),
        "US100" => cfg(0.2, 1.8, (US100_HOURS, 6), (US100_HOURS, 6)),
        "US500" => cfg(0.2, 1.8, (hours(&[8, 9, 10, 11, 15, 16]), 6), (0, 99)),
        "EURUSD" | "USDJPY" | "XAGUSD" => cfg(0.2, 1.8, (ALL, 6), (ALL, 6)),
        _ => return None,
    })
}

/// `calculate_indicators`' swings on the whole M15 frame: a high (low) equal to the max (min) of the 11 bars
/// centred on it, none within 5 bars of either end.
struct Swings {
    len: usize,
    sh_pos: Vec<usize>,
    sh_px: Vec<f64>,
    sl_pos: Vec<usize>,
    sl_px: Vec<f64>,
}

impl Swings {
    fn new(h: &[f64], l: &[f64]) -> Swings {
        let mut s = Swings { len: h.len(), sh_pos: vec![], sh_px: vec![], sl_pos: vec![], sl_px: vec![] };
        for i in 5..h.len().saturating_sub(5) {
            if h[i - 5..=i + 5].iter().all(|&v| v <= h[i]) {
                s.sh_pos.push(i);
                s.sh_px.push(h[i]);
            }
            if l[i - 5..=i + 5].iter().all(|&v| v >= l[i]) {
                s.sl_pos.push(i);
                s.sl_px.push(l[i]);
            }
        }
        s
    }
}

/// Python's `seq[max(0, p - 30):p]`.
fn last30(seq: &[f64], p: usize) -> &[f64] {
    let end = p.min(seq.len());
    &seq[p.saturating_sub(30).min(end)..end]
}

/// Whether bos_bullish, bos_bearish, choch_bullish, choch_bearish fire on one of M15 rows j-4..=j
/// (`analyze_signal` reads `.iloc[-5:]`). `frozen`: `_smc_prefix_tail_fix`, the swings confirmed at j-5; otherwise
/// the columns of the whole frame, whose swings within 5 bars of j were found with the bars after j.
fn structure(s: &Swings, c: &[f64], j: usize, frozen: bool) -> [bool; 4] {
    let mut out = [false; 4];
    for p in j.saturating_sub(4)..=j {
        // BOS: the last swing at or before the limit (inclusive ffill).
        let limit = if frozen { j.saturating_sub(5) } else { p };
        let k = s.sh_pos.partition_point(|&x| x <= limit);
        let m = s.sl_pos.partition_point(|&x| x <= limit);
        let lsh = if k > 0 { s.sh_px[k - 1] } else { f64::NAN };
        let lsl = if m > 0 { s.sl_px[m - 1] } else { f64::NAN };
        let (cp, prev) = (c[p], if p > 0 { c[p - 1] } else { f64::NAN });
        if p >= 5 && cp > lsh && prev <= lsh {
            out[0] = true;
        }
        if p >= 5 && cp < lsl && prev >= lsl {
            out[1] = true;
        }
        // CHoCH, historical quirk kept: a slice of the swing LIST at bar positions p-30..p, not 30 bars.
        if p >= 15 {
            let (sh, sl) = if frozen { (&s.sh_px[..k], &s.sl_px[..m]) } else { (&s.sh_px[..], &s.sl_px[..]) };
            let (rh, rl) = (last30(sh, p), last30(sl, p));
            if rh.len() >= 3 && rl.len() >= 3 {
                let (rh1, rh3) = (rh[rh.len() - 1], rh[rh.len() - 3]);
                let (rl1, rl3) = (rl[rl.len() - 1], rl[rl.len() - 3]);
                if (rh1 < rh3 || rl1 < rl3) && cp > rh1 && prev <= rh1 {
                    out[2] = true;
                }
                if (rh1 > rh3 || rl1 > rl3) && cp < rl1 && prev >= rl1 {
                    out[3] = true;
                }
            }
        }
    }
    out
}

fn max_of(v: &[f64]) -> f64 {
    v.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}
fn min_of(v: &[f64]) -> f64 {
    v.iter().copied().fold(f64::INFINITY, f64::min)
}

/// `Series.nsmallest(k).mean()` (`largest`: `nlargest`): the k values sorted, summed in that order.
fn extreme_mean(v: &[f64], k: usize, largest: bool) -> f64 {
    let mut s = v.to_vec();
    s.sort_by(|a, b| if largest { b.total_cmp(a) } else { a.total_cmp(b) });
    s.truncate(k);
    pairwise_sum(&s) / s.len() as f64
}

/// The rows `get_signal` keeps of a validator window: bars opened before the M15 bar, the last 30.
fn before(w: &Window, t: i64) -> (usize, usize) {
    let end = w.start + w.frame.bars.t[w.start..w.end].partition_point(|&x| x < t);
    (end.saturating_sub(30).max(w.start), end)
}

#[derive(Clone, Copy, PartialEq)]
enum PriceAction {
    BearishStrong,
    BullishStrong,
    Neutral,
}

pub struct SmcIct {
    symbol_key: String,
    /// The tail fix looks its swings up under the symbol without ".cash", the validator stores them under the full
    /// name: US100.cash and US500.cash never get it (Python bug, kept).
    tail_fix: bool,
    min_confidence: f64,
    swings: Option<(*const f64, Swings)>,
    daily: Daily,
    /// The lab's tuning sets these (min_confidence too): the daily cap and the fallback stop's share of price.
    max_signals_per_day: u32,
    fallback_sl_pct: f64,
    /// numpy_levels of the last signal: calculate_sl_tp's stop is a pandas mean, its target a pandas level or a
    /// sum with one; the 1 % fallback and `entry + 3 ATR` left as is are floats (the validator's ATR is a float).
    levels_np: (bool, bool),
}

impl SmcIct {
    /// `min_confidence`: 40 for SMC_ICT_LIQUIDITY and SMC_ICT, 35 for SMC_ICT_BOOST, 50 for SMC_ICT_BEST.
    pub fn new(symbol: &str, min_confidence: f64) -> SmcIct {
        SmcIct {
            symbol_key: symbol.replace(".cash", ""),
            tail_fix: !symbol.contains(".cash"),
            min_confidence,
            swings: None,
            daily: Daily::default(),
            max_signals_per_day: MAX_SIGNALS_PER_DAY,
            fallback_sl_pct: 0.01,
            levels_np: (false, false),
        }
    }

    /// `analyze_signal`: (signal, score_bullish, score_bearish); h4 and m5 are `get_signal`'s rows.
    fn analyze_signal(
        &self,
        cfg: &Cfg,
        v: &View,
        swings: &Swings,
        frozen: bool,
        h4: (usize, usize),
        m5: (usize, usize),
    ) -> (Option<Side>, i32, i32) {
        let hold = (None, 0, 0);
        let (b, j) = (&v.m15.bars, v.j);
        if j < 50 {
            return hold;
        }
        let (t, price) = (b.t[j], b.close[j]);
        let hour = clock::hour(t);
        if clock::naive(t).weekday().num_days_from_monday() == 6 {
            return hold;
        }
        let buy_time = cfg.buy.hours >> hour & 1 == 1;
        let sell_time = cfg.sell.hours >> hour & 1 == 1;
        if !buy_time && !sell_time {
            return hold;
        }
        let (mut buy, mut sell) = (0i32, 0i32);

        // H4: `.iloc[-21:-1]` of the bars kept, the last of them dropped as if it were still forming.
        let hf = v.frames[0].frame;
        let (hs, he) = h4;
        if he - hs < 21 {
            return hold;
        }
        let (r0, cur) = (he - 21, he - 2);
        let hb = &hf.bars;
        let bullish = (cur - 2..=cur).filter(|&k| hb.close[k] > hb.open[k]).count();
        let bearish = 3 - bullish;
        let change_pct = (hb.close[cur] - hb.open[cur - 3]) / hb.open[cur - 3] * 100.0;
        let action = if bearish >= 2 && change_pct < -0.3 {
            sell += 5;
            PriceAction::BearishStrong
        } else if bullish >= 2 && change_pct > 0.3 {
            buy += 5;
            PriceAction::BullishStrong
        } else {
            if hf.sma20[cur] > hf.sma50[cur] {
                buy += 2;
            } else {
                sell += 2;
            }
            PriceAction::Neutral
        };
        let (hi, lo) = (max_of(&hb.high[r0..=cur]), min_of(&hb.low[r0..=cur]));
        let range = hi - lo;
        if range > 0.0 {
            let position = (price - lo) / range * 100.0;
            if position < 30.0 {
                buy += 3;
            } else if position < 50.0 {
                buy += 2;
            } else if position > 70.0 {
                sell += 3;
            } else if position > 50.0 {
                sell += 2;
            }
        }

        // M15: rows j-50..=j, columns of the whole frame.
        let (o, h, l, c) = (&b.open, &b.high, &b.low, &b.close);
        let lo15 = j.saturating_sub(50);
        let ob_bull = (lo15..=j).rev().find(|&i| i >= 3 && c[i - 2] < o[i - 2] && c[i] > h[i - 2]).map(|i| l[i - 2]);
        let ob_bear = (lo15..=j).rev().find(|&i| i >= 3 && c[i - 2] > o[i - 2] && c[i] < l[i - 2]).map(|i| h[i - 2]);
        if ob_bull.is_some_and(|ob| price <= ob * 1.003) {
            buy += 5;
        }
        if ob_bear.is_some_and(|ob| price >= ob * 0.997) {
            sell += 5;
        }
        let [bos_bull, bos_bear, choch_bull, choch_bear] = structure(swings, c, j, frozen);
        if bos_bull {
            buy += 5;
        }
        if bos_bear {
            sell += 5;
        }
        if choch_bull {
            buy += 7;
            sell -= 3;
        }
        if choch_bear {
            sell += 7;
            buy -= 3;
        }
        if v.m15.sma20[j] > v.m15.sma50[j] {
            buy += 2;
        } else {
            sell += 2;
        }
        // liq_low / liq_high: rolling 20 min / max
        if j >= 19 && price <= min_of(&l[j - 19..=j]) * 1.001 {
            buy += 4;
        }
        if j >= 19 && price >= max_of(&h[j - 19..=j]) * 0.999 {
            sell += 4;
        }

        // M5: `.iloc[-11:-1]` of the bars kept.
        let (ms, me) = m5;
        if me - ms > 10 {
            let mb = &v.frames[1].frame.bars;
            let k = me - 2;
            if mb.close[k] > mb.open[k] && mb.close[k] > mb.close[k - 1] {
                buy += 2;
            } else if mb.close[k] < mb.open[k] && mb.close[k] < mb.close[k - 1] {
                sell += 2;
            }
        }

        if (buy - sell).abs() < 3 {
            return (None, buy, sell);
        }
        let side = if buy_time && buy >= cfg.buy.min_score && buy > sell {
            if action == PriceAction::BearishStrong {
                return (None, buy, sell);
            }
            Some(Side::Buy)
        } else if sell_time && sell >= cfg.sell.min_score && sell > buy {
            if action == PriceAction::BullishStrong {
                return (None, buy, sell);
            }
            Some(Side::Sell)
        } else {
            None
        };
        (side, buy, sell)
    }

    /// `smc_ict_liquidity.calculate_sl_tp` with the bar's close as entry: (stop, target, target is a np.float64)
    /// or None when refused.
    fn sl_tp(&self, cfg: &Cfg, v: &View, side: Side, atr: f64) -> Option<(f64, f64, bool)> {
        let (b, j) = (&v.m15.bars, v.j);
        if j < 50 {
            return None;
        }
        let entry = b.close[j];
        let (recent, extended) = (j.saturating_sub(20)..=j, j.saturating_sub(100)..=j);
        // `rolling(5).max().iloc[-20:].max()` on the 101 rows: the extreme of the last 24 bars.
        let swing = j - 23..=j;
        let target_rr = cfg.rr_ratio;
        let min_rr = f64::max(1.5, target_rr * 0.8);
        let (stop, sl_distance, mut tp) = match side {
            Side::Buy => {
                let stop = extreme_mean(&b.low[recent], 3, false) - atr * cfg.sl_buffer;
                let sl_distance = entry - stop;
                if sl_distance <= 0.0 {
                    return None;
                }
                // The closest level above: liquidity of the 5 highest highs, swing high (no OB or FVG column here).
                let candidates = [extreme_mean(&b.high[extended], 5, true), max_of(&b.high[swing])];
                let tp = candidates.into_iter().filter(|&x| x > entry).fold(f64::NAN, |m, x| if m.is_nan() || x < m { x } else { m });
                (stop, sl_distance, tp)
            }
            Side::Sell => {
                let stop = extreme_mean(&b.high[recent], 3, true) + atr * cfg.sl_buffer;
                let sl_distance = stop - entry;
                if sl_distance <= 0.0 {
                    return None;
                }
                let candidates = [extreme_mean(&b.low[extended], 5, false), min_of(&b.low[swing])];
                let tp = candidates.into_iter().filter(|&x| x < entry).fold(f64::NAN, |m, x| if m.is_nan() || x > m { x } else { m });
                (stop, sl_distance, tp)
            }
        };
        let sign = if side == Side::Buy { 1.0 } else { -1.0 };
        // no level: entry + 3 ATR, a float
        let mut tp_np = !tp.is_nan();
        if tp.is_nan() {
            tp = entry + sign * atr * 3.0;
        }
        let mut rr = (tp - entry).abs() / sl_distance;
        if rr < min_rr {
            tp = entry + sign * sl_distance * target_rr;
            rr = target_rr;
            tp_np = true;
        }
        if rr > MAX_RR {
            tp = entry + sign * sl_distance * MAX_RR;
            tp_np = true;
        }
        Some((stop, tp, tp_np))
    }
}

impl Strategy for SmcIct {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn numpy_levels(&self) -> (bool, bool) {
        self.levels_np
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "min_confidence" => self.min_confidence = v,
            "max_signals_per_day" => self.max_signals_per_day = whole(key, v)? as u32,
            "fallback_sl_pct" => self.fallback_sl_pct = v,
            _ => return Err(format!("{key}: not a tuning parameter of SMC_ICT")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let (b, j) = (&v.m15.bars, v.j);
        let (t, price) = (b.t[j], b.close[j]);
        let local;
        let (swings, frozen) = if v.live.is_some() {
            local = Swings::new(&b.high[..=j], &b.low[..=j]);
            (&local, false)
        } else {
            // `_ensure_smc_columns` once per frame (the validator's precompute on the whole M15 history).
            let key = b.high.as_ptr();
            if self.swings.as_ref().is_none_or(|(k, s)| *k != key || s.len != b.len()) {
                self.swings = Some((key, Swings::new(&b.high, &b.low)));
            }
            (&self.swings.as_ref().unwrap().1, self.tail_fix)
        };

        let h4 = before(&v.frames[0], t);
        if h4.1 - h4.0 < 20 {
            return Signal::hold_at(0.0, price);
        }
        let m5 = before(&v.frames[1], t);
        let Some(cfg) = config(&self.symbol_key) else { return Signal::hold_at(0.0, price) };
        if clock::naive(t).weekday().num_days_from_monday() == 6 {
            return Signal::hold_at(0.0, price);
        }
        let (side, score_buy, score_sell) = self.analyze_signal(&cfg, v, swings, frozen, h4, m5);
        // get_signal's direction filters repeat analyze_signal's; the gold filter of XAGUSD needs htf_analysis,
        // never given; then the M5 confirmation.
        if let Some(side) = side {
            if m5.1 - m5.0 > 5 && !m5_confirmation(side, &v.frames[1], m5) {
                return Signal::hold_at(0.0, price);
            }
        }
        let confidence = (score_buy.max(score_sell) * 5).min(100) as f64;
        let Some(side) = side else { return Signal::hold_at(confidence, price) };
        if confidence < self.min_confidence {
            return Signal::hold(confidence);
        }

        // get_signal gives no stop: calculate_sl_tp with the bar's ATR, else 1 % and the symbol's reward to risk.
        let atr = if v.m15.atr[j].is_nan() { 0.0 } else { v.m15.atr[j] };
        let levels = if atr > 0.0 { self.sl_tp(&cfg, v, side, atr) } else { None };
        let (stop, target, levels_np) = match levels {
            Some((stop, target, tp_np)) => (stop, target, (true, tp_np)),
            None => {
                let sl_pct = self.fallback_sl_pct;
                let tp_pct = sl_pct * cfg.rr_ratio;
                let (stop, target) = match side {
                    Side::Buy => (price * (1.0 - sl_pct), price * (1.0 + tp_pct)),
                    Side::Sell => (price * (1.0 + sl_pct), price * (1.0 - tp_pct)),
                };
                (stop, target, (false, false))
            }
        };

        let day = clock::server_day(t);
        if self.daily.count(day) >= self.max_signals_per_day {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        self.levels_np = levels_np;
        Signal { entry: Some(price), side: Some(side), confidence, stop_loss: Some(stop), take_profit: Some(target) }
    }
}

/// `check_m5_confirmation` on `get_signal`'s M5 rows: the last closed candle in or out of the 62-79 % retracement
/// of the 20 before, with a structure shift and a strong body.
fn m5_confirmation(side: Side, w: &Window, (s, e): (usize, usize)) -> bool {
    if e - s < 21 {
        return false;
    }
    let b = &w.frame.bars;
    let (r0, last) = (e - 21, e - 2);
    let prev = last - 1;
    let mut body_sum = 0.0;
    for k in r0..=last {
        body_sum += (b.close[k] - b.open[k]).abs();
    }
    let avg_body = body_sum / 20.0;
    let last_body = (b.close[last] - b.open[last]).abs();
    if last_body < avg_body * 0.25 {
        return false;
    }
    let (hi, lo) = (max_of(&b.high[r0..=last]), min_of(&b.low[r0..=last]));
    let range = hi - lo;
    if range <= 0.0 {
        return false;
    }
    let price = b.close[last];
    let candle_range = b.high[last] - b.low[last];
    let strong_body = candle_range > 0.0 && last_body > candle_range * 0.4;
    let mid = (b.high[last] + b.low[last]) / 2.0;
    match side {
        Side::Buy => {
            let (ote_upper, ote_lower) = (hi - range * 0.62, hi - range * 0.79);
            let in_zone = ote_lower <= price && price <= ote_upper;
            let just_above = price > ote_upper && b.low[prev] <= ote_upper;
            let mss = b.low[last] > b.low[prev];
            let bullish = b.close[last] > b.open[last];
            ((in_zone || just_above) && mss && bullish && strong_body) || (bullish && mss && price > mid && strong_body)
        }
        Side::Sell => {
            let (ote_lower, ote_upper) = (lo + range * 0.62, lo + range * 0.79);
            let in_zone = ote_lower <= price && price <= ote_upper;
            let just_below = price < ote_lower && b.high[prev] >= ote_lower;
            let mss = b.high[last] < b.high[prev];
            let bearish = b.close[last] < b.open[last];
            ((in_zone || just_below) && mss && bearish && strong_body) || (bearish && mss && price < mid && strong_body)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn swings_need_five_bars_each_side_and_choch_slices_the_list() {
        let h = [1.0, 2.0, 3.0, 4.0, 5.0, 9.0, 5.0, 4.0, 3.0, 2.0, 1.0, 0.5];
        let l: Vec<f64> = h.iter().map(|x| x - 0.5).collect();
        let s = Swings::new(&h, &l);
        assert_eq!(s.sh_pos, vec![5]);
        assert!(s.sl_pos.is_empty()); // the lows' minimum sits within 5 bars of the end
        assert_eq!(last30(&[1.0, 2.0, 3.0], 100), &[] as &[f64]); // bar position past the list: empty
        assert_eq!(last30(&[1.0, 2.0, 3.0], 2), &[1.0, 2.0]);
        assert_eq!(extreme_mean(&[3.0, 1.0, 2.0, 5.0], 3, false), 2.0);
        assert_eq!(hours(&[0, 23]), 1 | 1 << 23);
    }
}

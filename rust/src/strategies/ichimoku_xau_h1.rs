//! ICHIMOKU_XAU_H1 (Tenkan/Kijun cross on the right side of the cloud, gold, H1):
//! backend/strategies/implementations/ichimoku_xau_h1_strategy.py, line for line. Its exit rule is paper's only.

use super::{whole, Daily, Side, Signal, Strategy, Tf, View, Window};
use crate::clock;

const TENKAN: usize = 9;
const KIJUN: usize = 26;
const SENKOU_B: usize = 52;
const SHIFT: usize = 26;
const RR: f64 = 20.0;
const MAX_DAILY: u32 = 3;

fn max(s: &[f64]) -> f64 {
    s.iter().copied().fold(f64::NEG_INFINITY, f64::max)
}

fn min(s: &[f64]) -> f64 {
    s.iter().copied().fold(f64::INFINITY, f64::min)
}

/// `_middle`: middle of the range of `bars` H1 bars, the last of them `back` bars before the latest one.
fn middle(h1: &Window, bars: usize, back: usize) -> f64 {
    let end = h1.len() - back;
    (max(&h1.high()[end - bars..end]) + min(&h1.low()[end - bars..end])) / 2.0
}

/// `tenkan_above_kijun` (the strategy only calls it with enough bars).
fn tenkan_above_kijun(h1: &Window, tenkan: usize, kijun: usize, back: usize) -> bool {
    middle(h1, tenkan, back) > middle(h1, kijun, back)
}

/// `exit_due(df_h1, action)`, paper's exit: Tenkan back across Kijun on the last closed H1 bar, against the position.
pub fn exit_due(high: &[f64], low: &[f64], buy: bool) -> bool {
    let n = high.len();
    if n < KIJUN {
        return false;
    }
    let mid = |bars: usize| (max(&high[n - bars..]) + min(&low[n - bars..])) / 2.0;
    (mid(TENKAN) > mid(KIJUN)) != buy
}

/// Its cap is keyed on the closing time's date and the symbol, never cleaned; asks only move forward.
/// The module constants are fields: the lab's tuning (tune_params.json) sets them; paper's exit keeps the file's.
pub struct IchimokuXauH1 {
    daily: Daily,
    tenkan: usize,
    kijun: usize,
    senkou_b: usize,
    shift: usize,
    rr: f64,
    max_daily: u32,
}

impl Default for IchimokuXauH1 {
    fn default() -> Self {
        IchimokuXauH1 {
            daily: Daily::default(),
            tenkan: TENKAN,
            kijun: KIJUN,
            senkou_b: SENKOU_B,
            shift: SHIFT,
            rr: RR,
            max_daily: MAX_DAILY,
        }
    }
}

impl Strategy for IchimokuXauH1 {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H1]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn tune(&mut self, key: &str, v: f64) -> Result<(), String> {
        match key {
            "tenkan" => self.tenkan = whole(key, v)?,
            "kijun" => self.kijun = whole(key, v)?,
            "senkou_b" => self.senkou_b = whole(key, v)?,
            "shift" => self.shift = whole(key, v)?,
            "rr" => self.rr = v,
            "max_daily" => self.max_daily = whole(key, v)? as u32,
            _ => return Err(format!("{key}: not a tuning parameter of ICHIMOKU_XAU_H1")),
        }
        Ok(())
    }

    fn analyze(&mut self, v: &View) -> Signal {
        if !v.symbol.to_uppercase().contains("XAU") {
            return Signal::hold(0.0);
        }
        let h1 = &v.frames[0];
        if h1.len() < self.senkou_b + self.shift {  // MIN_BARS
            return Signal::hold(0.0);
        }
        let closed_at = v.m15.bars.t[v.j] + 15 * clock::MINUTE;
        if h1.frame.bars.t[h1.end - 1] + 3600 != closed_at {
            return Signal::hold(0.0); // waits for the close of an H1 bar
        }
        let day = clock::naive(closed_at).date();
        if self.daily.count(day) >= self.max_daily {
            return Signal::hold(0.0);
        }
        let (tenkan, kijun, shift) = (self.tenkan, self.kijun, self.shift);
        let above = tenkan_above_kijun(h1, tenkan, kijun, 0);
        if above == tenkan_above_kijun(h1, tenkan, kijun, 1) {
            return Signal::hold(0.0);
        }
        let span_a = (middle(h1, tenkan, shift) + middle(h1, kijun, shift)) / 2.0;
        let span_b = middle(h1, self.senkou_b, shift);
        let close = h1.close();
        let (last, earlier) = (close[close.len() - 1], close[close.len() - 1 - shift]);
        let buying = above && last > crate::pyfloat::max(span_a, span_b) && last > earlier;
        if !buying && !(!above && last < crate::pyfloat::min(span_a, span_b) && last < earlier) {
            return Signal::hold(0.0);
        }
        let entry = v.m15.bars.close[v.j];
        let n = h1.len();
        let stop = if buying { min(&h1.low()[n - kijun..]) } else { max(&h1.high()[n - kijun..]) };
        let risk = if buying { entry - stop } else { stop - entry };
        if !(risk > 0.0) {
            return Signal::hold(0.0);
        }
        self.daily.increment(day);
        Signal {
            entry: Some(entry),
            side: Some(if buying { Side::Buy } else { Side::Sell }),
            confidence: 60.0,
            stop_loss: Some(stop),
            take_profit: Some(if buying { entry + self.rr * risk } else { entry - self.rr * risk }),
        }
    }
}

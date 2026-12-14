//! TREND_RSI_PULLBACK (16-bar M15 breakout in the H4 trend):
//! backend/strategies/implementations/trend_rsi_pullback_strategy.py, line for line.

use super::{Daily, Side, Signal, Strategy, Tf, View};
use crate::clock;
use crate::indicators::{com_from_span, ewm_mean};
use crate::pyfloat;

const MAX_DAILY: u32 = 3;
const BREAKOUT_BARS: usize = 16;
const SL_ATR: f64 = 1.5;
const TP_ATR: f64 = 3.0;
const MIN_CONFIDENCE: f64 = 62.0;

/// `_SYMBOL_PIP` of the module.
fn symbol_pip(sym: &str) -> f64 {
    match sym {
        "EURUSD" | "GBPUSD" | "AUDUSD" | "NZDUSD" => 0.0001,
        "USDJPY" | "GBPJPY" | "EURJPY" => 0.01,
        "XAUUSD" => 0.1,
        "XAGUSD" => 0.01,
        "US30.CASH" | "US30" | "US100.CASH" | "US100" | "US500.CASH" | "US500" | "BTCUSD" => 1.0,
        _ => 0.0001,
    }
}

/// `_MIN_SL_PIPS` of the module.
fn min_sl_pips(sym: &str) -> f64 {
    match sym {
        "EURUSD" | "AUDUSD" | "NZDUSD" | "USDJPY" => 8.0,
        "GBPUSD" | "EURJPY" | "XAGUSD" | "US500.CASH" | "US500" => 10.0,
        "GBPJPY" | "XAUUSD" | "US100.CASH" | "US100" => 15.0,
        "US30.CASH" | "US30" => 20.0,
        "BTCUSD" => 100.0,
        _ => 8.0,
    }
}

/// `_h4_trend`: close against EMA50 (0.03 % bands) and EMA50 against its value 5 bars back.
fn h4_trend(close: &[f64]) -> i8 {
    if close.len() < 60 {
        return 0;
    }
    let ema50 = ewm_mean(close, com_from_span(50.0));
    let n = ema50.len();
    let (price, now, old) = (close[n - 1], ema50[n - 1], ema50[n - 6]);
    if price > now * 1.0003 && now > old {
        1
    } else if price < now * 0.9997 && now < old {
        -1
    } else {
        0
    }
}

pub struct TrendRsiPullback {
    symbol: String,
    daily: Daily,
}

impl TrendRsiPullback {
    pub fn new(symbol: &str) -> TrendRsiPullback {
        TrendRsiPullback { symbol: symbol.to_string(), daily: Daily::default() }
    }
}

impl Strategy for TrendRsiPullback {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4]
    }

    fn reset_daily_state(&mut self) {
        self.daily.reset();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let sym = self.symbol.to_uppercase().replace(' ', "");
        let j = v.j;
        if j + 1 < BREAKOUT_BARS + 5 {
            return Signal::hold(0.0);
        }
        let t = v.m15.bars.t[j];
        if !(7..20).contains(&clock::hour(t)) {
            return Signal::hold(0.0);
        }
        // Its cap is keyed on the bar's own date (server clock), not on date.today().
        let day = clock::server_day(t);
        if self.daily.count(day) >= MAX_DAILY {
            return Signal::hold(0.0);
        }

        // The loader's atr and rsi columns (through `indicators`), both set long before bar 50 where asking starts;
        // the module's fallbacks are not reached.
        let atr = v.m15.atr[j];
        if atr < 1e-10 {
            return Signal::hold(0.0);
        }
        let rsi = v.m15.rsi[j];
        assert!(!atr.is_nan() && !rsi.is_nan(), "loader columns are set from bar 13 on");

        let b = &v.m15.bars;
        let (o, h, l, c) = (b.open[j], b.high[j], b.low[j], b.close[j]);
        let bar_range = h - l;
        let prev = j - BREAKOUT_BARS..j;
        let range_high = b.high[prev.clone()].iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let range_low = b.low[prev].iter().copied().fold(f64::INFINITY, f64::min);

        let body_ok = |body: f64| if bar_range > 1e-10 { body / bar_range > 0.20 } else { false };
        let (side, confidence) = match h4_trend(v.frames[0].close()) {
            1 => {
                if c <= range_high || rsi >= 70.0 || !(c > o) || !body_ok(c - o) {
                    return Signal::hold(0.0);
                }
                let breakout = (c - range_high) / atr;
                let rsi_room = (70.0 - rsi) / 10.0;
                (Side::Buy, 65.0 + pyfloat::min(breakout * 8.0, 10.0) + pyfloat::min(rsi_room * 3.0, 8.0))
            }
            -1 => {
                if c >= range_low || rsi <= 30.0 || !(c < o) || !body_ok(o - c) {
                    return Signal::hold(0.0);
                }
                let breakout = (range_low - c) / atr;
                let rsi_room = (rsi - 30.0) / 10.0;
                (Side::Sell, 65.0 + pyfloat::min(breakout * 8.0, 10.0) + pyfloat::min(rsi_room * 3.0, 8.0))
            }
            _ => return Signal::hold(0.0),
        };

        let confidence = pyfloat::round(pyfloat::min(pyfloat::max(confidence, 0.0), 100.0), 1);
        if confidence < MIN_CONFIDENCE {
            return Signal::hold(confidence);
        }

        let min_sl = min_sl_pips(&sym) * symbol_pip(&sym);
        let sl_dist = pyfloat::max(atr * SL_ATR, min_sl);
        let tp_dist = sl_dist * TP_ATR / SL_ATR;
        let (sl, tp) = match side {
            Side::Buy => (c - sl_dist, c + tp_dist),
            Side::Sell => (c + sl_dist, c - tp_dist),
        };

        self.daily.increment(day);
        Signal {
            entry: Some(pyfloat::round(v.m15.bars.close[v.j], 6)),
            side: Some(side),
            confidence,
            stop_loss: Some(pyfloat::round(sl, 6)),
            take_profit: Some(pyfloat::round(tp, 6)),
        }
    }
}

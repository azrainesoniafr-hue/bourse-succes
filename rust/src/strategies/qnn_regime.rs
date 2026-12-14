//! QNN_REGIME (H4 random forest P(up) + EMA trend + ATR expansion, M15 QWI cross, EMA21 pullback zone, RSI 35-65,
//! M5 displacement candle): backend/strategies/implementations/qnn_regime_strategy.py as the validator runs it, with
//! its precomputed columns (`_ensure_qnn_columns`) and its batch prediction cache (`_batch_fill_pred_cache`).
//!
//! The forest is sklearn's, replayed in crate::sklearn_rf. Python quirks kept:
//! - the model is trained once, on the H4 bars before the first bar asked, and serves the whole run
//!   (`_MODEL_TTL` is 24 h of wall clock; the batch cache never misses after it);
//! - Python sums the 300 trees in thread order (n_jobs=-1), this sums them in estimator order: the probabilities
//!   can differ in the last bit, a decision only if one sits on 0.52 or 0.48 to that bit.
//!
//! Live (`View::live`): no precomputed column, every feature computed on live's windows at each bar, and the forest
//! (`_MODEL_CACHE[symbol]`) trained on the H4 window then kept 24 h of wall clock (`_MODEL_TTL`).

use super::{Side, Signal, Strategy, Tf, View, Window};
use crate::data::Bars;
use crate::indicators::{com_from_span, ewm_mean, ewm_mean_adjusted, rolling_mean, true_range};
use crate::pyfloat;
use crate::sklearn_rf::{Forest, Params};
use chrono::NaiveDate;
use std::collections::HashMap;

const MIN_RR: f64 = 2.5;
const MAX_DAILY: u32 = 1;
const RF_PROBA_MIN: f64 = 0.52;
const ATR_EXP_MIN: f64 = 1.05;
const EMA_PULL_MULT: f64 = 0.6;
const RSI_RANGE_LO: f64 = 35.0;
const RSI_RANGE_HI: f64 = 65.0;

/// `SYMBOL_CONFIGS` (exact key, else the default): (pip, min_sl_pips, spread).
fn cfg(symbol: &str) -> (f64, f64, f64) {
    match symbol {
        "EURUSD" => (0.0001, 10.0, 0.00010),
        "GBPUSD" => (0.0001, 12.0, 0.00012),
        "USDJPY" => (0.01, 10.0, 0.010),
        "GBPJPY" => (0.01, 20.0, 0.020),
        "EURJPY" => (0.01, 15.0, 0.015),
        "XAUUSD" => (0.1, 30.0, 0.30),
        "XAGUSD" => (0.01, 20.0, 0.030),
        "AUDUSD" => (0.0001, 10.0, 0.00012),
        "NZDUSD" => (0.0001, 10.0, 0.00015),
        "US30" | "US30.cash" => (1.0, 50.0, 3.0),
        "US100" | "US100.cash" => (1.0, 30.0, 2.0),
        "BTCUSD" => (1.0, 200.0, 50.0),
        _ => (0.0001, 10.0, 0.00015),
    }
}

/// `np.dot(x, w)` on 1-D float64 as the image's OpenBLAS computes it on this machine (SkylakeX kernel, checked bit
/// for bit on 3 000 windows each of 5, 9 and 21 values): 4 lanes x 4 accumulators with FMA over blocks of 16, lanes
/// folded ((a0 + a1) + a2) + a3, halves, hadd, then the rest one FMA at a time.
/// shortcut: another CPU picks another OpenBLAS kernel (Haswell, Zen) and other last bits in Python; probe it first.
fn openblas_ddot(x: &[f64], w: &[f64]) -> f64 {
    let n = x.len();
    assert!(n < 32, "the AVX-512 block of 32 is not ported");
    let n1 = n & !15;
    let mut dot = 0.0f64;
    if n1 > 0 {
        let mut acc = [[0.0f64; 4]; 4];
        for i in (0..n1).step_by(16) {
            for (k, a) in acc.iter_mut().enumerate() {
                for (l, v) in a.iter_mut().enumerate() {
                    *v = x[i + 4 * k + l].mul_add(w[i + 4 * k + l], *v);
                }
            }
        }
        let lane: Vec<f64> = (0..4).map(|l| ((acc[0][l] + acc[1][l]) + acc[2][l]) + acc[3][l]).collect();
        dot = (lane[0] + lane[2]) + (lane[1] + lane[3]);
    }
    for i in n1..n {
        dot = w[i].mul_add(x[i], dot);
    }
    dot
}

/// `_wma`: `rolling(n).apply(lambda x: np.dot(x, weights) / weights.sum(), raw=True)`; a window with NaN gives NaN.
fn wma(v: &[f64], n: usize) -> Vec<f64> {
    let w: Vec<f64> = (1..=n).map(|k| k as f64).collect();
    let wsum = (n * (n + 1) / 2) as f64;
    (0..v.len())
        .map(|i| {
            if i + 1 < n {
                return f64::NAN;
            }
            let win = &v[i + 1 - n..=i];
            if win.iter().any(|x| !x.is_finite()) {
                return f64::NAN;
            }
            openblas_ddot(win, &w) / wsum
        })
        .collect()
}

/// `_qwi`: (qwi, qwi_sig).
fn qwi(b: &Bars) -> (Vec<f64>, Vec<f64>) {
    let (wc, wo) = (wma(&b.close, 9), wma(&b.open, 9));
    let spread: Vec<f64> = wc.iter().zip(&wo).map(|(c, o)| c - o).collect();
    let (slow, fast) = (wma(&spread, 21), wma(&spread, 5));
    let line: Vec<f64> = slow.iter().zip(&fast).map(|(s, f)| s - f).collect();
    let sig = wma(&line, 5);
    (line, sig)
}

/// `ewm(com=com, min_periods=minp).mean()` (pandas' default adjust=True): NaN until minp observations.
fn ewm_min(v: &[f64], com: f64, minp: usize) -> Vec<f64> {
    let mut out = ewm_mean_adjusted(v, com);
    let mut nobs = 0;
    for (o, x) in out.iter_mut().zip(v) {
        nobs += usize::from(!x.is_nan());
        if nobs < minp {
            *o = f64::NAN;
        }
    }
    out
}

/// `_atr(df, 14)`: Wilder ewm(com=13, min_periods=14) of the true range.
fn atr14(b: &Bars) -> Vec<f64> {
    ewm_min(&true_range(&b.high, &b.low, &b.close), 13.0, 14)
}

/// `_rsi(close, 14)`: `delta.clip` keeps the first NaN, ewm(com=13, min_periods=14), zero losses as NaN.
fn rsi14(close: &[f64]) -> Vec<f64> {
    let n = close.len();
    let (mut gain, mut loss) = (vec![f64::NAN; n], vec![f64::NAN; n]);
    for i in 1..n {
        let d = close[i] - close[i - 1];
        gain[i] = if d >= 0.0 { d } else { 0.0 };
        loss[i] = -(if d <= 0.0 { d } else { 0.0 });
    }
    let (g, l) = (ewm_min(&gain, 13.0, 14), ewm_min(&loss, 13.0, 14));
    g.iter().zip(&l).map(|(&g, &l)| 100.0 - 100.0 / (1.0 + g / if l == 0.0 { f64::NAN } else { l })).collect()
}

fn ema(v: &[f64], span: f64) -> Vec<f64> {
    ewm_mean(v, com_from_span(span))
}

fn nz(x: f64) -> f64 {
    if x == 0.0 { f64::NAN } else { x }
}

/// The H4 frame's columns: the six forest features in `_QNN_FEAT_COLS` order, then the filters'.
struct H4Cols {
    feat: Vec<[f64; 6]>,
    ema21: Vec<f64>,
    ema55: Vec<f64>,
    atr: Vec<f64>,
    atr20: Vec<f64>,
}

fn h4_cols(b: &Bars) -> H4Cols {
    let c = &b.close;
    let atr = atr14(b);
    let (q, qs) = qwi(b);
    let rsi = rsi14(c);
    let (ema21, ema55) = (ema(c, 21.0), ema(c, 55.0));
    let macd: Vec<f64> = ema(c, 12.0).iter().zip(ema(c, 26.0)).map(|(f, s)| f - s).collect();
    let macdh: Vec<f64> = macd.iter().zip(ema(&macd, 9.0)).map(|(m, s)| m - s).collect();
    let atr20 = rolling_mean(&atr, 20);
    let sign = |x: f64| if x > 0.0 { 1.0 } else if x < 0.0 { -1.0 } else { x * 0.0 }; // np.sign: NaN stays NaN
    let feat = (0..c.len())
        .map(|i| {
            [
                q[i] / nz(atr[i]),
                sign(q[i] - qs[i]),
                rsi[i] / 100.0,
                (ema21[i] - ema55[i]) / nz(c[i]),
                macdh[i] / nz(atr[i]),
                atr[i] / nz(atr20[i]),
            ]
        })
        .collect();
    H4Cols { feat, ema21, ema55, atr, atr20 }
}

struct Cols {
    h4: H4Cols,
    m15_qwi: Vec<f64>,
    m15_sig: Vec<f64>,
    m15_ema21: Vec<f64>,
    m15_atr: Vec<f64>,
    m15_rsi: Vec<f64>,
    m5_atr: Vec<f64>,
}

/// Live's `_MODEL_CACHE` entry: the forest (None when the labels held one class), its accuracy, when it was fitted.
struct LiveModel {
    forest: Option<Forest>,
    acc: f64,
    trained_at: i64,
}

const MODEL_TTL: i64 = 86_400;

/// The trained forest's answers on every H4 row of the frame, and its test accuracy.
struct Regime {
    direction: Vec<i8>,
    acc: f64,
}

/// The forest `_train_or_load` fits on the first `len` H4 rows, with its test accuracy and how to read a row; None
/// under 120 usable rows, no forest when the labels hold one class.
pub fn fit(feat: &[[f64; 6]], close: &[f64], len: usize) -> Option<(Option<Forest>, f64)> {
    let mut valid: Vec<usize> = (0..len).filter(|&i| feat[i].iter().all(|v| !v.is_nan())).collect();
    valid.truncate(valid.len().saturating_sub(4)); // valid[:-4]
    if valid.len() < 120 {
        return None;
    }
    // labels: close 4 bars on, within the prefix (NaN > 0 is false)
    let label = |i: usize| u8::from(i + 4 < len && close[i + 4] / close[i] - 1.0 > 0.0);
    let split = (valid.len() as f64 * 0.80) as usize;
    let x_tr: Vec<f32> = valid[..split].iter().flat_map(|&i| row(&feat[i])).collect();
    let y_tr: Vec<u8> = valid[..split].iter().map(|&i| label(i)).collect();
    if y_tr.iter().all(|&v| v == y_tr[0]) {
        return Some((None, 0.0)); // one class: no P(up), every answer NEUTRAL
    }
    let params = Params { n_estimators: 300, max_depth: 5, min_samples_leaf: 15, max_features: 2, random_state: 42 };
    let forest = Forest::fit(&x_tr, 6, &y_tr, &params);
    let test = &valid[split..];
    let correct = test
        .iter()
        .filter(|&&i| {
            let p = forest.proba(&row(&feat[i]));
            u8::from(p[1] > p[0]) == label(i) // argmax: the first class on a tie
        })
        .count();
    Some((Some(forest), correct as f64 / test.len() as f64))
}

/// A feature row as `_validate_X_predict` hands it to the trees: float32.
pub fn row(f: &[f64; 6]) -> [f32; 6] {
    f.map(|v| v as f32)
}

/// The H4 frame's six forest features, `_QNN_FEAT_COLS` order (research/rust_port checks them).
pub fn h4_features(b: &Bars) -> Vec<[f64; 6]> {
    h4_cols(b).feat
}

/// `_predict_regime_uncached`'s direction on H4 row i, once the forest gave P(up).
fn direction_at(h4: &H4Cols, i: usize, forest: &Forest) -> i8 {
    if h4.feat[i].iter().any(|v| v.is_nan()) {
        return 0;
    }
    let p_up = forest.proba(&row(&h4.feat[i]))[1];
    let d: i8 = if p_up >= RF_PROBA_MIN {
        1
    } else if p_up <= 1.0 - RF_PROBA_MIN {
        -1
    } else {
        0
    };
    let trend = if h4.ema21[i] > h4.ema55[i] { 1 } else { -1 };
    let (now, avg) = (h4.atr[i], h4.atr20[i]);
    if trend != d || (avg > 0.0 && now / avg < ATR_EXP_MIN) {
        0
    } else {
        d
    }
}

/// `_train_or_load` then `_batch_fill_pred_cache` over the whole frame.
fn train(h4: &H4Cols, close: &[f64], len: usize) -> Option<Regime> {
    let (forest, acc) = fit(&h4.feat, close, len)?;
    let Some(forest) = forest else { return Some(Regime { direction: vec![0; h4.feat.len()], acc }) };
    let direction = (0..h4.feat.len()).map(|i| direction_at(h4, i, &forest)).collect();
    Some(Regime { direction, acc })
}

impl Cols {
    /// The columns live computes on its windows at every bar (the validator's, once on the whole frames).
    fn of(m15: &Bars, h4: &Bars, m5: &Bars) -> Cols {
        let (q, s) = qwi(m15);
        Cols {
            h4: h4_cols(h4),
            m15_qwi: q,
            m15_sig: s,
            m15_ema21: ema(&m15.close, 21.0),
            m15_atr: atr14(m15),
            m15_rsi: rsi14(&m15.close),
            m5_atr: atr14(m5),
        }
    }
}

pub struct QnnRegime {
    symbol: String,
    /// `_daily_signals`, keyed on date.today() (the bar's UTC day in a simulation) for this symbol.
    daily: HashMap<NaiveDate, u32>,
    cols: Option<Cols>,
    regime: Option<Regime>,
    /// H4 length of the last failed training: Python caches (0, 0.0) for it.
    failed_at: Option<usize>,
    live_model: Option<LiveModel>,
}

impl QnnRegime {
    pub fn new(symbol: &str) -> QnnRegime {
        QnnRegime { symbol: symbol.to_string(), daily: HashMap::new(), cols: None, regime: None, failed_at: None, live_model: None }
    }

    /// `_predict_regime` on the H4 prefix of `len` rows: (direction, accuracy).
    fn predict(&mut self, h4: &Window, len: usize) -> (i8, f64) {
        if self.regime.is_none() && self.failed_at != Some(len) {
            let cols = self.cols.as_ref().expect("columns built");
            self.regime = train(&cols.h4, &h4.frame.bars.close, len);
            if self.regime.is_none() {
                self.failed_at = Some(len);
            }
        }
        self.regime.as_ref().map_or((0, 0.0), |r| (r.direction[len - 1], r.acc))
    }

    /// Live's `_predict_regime` on the H4 window: the cached forest while under 24 h old, else one fitted on the
    /// window (a failed fit is not cached: the next bar tries again).
    fn predict_live(&mut self, h4: &H4Cols, close: &[f64], now: i64) -> (i8, f64) {
        if !self.live_model.as_ref().is_some_and(|m| now - m.trained_at < MODEL_TTL) {
            let Some((forest, acc)) = fit(&h4.feat, close, close.len()) else { return (0, 0.0) };
            self.live_model = Some(LiveModel { forest, acc, trained_at: now });
        }
        let m = self.live_model.as_ref().unwrap();
        match &m.forest {
            Some(forest) => (direction_at(h4, close.len() - 1, forest), m.acc),
            None => (0, m.acc),
        }
    }
}

impl Strategy for QnnRegime {
    fn frames(&self) -> &'static [Tf] {
        &[Tf::H4, Tf::M5]
    }

    fn whole_prefix(&self) -> bool {
        true
    }

    fn reset_daily_state(&mut self) {
        self.daily.clear();
    }

    fn analyze(&mut self, v: &View) -> Signal {
        let hold = Signal::hold(0.0);
        let j = v.j;
        if j + 1 < 60 {
            return hold;
        }
        let (h4, m5) = (&v.frames[0], &v.frames[1]);
        if h4.len() < 150 {
            return hold;
        }
        let live_cols;
        let (direction, acc, c) = if let Some(live) = v.live {
            // live's windows are whole frames: start 0, the last bar at len - 1
            assert!(h4.start == 0 && h4.end == h4.frame.bars.len() && m5.start == 0 && v.j + 1 == v.m15.bars.len());
            live_cols = Cols::of(&v.m15.bars, &h4.frame.bars, &m5.frame.bars);
            let (d, a) = self.predict_live(&live_cols.h4, &h4.frame.bars.close, live.now);
            (d, a, &live_cols)
        } else {
            if self.cols.is_none() {
                self.cols = Some(Cols::of(&v.m15.bars, &h4.frame.bars, &m5.frame.bars));
            }
            let (d, a) = self.predict(h4, h4.end);
            (d, a, self.cols.as_ref().expect("columns built"))
        };
        if direction == 0 {
            return hold;
        }
        let b = &v.m15.bars;

        // _qwi_crossover
        let (prev_above, curr_above) = (c.m15_qwi[j - 1] > c.m15_sig[j - 1], c.m15_qwi[j] > c.m15_sig[j]);
        let cross = match (prev_above, curr_above) {
            (false, true) => 1,
            (true, false) => -1,
            _ => 0,
        };
        if cross != direction {
            return hold;
        }

        // _ema_pullback_ok
        let (close, ema21, atr) = (b.close[j], c.m15_ema21[j], c.m15_atr[j]);
        if !(ema21.is_nan() || atr.is_nan() || atr <= 0.0) && (close - ema21).abs() > EMA_PULL_MULT * atr {
            return hold;
        }

        // _rsi_range_ok
        let rsi = c.m15_rsi[j];
        if !rsi.is_nan() && !(RSI_RANGE_LO <= rsi && rsi <= RSI_RANGE_HI) {
            return hold;
        }

        // _displacement_candle on the last M5 bar handed over
        if m5.len() >= 15 {
            let k = m5.end - 1;
            let atr_val = c.m5_atr[k];
            let mb = &m5.frame.bars;
            let body = (mb.close[k] - mb.open[k]).abs();
            let shown = atr_val <= 0.0
                || atr_val.is_nan()
                || (direction == 1 && mb.close[k] > mb.open[k] && body >= 0.8 * atr_val)
                || (direction == -1 && mb.close[k] < mb.open[k] && body >= 0.8 * atr_val);
            if !shown {
                return hold;
            }
        }

        let count = self.daily.get(&v.today).copied().unwrap_or(0);
        if count >= MAX_DAILY {
            return hold;
        }

        let (pip, min_sl_pips, spread) = cfg(&self.symbol);
        if atr <= 0.0 || atr.is_nan() {
            return hold;
        }
        let sl_dist = pyfloat::max(atr * 1.5, min_sl_pips * pip);
        let tp_dist = sl_dist * MIN_RR;
        let (side, sl, tp) = if direction == 1 {
            (Side::Buy, close - sl_dist - spread, close + tp_dist)
        } else {
            (Side::Sell, close + sl_dist + spread, close - tp_dist)
        };
        self.daily.insert(v.today, count + 1);
        Signal {
            entry: Some(pyfloat::round(close, 5)),
            side: Some(side),
            confidence: pyfloat::round(pyfloat::min(92.0, acc * 100.0 * 0.75 + 20.0), 1),
            stop_loss: Some(pyfloat::round(sl, 5)),
            take_profit: Some(pyfloat::round(tp, 5)),
        }
    }
}

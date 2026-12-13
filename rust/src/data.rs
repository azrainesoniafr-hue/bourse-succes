//! FTMO bars: backend/strategy_validation/data_loader.py (M1 files, resampling, the loader's indicator columns).

use crate::indicators;
use chrono::NaiveDateTime;
use flate2::read::GzDecoder;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

/// OHLCV bars; `t` is each bar's open on the server clock (seconds).
#[derive(Clone, Default)]
pub struct Bars {
    pub t: Vec<i64>,
    pub open: Vec<f64>,
    pub high: Vec<f64>,
    pub low: Vec<f64>,
    pub close: Vec<f64>,
    pub volume: Vec<f64>,
}

impl Bars {
    pub fn len(&self) -> usize {
        self.t.len()
    }

    pub fn is_empty(&self) -> bool {
        self.t.is_empty()
    }

    /// Bars stamped before `end` (the validator keeps the forward period unseen).
    pub fn before(&self, end: i64) -> Bars {
        let n = self.t.partition_point(|&x| x < end);
        Bars {
            t: self.t[..n].to_vec(),
            open: self.open[..n].to_vec(),
            high: self.high[..n].to_vec(),
            low: self.low[..n].to_vec(),
            close: self.close[..n].to_vec(),
            volume: self.volume[..n].to_vec(),
        }
    }
}

/// `_SYMBOL_ALIASES`: file names drop the ".cash" suffix.
pub fn file_symbol(symbol: &str) -> &str {
    symbol.strip_suffix(".cash").unwrap_or(symbol)
}

/// `_load_m1` + `_normalise_df`: `{dir}/m1/{SYMBOL}_M1.csv.gz`, header time,open,high,low,close,volume.
pub fn load_m1(data_dir: &Path, symbol: &str) -> Result<Bars, String> {
    let path = data_dir.join("m1").join(format!("{}_M1.csv.gz", file_symbol(symbol)));
    let file = File::open(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let reader = BufReader::with_capacity(1 << 20, GzDecoder::new(file));
    let mut bars = Bars::default();
    for (n, line) in reader.lines().enumerate() {
        let line = line.map_err(|e| format!("{}: {e}", path.display()))?;
        if n == 0 {
            if line.trim() != "time,open,high,low,close,volume" {
                return Err(format!("{}: unexpected header {line:?}", path.display()));
            }
            continue;
        }
        let mut f = line.split(',');
        let (Some(ts), Some(o), Some(h), Some(l), Some(c), Some(v), None) =
            (f.next(), f.next(), f.next(), f.next(), f.next(), f.next(), f.next())
        else {
            return Err(format!("{} line {}: {line:?}", path.display(), n + 1));
        };
        // The loader drops rows it cannot read (errors="coerce", dropna): none expected, so any is an error here.
        let t = NaiveDateTime::parse_from_str(ts.trim(), "%Y%m%d %H%M%S")
            .map_err(|e| format!("{} line {}: {e}", path.display(), n + 1))?
            .and_utc()
            .timestamp();
        let num = |s: &str| s.trim().parse::<f64>().map_err(|e| format!("{} line {}: {e}", path.display(), n + 1));
        bars.t.push(t);
        bars.open.push(num(o)?);
        bars.high.push(num(h)?);
        bars.low.push(num(l)?);
        bars.close.push(num(c)?);
        bars.volume.push(num(v)?);
    }
    // sort_index on unique, ordered stamps is a no-op; anything else would need pandas' unstable sort replayed.
    if let Some(w) = bars.t.windows(2).position(|w| w[0] >= w[1]) {
        return Err(format!("{}: stamps not strictly increasing at row {}", path.display(), w + 2));
    }
    Ok(bars)
}

/// `_resample(df_m1, rule)`: closed and labelled left, first/max/min/last/sum, empty bins dropped.
/// Bins of 15 min, 4 h or 1 day divide a day, so pandas' start_day origin lands on these same edges.
pub fn resample(m1: &Bars, secs: i64) -> Bars {
    assert!(86_400 % secs == 0, "bin must divide a day");
    let mut out = Bars::default();
    for i in 0..m1.len() {
        let bin = m1.t[i] - m1.t[i].rem_euclid(secs);
        if out.t.last() == Some(&bin) {
            let k = out.len() - 1;
            out.high[k] = out.high[k].max(m1.high[i]);
            out.low[k] = out.low[k].min(m1.low[i]);
            out.close[k] = m1.close[i];
            out.volume[k] += m1.volume[i];
        } else {
            out.t.push(bin);
            out.open.push(m1.open[i]);
            out.high.push(m1.high[i]);
            out.low.push(m1.low[i]);
            out.close.push(m1.close[i]);
            out.volume.push(m1.volume[i]);
        }
    }
    out
}

/// A frame with the columns `_calculate_indicators` and the validator's `_ensure_indicator_columns` add (the
/// strategies read them when present). All are causal: computed on cut bars, they equal the full history's
/// columns on the rows kept.
pub struct Frame {
    pub bars: Bars,
    pub rsi: Vec<f64>,
    pub atr: Vec<f64>,
    /// sma_20, also `ma` and `ma_fast`.
    pub sma20: Vec<f64>,
    /// sma_50, also `ma_slow`.
    pub sma50: Vec<f64>,
    /// ema_20 / ema_50 / ema_200: the EMA live computes on its last closed bars.
    pub ema20: Vec<f64>,
    pub ema50: Vec<f64>,
    pub ema200: Vec<f64>,
    pub adx: Vec<f64>,
}

impl Frame {
    /// `live_bars`: the timeframe's `_RUNTIME_BAR_COUNTS`, where the EMA columns start.
    pub fn new(bars: Bars, live_bars: usize) -> Frame {
        let (h, l, c) = (&bars.high, &bars.low, &bars.close);
        Frame {
            rsi: indicators::rsi_com13(c),
            atr: indicators::rolling_mean(&indicators::true_range(h, l, c), 14),
            sma20: indicators::rolling_mean(c, 20),
            sma50: indicators::rolling_mean(c, 50),
            ema20: indicators::windowed_ema(c, 20, live_bars),
            ema50: indicators::windowed_ema(c, 50, live_bars),
            ema200: indicators::windowed_ema(c, 200, live_bars),
            adx: indicators::adx14(h, l, c),
            bars,
        }
    }
}

impl Frame {
    /// The backtest page's frames: `BacktestEngine._calculate_indicators` on the loaded bars only (rsi, atr, the
    /// SMAs), and no EMA or ADX column, so the strategies compute those on the window they get, as live does.
    pub fn backtest(bars: Bars) -> Frame {
        let (h, l, c) = (&bars.high, &bars.low, &bars.close);
        Frame {
            rsi: indicators::rsi_com13(c),
            atr: indicators::rolling_mean(&indicators::true_range(h, l, c), 14),
            sma20: indicators::rolling_mean(c, 20),
            sma50: indicators::rolling_mean(c, 50),
            ema20: vec![],
            ema50: vec![],
            ema200: vec![],
            adx: vec![],
            bars,
        }
    }

    /// Bars without the loader's columns.
    pub fn bare(bars: Bars) -> Frame {
        Frame { bars, rsi: vec![], atr: vec![], sma20: vec![], sma50: vec![], ema20: vec![], ema50: vec![], ema200: vec![], adx: vec![] }
    }
}

/// M1 highs and lows in [start, end): `CSVDataLoader.m1_extremes`.
pub fn m1_extremes<'a>(m1: &'a Bars, start: i64, end: i64) -> Option<(&'a [f64], &'a [f64])> {
    let first = m1.t.partition_point(|&x| x < start);
    let last = m1.t.partition_point(|&x| x < end);
    (last > first).then(|| (&m1.high[first..last], &m1.low[first..last]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resample_aggregates_and_drops_empty_bins() {
        let m1 = Bars {
            t: vec![0, 60, 840, 1800],
            open: vec![1.0, 2.0, 3.0, 4.0],
            high: vec![1.5, 2.5, 3.5, 4.5],
            low: vec![0.5, 1.5, 2.5, 3.5],
            close: vec![1.2, 2.2, 3.2, 4.2],
            volume: vec![1.0, 2.0, 3.0, 4.0],
        };
        let m15 = resample(&m1, 900);
        assert_eq!(m15.t, vec![0, 1800]); // 900..1800 is empty
        assert_eq!((m15.open[0], m15.high[0], m15.low[0], m15.close[0], m15.volume[0]), (1.0, 3.5, 0.5, 3.2, 6.0));
    }
}

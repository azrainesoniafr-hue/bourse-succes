//! pandas and numpy arithmetic, replayed operation for operation so the results are the same doubles.
//!
//! rolling_mean: pandas/_libs/window/aggregations.pyx roll_mean (Kahan sums, the same-value run rule).
//! ewm_mean: the same file's ewm with adjust=False, ignore_na=False, min_periods 1.
//! pairwise_sum: numpy's float add.reduce (8 accumulators, halves above 128 values).
//! research/rust_port/compare.py checks the loader's columns built from them (rsi, atr) against pandas, bit for bit.

/// `Series.rolling(window).mean()` (min_periods = window).
pub fn rolling_mean(values: &[f64], window: usize) -> Vec<f64> {
    rolling_mean_min(values, window, window)
}

/// `Series.rolling(window, min_periods=min_periods).mean()`.
pub fn rolling_mean_min(values: &[f64], window: usize, min_periods: usize) -> Vec<f64> {
    // window 1 makes pandas restart its sums at every row, a path not replayed here
    assert!(window >= 2, "rolling window under 2 not ported");
    let n = values.len();
    let mut out = vec![f64::NAN; n];
    let (mut nobs, mut neg_ct) = (0i64, 0i64);
    let (mut sum_x, mut comp_add, mut comp_remove) = (0.0f64, 0.0f64, 0.0f64);
    let mut same_run = 0i64;
    let mut prev_value = if n > 0 { values[0] } else { 0.0 };

    let mut add = |val: f64, nobs: &mut i64, sum_x: &mut f64, neg_ct: &mut i64, same_run: &mut i64, prev: &mut f64| {
        if !val.is_nan() {
            *nobs += 1;
            let y = val - comp_add;
            let t = *sum_x + y;
            comp_add = t - *sum_x - y;
            *sum_x = t;
            if val.is_sign_negative() {
                *neg_ct += 1;
            }
            if val == *prev {
                *same_run += 1;
            } else {
                *same_run = 1;
            }
            *prev = val;
        }
    };

    for i in 0..n {
        // Fixed window: start = max(0, i + 1 - window), end = i + 1; monotonic bounds.
        let start = (i + 1).saturating_sub(window);
        if i == 0 {
            add(values[0], &mut nobs, &mut sum_x, &mut neg_ct, &mut same_run, &mut prev_value);
        } else {
            let prev_start = i.saturating_sub(window);
            for &val in &values[prev_start..start] {
                if !val.is_nan() {
                    nobs -= 1;
                    let y = -val - comp_remove;
                    let t = sum_x + y;
                    comp_remove = t - sum_x - y;
                    sum_x = t;
                    if val.is_sign_negative() {
                        neg_ct -= 1;
                    }
                }
            }
            add(values[i], &mut nobs, &mut sum_x, &mut neg_ct, &mut same_run, &mut prev_value);
        }
        if nobs >= min_periods as i64 && nobs > 0 {
            let mut result = sum_x / nobs as f64;
            if same_run >= nobs {
                result = prev_value;
            } else if neg_ct == 0 && result < 0.0 {
                result = 0.0;
            } else if neg_ct == nobs && result > 0.0 {
                result = 0.0;
            }
            out[i] = result;
        }
    }
    out
}

/// `Series.rolling(window).std()` (ddof 1): pandas roll_var (Welford with a Kahan term, the same-value run rule),
/// square root with negatives as 0.
pub fn rolling_std(values: &[f64], window: usize) -> Vec<f64> {
    rolling_std_min(values, window, window)
}

/// `Series.rolling(window, min_periods=min_periods).std()`.
pub fn rolling_std_min(values: &[f64], window: usize, min_periods: usize) -> Vec<f64> {
    assert!(window >= 2, "rolling window under 2 not ported");
    let (mut nobs, mut mean_x, mut ssqdm_x, mut comp_add, mut comp_remove) = (0.0f64, 0.0f64, 0.0f64, 0.0f64, 0.0f64);
    let mut same_run = 0i64;
    let mut prev_value = values.first().copied().unwrap_or(0.0);
    let mut out = vec![f64::NAN; values.len()];
    for i in 0..values.len() {
        if i >= window {
            let val = values[i - window];
            if !val.is_nan() {
                nobs -= 1.0;
                if nobs != 0.0 {
                    let prev_mean = mean_x - comp_remove;
                    let y = val - comp_remove;
                    let t = y - mean_x;
                    comp_remove = t + mean_x - y;
                    mean_x -= t / nobs;
                    ssqdm_x -= (val - prev_mean) * (val - mean_x);
                } else {
                    mean_x = 0.0;
                    ssqdm_x = 0.0;
                }
            }
        }
        let val = values[i];
        if !val.is_nan() {
            same_run = if val == prev_value { same_run + 1 } else { 1 };
            prev_value = val;
            nobs += 1.0;
            let prev_mean = mean_x - comp_add;
            let y = val - comp_add;
            let t = y - mean_x;
            comp_add = t + mean_x - y;
            mean_x = if nobs != 0.0 { mean_x + t / nobs } else { 0.0 };
            ssqdm_x += (val - prev_mean) * (val - mean_x);
        }
        if nobs >= min_periods as f64 && nobs > 1.0 {
            let var = if same_run as f64 >= nobs { 0.0 } else { ssqdm_x / (nobs - 1.0) };
            out[i] = if var < 0.0 { 0.0 } else { var.sqrt() };
        }
    }
    out
}

/// pandas' center of mass for `span=`.
pub fn com_from_span(span: f64) -> f64 {
    (span - 1.0) / 2.0
}

/// `Series.ewm(com=com, adjust=False).mean()`.
pub fn ewm_mean(values: &[f64], com: f64) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![f64::NAN; n];
    if n == 0 {
        return out;
    }
    let alpha = 1.0 / (1.0 + com);
    let old_wt_factor = 1.0 - alpha;
    let new_wt = alpha;
    let mut weighted = values[0];
    let mut nobs = i64::from(!weighted.is_nan());
    out[0] = if nobs >= 1 { weighted } else { f64::NAN };
    let mut old_wt = 1.0f64;
    for i in 1..n {
        let cur = values[i];
        let is_observation = !cur.is_nan();
        nobs += i64::from(is_observation);
        if !weighted.is_nan() {
            old_wt *= old_wt_factor; // ignore_na=False: a missing value still ages the weight
            if is_observation {
                if weighted != cur {
                    weighted = old_wt * weighted + new_wt * cur;
                    weighted /= old_wt + new_wt;
                }
                old_wt = 1.0;
            }
        } else if is_observation {
            weighted = cur;
        }
        out[i] = if nobs >= 1 { weighted } else { f64::NAN };
    }
    out
}

/// `Series.ewm(com=com).mean()` with pandas' default adjust=True: the same loop with a new weight of 1 that the old
/// weight keeps adding up, instead of alpha and a reset to 1.
pub fn ewm_mean_adjusted(values: &[f64], com: f64) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![f64::NAN; n];
    if n == 0 {
        return out;
    }
    let old_wt_factor = 1.0 - 1.0 / (1.0 + com);
    let mut weighted = values[0];
    let mut nobs = i64::from(!weighted.is_nan());
    out[0] = if nobs >= 1 { weighted } else { f64::NAN };
    let mut old_wt = 1.0f64;
    for i in 1..n {
        let cur = values[i];
        let is_observation = !cur.is_nan();
        nobs += i64::from(is_observation);
        if !weighted.is_nan() {
            old_wt *= old_wt_factor;
            if is_observation {
                if weighted != cur {
                    weighted = old_wt * weighted + cur;
                    weighted /= old_wt + 1.0;
                }
                old_wt += 1.0;
            }
        } else if is_observation {
            weighted = cur;
        }
        out[i] = if nobs >= 1 { weighted } else { f64::NAN };
    }
    out
}

/// Last value of `ewm(span=span, adjust=False).mean()` on a window, without the vector.
pub fn ewm_last(values: &[f64], com: f64) -> f64 {
    // Same recursion as ewm_mean; kept apart because strategies call it at every bar on a 499-bar window.
    let alpha = 1.0 / (1.0 + com);
    let (old_wt_factor, new_wt) = (1.0 - alpha, alpha);
    let Some((&first, rest)) = values.split_first() else { return f64::NAN };
    let mut weighted = first;
    let mut old_wt = 1.0f64;
    for &cur in rest {
        let is_observation = !cur.is_nan();
        if !weighted.is_nan() {
            old_wt *= old_wt_factor;
            if is_observation {
                if weighted != cur {
                    weighted = old_wt * weighted + new_wt * cur;
                    weighted /= old_wt + new_wt;
                }
                old_wt = 1.0;
            }
        } else if is_observation {
            weighted = cur;
        }
    }
    weighted
}

/// `pd.concat([h - l, |h - c.shift()|, |l - c.shift()|], axis=1).max(axis=1)`: NaN-skipping row max.
pub fn true_range(high: &[f64], low: &[f64], close: &[f64]) -> Vec<f64> {
    (0..high.len())
        .map(|i| {
            let hl = high[i] - low[i];
            if i == 0 {
                return hl;
            }
            let hc = (high[i] - close[i - 1]).abs();
            let lc = (low[i] - close[i - 1]).abs();
            nanmax3(hl, hc, lc)
        })
        .collect()
}

fn nanmax3(a: f64, b: f64, c: f64) -> f64 {
    [a, b, c].into_iter().filter(|v| !v.is_nan()).fold(f64::NAN, |m, v| if m.is_nan() || v > m { v } else { m })
}

/// data_loader `_calculate_indicators` RSI: Wilder ewm(com=13) of gains and losses, zero losses as 1e-10.
pub fn rsi_com13(close: &[f64]) -> Vec<f64> {
    rsi(close, 13.0)
}

/// `ewm(alpha=a)`: pandas turns alpha into com = (1 - a) / a, then back into 1 / (1 + com) (not always a again).
pub fn com_from_alpha(alpha: f64) -> f64 {
    (1.0 - alpha) / alpha
}

/// The RSI the strategies write: ewm(com) of `delta.where(delta > 0, 0.0)` and of the losses, zero losses as 1e-10.
pub fn rsi(close: &[f64], com: f64) -> Vec<f64> {
    let n = close.len();
    let mut gain = Vec::with_capacity(n);
    let mut loss = Vec::with_capacity(n);
    for i in 0..n {
        let delta = if i == 0 { f64::NAN } else { close[i] - close[i - 1] };
        gain.push(if delta > 0.0 { delta } else { 0.0 }); // NaN > 0 is false: 0.0, as `where` gives
        loss.push(-(if delta < 0.0 { delta } else { 0.0 }));
    }
    let gain = ewm_mean(&gain, com);
    let loss = ewm_mean(&loss, com);
    gain.iter()
        .zip(&loss)
        .map(|(&g, &l)| {
            let l = if l == 0.0 { 1e-10 } else { l };
            100.0 - (100.0 / (1.0 + g / l))
        })
        .collect()
}

/// `(1 - 2 / (span + 1)) ** lag` as the backend image's Python computes it (glibc pow): Windows' pow is up to
/// 24 ULP away on these, so the values are taken from the image.
fn ema_start_factor(span: u32, lag: usize) -> f64 {
    f64::from_bits(match (span, lag) {
        (20, 498) => 0x3b71133c1a4ad591,
        (50, 498) => 0x3e2320ffa418ad99,
        (200, 498) => 0x3f7c27ad8a431c7e,
        (20, 298) => 0x3d3f617788f12ce8,
        (50, 298) => 0x3edbdf6a41fbc8f6,
        (200, 298) => 0x3faa015a5da755da,
        (20, 308) => 0x3d2711c383c972df,
        (50, 308) => 0x3ed2aec1b126adc2,
        (200, 308) => 0x3fa787d12b9facc7,
        (20, 258) => 0x3d9adc3c78f65a1a,
        (50, 258) => 0x3f0142af80711af0,
        (200, 258) => 0x3fb365d18007158f,
        _ => panic!("no glibc pow value for span {span}, lag {lag}: add it from the backend image"),
    })
}

/// validator `_ensure_indicator_columns` ema_{span}: the full-history EMA moved to the one started on live's last
/// closed bars (`live_bars - 1` of them): full + (1 - a) ** lag * (close - full) taken lag bars back.
pub fn windowed_ema(close: &[f64], span: u32, live_bars: usize) -> Vec<f64> {
    let lag = live_bars - 2;
    let full = ewm_mean(close, com_from_span(span as f64));
    let factor = ema_start_factor(span, lag);
    (0..close.len())
        .map(|i| {
            if i < lag {
                return full[i]; // fillna(full)
            }
            let v = full[i] + factor * (close[i - lag] - full[i - lag]);
            if v.is_nan() { full[i] } else { v }
        })
        .collect()
}

/// validator `_ensure_indicator_columns` adx: ADX(14) with Wilder ewm(alpha=1/14), as ema_pullback's `_adx`.
pub fn adx14(high: &[f64], low: &[f64], close: &[f64]) -> Vec<f64> {
    let com = com_from_alpha(1.0 / 14.0);
    let n = high.len();
    let (mut dm_p, mut dm_m) = (vec![0.0; n], vec![0.0; n]);
    for i in 1..n {
        let up = high[i] - high[i - 1]; // hi.diff()
        let down = low[i - 1] - low[i]; // lo.shift() - lo
        // clip(lower=0) then where(up > down, 0); the first row's NaN gives 0 too
        dm_p[i] = if up > down { if up >= 0.0 { up } else { 0.0 } } else { 0.0 };
        dm_m[i] = if down > up { if down >= 0.0 { down } else { 0.0 } } else { 0.0 };
    }
    let atr = ewm_mean(&true_range(high, low, close), com);
    let (ep, em) = (ewm_mean(&dm_p, com), ewm_mean(&dm_m, com));
    let nan_if_zero = |x: f64| if x == 0.0 { f64::NAN } else { x };
    let dx: Vec<f64> = (0..n)
        .map(|i| {
            let a = nan_if_zero(atr[i]);
            let (di_p, di_m) = (100.0 * ep[i] / a, 100.0 * em[i] / a);
            let v = 100.0 * (di_p - di_m).abs() / nan_if_zero(di_p + di_m);
            if v.is_nan() { 0.0 } else { v }
        })
        .collect();
    ewm_mean(&dx, com)
}

/// numpy's pairwise sum of a contiguous float64 array (what `Series.mean()` divides by the count).
pub fn pairwise_sum(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut res = 0.0;
        for &v in a {
            res += v;
        }
        res
    } else if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let mut i = 8;
        while i < n - (n % 8) {
            for j in 0..8 {
                r[j] += a[i + j];
            }
            i += 8;
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        while i < n {
            res += a[i];
            i += 1;
        }
        res
    } else {
        let mut n2 = n / 2;
        n2 -= n2 % 8;
        pairwise_sum(&a[..n2]) + pairwise_sum(&a[n2..])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rolling_mean_basics() {
        let r = rolling_mean(&[1.0, 2.0, 3.0, 4.0], 2);
        assert!(r[0].is_nan());
        assert_eq!(&r[1..], &[1.5, 2.5, 3.5]);
        // A run of equal values returns the value itself, not the drifted sum.
        let flat = rolling_mean(&[0.1; 50], 14);
        assert!(flat[13..].iter().all(|&v| v == 0.1));
    }

    #[test]
    fn ewm_first_value_and_constant() {
        let e = ewm_mean(&[2.0, 2.0, 4.0], 1.0);
        assert_eq!(e, vec![2.0, 2.0, 3.0]);
        assert_eq!(ewm_last(&[2.0, 2.0, 4.0], 1.0), 3.0);
    }
}

//! pandas and numpy arithmetic, replayed operation for operation so the results are the same doubles.
//!
//! rolling_mean: pandas/_libs/window/aggregations.pyx roll_mean (Kahan sums, the same-value run rule).
//! ewm_mean: the same file's ewm with adjust=False, ignore_na=False, min_periods 1.
//! pairwise_sum: numpy's float add.reduce (8 accumulators, halves above 128 values).
//! research/rust_port/compare.py checks the loader's columns built from them (rsi, atr) against pandas, bit for bit.

/// `Series.rolling(window).mean()` (min_periods = window).
pub fn rolling_mean(values: &[f64], window: usize) -> Vec<f64> {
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
        if nobs >= window as i64 && nobs > 0 {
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
    let n = close.len();
    let mut gain = Vec::with_capacity(n);
    let mut loss = Vec::with_capacity(n);
    for i in 0..n {
        let delta = if i == 0 { f64::NAN } else { close[i] - close[i - 1] };
        gain.push(if delta > 0.0 { delta } else { 0.0 }); // NaN > 0 is false: 0.0, as `where` gives
        loss.push(-(if delta < 0.0 { delta } else { 0.0 }));
    }
    let gain = ewm_mean(&gain, 13.0);
    let loss = ewm_mean(&loss, 13.0);
    gain.iter()
        .zip(&loss)
        .map(|(&g, &l)| {
            let l = if l == 0.0 { 1e-10 } else { l };
            100.0 - (100.0 / (1.0 + g / l))
        })
        .collect()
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

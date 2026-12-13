//! Python float behaviour the ported code relies on.

/// Python's `round(x, n)`: the decimal nearest x's exact binary value (ties to even), read back as a double.
pub fn round(x: f64, n: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{:.*}", n, x).parse().expect("formatted float parses")
}

/// Python's `min(a, b)`: a unless b < a (NaN and ties differ from f64::min).
pub fn min(a: f64, b: f64) -> f64 {
    if b < a { b } else { a }
}

/// Python's `max(a, b)`: a unless b > a.
pub fn max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

/// numpy's `round(np.float64(x), n)` (`np.round`): x times 10**n, rint (ties to even), divided back. Not Python's
/// correctly rounded `round`: they differ when x * 10**n is not exact.
pub fn np_round(x: f64, n: i32) -> f64 {
    let f = 10f64.powi(n);
    (x * f).round_ties_even() / f
}

#[cfg(test)]
mod tests {
    use super::round;

    #[test]
    fn matches_python_round() {
        // Values printed by Python 3.11 in the backend image.
        assert_eq!(round(0.125, 2), 0.12); // exact tie, to even
        assert_eq!(round(0.375, 2), 0.38);
        assert_eq!(round(2.675, 2), 2.67); // binary value under the tie
        assert_eq!(round(-0.125, 2), -0.12);
        assert_eq!(round(1.0000005, 6), 1.000001);
        assert_eq!(round(12.3456789, 4), 12.3457);
    }
}

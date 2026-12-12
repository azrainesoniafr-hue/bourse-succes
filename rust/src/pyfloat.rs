//! Python float behaviour the ported code relies on.

/// Python's `round(x, n)`: the decimal nearest x's exact binary value (ties to even), read back as a double.
pub fn round(x: f64, n: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{:.*}", n, x).parse().expect("formatted float parses")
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

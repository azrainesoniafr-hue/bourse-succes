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

/// Python's `str(x)` / `repr(x)` of a float: the shortest digits that read back to x, fixed notation for decimal
/// exponents -4 to 15, else d.ddde±XX.
pub fn repr(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf" } else { "-inf" }.into();
    }
    let sci = format!("{:e}", x.abs()); // shortest round-trip digits, e.g. 1.2345e-5
    let (mantissa, exp) = sci.split_once('e').expect("{:e} has an exponent");
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    let decpt = exp.parse::<i32>().expect("exponent") + 1; // x = 0.digits × 10^decpt
    let n = digits.len() as i32;
    let body = if decpt <= -4 || decpt > 16 {
        let (first, rest) = digits.split_at(1);
        let exp = decpt - 1;
        format!("{first}{}{rest}e{}{:02}", if rest.is_empty() { "" } else { "." }, if exp < 0 { '-' } else { '+' }, exp.abs())
    } else if decpt <= 0 {
        format!("0.{}{digits}", "0".repeat((-decpt) as usize))
    } else if decpt >= n {
        format!("{digits}{}.0", "0".repeat((decpt - n) as usize))
    } else {
        let (a, b) = digits.split_at(decpt as usize);
        format!("{a}.{b}")
    };
    if x.is_sign_negative() { format!("-{body}") } else { body }
}

#[cfg(test)]
mod tests {
    use super::{repr, round};

    #[test]
    fn matches_python_repr() {
        // repr() in Python 3.11.
        for (x, py) in [
            (0.0, "0.0"), (-0.0, "-0.0"), (1.0, "1.0"), (100.0, "100.0"), (0.1, "0.1"), (1e-05, "1e-05"),
            (0.0001, "0.0001"), (1.5e-05, "1.5e-05"), (1e16, "1e+16"), (1e15, "1000000000000000.0"),
            (123456.789, "123456.789"), (-2.5, "-2.5"), (0.051, "0.051"), (1.23e100, "1.23e+100"), (0.3, "0.3"),
            (1.1 + 2.2, "3.3000000000000003"), (65432.1, "65432.1"), (12345678901234567.0, "1.2345678901234568e+16"),
        ] {
            assert_eq!(repr(x), py, "{x}");
        }
    }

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

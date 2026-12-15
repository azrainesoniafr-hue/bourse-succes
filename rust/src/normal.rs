//! `statistics.NormalDist()` as the image's Python 3.11 computes it: `inv_cdf` (Wichura AS241, the C module
//! `_statistics`) and `cdf` on glibc 2.41's `erf` (sysdeps/ieee754/dbl-64/s_erf.c, fdlibm).
//! shortcut: `log` and `exp` are the platform's here, glibc's in Python: equal in nearly every case, a last-bit
//! difference at most, which the 4-decimal results the validation keeps do not show; port glibc's if one ever does.

const SQRT2: f64 = std::f64::consts::SQRT_2;

/// `NormalDist().inv_cdf(p)`, 0 < p < 1.
pub fn inv_cdf(p: f64) -> f64 {
    assert!(p > 0.0 && p < 1.0, "inv_cdf needs 0 < p < 1");
    let q = p - 0.5;
    if q.abs() <= 0.425 {
        let r = 0.180625 - q * q;
        let num = (((((((2.5090809287301226727e+3 * r + 3.3430575583588128105e+4) * r + 6.7265770927008700853e+4) * r
            + 4.5921953931549871457e+4)
            * r
            + 1.3731693765509461125e+4)
            * r
            + 1.9715909503065514427e+3)
            * r
            + 1.3314166789178437745e+2)
            * r
            + 3.3871328727963666080e+0)
            * q;
        let den = ((((((5.2264952788528545610e+3 * r + 2.8729085735721942674e+4) * r + 3.9307895800092710610e+4) * r
            + 2.1213794301586595867e+4)
            * r
            + 5.3941960214247511077e+3)
            * r
            + 6.8718700749205790830e+2)
            * r
            + 4.2313330701600911252e+1)
            * r
            + 1.0;
        return 0.0 + (num / den) * 1.0;
    }
    let r = if q <= 0.0 { p } else { 1.0 - p };
    let mut r = (-r.ln()).sqrt();
    let (num, den) = if r <= 5.0 {
        r -= 1.6;
        (
            (((((((7.74545014278341407640e-4 * r + 2.27238449892691845833e-2) * r + 2.41780725177450611770e-1) * r
                + 1.27045825245236838258e+0)
                * r
                + 3.64784832476320460504e+0)
                * r
                + 5.76949722146069140550e+0)
                * r
                + 4.63033784615654529590e+0)
                * r
                + 1.42343711074968357734e+0),
            (((((((1.05075007164441684324e-9 * r + 5.47593808499534494600e-4) * r + 1.51986665636164571966e-2) * r
                + 1.48103976427480074590e-1)
                * r
                + 6.89767334985100004550e-1)
                * r
                + 1.67638483018380384940e+0)
                * r
                + 2.05319162663775882187e+0)
                * r
                + 1.0),
        )
    } else {
        r -= 5.0;
        (
            (((((((2.01033439929228813265e-7 * r + 2.71155556874348757815e-5) * r + 1.24266094738807843860e-3) * r
                + 2.65321895265761230930e-2)
                * r
                + 2.96560571828504891230e-1)
                * r
                + 1.78482653991729133580e+0)
                * r
                + 5.46378491116411436990e+0)
                * r
                + 6.65790464350110377720e+0),
            (((((((2.04426310338993978564e-15 * r + 1.42151175831644588870e-7) * r + 1.84631831751005468180e-5) * r
                + 7.86869131145613259100e-4)
                * r
                + 1.48753612908506148525e-2)
                * r
                + 1.36929880922735805310e-1)
                * r
                + 5.99832206555887937690e-1)
                * r
                + 1.0),
        )
    };
    let mut x = num / den;
    if q < 0.0 {
        x = -x;
    }
    0.0 + x * 1.0
}

/// `NormalDist().cdf(x)`.
pub fn cdf(x: f64) -> f64 {
    0.5 * (1.0 + erf((x - 0.0) / (1.0 * SQRT2)))
}

const ERX: f64 = 8.45062911510467529297e-01;
const EFX: f64 = 1.28379167095512586316e-01;
const PP: [f64; 5] = [
    1.28379167095512558561e-01,
    -3.25042107247001499370e-01,
    -2.84817495755985104766e-02,
    -5.77027029648944159157e-03,
    -2.37630166566501626084e-05,
];
const QQ: [f64; 6] = [
    0.0,
    3.97917223959155352819e-01,
    6.50222499887672944485e-02,
    5.08130628187576562776e-03,
    1.32494738004321644526e-04,
    -3.96022827877536812320e-06,
];
const PA: [f64; 7] = [
    -2.36211856075265944077e-03,
    4.14856118683748331666e-01,
    -3.72207876035701323847e-01,
    3.18346619901161753674e-01,
    -1.10894694282396677476e-01,
    3.54783043256182359371e-02,
    -2.16637559486879084300e-03,
];
const QA: [f64; 7] = [
    0.0,
    1.06420880400844228286e-01,
    5.40397917702171048937e-01,
    7.18286544141962662868e-02,
    1.26171219808761642112e-01,
    1.36370839120290507362e-02,
    1.19844998467991074170e-02,
];
const RA: [f64; 8] = [
    -9.86494403484714822705e-03,
    -6.93858572707181764372e-01,
    -1.05586262253232909814e+01,
    -6.23753324503260060396e+01,
    -1.62396669462573470355e+02,
    -1.84605092906711035994e+02,
    -8.12874355063065934246e+01,
    -9.81432934416914548592e+00,
];
const SA: [f64; 9] = [
    0.0,
    1.96512716674392571292e+01,
    1.37657754143519042600e+02,
    4.34565877475229228821e+02,
    6.45387271733267880336e+02,
    4.29008140027567833386e+02,
    1.08635005541779435134e+02,
    6.57024977031928170135e+00,
    -6.04244152148580987438e-02,
];
const RB: [f64; 7] = [
    -9.86494292470009928597e-03,
    -7.99283237680523006574e-01,
    -1.77579549177547519889e+01,
    -1.60636384855821916062e+02,
    -6.37566443368389627722e+02,
    -1.02509513161107724954e+03,
    -4.83519191608651397019e+02,
];
const SB: [f64; 8] = [
    0.0,
    3.03380607434824582924e+01,
    3.25792512996573918826e+02,
    1.53672958608443695994e+03,
    3.19985821950859553908e+03,
    2.55305040643316442583e+03,
    4.74528541206955367215e+02,
    -2.24409524465858183362e+01,
];

/// glibc's `erf`.
pub fn erf(x: f64) -> f64 {
    let hx = (x.to_bits() >> 32) as i32;
    let ix = hx & 0x7fff_ffff;
    if ix >= 0x7ff0_0000 {
        let i = ((hx as u32) >> 31) << 1;
        return (1 - i as i32) as f64 + 1.0 / x;
    }
    if ix < 0x3feb_0000 {
        if ix < 0x3e30_0000 {
            if ix < 0x0080_0000 {
                return 0.0625 * (16.0 * x + (16.0 * EFX) * x);
            }
            return x + EFX * x;
        }
        let z = x * x;
        let r1 = PP[0] + z * PP[1];
        let z2 = z * z;
        let r2 = PP[2] + z * PP[3];
        let z4 = z2 * z2;
        let s1 = 1.0 + z * QQ[1];
        let s2 = QQ[2] + z * QQ[3];
        let s3 = QQ[4] + z * QQ[5];
        let r = r1 + z2 * r2 + z4 * PP[4];
        let s = s1 + z2 * s2 + z4 * s3;
        let y = r / s;
        return x + x * y;
    }
    if ix < 0x3ff4_0000 {
        let s = x.abs() - 1.0;
        let p1 = PA[0] + s * PA[1];
        let s2 = s * s;
        let q1 = 1.0 + s * QA[1];
        let s4 = s2 * s2;
        let p2 = PA[2] + s * PA[3];
        let s6 = s4 * s2;
        let q2 = QA[2] + s * QA[3];
        let p3 = PA[4] + s * PA[5];
        let q3 = QA[4] + s * QA[5];
        let p = p1 + s2 * p2 + s4 * p3 + s6 * PA[6];
        let q = q1 + s2 * q2 + s4 * q3 + s6 * QA[6];
        return if hx >= 0 { ERX + p / q } else { -ERX - p / q };
    }
    if ix >= 0x4018_0000 {
        return if hx >= 0 { 1.0 - 1e-300 } else { 1e-300 - 1.0 };
    }
    let x = x.abs();
    let s = 1.0 / (x * x);
    let (r, ss) = if ix < 0x4006_DB6E {
        let r1 = RA[0] + s * RA[1];
        let s2 = s * s;
        let t1 = 1.0 + s * SA[1];
        let s4 = s2 * s2;
        let r2 = RA[2] + s * RA[3];
        let s6 = s4 * s2;
        let t2 = SA[2] + s * SA[3];
        let s8 = s4 * s4;
        let r3 = RA[4] + s * RA[5];
        let t3 = SA[4] + s * SA[5];
        let r4 = RA[6] + s * RA[7];
        let t4 = SA[6] + s * SA[7];
        (r1 + s2 * r2 + s4 * r3 + s6 * r4, t1 + s2 * t2 + s4 * t3 + s6 * t4 + s8 * SA[8])
    } else {
        let r1 = RB[0] + s * RB[1];
        let s2 = s * s;
        let t1 = 1.0 + s * SB[1];
        let s4 = s2 * s2;
        let r2 = RB[2] + s * RB[3];
        let s6 = s4 * s2;
        let t2 = SB[2] + s * SB[3];
        let r3 = RB[4] + s * RB[5];
        let t3 = SB[4] + s * SB[5];
        let t4 = SB[6] + s * SB[7];
        (r1 + s2 * r2 + s4 * r3 + s6 * RB[6], t1 + s2 * t2 + s4 * t3 + s6 * t4)
    };
    let z = f64::from_bits(x.to_bits() & 0xffff_ffff_0000_0000);
    let r = (-z * z - 0.5625).exp() * ((z - x) * (z + x) + r / ss).exp();
    if hx >= 0 {
        1.0 - r / x
    } else {
        r / x - 1.0
    }
}

#[cfg(test)]
mod tests {
    use super::erf;

    #[test]
    fn matches_glibc_erf() {
        // math.erf in the backend image (glibc 2.41), as float.hex
        let cases = [
            (0.0 / 37.0 - 3.3, "-0x1.ffff9966790c8p-1"),
            (50.0 / 37.0 - 3.3, "-0x1.fd009a169b05bp-1"),
            (100.0 / 37.0 - 3.3, "-0x1.34154b277fa7ap-1"),
            (150.0 / 37.0 - 3.3, "0x1.6d71305afeb94p-1"),
            (200.0 / 37.0 - 3.3, "0x1.fe831551ae4d2p-1"),
            (250.0 / 37.0 - 3.3, "0x1.ffffddec191a9p-1"),
            (1e-300, "0x1.82e6d98711d3ap-997"),
        ];
        for (x, hex) in cases {
            assert_eq!(erf(x), parse_hex(hex), "erf({x})");
        }
    }

    fn parse_hex(s: &str) -> f64 {
        let (neg, s) = s.strip_prefix('-').map_or((false, s), |r| (true, r));
        let s = s.strip_prefix("0x").unwrap();
        let (mant, exp) = s.split_once('p').unwrap();
        let (int, frac) = mant.split_once('.').unwrap();
        assert_eq!(int, "1", "normal numbers only");
        // the bits themselves: 2f64.powi(-1049) is 0 on Linux (compiler-rt computes 2^1049, inf, then 1/inf)
        let biased = (exp.parse::<i64>().unwrap() + 1023) as u64;
        let v = f64::from_bits(biased << 52 | u64::from_str_radix(frac, 16).unwrap() << (52 - 4 * frac.len()));
        if neg { -v } else { v }
    }
}

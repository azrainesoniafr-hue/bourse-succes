//! numpy's `np.random.default_rng(seed)`: SeedSequence, PCG64 and `Generator.integers` (Lemire's bounded integers on
//! buffered 32-bit halves), as numpy/random/bit_generator.pyx, pcg64.h and distributions.c write them.

const INIT_A: u32 = 0x43b0_d7e5;
const MULT_A: u32 = 0x931e_8875;
const INIT_B: u32 = 0x8b51_f9dd;
const MULT_B: u32 = 0x58f3_8ded;
const MIX_MULT_L: u32 = 0xca01_f9dd;
const MIX_MULT_R: u32 = 0x4973_f715;
const PCG_MULT: u128 = (2_549_297_995_355_413_924u128 << 64) | 4_865_540_595_714_422_341u128;

fn hashmix(value: u32, hash_const: &mut u32) -> u32 {
    let mut v = value ^ *hash_const;
    *hash_const = hash_const.wrapping_mul(MULT_A);
    v = v.wrapping_mul(*hash_const);
    v ^ (v >> 16)
}

fn mix(x: u32, y: u32) -> u32 {
    let r = MIX_MULT_L.wrapping_mul(x).wrapping_sub(MIX_MULT_R.wrapping_mul(y));
    r ^ (r >> 16)
}

/// `SeedSequence(seed).generate_state(4, np.uint64)` for a seed under 2**32 and no spawn key.
fn seed_state(seed: u32) -> [u64; 4] {
    let mut pool = [0u32; 4];
    let mut hc = INIT_A;
    for (i, p) in pool.iter_mut().enumerate() {
        *p = hashmix(if i == 0 { seed } else { 0 }, &mut hc);
    }
    for src in 0..4 {
        for dst in 0..4 {
            if src != dst {
                pool[dst] = mix(pool[dst], hashmix(pool[src], &mut hc));
            }
        }
    }
    let mut hc = INIT_B;
    let mut words = [0u32; 8];
    for (k, w) in words.iter_mut().enumerate() {
        let mut v = pool[k % 4] ^ hc;
        hc = hc.wrapping_mul(MULT_B);
        v = v.wrapping_mul(hc);
        *w = v ^ (v >> 16);
    }
    std::array::from_fn(|k| u64::from(words[2 * k]) | (u64::from(words[2 * k + 1]) << 32))
}

/// `np.random.default_rng(seed)`.
pub struct Generator {
    state: u128,
    inc: u128,
    half: Option<u32>,
}

impl Generator {
    pub fn new(seed: u32) -> Generator {
        let v = seed_state(seed);
        let initstate = (u128::from(v[0]) << 64) | u128::from(v[1]);
        let initseq = (u128::from(v[2]) << 64) | u128::from(v[3]);
        let mut g = Generator { state: 0, inc: (initseq << 1) | 1, half: None };
        g.step();
        g.state = g.state.wrapping_add(initstate);
        g.step();
        g
    }

    fn step(&mut self) {
        self.state = self.state.wrapping_mul(PCG_MULT).wrapping_add(self.inc);
    }

    fn next_u64(&mut self) -> u64 {
        self.step();
        let s = self.state;
        ((s >> 64) as u64 ^ s as u64).rotate_right((s >> 122) as u32)
    }

    /// `pcg64_next32`: the low half of a 64-bit draw, the high half kept for the next call.
    fn next_u32(&mut self) -> u32 {
        if let Some(h) = self.half.take() {
            return h;
        }
        let n = self.next_u64();
        self.half = Some((n >> 32) as u32);
        n as u32
    }

    /// `random()`: 53 bits of a 64-bit draw (`pcg64_next_double`), never the buffered half.
    pub fn random(&mut self) -> f64 {
        (self.next_u64() >> 11) as f64 * (1.0 / 9_007_199_254_740_992.0)
    }

    /// `integers(low, high)` (high excluded), int64, for ranges under 2**32 - 1.
    pub fn integers(&mut self, low: i64, high: i64) -> i64 {
        let rng = (high - low - 1) as u64;
        assert!(rng < 0xFFFF_FFFF, "integers range not ported");
        if rng == 0 {
            return low;
        }
        let excl = rng as u32 + 1;
        let mut m = u64::from(self.next_u32()) * u64::from(excl);
        let mut leftover = m as u32;
        if leftover < excl {
            let threshold = (u32::MAX - rng as u32) % excl;
            while leftover < threshold {
                m = u64::from(self.next_u32()) * u64::from(excl);
                leftover = m as u32;
            }
        }
        low + (m >> 32) as i64
    }
}

#[cfg(test)]
mod tests {
    use super::Generator;

    #[test]
    fn matches_numpy_default_rng() {
        // Printed by numpy 2.4.6 in the backend image.
        let mut g = Generator::new(42);
        let v: Vec<i64> = (0..5).map(|_| g.integers(0, 1000)).collect();
        assert_eq!(v, vec![89, 773, 654, 438, 433]);
        assert_eq!(g.integers(4, 300), 258);
        let v: Vec<i64> = (0..3).map(|_| g.integers(0, 1_000_000_000)).collect();
        assert_eq!(v, vec![201_469_535, 94_177_347, 526_478_978]);
        let mut g = Generator::new(99);
        let v: Vec<i64> = (0..4).map(|_| g.integers(0, 7)).collect();
        assert_eq!(v, vec![6, 3, 5, 3]);
        assert_eq!(Generator::new(7).integers(4, 345), 326);
        // random(): a fresh 64-bit draw, never the half left by integers()
        let mut g = Generator::new(11);
        let v: Vec<u64> = (0..3).map(|_| g.random().to_bits()).collect();
        assert_eq!(v, vec![0x3FC0_74FD_0811_2064, 0x3FDF_F42B_22B3_035E, 0x3FE3_3F79_7BD2_E18C]); // numpy's, as hex floats
        let mut g = Generator::new(11);
        g.integers(0, 10);
        assert_eq!(g.random().to_bits(), 0x3FDF_F42B_22B3_035E);
    }
}

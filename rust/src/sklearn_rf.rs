//! scikit-learn 1.9.1's `RandomForestClassifier` as QNN_REGIME uses it (bootstrap, gini, best splitter, depth-first
//! builder, dense float32 input without missing values, two classes), and numpy's legacy `RandomState` (MT19937)
//! that seeds it: the same trees and the same probabilities as the backend image's sklearn.
//!
//! Sources replayed: sklearn/ensemble/_forest.py (fit, _parallel_build_trees, predict_proba),
//! sklearn/tree/_classes.py (_fit), _splitter.pyx (node_split_best), _partitioner.pyx (DensePartitioner),
//! _criterion.pyx (Gini), _tree.pyx (DepthFirstTreeBuilder, apply), sklearn/utils/_random.pxd (our_rand_r),
//! numpy/random/src/mt19937 and distributions.c (masked bounded integers).
//! Sample order inside a node is not replayed: every sum is of whole-number weights, exact in any order.

/// numpy's MT19937 under `np.random.RandomState(seed)`.
pub struct Mt19937 {
    key: [u32; 624],
    pos: usize,
}

impl Mt19937 {
    pub fn new(seed: u32) -> Mt19937 {
        let mut key = [0u32; 624];
        let mut s = seed;
        for (pos, k) in key.iter_mut().enumerate() {
            *k = s;
            s = 1_812_433_253u32.wrapping_mul(s ^ (s >> 30)).wrapping_add(pos as u32 + 1);
        }
        Mt19937 { key, pos: 624 }
    }

    fn generate(&mut self) {
        const N: usize = 624;
        const M: usize = 397;
        let twist = |a: u32, b: u32, c: u32| {
            let y = (a & 0x8000_0000) | (b & 0x7fff_ffff);
            c ^ (y >> 1) ^ (0u32.wrapping_sub(y & 1) & 0x9908_b0df)
        };
        for i in 0..N {
            self.key[i] = twist(self.key[i], self.key[(i + 1) % N], self.key[(i + M) % N]);
        }
        self.pos = 0;
    }

    pub fn next_u32(&mut self) -> u32 {
        if self.pos >= 624 {
            self.generate();
        }
        let mut y = self.key[self.pos];
        self.pos += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^ (y >> 18)
    }

    /// Python's `random()`: 53 bits from two draws (`genrand_res53`). `uniform(0, b)` is `b * random()`.
    pub fn random(&mut self) -> f64 {
        let a = self.next_u32() >> 5;
        let b = self.next_u32() >> 6;
        (f64::from(a) * 67_108_864.0 + f64::from(b)) * (1.0 / 9_007_199_254_740_992.0)
    }

    /// Python's `random.Random(seed)` for a seed under 2**32: `init_by_array([seed])` (Modules/_randommodule.c).
    pub fn python(seed: u32) -> Mt19937 {
        let mut m = Mt19937::new(19_650_218);
        let mt = &mut m.key;
        let (mut i, key) = (1usize, [seed]);
        for j in 0..624 {
            let j = j % key.len();
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_664_525)).wrapping_add(key[j]).wrapping_add(j as u32);
            i += 1;
            if i >= 624 {
                mt[0] = mt[623];
                i = 1;
            }
        }
        for _ in 0..623 {
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_566_083_941)).wrapping_sub(i as u32);
            i += 1;
            if i >= 624 {
                mt[0] = mt[623];
                i = 1;
            }
        }
        mt[0] = 0x8000_0000;
        m
    }

    /// Python's `_randbelow(n)` (3.11): `getrandbits(n.bit_length())` until under n. `randrange(n)` and `choice`.
    pub fn randbelow(&mut self, n: u32) -> u32 {
        assert!(n > 0, "randbelow(0)");
        let k = 32 - n.leading_zeros();
        loop {
            let r = self.next_u32() >> (32 - k);
            if r < n {
                return r;
            }
        }
    }

    /// `randint(0, high)`, one value, for high up to 2**32: 32-bit draws under the smallest mask, rejected above.
    pub fn randint(&mut self, high: u64) -> u64 {
        assert!(high >= 1 && high <= 1 << 32, "randint range not ported");
        let rng = high - 1;
        if rng == 0 {
            return 0;
        }
        let mut mask = rng;
        for shift in [1, 2, 4, 8, 16] {
            mask |= mask >> shift;
        }
        loop {
            let v = u64::from(self.next_u32()) & mask;
            if v <= rng {
                return v;
            }
        }
    }
}

const RAND_R_MAX: u32 = 2_147_483_647;
const FEATURE_THRESHOLD: f32 = 1e-7;
const EPSILON: f64 = f64::EPSILON;

/// sklearn's `rand_int(low, high, &state)` on `our_rand_r` (xorshift).
fn rand_int(low: usize, high: usize, state: &mut u32) -> usize {
    if *state == 0 {
        *state = 1;
    }
    *state ^= *state << 13;
    *state ^= *state >> 17;
    *state ^= *state << 5;
    low + (*state % (RAND_R_MAX + 1)) as usize % (high - low)
}

#[derive(Clone, Debug)]
pub struct Node {
    /// None: a leaf.
    pub children: Option<(usize, usize)>,
    pub feature: usize,
    pub threshold: f64,
    /// Class fractions (sklearn >= 1.4 stores them so), what the tree's predict_proba returns.
    pub value: [f64; 2],
}

pub struct Tree {
    pub nodes: Vec<Node>,
}

impl Tree {
    /// `tree_.apply` then the leaf's value; x as float32, compared as double.
    pub fn proba(&self, x: &[f32]) -> [f64; 2] {
        let mut k = 0;
        while let Some((left, right)) = self.nodes[k].children {
            let n = &self.nodes[k];
            k = if f64::from(x[n.feature]) <= n.threshold { left } else { right };
        }
        self.nodes[k].value
    }
}

pub struct Params {
    pub n_estimators: usize,
    pub max_depth: usize,
    pub min_samples_leaf: usize,
    /// `max_features="sqrt"` resolved: max(1, int(sqrt(n_features))).
    pub max_features: usize,
    pub random_state: u32,
}

struct Split {
    pos: usize,
    feature: usize,
    threshold: f64,
    improvement: f64,
    impurity_left: f64,
    impurity_right: f64,
}

/// One tree's fit: rows of `x` (row-major, `nf` features), classes 0/1 in `y`, bootstrap counts in `w`.
struct TreeFit<'a> {
    x: &'a [f32],
    nf: usize,
    y: &'a [u8],
    w: &'a [f64],
    p: &'a Params,
    rand_r: u32,
    samples: Vec<usize>,
    features: Vec<usize>,
    constant_features: Vec<usize>,
    fv: Vec<f32>,
    weighted_n_samples: f64,
}

fn gini(c: [f64; 2], wn: f64) -> f64 {
    let sq = c[0] * c[0] + c[1] * c[1];
    1.0 - sq / (wn * wn)
}

impl<'a> TreeFit<'a> {
    fn sums(&self, from: usize, to: usize) -> ([f64; 2], f64) {
        let (mut c, mut wn) = ([0.0f64; 2], 0.0f64);
        for &i in &self.samples[from..to] {
            c[self.y[i] as usize] += self.w[i];
            wn += self.w[i];
        }
        (c, wn)
    }

    fn node_split(&mut self, start: usize, end: usize, impurity: f64, n_const: &mut usize) -> Split {
        let (total, wnn) = self.sums(start, end);
        let mut best = Split {
            pos: end,
            feature: 0,
            threshold: 0.0,
            improvement: f64::NEG_INFINITY,
            impurity_left: f64::INFINITY,
            impurity_right: f64::INFINITY,
        };
        let mut best_proxy = f64::NEG_INFINITY;
        let (mut f_i, mut n_visited, mut n_found, mut n_drawn) = (self.nf, 0usize, 0usize, 0usize);
        let n_known = *n_const;
        let mut n_total = n_known;
        let msl = self.p.min_samples_leaf;

        while f_i > n_total && (n_visited < self.p.max_features || n_visited <= n_found + n_drawn) {
            n_visited += 1;
            let mut f_j = rand_int(n_drawn, f_i - n_found, &mut self.rand_r);
            if f_j < n_known {
                self.features.swap(n_drawn, f_j);
                n_drawn += 1;
                continue;
            }
            f_j += n_found;
            let feature = self.features[f_j];
            let (x, nf) = (self.x, self.nf);
            let mut pairs: Vec<(f32, usize)> = self.samples[start..end].iter().map(|&s| (x[s * nf + feature], s)).collect();
            pairs.sort_unstable_by(|a, b| a.0.partial_cmp(&b.0).expect("no NaN in the training rows"));
            for (k, &(v, s)) in pairs.iter().enumerate() {
                self.fv[start + k] = v;
                self.samples[start + k] = s;
            }
            let fv = &self.fv;
            if fv[end - 1] <= fv[start] + FEATURE_THRESHOLD {
                self.features.swap(f_j, n_total);
                n_found += 1;
                n_total += 1;
                continue;
            }
            f_i -= 1;
            self.features.swap(f_i, f_j);

            // criterion.reset() then update(p) at each candidate: whole-number sums, exact in any order
            let (mut left, mut wl, mut pos) = ([0.0f64; 2], 0.0f64, start);
            let mut p = start;
            while p < end {
                p += 1;
                while p < end && fv[p] <= fv[p - 1] + FEATURE_THRESHOLD {
                    p += 1;
                }
                let p_prev = p - 1;
                if p == end {
                    continue;
                }
                if p - start < msl || end - p < msl {
                    continue;
                }
                for &i in &self.samples[pos..p] {
                    left[self.y[i] as usize] += self.w[i];
                    wl += self.w[i];
                }
                pos = p;
                let wr = wnn - wl;
                let right = [total[0] - left[0], total[1] - left[1]];
                let proxy = -wr * gini(right, wr) - wl * gini(left, wl);
                if proxy > best_proxy {
                    best_proxy = proxy;
                    best.pos = p;
                    best.feature = feature;
                    best.threshold = f64::from(fv[p_prev]) / 2.0 + f64::from(fv[p]) / 2.0;
                }
            }
        }

        if best.pos < end {
            // partition_samples_final
            let (mut a, mut b) = (start, end);
            while a < b {
                let s = self.samples[a];
                if f64::from(self.x[s * self.nf + best.feature]) <= best.threshold {
                    a += 1;
                } else {
                    b -= 1;
                    self.samples.swap(a, b);
                }
            }
            let (left, wl) = self.sums(start, best.pos);
            let wr = wnn - wl;
            let right = [total[0] - left[0], total[1] - left[1]];
            best.impurity_left = gini(left, wl);
            best.impurity_right = gini(right, wr);
            best.improvement = (wnn / self.weighted_n_samples)
                * (impurity - (wr / wnn * best.impurity_right) - (wl / wnn * best.impurity_left));
        }
        self.features[..n_known].copy_from_slice(&self.constant_features[..n_known]);
        self.constant_features[n_known..n_known + n_found].copy_from_slice(&self.features[n_known..n_known + n_found]);
        *n_const = n_total;
        best
    }

    fn build(mut self) -> Tree {
        struct Rec {
            start: usize,
            end: usize,
            depth: usize,
            parent: Option<(usize, bool)>,
            impurity: f64,
            n_const: usize,
        }
        let min_samples_split = (2usize).max(2 * self.p.min_samples_leaf);
        let mut nodes: Vec<Node> = Vec::new();
        let mut stack = vec![Rec { start: 0, end: self.samples.len(), depth: 0, parent: None, impurity: f64::INFINITY, n_const: 0 }];
        let mut first = true;
        while let Some(r) = stack.pop() {
            let n_node = r.end - r.start;
            let (total, wnn) = self.sums(r.start, r.end);
            let mut is_leaf = r.depth >= self.p.max_depth || n_node < min_samples_split || n_node < 2 * self.p.min_samples_leaf;
            let mut impurity = r.impurity;
            if first {
                impurity = gini(total, wnn);
                first = false;
            }
            is_leaf = is_leaf || impurity <= EPSILON;
            let mut n_const = r.n_const;
            let mut split = None;
            if !is_leaf {
                let s = self.node_split(r.start, r.end, impurity, &mut n_const);
                is_leaf = s.pos >= r.end || s.improvement + EPSILON < 0.0;
                split = Some(s);
            }
            let id = nodes.len();
            if let Some((parent, is_left)) = r.parent {
                let c = nodes[parent].children.as_mut().expect("parent is a split");
                if is_left { c.0 = id } else { c.1 = id }
            }
            let (feature, threshold) = split.as_ref().map_or((0, 0.0), |s| (s.feature, s.threshold));
            nodes.push(Node {
                children: if is_leaf { None } else { Some((0, 0)) },
                feature,
                threshold,
                value: [total[0] / wnn, total[1] / wnn],
            });
            if !is_leaf {
                let s = split.expect("a split node has its split");
                stack.push(Rec { start: s.pos, end: r.end, depth: r.depth + 1, parent: Some((id, false)), impurity: s.impurity_right, n_const });
                stack.push(Rec { start: r.start, end: s.pos, depth: r.depth + 1, parent: Some((id, true)), impurity: s.impurity_left, n_const });
            }
        }
        Tree { nodes }
    }
}

pub struct Forest {
    pub trees: Vec<Tree>,
}

impl Forest {
    /// `RandomForestClassifier(...).fit(X, y)` with y already the classes' codes 0/1 (both present).
    pub fn fit(x: &[f32], nf: usize, y: &[u8], p: &Params) -> Forest {
        let n = y.len();
        assert_eq!(x.len(), n * nf);
        let mut rs = Mt19937::new(p.random_state);
        // _set_random_states: one randint(np.iinfo(np.int32).max) per estimator, in order
        let seeds: Vec<u32> = (0..p.n_estimators).map(|_| rs.randint(i32::MAX as u64) as u32).collect();
        let trees = seeds
            .iter()
            .map(|&seed| {
                let mut boot = Mt19937::new(seed);
                let mut w = vec![0.0f64; n];
                for _ in 0..n {
                    w[boot.randint(n as u64) as usize] += 1.0;
                }
                // the tree's own RandomState(seed): its first draw seeds the splitter
                let rand_r = Mt19937::new(seed).randint(u64::from(RAND_R_MAX)) as u32;
                let samples: Vec<usize> = (0..n).filter(|&i| w[i] != 0.0).collect();
                let fit = TreeFit {
                    x,
                    nf,
                    y,
                    p,
                    rand_r,
                    fv: vec![0.0; samples.len()],
                    samples,
                    features: (0..nf).collect(),
                    constant_features: vec![0; nf],
                    weighted_n_samples: w.iter().sum(),
                    w: &w,
                };
                fit.build()
            })
            .collect();
        Forest { trees }
    }

    /// `predict_proba(x)[class]` summed tree by tree in estimator order (n_jobs=1's order), divided by the count.
    pub fn proba(&self, x: &[f32]) -> [f64; 2] {
        let mut s = [0.0f64; 2];
        for t in &self.trees {
            let v = t.proba(x);
            s[0] += v[0];
            s[1] += v[1];
        }
        let n = self.trees.len() as f64;
        [s[0] / n, s[1] / n]
    }
}

#[cfg(test)]
mod tests {
    use super::Mt19937;

    #[test]
    fn python_random() {
        // random.Random(42) in the backend image (Python 3.11.18)
        let mut r = Mt19937::python(42);
        assert_eq!([r.next_u32(), r.next_u32(), r.next_u32()], [2746317213, 478163327, 107420369]);
        let mut r = Mt19937::python(42);
        let v: Vec<u32> = (0..5).map(|_| r.randbelow(1082)).collect();
        assert_eq!(v, vec![228, 51, 563, 501, 457]);
        assert_eq!(r.randbelow(1), 0); // choice(['x'])
        assert_eq!(r.randbelow(7), 5);
    }

    #[test]
    fn numpy_random_state() {
        // np.random.RandomState(42).randint(2147483647, size=3) and RandomState(7).randint(0, 1000, 3), backend image
        let mut r = Mt19937::new(42);
        let v: Vec<u64> = (0..3).map(|_| r.randint(2_147_483_647)).collect();
        assert_eq!(v, vec![1_608_637_542, 1_273_642_419, 1_935_803_228]);
        let mut r = Mt19937::new(7);
        let v: Vec<u64> = (0..3).map(|_| r.randint(1000)).collect();
        assert_eq!(v, vec![175, 196, 537]);
    }
}

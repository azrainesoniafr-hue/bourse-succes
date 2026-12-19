//! Micro mean-reversion against FTMO's costs (research/swing_hf_2026_12_19/PLAN.md, axis 2). Research only: nothing
//! in the bot reads it.
//!
//! micro_fade <data dir> <backend dir>
//!
//! After a short-term excess (the last k bars moved at least z sigmas), fade it: enter at the next bar's open against
//! the move, leave at the close h bars later. Gross = the fade's move in price; cost = the validator's round trip at
//! the entry hour (spread by hour + slippage + commission, as costs.rs charges a trade). One position at a time.
//! One tab-separated line per cell and split on stdout, then the plan's verdict.

use botcore::{clock, costs, data, normal};
use std::path::Path;

const SYMBOLS: [&str; 3] = ["EURUSD", "US100.cash", "XAUUSD"];
const TFS: [(&str, i64); 2] = [("M1", 60), ("M5", 300)];
const KS: [usize; 3] = [1, 3, 5];
const ZS: [f64; 3] = [2.0, 3.0, 4.0];
const HS: [usize; 4] = [1, 3, 5, 10];
const SIGMA_BARS: usize = 60;
const IS_SHARE: f64 = 0.7;

#[derive(Default, Clone, Copy)]
struct Acc {
    n: usize,
    gross: f64,
    cost: f64,
    net: f64,
    net2: f64,
    wins: usize,
}

impl Acc {
    fn add(&mut self, gross: f64, cost: f64) {
        let net = gross - cost;
        self.n += 1;
        self.gross += gross;
        self.cost += cost;
        self.net += net;
        self.net2 += net * net;
        self.wins += usize::from(net > 0.0);
    }

    fn mean_net(&self) -> f64 {
        self.net / self.n.max(1) as f64
    }

    fn t(&self) -> f64 {
        if self.n < 2 {
            return 0.0;
        }
        let n = self.n as f64;
        let var = (self.net2 - self.net * self.net / n) / (n - 1.0);
        if var > 0.0 { self.mean_net() / (var / n).sqrt() } else { 0.0 }
    }
}

/// Sample sd of the SIGMA_BARS one-bar close changes ending at each bar (NaN before the first full window).
fn rolling_sigma(close: &[f64]) -> Vec<f64> {
    let mut out = vec![f64::NAN; close.len()];
    let (mut s, mut s2) = (0.0, 0.0);
    for j in 1..close.len() {
        let d = close[j] - close[j - 1];
        s += d;
        s2 += d * d;
        if j > SIGMA_BARS {
            let old = close[j - SIGMA_BARS] - close[j - SIGMA_BARS - 1];
            s -= old;
            s2 -= old * old;
        }
        if j >= SIGMA_BARS {
            let n = SIGMA_BARS as f64;
            out[j] = ((s2 - s * s / n) / (n - 1.0)).max(0.0).sqrt();
        }
    }
    out
}

/// One cell's trades: (entry time, gross, cost). `cost_at(entry time, entry price)` is the round trip.
fn fade(b: &data::Bars, tf: i64, sigma: &[f64], k: usize, z: f64, h: usize, cost_at: &dyn Fn(i64, f64) -> f64) -> Vec<(i64, f64, f64)> {
    let (n, c) = (b.len(), &b.close);
    let need = k + SIGMA_BARS; // bars read before the signal bar
    let mut out = Vec::new();
    let mut i = need;
    while i + h < n {
        // every bar from i - need to i + h present: no gap, weekend or session break inside the window
        let contiguous = b.t[i + h] - b.t[i - need] == (need + h) as i64 * tf;
        let s = sigma[i - k];
        let mv = c[i] - c[i - k];
        if contiguous && s > 0.0 && mv.abs() >= z * s * (k as f64).sqrt() {
            let side = -mv.signum();
            let entry = b.open[i + 1];
            out.push((b.t[i + 1], side * (c[i + h] - entry), cost_at(b.t[i + 1], entry)));
            i += h; // flat again at the close of i + h, the next signal can come from that bar
        } else {
            i += 1;
        }
    }
    out
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    assert!(args.len() == 3, "usage: micro_fade <data dir> <backend dir>");
    let cost_data = costs::CostData::load(Path::new(&args[2])).expect("cost tables");
    println!("symbol\ttf\tk\tz\th\tsplit\tn\tgross\tcost\tnet\tt_net\tgross_over_cost\twin_pct");
    let mut cells: Vec<(String, Acc, Acc)> = Vec::new(); // (label, IS, OOS)
    for sym in SYMBOLS {
        let m1 = data::load_m1(Path::new(&args[1]), sym).expect("M1 bars");
        let cut = m1.t[0] + ((m1.t[m1.len() - 1] - m1.t[0]) as f64 * IS_SHARE) as i64;
        let spec = costs::execution(sym);
        let cost_at = |t: i64, price: f64| {
            cost_data.spread_at(sym, clock::hour(t))
                + spec.slippage_pips * spec.pip_size
                + costs::commission_per_lot(sym, price) * spec.pip_size / spec.pip_value_per_lot
        };
        eprintln!("{sym}: {} M1 bars, IS before {}", m1.len(), clock::iso(cut));
        for (tf_name, tf) in TFS {
            let bars = if tf == 60 { m1.clone() } else { data::resample(&m1, tf) };
            let sigma = rolling_sigma(&bars.close);
            for k in KS {
                for z in ZS {
                    for h in HS {
                        let (mut is, mut oos) = (Acc::default(), Acc::default());
                        for (t, gross, cost) in fade(&bars, tf, &sigma, k, z, h, &cost_at) {
                            if t < cut { is.add(gross, cost) } else { oos.add(gross, cost) }
                        }
                        let label = format!("{sym}\t{tf_name}\t{k}\t{z}\t{h}");
                        for (split, a) in [("IS", is), ("OOS", oos)] {
                            let mean = |x: f64| x / a.n.max(1) as f64;
                            println!(
                                "{label}\t{split}\t{}\t{:.6}\t{:.6}\t{:.6}\t{:.2}\t{:.3}\t{:.1}",
                                a.n, mean(a.gross), mean(a.cost), a.mean_net(), a.t(),
                                if a.cost > 0.0 { a.gross / a.cost } else { 0.0 }, 100.0 * a.wins as f64 / a.n.max(1) as f64
                            );
                        }
                        cells.push((label, is, oos));
                    }
                }
            }
        }
    }
    // Plan's verdict: IS-selected cells (net > 0, t >= 1.645, >= 30 trades) confirmed out of sample at Bonferroni.
    let selected: Vec<&(String, Acc, Acc)> = cells.iter().filter(|c| c.1.n >= 30 && c.1.mean_net() > 0.0 && c.1.t() >= 1.645).collect();
    let bar = if selected.is_empty() { f64::NAN } else { normal::inv_cdf(1.0 - 0.05 / selected.len() as f64) };
    let confirmed: Vec<_> = selected.iter().filter(|c| c.2.n >= 30 && c.2.mean_net() > 0.0 && c.2.t() >= bar).collect();
    let ceiling = cells.iter().map(|c| if c.1.cost > 0.0 { c.1.gross / c.1.cost } else { 0.0 }).fold(f64::NEG_INFINITY, f64::max);
    println!("\ncells {}; IS-selected {}; OOS bar t {:.2}; confirmed {}; best IS gross/cost {:.3}", cells.len(), selected.len(), bar, confirmed.len(), ceiling);
    for c in &selected {
        println!("selected\t{}\tIS n {} net t {:.2}\tOOS n {} net {:.6} t {:.2}", c.0, c.1.n, c.1.t(), c.2.n, c.2.mean_net(), c.2.t());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A price that jumps and comes back: a k=1 fade with h=1 earns the jump back, minus the cost.
    #[test]
    fn fade_takes_the_reversal_and_charges_the_cost() {
        let n = 200;
        let mut close: Vec<f64> = (0..n).map(|i| 100.0 + 0.01 * ((i % 2) as f64)).collect();
        close[150] = 101.0; // excess up at bar 150
        let open: Vec<f64> = (0..n).map(|i| if i == 151 { 101.0 } else { close[i] }).collect();
        close[151] = 100.0; // back down by the next close
        let b = data::Bars { t: (0..n as i64).map(|i| i * 60).collect(), open, high: close.clone(), low: close.clone(), close: close.clone(), volume: vec![0.0; n] };
        let sigma = rolling_sigma(&b.close);
        let trades = fade(&b, 60, &sigma, 1, 4.0, 1, &|_, _| 0.1);
        // the jump, then the drop back (4 sigmas of a window that now holds the jump), nothing after
        assert_eq!(trades.len(), 2, "{trades:?}");
        let (t, gross, cost) = trades[0];
        assert_eq!(t, 151 * 60);
        assert!((gross - 1.0).abs() < 1e-9 && (cost - 0.1).abs() < 1e-12, "short at 101, out at 100: {gross}");
        assert_eq!(trades[1].0, 152 * 60, "flat at the close of 151, long from 152's open");
        assert!(trades[1].1.abs() < 1e-9);
        // a gap inside the window removes the trade
        let mut gapped = b.clone();
        for x in gapped.t.iter_mut().skip(120) {
            *x += 60;
        }
        assert!(fade(&gapped, 60, &sigma, 1, 4.0, 1, &|_, _| 0.1).is_empty());
    }
}

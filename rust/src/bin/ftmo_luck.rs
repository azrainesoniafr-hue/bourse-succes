//! What FTMO's leaderboard top looks like from luck alone (owner, 2026-12-17: "people on the FTMO leaderboard make
//! 50 to 100 % a month, we must reach that"). Research only, nothing in the bot reads it.
//!
//! ftmo_luck [accounts per cell, default 1 000 000]
//!
//! One account = one month of 21 trading days, up to K trades a day, each risking R % of the initial balance (fixed
//! size: FTMO's 5 % daily and 10 % overall limits are on the initial balance, so R stays under 5). A trade wins B times
//! the risk with probability (1 + edge) / (1 + B), so its expectation is `edge` R, costs included. The trader stops for
//! the day when one more loss would reach the daily limit, and the account is lost when a loss reaches -10 %.
//! It keeps trading after any gain (the leaderboard shows running profit). One tab-separated line per cell on stdout.

use botcore::nprandom::Generator;

const DAYS: usize = 21;
const DAILY: f64 = 5.0;
const OVERALL: f64 = 10.0;

#[derive(Clone, Copy)]
struct Cell {
    edge: f64,
    risk: f64,
    payoff: f64,
    per_day: usize,
}

/// One account's month: its final gain in % of the initial balance, and whether it was lost.
fn month(g: &mut Generator, c: Cell) -> (f64, bool) {
    let p = (1.0 + c.edge) / (1.0 + c.payoff);
    let mut bal = 0.0;
    for _ in 0..DAYS {
        let start = bal;
        for _ in 0..c.per_day {
            if start - bal + c.risk >= DAILY {
                break;
            }
            if g.random() < p {
                bal += c.payoff * c.risk;
            } else {
                bal -= c.risk;
                if bal <= -OVERALL {
                    return (-OVERALL, true);
                }
            }
        }
    }
    (bal, false)
}

fn run(c: Cell, n: usize, seed: u32) -> String {
    let mut g = Generator::new(seed);
    let mut finals = Vec::with_capacity(n);
    let mut lost = 0usize;
    for _ in 0..n {
        let (f, l) = month(&mut g, c);
        finals.push(f);
        lost += l as usize;
    }
    finals.sort_by(|a, b| b.partial_cmp(a).unwrap());
    let share = |x: f64| finals.iter().take_while(|&&f| f >= x).count() as f64 / n as f64;
    // The 10th best of a population of `pop` accounts, read from the sample at the same rank share.
    let tenth = |pop: usize| finals[(10 * n / pop).max(1) - 1];
    let mean = finals.iter().sum::<f64>() / n as f64;
    format!(
        "{}\t{}\t{}\t{}\t{:.6}\t{:.6}\t{:.6}\t{:.4}\t{:.1}\t{:.2}\t{:.1}\t{:.1}\t{:.1}",
        c.edge, c.risk, c.payoff, c.per_day,
        share(50.0), share(77.0), share(143.0), lost as f64 / n as f64,
        finals[n / 2], mean, tenth(10_000), tenth(100_000), tenth(300_000)
    )
}

fn main() {
    let n: usize = std::env::args().nth(1).map_or(1_000_000, |a| a.parse().expect("accounts per cell"));
    let mut cells = Vec::new();
    for edge in [0.0, 0.1] {
        for risk in [0.5, 1.0, 2.0, 3.0, 4.0] {
            for payoff in [1.0, 2.0, 3.0] {
                for per_day in [2, 5, 10] {
                    cells.push(Cell { edge, risk, payoff, per_day });
                }
            }
        }
    }
    let threads = std::thread::available_parallelism().map_or(4, |t| t.get());
    let next = std::sync::atomic::AtomicUsize::new(0);
    let mut lines = vec![String::new(); cells.len()];
    let slots: Vec<std::sync::Mutex<&mut String>> = lines.iter_mut().map(std::sync::Mutex::new).collect();
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                if k >= cells.len() {
                    break;
                }
                **slots[k].lock().unwrap() = run(cells[k], n, 2026_1217 + k as u32);
            });
        }
    });
    drop(slots);
    println!("edge_r\trisk_pct\tpayoff\ttrades_per_day\tp_ge_50pct\tp_ge_77pct\tp_ge_143pct\tp_lost\tmedian_pct\tmean_pct\ttop10_of_10k\ttop10_of_100k\ttop10_of_300k");
    for l in lines {
        println!("{l}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mean(c: Cell, n: usize) -> f64 {
        let mut g = Generator::new(7);
        (0..n).map(|_| month(&mut g, c).0).sum::<f64>() / n as f64
    }

    #[test]
    fn zero_edge_is_a_fair_game_and_an_edge_adds_its_trades() {
        // A fair game stopped at the limits stays fair (risk 1 divides the 10 % floor exactly).
        assert!(mean(Cell { edge: 0.0, risk: 1.0, payoff: 2.0, per_day: 5 }, 200_000).abs() < 0.15);
        // One trade a day never meets the daily stop: 21 trades at +0.1 R and 1 % = about +2.1 %.
        assert!((mean(Cell { edge: 0.1, risk: 1.0, payoff: 2.0, per_day: 1 }, 200_000) - 2.1).abs() < 0.2);
    }

    #[test]
    fn the_daily_stop_and_the_floor_hold() {
        let mut g = Generator::new(1);
        for _ in 0..100_000 {
            let (f, lost) = month(&mut g, Cell { edge: 0.0, risk: 4.0, payoff: 3.0, per_day: 10 });
            assert!(f >= -OVERALL && (lost == (f == -OVERALL)));
        }
    }
}

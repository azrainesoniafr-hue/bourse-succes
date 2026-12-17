# FTMO leaderboard top from luck alone (owner, 2026-12-17)

Owner: "people on the FTMO leaderboard make 50 to 100 % a month, we must reach that". Leaderboard pasted on
2026-12-18 (FTMO date): 200 k$ accounts #1 +77 %, #2 +72 %; 10 k 2-step accounts #1 +143 %, #2 +86 %, #3 +66 %.

Question: what does a population of traders with **no edge at all** show at its top after one month under FTMO's
2-step limits? Model fixed before the run, in `rust/src/bin/ftmo_luck.rs` (rule: research computation in Rust):

- 21 trading days, up to K trades a day, each risking R % of the initial balance (FTMO's 5 % daily and 10 % overall
  limits are on the initial balance, so R stays under 5);
- a trade wins B times the risk with probability (1 + edge) / (1 + B): expectation `edge` R a trade, costs included;
- the trader stops for the day when one more loss would reach the daily limit (more lenient than many real traders);
  the account is lost when a loss reaches -10 %; it keeps trading after gains (the leaderboard shows running profit);
- 1 000 000 accounts a cell, 90 cells (edge 0 / +0.1 R, R 0.5-4 %, B 1-3, K 2-10). "Top 10 of 100 k" = the 10th best
  account of a population of 100 000, read at the same rank share in the sample.

Run: `cargo build --release --offline --bin ftmo_luck` in `rust/`, then `target/release/ftmo_luck > luck.tsv`
(3.5 s on 16 threads). Self-check: `cargo test --release --offline --bin ftmo_luck`.

## Results (`luck.tsv`)

No edge, payoff 1:2, 5 trades a day:

| Risk a trade | Month >= +50 % | >= +77 % | Account lost | Median | 10th best of 10 k | of 100 k |
|---|---|---|---|---|---|---|
| 1 % | 0.04 % | 0 | 48 % | -6 % | +46 % | +55 % |
| 2 % | 2.3 % | 0.26 % | 68 % | -10 % | +84 % | +102 % |
| 3 % | 4.7 % | 0.94 % | 68 % | -10 % | +108 % | +135 % |
| 4 % | 7.2 % | 2.5 % | 75 % | -10 % | +140 % | +176 % |

Most aggressive no-edge cell (4 %, 1:3, 10 a day): 4.6 % of accounts above +77 %, 0.9 % above +143 %, 82 % lost,
10th best of 100 k = +268 %.

With a real +0.1 R edge a trade (more than any pair here has shown), 1:2, 5 a day: at 1 % the mean month is
+8.6 % and 26 % of accounts are lost; at 3 %, 12 % of accounts make +50 % and 54 % are lost (median -10 %).

## Reading

- The leaderboard's top (77 %, 72 %, 143 %, 86 %, 66 %) sits inside what zero-skill accounts produce at 2-4 % risk
  a trade: among 10 000 such accounts, the 10th best already makes +84 % to +140 %. The leaderboard says how much
  risk its winners took, not that they have a method; it shows the survivors, never the 68-82 % lost the same month.
- A steady 50 % a month at 1 % risk means +50 R net every month. Measured here: the best unproven account was
  2.2 R a month (2026-11-14); in the power test (2026-12-17) an edge starts to pass at +0.3 R a trade (a minority of draws) and passes surely
  at +0.5 R.
- The only lever that gives such months without an edge is risk, and at that risk most accounts are lost in the
  month. The bot's risk is not changed (AGENTS.md rule 3: owner's explicit decision only).

Nothing in the bot changed, no strategy file touched, no market data read (no trial added to RESEARCH_TRIALS).

# Web sweep 2026-12-17: results (read once, rules unchanged)

`botcore validate <rule> <symbol> 58732` (N = validation_trials() 58 726 + these 6), FTMO M1 bars of backtest-data/m1,
isolated container, Linux botcore built from the commit that adds rust/src/strategies/intraday_momentum.rs.

| Rule | Symbol | Trades | Net R a trade (sd) | t | Same times, random direction: R | Random-entries p | Approved |
|---|---|---|---|---|---|---|---|
| A | USOIL.cash | 259 | -0.167 (0.298) | -9.0 | -0.115 | 0.92 | no |
| A | UKOIL.cash | 252 | -0.156 (0.300) | -8.3 | -0.105 | 0.92 | no |
| B (no Wednesday) | USOIL.cash | 203 | -0.178 (0.298) | -8.5 | -0.113 | 0.97 | no |
| B (no Wednesday) | UKOIL.cash | 197 | -0.166 (0.303) | -7.7 | -0.106 | 1.00 | no |
| silver | XAGUSD | 347 | -0.116 (0.169) | -12.8 | -0.140 | 0.15 | no |
| bitcoin | BTCUSD | 1 398 | -0.078 (0.247) | -11.8 | -0.023 | 0.77 | no |

0 of 6 approved; every pair fails every criterion it can fail (DSR 0, walk-forward 2-9 % of months positive, no year
positive).

Reading:
- Entries at the same clock times with a random direction lose ~0.11 R on oil and silver and ~0.02 R on bitcoin:
  that is the cost of a half-hour trade against a 3-ATR stop. The momentum direction loses more than random on oil
  and bitcoin: on FTMO's 2020-2026 bars the first half-hour does not predict the last one, it leans the other way.
  Silver gains ~0.02 R on random (p 0.15): nothing.
- Oil and silver trade far fewer days than they have (3 to 13 trades a year in 2023-2025, 100+ in 2022 and 2026):
  the simulator refuses trades whose cost passes 15 % of the stop (P3), and in calm years 3 ATR of M15 is too
  near for the spread. A wider stop would not save the rule: for a trade closed by time its t does not depend on the
  stop, and the refused calm days have even smaller moves next to the same spread.
- Live would also refuse these time exits (2026-12-01). Nothing to wire.

# Macro v2 and the Paper-Ready ranking: results (2026-12-20, read once)

Plan and code committed before the run (201df3c). Linux botcore sha256 bf78936c (never deployed), isolated
container, 2026-12-20 12:18 -> 12:29 UTC, 0 errors. Build check: MACRO_RATE_DOLLAR EURUSD at N 59 061 identical to
its 2026-12-19 output (the shared bias code changed nothing).

## Mission 1: 0 of 7 approved
Surprises (actual - consensus): not tested, no consensus history reachable (PLAN.md).

| Rule | Symbol | Trades | Win % | R/trade | t | IS to 2024-10-17: trades, R, t | OOS after: trades, R, t | Criteria 1-11 | DSR | FTMO risk | Approved |
|---|---|---|---|---|---|---|---|---|---|---|---|
| REAL_RATE | EURUSD | 371 | 28 | -0.036 | -0.34 | 267, -0.022, -0.18 | 104, -0.069, -0.35 | 1/11 | 0.0000 | - | no |
| REAL_RATE | USDJPY | 352 | 27 | +0.016 | +0.11 | 250, +0.148, +0.80 | 102, -0.308, -2.22 | 1/11 | 0.0000 | - | no |
| REAL_RATE | XAUUSD | 311 | 27 | -0.039 | -0.34 | 254, -0.048, -0.38 | 57, +0.002, +0.01 | 1/11 | 0.0000 | - | no |
| REAL_RATE | US100.cash | 292 | 29 | +0.099 | +0.72 | 177, +0.212, +1.13 | 115, -0.076, -0.39 | 1/11 | 0.0001 | - | no |
| REAL_RATE | US500.cash | 299 | 27 | -0.012 | -0.09 | 175, +0.210, +1.02 | 124, -0.325, -2.21 | 0/11 | 0.0000 | - | no |
| RATE_DOLLAR_H4 | XAUUSD | 236 | 31 | -0.051 | -0.42 | 183, -0.070, -0.48 | 53, +0.014, +0.07 | 1/11 | 0.0000 | - | no |
| RATE_DOLLAR_H4 | BTCUSD | 224 | 29 | -0.101 | -0.72 | 135, -0.045, -0.21 | 89, -0.186, -1.35 | 0/11 | 0.0000 | - | no |

- The H4 stop does unblock the minimum lot: XAUUSD 31 -> 236 trades, BTCUSD 35 -> 224. Both still lose.
- Real yields: the in-sample gains on USDJPY, US100 and US500 (t 0.8-1.1) turn into losses out of sample (USDJPY
  and US500 t -2.2). Win rate 27-29 % with the tight stop; FTMO criteria fail at every risk ("-").

## Mission 2: Paper-Ready ranking (rank.py, descriptive)
461 pairs with trades (396 nightly of 2026-12-20, 77 of 2026-12-18, 36 + 7 macro); 287 with >= 30 OOS trades.
**The rule keeps 5 pairs; zero-edge trades (each pair's own OOS R with random signs) would pass 12.7 on average.**
Fewer pairs pass than luck alone predicts: real pairs lose to costs, so they pass less often than coin flips. 4 of
the 5 lose in sample.

| Pair | OOS trades | OOS Sharpe | PF | Max DD % at 0.5 % | IS trades, R, t | Criteria 1-11 | Approved |
|---|---|---|---|---|---|---|---|
| PROP_IBS US30.cash | 91 | 1.48 | 2.78 | 0.8 | 203, +0.016, +0.62 | 10/11 | no |
| ASIAN_RANGE USDJPY | 97 | 1.27 | 1.55 | 4.5 | 249, -0.073, -0.73 | 1/11 | no |
| MACRO_RELEASE_DRIFT AUDJPY | 35 | 1.11 | 2.07 | 0.4 | 41, -0.007, -0.11 | 4/11 | no |
| ASIAN_RANGE XAUUSD | 68 | 1.09 | 1.54 | 2.9 | 40, -0.228, -1.37 | 4/11 | no |
| TJR_STRATEGY BTCUSD | 84 | 1.04 | 1.50 | 4.5 | 121, -0.107, -0.68 | 5/11 | no |

All 5 pass the 0.70 correlation filter. Together, out of sample (summed, no position cap): 375 trades, Sharpe 2.31,
PF 1.60, max DD 6.4 % at 0.5 %, +45.8 % in 2.06 years. That figure is the best 5 of 287 picked on the very
window it is measured on; the luck baseline says it is what selection alone produces.

Paper: the 54 paper accounts (each bot strategy and research rule on the 18 symbols) already run these four non-macro
pairs since 2026-11; forward (criterion 13, since 2026-11-07): ASIAN_RANGE USDJPY 3 trades, ASIAN_RANGE XAUUSD 2,
TJR BTCUSD 2, PROP_IBS US30 1. MACRO_RELEASE_DRIFT is Rust research only and not in paper.

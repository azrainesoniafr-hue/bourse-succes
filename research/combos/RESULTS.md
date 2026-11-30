# Results (2026-11-30), read once, plan unchanged (PLAN.md, commit 02fb231)

Validator of the bot, every condition, FTMO M1 to 2026-11-06, 32 136 trials (Deflated Sharpe needs t of about 5.8).
`run_validation.py` in the bot image, no network, 14 pairs in about 4 minutes on 4 processes.

| Pair | Trades | t | IS Sharpe / p | WF Sharpe / p / months + | DSR | Random entries p | Approved |
|---|---|---|---|---|---|---|---|
| GOLD_COMBO_CHALOM x XAUUSD | 507 | 2.43 | 0.93 / 0.011 | 0.54 / 0.058 / 38 % | 0.03 | 0.33 | no |
| IBS_CHALOM x US500.cash | 195 | 0.68 | 0.30 / 0.24 | 0.43 / 0.18 / 41 % | 0.00 | 0.12 | no |
| IBS_CHALOM x US30.cash | 272 | 0.45 | 0.17 / 0.31 | 0.43 / 0.15 / 37 % | 0.00 | 0.20 | no |
| OVERNIGHT_CHALOM x US100.cash | 707 | 0.34 | 0.15 / 0.35 | 0.13 / 0.38 / 24 % | 0.00 | 0.13 | no |
| IBS_CHALOM x US100.cash | 193 | 0.21 | 0.09 / 0.36 | 0.18 / 0.32 / 34 % | 0.00 | 0.14 | no |
| TURNAROUND_TUESDAY_CHALOM x US100.cash | 89 | -0.36 | -0.16 / 0.64 | 0.12 / 0.40 / 16 % | 0 | 0.44 | no |
| INDEX_MR_COMBO_CHALOM x US100.cash | 859 | -0.37 | -0.16 / 0.66 | 0.03 / 0.47 / 34 % | 0 | 0.29 | no |
| TURNAROUND_TUESDAY_CHALOM x US500.cash | 90 | -0.62 | -0.27 / 0.78 | -0.10 / 0.60 / 17 % | 0 | 0.56 | no |
| OVERNIGHT_CHALOM x US500.cash | 698 | -0.83 | -0.37 / 0.78 | -0.31 / 0.76 / 24 % | 0 | 0.09 | no |
| GOLD_EVENING_CHALOM x XAUUSD | 799 | -1.16 | -0.44 / 0.89 | -0.70 / 0.97 / 18 % | 0 | 0.74 | no |
| INDEX_MR_COMBO_CHALOM x US500.cash | 853 | -1.17 | -0.52 / 0.91 | -0.50 / 0.89 / 28 % | 0 | 0.59 | no |
| TURNAROUND_TUESDAY_CHALOM x US30.cash | 126 | -1.54 | -0.59 / 0.97 | -0.47 / 0.89 / 22 % | 0 | 0.96 | no |
| INDEX_MR_COMBO_CHALOM x US30.cash | 1 192 | -2.42 | -0.93 / 1.00 | -1.00 / 0.99 / 27 % | 0 | 0.82 | no |
| OVERNIGHT_CHALOM x US30.cash | 978 | -2.47 | -0.95 / 1.00 | -0.95 / 0.99 / 22 % | 0 | 0.31 | no |

0 of 14 approved. No combo beats its best part by more than noise: GOLD_COMBO 2.43 vs EMA_PULLBACK alone 2.28, and adding
gold evening trades took its random-entries test from p 0.045 (EMA_PULLBACK alone) to 0.33. The index combos are worse
than their parts (one position a symbol: the parts block each other).

The gold rule published on 2026-11-06 (+2.74 bp, t 2.86 on 2011-2026 Deriv data) gives t -1.16 on FTMO bars 2020-2026
with the validator's costs; 799 trades of 1 348 signals, the others refused because the 0.01 lot already risks more
than 0.5 % of 10 000 $ behind a 2.3 % stop once in drawdown (live's sizing rule).

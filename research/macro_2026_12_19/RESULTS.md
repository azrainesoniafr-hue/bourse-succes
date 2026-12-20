# Two macro rules on FRED data, 18 FTMO symbols: results (2026-12-20, read once)

Plan and code committed before the run (7edf9ba). 36 pairs, `botcore validate` at N 59 061, isolated container,
Linux botcore sha256 7281f513 (never deployed), 2026-12-19 23:22 -> 2026-12-20 00:03 UTC, 0 errors. Build check:
PROP_IBS EURJPY at N 58 809 identical to the 2026-12-18 output (271 trades). Nothing changed after the results.

## Verdict
**0 of 36 approved.** No pair is near: best t 1.34 (MACRO_RELEASE_DRIFT US100.cash, 60 trades, 4/11 criteria,
DSR 0.0003); 12 of the 35 pairs with >= 30 trades are positive, none with t > 1.645, none with in-sample t > 1.645.
Mean R a trade: MACRO_RATE_DOLLAR -0.014 (17 pairs), MACRO_RELEASE_DRIFT -0.037 (18 pairs). Both look like zero
edge minus costs.

Priority symbols of the prompt:

| Symbol | RATE_DOLLAR: trades, R, t | RELEASE_DRIFT: trades, R, t |
|---|---|---|
| XAUUSD | 31, -0.031, -0.46 (none after 2023-09) | 52, -0.037, -0.67 |
| USDJPY | 127, +0.022, +0.49 | 76, -0.069, -1.45 |
| EURUSD | 125, +0.008, +0.19 | 76, -0.079, -1.38 |
| US100.cash | 105, -0.005, -0.10 | 60, +0.113, +1.34 |
| US500.cash | 102, +0.002, +0.04 | 60, +0.058, +0.74 |

## All pairs (read_results.py)

| Rule | Symbol | Trades | Win % | R/trade | t | IS to 2024-10-17: trades, R, t | OOS after: trades, R, t | Criteria 1-11 | DSR | FTMO risk | Approved |
|---|---|---|---|---|---|---|---|---|---|---|---|
| RATE_DOLLAR | EURUSD | 125 | 48 | +0.008 | +0.19 | 85, +0.009, +0.18 | 40, +0.004, +0.07 | 3/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | GBPUSD | 126 | 51 | +0.015 | +0.40 | 85, +0.047, +0.91 | 41, -0.050, -1.14 | 3/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | USDJPY | 127 | 46 | +0.022 | +0.49 | 86, +0.025, +0.40 | 41, +0.014, +0.35 | 5/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | EURJPY | 129 | 47 | +0.009 | +0.23 | 87, +0.011, +0.20 | 42, +0.006, +0.12 | 3/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | GBPJPY | 128 | 48 | -0.014 | -0.34 | 87, -0.032, -0.57 | 41, +0.025, +0.57 | 3/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | XAUUSD | 31 | 52 | -0.031 | -0.46 | 31, -0.031, -0.46 | 0, +0.000, +0.00 | 4/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | XAGUSD | 3 | 33 | -0.168 | -0.99 | 3, -0.168, -0.99 | 0, +0.000, +0.00 | 0/11 | 0.0000 | - | no |
| RATE_DOLLAR | US30.cash | 133 | 46 | -0.012 | -0.28 | 90, +0.026, +0.45 | 43, -0.093, -1.55 | 2/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | US100.cash | 105 | 50 | -0.005 | -0.10 | 62, -0.005, -0.06 | 43, -0.007, -0.09 | 4/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | AUDUSD | 131 | 47 | -0.047 | -1.44 | 90, -0.042, -0.96 | 41, -0.058, -1.39 | 2/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | NZDUSD | 129 | 51 | -0.034 | -0.89 | 88, +0.001, +0.02 | 41, -0.110, -1.95 | 2/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | US500.cash | 102 | 51 | +0.002 | +0.04 | 59, +0.052, +0.61 | 43, -0.066, -0.87 | 3/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | USDCAD | 127 | 55 | +0.018 | +0.41 | 87, +0.045, +0.81 | 40, -0.042, -0.65 | 2/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | USDCHF | 124 | 52 | +0.040 | +0.97 | 84, +0.032, +0.59 | 40, +0.056, +1.01 | 3/11 | 0.0001 | 1.0 | no |
| RATE_DOLLAR | AUDJPY | 128 | 46 | +0.025 | +0.52 | 87, +0.022, +0.34 | 41, +0.031, +0.48 | 3/11 | 0.0000 | 1.0 | no |
| RATE_DOLLAR | BTCUSD | 35 | 34 | -0.149 | -1.28 | 35, -0.149, -1.28 | 0, +0.000, +0.00 | 2/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | USOIL.cash | 119 | 54 | -0.027 | -0.53 | 74, -0.003, -0.04 | 45, -0.066, -0.80 | 3/11 | 0.0000 | 0.5 | no |
| RATE_DOLLAR | UKOIL.cash | 104 | 51 | -0.061 | -1.13 | 59, -0.052, -0.77 | 45, -0.073, -0.83 | 3/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | EURUSD | 76 | 42 | -0.079 | -1.38 | 41, +0.007, +0.08 | 35, -0.180, -2.48 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | GBPUSD | 76 | 46 | -0.078 | -1.70 | 41, -0.043, -0.62 | 35, -0.120, -2.07 | 2/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | USDJPY | 76 | 46 | -0.069 | -1.45 | 41, -0.023, -0.31 | 35, -0.123, -2.16 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | EURJPY | 75 | 44 | -0.077 | -1.73 | 40, -0.157, -2.50 | 35, +0.014, +0.23 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | GBPJPY | 76 | 39 | -0.055 | -1.29 | 41, -0.136, -2.61 | 35, +0.041, +0.62 | 2/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | XAUUSD | 52 | 62 | -0.037 | -0.67 | 40, -0.072, -1.11 | 12, +0.083, +0.89 | 3/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | XAGUSD | 54 | 46 | -0.043 | -1.17 | 39, -0.051, -1.20 | 15, -0.022, -0.30 | 2/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | US30.cash | 76 | 51 | -0.009 | -0.13 | 41, +0.017, +0.19 | 35, -0.039, -0.44 | 3/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | US100.cash | 60 | 55 | +0.113 | +1.34 | 25, +0.195, +1.44 | 35, +0.054, +0.50 | 4/11 | 0.0003 | 1.0 | no |
| RELEASE_DRIFT | AUDUSD | 76 | 50 | -0.073 | -1.35 | 41, -0.002, -0.02 | 35, -0.157, -2.17 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | NZDUSD | 76 | 36 | -0.109 | -2.15 | 41, -0.030, -0.40 | 35, -0.202, -3.20 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | US500.cash | 60 | 57 | +0.058 | +0.74 | 25, +0.099, +0.72 | 35, +0.028, +0.30 | 3/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | USDCAD | 76 | 49 | -0.060 | -1.14 | 41, -0.088, -1.12 | 35, -0.027, -0.40 | 2/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | USDCHF | 76 | 41 | -0.099 | -2.04 | 41, -0.051, -0.68 | 35, -0.154, -2.76 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | AUDJPY | 76 | 49 | +0.046 | +0.96 | 41, -0.007, -0.11 | 35, +0.108, +1.59 | 4/11 | 0.0003 | 1.0 | no |
| RELEASE_DRIFT | BTCUSD | 60 | 40 | -0.092 | -1.54 | 25, -0.070, -0.61 | 35, -0.108, -1.74 | 2/11 | 0.0000 | 0.5 | no |
| RELEASE_DRIFT | USOIL.cash | 71 | 42 | -0.004 | -0.18 | 36, +0.004, +0.11 | 35, -0.012, -0.41 | 2/11 | 0.0000 | 1.0 | no |
| RELEASE_DRIFT | UKOIL.cash | 60 | 52 | +0.002 | +0.10 | 25, +0.032, +0.83 | 35, -0.019, -0.65 | 4/11 | 0.0000 | 1.0 | no |

"FTMO risk" is the highest risk among 1/0.5/0.25 % at which criteria 10-11 pass. Walk-forward: 3 pairs reach >= 50 % of >= 12 windows (RATE_DOLLAR
XAUUSD 71 % of 17, RELEASE_DRIFT XAUUSD 59 % of 22, US30 53 % of 30), all with p >= 0.52; the lowest p is RELEASE_DRIFT
US100 (44 % of 18, p 0.08). No pair passes both walk-forward criteria.

## Read with the table
- RATE_DOLLAR on XAUUSD, XAGUSD and BTCUSD stops trading (last entries 2023-09, 2020-01 and 2024-02): consistent
  with the account rule shared with live (min lot above 1 % of the 10 000 account = trade refused) once 3 daily ATR
  grow; the same rule would bind a 10 000 FTMO account. Not changed after the results.
- US30/US100/US500, BTCUSD and UKOIL M1 start 2021-09: fewer release days in sample (25 vs 41).
- RELEASE_DRIFT is negative on 14 of 18 symbols; out of sample it loses with t -2.1 to -3.2 on EURUSD, GBPUSD,
  USDJPY, AUDUSD, NZDUSD and USDCHF.
- RATE_DOLLAR holds a median 5 days, about 125 trades in 6.8 years on FX: its R a trade is within +/-0.05 of zero
  on every FX pair.

## Files
Outputs in the session scratchpad (`mega/macro_out/`, not kept); this table is the record. Data: 8 FRED series in
`backtest-data/macro/` (ignored by git, rebuilt by `backend/data/fetch_macro_openbb.py`), fetched 2026-12-19.

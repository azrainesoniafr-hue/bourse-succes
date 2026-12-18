# 7 prop-study rules on 11 FTMO symbols: results (read once, rules unchanged)

Plan: `PLAN.md` (13769dd), reader `read_results.py` (371932d), both committed before any result was read.
`botcore validate <rule> <symbol> 58809 /backtest-data /app`, FTMO M1 bars 2020-2026, isolated container, Linux
botcore a59e1fa7 built from 13769dd (not deployed). 77 outputs, 0 errors.

**0 of 77 approved.** 73 pairs have >= 30 trades: 16 positive, 3 with t > 1.645, best t 2.14, mean -0.050 R a trade.

## Correction to the plan's premise
`PLAN.md` says these pairs never ran. They did, once: the study's "second universe" of 2026-11-11
(`research/prop_strategies/results/REPORT.md`, section "Second univers") ran its 15 rules on the 18 FTMO symbols,
on FTMO M15 bars from late 2022 (symbols picked on 2022-11 -> 2024-11, read on 2024-11 -> 2026-11; one row per
rule, 18 symbol columns, in `portfolio_ftmo.log`): of these 77 cells none was kept on the first half. And IBS on US30.cash ran on 2026-11-09 (FTMO daily bars, exit "ibs"):
+0.031 R, p 0.19. Today's run is new in what it measures: the validator's 12 criteria on 2020-2026 M1, not the
cells. Found after the results were read; it changes no verdict.

## Checks
- PROP_IBS EURJPY equals the disclosed probe run with the deployed botcore (all fields but `validated_at`):
  the new build changed nothing for a rule without its own exit.
- EMA_PULLBACK XAUUSD identical with deployed and new botcore (before the run): bot strategies unchanged.
- The rule exit is used (deployed botcore, which has none, on UKOIL.cash, after the run): DONCHIAN 44 trades
  without it -> 264 with it; RSI2 5 trades held 1 836 h median -> 55 held 69 h; TTM_SQUEEZE 92 held 82 h -> 224
  held 21 h. Without it a position runs to its stop or the 20 R placeholder and blocks the next signals.

## By rule (pairs with >= 30 trades)
| Rule | Pairs | Positive | Mean R a trade | Trades |
|---|---|---|---|---|
| TURTLE_SOUP | 9 | 2 | -0.107 | 2 041 |
| ASIAN_BREAKOUT | 11 | 0 | -0.060 | 13 499 |
| NR7 | 11 | 3 | -0.018 | 2 494 |
| DONCHIAN | 11 | 2 | -0.083 | 3 579 |
| RSI2 | 10 | 5 | -0.005 | 634 |
| IBS | 10 | 1 | -0.043 | 3 058 |
| TTM_SQUEEZE | 11 | 3 | -0.041 | 7 563 |

## The one pair near the line: PROP_IBS US30.cash
294 trades 2020-2026, +0.061 R a trade, t 2.14, 10 of 11 criteria (IS Sharpe 0.66, IS p 0.036, WF 53 % of 74
windows, WF p 0.025, years 71 %, without best 5 +337 $, random entries p 0.020, exits +/-20 % all positive, FTMO
1 %: 63 passes, 0 breaches in 83 tries, **median 1 226 days to pass**). Fails DSR: 0.0006 against 0.95 (N 58 809).
Shuffled prices not run (candidates only). Last 30 %: 89 trades, PF 2.84, Sharpe 1.51, DD 0.7 % at 0.5 %: the
prompt's mission-3 rule passes. Forward (criterion 13): paper PROP_IBS US30.cash has 1 trade since 2026-11-15
(-25 $).

Why it is not a find:
- Out of 73 zero-edge pairs, the best t is >= 2.14 70 % of the time (simulated median 2.35).
- The mission-3 rule lets 0.27-0.40 % of zero-edge settings through: P(>= 1 of 73) ~ 25 %.
- Second look at this pair: exit "ibs" on 2026-11-09 gave +0.031 R, p 0.19; exit "next" today +0.061 R.
- IBS long on US indices is the study's known weak lead (US100, rejected on DSR in `prop_strategies/results/REPORT.md`):
  the same effect on a third index, not a new one. And 3.4 years median to pass one challenge.

## All pairs
| Rule | Symbol | Trades | Win % | R/trade | t | Criteria 1-11 | DSR | FTMO risk | Approved | Last 30 %: trades, PF, Sharpe, DD % | Mission-3 rule |
|---|---|---|---|---|---|---|---|---|---|---|---|
| TURTLE_SOUP | EURJPY | 325 | 38 | -0.055 | -0.80 | 0/11 | 0.0000 | - | no | 98, 0.79, -0.72, 9.3 | - |
| TURTLE_SOUP | XAGUSD | 32 | 28 | -0.241 | -1.14 | 2/11 | 0.0000 | 0.5 | no | 10, 0.35, -1.98, 2.7 | - |
| TURTLE_SOUP | US30.cash | 339 | 37 | +0.026 | +0.35 | 3/11 | 0.0000 | 0.25 | no | 102, 1.03, 0.09, 9.5 | - |
| TURTLE_SOUP | USOIL.cash | 19 | 32 | +0.043 | +0.15 | 2/11 | 0.0000 | - | no | 6, 0.93, -0.14, 0.3 | - |
| TURTLE_SOUP | UKOIL.cash | 21 | 33 | -0.130 | -0.58 | 2/11 | 0.0000 | 1.0 | no | 7, 0.57, -0.48, 0.4 | - |
| TURTLE_SOUP | BTCUSD | 130 | 44 | +0.121 | +1.08 | 6/11 | 0.0004 | 0.5 | no | 39, 1.15, 0.31, 2.9 | - |
| TURTLE_SOUP | AUDUSD | 284 | 36 | -0.089 | -1.23 | 0/11 | 0.0000 | - | no | 86, 0.65, -1.10, 8.7 | - |
| TURTLE_SOUP | USDCAD | 225 | 28 | -0.304 | -3.99 | 0/11 | 0.0000 | - | no | 68, 0.56, -1.32, 10.3 | - |
| TURTLE_SOUP | USDCHF | 314 | 34 | -0.168 | -2.50 | 0/11 | 0.0000 | - | no | 95, 1.10, 0.25, 4.2 | - |
| TURTLE_SOUP | NZDUSD | 202 | 35 | -0.112 | -1.34 | 2/11 | 0.0000 | 0.25 | no | 61, 0.82, -0.42, 4.8 | - |
| TURTLE_SOUP | AUDJPY | 190 | 32 | -0.144 | -1.70 | 0/11 | 0.0000 | - | no | 57, 0.55, -1.43, 8.9 | - |
| ASIAN_BREAKOUT | EURJPY | 1622 | 44 | -0.021 | -0.83 | 0/11 | 0.0000 | - | no | 487, 0.97, -0.22, 7.5 | - |
| ASIAN_BREAKOUT | XAGUSD | 354 | 45 | -0.038 | -0.79 | 3/11 | 0.0000 | 0.25 | no | 107, 0.94, -0.21, 4.9 | - |
| ASIAN_BREAKOUT | US30.cash | 1675 | 38 | -0.001 | -0.03 | 0/11 | 0.0000 | - | no | 503, 0.96, -0.32, 18.3 | - |
| ASIAN_BREAKOUT | USOIL.cash | 310 | 41 | -0.086 | -1.38 | 0/11 | 0.0000 | - | no | 93, 1.20, 1.00, 1.1 | - |
| ASIAN_BREAKOUT | UKOIL.cash | 325 | 39 | -0.095 | -1.57 | 0/11 | 0.0000 | - | no | 98, 1.14, 0.74, 1.5 | - |
| ASIAN_BREAKOUT | BTCUSD | 1261 | 41 | -0.045 | -1.57 | 0/11 | 0.0000 | - | no | 379, 0.82, -1.35, 15.1 | - |
| ASIAN_BREAKOUT | AUDUSD | 1539 | 43 | -0.063 | -2.56 | 0/11 | 0.0000 | - | no | 462, 0.84, -1.07, 20.5 | - |
| ASIAN_BREAKOUT | USDCAD | 1658 | 37 | -0.122 | -4.34 | 0/11 | 0.0000 | - | no | 498, 0.94, -0.46, 21.0 | - |
| ASIAN_BREAKOUT | USDCHF | 1689 | 38 | -0.073 | -2.52 | 0/11 | 0.0000 | - | no | 507, 1.00, -0.02, 17.8 | - |
| ASIAN_BREAKOUT | NZDUSD | 1583 | 43 | -0.067 | -2.79 | 0/11 | 0.0000 | - | no | 475, 0.88, -0.82, 20.0 | - |
| ASIAN_BREAKOUT | AUDJPY | 1483 | 43 | -0.050 | -2.13 | 0/11 | 0.0000 | - | no | 445, 0.87, -0.87, 18.3 | - |
| NR7 | EURJPY | 276 | 49 | +0.098 | +1.74 | 9/11 | 0.0021 | 0.5 | no | 83, 0.90, -0.30, 3.9 | - |
| NR7 | XAGUSD | 117 | 45 | -0.028 | -0.35 | 2/11 | 0.0000 | 0.5 | no | 36, 1.18, 0.27, 1.9 | - |
| NR7 | US30.cash | 265 | 49 | +0.021 | +0.36 | 2/11 | 0.0000 | 0.25 | no | 80, 1.06, 0.14, 3.3 | - |
| NR7 | USOIL.cash | 170 | 52 | -0.019 | -0.33 | 3/11 | 0.0000 | 0.5 | no | 52, 0.67, -0.76, 1.6 | - |
| NR7 | UKOIL.cash | 167 | 51 | -0.052 | -0.87 | 2/11 | 0.0000 | 0.5 | no | 51, 0.55, -1.18, 1.6 | - |
| NR7 | BTCUSD | 244 | 39 | -0.043 | -0.65 | 2/11 | 0.0000 | 0.25 | no | 74, 0.69, -0.99, 4.6 | - |
| NR7 | AUDUSD | 244 | 45 | -0.110 | -2.00 | 2/11 | 0.0000 | 0.25 | no | 74, 1.13, 0.28, 3.6 | - |
| NR7 | USDCAD | 255 | 47 | -0.018 | -0.32 | 3/11 | 0.0000 | 0.25 | no | 77, 0.88, -0.33, 6.9 | - |
| NR7 | USDCHF | 259 | 42 | -0.088 | -1.67 | 2/11 | 0.0000 | 0.25 | no | 78, 1.11, 0.23, 2.7 | - |
| NR7 | NZDUSD | 245 | 47 | -0.040 | -0.70 | 2/11 | 0.0000 | 0.25 | no | 74, 0.86, -0.37, 3.3 | - |
| NR7 | AUDJPY | 252 | 53 | +0.086 | +1.51 | 5/11 | 0.0018 | 0.5 | no | 76, 0.94, -0.15, 2.8 | - |
| DONCHIAN | EURJPY | 334 | 30 | -0.061 | -0.65 | 0/11 | 0.0000 | - | no | 101, 0.59, -1.33, 14.4 | - |
| DONCHIAN | XAGUSD | 262 | 31 | -0.010 | -0.09 | 3/11 | 0.0000 | 0.25 | no | 79, 0.98, -0.06, 4.6 | - |
| DONCHIAN | US30.cash | 355 | 29 | -0.161 | -2.19 | 0/11 | 0.0000 | - | no | 107, 0.20, -5.66, 28.5 | - |
| DONCHIAN | USOIL.cash | 296 | 31 | -0.160 | -1.69 | 0/11 | 0.0000 | - | no | 89, 1.06, 0.10, 3.9 | - |
| DONCHIAN | UKOIL.cash | 264 | 29 | -0.154 | -1.43 | 0/11 | 0.0000 | - | no | 80, 1.16, 0.25, 2.6 | - |
| DONCHIAN | BTCUSD | 335 | 30 | +0.059 | +0.46 | 1/11 | 0.0000 | - | no | 101, 0.94, -0.12, 5.9 | - |
| DONCHIAN | AUDUSD | 373 | 28 | -0.224 | -3.54 | 0/11 | 0.0000 | - | no | 112, 0.72, -0.85, 13.3 | - |
| DONCHIAN | USDCAD | 332 | 31 | -0.008 | -0.08 | 1/11 | 0.0000 | - | no | 100, 1.54, 0.96, 6.4 | - |
| DONCHIAN | USDCHF | 342 | 30 | -0.078 | -0.87 | 0/11 | 0.0000 | - | no | 103, 0.85, -0.35, 8.8 | - |
| DONCHIAN | NZDUSD | 351 | 31 | -0.146 | -2.18 | 0/11 | 0.0000 | - | no | 106, 0.85, -0.41, 11.3 | - |
| DONCHIAN | AUDJPY | 335 | 30 | +0.034 | +0.32 | 0/11 | 0.0000 | - | no | 101, 0.68, -1.06, 11.9 | - |
| RSI2 | EURJPY | 65 | 71 | +0.082 | +1.73 | 6/11 | 0.0025 | 1.0 | no | 20, 19.02, 2.38, 0.0 | - |
| RSI2 | XAGUSD | 2 | 50 | -0.236 | -0.30 | 0/11 | 0.0000 | - | no | 1, -, -, - | - |
| RSI2 | US30.cash | 80 | 69 | +0.058 | +1.20 | 5/11 | 0.0014 | 1.0 | no | 24, 1.51, 0.56, 0.5 | - |
| RSI2 | USOIL.cash | 55 | 62 | +0.015 | +0.33 | 3/11 | 0.0000 | 1.0 | no | 17, 0.79, -0.26, 0.5 | - |
| RSI2 | UKOIL.cash | 55 | 60 | -0.041 | -0.72 | 3/11 | 0.0000 | 1.0 | no | 17, 0.77, -0.33, 0.9 | - |
| RSI2 | BTCUSD | 31 | 68 | -0.034 | -0.38 | 4/11 | 0.0000 | 1.0 | no | 10, 0.43, -0.55, 1.0 | - |
| RSI2 | AUDUSD | 64 | 62 | -0.013 | -0.26 | 2/11 | 0.0000 | 1.0 | no | 20, 0.78, -0.28, 0.7 | - |
| RSI2 | USDCAD | 66 | 58 | -0.055 | -0.96 | 3/11 | 0.0000 | 1.0 | no | 20, 0.20, -2.21, 3.2 | - |
| RSI2 | USDCHF | 65 | 51 | -0.085 | -1.85 | 2/11 | 0.0000 | 1.0 | no | 20, 2.24, 1.10, 0.2 | - |
| RSI2 | NZDUSD | 76 | 64 | +0.019 | +0.46 | 4/11 | 0.0001 | 1.0 | no | 23, 0.58, -0.75, 1.5 | - |
| RSI2 | AUDJPY | 77 | 70 | +0.003 | +0.06 | 4/11 | 0.0000 | 1.0 | no | 24, 1.21, 0.25, 1.2 | - |
| IBS | EURJPY | 271 | 39 | -0.076 | -3.72 | 2/11 | 0.0000 | 0.25 | no | 82, 0.63, -1.02, 2.6 | - |
| IBS | XAGUSD | 12 | 33 | -0.204 | -1.55 | 1/11 | 0.0000 | - | no | 4, 1.90, 0.27, 0.2 | - |
| IBS | US30.cash | 294 | 56 | +0.061 | +2.14 | 10/11 | 0.0006 | 1.0 | no | 89, 2.84, 1.51, 0.7 | pass |
| IBS | USOIL.cash | 252 | 48 | -0.026 | -1.25 | 2/11 | 0.0000 | 0.5 | no | 76, 0.71, -0.72, 1.7 | - |
| IBS | UKOIL.cash | 228 | 49 | -0.014 | -0.64 | 3/11 | 0.0000 | 1.0 | no | 69, 0.74, -0.69, 1.6 | - |
| IBS | BTCUSD | 160 | 55 | -0.003 | -0.10 | 3/11 | 0.0000 | 1.0 | no | 48, 0.72, -0.51, 1.3 | - |
| IBS | AUDUSD | 377 | 45 | -0.049 | -3.01 | 2/11 | 0.0000 | 0.25 | no | 114, 0.94, -0.18, 2.0 | - |
| IBS | USDCAD | 425 | 41 | -0.044 | -3.17 | 2/11 | 0.0000 | 0.25 | no | 128, 0.68, -1.09, 3.6 | - |
| IBS | USDCHF | 399 | 34 | -0.119 | -7.50 | 2/11 | 0.0000 | 0.25 | no | 120, 0.37, -2.59, 5.4 | - |
| IBS | NZDUSD | 382 | 40 | -0.068 | -4.32 | 2/11 | 0.0000 | 0.25 | no | 115, 0.60, -1.49, 3.2 | - |
| IBS | AUDJPY | 270 | 42 | -0.091 | -4.29 | 2/11 | 0.0000 | 0.25 | no | 81, 0.51, -1.52, 3.0 | - |
| TTM_SQUEEZE | EURJPY | 836 | 34 | +0.025 | +0.61 | 1/11 | 0.0001 | - | no | 251, 0.97, -0.12, 12.3 | - |
| TTM_SQUEEZE | XAGUSD | 317 | 33 | -0.065 | -1.21 | 0/11 | 0.0000 | - | no | 96, 0.84, -0.44, 5.7 | - |
| TTM_SQUEEZE | US30.cash | 772 | 30 | -0.045 | -1.18 | 0/11 | 0.0000 | - | no | 232, 0.83, -0.68, 13.0 | - |
| TTM_SQUEEZE | USOIL.cash | 298 | 33 | -0.069 | -1.39 | 2/11 | 0.0000 | 0.25 | no | 90, 0.92, -0.18, 1.8 | - |
| TTM_SQUEEZE | UKOIL.cash | 224 | 36 | +0.037 | +0.55 | 2/11 | 0.0001 | 0.5 | no | 68, 1.70, 0.91, 0.9 | - |
| TTM_SQUEEZE | BTCUSD | 1006 | 29 | -0.000 | -0.01 | 2/11 | 0.0000 | - | no | 302, 0.98, -0.10, 6.6 | - |
| TTM_SQUEEZE | AUDUSD | 788 | 30 | -0.073 | -2.12 | 0/11 | 0.0000 | - | no | 237, 0.73, -1.21, 14.9 | - |
| TTM_SQUEEZE | USDCAD | 842 | 29 | -0.067 | -1.89 | 1/11 | 0.0000 | - | no | 253, 0.90, -0.41, 9.0 | - |
| TTM_SQUEEZE | USDCHF | 879 | 28 | -0.086 | -2.21 | 0/11 | 0.0000 | - | no | 264, 0.77, -1.02, 13.6 | - |
| TTM_SQUEEZE | NZDUSD | 778 | 29 | -0.122 | -3.72 | 0/11 | 0.0000 | - | no | 234, 0.67, -1.56, 16.7 | - |
| TTM_SQUEEZE | AUDJPY | 823 | 35 | +0.013 | +0.35 | 1/11 | 0.0000 | - | no | 247, 0.76, -1.18, 15.1 | - |

77 pairs read, 0 missing/errors []
approved 0; >= 30 trades 73, of which positive 16, t > 1.645: 3, best t 2.14; mission-3 rule passes 1
mean R a trade over pairs with >= 30 trades: -0.050

# Edge campaign, family 1: daily trend following on 47 FTMO instruments, results (2026-12-23, read once)

Rule: Turtle System 2, PLAN_FAMILY1.md. Plan, costs and test committed before any bar was fetched (a9184ca, 85a726b),
neither changed after. FTMO D1, 2018-01-01 to 2026-12-22, 1 341 trades. An independent pandas version finds the same 1 341
trades (largest gap 5e-14 R), the same gate 1 and 2 figures, and p = 0.24 on its own random draw.

## Verdict: no real gross edge, REJECTED for good

| | Gross | Net |
|---|---|---|
| R a trade | +0.049 | -0.225 |
| Portfolio, 454 weeks | +5.00 R, Sharpe +0.26, t +0.76 | -5.87 R, Sharpe -0.30, t -0.89 |
| Before 2024-10-17 | +3.71 R | -3.89 R |
| From 2024-10-17 (OOS) | +1.29 R | -1.98 R |

Gate 1: 2 of 4. Gate 2: 0 of 3. The validator's criteria: 0 of the 11 that could be run, 13 unchanged.

### Gate 1: a real gross edge (all four needed)
- 1. weekly gross t +0.764 >= 2.0: **FAIL**
- 2. gross before 2024-10-17 +3.71 R, from it +1.29 R, both > 0: **PASS**
- 3. against random weeks p 0.2547 < 0.05 (drawn mean +2.85 R, observed +5.00 R): **FAIL**
- 4. classes with gross > 0: 4 >= 4 of 6: **PASS**

### Gate 2: tradable at FTMO (all three needed)
- 1. weekly net t -0.895 >= 2.0: **FAIL**
- 2. net from 2024-10-17 -1.98 R > 0: **FAIL**
- 3. net with spread and slippage doubled -8.24 R > 0: **FAIL**

### Gate 3: the validator's criteria, on the 1 341 trades net of costs, 1 % a trade
- 1. in-sample Sharpe -1.25 >= 0.5: **FAIL**
- 2. in-sample p 0.9930 < 0.05: **FAIL**
- 3. walk-forward months in profit 37.5 % >= 50 % (104 months): **FAIL**
- 4. walk-forward p 0.9920 < 0.05 (Sharpe -1.23): **FAIL**
- 5. Deflated Sharpe 0.0000 >= 0.95 at 59069 trials: **FAIL**
- 6. years positive 11.1 % >= 60 %: **FAIL**
- 7. without the best 5 -413.3 R > 0: **FAIL**
- 8. random entries p 0.7882 < 0.05: **FAIL**
- 9. stop 20 % nearer -0.2155 R, further -0.2072 R, both > 0: **FAIL**
- 11. FTMO breach 85.2 % < 5 %: **FAIL**
- 12. FTMO loss p99 10.7 % < 8 %: **FAIL**
- 10. shuffled prices, 13. forward test: only if the 11 others pass

FTMO breach / loss p99 at 1, 0.5 and 0.25 % a trade: 74.8 % / 12.4 %, 74.7 % / 11.2 %, 85.2 % / 10.7 %
Criteria passed: 0 of 11

## Portfolios, weekly P&L in R
| | Weeks | Gross R | a year | Sharpe | t | Net R | a year | Sharpe | t |
|---|---|---|---|---|---|---|---|---|---|
| **Portfolio** | 454 | +5.00 | +0.57 | +0.26 | +0.76 | -5.87 | -0.67 | -0.30 | -0.89 |
| FX | 454 | -10.22 | -1.17 | -0.50 | -1.46 | -17.67 | -2.03 | -0.86 | -2.54 |
| Indices | 454 | -2.69 | -0.31 | -0.10 | -0.30 | -11.46 | -1.32 | -0.44 | -1.29 |
| Metals | 454 | +8.64 | +0.99 | +0.22 | +0.66 | -5.63 | -0.65 | -0.15 | -0.43 |
| Energy | 454 | +9.74 | +1.12 | +0.22 | +0.65 | -3.89 | -0.45 | -0.09 | -0.26 |
| Agriculture | 190 | +3.82 | +1.05 | +0.25 | +0.48 | -1.40 | -0.38 | -0.09 | -0.18 |
| Crypto | 454 | +16.60 | +1.91 | +0.30 | +0.88 | +6.60 | +0.76 | +0.12 | +0.35 |
| Long side | 454 | +7.85 | +0.90 | +0.47 | +1.39 | +2.97 | +0.34 | +0.18 | +0.52 |
| Short side | 454 | -2.85 | -0.33 | -0.27 | -0.78 | -8.84 | -1.02 | -0.83 | -2.45 |
| 31 new to trend tests | 454 | -0.06 | -0.01 | -0.00 | -0.01 | -12.33 | -1.42 | -0.50 | -1.49 |
| Without crypto | 454 | +2.20 | +0.25 | +0.12 | +0.35 | -8.90 | -1.02 | -0.48 | -1.42 |

| Year | Gross R | Net R |
|---|---|---|
| 2018 | +1.44 | +0.37 |
| 2019 | -0.11 | -1.81 |
| 2020 | +3.01 | +1.72 |
| 2021 | +1.14 | +0.42 |
| 2022 | -0.27 | -0.98 |
| 2023 | -0.22 | -1.33 |
| 2024 | -0.59 | -1.84 |
| 2025 | +0.30 | -1.31 |
| 2026 | +0.29 | -1.10 |

## Reading
- What is left before costs is not distinguishable from holding the same positions at random dates: those earn +2.85 R on
  average (the markets' own drift), the rule +5.00 R, and one random draw in four does better.
- It hangs on a few trades: the 1 341 sum to +65.4 R gross, -54.1 R without the best five (BTCUSD October 2020 to April 2021
  alone made +38.5 R). Buying made +0.266 R a trade, selling lost 0.201 R: what rising markets give, not a rule that follows both ways.
- Breadth was the question, and it brought nothing: the 31 instruments new to trend tests made -0.06 R in all, gross.
- Costs would have settled it anyway: 0.273 R a trade, 0.218 of it swap (0.15 R for 30 nights, as the plan measured), 5.6
  times the gross result.
- Gate 1's two passes weigh little: the sign of two halves, and four classes above zero with no class over t 0.88.
- Not excluded: a small edge. The gross Sharpe's 95 % interval runs from -0.41 to +0.92; the plan accepted that beforehand. The
  costs take 0.56 of Sharpe, so only its upper end would leave anything net.

## Data, found when reading
- FTMO's histories are shorter than hoped: agriculture starts in 2023-2024, natural gas, heating oil and copper at the end of
  2024, SOL in 2025. 26 instruments in 5 classes at the end of 2018, 36 in 2021, 41 in 6 classes in 2023, 47 from 2025. The energy class is
  Brent alone until 2021. The plan's rule (an instrument joins after 75 bars) covered it; the breadth tested is that one.
- Holes in FTMO's own bars: 199 days in GER40 (2018), 799 in N25. Five trades were held across one: -5.0 R gross of the 65.4,
  under 0.2 R on the portfolio. Left as they are.
- Commission: the dollar column of FTMO's table is twice its rate times the price. The rate is the round trip (the account's
  real BTC deals, 2026-11-25); the other reading would only lower the net.
- One more trial for the Deflated Sharpe, to add to `RESEARCH_TRIALS` when `validator.py` is next changed: not touched here.

## Reading MT5 without disturbing paper
The reader changed after 85a726b, before the run, in how it reads and never in what: it refuses a history while the
terminal is offline (FTMO's server dropped it at 22:01 UTC, before the first read); after SPN35, never opened here, held MT5 for 35 s, it reads a year at a time (4.6 s at
most after that). Paper: 10 requests timed out at 22:15 UTC and one signal check left 34 s late, no candle lost; none in the
24 minutes and 31 instruments that followed.

## Shown only
- House rule (3 positions, correlation 0.70), 1 % a trade: 196 of the 1 341 trades taken, net -12.2 %, drawdown 45.6 %.
- 96.2 % of the trades can be sized on a 10 000 $ account.

### Instruments, R a trade
| Class | Instrument | Bars from | Bars | Trades | Gross | Spread, slippage, commission | Swap | Net | Nights | Stopped |
|---|---|---|---|---|---|---|---|---|---|---|
| FX | EURUSD | 2018-01-02 | 2329 | 45 | -0.260 | 0.029 | -0.073 | -0.362 | 33 | 62 % |
| FX | GBPUSD | 2018-01-02 | 2329 | 40 | -0.142 | 0.065 | -0.101 | -0.308 | 43 | 50 % |
| FX | AUDUSD | 2018-01-02 | 2329 | 46 | -0.320 | 0.040 | -0.132 | -0.492 | 35 | 65 % |
| FX | NZDUSD | 2018-01-02 | 2329 | 41 | -0.162 | 0.069 | -0.092 | -0.323 | 47 | 59 % |
| FX | USDCAD | 2018-01-02 | 2329 | 41 | -0.322 | 0.066 | -0.122 | -0.510 | 36 | 59 % |
| FX | USDCHF | 2018-01-02 | 2329 | 41 | -0.213 | 0.120 | -0.223 | -0.556 | 37 | 49 % |
| FX | USDJPY | 2018-01-02 | 2329 | 45 | -0.240 | 0.045 | -0.059 | -0.344 | 34 | 62 % |
| Indices | US30.cash | 2019-02-08 | 2011 | 38 | -0.292 | 0.004 | -0.268 | -0.565 | 39 | 66 % |
| Indices | US100.cash | 2018-01-02 | 2320 | 34 | +0.237 | 0.004 | -0.308 | -0.074 | 59 | 41 % |
| Indices | US500.cash | 2018-01-02 | 2320 | 39 | +0.035 | 0.006 | -0.319 | -0.290 | 48 | 44 % |
| Indices | US2000.cash | 2018-01-23 | 2302 | 37 | +0.133 | 0.023 | -0.184 | -0.075 | 43 | 57 % |
| Indices | GER40.cash | 2018-01-01 | 2126 | 45 | -0.485 | 0.007 | -0.192 | -0.684 | 37 | 62 % |
| Indices | UK100.cash | 2018-01-01 | 2277 | 33 | -0.036 | 0.027 | -0.326 | -0.389 | 40 | 61 % |
| Indices | FRA40.cash | 2018-01-02 | 2298 | 40 | -0.188 | 0.014 | -0.159 | -0.360 | 36 | 52 % |
| Indices | EU50.cash | 2018-01-02 | 2286 | 37 | -0.079 | 0.015 | -0.213 | -0.307 | 44 | 51 % |
| Indices | SPN35.cash | 2020-11-09 | 1567 | 25 | +0.014 | 0.019 | -0.271 | -0.276 | 42 | 52 % |
| Indices | N25.cash | 2020-11-12 | 1013 | 17 | -0.490 | 0.041 | -0.067 | -0.598 | 34 | 71 % |
| Indices | JP225.cash | 2018-01-01 | 2322 | 30 | +0.739 | 0.016 | -0.193 | +0.529 | 50 | 63 % |
| Indices | AUS200.cash | 2019-02-08 | 1989 | 33 | -0.373 | 0.010 | -0.248 | -0.632 | 39 | 64 % |
| Indices | HK50.cash | 2018-12-17 | 1975 | 32 | -0.376 | 0.015 | -0.102 | -0.493 | 34 | 56 % |
| Metals | XAUUSD | 2018-01-02 | 2317 | 32 | +0.992 | 0.011 | -0.424 | +0.557 | 57 | 41 % |
| Metals | XAGUSD | 2018-01-02 | 2317 | 35 | +0.624 | 0.043 | -0.191 | +0.390 | 47 | 54 % |
| Metals | XPTUSD | 2018-01-02 | 2317 | 39 | -0.258 | 0.227 | -0.245 | -0.730 | 38 | 56 % |
| Metals | XPDUSD | 2018-01-02 | 2317 | 35 | +0.077 | 0.236 | -0.265 | -0.424 | 53 | 51 % |
| Metals | XCUUSD | 2024-12-02 | 531 | 7 | +0.020 | 0.048 | -0.191 | -0.219 | 41 | 43 % |
| Energy | USOIL.cash | 2020-12-31 | 1543 | 24 | -0.125 | 0.028 | -0.035 | -0.188 | 44 | 46 % |
| Energy | UKOIL.cash | 2018-01-02 | 2317 | 36 | +0.385 | 0.026 | -0.341 | +0.018 | 51 | 44 % |
| Energy | NATGAS.cash | 2024-10-23 | 559 | 10 | -0.339 | 0.331 | -0.802 | -1.472 | 34 | 50 % |
| Energy | HEATOIL.c | 2024-12-11 | 524 | 11 | -0.052 | 0.316 | -0.019 | -0.387 | 23 | 82 % |
| Agriculture | COCOA.c | 2023-01-19 | 987 | 12 | +2.341 | 0.094 | -0.365 | +1.882 | 68 | 33 % |
| Agriculture | COFFEE.c | 2023-01-19 | 987 | 19 | -0.228 | 0.036 | -0.093 | -0.357 | 36 | 53 % |
| Agriculture | CORN.c | 2023-03-30 | 938 | 15 | -0.070 | 0.140 | -0.241 | -0.450 | 38 | 40 % |
| Agriculture | SOYBEAN.c | 2023-08-04 | 851 | 15 | -0.237 | 0.109 | -0.135 | -0.481 | 37 | 60 % |
| Agriculture | WHEAT.c | 2023-03-27 | 941 | 19 | -0.527 | 0.135 | -0.107 | -0.770 | 29 | 58 % |
| Agriculture | COTTON.c | 2024-11-25 | 521 | 7 | +0.080 | 0.303 | -0.372 | -0.596 | 24 | 57 % |
| Agriculture | SUGAR.c | 2024-11-25 | 521 | 7 | +0.105 | 0.289 | -0.124 | -0.308 | 44 | 57 % |
| Crypto | BTCUSD | 2018-01-02 | 2341 | 32 | +1.764 | 0.008 | -0.522 | +1.234 | 53 | 34 % |
| Crypto | ETHUSD | 2018-01-02 | 2337 | 32 | +0.789 | 0.012 | -0.386 | +0.392 | 54 | 41 % |
| Crypto | LTCUSD | 2018-01-02 | 2341 | 29 | -0.387 | 0.064 | -0.200 | -0.651 | 61 | 62 % |
| Crypto | XRPUSD | 2018-01-01 | 2342 | 33 | -0.139 | 0.035 | -0.218 | -0.392 | 40 | 67 % |
| Crypto | ADAUSD | 2021-09-08 | 1380 | 16 | +0.242 | 0.042 | -0.359 | -0.159 | 54 | 56 % |
| Crypto | DASHUSD | 2020-11-11 | 1595 | 26 | -0.326 | 0.015 | -0.173 | -0.515 | 37 | 58 % |
| Crypto | DOTUSD | 2021-09-08 | 1380 | 21 | -0.154 | 0.064 | -0.243 | -0.461 | 47 | 52 % |
| Crypto | BCHUSD | 2018-01-01 | 2342 | 32 | +0.163 | 0.053 | -0.219 | -0.109 | 42 | 50 % |
| Crypto | SOLUSD | 2025-04-28 | 432 | 7 | +0.536 | 0.015 | -0.283 | +0.239 | 39 | 29 % |
| Crypto | AVAUSD | 2020-09-22 | 1631 | 22 | +1.035 | 0.068 | -0.258 | +0.709 | 56 | 32 % |
| Crypto | ETCUSD | 2018-01-01 | 2342 | 29 | +0.820 | 0.020 | -0.309 | +0.492 | 53 | 48 % |
| All | long | | | 718 | +0.266 | 0.057 | -0.261 | -0.053 | 47 | 53 % |
| All | short | | | 623 | -0.201 | 0.053 | -0.169 | -0.423 | 38 | 55 % |
| All | both | | | 1341 | +0.049 | 0.055 | -0.218 | -0.225 | 43 | 54 % |

Bars (not in the repository): sha256 of the 47 files' sha256 list 1860f1210022e22f.
Run: `trend_family1 <data> costs_family1.json <backend> <trades file>`.

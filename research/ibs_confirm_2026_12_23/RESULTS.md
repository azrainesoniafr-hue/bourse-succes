# Daily IBS on 7 non-US indices: results (2026-12-23, read once)

Plan, costs and code committed before any bar was fetched (db16387), nothing changed after. FTMO D1 to 2026-12-22. An
independent pandas version gives the same figure on every index and on the pooled lines.

## Verdict: REJECTED, for good. 0 of 5 conditions pass

| Condition | Needed | Result | |
|---|---|---|---|
| 1. t by day | >= 2.5 | -1.32 | fail |
| 2. Net R a trade | >= +0.03 | -0.020 | fail |
| 3. Net R without 2025-2026 | > 0 | -0.034 (2 306 trades) | fail |
| 4. Net R under stress | > 0 | -0.054 | fail |
| 5. Positive indices | >= 5 of 7 | 0 of 7 | fail |

| Index | Bars from | Trades | Stopped | Gross R | Cost R | Net R | t | Net R, stress |
|---|---|---|---|---|---|---|---|---|
| GER40 | 2017-12-28 | 389 | 13 | -0.004 | 0.012 | -0.016 | -0.83 | -0.043 |
| UK100 | 2017-12-28 | 462 | 14 | -0.003 | 0.041 | -0.044 | -2.75 | -0.084 |
| FRA40 | 2017-12-29 | 444 | 16 | -0.000 | 0.018 | -0.018 | -1.02 | -0.049 |
| EU50 | 2017-12-29 | 451 | 17 | +0.006 | 0.025 | -0.019 | -1.02 | -0.057 |
| JP225 | 2017-12-28 | 377 | 13 | +0.015 | 0.032 | -0.016 | -0.79 | -0.063 |
| AUS200 | 2019-02-08 | 384 | 16 | +0.001 | 0.013 | -0.012 | -0.60 | -0.045 |
| HK50 | 2018-12-17 | 437 | 7 | +0.003 | 0.015 | -0.012 | -0.74 | -0.035 |
| **Pooled** | | **2 944** on 1 044 days | 96 | **+0.002** (t by day +1.00) | 0.022 | **-0.020** | **-1.32** | -0.054 |

| Year | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|
| Net R | -0.077 | -0.014 | -0.004 | -0.007 | -0.052 | -0.077 | -0.016 | +0.033 | +0.026 |

## Reading
- Costs are not what kills it: gross is +0.002 R, against +0.051 R on the three US indices with the same code. The
  commission taken as 0 is confirmed: FTMO's own table (https://ftmo.com/wp-json/ftmo/symbols, read later the same day)
  gives 0 on the seven. It also gives UK100's long swap as -2.73 points, not MT5's +3.13 of the day (probably a dividend, not checked):
  the stress line of UK100 is slightly too kind, no verdict changes.
- The test could see the US effect: with it, all five conditions would have passed 75-84 % of the time.
- Only 2025 and 2026 are positive, as on the US indices, where they hold most of the gain. That is a shared period, not
  a confirmation.
- So IBS on US30, US100 and US500 stays an unproven result found on those three markets. The idea that it is a general
  effect of equity indices, which made it the audit's best lead, is refuted on FTMO's instruments.

Closed by the plan: no other threshold, exit, stop, side, period or subset on these 7 indices.

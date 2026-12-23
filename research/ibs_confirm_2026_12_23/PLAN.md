# Confirmation test: daily IBS, long only, on 7 indices never read: pre-registration (2026-12-23)

Written and committed, with the code, before any daily bar of these 7 indices was fetched or any result computed.

## Request
Owner, 2026-12-23, after the profitability audit of the same day: run lead 1 as a separate confirmation test. Real FTMO
costs first, rules frozen before any data is read, no parameter optimised, the five thresholds below, final rejection
if they fail. The validator's 13 criteria are not changed and this test approves nothing for live.

## Hypothesis
Buying an equity index after a daily close in the low 20 % of its range earns more than its costs on indices in general,
not only on US30, US100 and US500, where it was found.

## What was seen before this commit
- US indices, same rule: read many times since 2026-11-08. They built the hypothesis and count for nothing here.
- The 7 indices: contract terms, swaps, bar counts and dates per year, and the ask - bid spread of 28 days of ticks
  (`measure_costs.py`, `costs.json`). No price, return or IBS was printed, stored or computed.
- Quantpedia, 2026-12-21: IBS < 0.10, close to close, no costs, 15 equity ETFs 2013-2026 (Germany, France, UK, Japan,
  Australia and Hong Kong among the tickers), Sharpe 1.11 against 0.54. So these markets are new to this project, not
  to the world: the test says whether the effect survives FTMO's instrument, hours and costs.

## Rule (one setting, the one in use since 2026-11-08)
- Symbols: GER40.cash, UK100.cash, FRA40.cash, EU50.cash, JP225.cash, AUS200.cash, HK50.cash.
- Bars: FTMO's D1 from MT5, server clock, from the first available to 2026-12-22. Dropped: Saturday and Sunday bars,
  bars without a range. The first 14 bars only feed the ATR.
- Signal: at a daily close, (close - low) / (high - low) < 0.2. Long only.
- Entry: next daily bar's open, at the ask. Stop: signal close - 2 ATR(14) (Wilder). Exit: the stop, else that same
  bar's close, "out at the next close" (`backend/strategies/research/rules.py`, `ibs`).
- No trade: next bar more than 5 calendar days away (hole in the data), open at or under the stop, costs over 15 % of
  the stop (the bot's gate).

Difference with PROP_IBS as paper runs it: it leaves 96 M15 bars after the entry, about the next close on a 92-bar day.
Since 2025 FTMO's day has 56 M15 bars on FRA40 and EU50, 64 on HK50 and 82 on AUS200, so 96 bars would be up to 1.7 days
there and would change meaning inside the sample. The daily close is the rule's own definition, and D1 goes back to
2018 where M15 starts in 2021. The 96-bar version is not run on these indices, whatever the result.

## Costs (measured 2026-12-23, points, `costs.json`)
| Index | Spread, first 15 min of the day | Very first tick | Whole day (median) | Long swap a night |
|---|---|---|---|---|
| GER40 | 4.02 | 3.79 | 1.43 | -5.13 |
| UK100 | 5.89 | 6.11 | 1.55 | +3.13 |
| FRA40 | 1.73 | 1.61 | 1.61 | -1.63 |
| EU50 | 1.29 | 1.66 | 1.36 | -1.22 |
| JP225 | 18.33 | 21.11 | 10.00 | -9.89 |
| AUS200 | 1.21 | 1.17 | 1.00 | -2.50 |
| HK50 | 6.45 | 6.84 | 6.54 | -5.74 |

- Reader check: US30 2.38, US100 1.65, US500 0.60 over the day, against 2.39, 1.80 and 0.60 on 2026-12-18.
- Spread paid at the entry: the largest of the three columns. In points and constant over the years, as the bot does:
  too heavy for the early years, when these indices were lower.
- Slippage, round trip: the whole-day median spread. An assumption, above the bot's on US indices (0.4 to 0.8 spread).
- Commission: 0. Measured at 0 on this account's deals on US30, US100, US500 and UKOIL .cash; FTMO's pages read on
  2026-12-23 give no figure for these 7 and MT5's Python API has none. Not confirmed on the 7.
- Swap: none, the trade is closed before the rollover.
- Stress = twice spread and slippage, plus today's swap for one night (three on Friday, a credit counts as zero): what
  paper pays when it leaves after midnight.

R = P&L over (entry - stop).

## Verdict: CONFIRMED only if all five hold, on the 7 indices pooled
1. t by day >= 2.5: t of the daily means of net R, indices bought on the same server day being one observation;
2. net >= +0.03 R a trade;
3. net > 0 on the trades entered before 2025-01-01 (without 2025-2026);
4. net under stress > 0;
5. net > 0 on at least 5 of the 7 indices (an index under 30 trades counts as not positive).

Anything else: REJECTED, for good. No other threshold, exit, stop, side, period or subset of these 7 is tried afterwards,
and no index is taken alone because it did well. Results are read once.

If confirmed: nothing changes in the bot. A paper test would be the next question to the owner.

## Power, known before the run
The same code on the three US indices (known data, 2018-2026, `ibs_confirm` equal to an independent pandas version on
every figure): 1 227 trades on 623 days, gross +0.051 R, net +0.0425 R, t by day 1.97, +0.020 R before 2025, +0.0145 R
under stress. Simulated on 7 indices, 8.5 years, correlation 0.5-0.7: with that same net effect all five conditions
pass 75-84 % of the time; with half of it 15 %; with none 1 % or less. The US indices themselves would fail condition 1:
seven indices are needed to see an effect this small.

RESEARCH_TRIALS is not raised: other markets than the 18 the validator judges, and the owner asked for the 13 criteria
to stay as they are.

## Run
    Python311 -I research/ibs_confirm_2026_12_23/fetch_d1.py GER40.cash UK100.cash FRA40.cash EU50.cash JP225.cash AUS200.cash HK50.cash
    rust/target/release/ibs_confirm research/ibs_confirm_2026_12_23/data research/ibs_confirm_2026_12_23/costs.json GER40.cash,UK100.cash,FRA40.cash,EU50.cash,JP225.cash,AUS200.cash,HK50.cash

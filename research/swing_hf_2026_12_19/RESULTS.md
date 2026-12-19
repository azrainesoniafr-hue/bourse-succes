# H4/D1 swing portfolio and M1/M5 micro-fade: results (read once, plan unchanged)

Plan and code: `PLAN.md`, 74cb043, committed before either tool ran. Isolated containers (`--network none`), Linux
binaries built from that commit (the deployed botcore not changed). Raw outputs: `portfolio.json`, `fade.tsv`.
No strategy file touched.

## Axis 2: the fade does not survive FTMO's costs
**0 of 216 cells selected in sample, 0 confirmed.** Not one cell earns its own round trip before any choice: the
best in-sample gross / cost is 0.46 (EURUSD M5, k 5, z 3, h 10).

| Symbol | Round trip (validator) | Best IS gross, M1 | Best IS gross, M5 | Cells with a gross reversal (IS / OOS) |
|---|---|---|---|---|
| EURUSD | 0.9 pip | 0.32 pip | 0.42 pip | 67 / 60 of 72 |
| US100.cash | 2.7 points | 0.38 | 0.44 | 17 / 8 of 72 |
| XAUUSD | 0.61 $ | 0.11 $ | 0.09 $ | 54 / 37 of 72 |

Reading:
- The reversal is real on EURUSD and gold (most cells gross > 0), but it is 2 to 6 times smaller than FTMO's round
  trip. US100's M1/M5 excesses do not even revert (17 of 72 cells gross > 0 in sample).
- More trades do not help: with a negative net per trade, t grows more negative with the count (XAUUSD best cell:
  4 862 trades, net t -20.6).
- Out of sample, 3 EURUSD cells end above 1 gross / cost (t 0.2-0.5 net, 350-651 trades); all three lost in sample
  (t -1.2 to -4.0). Noise across 216 cells, not a lead.
- US100's in-sample part ends 2025-04-22 (its M1 starts later than the others').

## Axis 1: the H4/D1 account does not improve FTMO passing
Universe: 65 pairs (TREND_BREAKOUT_D1, EMA_PULLBACK, MOMENTUM_CROSS_ASSET x 18 from the 2026-12-19 02:00 run;
PROP_DONCHIAN x 11 of 2026-12-18). Kept in sample (>= 10 trades before 2024-10-17, mean > 0): 10 pairs:
EMA_PULLBACK EURJPY, EURUSD, GBPUSD, US100, XAUUSD; MOMENTUM_CROSS_ASSET US100; TREND_BREAKOUT_D1 USDJPY, XAUUSD;
PROP_DONCHIAN AUDJPY, BTCUSD.

| Account (house rule: 3 positions, 2 JPY, 1 GBP, correlation 0.70) | Trades | Return | Max DD | PF | Sharpe | p | DSR | FTMO at 1 %: passed / failed / unfinished, median days | at 0.5 % |
|---|---|---|---|---|---|---|---|---|---|
| **OOS 2024-10-17 -> 2026-11-06, the 10 kept pairs** | 221 | **-6.0 %** | 18.0 % | 0.94 | -0.21 | 0.63 | 0.0000 | 8 / 11 / 6, 206 days | 0 / 0 / 25 |
| OOS, all 65 pairs (no selection) | 137 | -8.9 % | 10.7 % | 0.80 | -0.59 | 0.81 | 0.0000 | 0 / 3 / 22 | 0 / 0 / 25 |
| IS 2021-09-25 -> 2024-10-17, the 10 kept pairs (their own selection period) | 303 | +40.9 % | 17.2 % | 1.28 | 0.78 | 0.09 | 0.0005 | 30 / 4 / 3, 258 days | 30 / 0 / 7, 470 days |

Verdict (plan): needs OOS p < 0.05, DSR >= 0.95, more passes than failures at 1 % and <= 90 days median: **fails
on all four**. The kept pairs' +40.9 % is their selection period; on the next two years the same pairs lose 6 %.
The 8 passes at 1 % come from start months that caught a run (attempts overlap), in an account that loses overall,
with 18 % drawdown from peak. Refused trades: 152 for "3 positions" and 24 for correlation out of 397 signals.

## Why EMA_PULLBACK was not "adapted to H4/D1"
Already H4 (H4 EMA band and stack + ADX, M5 trigger) and costs are already small on XAUUSD (+0.390 R real, +0.407 R
at zero cost, cost check 2026-12-18); its 18 symbols as one account lose 21.8 % (nightly 2026-12-19). Its +0.39 R on
XAUUSD is the best of 396 pairs (t 2.06, below the best-of-396 noise level). In the account above, EMA_PULLBACK
pairs were kept on their in-sample result and lost with the rest out of sample.

## Nothing to build
No Rust strategy or setting passes: deliverable 3 is empty. RESEARCH_TRIALS was raised by the 216 fade cells.

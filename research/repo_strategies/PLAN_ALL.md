# Every untested rule of the GitHub list (tqsdk-python, je-suis-tm, vn.py) — pre-registration

Owner, 2026-12-06: "tu es sûr qu'il n'y a plus aucun repo à utiliser…?" then "Yes, test them all".
Written before any result is read. Each rule as its source codes it, with its own parameters (no search).
Sources read as text on 2026-12-06 (raw.githubusercontent.com): `shinnytech/tqsdk-python/tqsdk/demo/example`,
`je-suis-tm/quant-trading`, `vnpy/vnpy_ctastrategy/strategies`. Nothing cloned, installed or run.
Nothing here touches a bot strategy file, the validator's rules, paper or live.

## Scope

**Tested (33 rules × 18 FTMO symbols = 594 pairs):** the table below.

**Not tested, and why (decided now):**
- czsc: a signal library; its strategies are JSON positions the user writes. No published rule to test.
- tqsdk `vwap.py`, `iceberg_algorithm`, `pov`, `handicap_algorithm`, `TWAP`: order-execution algorithms.
- tqsdk `gridtrading*` (adds against the position, census #54), `random_forest` (ML, already negative here),
  `turtle` (tested, social R3), every `*spread*`/`kalman_filter_pairs_trading`/`distance_based` (two Chinese
  futures legs; a pair of ours would be our choice).
- je-suis-tm `RSI Pattern Recognition` head-and-shoulders function: thresholds in dollars of one stock and not
  called by its `main()`; its `main()` runs the RSI 30/70 rule, tested as J3. London Breakout, Pair trading,
  Oil/Ore Money, Options Straddle, VIX, Monte Carlo, Smart Farmers: tested before or not trading rules.
- vn.py AtrRsi, BollChannel, KingKeltner: tested this morning (`PLAN.md`, 0/54); TurtleSignal: tested.
- freqtrade-strategies (64 files, crypto, only BTCUSD here): a separate study with its own plan, after this one.

## Fixed readings (apply to every rule unless its line says otherwise)

- **Data:** FTMO M1 bars from MT5 (`backtest-data/m1`, 2020-01-02 to 2026-11-06, server clock = New York + 7 h).
  Base bars: M15 (`<SYM>_M15F.npz`) for daily and hourly rules, M1 or M5 built from the same csv for minute
  rules. Day = server day (00:00-24:00 server = the FX day). Volume = FTMO tick volume.
- **Costs and fills:** the research engine's (hourly FTMO spread, the bot's slippage and commission, swap,
  stop first when stop and target share a bar, a gap through a stop fills at the open, entries refused in the
  bars of the news block). Trades are built by `engine.frame`.
- **Timing:** a decision on a closed bar trades at the next bar's open. TqSdk's daily and hourly demos decide
  when a new bar appears: its OHLC are then the opening price, so "current" indicator values use today's open as
  the last close, and the trade is at that open. A condition on the live price against a level fixed for the day
  is a stop order at that level (fill at the level, or the open when the bar opens beyond it); a condition on a
  level that moves with the price is checked on each base-bar close. je-suis-tm trades at the signal bar's close
  in its own backtest (look-ahead): here at the next open.
- **Stops:** a stop or target the source checks only at its decision times is placed as a real stop or limit
  order at the same level (the only way the bot can hold it). A rule with no stop gets a safety stop of
  3 × ATR(14) of the previous completed day, as in the social study; R is measured on the first stop.
- **"Before the close" (Chinese futures 14:50 / 14:55):** out at the open of the 22:45 server bar (15:45 New York).
- **Positions:** one position per rule and symbol; pyramiding rules (J7, V5) hold up to 3 one-unit trades.
  After a safety stop a target-position rule re-enters only when its target changes.
- **ATR in tqsdk:** simple mean of the true range (`tqsdk.ta.ATR`); RSI and smoothed averages Wilder.

Added while coding, before any result (2026-12-06):
- **Warm-up:** decisions start after 100 days for rules on daily bars, after 100 bars for minute rules
  (MULTI_SIGNAL: 600 M1 bars, its M5 average needs 100 M5 bars).
- **Inside a base bar:** the exit level nearest the price goes first (stop first when stop and target are both
  in the bar); after an exit in a bar, a new entry in that bar only along the same move (a short stopped on the
  way up, then a buy stop above it); a reversal level closes and reopens at the same price; a position opened
  inside a bar can be stopped in it, never reach its target. A target-position rule (J1, J3-J8, V5) moves its
  held units to the target when the target changes (other side closed, extras closed oldest first).
- **Fairy four price:** the code's entry and its "back to the open" exit cancel on the same tick, so: a side
  whose level is at or beyond the day's open is not traded that day, and once the day has traded below
  yesterday's low no long is opened (mirror for shorts); only the day's first broken side trades.
- **R-Breaker:** the day's high passing Ssetup (low passing Bsetup) is read on the bars closed before.
- **Escalator, momentum, z-score and every "D1 at open" rule:** entries only at the day's first bar (the
  source's tick loop would re-enter within the day after its own exit; with our stop it would churn).
- **Shooting star condition 3** is as coded: the body against the absolute value of the signed mean body
  (near zero), so the rule may almost never trade.
- **DUALTHRUST_JS:** sessions are the M1 bars from 03:00 to 12:00 New York included; decisions on bars before
  12:00. **DUALTHRUST_VN:** "each side once a day" counts entries of the day.

## Rules

| # | Name | Source | Bars / decision | Entry | Exit (stop for R in bold) |
|---|---|---|---|---|---|
| T1 | AROON | tq Aroon.py | D1 at open | Aroon-up(10) crosses above Aroon-down, or up > 75 and down < 25 → long (mirror short) | opposite cross; **1.2 %** |
| T2 | CCI_TQ | tq CCI.py | D1 at open | CCI(10) state (+1 > 100, -1 < -100, else 0) goes -1 → 0: long; +1 → 0: short | state +1 → 0 (long) / -1 → 0 (short); **1 %** |
| T3 | CMO | tq CMO.py | D1 at open | three CMO(6) / signal SMA(4) / slope(2) / SMA(10) setups as coded | the coded signal exits; **max(entry − 2 ATR14, entry × 0.992)** (computed, never checked in the source) |
| T4 | KELTNER_TQ | tq Keltner_Channel.py | M15 closes vs the forming daily bar | price > EMA(8) + m × ATR(7) and EMA(5) > EMA(8) (m = 1.5, × 0.8 if trend strength > 0.5 %) | price ≤ EMA(8); below lower band and trend down; **0.8 × ATR stop**, trailed from the best close once in profit |
| T5 | QSTICK | tq Qstick.py | D1 at open | Qstick(10) crosses 0 with price beyond SMA(8) | opposite cross; 5 days; **2 ATR14** |
| T6 | RSI_TQ | tq RSI.py | D1 at open | RSI(6) crosses up 35 → long; down 65 → short | RSI > 65 (long) / < 35; its 10-day stop divides nanoseconds by 86 400, so it fires at the next day's open; **1 %** |
| T7 | TRIX | tq TRIX.py | D1 at open | TRIX(12) crosses its SMA(9) | opposite cross; target 3 ATR14; **2 ATR14** |
| T8 | ABERRATION | tq aberration.py | bands at day open, stop orders | BOLL(26, 2): above top → long, below bottom → short | back through the mid band; **safety** |
| T9 | DUALTHRUST_TQ | tq dualthrust.py | levels at day open, stop orders | open ± 0.2 × max(HH − LC, HC − LL) of 5 days; reverses, held overnight | the opposite level; **safety** |
| T10 | ESCALATOR | tq escalator.py | D1 at open | close above both MA(8) and MA(40), yesterday's close in the top 25 % of its range after a bottom-25 % day → long (mirror) | **min of the last two lows − 1 point**, reset daily |
| T11 | FAIRY_FOUR_PRICE | tq fairy_four_price.py | yesterday's high / low, stop orders | above yesterday's high → long, below its low → short (reverses) | back to today's open (**its stop**); 22:45 |
| T12 | FRACTAL_TREND | tq fractal-trend.py | H1 at open | price above the last bull fractal's high (window 2) and MA(6) > MA(12) → long (mirror) | below MA(6); recent opposite fractal broken; target 1.8 R; **fractal low − 1.2 ATR10** |
| T13 | HULL | tq hull.py | D1 at open | HMA(5) crosses HMA(30) with price beyond HMA(30) | opposite cross; target 3 %; **HMA(30) − 2 ATR14**, raised daily to HMA(5) − 2 ATR14 |
| T14 | MOMENTUM_AR | tq momentum.py | D1 at open | AR(14) in 110-150 → long, 50-90 → short | AR < 90 (long) / > 110; **safety** |
| T15 | PIVOT_POINT | tq pivot_point.py | D1 at open | open below S1 → long, above R1 → short | today's pivot (target, reset daily); **0.15 %** (100 points of SHFE copper) |
| T16 | RBREAKER | tq rbreaker.py | levels at day open, stop orders | above Bbreak → long, below Sbreak → short; long reverses when the day's high passed Ssetup and price falls below Senter (mirror) | **2.6 %** (10 yuan of SHFE gold at about 380); held overnight |
| T17 | RBREAKER_DAY | tq rbreaker2.py | same | same | same, out at 22:45 |
| T18 | VORTEX | tq vortex-indicator.py | D1 at open | VI+(14) crosses above VI− and VI+ > 1 → long (mirror) | opposite cross; **2 ATR14** |
| T19 | VOLUME_PRICE | tq volume_price.py | D1 closed (its VPT list grows on every tick update, a bug: read as daily) | VPT above its 14-day mean, volume > 1.5 × the 13-day mean, close up → long (mirror) | VPT reverses with high volume; **safety** |
| T20 | ZSCORE | tq z_score.py | D1 at open | z(14) < −1.8 → long, > 1.8 → short | z beyond 2.5; |z| ≤ 0.4; its 8-day stop fires at the next day's open (same nanosecond bug); **safety** |
| T21 | DOUBLEMA_TQ | tq doublema.py | M1 at open | SMA(30) crosses SMA(60): long / short, reverses | opposite cross; **safety** |
| J1 | AWESOME | je-suis-tm Awesome Oscillator | D1 closed, long only | its signal loop as coded (holds while SMA(5) > SMA(34) of the median price) | the loop's exit; **safety** |
| J2 | SHOOTING_STAR | je-suis-tm Shooting Star | D1 closed, short only | its 8 conditions (two use the next day: known one day later, so the entry is two opens after the star; mean body expanding, not whole-sample) | close ±5 % from entry (**5 % stop**, 5 % target); 7 days from the star |
| J3 | RSI_30_70 | je-suis-tm RSI (its `main()`) | D1 closed | RSI(14) < 30 → long, > 70 → short, else flat | the state ends; **safety** |
| J4 | BOLLINGER_W | je-suis-tm Bollinger Bands Pattern | M1 closes, long only | its W-bottom loop (period 75, alpha = beta = 0.0001 of GBPUSD at 1.30, scaled by price) | Bollinger std < beta; **safety** |
| J5 | MACD_OSC | je-suis-tm MACD Oscillator | D1 closed, long only | SMA(5) ≥ SMA(34) (the code asks for the windows; 5 / 34 are the repo's only fixed values, in the Awesome file) | below; **safety** |
| J6 | PSAR_JS | je-suis-tm Parabolic SAR | D1 closed, long only | its SAR loop (0.02 / 0.02 / 0.2): SAR below the close | SAR above; **safety** |
| J7 | HEIKIN_ASHI | je-suis-tm Heikin-Ashi | D1 closed, up to 3 units | its loop (stls = 3) | its sell-all signal; **safety** per unit |
| J8 | DUALTHRUST_JS | je-suis-tm Dual Thrust | M1 closes, 03:00-12:00 New York | 03:00 open ± 0.5 × range of the 5 previous sessions (its code includes today: look-ahead, removed) | reverses; out 12:00; **safety** |
| V4 | MULTI_TIMEFRAME | vn.py | M5 closes, M15 trend | M15 SMA(5) > SMA(20) and M5 RSI(14) ≥ 70 → long (mirror ≤ 30) | trend flips or RSI crosses 50; **safety** |
| V5 | MULTI_SIGNAL | vn.py | M1, target −3..3 | sum of RSI(14) ±20 around 50, CCI(30) ±10, M5 SMA(5) vs SMA(20) | target falls; **safety** per unit |
| V6 | DUALTHRUST_VN | vn.py | M1, stop orders | day open + 0.4 × yesterday's range (long, when the last close is above the open) / − 0.6 × (short); each side once a day | the opposite level (**its stop**); 22:45 |
| V7 | DOUBLE_MA_VN | vn.py | M1 closes | SMA(10) crosses SMA(20): limit at the signal close, valid one bar; reverses | opposite cross; **safety** |

## Verdict (as `research/social_strategies/PLAN.md`)

Per rule × symbol, "profitable" means all of: (1) at least 100 trades, 30 for rules deciding once a day (D1 rules
T1-T3, T5-T10, T13-T15, T18-T20, J1-J3, J5-J7); (2) mean R > 0 after costs, and > 0 in A (2020-01-02 to
2023-06-30) and B (2023-07-01 to 2026-11-06); (3) one-sided t-test p below Holm's threshold over all 594 pairs,
the ones without trades included; (4) still > 0 with spread and slippage doubled. 1, 2 and 4 without 3 =
"positive, not proven". Look-ahead check before any result: every rule's signal arrays on data cut at 2024-01-15
equal the full-data ones on every bar before the cut (a
planted next-day leak must fail it). The 594 pairs go into `RESEARCH_TRIALS`.

## Results (run once, 2026-12-06, after commit d91ba58; verdicts in `results/all_verdicts.csv`)

**0 of 594 pairs profitable.** 57 pairs are "positive, not proven". The best p-value is 0.0064 (HEIKIN_ASHI on
GBPJPY: t 2.51, 159 trades, A +0.014 R, B +0.22 R); Holm's first threshold is 0.000084 (t about 3.8). Only 13
pairs have p < 0.05 with a positive mean, fewer than the 29 that chance alone gives at 5 %.

**Where the positive pairs come from: the drift, not the signals.**
- 54 of the 57 are on the markets that rose over 2020-2026: yen crosses, gold, silver, BTC, US indices, oil.
- 20 of them are long-only rules (AWESOME, MACD_OSC, PSAR_JS, HEIKIN_ASHI, BOLLINGER_W).
- In the 37 that trade both ways, longs average +0.28 R and shorts -0.04 R; the longs do better in 32 of them.
This is the same pattern as every earlier study.

| Rule | Bars | Trades per symbol (median) | Negative symbols | Mean R (18 symbols) | Before spread and slippage* | Best symbol (mean R, t, trades) |
|---|---|---|---|---|---|---|
| AROON | M15 | 117 | 13 / 18 | -0.154 | -0.106 | USDCAD +0.092 (t 0.72, 80) |
| CCI_TQ | M15 | 176 | 17 / 18 | -0.189 | -0.144 | BTCUSD +0.284 (t 1.13, 230) |
| CMO | M15 | 140 | 16 / 18 | -0.107 | -0.040 | XAUUSD +0.159 (t 0.75, 151) |
| KELTNER_TQ | M15 | 132 | 12 / 18 | -0.055 | -0.024 | BTCUSD +0.200 (t 1.98, 241) |
| QSTICK | M15 | 76 | 12 / 18 | -0.042 | -0.012 | XAUUSD +0.063 (t 1.28, 89) |
| RSI_TQ | M15 | 44 | 13 / 18 | -0.085 | -0.027 | USOIL +0.392 (t 0.93, 34) |
| TRIX | M15 | 70 | 13 / 18 | -0.060 | -0.035 | XAUUSD +0.042 (t 0.35, 67) |
| ABERRATION | M15 | 80 | 11 / 18 | -0.038 | -0.030 | XAGUSD +0.143 (t 0.95, 68) |
| DUALTHRUST_TQ | M15 | 1024 | 14 / 18 | -0.011 | -0.003 | US100 +0.016 (t 1.50, 701) |
| ESCALATOR | M15 | 75 | 7 / 18 | +0.064 | +0.115 | XAUUSD +0.552 (t 1.78, 67) |
| FAIRY_FOUR_PRICE | M15 | 3272 | 18 / 18 | -0.490 | -0.395 | BTCUSD -0.196 (t -4.54, 2688) |
| FRACTAL_TREND | M15 | 8730 | 18 / 18 | -0.068 | -0.028 | US100 -0.014 (t -2.19, 6086) |
| HULL | M15 | 106 | 13 / 18 | -0.046 | -0.024 | USDCAD +0.046 (t 0.52, 105) |
| MOMENTUM_AR | M15 | 90 | 15 / 18 | -0.044 | -0.025 | XAUUSD +0.042 (t 0.41, 98) |
| PIVOT_POINT | M15 | 18 | 8 / 18 | +0.060 | +0.348 | EURJPY +1.145 (t 2.74, 21) |
| RBREAKER | M15 | 166 | 11 / 18 | -0.044 | -0.027 | US100 +0.073 (t 0.95, 187) |
| RBREAKER_DAY | M15 | 220 | 15 / 18 | -0.032 | -0.016 | USDJPY +0.015 (t 1.56, 312) |
| VORTEX | M15 | 62 | 11 / 18 | -0.024 | +0.004 | XAGUSD +0.644 (t 1.15, 59) |
| VOLUME_PRICE | M15 | 16 | 13 / 18 | -0.232 | -0.216 | XAGUSD +0.633 (t 0.63, 17) |
| ZSCORE | M15 | 88 | 13 / 18 | -0.027 | -0.008 | US100 +0.041 (t 1.38, 56) |
| DOUBLEMA_TQ | M1 | 41416 | 18 / 18 | -0.011 | -0.003 | US30 -0.003 (t -10.86, 39099) |
| AWESOME | M15 | 34 | 9 / 18 | +0.070 | +0.091 | XAUUSD +0.387 (t 1.38, 34) |
| SHOOTING_STAR | M15 | 0 | - | - | - | no trade on any symbol |
| RSI_30_70 | M15 | 42 | 11 / 18 | -0.029 | -0.008 | US30 +0.090 (t 1.33, 40) |
| BOLLINGER_W | M1 | 5064 | 16 / 18 | -0.002 | +0.007 | BTCUSD +0.089 (t 1.00, 178) |
| MACD_OSC | M15 | 37 | 6 / 18 | +0.088 | +0.109 | XAUUSD +0.372 (t 1.37, 37) |
| PSAR_JS | M15 | 104 | 10 / 18 | -0.006 | +0.013 | XAUUSD +0.157 (t 1.99, 96) |
| HEIKIN_ASHI | M15 | 154 | 7 / 18 | +0.008 | +0.027 | GBPJPY +0.112 (t 2.51, 159) |
| DUALTHRUST_JS | M1 | 312 | 10 / 18 | -0.003 | +0.005 | USDJPY +0.016 (t 1.33, 309) |
| MULTI_TIMEFRAME | M5 | 5965 | 18 / 18 | -0.013 | -0.005 | US100 -0.002 (t -1.40, 4572) |
| MULTI_SIGNAL | M1 | 306416 | 18 / 18 | -0.011 | -0.003 | US30 -0.003 (t -66.97, 289715) |
| DUALTHRUST_VN | M1 | 1448 | 9 / 18 | -0.011 | +0.016 | BTCUSD +0.045 (t 2.05, 1441) |
| DOUBLE_MA_VN | M1 | 123747 | 18 / 18 | -0.011 | -0.003 | US30 -0.003 (t -32.65, 115975) |

\* 2 x mean R - mean R with costs x2 (spread and slippage scale linearly).

- **SHOOTING_STAR** never trades on any symbol: its condition 3 compares the body with the signed mean body, as
  coded.
- **PIVOT_POINT** trades 18 times per symbol (median): on a continuous market the open is below S1 only after a
  gap. Its best pair (EURJPY, +1.15 R, t 2.74) has 21 trades, under the 30-trade minimum.
- **FAIRY_FOUR_PRICE** loses -0.49 R a trade on every symbol. Its stop at the day's open sits a few spreads from
  the entry.
- **The minute rules lose on all 18 symbols, before spread too:** DOUBLEMA_TQ, MULTI_SIGNAL, DOUBLE_MA_VN and
  MULTI_TIMEFRAME, on 6 000 to 300 000 trades each, measured on the 3-day-ATR safety stop.
- **The look-ahead check is stricter than in the two earlier studies.** Those (`research/social_strategies`,
  `PLAN.md` here) compared signals up to three days before the cut, so a leak of a day or two would pass. Their
  results were all negative, so no approval can come from it. This study compares every bar before the cut, and a
  planted next-day leak fails it.
- No rule is retuned or rerun: the published defaults were the test.
- **Trials:** `RESEARCH_TRIALS` 31 869 -> 32 463 in the validator.

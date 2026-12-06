# Strategies from the GitHub repo list (2026-12-06) — pre-registration

Owner's request (2026-12-06): "continue ce qui te reste à faire + aussi les repo pour créer des stratégies".
The list of 100 repos was read for trading rules. This file is written before any result is read. Rules are
taken as published (their own default parameters, no search). Nothing here touches a bot strategy file, the
validator's rules, paper or live.

## What the repos hold, and what is already tested here

| Repo | Rules it ships | Status in this repo |
|---|---|---|
| backtrader, zipline, bt, vectorbt, nautilus, lean (examples) | SMA cross, RSI, Bollinger, MACD, Donchian, pairs | already tested: census `research/prop_strategies/results/strategy_census.md` (58 rules), EMA crosses, Donchian, RSI(2), Bollinger MR, TTM squeeze |
| QuantConnect Lean alphas | generic families (EMA cross, RSI, MACD, pairs, mean reversion) | same families tested, not each rule |
| pysystemtrade (Carver) | EWMAC trend, carry, rel_mom, cs_mr | trend + carry tested (census #27/#28); rel_mom / cs_mr are continuous forecasts across instruments, not SL/TP trades: not codable for this bot |
| Oil Money (je-suis-tm) | NOK / CAD vs oil regression | author's own result negative on CAD, model broke in 2017 on NOK; no NOK here: not retested |
| je-suis-tm quant-trading | MACD, Dual Thrust, Parabolic SAR, Heikin-Ashi, London breakout, pairs, RSI pattern, Bollinger W, Awesome Oscillator, Shooting Star | London breakout and pairs (#49) tested; MACD #24, Dual Thrust #16, Parabolic SAR #26, Heikin-Ashi #29 were NOT tested: the census marks them covered by a tested sibling (#20, #15, #23); RSI pattern, Bollinger W, Awesome Oscillator, Shooting Star never tested (correction of 2026-12-06, after the owner asked) |
| freqtrade-strategies | crypto 5-min indicator mixes | crypto exchanges only, several hundred variants: not retested (one BTC CFD here) |
| **vn.py CTA (vnpy_ctastrategy/strategies)** | **AtrRsi, BollChannel, KingKeltner** | **never tested here: this study** |
| tqsdk-python examples | Aroon, CCI, CMO, Keltner, Qstick, RSI, TRIX, Aberration, Dual Thrust, Escalator, Fairy four price, fractal trend, Hull, momentum, pivot points, R-Breaker (x2), Turtle, Vortex, VWAP, volume-price, z-score, Kalman pairs, random forest, Chinese futures spreads | not read before 2026-12-06's correction; none tested except Turtle and pairs |
| vn.py CTA others | DualThrust, Turtle, DoubleMa, MultiTimeframe, MultiSignal | Turtle (social R3) and MA crosses tested; Dual Thrust only covered by #15; MultiTimeframe (RSI + 15-min MA trend) and MultiSignal never tested (correction of 2026-12-06) |

## The three rules (vn.py defaults, set on Chinese futures: FTMO data is out-of-sample for them)

| # | Name | Bars | Entry (decided on the closed bar, valid for the next bar only) | Exit |
|---|---|---|---|---|
| V1 | ATR_RSI | M1 | ATR(22) > mean of the last 10 ATR(22) values, and RSI(5) > 66 → buy at the next open; RSI(5) < 34 → sell | trailing stop 0.8 %: highest high since the bar before entry × 0.992 (short: lowest low × 1.008) |
| V2 | BOLL_CHANNEL | M15 | CCI(10) > 0 → buy stop at Bollinger(18, 3.4) upper band; CCI(10) < 0 → sell stop at the lower band | stop = highest high since the bar before entry − 5.2 × ATR(30) (short: lowest low + 5.2 × ATR(30)), recomputed every bar (it can move back, as in vn.py) |
| V3 | KING_KELTNER | M5 | buy stop at Keltner(11, 1.6) upper band and sell stop at the lower band, one cancels the other | trailing stop 0.8 %, as V1 |

Indicators as vn.py's ArrayManager (TA-Lib): ATR and RSI Wilder, Bollinger = SMA ± dev × population std,
Keltner = SMA(n) ± dev × ATR(n), CCI = (typical − SMA) / (0.015 × mean absolute deviation). Computed on the
whole history (vn.py uses a 100-bar window: the Wilder start weighs under 3 % after 78 bars).

Readings fixed here, where vn.py does not say or cannot apply:
- **Entry fill:** V1's "limit at close + 5 ticks" is a market order at the next open. A stop order fills at its
  level, or at the open when the bar opens beyond it. V3: when both bands are touched in one bar, the side nearer
  the open is taken (the order of prices inside a bar is unknown).
- **Stop in the entry bar:** vn.py places the first trailing stop at the close of the fill bar. Here the stop is
  in place from the fill (the bot cannot open a trade without one), at the same formula with the extreme =
  max(high of the signal bar, entry level) for a long. A trade whose first stop is not beyond the entry is not
  taken. R is measured on that first stop.
- **One position per symbol, no daily cap, no time exit** (vn.py has none). Engine news block kept (the bot's).

## Fixed method (as `research/social_strategies/PLAN.md`)

- **Data:** FTMO M1 bars read from MT5 (`backtest-data/m1`, 2020-01-02 to 2026-11-06, server clock = New York
  + 7 h), all 18 FTMO symbols of the bot. M15 = `research/prop_strategies/data/<SYM>_M15F.npz`; M1 and M5 are
  built from the same csv in memory.
- **Engine:** `research/prop_strategies/engine.py` costs unchanged (hourly FTMO spread, the bot's slippage and
  commission, swap scaled by price, gap through a stop fills at the open, stop first in the entry bar). The
  trailing stop is a separate simulator in `vnpy_cta.py` (the engine has none); the trade table is built by the
  engine's own code.
- **Periods:** A = 2020-01-02 to 2023-06-30, B = 2023-07-01 to 2026-11-06. No rule is changed after reading A.
- **Per rule × symbol, "profitable on this symbol" means all of:**
  1. at least 100 trades over 2020-2026 (30 for BOLL_CHANNEL: a 3.4-deviation band is rare by design);
  2. mean R per trade > 0 after all costs, and > 0 in A and in B separately;
  3. one-sided p-value of the mean R (t-test) below Holm's threshold over the 54 pairs (3 rules × 18 symbols,
     the ones that do not trade included);
  4. still > 0 with spread and slippage doubled.
  Pairs that meet 1, 2 and 4 but not 3 are "positive, not proven" — never profitable.
- **Look-ahead check before any result:** each rule's entries, entry levels and stop distances on data cut at
  2024-01-15 must equal the full-data ones on every bar up to three days before the cut. The simulator has its
  own self-check.
- **Trials:** the 54 pairs are added to `RESEARCH_TRIALS` in the validator (with the 165 of the social study).
- **Live:** neither the bot's live engine nor paper moves a stop after entry. A rule that passes would need that
  first; nothing is wired to the bot by this study.

## Results (run once, 2026-12-06, after commit 1855f14; verdicts in `results/verdicts.csv`)

**0 of 54 pairs profitable.** 1 pair "positive, not proven": ATR_RSI on USDJPY, 863 trades, +0.046 R
(t 1.24, p 0.11; A +0.072, B +0.022, costs x2 +0.038): a yen pair that trended for six years, far from Holm's
first threshold (p 0.0009).

| Rule | Negative symbols | Mean R (18 symbols) | Before spread and slippage* | Best symbol |
|---|---|---|---|---|
| ATR_RSI (M1) | 16 / 18 | -0.085 | -0.034 | USDJPY +0.046 (t 1.24) |
| BOLL_CHANNEL (M15) | 15 / 18 | -0.080 | -0.021 | USDJPY +0.005, US30 +0.005, US100 +0.001 |
| KING_KELTNER (M5) | 17 / 18 | -0.092 | -0.042 | USDJPY +0.013 (t 0.34) |

\* 2 x mean R - mean R with costs x2 (spread and slippage scale linearly). Even without them, the three rules
lose on average; the few symbols above zero before costs are the yen crosses and US indices, the markets that
drifted over the window (same pattern as every earlier study).

- Stops are what the rule says: the first stop sits at a median 0.79-0.87 % of the price.
- XAGUSD, USOIL, UKOIL, BTCUSD lose about -0.3 R per trade on 10 000-18 000 trades: a 0.8 % stop is about an
  hour of their noise on M1/M5 (median hold 1 h, 24-26 % winners), so the rule pays the spread over and over.
- No rule is retuned or rerun: the defaults were the test.

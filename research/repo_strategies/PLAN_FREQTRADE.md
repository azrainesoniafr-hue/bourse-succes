# freqtrade-strategies on FTMO BTCUSD — pre-registration

Owner, 2026-12-07: "Oui, freqtrade" (to "Je lance l'étude freqtrade-strategies sur BTCUSD ?").
Written before any result is read. Each strategy as its file codes it, with its published settings (`buy_params` /
`sell_params` when the file has them, else the parameter defaults): no search, no tuning.
Source read as text on 2026-12-06 (raw.githubusercontent.com, `freqtrade/freqtrade-strategies`, `user_data/strategies`;
the helpers from `freqtrade/technical`; freqtrade's backtesting documentation). Nothing cloned, installed or run.
Nothing here touches a bot strategy file, the validator's rules, paper or live.

## Scope

**Market:** BTCUSD only, the bot's one crypto market (the repo's strategies are written for crypto pairs).

**Tested (57 strategies):**
- berlinguyinca (29): ADXMomentum, AdxSmas, ASDTSRockwellTrading, AverageStrategy, AwesomeMacd, BbandRsi, BinHV27,
  BinHV45, CCIStrategy, CMCWinner, ClucMay72018, CofiBitStrategy, CombinedBinHAndCluc, EMASkipPump,
  Freqtrade_backtest_validation_freqtrade1, Low_BB, MACDStrategy, MACDStrategy_crossed, MultiRSI, Quickie,
  ReinforcedAverageStrategy, ReinforcedQuickie, ReinforcedSmoothScalp, Scalp, Simple, SmoothOperator, SmoothScalp,
  TDSequentialStrategy, TechnicalExampleStrategy.
- Top level (21): Bandtastic, Diamond, GodStra, Heracles, HourBasedStrategy, InformativeSample, MultiMa,
  PatternRecognition, PowerTower, Strategy001, Strategy001_custom_exit, Strategy002, Strategy003, Strategy004,
  Strategy005, Supertrend, SwingHighToSky, TrendRiderStrategy, UniversalMACD, hlhb, mabStra.
- futures (7): FAdxSmaStrategy, FReinforcedStrategy, FSampleStrategy and VolatilitySystem trade both ways
  (`can_short = True`); FOttStrategy, FSupertrendStrategy and TrendFollowingStrategy set no `can_short`, so only their
  long side trades.

**Not tested, and why (decided now):**
- DoesNothingStrategy: no rule. BreakEven: its entry is `loc[(), 'enter_long'] = 0`, it never enters (an ROI demo).
- CustomStoplossWithPSAR, FixedRiskRewardLoss: examples of the custom-stoploss API with no ROI or timeframe of their
  own (they take the user's config); FixedRiskRewardLoss enters on every candle.
- AlmgrenChrissStrategy, TWAPStrategy: order-slicing execution demos.
- multi_tf: needs ETH/BTC 1h, a second market we do not trade.
- lookahead_bias/DevilStra, GodStraNew, Zeus, wtc: published by the repo as look-ahead examples.
- hyperopts/GodStraHo: a hyperopt space, not a strategy.

Diamond (`high` shifted 7 crossing `volume × 0.942`), PowerTower (close above an older close to the power 3.849) and
GodStra (Ichimoku base line below 0.063) compare a price with tick volume, with a power of a price or with a small
constant: on BTC they should never trade. They stay in, as coded.

## Data

- FTMO BTCUSD M1 bars from MT5 (`backtest-data/m1/BTCUSD_M1.csv.gz`, 2021-09-25 to 2026-11-06, server clock =
  New York + 7 h), bid prices, FTMO tick volume as `volume`.
- freqtrade's candles are UTC: server time − 7 h is New York time, converted to UTC (the one repeated autumn hour is
  read as summer time). Each strategy's candles (1m, 5m, 15m, 1h, 4h, 12h, 1d) and every informative or resampled
  frame are built from these M1 bars on UTC boundaries (open first, high max, low min, close last, volume sum).
  A candle with no M1 bar does not exist (FTMO's daily break and weekend gaps): no filled flat candles.
- Indicators: TA-Lib's algorithms reimplemented exactly (seeds, lookbacks, leading NaN skipped as the Python wrapper
  does), qtpylib and `technical` helpers as their source codes them, the `ta` library (installed, 0.11.0) where a
  strategy calls it (Heracles, GodStra).
- Code is read as it ran for its authors (pandas 2.x, before copy-on-write): FOttStrategy's
  `df["Var"].iat[i] = …` fills the column; `df.loc[(), col] = 1` selects no row (Low_BB and PatternRecognition have
  no exit signal); `IntParameter.range` outside hyperopt is the one value.

## Backtest: freqtrade's rules with `--timeframe-detail 1m`

- Signals of the closed candle c − 1 act during candle c. Entries only at candle opens, i.e. at the first M1 bar of
  a candle: long when `enter_long` and not `exit_long` and not `enter_short`; short (only if `can_short`) when
  `enter_short` and not `exit_short` and not `enter_long`. One trade at a time. No new entry in the candle where a
  trade closed, except a futures reversal: a trade closed by its exit signal at a candle's open, with the opposite
  entry valid, reopens the other way at the same open.
- Every M1 bar of an open trade is checked in freqtrade's order:
  1. exit signal at the bar's open (`exit` and not `enter`; with `exit_profit_only`, only if profit at the open
     > `exit_profit_offset` = 0), else `custom_exit` at the open;
  2. stop: long on the bid low, short on the ask high; filled at the stop, or at the open when the bar opens beyond it;
  3. ROI: the `minimal_roi` entry with the largest key ≤ minutes since entry (none if no key ≤), reached when the
     profit at the bid high (long) / ask low (short) is above it; filled at the ROI price, or at the open when the bar
     opens beyond it; `ignore_roi_if_entry_signal` skips ROI while the entry signal is on;
  4. trailing stop (where set): moved from the bar's high (long) / low (short) after the bar, never back: distance
     |stoploss|, or `trailing_stop_positive` once the profit at that extreme passes the offset; with
     `trailing_only_offset_is_reached`, not moved before. This is more cautious than freqtrade's "high first" inside a
     candle, and a trailed stop goes before ROI in the same M1 bar (freqtrade gives ROI first there).
- freqtrade's own arithmetic for these decisions: fee f = 0.000325 a side (FTMO's BTC commission);
  profit long = (rate(1−f) − open(1+f)) / (open(1+f)), short = (open(1−f) − rate(1+f)) / (open(1−f)), × leverage;
  ROI price long = open(1+f+roi)/(1−f), short = open(1−f−roi)/(1+f); stop = open × (1 ∓ |stoploss| / leverage);
  `open` = our fill price.
- Trades still open on the last bar close there.
- Warm-up: indicators run on all the data; entries from 2021-11-01 00:00 UTC.

## Costs, fills and R

- The research engine's: hourly FTMO spread (about 10.5 $), the bot's slippage (2 $ a round trip, half a side),
  swap (−30 % a year on the position value, both ways, triple on Friday), entries refused in the M1 bars of the
  news block (08:30 and 10:00 New York, 14:00 on FOMC days). Long buys at ask + half the slippage, sells at
  bid − half; short the mirror.
- Commission: the bot's real BTC figure, 0.065 % of the entry price a round trip (`commission_per_lot` with the
  price), not the engine's flat 6 $.
- R = net P&L / (entry × |stoploss| / leverage), the strategy's own stop distance.

## Per-strategy readings (decided now)

- **TrendRiderStrategy:** `custom_exit` at each M1 open: ≥ 2 h and profit < −1.5 %, ≥ 4 h and < 0, ≥ 8 h and < 0.5 %,
  ≥ 16 h and < 1 %, ≥ 24 h. Its `confirm_trade_entry` confidence gate is computed on the signal candle and folded into
  the entry. Protections: CooldownPeriod 20 min; StoplossGuard 720 min / 3 stop or trailing-stop losses / 60 min;
  MaxDrawdown 1 440 min / 5 trades / 10 % / 300 min, the drawdown taken on compounded profit ratios; each lock ends at
  the next candle open after (last close + duration), as freqtrade rounds it. Fear-and-greed 50 and funding 0 are its
  own constant stubs. Its 4h, 1d and "BTC/USDT 1h" informative frames all come from our BTCUSD data (merged as
  `merge_informative_pair` does: a candle is used once closed). Its 1d EMA(200) has no value before mid-2022 (our data
  start), so its pullback entry cannot fire before then.
- **Strategy001_custom_exit:** exits at an M1 open when the last closed 5m candle's RSI(14) > 70 and the profit is > 0.
- **VolatilitySystem:** leverage 2 (R on half the price move of its −1 stop), half stake plus one add-on of the same
  size: a fresh signal in the trade's direction on candle s (signal on s, not on s − 1) adds a unit at the first M1
  bar of s + 1 (its order date is then more than one candle old). Each unit is one trade row; both close together;
  the stop follows the average entry. The exit signal is the opposite entry, so it reverses.
- **InformativeSample:** "BTC/USDT 15m" is our own 15m candles.
- **MultiRSI:** resamples of 10 and 40 minutes; **ReinforcedAverageStrategy:** 2-day bins from the first day of the
  data (pandas `origin='start_day'`); **CCIStrategy / ReinforcedSmoothScalp:** 5-minute resamples of 1m;
  **ReinforcedQuickie / FReinforcedStrategy:** 1-hour resamples of 5m. All merged by `technical.resampled_merge`.
- **GodStra:** `ta.add_all_ta_features` (fillna) after `ta.utils.dropna`. **Heracles:** `ta.volatility` Keltner
  width and Donchian %B after `dropna`; `buy_indicator_shift` = 15 from `buy_params`.
- **FOttStrategy:** the OTT stop loops are run as the code runs them, to their fixed point.
- **TDSequentialStrategy:** its row loop as coded (the `row` it reads is the frame before the loop's writes).
- **PatternRecognition:** CDLHIGHWAVE = −100 on 1d candles. **Strategy002:** CDLHAMMER = 100.
- **HourBasedStrategy:** UTC hour of the candle in 4-24 to enter; its exit `between(22, 21)` is empty.
- **mabStra, UniversalMACD:** their exit bounds are inverted (min > max): no exit signal.

## Verdict (as `PLAN_ALL.md`)

Per strategy, "profitable" means all of: (1) at least 100 trades, 30 for 4h, 12h and 1d strategies (AverageStrategy,
ReinforcedAverageStrategy, Heracles, MultiMa, hlhb, mabStra, GodStra, PatternRecognition); (2) mean R > 0 after costs,
and > 0 in A (entries to 2023-06-30) and B (from 2023-07-01); (3) one-sided t-test p below Holm's threshold over the
57 strategies, those without trades included; (4) still > 0 with spread and slippage doubled. 1, 2 and 4 without 3 =
"positive, not proven". The 57 go into `RESEARCH_TRIALS`.

## Checks before any result

- Simulator self-check on hand-made bars: ROI by minutes, stop before ROI, exit signal at the open, `exit_profit_only`,
  trailing with and without offset, `ignore_roi_if_entry_signal`, reversal, add-on, gap through the stop, no
  re-entry in the closing candle, protections lock.
- Indicators against the `ta` library or pandas after warm-up (RSI, ATR, ADX/DI, CCI, MFI, stochastics, EMA, MACD,
  SAR, OBV steps, TEMA, Bollinger), and hand cases for the two candle patterns.
- Look-ahead: every strategy's signal columns on data cut at 2024-01-15 00:00 UTC equal the full-data ones on every
  candle closed before the cut; a planted next-candle leak must fail.

## Results (run once, 2026-12-07, after commit 3a7e2ec)

Checks before the run: simulator self-check ok; indicators equal the pandas references (largest relative gap
2.7e-10, BBANDS); look-ahead ok on all 57 strategies, the planted leak caught.

**0 of 57 profitable.** 102 311 trades in all. Diamond, GodStra and PowerTower never trade, as expected.
Holm's first threshold is 0.05 / 57 = 0.00088; the best p is 0.169 (CombinedBinHAndCluc, 56 trades, below the 100
needed). One "positive, not proven": ReinforcedAverageStrategy (120 trades, +0.002 R, t 0.08, +0.035 % of the price a
trade): zero in practice.

Net mean R > 0: 6 of the 54 that trade, none with a usable sample:
| strategy | trades | net % a trade | why not |
|---|---|---|---|
| CombinedBinHAndCluc | 56 | +0.37 | < 100 trades, A negative |
| BinHV45 | 12 | +0.20 | 12 trades, B negative |
| UniversalMACD | 31 | +0.15 | < 100 trades, A negative |
| VolatilitySystem | 250 | +0.10 | t 0.19, B negative |
| ReinforcedAverageStrategy | 120 | +0.04 | t 0.08 |
| Low_BB | 11 | +0.01 | 11 trades, costs ×2 negative |

The scalpers lose on costs: before commission and swap (spread and slippage already in the fills) 28 of 54 are
positive; after them, 6. Scalp (19 523 trades, t −53.8), TechnicalExampleStrategy (28 368, t −31.6),
ASDTSRockwellTrading (15 819, t −23.7) and CofiBitStrategy (4 050, t −10.1) are the clearest. FSampleStrategy,
TrendFollowingStrategy and PatternRecognition are positive before swap and commission (+0.8 to +1.6 % a trade) and
negative after (−0.6 to −0.9 %): long holds pay BTC's −30 % a year swap.

Files: `results/freqtrade_results.json`, `results/freqtrade_verdicts.csv`; trades in `results/trades/FT_*` (not in
git). The 57 are added to `RESEARCH_TRIALS` (32 463 → 32 520). Do not redo, do not tune.

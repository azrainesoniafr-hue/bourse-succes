# The 20 repos of the list never opened — pre-registration

Owner, 2026-12-09: "continue ce qui te reste à faire et cela : [les ~20 dépôts de stratégies jamais ouverts] (sur
les 100 repos de base)". Written before any result is read. Each rule as its source codes it, with its published
settings: no search, no tuning. Sources read as text on 2026-12-09 (api.github.com trees, raw.githubusercontent.com
HEAD). Nothing cloned, installed or run. Nothing here touches a bot strategy file, the validator's rules, paper or live.

## Scope (precedents)

- Crypto bots (gekko, zenbot, crypto-trading-bot, OctoBot, Crypto-Signal, gocryptotrader, Binance-volatility-bot,
  NostalgiaForInfinity, Superalgos): **BTCUSD only**, as `PLAN_FREQTRADE.md` (written for crypto pairs; price
  thresholds in USDT read as USD on FTMO BTCUSD).
- Stock and futures frameworks (abu, Qbot, Stock-Prediction-Models, ai_quant_trade, QUANTAXIS, hikyuu, wtpy,
  timercrack/trader, zvt, myhhub/stock, pythonstock/stock, Sequoia-X): the **18 FTMO symbols**, as `PLAN_ALL.md`.
- czsc: excluded in `PLAN_ALL.md` (signal library, no rule).
- A rule identical (logic and settings) to one tested before (`PLAN.md`, `PLAN_ALL.md`, `PLAN_FREQTRADE.md`, social,
  prop, Chalom studies) is not rerun.
- Fixed readings: `PLAN_ALL.md`'s (decision on a closed bar, trade at the next bar's open; costs, news block, stop
  first; a rule with no stop gets the 3 x ATR(14) safety stop of the previous completed day, R on that stop).

## Rules per repo (decided while reading, before any code or result)

### askmike/gekko (spot, long only: advice `short` = sell to cash; sample config: Binance USDT-BTC, 60 min candles)
Indicators: EMA seeded with the first price (k = 2/(n+1)); RSI with SMMA (Wilder); CCI = (TP - mean TP) /
(0.015 x mean abs dev) over `history` 90; DEMA = 2 EMA - EMA(EMA); MACD result = histogram (diff - signal); PPO in
percent, hist = ppo - signal. "Persistence p": the condition must hold p candles in a row, advice once per run.
- G_CCI: CCI(90) <= -100 → buy; >= 100 → sell (persistence 0: first candle).
- G_DEMA: diff = SMA(21) - DEMA(21); diff > 0.025 → buy (on change of trend); < -0.025 → sell.
- G_MACD: MACD(10,21,9) hist > 0.025 for 1 candle → buy; < -0.025 → sell. (talib-macd, tulip-macd: same rule, not
  rerun.)
- G_PPO: PPO(12,26,9) hist > 0.025 for 2 candles → buy; < -0.025 → sell.
- G_RSI: RSI(14) < 30 (1 candle) → buy; > 70 → sell.
- G_STOCHRSI: StochRSI = (RSI(3) - min) / (max - min) of the last 3 RSI(3) x 100; < 20 for 3 candles → buy;
  > 80 for 3 → sell (duration reset when between).
- G_TMA: SMA 7 / 25 / 99: 7 > 25 > 99 → buy; 7 < 25 and 25 > 99 → sell; 7 > 25 and 25 < 99 → sell.
- G_TSI: TSI(13, 25) < -25 → buy; > 25 → sell.
- G_UO: UO(7/14/28, weights 4/2/1) < 30 → buy; > 70 → sell.
- G_VARPPO: TSI(13,25) < -25 + 120 x PPOhist → buy; > 25 - 120 x PPOhist → sell (persistence 0).
- G_ADX: tulip ADX(15) > 30 → buy; < 20 → sell (no direction, as coded).
- G_MULTI: tulip ADX(2) > 24.52 and MACD(4, 7, 23.7) hist > 14.498 → buy; ADX < 55.74 and hist < -9.652 → sell.
- Not rules: custom, noop, DEBUG_*.

### DeviaVir/zenbot (tree 52872fb4; spot, long only: `buy` enters, `sell` exits; conf-sample: no stops, maker
orders at the period price)
Each rule = `extensions/strategies/<name>/strategy.js` (`calculate` + `onPeriod`) with its `getOptions` defaults and
default `period_length`. A signal is acted on once (zenbot ignores a buy while holding, a sell while flat).
- In (BTCUSD, bar = its default period): bollinger 1h, cci_srsi 20m, crossover_vwap 120m, dema 1h, ehlers_ft 30m,
  ehlers_mama 60m, ehlers_trend 30m, ichimoku 4h, ichimoku_score 60m, kc 1h, macd 1h, momentum 1h, multi 30m (votes
  of pivot, macd, ehlers_ft, momentum), pivot 30m, renko 15m, rsi 2m, sar 2m, speed 1m, srsi_macd 30m, ta_ema 10m,
  ta_ppo, ta_srsi_bollinger 5m, ta_stoch_bollinger 3m, ta_trix, ta_ultosc, ti_bollinger 5m, ti_hma, ti_stoch 5m,
  ti_stoch_bollinger 5m, trend_bollinger 1h, trend_ema 2m, trust_distrust 30m, vpt 30m, wavetrend 1h (bars marked
  without a size: read from the file when coded).
- As coded, noted while reading: in macd and dema the overbought `sell` / `sold` set first is overwritten by the
  histogram block's `else null` in the same period, so it acts only on a histogram cross; `sold` is no zenbot signal.
- Same rule as another (not rerun): ta_macd (= macd, same settings) unless its defaults differ; ta_macd_ext checked
  when coded.
- Out: neural (a network trained online: ML), noop (no rule), stddev (100 ms bars), trendline (30 s bars; we have M1).

### Haehnchen/crypto-trading-bot (the list's "Haehnchen/crypto-bot", renamed; `src/strategy/strategies/*.ts`)
The repo fixes no bar size ("adjust the period in the backtest/live config"): read at **15m**, chosen now.
- In: awesome_oscillator_cross_zero (AO crosses 0, SMA200 filter), cci (CCI 14 reversals, SMA200/EMA200 filter),
  cci_macd, macd (histogram cross, HMA/SMA200 filter), obv_pump_dump (long only), parabolicsar (0.02 / 0.2),
  pivot_reversal_strategy (pivots 4/2, SMA200 filter), trader (Bollinger 40 squeeze breakout, long only),
  dip_catcher (HMA/BB retracement, Ichimoku filter). Their own stop / profit options as coded.
- Out: noop (random dice entries), dca_dipper (dollar-cost averaging: adds to the position on every signal).

### Drakkar-Software/OctoBot (tentacles now in `packages/tentacles`; profiles in `packages/tentacles/profiles`)
- In: **daily_trading** profile (BTC/USDT; SimpleStrategyEvaluator over DoubleMovingAverageTrendEvaluator +
  RSIMomentumEvaluator on 1h, 4h, 1d; DailyTradingMode, `use_stop_orders` true) and **dip_analyser** profile
  (4h DipAnalyserStrategyEvaluator: Klinger reversal + RSIWeightMomentum + InstantFluctuations 1m 1 % / 400 %;
  DipAnalyserTradingMode: buys the weighted dip, sells in 3 limit orders at +4 / 7 / 10 %, never a stop: safety
  stop for R), each with its profile's `specific_config` and the tentacles' defaults (OctoBot-Tentacles files).
- Out: ai_trading, gpt_trading (LLM), arbitrage, copy / profile_copy / signal / tradingview trading (external
  signals), grid, trailing_grid, staggered_orders (grids), simple_dca, smart_dca (DCA), index_trading (basket
  rebalancing), market_making, itm_predictions_market, non-trading.

### CryptoSignal/Crypto-Signal
- Out: an alert tool (hot / cold notifications on daily candles: RSI 30/70, StochRSI 20/80, MFI, MACD and momentum
  sign, OBV, Ichimoku, MA crossovers), no entry, exit or position: no published trading rule, as czsc in
  `PLAN_ALL.md`. Its RSI 30/70 daily alert is the rule tested as J3.

### thrasher-corp/gocryptotrader (backtester strategies)
- In: **rsi** with its example config `rsi-api-candles.strat` (Binance BTC/USDT spot, 3 h candles, RSI(14) <= 30
  → buy, >= 70 → sell; one position, spot long only).
- Out: dollarcostaverage (DCA), top2bottom2 (ranks four coins against each other), binancecashandcarry (spot vs
  futures basis).

### CyberPunkMetalHead/Binance-volatility-trading-bot (`Binance Detect Moonings.py`, `config.yml`)
- In: the volatility rule as configured: prices sampled every 12 s (2 min / 10), buy when the last 10 samples rose
  (min before max) by more than 10 %; take profit 0.8 % turns into a trailing stop 0.4 % / trailing target 0.1 %;
  stop loss 5 %. On M1 bars: a rise of more than 10 % from a low to a later high within the last 2 bars. It may
  never trade on BTC: it stays in, as coded (as Diamond in `PLAN_FREQTRADE.md`).
- Out: its signalling modules (`signalsamplemod`, `pausebotmod`: TradingView's rating service, an outside service
  with no published formula here).

### iterativv/NostalgiaForInfinity
- Out: one freqtrade strategy of about 80 000 lines (X7: 5m, 187 entry conditions, informative 15m to 1d and BTC),
  with `position_adjustment_enable = True` (it buys again into open positions: "grinding"), excluded like grids
  and DCA; it cannot be ported faithfully in a bounded time either.

### Superalgos/Superalgos
- In: the two community trading systems the repo documents with their rules (`Docs-Topics/.../Community-Trading-
  Systems`): **Weak-Hands Buster** (BTC/USDT, 1 h decisions on Bollinger %B, BB MA and deviation; two strategies)
  and **BB Top Bounce** (BTC/USDT 1 h, short after a close back inside the upper band on a red candle, with its
  filters), each with the stop and take-profit phases its page states. What the page leaves unstated is read when
  coded and written here before the run.
- Out: everything else (the platform, tutorials, no other bundled rule).

### bbfamily/abu (factors in `abupy/FactorBuyBu`, `FactorSellBu`; combinations from `abupy_lecture`)
The factors are building blocks; the rules are the combinations its lectures run. Daily bars, decision on the
close, order "tomorrow".
- In: **ABU_BREAK_FUT** (lecture 11, futures): long when the close is the highest close of 21 or of 42 days
  (AbuFactorBuyBreak), short when it is the lowest (AbuFactorBuyPutBreak); exits AbuFactorAtrNStop (stop 1.0 ATR,
  target 3.0 ATR), AbuFactorPreAtrNStop (1.5: one-day drop beyond 1.5 ATR), AbuFactorCloseAtrNStop (1.5: trailing
  on the close once in profit). **ABU_BREAK_STK** (lecture 1): long when the close is the highest of 60 or 42
  days, out when it is the lowest close of 120 days (no stop: safety stop for R).
- Not rerun separately: the other factors (double MA, up-down trend, weekday, demos) are building blocks with no
  lecture combination of their own; the 42/60/120-day breakouts above are abu's published systems.

### UFund-Me/Qbot (daily stock examples; backtrader orders fill at the next open)
- In, long only, each as its file codes it: **QB_ADX** (`adx_strategy.py`: EMA 13 > 55 > 89, ADX(14) ≤ 25 and
  rising, MACD histogram rising → buy; out 3 days later), **QB_SMA15** (`bigger_than_ema_bt.py`: close above
  SMA(15) → buy, below → sell), **QB_SMA5** (`klines_bt.py`: the same with SMA(5)), **QB_BOLL**
  (`boll_strategy_bt.py`, the live branch: close below Bollinger(13, 2) lower band → buy, above the upper → sell),
  **QB_RSI50** (`multi_strategy_bt.py`: RSI(14) crosses down through 50 with the close above SMA(15) → buy;
  crosses up through 50 with the close below → sell), **QB_SMA_CROSS** (`sma_cross_strategy_bt.py`: SMA 10 / 30
  cross), **QB_RSI6_MIN** (`pytrader/strategies/CCI.py`, minute bars read as M1: RSI(6) now or last bar < 35 and
  rising → buy 1 % of the balance (adds each bar: up to 3 units, as PLAN_ALL's pyramiding rules); RSI(6) > 80 and
  falling → sell all; close below the 23-bar mean while losing → sell all). No stop in any: safety stop for R.
- Out: lstm / rl / ssa-with-ML (ML), aroon (convertible-bond selection across many bonds), signal_strategy (reads
  outside signal files), multi_factor and undervalued picking, HighGrowth (stock screening), HindenburgOmen
  (market breadth of the whole exchange), pyfutures (connection demos: `sma_cross` buys when in a position and
  sells when flat, no rule), StochRSI and rsi_departure (pytrader minute scripts for one A-share with fixed T
  amounts: read when coded; out if they need the stock's lot rules), arbr (index picking).

### huseinzol05/Stock-Prediction-Models (`agent/*.ipynb`, daily closes, one share long only)
- In: **HZ_TURTLE** (`1.turtle-agent`: close below the lowest close of the previous N days → buy, above the highest
  → sell; N = 10 % of its dataset's length), **HZ_MA** (`2.moving-average-agent`: SMA short above SMA long → in;
  windows 2.5 % and 5 % of the dataset's length), **HZ_ROLLING** (`3.signal-rolling-agent`, delay 4, as coded).
  The window lengths are taken from the length of the notebook's own dataset (read from the repo when coded, written
  here before the run). Trades at the next open (the notebooks fill at the signal close).
- Out: `23.abcd-strategy-agent` (picks its a-b-c-d points over the whole series, future included: look-ahead), and
  every other agent of the folder (reinforcement learning, evolution, neural networks: ML).

### charliedream1/ai_quant_trade
- In, daily bars, long only (the examples' `target` positions are 0 or 1): **CQ_BOLL_BREAK**
  (`bollinger_breakout_strategy.py`: close above mean + k sd of 20 → in, close below the mean → out), **CQ_DUAL_MA**
  (`dual_ma_strategy.py`: MA 5 / 20 cross), **CQ_MACD** (`macd_trend_strategy.py`: DIF / DEA 12-26-9 cross),
  **CQ_MOM_VOL** (`momentum_volume_breakout_strategy.py`: close above the lookback high with volume >= 1.2 x its mean
  → in; close below the 5-bar mean close → out), **CQ_RSI_MR** (`rsi_mean_reversion_strategy.py`: RSI(14) <= 30 →
  in, >= 70 → out). Their remaining defaults (k, lookback) as each file reads them.
- In: the signal engines of `egs_skill/vibe_trading_skills` that trade one market: candlestick, chanlun,
  elliott-wave, harmonic, ichimoku, minute-analysis, seasonal, smc, technical-basic, volatility (**CQ_V_<name>**),
  each with its file's defaults, on the bar size its file names (D1 if none).
- Out: etf_momentum_rotation, etf_trend_allocation, industry_rotation, standard_port, `egs_trade` momentum_rotation
  (ranks several assets), lightgbm_rank, xgboost_rank, mlp_ensemble (ML), function_signal (a fixed close threshold
  of one example stock); skills cross-market, fundamental-filter, multi-factor, pair-trading (several assets or
  company accounts).

### yutiansut/QUANTAXIS
- Out: `qapro-rs/src/qastrategy/t00.rs` opens and closes on `rand::random()` (a random demo); `QAStrategy/qactabase.py`
  is the base class. No published rule.

### fasiondog/hikyuu
- In: **HK_TURTLE** (`examples/quick_crtsg.py` = `Turtle_SG.py`: close >= highest high of the previous 20 days → buy,
  <= lowest low of 20 → sell; no stop: safety stop; differs from the social study's turtle, which has 20/10 and a
  2 N stop), **HK_DEMO1** and **HK_DEMO2** (the `Demo1` / `Demo2` notebooks' systems: weekly MACD condition with a
  daily signal, their settings as the notebooks set them), **HK_SYS_2MA** (`strategy_demo2/3`: the built-in part
  `default.sys.趋势双均线`, its definition fetched from the repo's parts when coded). Daily, long only (A-shares).
- Out: `strategy_demo1` (prints quotes, no rule).

### wondertrader/wtpy (`demos/Strategies`, settings from `demos/cta_fut_bt/runBT.py`)
- In: **WT_DUALTHRUST** on **M5** bars: range = max(HH - LC, HC - LL) of the 29 bars before the current one, bounds
  = the current bar's open ± 0.1 x range, checked on each closed bar (the high reaching the upper bound → long, the
  low the lower → short; its reversal and exit lines as coded). Not one of the three dual thrusts tested in
  `PLAN_ALL.md` (those are daily ranges and day opens).
- Out: T1 (a cointegrated pair of two futures), HftStraDemo (tick order-book demo), StraCtaUnitTest (API test).

### timercrack/trader
- Out: brother2 (a breakout with ATR, whose BreakPeriod / AtrPeriod live in the user's database: the repo publishes
  no value), kronos (a pretrained forecasting model: ML).

### zvtvz/zvt (`examples/trader`; the factors' code from `zvt/factors`, fetched when coded)
- In, daily stock timing per market, long only: **ZV_MA** (`ma_trader` MyMaTrader: CrossMaFactor windows 5 / 10),
  **ZV_BULL** (`ma_trader` MyBullTrader: BullFactor), **ZV_MACD_DAY** (`macd_day_trader`: GoldCrossFactor daily, with
  its `on_profit_control`), **ZV_MACD_WEEK_DAY** (`macd_week_and_day_trader`: weekly and daily GoldCrossFactor both),
  **ZV_KEEP_RUN** (`keep_run_trader`: weekly BullFactor and daily GoldCross; out if its pool step ranks stocks).
- Out: follow_ii (institutional holdings), dragon_and_tiger (exchange "dragon-tiger" lists), factors
  `fundamental_selector` (company accounts).

### myhhub/stock, pythonstock/stock, sngyai/Sequoia-X
- Out: stock screeners (`instock/core/strategy/*`, `guess_*` jobs, `sequoia_x/strategy/*`: platform, high tight
  flag, turtle screen, RPS breakout, limit-up patterns...). Each returns the A-shares that match on a day, with no
  exit, stop or position: no trading rule, as Crypto-Signal. Several need A-share data (limit-up, private
  placements, RPS ranks over the market). `instock/trade/strategies` are broker demos (IPO subscription).

## Added while coding, before any result (2026-12-09, `repos3_rules.py`)

- **Bars:** built from the FTMO M1 csv on the server clock, left-labelled (minute sizes divide the hour, so H1 and
  below match UTC candles; 120m and 4h buckets are server-clock ones). Indicators: TA-Lib equivalents from
  `freqtrade_rules.py`; EMA seeds (first value or SMA) only differ during the warm-up.
- **Positions:** a buy / sell (or long / short / close) decided on a bar's close is the target from the next open
  (`units`, safety stop); after a safety stop the rule re-enters only when its target changes (`PLAN_ALL.md`).
- **gekko:** tulip-adx runs on its own `candleSize = 10` (10 min), tulip-multi-strat on `candleSize = 1` (M1); the
  others on the sample config's 60 min. The trend counter keeps its count through neutral candles (StochRSI resets).
- **zenbot:** lib/sma.js and lib/bollinger.js use the periods before the current one; keltnerchannel 1.4 = SMA of
  the typical price ± SMA of high - low, previous 20 periods; bollinger-bands 3.0 = population sd.
  - macd: its overbought RSI(25) >= 70 is a real `sell` that returns before the histogram test (the reading note
    above was wrong); dema's overbought gives `sold` (no order) and skips the test; ta_macd's gives `sold`,
    ta_macd_ext's `sell` with SMA averages: **ta_macd and ta_macd_ext differ from macd, both are tested.**
  - ehlers_mama and ehlers_trend pass the strategy state to `tv.HAohlc4` (no OHLC on it): NaN source, they never
    trade; vpt sets `s.trend`, never `s.signal`: never trades. Kept, as coded (as Diamond in `PLAN_FREQTRADE.md`).
  - **wavetrend: excluded** — its order size changes with the zone (`sell_pct` / `buy_pct` 99, 5 or 1 %): it scales
    in and out, like the DCA and grid rules left out.
  - rsi: `s.asset_capital` is set by the engine and stays > 0 after the first buy (`sell_pct` 99 leaves 1 %);
    `s.currency_capital` is never set (false). multi: its four sub-strategies share `s.signal` (not reset between
    them) and `s.trend`. renko: rebuilt each period from 201 periods back, walking newest to oldest, as coded.
    trend_bollinger's oversold branch reads a value nothing computes (never taken). sar: before any trade it
    signals its trend every period.
- **crypto-trading-bot:** `lastSignal` = the open position's side. obv_pump_dump, trader and
  pivot_reversal_strategy only open positions (their exits are the user's watchdog settings, none by default):
  out at the safety stop only, a new entry when flat. dip_catcher's three HMAs are all HMA(9) of the close (its
  `hma_*_candle_source` defaults are 'close'); its cloud is Ichimoku x 4 (spanB = 208-period mid, not displaced).

- **OctoBot: both profiles out.** DailyTradingMode sizes each order from the evaluation's strength (10 to 90 % of
  the funds left, limit orders priced from the risk setting) and buys again on each new LONG state; DipAnalyser
  buys a weighted share of the funds on every dip signal, each with its own sell orders. Both scale in and out, like
  wavetrend above and the DCA rules: not one position. (Its DoubleMovingAverage evaluator also normalises over the
  whole candle buffer.)
- **Superalgos: both systems out.** Their rules are in the workspaces `Weak-Hands-Buster v2.json` and
  `BB-Top-Bounce.json`, which are not in the repo (no such file in its tree); the pages give no condition for WHB and
  one of BBTB's eight strategies, whose phase switches "may vary in each strategy". Both pages also state that their
  fixed volatility filters stop them trading since 2021 (our data starts in 2020).
- **gocryptotrader rsi:** the example buys up to 2 BTC (40 000 USDT) on every 3 h candle at RSI <= 30 and sells up to
  2 BTC on every candle at >= 70; read as one position, as pre-registered (in on the first, out on the first).
- **Binance volatility bot:** a rise is the close against the lowest low of this M1 bar and the one before (every
  low of a bar comes before its close); stop 5 %, and its moving take profit read as a 0.4 % trail from the best
  close once in profit. It finds no entry on FTMO BTCUSD: it stays, as coded (0 trades).
- **abu:** each buy factor (xd, side) skips xd days after its buy, its orders stay open together (net units, up to 3,
  PLAN_ALL's pyramiding cap); ATR = Wilder ATR(14) and ATR(21) of the day; lecture 11's sells per order on the
  close (stop 1.0 x (ATR21 + ATR14), target 3.0 x the same, one-day drop > 1.5 ATR21, give-back > 1.5 ATR21 once
  the best close is ATR21 in profit); lecture 1: out when the close is the lowest of 120 days. Its own fill (the
  next day's mean price) read as the next open.
- **Qbot:** QB_ADX holds from the next open for 3 days after the first bar of each run of signals (the file drops
  the following bars of a run); QB_SMA5 (`klines_bt.py`) buys one lot on every bar above SMA(5) and sells one per bar
  below: units up to 3; QB_RSI6_MIN: `CCI.py` reads RSI(6) of the last and previous bar, its average cost from our
  fills, and skips its 20-bar stop on any bar of the RSI > 80 branch, as coded. backtrader RSI = Wilder, Bollinger =
  population sd.
- **huseinzol05:** `GOOG-year.csv` has 252 rows: turtle N = ceil(25.2) = 26 (one unit per signal day, up to 3),
  moving average 6 / 12 (int(6.3), int(12.6)), signal rolling delay 4, starting held (initial_state 1).
- **charliedream1 vibe skills:** the contract (`strategy-generate/SKILL.md`) makes the series the target position
  (1 long, -1 short, 0 flat), so event signals hold one day, as coded. In: candlestick, ichimoku, seasonal,
  technical-basic, volatility. **Out:** chanlun (built on czsc's bi / zhongshu and five czsc signal functions:
  the library excluded in `PLAN_ALL.md`); elliott-wave and harmonic (swings from centred rolling windows, signals
  written on the swing bar: future bars, as abcd); smc (smartmoneyconcepts: swings from a centred window, BOS / CHoCH
  written on an earlier swing's bar, FVG on the middle candle: future bars); minute-analysis (VWAP / volume profile
  tools, no SignalEngine).
- **hikyuu:** quick_crtsg's turtle uses the highest / lowest **close** of the previous 20 days (not the high / low
  read above). `default.sys.趋势双均线` is in hikyuu_hub (`sys/趋势双均线/part.py`, read there): MA(10) > MA(120) long,
  else flat. **Demo1 and Demo2 out:** Demo1's money manager sells half the position on every day under MA(20),
  Demo2 builds 50 % then buys and sells equal tranches on each cross: they scale in and out.
- **wtpy DualThrust:** one position, long first when both bounds are touched by the same bar, no reversal in one
  bar (as coded).
- **zvt:** a target is bought when selected and not held and sold when not selected (`filter_result` False); the
  default profit control sells at +300 % or -30 % of the close; the weekly factor is the last completed week (server
  weeks). EMA with min_periods (NaN warm-up = not selected). **ZV_KEEP_RUN out:** its pool step ranks stocks by
  volume and fund holdings.
- **Count:** 12 gekko + 35 zenbot (wavetrend out) + 9 crypto-trading-bot + gocryptotrader + volatility bot on BTCUSD
  (58 rules); 2 abu + 7 Qbot + 3 huseinzol05 + 5 + 5 charliedream1 + 2 hikyuu + wtpy + 4 zvt on the 18 symbols
  (29 rules).

## Verdict (as `PLAN_ALL.md`)

Per rule × symbol: at least 100 trades (30 for rules deciding once a day); mean R > 0 after costs, overall, in A
(2020-01-02 to 2023-06-30) and in B (2023-07-01 to the data's end); one-sided t-test below Holm's threshold over all
pairs of this study, the ones without trades included; still > 0 with spread and slippage doubled. Without Holm =
"positive, not proven". Look-ahead check before any result (data cut at 2024-01-15, a planted leak must fail).
Every pair goes into `RESEARCH_TRIALS`. BTC-only rules count 1 pair each.

## Results (run once, 2026-12-09; `results/repos3_results.json`, `results/repos3_verdicts.csv`)

Code and plan committed before the run (e4c2b7f). Before any result was read, three intraday rules found with a
30-trade minimum (Z_ICHIMOKU 4 h, GCT_RSI 3 h, V_MOON M1) were set back to the plan's 100; the verdicts were
computed with them.

- **580 pairs** (58 BTCUSD + 29 rules x 18 symbols), 6 739 158 trades. Holm threshold 0.05 / 580 = 0.0000862.
- **Pre-registered test: 1 "profitable", 66 "positive, not proven", 513 "no".** 4 pairs never trade (zenbot
  ehlers_mama, ehlers_trend, vpt; the volatility bot), 197 pairs have fewer trades than their minimum.
- **The one pass, HZ_TURTLE GBPJPY** (huseinzol05 turtle agent: buy one unit on a close under the previous 26
  closes, up to 3, sell one on a close over them): 60 trades, +0.591 R, t 5.12, p 0.000002; A +0.650, B +0.542,
  costs doubled +0.534; swaps +0.02 R a trade. Checked after the result (`repos3_rules.py --hz-check`):
  - its 60 trades are **23 episodes** (units opened on following days and closed on following days: one outcome
    counted up to 3 times). Per episode: t 3.55, **p 0.0009, above Holm's 0.0000862: not proven** once the
    dependence is counted;
  - random entry days with the same exit earn +0.166 R on GBPJPY (95 % of 300 draws under 0.294; none reach 0.591):
    buying 26-day-low closes adds to the drift there;
  - the same rule loses on 9 of the 18 symbols (EURUSD -0.225 R t -2.05, UKOIL -0.264, XAUUSD -0.188); GBPJPY went
    131.5 -> 211.6 over the data. 2022 (the yen's fall) gives 14.5 of its 35.5 R; 2024 lost 2.3 R.
  - **Reading: buying dips in a market that rose 60 %; not proven** (the per-trade t of PLAN_ALL counts each unit of
    a pyramiding rule as independent; it should count episodes).
- The 66 "positive, not proven" pairs are long-only rules on markets that rose: BTCUSD 15, XAGUSD 10, XAUUSD 9,
  USDJPY 8, GBPJPY 6, US100 6, EURJPY 4, US30 3 (drift, as in `PLAN_ALL.md`). Next best p: CQ_RSI_MR GBPJPY
  (24 trades, under its minimum), QB_SMA5 XAUUSD p 0.0053.
- By repo (mean R a trade, net / gross): wtpy dual thrust M5 -0.010 / -0.008 (2.0 M trades), Qbot -0.010 / -0.007
  (4.4 M, almost all its RSI(6) M1 rule), zenbot -0.004 / -0.002, gekko -0.004 / -0.001, crypto-trading-bot -0.003 /
  +0.001, charliedream1 -0.024 / -0.004, huseinzol05 -0.002 / +0.033, gocryptotrader -0.112 / -0.027, zvt +0.033 /
  +0.070, abu +0.019 / +0.122, hikyuu +0.158 / +0.288 (685 trades, long-only daily trend rules, no pair with enough
  trades and Holm).

**Verdict: 0 of 580 pairs proven.** HZ_TURTLE GBPJPY passes the per-trade test but not the same test on its 23
independent episodes. Do not redo, do not tune. The 580 pairs go into `RESEARCH_TRIALS` (32 520 -> 33 100).

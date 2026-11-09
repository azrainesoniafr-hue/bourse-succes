# Regimes, exits and an order-flow strategy, started 2026-11-09

Brief (owner, 2026-11-09): test many strategies over different periods, since some may only work in a bear
market (the owner's examples: SMC ICT, VWAP); test whether SL, TP and the rest of the exits can be optimised;
build an order-flow strategy and push it as far as it goes. Research only: no bot strategy file touched
(forward-test freeze from 2026-11-07), nothing wired to the bot, no order.

Written before any result of this study. Anything added after seeing data is marked "added after results"
and its out-of-sample evidence is discounted.

## A. Market regimes

- **Regime of a day** (per symbol, server day, known at that day's open): D1 closes up to the day before.
  Bull: close > SMA200 and SMA50 > SMA200. Bear: close < SMA200 and SMA50 < SMA200. Otherwise: transition.
  Volatility: 20-day realised volatility of daily log returns above its median of the previous 252 days =
  high, else low. A trade gets the regime of its signal day. D1 bars come from the same HistData M1 as the
  trades (2012+ for the 7 research symbols, 2020+ for EURJPY and XAGUSD, whose first 200 days get no label).
- **Strategies:** the 27 strategies of the bot's validation list plus LONDON_BREAKOUT_XAU, on 8 symbols,
  trades exactly as `StrategyValidator._simulate` makes them (`extract_bot.py`), 2020-01 to 2026-10.
  The 15 strategies of `research/prop_strategies` at their published default settings, 2012-2026.
- **Split:** bot strategies in-sample 2020-01-02 to 2023-02-20, out-of-sample 2023-07-29 to 2026-10-30
  (the gap is the validator's excluded period, HistData misses half the minutes there). Research
  strategies in-sample 2012-01-02 to 2020-11-24, out-of-sample to 2026-10-31.
- **Rule tested:** a pair keeps the trend regimes whose in-sample expectancy is above 0 with at least 30
  in-sample trades in that regime; none kept = the pair is not traded, all three = no filter.
  Pairs with at least 100 in-sample trades. Out of sample, compare expectancy and total R with and without
  the filter. "Regimes help" only if, over the pairs the filter changes, the median out-of-sample gain per
  trade is above 0, the filtered total R beats the unfiltered one, and a sign test gives p < 0.05.
- **Is the in-sample regime gap more than noise:** the spread of per-regime expectancies against 1000
  shuffles of regime labels by calendar month blocks.
- The owner's examples (SMC ICT family in a bear market, VWAP_REVERSAL) are read from the same tables; a
  gap seen in sample is not a result unless it survives out of sample.
- Year-by-year table of every pair, for the "different periods" part.

## B. Exits (stop, target, break-even, trailing, time)

- Entries fixed as the strategy produced them, one position at a time (an entry during an open trade is
  dropped, so exits that hold longer take fewer trades). Exits re-simulated on M15 bars with the research
  engine's costs (hourly FTMO spread, slippage, commission, swap), stop first when stop and target share a bar.
- Grid, 270 settings per pair: stop distance x {0.5, 0.75, 1, 1.5, 2} of the strategy's own; target
  {1 R, 1.5 R, 2 R, 3 R, the strategy's own target price, none}; management {none, stop to entry once 1 R is
  reached, trailing stop 1 R behind the best price once 1 R is reached}; time exit {none, 16 bars, 96 bars}.
- Baseline = stop x1, own target, no management, no time exit (re-simulated, so the bot's own numbers and
  these differ by the cost model).
- Chosen in sample (same splits as A) by score = net R / max(drawdown R, 3) with at least 30 trades,
  smoothed over grid neighbours (one step on one axis). Reported: out-of-sample expectancy of the chosen
  exits against the baseline, pair by pair. "Exit optimisation helps" under the same three conditions as A.

## C. Order-flow strategy

- **What exists:** spot FX and CFDs have no tape. HistData tick quotes (bid/ask, no size) 2020-01 to
  2026-02 give per minute (`ticks.py`): quote count (tick volume), mid upticks/downticks (tick rule), and the
  order-flow imbalance of Cont, Kukanov and Stoikov (2014) with every size set to 1. Not available: real
  traded volume, aggressor side, footprint, depth. Every result says "order-flow proxy".
- **Checks before use:** tick bid rebuilt to M1 against the HistData M1 files (clock, coverage); HistData
  ticks against the broker's MT5 ticks for EURUSD 2025-01 to 2026-02 (do the M15 flow numbers agree), since
  a live bot would compute them from broker ticks.
- **Bars:** M15, the research engine (`prop_strategies/engine.py`), 7 symbols (EURUSD, GBPUSD, USDJPY,
  GBPJPY, XAUUSD, US100, US500). Flow per bar: ofi ratio = sum ofi / quotes; tick ratio = (up - dn)/(up + dn).
  rvol = quotes of the bar / median quotes at the same time of day over the previous 20 days.
  eff = |close - open| / path. Session CVD and tick-volume VWAP reset at 00:00 server.
- **Split:** in-sample 2020-01-02 to 2023-02-20, validation 2023-07-29 to 2024-09-30, final test
  2024-10-01 to 2026-02-27, touched once at the end. Walk-forward inside in-sample + validation: 12 months
  to choose, 3 to test, rolling by 3; only out-of-sample quarters are reported. Selection as in B.
- **Families, fixed now** (flow measure {ofi, tick} is an axis of each):
  - OF1 delta divergence at an N-bar extreme: new N-bar high with net selling flow (ratio <= -theta) -> short
    at the next open, stop above the bar high + 0.1 ATR; mirror for lows. N {8, 24, 96}, theta {0, 0.05,
    0.10}, close back inside the old range {required, not}, target {1, 2} R, time exit 16 bars. 72 settings.
  - OF2 absorption: rvol >= q and eff <= e at an N-bar extreme, flow pushing into the extreme but the close
    in the opposite half of the bar -> fade it, stop beyond the bar + 0.1 ATR. q {1.5, 2.5}, e {0.2, 0.4},
    N {8, 24, 96}, target {1, 2} R. 48 settings.
  - OF3 initiative breakout: rvol >= q, flow ratio >= theta in the breakout direction, close beyond the
    N-bar range in the outer quarter of the bar -> follow, stop at the bar's other end. q {1.5, 2.5}, theta
    {0.05, 0.15}, N {8, 24, 96}, target {1.5, 3} R. 48 settings.
  - OF4 CVD + VWAP pullback: session CVD > 0 and the last m closes above VWAP, the bar's low touches VWAP,
    closes above it with positive flow -> long, stop low - k ATR; mirror. Entries 09:00-20:00 server.
    m {2, 4}, k {0.5, 1}, target {1, 2} R, CVD condition {on, off}. 32 settings.
  - OF5 CVD divergence over W bars: a higher high than the previous W bars with a lower rolling flow sum
    than at that high -> short; mirror. W {8, 16, 32}, target {1, 2} R, stop {1, 2} ATR. 24 settings.
  - OF6 learned combination: gradient boosting on the bar's flow features (lags 1-4), rvol, eff, CVD and
    VWAP distance in ATR, past returns, hour; label = +1.5 ATR reached before -1 ATR within 16 bars, one
    model per side, retrained each quarter on all earlier data with a 1-day embargo; trade when the
    probability >= {0.55, 0.60, 0.65}; exits = the label's barriers. 3 settings.
  - 227 settings per symbol, 1 589 in all, all counted in the Deflated Sharpe.
- **Accepted only if:** walk-forward expectancy > 0 after costs, Deflated Sharpe >= 0.95 over all trials of
  this study, positive on the final test, at least one FTMO challenge in two passed at 0.5-1 % risk.
  Robustness read as in the 2026-11-08 study: spread +50 % and slippage x2, entry one bar late, grid
  neighbours, a correlated symbol, broker ticks for EURUSD.
- Information coefficient of each flow feature with the next bars (in sample) is reported as description
  only; it does not change the families above.

## Status

- [x] Bot trades extracted (`extract_bot.py`, `run_bot.sh`): stopped at 17 strategies with trades, see corrections
- [x] Tick features (`ticks.py`) and data checks
- [x] A regimes
- [x] B exits
- [x] C order flow: families, walk-forward, test, robustness, FTMO (test read once on 2026-11-09, 0 of 42 pairs accepted)
- [x] Report, vault, commit (`results/REPORT.md`, `results/SMC_ICT.md`)

## Corrections during the work (dated, before the final runs)

- 2026-11-09, data: EURJPY and XAGUSD M1 exist from 2012 (the 2026-11-07 download), so their regimes and
  bars start in 2012 like the others, not 2020.
- 2026-11-09, A, measurement bug found on a trial run with the first 24 bot pairs: the per-pair "gain per
  trade" was coded as the change of total R divided by the unfiltered trade count. When a strategy loses,
  dropping any trades at random raises that number, so it measured "trade less", not regime skill. Fixed to
  what the rule says: out-of-sample expectancy of the kept trades minus that of all trades, over pairs with
  at least one kept regime. Pairs with no kept regime are reported apart (their out-of-sample total R).
- 2026-11-09, C, broker check: the "MT5" tick CSV in backtest-data is HistData converted (same stamps and
  prices), so the direction of the flow cannot be compared with the broker's. Done instead: HistData quote
  count per M15 bar against the FTMO terminal's tick_volume (MT5 M15 bars 2025-10 to 2026-02).
- 2026-11-09, A, added (not pre-registered, reported as a second opinion only): the same filter rule run
  300 times with the regime labels shuffled by calendar month; p = share of shuffles whose median gain per
  trade reaches the observed one. The sign test treats pairs as independent, which they are not (one strategy
  on 8 symbols, the same years); the shuffle keeps that dependence.
- 2026-11-09, B, added (description only, the pre-registered verdict stays the main result): the same
  comparison without the pairs whose chosen setting has no target and no time exit. Such a setting holds
  until the stop, often for months, so out of sample it mostly earns the market's drift (a trial run showed
  +11 R per trade on 46 trades for one pair).
- 2026-11-09, extraction bug: `backend/FTMO_SMC_ICT_BEST.py` is an empty file in git and docker-compose mounts the
  root copy over it. `run_bot.sh` did not, so SMC_ICT_BEST and SMC_ICT_LIQUIDITY gave 0 trades with an import warning.
  Fixed (`run_bot.sh` mounts it read-only as compose does), SMC_ICT_BEST re-extracted; its trade counts now equal the
  bot's nightly validation of 2026-11-09 symbol by symbol. MACRO_NEWS_SNIPER gives 0 trades in this simulator.
- 2026-11-09, scope: the owner asked to focus on SMC ICT ("juste SMC ICT, c'était la meilleure"). Extraction stopped
  with 17 bot strategies with trades; missing: TRADING_SASHA on 5 symbols, TREND_BREAKOUT_D1, JUAN_SWING_FIB,
  PAUL_COT_FUNDAMENTAL, LONDON_BREAKOUT_XAU and the 5 slow ones. A and B are reported on what was extracted.
- 2026-11-09, added after results (descriptive): `smc_focus.py` reads SMC_ICT_BEST alone: its December 2025 tuning runs
  in `backtest-data/`, half-years, regime by side, symbols, the exit grid on its entries only (`exits_run.py SMC_ICT_BEST`),
  and a bootstrap by month of bear minus other regimes.

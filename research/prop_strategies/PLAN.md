# Prop-firm strategy research (FTMO 2-Step), started 2026-11-08

Brief: the owner's pasted spec of 2026-11-08 (6 phases: web census of 40+ strategies, clean backtests,
per-symbol optimisation with walk-forward, FTMO challenge simulation, deliverables). Research only:
nothing here is wired to the bot, no strategy file of the bot is touched (forward-test freeze).

## Fixed decisions (taken before any result)

- **Data:** HistData M1 2012-01 to 2026-10, resampled to M15 on the server clock (New York + 7 h), same
  conversion as `backend/strategy_validation/data_loader._histdata_to_server`. 2012-2019 come from the
  b803d053 session scratchpad `hd_old/`, 2020+ from `backtest-data/`. Built by `data_prep.py` into `data/`.
- **Symbols:** EURUSD, GBPUSD, USDJPY, GBPJPY, XAUUSD, US100 (NSXUSD), US500 (SPXUSD).
  US30 excluded: only 15 months of history exist locally (MT5 export from 2025-08), below the 5-year floor.
- **Costs:** the bot's spread + slippage per symbol (`backend/backtesting/engine.py`), raised hour by hour to
  the mean FTMO spread measured at that server hour on MT5 bars (2025-10 to 2026-11) when it is larger,
  6 $ commission per lot round trip on FX and gold, swap via `swap_amount` for positions held past
  server midnight. Robustness: spread +50 %, slippage x2.
- **Execution:** signal on a closed M15 bar, entry at the next bar's open. Stop and target checked on M15
  high/low; when both are inside the same bar the stop is taken (cautious). SL on every trade.
- **News (Standard account rule):** no entry in a bar that starts within 2 min of 08:30 or 10:00 New York
  on weekdays, nor of 14:00 New York on FOMC days. Over-cautious approximation, no historical calendar.
- **Split:** 60 % in-sample 2012-01-02 to 2020-11-24, 20 % validation to 2023-11-12, 20 % final test to
  2026-10-31 (60/20/20 of the time span, rounded to the day), the test touched once at the end. Walk-forward inside IS + validation: 12 months to choose,
  3 months to test, rolling by 3 months; only out-of-sample quarters are reported.
- **Selection inside a window:** score = Calmar-like (net R / max drawdown in R), at least 30 trades,
  smoothed over the parameter's grid neighbours; the most stable zone wins, never the single peak.
- **Multiplicity:** Deflated Sharpe with N = all combinations tried in the whole study.
- **FTMO simulation:** 0.5, 0.75 and 1 % risk per trade, daily 5 % on equity (losses of the day first),
  10 % static, kill switch 4 % daily / 8 % global, +10 % then +5 %, 4 trading days, random start dates.
- **Rejection:** fewer than 200 trades, negative expectancy after costs, or any FTMO rule broken.

## Status

- [x] Phase 1 census: 58 strategies, 15 preselected (`census.py`, `results/strategy_census.csv`)
- [x] Phase 2 data (`data_prep.py`), engine (`engine.py`, self-checks), 15 rules (`rules.py`, look-ahead check), 2 604 runs (`run_backtests.py`)
- [x] Phase 3 baseline: 18 of 105 pairs kept (`phase3.py`)
- [x] Phase 4 walk-forward, stability, DSR, robustness (`phase4.py`, `robust.py`): none passes the Deflated Sharpe
- [x] Phase 5 Monte Carlo, FTMO challenge, portfolio (`phase5.py`)
- [x] Phase 6 configs, charts, report (`phase6.py`, `report.py`, `results/REPORT.md`, vault notes of 2026-11-08)

## Residual edge test (added 2026-11-09, written before running it)

Question: does a pair's out-of-sample return survive a regression on plain market moves, or is it the
market's drift/trend in disguise? Method of tradermonty's `residual-edge-analyzer` (MIT), rewritten here.

- **Pairs:** the 18 walk-forward pairs of `phase4_oos.pkl`, record = walk-forward quarters + final test
  (`phase5.oos_record`), span 2013-01-02 to 2026-10-31 as phase 5. Strategy series = daily R (`daily_r`).
- **Baselines (daily, FTMO day, last M15 close of the day, simple returns in %, flat days = 0):**
  M1 primary = the pair's own symbol return; M2 = M1 + time-series momentum factor
  (sign of the symbol's past 20-day return, known at the open, times today's return);
  M3 = M1 + US500 return (risk-on factor; for US500 itself, US100).
- **Model:** OLS with intercept, Newey-West HAC errors, lags = floor(4 (T/100)^(2/9)).
  Alpha = intercept in R per day; one-sided p-value for alpha > 0.
- **Stability:** alpha re-estimated on non-overlapping calendar 2-year blocks; share of blocks with alpha > 0.
- **Verdict:** `INSUFFICIENT_EVIDENCE` under 200 trades. `RESIDUAL_EDGE` if alpha > 0 in M1, M2 and M3,
  Holm-adjusted M1 p (over the 18 pairs) < 0.05, raw p < 0.05 in M2 and M3, and >= 70 % of blocks positive.
  `BASELINE_EXPLAINED` if M1 R² >= 0.10 and M1 raw p >= 0.05. Otherwise `RESIDUAL_FRAGILE`.
- Read once, no setting changed after seeing it. Script `residual.py`, results `results/residual_edge.*`.
- **Result (run once, 2026-11-09):** 1 of 18 pairs `RESIDUAL_EDGE`: ibs US100 (alpha +0.011 R/day, p 0.002 in
  M1/M2/M3, Holm 0.039, 6 of 7 blocks positive, beta ~0). nr7 USDJPY p 0.016 but Holm 0.27. The other 16 are
  `RESIDUAL_FRAGILE`, none `BASELINE_EXPLAINED` (R² <= 0.008 everywhere: daily R barely moves with the market).
  Holm covers the 18 survivors only, not the 2 604 settings behind them: the Deflated Sharpe verdict
  (rejected) stands. Table `results/residual_edge.md`.

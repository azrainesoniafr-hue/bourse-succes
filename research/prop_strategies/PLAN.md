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

## Extension of 2026-11-09 evening (written before running it)

The owner pasted the same 6-phase spec again. Phases 1 to 6 above stand and are not redone (a second
optimisation pass on the same data would only add trials). What the spec asks and the study lacked:
the three leads found after it (vault `Recherche-reseaux-propfirms-2026-11-09.md`), and US30. Script `leads.py`.

**No grid, no tuning:** one published setting per lead, US100 only (HistData NSXUSD), same engine, same
spread (1.7 points) and slippage (1.0 point), no commission on indices, as phases 2 to 5. Sources re-read
2026-11-09. "Daily bar" below = the New York cash session 09:30 to 16:00; ATR14 (Wilder) and the 200-day
simple average are built on those bars up to the last close before the entry.

- **L1 noise area breakout** (Zarattini, Aziz, Barbon 2024, as ripbacktest ran it on NQ). M15 bars.
  Checkpoints every 30 min from 10:00 to 15:30 New York. sigma(m) = mean over the 14 previous sessions of
  |price at m / 09:30 open - 1|. Upper band = max(open, previous 16:00 close) x (1 + sigma), lower band =
  min(...) x (1 - sigma). Wanted position at a checkpoint: long above the upper band, short below the
  lower band, flat between; changes filled at the open of the checkpoint bar, all closed at 16:00.
  Deviations, forced by the data: no VWAP in the exit (the CFD file has no volume), early closes ignored,
  and a hard stop at 0.5 ATR14 from the fill (the published rule has none; FTMO needs one and it defines 1 R).
  The study's news block refuses the 10:00 entries. Verdict window: 2024-06-01 to 2026-10-31 (after the paper).
- **L2 "formed" opening range, long only** (EdgeLab). M1 bars of the cash session. If the 09:30-09:35 bar
  closes above its open and the previous daily close is above its 200-day average: buy at the 09:35 open,
  stop 0.05 x ATR14 below the fill, out at 15:55, one trade a day. Verdict window: 2018-01-01 to 2026-10-31
  (EdgeLab's out-of-sample years; they report it fading since 2023).
- **L3 overnight long** (trading.geo.bg "night-day", the night leg only). M15 bars. Sunday, Tuesday,
  Wednesday and Thursday evenings: if the last 16:00 close is above its 200-day average, buy at 18:00 New
  York (first bar of the evening session, skipped if it starts after 18:30), stop 0.5 x ATR14 below the
  fill, out at 09:30. No swap is due (opened after the 17:00 rollover, closed before the next).
  Verdict window: 2013-01-01 to 2026-10-31.

**Decision rule, per lead, on its verdict window:** (a) at least 200 trades; (b) expectancy after costs > 0
with one-sided t-test p < 0.0167 (0.05 / 3 leads); (c) expectancy > 0 in each half of the window (L3: in
each of the study's three periods), and for L2 also on 2023-11-12 to 2026-10-31; (d) expectancy still > 0
with spread x1.5 and slippage x2. All four = **lead for a paper forward test**, nothing more. Any miss =
rejected. "Validated" would also need the Deflated Sharpe >= 0.95 with N = 2 607 (2 604 + these 3).
Phase 5 (challenges, Monte Carlo) only for leads that pass (a) to (d).

**Reported, never used for the verdict:** per-year table, L1 long vs short and without the news block
(the news rule does not apply during the evaluation), entry one bar late, and costs proportional to price
(2.7 points at the mean US100 price of 2025-10 to 2026-10, scaled by price). The study's constant-point
cost stays primary: it was fixed before any result. On a stop that scales with price it weighs far more
in the early years (L2: stop of about 2 points in 2012 against 2.7 points of cost).

**US30 and data source (IBS replication):** daily FTMO bars read from the terminal on 2026-11-09 (read-only):
US100.cash from 2017-12-29, US30.cash from 2019-02-08, stored in `data/mt5/`. The frozen IBS setting of
US100 (IBS < 0.2 on a finished server day: buy at the next open, stop 2 ATR14 under the signal close, out
at the open after a day with IBS > 0.8 or on the 5th trading day) is replayed on those daily bars: stop
checked on each day's low, a gap under the stop fills at the open, spread 1.7 / 2.5 points, slippage
1 point, swap by `swap_amount`. This tests the data source (US100.cash, same years as the study) and the
one symbol of the spec the study could not cover (US30.cash). It is not a new approval route: the
Deflated Sharpe verdict stands. "Replicates" = expectancy > 0 with p < 0.05 on US100.cash; US30.cash is
read as a correlated-symbol check, sign and p reported.

**Calendar amendment, 2026-11-09, before any result was read:** the structure check of `leads.py` caught one
L1 trade of 2021-11-26 (exchange half day, no 16:00 bar) held to the Monday reopening. Fixed for all leads
with the exchange calendar, which is known in advance: on a session that ends early the time exit is the
open of that day's last cash-session bar (L1, L2), and L3 takes no entry when the next day has no session.

**Result (run once, 2026-11-09, identical on a second run):** L1, L2 and L3 rejected by the rule above
(L1 misses b; L2 and L3 miss b, c and d). IBS replicates on FTMO daily bars: US100.cash +0.124 R (p 0.001,
318 trades) against +0.130 R on HistData over the same dates; US30.cash +0.031 R (p 0.19). After the verdict
(`leads.py --explore`): at costs proportional to price L3 would be +0.056 R (p 0.0001), residual alpha
+0.025 R/day (p 0.003); at the study costs it is +0.109 R on 2023-11 to 2026-10 only. Not validated, the
owner's call whether it goes to a paper forward test. Tables: `results/REPORT.md`, last section.

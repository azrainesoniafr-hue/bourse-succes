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

## Extension of 2026-11-10: published scalping rules on M1 (written before running it)

Owner's request of 2026-11-10, after the 10-100 % a month research: FTMO's showcased months come from
scalping gold and US indices, so test published scalping rules on M1 with FTMO costs. Code: `scalp.py`.

**What was found (web, 2026-11-10).** Almost nothing published is codable. Vendor pages and EA listings give
no rules. Kept: two papers with exact rules on the Nasdaq (Zarattini and Aziz), the most repeated retail M1
rule (EMA 50/100 + stochastic, on three broker and forum pages, none with a backtest; Admirals writes that
none was done), and one gold table (DailyForex) that gives entries only.
Found and **not testable, decided before any run:**
- TradingView "XAUUSD 1-Minute Scalping Strategy" (open source, RSI 14 under 30 / over 70 with a 200 EMA
  filter, stop 0.05 $, target 0.10 $): the stop is 8 times smaller than FTMO's gold spread (0.41 $), so a
  long is stopped at its own fill; M1 bars cannot order prices inside 0.05 $ either.
- FTMO's featured gold scalper (Choon Chiat, FTMO blog 2024-02-07): no stop, no indicator settings,
  discretionary entries on support and resistance. FTMO's 8 latest case studies: account statistics only.

**Data and costs.** HistData M1, 2012-01 to 2026-10, server clock. S1 and S2 on the cash-session file
already used by L2 (`data/US100_M1.npz`); S3 and S4 on full-day M1 (`data/<SYMBOL>_M1F.npz`, built by
`scalp.py --build`). Costs are the study's, unchanged: spread 0.45 $ on gold, 1.7 points on US100, 0.3 pip
on EURUSD; slippage 0.10 $ / 1 point / 0.3 pip per round trip; commission 6 $ per lot on gold and EURUSD.
Checked on 2026-11-10 against real ticks read from the FTMO terminal (read-only, 2026-10-20 to 11-10): gold
4.0 M ticks, mean spread 0.41 $ (0.38 to 0.47 by hour); US100.cash 7.7 M ticks, mean 1.72 points (1.45 in
the cash session, 1.8 to 2.1 outside); EURUSD 0.1 pip (the study's 0.3 pip is on the heavy side for it).
Engine as before: decisions on closed bars, fills at the next bar's open, stop first when stop and target
are inside one bar. News block on M1: no entry in a bar that opens within 2 min of 08:30 or 10:00 New York,
or of 14:00 on FOMC days. One position at a time, no daily cap.

**The four rules, one setting each, no grid (6 rule-symbol tests):**
- **S1 VWAP trend, US100** (Zarattini and Aziz, SSRN 4631351, 2023-11-13; QQQ, 1-minute bars, sample
  2018-01-02 to 2023-09-28, about 22 000 trades, no slippage, 0.0005 $ per share). VWAP = running mean of
  (high + low + close) / 3 of the M1 bars since 09:30 New York. Equal weights: the CFD has no volume (the
  paper weights by volume). From the close of the 09:30 bar: long if the close is above VWAP, short if
  below, unchanged if equal; taken or reversed at the next bar's open; last entry at 15:58, flat at the
  open of the last cash-session bar. The paper has no stop; a stop is mandatory here: 1 x ATR14 of the
  daily cash-session bars from the fill, which is also the risk unit (1 R = one daily ATR). After a stop
  the rule re-enters at the next bar if the signal stands. Verdict window: 2023-10-01 to 2026-10-31
  (after the paper's sample).
- **S2 opening range, 5 minutes, US100** (Zarattini and Aziz, SSRN 4416622, April 2023; QQQ, sample
  2016-01 to 2023-02-17, no slippage). First candle = the five M1 bars 09:30 to 09:34 (all five required).
  Close above its open: buy at the 09:35 open; below: sell; equal: no trade. Stop at the candle's low
  (long) or high (short), target 10 x the risk from the fill, else flat at the open of the last
  cash-session bar. One trade a day. Verdict window: 2023-03-01 to 2026-10-31. (An independent replication
  on index CFDs, Krueger 2026-09, reports gross +0.13 R and net +0.002 R on the Nasdaq.)
- **S3 EMA 50/100 + stochastic (5,3,3), M1: EURUSD as published, XAUUSD and US100 scaled** (Admirals
  2025-08-06, AskTraders 2024-05-24, BabyPips forum 2022-02-23). EMA50 and EMA100 of M1 closes; %K = 3-bar
  mean of 100 x (close - lowest low of 5) / (highest high of 5 - lowest low of 5). Long signal on a closed
  bar: EMA50 > EMA100, at least one of the last 5 lows at or under its EMA50 ("price returns to the
  EMAs"), %K crosses up through 20. Short: mirror with the highs and 80. Entry at the next bar's open.
  Stop: a buffer beyond the lowest low (highest high) of the last 5 bars; target: a fixed distance from
  the fill. EURUSD: buffer 3 pips, target 10 pips (the pages say 2-3 and 8-12). Gold and US100, where a pip
  has no agreed meaning: the same share of the price as on EURUSD at 1.11, buffer 0.027 %, target 0.09 %
  of the signal bar's close. Entries from 10:00 to 21:59 server (London open to 15:00 New York), flat at
  23:00 server. Verdict window: 2013-01-01 to 2026-10-31 (no author sample exists).
- **S4 EMA 9/21 cross + RSI 50, gold, M5** (DailyForex gold scalping table, 2024-08-28: "9 EMA + 21 EMA,
  buy on bullish cross", "RSI 14, buy above 50, sell below 50"; the page gives no exit, so stop and target
  are completed here and that is a choice of mine). M5 bars built from M1. EMA9 crosses above EMA21 on a
  closed M5 bar with RSI14 > 50: buy at the next open; mirror for a sale. Stop at the lowest low (highest
  high) of the last 10 M5 bars, target 2 x the risk (the 1:2 of FTMO's scalping guide example and of the
  TradingView script), closed on the opposite cross, flat at 23:00 server. Entries 10:00 to 21:59 server.
  Verdict window: 2013-01-01 to 2026-10-31.

**Decision rule, per test, on its verdict window:** (a) at least 200 trades; (b) expectancy after costs > 0
with one-sided t-test p < 0.0083 (0.05 / 6 tests); (c) expectancy > 0 in each half of the window (S1, S2)
or in each of the study's three periods (S3, S4); (d) expectancy still > 0 with spread x1.5 and slippage
x2. All four = **lead for a paper forward test**, nothing more. Any miss = rejected. "Validated" would also
need the Deflated Sharpe >= 0.95 with N = 2 613 (2 607 + these 6).

**Reported, never used for the verdict:** per-year table; expectancy with no cost at all (spread,
slippage and commission at zero: is there any raw edge before costs); costs proportional to price for gold
and US100 (`leads.proportional`); and, since the owner's question is a monthly return, each test's account
on 2026-01 to 2026-10 under FTMO limits and the kill switch at 0.25, 0.5 and 1 % risk per trade
(`year2026.account`). The bot's risk settings are not touched.

**Result (run once, 2026-11-10, identical on a second run):** all six tests rejected, each missing b, c and
d. Expectancy after costs, verdict window: S1 -0.007 R (14 567 trades, 18 a day), S2 -0.009 R (894), S3
EURUSD -0.206 R, S3 XAUUSD -0.482 R, S3 US100 -0.420 R, S4 XAUUSD -0.223 R. With no cost at all: +0.001,
+0.069 (p 0.19), +0.000, +0.011, -0.007, -0.000 R; on 2026 alone all six are negative even without costs.
On 2026 under FTMO limits every test ends stopped at -8 % at 0.25, 0.5 and 1 % risk, except S1 at 0.25 %
(-7.2 % over ten months). Tables: `results/REPORT.md`, last section.

## Second extension of 2026-11-10: audit of the backtest, FTMO leaderboard, one more test

Owner, 2026-11-10: (1) one trade at a time on a pair; (2) "the backtest looks skewed, a 1:3 trade makes
3 %, so it is not normal to make no money"; (3) read FTMO's worldwide leaderboard, find the traders and
their strategies, test them.

**(1) and (2): `audit.py`, no strategy involved, already run.** No trade opens while another of the same
setting is open (2 615 settings, 4.98 M trades); the one result that mixed strategies on a symbol (the 18
frozen pairs traded together on 2026) is recomputed with the rule. A second, plain replay of the same
orders gives the same trades as the engine (50 runs, 26 996 trades). Random entries at 1:3 give 25 %
targets and about 0 R before costs, entries that read the future give +0.75 R: winners are paid +3 R. The
same 15 strategies on FTMO's own M15 bars and on HistData over 2025-11 to 2026-10 give -0.051 and -0.058 R.

**(3): what the leaderboard gives.** ftmo.com/en/leaderboard shows the five most profitable active accounts
of the day (the full list needs a client login) and links to public community profiles. 26 profiles read
(the best rewarded ones the site suggests): total rewards, number of rewards, days with FTMO, a free-text
line, and a few trades chosen by the trader (symbol, side, duration, volume, profit; no price, no time).
No profile gives rules. Declared styles: auction-market swing, trend with supply and demand, "trading the
liquidity", market structure, own unpublished EAs on gold, "never had a strategy", and one codable school:
Ichimoku on gold (displayed trades: XAUUSD, 10 h and 26 h). The liquidity and structure families are
already tested here (turtle_soup, silver_bullet, the bot's SMC_ICT); the three FTMO-interview strategies
coded in the bot (JUAN_SWING_FIB, PEPIJN_PYRAMID, PAUL_COT_FUNDAMENTAL) are read from the nightly validation.

**Test, written before any run: Ichimoku on XAUUSD, H1 and H4 (2 tests), `leaders.py`.** The trader's own
rules are not published; this is the textbook trade of the school he names, standard settings.
Bars built from M15, server clock. Tenkan = middle of the 9-bar range, Kijun = middle of the 26-bar range,
cloud at bar t = the two spans computed 26 bars earlier (Senkou A = mean of Tenkan and Kijun, Senkou B =
middle of the 52-bar range). Long signal on a closed bar: Tenkan crosses above Kijun, the close is above
the cloud, and the close is above the close of 26 bars earlier (Chikou). Short: mirror. Entry at the next
bar's open. Stop: lowest low (highest high) of the last 26 bars. No target; closed at the open after an
opposite Tenkan/Kijun cross. One position at a time, the study's news block, FTMO costs and swap.
Verdict window 2013-01-01 to 2026-10-31. Decision rule as above: (a) 200 trades (H4: 100, a 4-hour swing
rule cannot give 200 a decade without lying about it; fixed here, before the run), (b) expectancy > 0 with
p < 0.025 (0.05 / 2), (c) > 0 in each of the three periods, (d) > 0 with spread x1.5 and slippage x2.
All four = lead for a paper forward test. "Validated" needs the Deflated Sharpe >= 0.95 with N = 2 615.
Reported, never used: per year, and the 2026 account under FTMO limits at 0.5 and 1 % risk.

**Result (run once, 2026-11-10, identical on a second run):** both rejected, each missing b and c. H1:
1 256 trades, +0.035 R, p 0.153, periods +0.055 / -0.093 / +0.118 R, +0.009 R with stressed costs. H4: 315
trades, +0.110 R, p 0.071, periods +0.110 / -0.087 / +0.334 R. On 2026 alone H1 makes +0.247 R on 67
trades: +16.5 % over ten months at 1 % risk inside the FTMO limits. Not validated.

## Extension of 2026-11-11: best symbols per strategy, the bot's 3-position rule, TP/SL/entry patterns

Owner, 2026-11-11: for every strategy find its best symbols, then backtest it; the bot may hold 3 trades at
most, each on a different symbol, uncorrelated, for every strategy; then look for recurring patterns (target
too high or too low, stop too high or too low, entry too high or too low). Code: `portfolio.py`. Written
before any result of this round was computed.

**Strategies and symbols.** Research symbols: EURUSD, GBPUSD, USDJPY, EURJPY, GBPJPY, XAUUSD, XAGUSD, US100,
US500 (HistData, server clock, study costs).
- The 15 study rules at their published default (`analysis.DEFAULTS`, never fitted), 9 symbols, M15.
- Ichimoku H1 and H4 (`leaders.py`), 9 symbols. EMA 50/100 + stochastic (M1) and EMA 9/21 + RSI (M5) of
  `scalp.py`, 9 symbols.
- Rules tied to the New York cash session, on US100 and US500: noise area, overnight (M15), formed ORB, VWAP
  trend, 5-minute opening range (M1 cash session).
- The bot's own strategies, trades exactly as its validator builds them (`research/regime_orderflow/
  extract_bot.py`, 2020-01 to 2026-10, its own costs), on EURUSD, GBPUSD, USDJPY, EURJPY, GBPJPY, XAUUSD,
  XAGUSD, US100.cash: the 18 already extracted, plus TREND_BREAKOUT_D1, JUAN_SWING_FIB, PAUL_COT_FUNDAMENTAL,
  BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID, STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION, and
  LONDON_BREAKOUT_XAU on gold (gold only by its code). Those still running when the report is written are
  listed as missing. SMC_ICT, SMC_ICT_LIQUIDITY, SMC_ICT_BOOST are SMC_ICT_BEST with another threshold: only
  SMC_ICT_BEST. ICHIMOKU_XAU_H1 is the research Ichimoku H1 (same signals, 623 of 623).

**Windows.** Symbols are chosen on data before 2023-11-12 (research rules from 2012, bot strategies from 2020)
and every result is read on 2023-11-12 to 2026-10-31. That window is the study's test, already read once for
the frozen pairs: out of sample for this choice, not new data.

**Best symbols, per strategy.** A symbol qualifies when, before 2023-11-12, the strategy took at least 50
trades there with expectancy after costs > 0 and t >= 1.0. Every qualifying symbol is kept, ranked by t.

**The bot's rule, as live applies it** (`risk_manager.check_new_position`, `correlation_manager.
can_open_position_advanced`, settings `max_positions = 3`): at most 3 open positions; none on a symbol already
held; at most 2 JPY pairs and 1 GBP pair; no symbol whose correlation in the bot's table is above 0.70 in
absolute value with a held one (US100-US500 0.95, XAUUSD-XAGUSD 0.92, EURUSD-GBPUSD 0.85, EURUSD-EURJPY 0.95,
GBPUSD-GBPJPY 0.93, GBPJPY-EURJPY 0.92, GBPJPY-USDJPY 0.85, USDJPY-EURJPY 0.88). A signal that breaks the rule
is dropped, not queued. First come, first served on the entry time; ties go to the higher selection t.
Two accounts: each strategy alone on its symbols, and all strategies with at least one symbol in one account.
Risk 1 % per trade; FTMO 5 % daily and 10 % total, kill switch at 4 % and 8 %, the worst excursions of all
open trades counted together (conservative: they may not coincide).

**Verdict per strategy, and for the combined account, on 2023-11-12 to 2026-10-31:** (a) at least 100 trades
taken, (b) expectancy > 0 with p < 0.05 / N (N = strategies with at least one symbol), (c) > 0 in each half of
the window, (d) > 0 with spread x1.5 and slippage x2 (bot trades: half a spread and one slippage of the
study's cost table taken off each trade, in its own R). All four = lead for a paper forward test.
"Validated" also needs the Deflated Sharpe >= 0.95 with N = 2 615 + every strategy-symbol pair of this round.

**Patterns (target, stop, entry), measured before 2023-11-12, confirmed after.** Per strategy on its chosen
symbols (strategies without a symbol: on all their symbols, descriptive only), in R of the trade's own stop
distance, from the bars of the strategy's timeframe. Descriptive: stopped trades that later reach the original
target (or +1R without one) inside the cap; worst excursion of the winners; losers that first reached +1R
(or half the target distance); move beyond the target after a target hit; adverse move in the first 4 bars.
What-if on the same entries, same costs, cap = the original exit when it was a time or signal exit, else
5 days: stop at k x the original distance, k in {0.5, 0.75, 1, 1.25, 1.5, 2}, target unchanged; target at
t x the original distance, t in {0.5, 0.75, 1, 1.5, 2, none}, or {1R, 2R, 3R, none} without a target; entry
by a limit e x the stop distance better, e in {0.1, 0.25, 0.5}, valid 4 bars, same stop and target levels,
no fill = no trade. The replay keeps the trade list fixed (it does not re-run one position at a time).
In each family the best variant before 2023-11-12 is read once after; a pattern counts as confirmed only
if that variant also beats the original after 2023-11-12. Nothing in the bot is changed from this.

**Amendment, 2026-11-11, before any result was read:** `portfolio.py --check` showed that a 5-day cap cuts
swing trades whose original stop or target came later (donchian on gold), so the replay of the original
levels did not give the original trades back. The cap after a stop or target exit is now 5 days or the
original exit, whichever is later.

**Correction, 2026-11-11, after the first read of the pattern table (stated as such):** the what-ifs were first
scored in R of the original stop distance, per signal. That is not what the account sees: the bot sizes
every trade to 1 % of its own stop, so a stop at half the distance doubles the position and the costs, and
an unfilled limit counts as a free 0 R, which flatters any losing strategy by making it trade less. Scores
are now in units of each variant's own risk (stop variant: divided by k; limit entry: by 1 - e), and a
limit entry is confirmed only if it also beats the original per trade taken. Both scores are kept in
`results/patterns_whatif.csv` (columns r0_* = the first scoring). The variants, windows and the choice rule
are unchanged.

**Result (2026-11-11, identical on a second run):** 45 strategies, 325 strategy-symbol pairs, 1 277 376 trades;
not run: BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID, STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION
(about 10 hours, stopped before the 02:00 validation); MACRO_NEWS_SNIPER has no trade (no news history).
8 strategies have a symbol: JUAN_SWING_FIB (US100), donchian, ibs, ichimoku_1h, ichimoku_4h, nr7, rsi2,
ttm_squeeze; the other 37 none, including 20 of the 21 bot strategies. After 2023-11-12 under the bot's rule
all 8 and the combined account are rejected (closest: ibs +0.104 R, p 0.010 against 0.0056, 133 trades).
JUAN's qualification rests on 5 trades with stops of 2 to 18 points on US100 (up to +162 R); without them it
is negative before and after. Patterns: targets too close on the bot strategies (letting trades run beats the
original after 2023 for 13 of the 20 that chose it, none becomes validated); the stop what-ifs are mostly a
position-size effect (a doubled stop beats "same trades, half the position" for 5 of 44 strategies in both
windows); limit entries are confirmed per trade for 7 of 27. Tables: `results/REPORT.md`, last section.

## Second universe of 2026-11-11: the owner's 18 FTMO symbols (written before running it)

Owner, 2026-11-11: apply the rule per paper account (done, commit 58e7ec6) and test on EURUSD, GBPUSD, USDJPY,
EURJPY, GBPJPY, XAUUSD, XAGUSD, US100.cash, US500.cash, USOIL.cash, UKOIL.cash, US30.cash, BTCUSD, AUDUSD,
USDCAD, USDCHF, NZDUSD, AUDJPY. HistData covers 9 of them; the FTMO terminal serves all 18 on M15 for about
4 years (99 000 bars, its limit), read-only. So this second test runs on FTMO's own M15 bars for all 18.
- **Bars and costs:** FTMO M15, 2022-11-18 (BTCUSD from 2023-12-06) to 2026-11-06 (the day before the forward
  test). Spread per server hour = the larger of the bot's base spread and the mean spread of FTMO's bars at
  that hour; slippage and commission from the bot's table, as before.
- **Strategies:** the 15 study rules and Ichimoku H1/H4 on the 18 symbols; noise area and overnight on US100,
  US500, US30; the bot's strategies through its own validator fed with the same FTMO bars (its HistData-hole
  exclusion switched off, since these bars have no hole): every strategy of the first universe except the
  5 slow ones and MACRO_NEWS_SNIPER; LONDON_BREAKOUT_XAU on gold only. The M1 rules are out: the terminal keeps
  about 70 days of M1.
- **Windows:** symbols chosen on 2022-11-18 to 2024-11-17, results read on 2024-11-18 to 2026-11-06.
- **Same rules as the first universe**, unchanged: >= 50 trades, expectancy > 0, t >= 1 to keep a symbol;
  3 positions per account, one per symbol, 2 JPY, 1 GBP, no table correlation above 0.70; verdict (a) 100
  trades, (b) p < 0.05 / N, (c) both halves > 0, (d) costs raised; patterns scored in each variant's own risk.
  Two years to choose and two to check is short: fewer strategies will reach 50 trades, and chance passes
  of t >= 1 are expected among about 600 pairs. Live caps at 2 positions (risk_manager.MAX_SIMULTANEOUS);
  the 3 here are the owner's figure.

**Result (2026-11-11):** 38 strategies, 601 pairs, 279 174 trades. 17 pairs of 12 strategies qualify (three bot
strategies: ASIAN_RANGE on BTCUSD, JUAN_SWING_FIB on US500, LIQUIDITY_SWEEP on US30). After 2024-11-18 all are
rejected, and the combined account too. Closest: ibs on US100, +0.197 R on 72 trades, p 0.0041 against 0.0038,
both halves and raised costs positive (misses a and b); overnight on the three indices, +0.048 R on 704 trades,
p 0.048. Patterns as in the first universe: a doubled stop beats "same trades, half the position" for 6 of 36
in both windows; a farther or no target beats the original after for 10 of 18; limit entries 6 of 18 per trade.
Tables: `results/REPORT.md`, last section.

## Extension of 2026-11-14: the 5 slow bot strategies, and symbols re-chosen every year (written before running it)

Owner, 2026-11-14: keep testing, use the whole machine (16 cores).

**1. The 5 slow bot strategies**, never run so far: BB_SQUEEZE_SCALPING, CHOON_SCALP, PEPIJN_PYRAMID,
STATISTICAL_ARBITRAGE, TRIPLE_RSI_MEAN_REVERSION, through the bot's validator, on both universes (HistData
2020-2026 on the 8 bot symbols; FTMO M15 2022-2026 on the 18). They join the two analyses above with every
rule unchanged; the verdicts are recomputed with them (more tests, so a stricter Bonferroni threshold).

**2. Symbols re-chosen every year (first universe only; FTMO's 4 years are too short).** One choice on one
window can be luck. Here, every 1 January from 2016 to 2026, each strategy's symbols are chosen again with the
same rule (>= 50 trades, expectancy > 0, t >= 1) on the 4 years before, and that year's trades on those
symbols are taken under the bot's rule (3 positions per account, one per symbol, 2 JPY, 1 GBP, no table
correlation above 0.70). Out of sample: 2016-01 to 2026-10 for the research strategies (11 years), 2024-01 to
2026-10 for the bot's (their data start in 2020). The 4-year look-back is fixed here, no other is tried.
Verdict per strategy and for all strategies together: (a) at least 100 trades taken, (b) expectancy > 0 with
p < 0.05 / N (N = strategies that get a symbol at least once, plus the combined account), (c) > 0 in each half
of its out-of-sample span, (d) > 0 with costs raised. FTMO account at 1 % risk as before. Code: `portfolio.py
--rolling`.

**Result (2026-11-14, extension of the same day):** the 5 slow bot strategies (130 pairs, 94 673 trades) get no
symbol in either universe; both universes' verdicts are unchanged. Yearly re-selection: 132 strategy-symbol-
years, 20 strategies get a symbol at least once, all 21 tests rejected (p < 0.0024). Closest: ibs, 437 trades
2016-2026, +0.055 R, p 0.005, both halves positive; nr7 +0.057 R (p 0.039), ttm_squeeze +0.040 R (p 0.082).
The combined account breaks the daily limit in June 2016 under the summed-excursion rule; without JUAN's
point-sized stops it is +0.015 R per trade (t 0.86). Tables: `results/REPORT.md`, last section.

## Second extension of 2026-11-14: recurring patterns in the context of the trades, and in the clock (written before running it)

Owner, 2026-11-14: the results are abnormally poor; analyse as much as possible to find patterns that come
back often; if traders make 20 % a month, so can we.

Already measured and not redone: target / stop / entry what-ifs (2026-11-11), trend-regime filters and exits
with break-even, trailing and time (2026-11-09, `regime_orderflow`), random and future-reading entries (audit of
2026-11-10), 12 published calendar rules (2026-11-08). New here: the context of every trade at its entry, read
across all strategies at once, then the clock of the market itself. Code: `patterns.py`.

**Data.** First universe trade tables (`data/portfolio`, 1 329 570 trades, 50 strategies, 9 symbols). Three
periods by entry time: D = 2012-01 to 2019-12 (research strategies only, the bot's data start in 2020),
R = 2020-01 to 2023-11-11, H = 2023-11-12 to 2026-10-30. H served for the verdicts but was never read by
context. Second universe (`data/portfolio_ftmo`, 18 symbols on FTMO bars): only H2 = 2024-11-18 to 2026-11-06
is read, as a second reading of what D and R kept; it overlaps H in time, so it is not independent evidence.

**Context of a trade: 20 features, 58 buckets, all from bars closed before the entry bar** (the symbol's M15
bars, server days; "yesterday" = last complete server day; ATR = mean true range of the 14 days to yesterday).
1. session of the entry hour (server): asia 01-08, europe 09-15, us 16-22, late 23-00.
2. weekday (5).  3. side: long, short.
4. trend200: with / against yesterday's close vs its 200-day mean.  5. mom20: with / against the 20-day change.
6. day_move: with / against today's move so far (last closed M15 close vs today's open).
7. prev_day: with / against yesterday's candle (close vs open).
8. vol: ATR / its median over the 252 days before: low < 0.8, normal, high > 1.25.
9. prev_range: yesterday's range / ATR: narrow < 0.7, normal, wide > 1.3.
10. stop_size: stop distance / ATR: tight < 0.15, medium, wide >= 0.5.
11. cost: (spread of the hour + slippage + commission) / stop distance: low < 0.03, medium, high >= 0.10.
12. place20: entry price inside the high-low range of the 20 days to yesterday, measured in the trade's
    direction: < 1/3 (buying low, selling high), 1/3-2/3, 2/3-1, > 1 (beyond the range, a new extreme).
13. place_day: same inside today's range so far, when that range is at least 0.25 ATR: < 1/3, middle, > 2/3.
14. day_used: today's range so far / ATR: < 0.4, 0.4-0.8, >= 0.8.
15. after: the same strategy-symbol's previous trade was a win; 1 or 2 losses in a row; 3 or more.
16. agree: other strategies that entered the same symbol the same way in the 4 hours before: 0, 1, 2 or more.
17. oppose: another strategy entered the same symbol the other way in the 4 hours before: yes, no.
18. event: FOMC day, first Friday of the month (US jobs report), other (New York date).
19. month_part: calendar day 1-5, 25-31, other.  20. asset: currency pair, metal, index.

**1. Census across strategies.** Result r clipped to [-3, +10] R (gaps, and JUAN's point-sized stops). For a
bucket and a period, each strategy with at least 30 trades inside and 30 outside gives one difference
(mean inside - mean outside). A bucket is a **recurring pattern** if at least 10 strategies are measurable in D
and in R, the sign test across strategies gives p < 0.05 two-sided in D, and R shows the same direction with
p < 0.05 one-sided. 58 buckets: about 0.15 false pattern expected if buckets were independent. Strategies trade
the same markets, so a directional pattern (side, trend200, mom20) may be the market's drift of that period;
it is reported as such. H and H2 are then read once per kept pattern (same sign test, description).

**2. Filter from the kept patterns (endpoint E1, and E2 on FTMO bars).** Score of a trade = kept favourable
buckets it sits in - kept unfavourable ones. Rule fixed here, no tuning: take the trade if score > 0. On the
filtered trades: symbols per strategy chosen before the split (>= 50 trades, expectancy > 0, t >= 1), then the
bot's rule (3 positions, one per symbol, 2 JPY, 1 GBP, no table correlation > 0.70) on H (E1) and, with the
same kept patterns and symbols chosen on FTMO bars before 2024-11-18, on H2 (E2). Verdict per strategy and for
all together: (a) >= 100 trades, (b) p < 0.05 / N, (c) both halves positive, (d) positive with costs raised.
FTMO account at 1 % risk as before. If no pattern is kept, E1 and E2 do not exist.

**3. A model as the upper bound of context filters (endpoint E3).** Gradient-boosted trees
(`HistGradientBoostingRegressor`: learning rate 0.05, 300 trees, 31 leaves, 200 trades per leaf at least, L2 1,
seed 0; nothing tuned) predict the clipped r from the numeric form of the 20 features, the target distance in
R, the strategy and the symbol. Each strategy weighs the square root of its trade count (three M1 rules hold
two thirds of the trades). Walk-forward by calendar year 2016-2026: fitted on trades closed before 1 January,
it predicts that year's trades. Rule fixed here: take a trade if its prediction > 0. Read: realised r by
decile of prediction; then, on the trades taken, symbols chosen on 2016 to 2023-11-11 (out-of-sample
predictions), the bot's rule on H, same four checks.

**4. The clock of the market.** Per symbol and server hour (9 x 24), mean log return of the hour on the M15
bars. A cell is kept if |t| >= 3 in D and the same sign with |t| >= 2 in R (about 0.01 false cell expected).
Adjacent kept hours of the same sign on a symbol form one block. Each block is traded on H: market order at
its first bar in its direction, out at the open after its last hour, stop 1 ATR, no target, the engine's costs.
Same four checks, N = number of blocks. Gross drift and cost are reported in basis points; blocks whose symbol
exists on FTMO bars are read on H2 too. Weekday means of the daily return (9 x 5), same rule, description only.

**5. Where the R goes, and the ceiling.** Per strategy: net R, cost in R, trades and net R per month (first
universe, no position rule). Hindsight ceiling, not a result: the best strategy-symbol-bucket of H chosen
knowing H (at least 30 trades), in R per month, against the 20 R a month that 20 % at 1 % risk requires.

**Checks before reading.** Features recomputed on bars cut at the entry bar must be identical (no look-ahead),
on a sample of trades of each family; bucket counts and missing shares printed; the model's first year has no
trade closed after its 1 January in training.

**Trials.** Deflated Sharpe N = 3 898 before + 58 buckets + the accounts tested here.

**Details fixed before the first run but not written above.** Clock blocks keep the engine's news block: the
entry is the first allowed bar of the block's first hour (one a day). The census found 59 buckets, not 58: one
strategy has 30 trades stamped Saturday in D (never measurable in R).

**Result (2026-11-14).** 1 329 570 trades. Census: 14 buckets kept on D and R. The strongest is cost: trades
whose cost is at least 0.10 R do worse for 22 of 22 strategies in D, 30 of 34 in R, 30 of 33 in H, 28 of 30 in
H2 (median -0.15 to -0.21 R). Then long over short (36 of 42 in H), with the 200-day trend (32 of 40), high
volatility, a day already stretched, 2 or more other strategies agreeing (gone in H: 23 of 40), not buying the
low third of the 20-day range (fading), currencies over metals (reversed in H2). Not kept: session, weekday,
previous win or losses, FOMC or jobs day, part of the month, yesterday's candle, an opposing signal, place in
the day's range, stop size. Mean r by score in H goes from -0.71 R (score -6) to -0.04 R (score +5): the kept
patterns sort bad trades from less bad ones and never reach a positive mean. E1: 10 strategies, all rejected
(p < 0.0045); closest rsi2 on US100 and US500, 43 trades, +0.132 R, p 0.002, too few trades; ibs +0.114 R,
p 0.013. E2: 19 strategies, all rejected (p < 0.0025); ibs US100 +0.197 R, p 0.004, 72 trades; williams_vb
+0.091 R, p 0.019, 778 trades. E3 (model): the worst decile of predictions realises -0.97 R, the best +0.01 R
in H (-1.01 and -0.02 R on 2016 to 2023-11); 13 strategies, all rejected (p < 0.0036); all chosen pairs
together 1 223 trades, +0.065 R, p 0.061, both halves positive, 2.2 R a month, the FTMO account at 1 % breaks
the daily limit in October 2025 under the summed-excursion rule. Clock: 19 of 216 hour cells kept, 13 blocks,
12 lose on H; XAUUSD 01:00-02:00 long passes the four checks on HistData (+0.016 R, 765 trades) and gives
-0.000 R on 509 trades on FTMO bars over H2, so it is not put forward. No weekday cell kept. Where the R goes:
8 of 50 strategies are net positive over all their symbols, median cost 0.11 R per trade, best 0.57 R a month
(nr7); hindsight ceiling on H 5.2 R a month (JUAN's point-sized stops), 3.9 R without it. Tables:
`results/REPORT.md`, last section.

**Added after the results (description only, no verdict).** `patterns.py --extra`: long over short and the
200-day trend inside each asset class; cost in R inside and outside the kept buckets (high volatility, a
stretched day and agreement hold cheaper trades for 47 of 48, 38 of 44 and 43 of 47 strategies, so they are
mostly the cost pattern again); the bot's strategies on H without their trades costing 0.10 R or more
(-484 to -36 R a month in total, 16 of 25 still losing); the E3 account at 0.5 to 10 % risk per trade. Bid
drift across the daily rollover with the gaps between hours (ad hoc): on currency pairs the rise of hours 0 and
1 is the bid coming back after the spread opened at the rollover (GBPUSD on FTMO bars: -2.6 bp into 01:00,
+3.4 bp to 02:00, +0.5 bp from 23:00 to 03:00, t 0.9), not a tradable drift. Bug met and fixed before any
reading that used it: the model's predictions were saved in the features folder, which `load()` reads whole;
they now sit in `data/patterns_model_pred.pkl` (census, clock and the model itself ran before that file existed).

**Correction of the account simulator (2026-11-14, found while reading the risk table).** After an FTMO breach,
`portfolio.account` kept the open trades and added their results to a balance that already held their worst
excursions; the end balance of a broken account was counted twice and its status could be relabelled. Fixed
(`held.clear()` at the breach), everything recomputed (`portfolio.py`, `--ftmo`, `--rolling`, `patterns.py`):
no verdict and no status changes; only the displayed end balance of four broken combined accounts moves
(rolling +14.9 to +15.0 %, E1 +45.5 to +46.5 %, E2 -3.9 to -7.8 %, E3 +62.2 to +63.7 %).

## Third extension of 2026-11-14: dedicated backtest of ibs on US100 and williams_vb (written before running it)

Owner, 2026-11-14, after the two rules were offered for a paper test: no paper trading, test in backtest.
Nothing is added to the bot. Code: `duo.py`.

**Rules, frozen as they were read above.**
- `ibs`, default setting (buy the open after a daily close in the low 20 % of its range, out at the next
  close, stop 2 ATR, long only), on US100.
- `williams_vb`, default setting (each server day from 01:00: buy stop at the open + 0.5 x yesterday's range,
  sell stop at the open - 0.5 x that range, first one filled, stop at the day's open, no target, out at 22:45),
  only the trades the pattern filter takes (score > 0 with the 14 kept patterns), on BTCUSD, US100 and USDJPY
  (the symbols E2 chose on FTMO bars before 2024-11-18).
- Both in one account under the bot's rule (3 positions, one per symbol, 2 JPY, 1 GBP, no table correlation
  above 0.70); ibs has priority when both want US100.

**What can count as evidence.** Both rules are the best two of E2's 20 tests on H2 (FTMO bars, 2024-11-18 to
2026-11-06). Reading H2 again is not new evidence: the E2 verdict (rejected, p < 0.0025 needed) stands, whatever
this backtest shows there. ibs has no unread data left (HistData 2012-2026, FTMO daily bars from 2017-12, FTMO
M15 bars). The only data that did not serve to pick williams_vb and its symbols is HistData before 2022-09-01
(L, before the FTMO bars start), on US100 and USDJPY (no BTCUSD there); the filter's patterns were kept on that
same history, so L flatters the filter if anything.

**Verdict for williams_vb, fixed here.**
- V1, long history: on L, the filtered trades on US100 and USDJPY under the bot's rule pass the four checks
  (>= 100 trades, expectancy > 0 with p < 0.05, both halves positive, positive with costs raised). Otherwise
  the 2024-2026 result is read as a regime, not a rule.
- V2, robustness on H2 (three symbols, filter recomputed on each variant's own trades): expectancy > 0 with
  spread and slippage doubled, with the entry one M15 bar late at market, and in at least 4 of the 5 one-step
  neighbours of its setting (k 0.3, k 0.7, stop at half the range, target 3 R, start 10:00).
- "Validated in backtest" only if V1 and V2 both hold. The same three robustness runs are reported for ibs
  (neighbours: threshold 0.1 and 0.3, exit on IBS > 0.8, stop 3 ATR, both sides), without a verdict.

**Reported without verdict.** Each rule and the two together on H2: trades, expectancy, profit factor, win
rate, drawdown, p, halves; FTMO account at 0.5, 1 and 2 % risk (monthly mean, worst month, months up, status)
and month by month at 1 %; year by year on HistData 2012-2026 and on FTMO bars. FTMO 2-step challenge started
on the first day of every month of H2 at 0.5, 1 and 2 % risk on the trades the account takes (`phase5.challenge`:
phase 1 +10 %, phase 2 +5 %, 5 % a day, 10 % in all, 4 trading days; it takes trades one after the other, so
losses open at the same time are not added up, which is lenient).

**Checks before reading.** The trades regenerated at the default settings must equal the stored tables
(count and r) on every symbol used.

**Result (2026-11-14).** Check passed on the 7 rule-symbol tables (regenerated trades and scores equal the stored
ones). H2 on FTMO bars, the bot's rule: ibs US100 72 trades, +0.197 R, p 0.004; williams_vb filtered 778 trades,
+0.091 R, p 0.019, drawdown 23 R; both in one account 818 trades, +0.091 R, p 0.014, 3.2 R a month. FTMO
account, both rules: +37.3 % at 0.5 % risk, +74.7 % at 1 % (2.99 % a month, months from -10.8 to +18.3 %, 68 %
of months up), daily limit broken after 159 trades at 2 %. Challenges started on each of the 24 month starts,
both rules: 62 % passed at 0.5 % (median 232 days, 4 % stopped at -8 %, 33 % unfinished), 33 % passed at 1 %
(58 % stopped at -8 %), 33 % at 2 %.
- **V1 fails.** HistData 2012-01 to 2022-08, filtered williams_vb on US100 and USDJPY: 2 405 trades, +0.013 R,
  p 0.29, first half -0.024 R, -0.020 R with costs raised (-0.018 R without the filter). Five losing years of
  the eleven from 2012 to 2022.
- **V2 holds.** +0.083 R with spread and slippage doubled, +0.088 R one bar late, neighbours +0.058 to
  +0.091 R. The neighbour "stop at half the range" is the same rule when k = 0.5 (the stop is the open either
  way), so four distinct neighbours, all positive.
- **williams_vb is not validated in backtest**: robust on 2024-2026, flat on the ten years before, so its recent
  result reads as that period's trends. ibs variants on H2 are all positive (+0.047 to +0.282 R).

**Added after the results (description only).** On H2 the filtered williams_vb gains split 37 / 32 / 31 % between
BTCUSD, US100 and USDJPY; long trades make +72.5 R and short trades -1.3 R of the +71.2 R net; the 20 best
trades of 778 make 92.9 R, more than the whole net result. Tables: `results/REPORT.md`, last section.

## Fourth extension of 2026-11-15: a model that picks 1:3 trades on the 9 markets (written before running it)

Owner, 2026-11-15, after the arithmetic of 4 trades a day at 1:3 (33.5 % of winners for 20 R a month): "y'a
vraiment moyen, trouve". No rule was given. Question: can what the charts of the 9 markets show, all at once,
pick 1:3 trades that win often enough? Nothing is added to the bot. Code: `picker.py`.

**The trades the model chooses from.** Every M15 bar of the 9 HistData symbols, 2012-01 to 2026-10, both
directions: market entry at the bar's open with the engine's fills (ask or bid, hourly spread, slippage,
commission), stop at a fixed distance from the fill, target at 3 x that distance, stop first when both are in one
bar, time exit at a bar's open. Two settings:
- S1: stop 0.25 x the 14-day ATR of completed server days, out after 32 bars (8 h) at the latest;
- S2: stop 0.5 x that ATR, out after 96 bars (24 h) at the latest.
Left out: bars the engine's news block refuses, trades whose time exit lies more than 6 h beyond its normal time
(weekend or holiday gap), bars without 14 completed days or 480 earlier bars. The label is the trade's net R
without swap (the account replay adds swap).

**Features, from bars closed before the entry bar only.** Own symbol: returns over 1, 4, 16, 96 and 480 bars in
daily ATR; ATR of the last 14 M15 bars over the daily ATR; place in today's range so far; distance to yesterday's
high, low and close, to the 20-day high and low, to the 20- and 200-day averages, in daily ATR; yesterday's and
the 5-day return in daily ATR; daily ATR over its one-year median; spread + slippage + commission of the entry
bar in daily ATR; server hour and minute, weekday, symbol. Each of the other 8 symbols: returns over 4, 16 and 96
bars in its own daily ATR, from its last bar closed at or before the entry bar's open.

**Model.** HistGradientBoostingRegressor with E3's settings (learning rate 0.05, 300 trees, 31 leaves, min leaf
200, L2 1, seed 0), one per setting and direction, on the net R clipped to [-1.5, 3], trained on every 3rd bar
(adjacent bars give nearly the same trade). Walk-forward by calendar year: year Y (2016 to 2026) is predicted by
a model trained on 2012-01-01 to Y-01-01 minus 2 days. Every prediction read is out of sample.

**Accounts, four tests.** Setting S1 or S2, threshold 0.0 or 0.25 on the predicted R (0.25 is the expectancy
that 20 R a month needs at 84 trades a month). On each symbol, entry where the larger of the two predictions
(long, short) is above the threshold, in its direction, through `engine.run` (one position per symbol, at most 4
entries per server day, news block, swap); then the bot's rule with `portfolio.account`, priority = predicted R.

**Verdict, fixed here.** Span 2016-01-01 to 2026-10-31 (all walk-forward years). A test passes with >= 100
trades, expectancy > 0 with p < 0.05 / 4, both halves positive, positive with costs raised
(`portfolio.verdict_of`). The owner's goal is a separate line: 20 R a month in that account. Deflated Sharpe with
TRIALS = 3956 + 4. A passing test is replayed on FTMO bars (2024-11-18 to 2026-11-06, model trained on HistData
up to 2024-11-16) before anything else is said about it.

**Reported without verdict.** Per setting and direction, deciles of the predicted R plus its top 1 % and 0.1 %:
realised mean R, share of targets hit, candidates per day over the 9 symbols; the same on H (2023-11-12 to
2026-10-30) alone. Accounts year by year, R per month, FTMO account at 1 % risk.

**Checks before reading.** Labels equal `engine.run` without swap on 300 random single-trade signals per symbol,
setting and direction. No feature reads the entry bar or later: feature rows unchanged when every bar of every
symbol from the entry bar's time on is altered, at random entry bars.

**Result (2026-11-15).** Checks passed: labels equal `engine.run` on 300 spaced trades per symbol, setting and
direction; feature rows unchanged at 6 dates when every later bar of every symbol is altered, while the next row
changes in 38 columns. Candidate trades: 2.89 M bars for S1, 2.41 M for S2. Before any model the target is hit
in 2.4 to 6.1 % of S1 trades and 2.5 to 5.3 % of S2 trades (the stop is reached first or time runs out).
- **All four tests rejected.** On 2016-01 to 2026-10 under the bot's rule: S1 > 0: 26 383 trades (9.3 a day),
  -0.055 R, -11.2 R a month; S1 > 0.25: 4 292 trades, -0.016 R (p 0.79), -0.5 R a month; S2 > 0: 9 295 trades,
  -0.045 R, -3.2 R a month; S2 > 0.25: 4 703 trades, -0.035 R, -1.3 R a month. Both halves negative or mixed,
  negative with costs raised, Deflated Sharpe 0. The owner's goal (20 R a month) is not met by any of them.
- FTMO account at 1 % risk: all four break a limit within their first 4 to 12 trades (January 2016).
- Deciles: the model sorts losers (lowest decile -0.60 / -0.58 R on S1) but its highest decile realises
  -0.004 R long and -0.037 R short on S1, +0.012 / -0.035 R on S2, against a predicted +0.12 to +0.29 R. Its
  top 0.1 % (0.6 to 0.7 candidates a day) hits the target in 8 to 14 % of trades on 2016-2026; the best bucket
  anywhere is 21 % (S2 short top 0.1 % on H, 494 candidates). Nowhere near the 33.5 % the owner's arithmetic needs.
- On H alone the accounts are near zero (+0.012 to +0.040 R, 0.5 to 0.9 R a month), the usual flattering of the
  last years seen in every study here.

**Limits.** HistData 2023 has gaps: about 45 % fewer S2 bars that year (24 h windows crossing a gap are left
out), on all 9 symbols alike. Swap is not in the labels the model learns from (it is in the accounts). One model
family and one feature set were tried, as pre-registered; no tuning was done after reading.

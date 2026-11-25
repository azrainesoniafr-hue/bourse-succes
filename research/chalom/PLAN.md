# Chalom: rules from the Discord study, tested with their own method (written before any run, 2026-11-25)

Owner, 2026-11-25: apply the method of the Discord study ("faisons tout cela") to find the best strategies. Never touch
an existing strategy; new or copied ones carry "Chalom" in their name. Nothing here is wired to the bot. Nothing is
pushed. Engine, data, costs and swap are those of `research/prop_strategies` (read, not modified).

Source of the rules: six Discord exports (r/Daytrading and FTMO), vault `Discord-strategies-et-code-2026-11-25`. They are
members' descriptions, unverified. Where a rule leaves something open, the choice below is mine, made before any run.

## Data and periods
- HistData, server clock (New York + 7 h), 9 symbols, M15 2012-01 to 2026-10; M1 for US100, US500 (cash session) and
  XAUUSD. FTMO M15 bars of the 18 symbols from 2022-11 for the 9 symbols HistData lacks (replication).
- IS 2012-01-02 to 2020-11-24, VAL to 2023-11-12, TEST to 2026-10-31 (`analysis.PERIODS`).
- **TEST is closed.** Stage 1 reads IS and VAL only. `stage2.py` opens TEST once, for the rules that pass stage 1, and
  writes `results/TEST_OPENED.json` first; it refuses to run twice. Rules failing stage 1 never see TEST.
- Costs: engine costs in points, plus `proportional` for indices and gold (cost scaled by price, `leads.proportional`).
  The verdict uses proportional costs for US100, US500, XAUUSD, XAGUSD; both are reported.

## Rules (R1-R10), long and short mirrored unless said; market entries at the next bar's open; one position per symbol
Notation: daily ATR14 is Wilder's on the rule's own daily bars, last completed day.
- **R1 CHALOM_NUIT**, US100 and US500 (M15). Each Monday to Thursday at the 15:00 New York bar: today's provisional close
  is the close of the M15 bar ending 15:00, EMA10 and SMA30 use the cash-session closes of previous days plus it.
  Long if provisional close > EMA10 > SMA30 and both are above their value of the day before. Exit at the open of the
  first bar at or after 08:30 New York of the next session date. Stop 3 daily ATR below the entry. Swap charged.
- **R2 CHALOM_CREUX**, US100 and US500 (daily). Signals at a server-day close: (a) RSI(2) < 10, (b) IBS = (C-L)/(H-L) < 0.2,
  (c) close below the lowest of the 3 previous closes, (d) 3 lower closes in a row. Long at the next day's open if at
  least 2 of 4 and close > SMA200. Exit at the next bar after a close above SMA5 or above the previous day's high, or
  after 5 days. Stop 3 ATR. Long only.
- **R3 CHALOM_CREUX_KER**: R2 and also SMA50 > SMA200 and Kaufman efficiency ratio (10 days) at or above its own median of
  the last 250 days.
- **R4 CHALOM_AMT_ORB**, US100, US500 (M1 cash) and XAUUSD (M1). Opening range: the bars 09:30-09:34 New York; while each
  further bar makes a new high (if the first 5 bars' close is above their open, else a new low) the range extends to it,
  at most to 09:40. Bias: daily EMA15 and SMA30 of previous cash closes; no long when close < EMA15 < SMA30 and both fell
  vs the previous day, no short in the mirror case. Signal bar (closed, 09:35 to 12:30): range >= 1.5 x ATR14 (M1), body
  at least 50 % outside the range, leading wick <= 10 % of the bar's range, close beyond the extremes of the 2 bars
  before it. One trade per day per symbol, first valid signal. Stop: the worse of the signal bar's far extreme and the
  range edge moved inside by 25 % of its height. Exit at the open after an M1 close beyond the lowest low (highest high)
  of the 5 previous bars, flat at 15:55.
- **R5 CHALOM_MA15_30**, the 9 HistData symbols (H1). EMA15 and SMA30 both rising over 3 bars (long), |EMA15 - SMA30| >=
  0.25 ATR14. Signal when the bar closes between the two. Stop: lower of the last 10 lows and SMA30 when the gap to
  SMA30 is under 2 ATR, else 2 ATR. Exit when a bar closes above the highest high of the 10 previous bars, or closes
  beyond the slow average against the trade, or after 48 hours.
- **R6 CHALOM_PULLBACK_OR**, XAUUSD (M15). H1 EMA20 > EMA50 and M15 EMA20 > EMA50, M15 EMA20 above its value 5 bars ago,
  ADX14 (M15) > 25, low <= EMA20, close > EMA20, close > open: long at the next open. Stop 1.5 ATR14. At +1 R half is
  closed and the stop goes to the entry; the rest trails at 2 ATR14 from the best close (on closes), out after 16 hours.
- **R7 CHALOM_VOL_NQ30**, US100 (M15), long only. At 10:00 New York, the 09:30-10:00 bar closed up, closed in the upper
  third of its range, range at least the mean of the same bar over the 14 previous sessions. Stop its low. Exit at the
  open after an M30 close below the lowest low of the 3 previous M30 bars, flat at 15:55.
- **R8 CHALOM_TROIS_BOUGIES**, the 9 symbols (H4). Three consecutive green candles, each with a higher high and a higher
  low than the one before. Buy stop at the high of candle 3, valid during candle 4 only. Stop and target at one full
  length (low of candle 1 to high of candle 3) below and above the entry. Mirror for shorts.
- **R9 CHALOM_JOUR_SUIVANT**, the 9 symbols (D1). At the first bar at or after 01:00 server, in the direction of the
  previous server day (close vs open). Stop at half of the previous day's high-low distance from the open. Out at the
  end of the server day.
- **R10 CHALOM_ROTATION**, the 9 symbols (weekly). Each Monday at the first bar at or after 01:00 server: rank by the
  annualised slope of the regression of log daily closes on the last 90 days times R2. Long the top 3 if score > 0 and
  the close is above SMA100. Held until the next Monday if it stays in the top 3, else closed. Stop 3 daily ATR.
- **S CHALOM_STOP_CLOTURE** (existing research rules, read not modified). For the 15 rules of `prop_strategies` at their
  DEFAULT settings on their 7 symbols (IS and VAL): replay the same entries with a soft stop (an M15 bar closing beyond
  the stop, out at the next open) and a hard stop at 2 times the distance. R measured on the hard stop's distance (the
  bot sizes to it), so the unit is smaller. Reported: paired mean difference per rule, sign test over rule x symbol
  pairs. A global yes needs p < 0.05 / 11 and a positive mean difference in both IS and VAL. Publishing only a
  description otherwise.

Left out, with the reason: BTC H4 streak rule (FTMO data from 2023-12 only, no IS or VAL); SMC and ICT variants, order
flow (no real volume), pivots on ES volume (no real volume), grids, discretionary trade management (not codable).

## Stage 1 (IS + VAL), per rule, pooled over its symbols
S1 at least 100 trades. S2 expectancy > 0 and p < 0.05 / 11 with trades clustered by entry date (daily sums). S3 expectancy
> 0 in IS and in VAL. S4 expectancy > 0 with spread and slippage x 2. S5 expectancy > 0 with the entry one bar late.
S6 at least 3 of 4 neighbouring settings (each main parameter at 0.8 and 1.2 of its value, list in the code) have
expectancy > 0, always at the costs of the verdict. S7 random-timing placebo: the same entries with the dates moved by
one random number of days (same clock time, same direction, stop and target at the same relative distance, real exit
conditions), 1 000 draws: share of draws with a mean at least as large < 0.05. S8 positive in at least 60 % of the
calendar years with 10 trades or more. S9 expectancy > 0 after removing the 5 best trades. A rule passes stage 1 only if
all hold. Failed rules: expectancy, p and reasons reported; TEST not opened for them.
Screening for a basket: pair (rule, symbol) kept if IS expectancy > 0 with t >= 1 and VAL expectancy > 0 (list frozen in
`results/basket_frozen.json` before TEST).

## Stage 2 (TEST, opened once)
T1 expectancy > 0 and p < 0.05 (date clustered) on the HistData TEST trades of the rule. T2 expectancy > 0 on the FTMO
replication symbols, only where the rule has at least 50 trades there (2022-11 to 2026-10). T3 Deflated Sharpe >= 0.95 with
5 560 trials (3 960 + 1 589 of earlier studies + 11 here), `sr_std_daily` of phase 4. Passing T1 and T2: candidate.
Passing also T3: validated. The basket frozen before TEST: account at 1 % risk under `portfolio.account` (FTMO limits),
reported with the trades' mean, worst month, share of positive months; same at 0.5 %. Slice after publication (from
2025-08) reported, without verdict. FTMO challenge starts on each month of TEST for passing rules only
(`phase5.challenge`, 0.5 % and 1 %).

## Checks before reading anything
Look-ahead: signals on data cut at a date equal those on full data for all bars before the cut (per rule). Placebo of a
random signal has mean near 0 (costs only). Managed simulator equals the engine on trades without management. M1 vs M15
consistency of entry times where both exist. No result file is opened before `test_chalom.py` passes.

## What could make a result wrong (to be attacked at the end)
Members chose their rules after seeing 2024-2026; FTMO replication symbols were in earlier screens (with other rules);
fixed-point costs in old years; weak statistics of many rules at once (Bonferroni); one position per symbol; HistData
2023 has gaps.

## Deviations and corrections (written 2026-11-25, after the runs)
- Before the checks, a smoke test on a short IS slice (2016 to 2018) printed expectancies of R1, R2, R3, R5, R7, R8, R9 on
  US100 and EURUSD. No rule was changed because of those numbers; two bugs found by it were fixed (R7 required 09:30 to be
  the first bar of the New York date, never true; the same condition in R4). No other rule changed after.
- R4 placebo: 300 draws instead of 1 000 (one-minute bars, 1.4 to 5 M per symbol).
- R7 disabled the news block at 10:00 New York, which the engine applies to entries near 10:00, otherwise the rule
  never trades. R4 keeps the engine's block.
- **Test S was mis-measured as pre-registered.** R of the soft-stop version was taken in units of the hard stop, twice as far,
  so sizes are halved: a losing rule loses half as much per trade and "improves" mechanically. In the rule's own stop unit
  (2 x soft R), the mean difference is -0.004 R (IS, p 0.14) and -0.004 R (VAL, p 0.20), and 33 % and 43 % of pairs do
  better. The pre-registered gate also failed (VAL sign test p 0.0054 against 0.0045). The +0.016 R first measured is not a
  result: no evidence that a close-based stop helps these rules.
- The frozen basket (4 pairs, R2 and R3 on US100 and US500) was simulated with the bot's position rule: one index position at a
  time (correlation 0.95), so 72 trades and +1.0 R over the test, against +8.9 R for R2 pooled.
- Correction (2026-11-25): that +1.0 R came from the order of the frames (US100 served before US500 on the same day). US500 first gives
  +3.0 R, a random order +2.0 R on average (0.85 to 3.44): the sentence stays "too small", the figure was not robust. Hand recomputation of
  R2 in plain pandas matched the engine on 57 of 60 and 59 of 60 trades (max 0.009 R): units are right, see `../juan_audit/`.

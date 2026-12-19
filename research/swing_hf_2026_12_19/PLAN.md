# H4/D1 swing portfolio and M1/M5 micro-fade against FTMO costs: pre-registration (2026-12-19)

Written and committed with the code before either tool ran on real data.

## Request
Owner, 2026-12-19, pasted prompt: leave M15; axis 1 = EMA_PULLBACK and a simple H4/D1 trend/breakout on the 18
symbols, then the best pairs as one FTMO account (median days to pass, DD, PF, Sharpe); axis 2 = a short-term
excess fade on M1/M5 on EURUSD, US100.cash, XAUUSD, and whether it survives FTMO's real costs out of sample.
Constraints kept: not the 54 M15 variants (owner 2026-12-19), not the 77 closed pairs, ORB_LONDON_OPEN untouched,
the 13 checks unchanged (owner 2026-12-17). No strategy file touched.

## What is not rerun, and why
- EMA_PULLBACK is already an H4 strategy (H4 EMA20/50 band in an H4 EMA stack with ADX; M5 candle as the trigger).
  Its costs are already small: XAUUSD +0.390 R at real costs, +0.407 R at zero costs (cost check 2026-12-18), so an
  H4 trigger would not remove a cost it does not pay. Its 18 symbols as one account lose 21.8 % (nightly 2026-12-19).
  Per-symbol tuning of its sessions, stop ATR and R:R ran on 2026-12-03 and 2026-12-17: 0 copies.
- The simple D1 trend/breakout is TREND_BREAKOUT_D1 (20-day Donchian with the 200-day trend, 2 ATR stop, 3 R),
  validated each night on the 18 symbols; the H4 one is PROP_DONCHIAN (20/10 bars, 2 ATR), through the validator on
  11 symbols on 2026-12-18 and on the 18 FTMO symbols on 2026-11-11. MOMENTUM_CROSS_ASSET is the D1 momentum one.
  Their stored trades are what axis 1 uses: no new setting, no new trial.

## Axis 1: H4/D1 swing pairs as one account (`rust/src/bin/swing_portfolio.rs`)
- Universe: the stored validations of TREND_BREAKOUT_D1, EMA_PULLBACK, MOMENTUM_CROSS_ASSET (nightly run of
  2026-12-19 02:00 UTC, 18 symbols each) and PROP_DONCHIAN (the 11 outputs of 2026-12-18), with their trades
  (`portfolio_trades`, the validator's own simulation at FTMO's measured costs).
- Selection, in sample: a pair is kept if it has >= 10 trades entered before 2024-10-17 (70 % of 2020-01-01 ->
  2026-11-07) and their mean return is > 0. Loose on purpose: it gives the account its best chance.
- Out of sample: the kept pairs' trades entered from 2024-10-17 to the end of the data, replayed as one paper account
  by the house rule (`reports::replay_account`: 3 positions, 2 JPY, 1 GBP, no symbol above 0.70 correlation with a
  held one; first come, first served; a refused trade is dropped) and held to the house account judge
  (`reports::judge`: Sharpe, bootstrap p, DSR at N 59 025, years, without the best 5).
- Reported with it: profit factor, and FTMO attempts started each month on closed trades only (+10 % with 4 trading
  days before a closed CE(S)T day of -5 % or a closed balance of -10 %), at each pair's own sizing (1 %, 0.5 % in
  drawdown) and at half that. Closed trades only is a floor of what FTMO sees (no floating loss).
- References: the same OOS account with every pair (no selection), and the kept pairs on their own IS period (how
  much the selection itself flatters).
- Verdict: the account "improves passing" if OOS p < 0.05, DSR >= 0.95, more passes than failures at 1 % and a
  median of <= 90 days. Then, and only then, a Rust live/paper version would be proposed.

## Axis 2: short-term excess fade, M1 and M5 (`rust/src/bin/micro_fade.rs`)
- Symbols EURUSD, US100.cash, XAUUSD; FTMO M1 bars of backtest-data/m1 (2020 on); M5 = the loader's resample.
- Signal at a bar's close: the move of the last k bars is at least z x sigma x sqrt(k), sigma = sample sd of the 60
  one-bar changes ending k bars earlier. Fade it: enter at the next bar's open against the move, exit at the close h
  bars after the signal. One position at a time. Only windows with every bar present (no gap, weekend, session break).
- Cost per trade: the validator's round trip at the entry hour: FTMO's spread by hour (spread_by_hour.json, measured
  2026-12-18) + slippage + commission (costs.rs). Bars are Bid; the round trip is charged once.
- Grid, fixed now: tf {M1, M5} x k {1, 3, 5} x z {2, 3, 4} x h {1, 3, 5, 10} = 72 cells a symbol, 216 in all.
  RESEARCH_TRIALS += 216 (58 809 -> 59 025 trials).
- Split: in sample = entries before 70 % of each symbol's span, out of sample after.
- Verdict: cells with IS net mean > 0, IS t >= 1.645 and >= 30 trades are selected; one survives costs if its OOS
  net mean is > 0 with t >= the Bonferroni bar over the selected cells (one-sided 5 %). None = the fade does not
  survive FTMO costs. Also reported: the best IS gross / cost ratio over the 216 cells (the ceiling: below 1, no
  cell earns its own costs even before choosing).
- A surviving cell would still need a stop, a target and the full validator (13 checks) before anything is built.

## Limits
- Time exits only in axis 2; live refuses time exits (2026-12-01).
- The account replay keeps each trade's own lot (as the house replay); closed-trade FTMO days miss intraday floating
  losses.
- UKOIL.cash and BTCUSD M1 start 2021-09: the account window starts where every symbol has data.

# Combos and published rules, Chalom versions (2026-11-30)

Owner's request (2026-11-30): "fais des combos + analyse comment faire pour qu'une stratégie soit rentable, il faut qu'elle
remplisse toutes nos conditions", then "analyse sur internet, X... tu peux faire des combos avec des stratégies qui marchent
déjà mais ne modifie aucune stratégie existante ; si tu veux la modifier, tu la recrées en mettant chalom au bout".

No existing strategy file is touched. Every new rule is a new class named `*_CHALOM`, kept here in `research/combos/`
and registered at run time only: nothing is wired into live, paper or the nightly list.

## The gate: the validator's conditions, unchanged

`backend/strategy_validation/validator.py`, all of them: IS Sharpe >= 0.5, IS bootstrap p < 0.05, WF monthly windows
positive >= 50 %, WF pooled p < 0.05, Deflated Sharpe >= 0.95, years positive >= 60 %, P&L without the 5 best > 0,
random entries p < 0.05, stop/target +-20 % >= 3/4 positive, shuffled prices p >= 0.05. Data: FTMO M1 to 2026-11-06.

## Part A — already run before this plan (screening, `gap.py`, `screen.py`, `edge.py`)

On the trades the validation of 2026-11-30 stored for its 396 pairs (`portfolio_trades`), whole history (hindsight):
- Deflated Sharpe 0.95 at 5 956 trials needs a per-trade t-stat of about 5.38. Best pair: EMA_PULLBACK x XAUUSD t 2.28.
- Any union of trade streams is bounded by sqrt(sum of positive t^2): 4.59 for all 396 pairs together.
- 25 680 same-symbol filters (A kept when B holds the same side / is not opposite / entered the same side < 24 h / < 5 d):
  best t 2.92, none >= 3. 396 greedy union steps: best XAUUSD t 2.89.
- Timing edge (strategy minus the same trades at random weeks): trade-weighted -0.006 R, positive in 48 % of pairs;
  the -0.14 R a trade is the cost, not the timing.

## Part B — pre-registered rules (written before any run)

Server clock = New York + 7 h. RTH = the cash session 09:30-16:00 New York = M15 bars 16:30 to 22:45 server.
Markets reopen at 01:05 server: an entry decided on the 23:45 bar fills at the 01:00 bar's open.
Stops: the engines need one; targets: 20 R placeholder (time exits decide). Sizing, costs, swaps: the validator's.

| Name | Symbols | Rule | Source |
|---|---|---|---|
| IBS_CHALOM | US100.cash, US500.cash, US30.cash | On the 22:45 bar: RTH IBS = (C-L)/(H-L) < 0.2: buy; stop C - 2 ATR14 (RTH daily); out at the next weekday's 23:00 | QuantifiedStrategies / algotr IBS, research default `ibs` (thr 0.2, exit next, 2 ATR, long) |
| TURNAROUND_TUESDAY_CHALOM | same 3 | Monday 22:45 bar: Monday RTH close < previous RTH close: buy; stop 2 ATR14; out Tuesday 23:00 | QuantifiedStrategies Turnaround Tuesday |
| OVERNIGHT_CHALOM | same 3 | 23:45 bar of server Fri/Tue/Wed/Thu (entry Sun/Tue/Wed/Thu 18:05 New York): last RTH close > SMA200 of RTH closes: buy; stop close - 0.5 ATR14; out 16:30 server (09:30 New York) | research lead L3 `extra.overnight` |
| GOLD_EVENING_CHALOM | XAUUSD | 23:45 bar of server Mon-Thu (entry Mon-Thu 18:05 New York): buy; stop 2.3 % of price; out 10:00 server (03:00 New York) | mql5.com blog 779464 (2026-11-06), rule tested on FTMO's server |
| INDEX_MR_COMBO_CHALOM | same 3 | Union of IBS, TURNAROUND_TUESDAY, OVERNIGHT; one position a symbol (the validator's); IBS first when two fire | combo of published rules |
| GOLD_COMBO_CHALOM | XAUUSD | Union of EMA_PULLBACK (existing class, called unchanged) and GOLD_EVENING | best existing pair + published rule |

14 pairs. No parameter is changed after a result is seen. The verdict is the validator's `approved`.

Known differences: live applies no time exit (paper and the validator do), so any of these would need live's time exit
before live; the validator charges the average spread, wider at the 01:05 reopen (the gold and overnight rules enter
then): if one passes, its cost is re-checked on FTMO ticks before any conclusion.

## Trials

Every trial counts (validator comment): RESEARCH_TRIALS 5 560 + 25 680 filters + 396 unions + 14 pairs = 31 650.

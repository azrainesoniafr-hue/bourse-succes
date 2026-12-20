# Macro v2 (real yield, H4 stop) and a "Paper-Ready" out-of-sample ranking: pre-registration (2026-12-20)

Written and committed before any result below was read, and before tonight's nightly results (2026-12-20 02:00
UTC, 396 pairs) were read.

## Request
Owner's prompt of 2026-12-20, after the 0/36 of research/macro_2026_12_19: (1) real yields (DFII10, ALFRED) on
XAUUSD, USDJPY, EURUSD, US100.cash, US500.cash; (2) real surprises (actual - consensus on CPI/NFP/FOMC) "if available
with a clean history"; (3) a stop fitted to the 10 000 account (1.0-1.5 ATR H1/H4) so that the 0.01 minimum lot no
longer blocks XAUUSD and BTCUSD; (4) walk-forward IS/OOS with FTMO costs. Then a "Paper-Ready" ranking of all pairs
out of sample, validator thresholds untouched, and the top 3-5 decorrelated pairs.

## Surprises: not available, not tested
OpenBB's only installed calendar with actual/consensus is Nasdaq's (`obb.nasdaq.economy.calendar`); api.nasdaq.com
timed out on every call on 2026-12-20 (OpenBB and direct, browser headers too). FRED's calendar has release dates
only; FMP and Trading Economics need paid keys and are not installed. No surprise rule is run.

## Data
`backend/data/fetch_macro_openbb.py` + DFII10 (10-year TIPS yield, daily, first releases from ALFRED, used from
00:00 New York the day after release). Refetched 2026-12-20: the 2026-12-19 rows of the other series unchanged.

## Rules (one setting each, fixed now; code `rust/src/strategies/research/macro_rules.rs`)
- **MACRO_REAL_RATE**: MACRO_RATE_DOLLAR's frame (decision at the first M15 bar from 10:00 New York each weekday,
  held until a decision gives another side, the same symbol signs) on one regime: +1 when DFII10 is above its value
  20 releases earlier, -1 below, 0 if equal or when the last VIX is above 30. Stop 1.5 ATR(14) of H4 bars from the
  last close, no target. On XAUUSD, USDJPY, EURUSD, US100.cash, US500.cash (5 pairs).
- **MACRO_RATE_DOLLAR_H4**: MACRO_RATE_DOLLAR unchanged except the stop, 1.5 ATR(14) of H4 bars instead of 3 daily
  ATR(14). On XAUUSD and BTCUSD, the two the prompt names (2 pairs).
- 1.5 H4 ATR is the top of the prompt's range: the tightest stop raises the cost share (P3 refuses costs above 15 %
  of the stop). Chosen without looking at H4 results.

The sizing rule itself is not changed (min lot above 1 % of the account = refused, as live): only the rule's stop.

## How they run
`botcore validate <rule> <symbol> 59068 /backtest-data /app`: N = `validation_trials()` of today (59 061) + these 7.
Isolated container (`--network none`, `USE_REAL_MT5=false`, 1 800 MB), Linux botcore from the commit adding this
plan, never deployed. RESEARCH_TRIALS += 7 (33 435 -> 33 442). Build check: MACRO_RATE_DOLLAR EURUSD at N 59 061
must equal its 2026-12-19 output (the refactor that shares the bias code must change nothing).
Pass rule: the validator's approval, unchanged (12 backtest criteria, DSR at N 59 068). Reported: IS/OOS split at
2024-10-17 (`../macro_2026_12_19/read_results.py`).

## "Paper-Ready" ranking (`rank.py`): descriptive, not an approval
Universe: every validator output on FTMO data I can read: tonight's 396 nightly pairs (MongoDB), the 77 of
2026-12-18, the 36 of 2026-12-19, these 7. Out of sample = trades entered from 2024-10-17 00:00 UTC to the end of
the bars (2026-11-07), R per trade from the stored returns (the validator's sizing replayed).
- Kept: >= 30 OOS trades, OOS annual Sharpe >= 1.0 (mean/sd of R x sqrt(trades a year over the 2.06-year window)),
  profit factor >= 1.20, max drawdown < 5 % at 0.5 % risk (sum of R x 0.5 %).
- Luck baseline, same rule: each pair's OOS R with random signs (200 draws, zero edge, same sizes); the sum over pairs
  of the share passing = passes expected from luck alone. Kept pairs are compared with it.
- Selection: kept pairs by OOS Sharpe, each added if the correlation of its daily R (by exit day, OOS) with every
  pair already chosen is below 0.70; at most 5.
- Also shown for each kept pair: its in-sample R a trade and t, validator criteria passed and approval.
The ranking applies the OOS window to pairs whose whole history (OOS included) has already been looked at many times
since 2026-11: it is a selection on data already seen, the reason the validator deflates by N.

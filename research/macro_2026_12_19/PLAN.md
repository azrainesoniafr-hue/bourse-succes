# Two macro rules on FRED data, 18 FTMO symbols: pre-registration (2026-12-19)

Written and committed before any result below was read.

## Request
Owner's prompt of 2026-12-19 (OpenBB + FRED): install OpenBB with FRED, cache DGS10, DGS2, T10Y2Y, DTWEXBGS,
VIXCLS, CPIAUCSL, PAYEMS and DFF in `backtest-data/macro/`, have Rust read them locally, and test 2 macro rules on
each (rule, symbol) pair of the 18 FTMO symbols: "Macro Rate & Dollar Bias" (US10Y + VIX + dollar) and "Post-Macro
Drift / Volatility Regime" (VIX / T10Y2Y regimes). Strict point in time on publication dates, no network during
backtests, walk-forward + FTMO costs. No earlier study read FRED series (grep of research/ on 2026-12-19); earlier
regime filters were built from prices only.

## Data
- OpenBB 5.0.0 with openbb-fred 2.0.0, in its own venv `C:/Users/sasha/openbb-env` (Python 3.12), not in the
  backend image nor in trading-env. FRED_API_KEY appended to the root `.env` (ignored by git, `*.env`), as the
  prompt asked; never in code or commits.
- `backend/data/fetch_macro_openbb.py`: values through OpenBB (`obb.fred.economy.fred_series`); OpenBB drops
  FRED's real-time fields, so the first release of each observation and its date come from ALFRED (same API, same
  key). Each row keeps the FIRST published value, never a later revision. Cached CSVs, ignored by git.
- `available_at_server` (server clock = New York + 7 h, the bars' clock): CPI and NFP at 08:30 New York on their
  release day; daily series at 00:00 New York the day after their release day (FRED gives dates, not times, so a
  rate published on day D is used from D+1). DTWEXBGS comes weekly (median lag 5 days); VIXCLS a few times late.
- Rust (`rust/src/macro_data.rs`): loads `/backtest-data/macro/*.csv` once, for MACRO_* rules only; a value is
  known at bar time t when its publication is <= t and every earlier observation's is too.

## Rules (fixed now, one setting each, no sweep)
Code: `rust/src/strategies/research/macro_rules.rs`, run through the research-rule adapter like the PROP_* rules
(entry at the next bar's open with spread, slippage and commission; the rule's own exit; P3 cost gate).

**MACRO_RATE_DOLLAR**. Each weekday, at the first M15 bar from 10:00 New York (before 16:00):
- regime +1 when the 10-year yield (DGS10) AND the broad dollar (DTWEXBGS) are both above their value 20 releases
  earlier, -1 when both are below, 0 otherwise or when the last VIX is above 30;
- side = regime x the symbol's sign: -1 (falls when US yields and the dollar rise) for EURUSD, GBPUSD, AUDUSD,
  NZDUSD, XAUUSD, XAGUSD, US30, US100, US500, BTCUSD, USOIL, UKOIL; +1 for USDJPY, USDCAD, USDCHF and the yen
  crosses EURJPY, GBPJPY, AUDJPY (the yen weakens with US yields);
- entry when the side is not 0; stop 3 daily ATR(14) from the last close, no target (20 R placeholder);
- exit at the next 10:00 decision whose side differs (0 or the other way); after a stop, back in at the next
  decision if the side still holds.

**MACRO_RELEASE_DRIFT**. On each CPI (CPIAUCSL) and NFP (PAYEMS) first release, 08:30 New York:
- reaction = close of the 08:45 bar minus open of the 08:30 bar (both bars and the 09:00 bar must exist);
- regime from the last VIX and T10Y2Y known at 09:00: VIX <= 20 and curve >= 0 -> follow the reaction; VIX > 20
  and curve < 0 -> fade it; mixed -> no trade;
- entry at the 09:00 New York bar; stop 1 daily ATR(14) from the 08:45 close; out at 16:00 New York; no target.

## Symbols (36 pairs)
The 18 of the nightly validation: EURUSD, GBPUSD, USDJPY, EURJPY, GBPJPY, XAUUSD, XAGUSD, US30.cash, US100.cash,
AUDUSD, NZDUSD, US500.cash, USDCAD, USDCHF, AUDJPY, BTCUSD, USOIL.cash, UKOIL.cash; FTMO M1 bars of
backtest-data/m1 (2020 on, UKOIL and BTCUSD 2021-09), every timeframe built from them; bars before 2026-11-07
(the forward period stays unseen).

## How it runs
`botcore validate <rule> <symbol> 59061 /backtest-data /app`: N = `validation_trials()` of today (59 025) + these
36. Isolated container (`--network none`, `USE_REAL_MT5=false`, memory capped), Linux botcore built from the
commit that adds this plan, never deployed. RESEARCH_TRIALS in validator.py += 36 (33 399 -> 33 435). Check that
the build changes nothing else: PROP_IBS EURJPY at N 58 809 must equal the 2026-12-18 output.

## Pass rule
The validator's approval, unchanged: the 12 backtest criteria of `StrategyValidator.validate` (Rust `validate`),
which includes its walk-forward (>= 50 % of >= 12 windows, p < 0.05), DSR at N 59 061, FTMO at 1/0.5/0.25 %.
Criterion 13 (forward SPRT) cannot apply: these rules never ran in paper. Results read once; no rule, setting or
symbol changed after them.

Reported, never used for the verdict (`read_results.py`): trades, win rate, R a trade and its t over the period,
and the same split at 2024-10-17 (first 70 % of the period = in sample, the rest = out of sample).

## Known limits
- DGS10 is the nominal 10-year yield; the real yield (DFII10) is not in the prompt's list and is not used.
- Daily data are used one day late on purpose (dates without times); this costs edge, never adds look-ahead.
- Shuffled prices (criterion 12, candidates only) shuffle the bars but keep the real macro series.
- Live refuses time exits and has no rule exit: an approved pair would still need live support, the owner's call.

# 7 prop-study rules on the 11 FTMO symbols they never ran on: pre-registration (2026-12-18)

Written and committed before any result below was read.

## Request
Owner, 2026-12-18, after the read-only answer to the "3 missions + sweep" prompt (vault
`Mega-prompt-diagnostic-13-criteres-2026-12-18.md`): "Oui, les 77 paires". The only untested cell found: the
prop-firm study's rules ran on 7 HistData symbols only (EURUSD, GBPUSD, USDJPY, GBPJPY, XAUUSD, US100, US500).
No sweep: one setting per rule, the 13 checks unchanged (owner, 2026-12-17: "Oui, on garde").

## Rules and settings (fixed 2026-11-08, before the study's first run)
`research/prop_strategies/analysis.py` DEFAULTS, "published or customary settings, chosen before any run", as
the bot already runs them in paper (`PROP_*`, `research_rules_strategy.py`) and in Rust
(`rust/src/strategies/research/`, cc18e4c: signals identical to the Python research code).

| Name | Setting | Exit |
|---|---|---|
| PROP_TURTLE_SOUP | previous day's high/low broken 03:00-06:00 New York, close back inside: fade; stop at the session extreme | 2 R, or 22:45 server |
| PROP_ASIAN_BREAKOUT | range 03:00-08:00 server, first close beyond it before 15:00, stop at the far side | 2 R, or 22:45 server |
| PROP_NR7 | day after the narrowest of 7 daily ranges: stop orders at yesterday's high/low from 01:00 server, stop at the far side | 22:45 server |
| PROP_DONCHIAN | H4 close beyond the 20-bar channel, stop 2 ATR(20) | H4 close beyond the 10-bar channel |
| PROP_RSI2 | daily RSI(2) < 10 above SMA200 (long), > 90 below it (short), stop 3 ATR(14) | close beyond SMA5, or 10 days |
| PROP_IBS | daily IBS < 0.2, long only, stop 2 ATR(14) | 96 M15 bars (next close) |
| PROP_TTM_SQUEEZE | H1 Bollinger (20, 2) leaving the Keltner channel (1.5 ATR20), side of the momentum, stop 2.5 ATR(14) | momentum changes sign |

## Symbols (77 pairs)
EURJPY, XAGUSD, US30.cash, USOIL.cash, UKOIL.cash, BTCUSD, AUDUSD, USDCAD, USDCHF, NZDUSD, AUDJPY, each with
the 7 rules. FTMO M1 bars of backtest-data/m1 (MT5, 2020 on), every timeframe built from them, as the nightly
validation.

## How it runs
`botcore validate <rule> <symbol> 58809 /backtest-data /app`: N = `validation_trials()` of today (58 732) + these
77. Isolated container (`--network none`, `USE_REAL_MT5=false`, memory capped), Linux botcore built from the
commit that adds this plan, never deployed. RESEARCH_TRIALS in validator.py += 77 (33 106 -> 33 183).

One change to the simulator, for research rules only: the rule's own exit (donchian, rsi2, ttm_squeeze) closes the
position at the close of the M15 bar after which paper's `exit_due` says so (`Strategy::rule_exit`, default none,
so every bot strategy simulates as before). Without it these three would run to their stop or the 20 R placeholder
target, which is not the rule. The Python validator has no such exit; no research rule is in the nightly list, so
the nightly Python check is not affected. Everything else is the paper adapter as it is: entry at the next bar's
open with spread, slippage and commission; a stop order filled inside a bar (nr7) is taken at market one bar
late; 20 R target when the rule has none; cost gate P3 (costs over 15 % of the stop refused).

Disclosed: one pair (PROP_IBS EURJPY) was run with the deployed botcore at about 17:17 UTC to time a pair
(167 s, 157 MB); its output was not read before this commit. IBS has no own exit, so the planned run must give the
same result: that is the check that the new build changed nothing else.

## Pass rule
The validator's approval, unchanged: the 12 backtest criteria of `StrategyValidator.validate` (Rust `validate`),
DSR at N 58 809. Criterion 13 (forward SPRT on paper's solo trades since 2026-11-07): paper has run these rules on
the 18 symbols since 2026-11-15; reported, not needed to call a pair "backtest-approved". Results read once; no
rule, setting or symbol changed after them.

Reported, never used for the verdict: trades, win rate, R a trade and its t, profit factor, and the mission-3 rule
of the prompt (last 30 % of each pair's trades: >= 80 trades, PF >= 1.25, annual Sharpe > 0.8, max DD < 5 % at
0.5 % risk), with the Monte Carlo of the same day: 0.27-0.40 % of zero-edge settings pass it at 0.1 R cost.

## Known limits
- Live refuses time exits (2026-12-01) and has no rule exit: an approved pair would still need live support for
  its exit, the owner's decision.
- UKOIL.cash and BTCUSD M1 start 2021-09; UKOIL's spread table is FTMO's, measured 2026-12-18.

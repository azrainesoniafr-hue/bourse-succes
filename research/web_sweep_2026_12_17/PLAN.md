# Web sweep 2026-12-17: pre-registration

Written and committed before any rule below was simulated.

## Request
Owner, 2026-12-17: "continue jusqu'à trouver la meilleure stratégie, cherche sur tout internet et ne t'arrête que quand
tu as fini". The checks stay as they are (owner, same day: "Oui, on garde"). New strategies are written in Rust
(owner's standing rule, same day).

## The bar
`deflated_sharpe` of the validator at N = 58 726 trials: t ~6 on ONE symbol (300 trades: +0.34 R net a trade at
sd 1 R; 1 000: +0.19; 2 000: +0.13). Over the FTMO history (2020, or 2021-09 for US100/US500/UKOIL/BTC) that is an
annual Sharpe of ~2.5-2.9 net on one instrument. For a rule trading once a day (~250 trades a year), the per-trade
Sharpe must be ~0.15-0.19.

## Arithmetic filter (no simulation, so no trial spent)
A lead is simulated only if its own published evidence could reach the bar: many trades a year on one symbol and a
claimed net annual Sharpe near 3 or more, on years its authors did not see. Leads found on 2026-12-17 and left out:

| Lead (source) | Why left out |
|---|---|
| NQ noise-area breakout (ripbacktest, its only survivor of 211 variants) | already tested here 2026-11-09: +0.029 R, p 0.21 |
| NQ intraday volatility breakout (PropQuantX on X) | author's own Sharpe 1.12 over 8.5 years: t ~3.3 at face value; same family as the noise area |
| NQ Williams %R(4) swing (PropQuantX on X) | ~20 trades a year: 150 trades would need +0.5 R each |
| NQ setup, indicatoredge | OOS Sharpe 1.43 on 83 trades in 7.9 years |
| Gold "Forecast-to-Fill" (arXiv 2511.08571) | daily, benchmark-neutral, vol < 1 %, 0.7 bp cost; FTMO's spread is 1-2 bp a side |
| Gold vendor signal (quantumsignals) | 12-month Sharpe 1.60, vendor's own, re-run after a fix |
| MNQ OHLCV signals (Mesfin 2026, arXiv 2605.04004) | the paper itself finds the gross edge below costs |
| Crypto quarter-hour effect (arXiv 2607.09426) | the authors say the predictable part is small next to costs |
| FX time of day, fixes (Breedon-Ranaldo; Krohn-Mueller-Whelan) | tested 2026-11-08: ~1 bp edge vs ~1 bp cost |
| Bitcoin calendar / overnight (Baur 2019; NYDIG; Quantpedia) | no persistent pattern (Baur); per-trade Sharpe far below 0.15 |
| Macro surprise drift FX (Chaboud; Kurov) | reaction within minutes; pre-release drift needs the surprise's sign |
| Policy-rate expectation FX (Borisenko-Pozdeev) | 10-day holding across currencies: too few trades per pair |
| TSMOM, commodity seasonality (Quantpedia) | TSMOM tested 2026-11-07; seasonality Sharpe 0.55, monthly |
| Cross-market intraday momentum (US close to next day's foreign open) | needs foreign indices outside the 18 symbols |
| Intraday momentum on US500, US100, gold (Gao; Baltussen) | tested 2026-11-08: gone even before costs |

## What is simulated: intraday momentum where it was never tested here
Wen, Indriawan, Lien, Xu, "Intraday momentum and return predictability: evidence from the crude oil market",
Economic Modelling 95 (2021) 374-384, and "Intraday return predictability in the crude oil market: the role of EIA
inventory announcements", The Energy Journal 44(5) (2023): the first half-hour return predicts the last half-hour
return of the crude oil session; in the 2023 paper this holds on days without the EIA report, whose Wednesday
release changes the pattern (working paper: Sharpe 9.28 for the first half-hour signal on non-announcement days).
The same family (Gao et al. 2018, Baltussen et al. 2021) covers commodities and crypto. Oil, silver and bitcoin were
never tested here. FTMO years 2020-2026 come after both papers' samples.

One Rust strategy, `INTRADAY_MOMENTUM` (rust/src/strategies/intraday_momentum.rs), the server clock being New York
+ 7 h. Prices are bar closes; the bar stamped hh:mm closes at hh:mm + 15.

| Pair | First half-hour return r1 | Signal (bar close) | Exit (time) |
|---|---|---|---|
| USOIL.cash, UKOIL.cash (rule A) | close at 16:30 today / close at 21:30 the previous trading day - 1 (09:30 / 14:30 ET) | 21:00 (14:00 ET) | 21:30 (14:30 ET) |
| USOIL.cash, UKOIL.cash (rule B, 2023 paper) | as A, no trade on Wednesdays (server day) | | |
| XAGUSD | close at 16:00 / close at 20:30 the previous trading day - 1 (09:00 / 13:30 ET, COMEX) | 20:00 (13:00 ET) | 20:30 |
| BTCUSD | close at 00:30 UTC / close at 00:00 UTC of the same UTC day - 1 | 23:30 UTC | 24:00 UTC |

- Side: buy when r1 > 0, sell when r1 < 0, nothing when 0 or a price is missing. One trade a day at most.
- Entry by the validator's simulator: the next bar's open, with its spread, slippage and commission.
- Stop: 3 x ATR(14) of M15 from the signal bar's close; target 10 x ATR(14): the time exit closes nearly every trade,
  the stop only bounds the risk the live sizing needs.
- Confidence 60. No other filter, no parameter searched: 6 trials (A x 2, B x 2, silver, bitcoin), added to
  `RESEARCH_TRIALS` in validator.py.

## Pass rule
The validator's approval, unchanged: the 12 backtest criteria of `StrategyValidator.validate` run by
`botcore validate INTRADAY_MOMENTUM <symbol> <N>` with N = today's `validation_trials()` + 6, on the FTMO M1 bars
in backtest-data/m1. Criterion 13 (forward) needs paper trades that do not exist yet. Results are read once; no rule
is changed after them.

## Known limits
- Live refuses time-exit signals (2026-12-01): an approved pair would still need live support for its exit, the
  owner's decision.
- r1 includes the overnight move for oil and silver, as Gao et al. define it; the papers' exact window may differ.

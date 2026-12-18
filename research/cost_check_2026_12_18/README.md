# Are the bot's spreads and commissions right? (owner, 2026-12-18)

Owner: "are the commissions and spreads the right values? Spreads change during the day, lower by day than at night,
so we could be in profit after all."

## 1. FTMO's real costs, read from MT5 (read only, `read_spreads.py`, Python311 -I)

Ticks of 2026-11-20 to 2026-12-18 on the 18 live symbols: the spread of the first tick of each minute (what an entry
at a bar open pays), mean by server hour (`ftmo_ticks_by_hour.json`). Commissions from the account's deals.

| Symbol | Bot's model | FTMO, hours 1-23 (min / median / max) | Real / model |
|---|---|---|---|
| EURUSD | 0.3 pip | 0.07 / 0.10 / 0.32 pip | 0.32 |
| GBPUSD | 0.5 pip | 0.37 / 0.41 / 0.87 | 0.83 |
| USDJPY | 0.42 pip | 0.37 / 0.44 / 0.77 | 1.07 |
| GBPJPY | 1.9 pip | 1.88 / 2.04 / 3.0 | 1.07 |
| XAUUSD | 0.45 $ | 0.43 / 0.45 / 0.53 | 1.00 |
| US100.cash | 1.7 pt | 1.45 / 1.80 / 2.03 | 1.06 |
| BTCUSD | 10.5 $ | 1.20 / 1.36 / 1.64 | 0.13 |
| oil, other forex, other indices | | | 0.76-1.12 |

- Hour 0 (rollover): 10-15 times the day's spread on forex; the model already charges it (its table is the larger
  of a flat figure and FTMO's hourly mean, so it never credits an hour cheaper than the flat figure).
- Commissions, round trip a lot: forex 5 $ (model 6), gold 6 $ (6), oil 0 $ (model 6), indices 0 (0), BTC 0.065 % (same).
- Slippage: no real figure. The 24 live trades in `executed_trades` have no fill price stored (fill_price 0).
- Older years (MT5 bar spreads, each bar's lowest): gold, silver, indices and oil were 3-4 times cheaper in points in
  2021-2023 than today; forex bars show spreads 5-10 times larger in 2020-2021. The scenarios below use today's ticks
  for every year.

## 2. The 396 pairs revalidated under three costs

Copy of botcore (d6f667d + 1e36d77) with three environment switches (`costs_knobs.patch`, never deployed), whole
validation `botcore validate NAME SYMBOL 58732`, nothing written to Mongo (`run.sh`, `summary.py`, 2 s a pair):
- base: the bot's costs as they are;
- real: FTMO's measured spread by hour (`spread_real.json`), real commissions, **no slippage** (favourable);
- zero: no spread, no slippage, no commission.

| Costs | Pairs >= 30 trades | Trades | Mean R a trade | Pairs > 0 | t >= 2 | Max t | Max DSR | Approved |
|---|---|---|---|---|---|---|---|---|
| base | 234 | 136 391 | -0.100 | 34 | 1 | 2.06 | 0.026 | 0 |
| real | 259 | 176 478 | -0.088 | 45 | 1 | 2.08 | 0.028 | 0 |
| zero | 271 | 229 816 | -0.008 | 115 | 4 | 2.95 | 0.046 | 0 |

More trades at lower cost: the validator's cost gate (cost <= 15 % of the stop) lets tighter stops through.
Best at real costs: EMA_PULLBACK XAUUSD (80 trades, +0.39 R, t 2.08, unchanged), SMC_ICT_LIQUIDITY US100.cash
(1 530 trades, +0.078 R, t 1.88; +0.128 R and t 2.95 with no cost at all). DSR bar at N 58 732: t ~5.9.

## Reading

- The owner is right that the model overcharges some costs (EURUSD spread x3, BTC spread x8, oil commission) and
  never credits the cheaper hours. Corrected, the average trade gains +0.012 R: -0.100 -> -0.088 R.
- With no cost at all the 271 pairs average -0.008 R a trade: the entries have no edge before costs. Costs turn
  zero into a loss; they are not what hides a profit. No pair passes in any scenario.

Nothing in the bot changed, no strategy file touched, no trial added (same strategies and settings, costs only).

## 3. The bot's own validation after 4a403e1 was installed (2026-12-18 16:41 UTC)

Owner: "installe tout et test avec les nouvelles valeurs". botcore 233f15ca installed (copy + rename in the container,
error paths exit 1), backend restarted 16:40 UTC (live left stopped, Telegram warned), `POST /api/strategy-validation/run`
on the 396 pairs, 16:41-16:48 UTC, 0 errors. `compare_installed.py` (Mongo dumps not kept in the repo),
output `installed_run.txt`. night = the 02:00 UTC run (new hourly JSON, old binary: almost base).

| Run | Pairs >= 30 trades | Trades | Mean R a trade | Pairs > 0 | t >= 2 | Max t | Approved |
|---|---|---|---|---|---|---|---|
| base (old costs) | 234 | 136 391 | -0.100 | 34 | 1 | 2.06 | 0 |
| night | 237 | 140 097 | -0.101 | 36 | 1 | 2.06 | 0 |
| **new costs (installed)** | 249 | 147 547 | **-0.099** | 41 | 1 | 2.06 | 0 |
| real, no slippage | 259 | 176 478 | -0.088 | 45 | 1 | 2.08 | 0 |
| zero cost | 271 | 229 816 | -0.008 | 115 | 4 | 2.95 | 0 |

- On the same 234 pairs the mean R per pair goes -0.116 -> -0.109 (better on 134, worse on 88). By symbol: UKOIL
  -0.245 -> -0.153, USOIL -0.153 -> -0.123, EURUSD -0.120 -> -0.096, GBPUSD -0.117 -> -0.103; USDCHF -0.164 -> -0.183
  and BTC -0.094 -> -0.101 lose.
- Why so little: the cost gate (costs <= 15 % of the stop) now admits more tight-stop trades (BTC ORB 198 -> 294,
  USDCHF TREND_RSI_PULLBACK 715 -> 1 056), and those lose more. Slippage, kept as before, is the rest of the gap to
  the "real" run (-0.088).
- Best pair unchanged: EMA_PULLBACK XAUUSD (80 trades, +0.39 R, t 2.06). Biggest gain: TJR_STRATEGY USOIL.cash
  48 trades +0.02 R -> 80 trades +0.26 R, t 1.41. DSR bar t ~5.9: nothing near it, 0 approved.

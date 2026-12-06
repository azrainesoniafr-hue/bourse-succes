# Strategies found on X, Reddit and YouTube (2026-12-06) — pre-registration

Owner's request (2026-12-06): search many strategies on X, Reddit and YouTube, test them on all symbols,
say on which symbol each one is profitable; other markets allowed when a source says a rule only works on
one kind of market. Then explain, from what those sources say, why the bot does not make money.

This file is written before any result is read. Rules are taken as published (their own parameters, no
search). Nothing here touches a bot strategy file, the validator, paper or live.

## Fixed method (decided before running)

- **Data:** FTMO M1 bars read from MT5 (`backtest-data/m1`, 2020-01-02 to 2026-11-06, server clock = New York
  + 7 h), resampled to M15 by `build_m15.py` into `research/prop_strategies/data/<SYM>_M15F.npz`. All 18 FTMO
  symbols of the bot. Same close as the existing FTMO M15 files on their overlap (checked on XAUUSD: median
  difference 0).
- **Engine:** `research/prop_strategies/engine.py` unchanged: signal on a closed bar, entry at the next open,
  hourly FTMO spread, the bot's slippage and commission, swap scaled by price, stop first when stop and target
  share a bar, news block (08:30 / 10:00 New York, FOMC 14:00).
- **Periods:** A = 2020-01-02 to 2023-06-30, B = 2023-07-01 to 2026-11-06. Both are read; no rule is changed
  after reading A.
- **Per rule × symbol, "profitable on this symbol" means all of:**
  1. at least 100 trades over 2020-2026 (30 for rules that trade less than once a week by design);
  2. mean R per trade > 0 after all costs, and > 0 in A and in B separately;
  3. one-sided p-value of the mean R (t-test) below 0.05 / N after Holm over every rule × symbol pair tested
     in this study (N counted at the end, all pairs, including the ones that do not trade);
  4. still > 0 with spread and slippage doubled.
  Pairs that meet 1, 2 and 4 but not 3 are reported as "positive, not proven" — never as profitable.
- **Reported for each pair:** trades, win rate, mean R, t, R per month, mean R in A and B, mean R with costs
  x2, and for the profitable ones an FTMO-style account at 0.5 % and 1 % risk (monthly return, worst month).
- **Other markets:** only when a source names a market our 18 symbols do not cover, with daily data from
  `yfinance` in `~/trading-env` (no cost model better than a fixed 0.05 % per side; stated as such).

## Rules (exact code in `social.py`, look-ahead check passed on all 9 before any result)

Sources read on 2026-12-06 with Agent-Reach: 30 Reddit searches/threads, 6 X searches, 4 YouTube searches
(YouTube subtitles rate-limited, retried once later). Only rules with a precise entry and exit were kept, and
only ones not already tested in this repo (see the list below).

| # | Name | Source | Rule as fixed here |
|---|---|---|---|
| R1 | FRIDAY_RUSH | Reddit r/Daytrading, comment "Friday gold rush: buy on Thursday, sell on Friday shortly before weekend" | long Thursday 15:00 NY, out Friday 15:00 NY, safety stop 3 daily ATR |
| R2 | OPEN_830 | X @TritonTrades 2026-12-05 (edgeful, NQ): "84 % retraces to the 8:30 open before the close" | at 09:30 NY toward the 08:30 open, target it, stop same distance, out 15:45; skip gaps < 0.1 ATR |
| R3 | TURTLE | Reddit "Simplest strategy that has worked": Turtle "might still be valid in some crypto" | 20-day breakout stop order, exit 10-day opposite breakout, stop 2 N (ATR 20) |
| R4 | ORB15_RANGE | Reddit person-person12 2026-10-22, NQ 15-min ORB (+316 % 2022-26) | range 09:30-09:45 NY, first M15 close beyond before 12:00, stop other side, target 1 range, out 15:45 |
| R5a/b | GOTOBI_6 / GOTOBI_8 | Reddit yuravest 2026-08-14 (Ito & Yamada) | gotobi days, long at 06:00 / 08:00 Tokyo, out 09:45 Tokyo (before the fix), stop 0.5 daily ATR |
| R6 | MONDAY_GAP | Reddit GetEdgeful: "Monday opens below Friday close, retouches it 77 %" (NQ) | Monday 09:30 NY below Friday 16:00 NY price: long, target that price, stop same distance, out 15:45 |
| R7 | RSI2_ADX2 | Reddit draderdim 2025-06-28, BTC daily, long only | close > SMA 50, > EMA 7, RSI(2) > ADX(2); exit RSI(2) < ADX(2); safety stop 3 daily ATR |
| R8 | SUNDAY_THURSDAY | Reddit r/Bitcoin 2025-09-13 "Sunday best day to buy, Thursday to sell" | long first bar of Sunday (Monday if closed), out first bar of Friday, safety stop 3 daily ATR |

Each rule runs on all 18 symbols: 9 × 18 = 162 pairs, Holm over 162 (plus the other-market tests below).

**Other markets (pre-registered):** the three crypto claims (R3 Turtle "crypto", R7 "BTC and ETH", R8 "Bitcoin")
also run on ETH-USD daily from yfinance (2018-2026, 0.10 % per side fixed cost, daily bars only, so R8 enters at
Sunday's open and leaves at Friday's open, R7 and R3 on daily closes). Same verdict rules; +3 to the Holm count.

**Not retested (already rejected in this repo, see memory/vault):** ORB 5 and 30 min, London breakout, Asian
range, liquidity sweep, turtle soup, FVG, Silver Bullet, ICT killzones, SMC, VWAP, RSI(2) and IBS on indices,
overnight hold, turn of month, gap fill every day (person-person12 found -30 % on SPY/QQQ), last-hour momentum,
EMA crosses, Ichimoku, Donchian on 7 symbols, carry (Carver), MQL5 gold 18:00 NY.

**Not codable from what was published:** the BTC trend system (+785 R, rules hidden), the eight-module
XAUUSD portfolio (no rules), the "one system" of the 5-gold-strategies post (removed), the crude-oil RSI
divergence (needs ProRealCode's private indicator), every "AI bot" post on X (screenshots, no rules).

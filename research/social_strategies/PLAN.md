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

## Results (run once, 2026-12-06, after commit 6a7ea62; verdicts in `results/verdicts.csv`)

**0 of 165 pairs profitable.** Holm's first threshold is p 0.0003 (t about 3.4); the best p anywhere is 0.029.
9 pairs are "positive, not proven" (>= minimum trades, > 0 in both halves and at double costs):

| Rule | Symbol | Trades | R/trade | t | 2020-06/2023 | 07/2023-2026 | Costs x2 |
|---|---|---|---|---|---|---|---|
| TURTLE | ETH-USD (D1, yfinance) | 89 | +0.793 | 1.92 | +1.160 | +0.225 | +0.762 |
| RSI2_ADX2 | ETH-USD (D1, yfinance) | 299 | +0.057 | 1.81 | +0.067 | +0.042 | +0.042 |
| SUNDAY_THURSDAY | US100 | 260 | +0.040 | 1.52 | +0.014 | +0.053 | +0.037 |
| MONDAY_GAP | AUDJPY | 137 | +0.086 | 1.52 | +0.157 | +0.021 | +0.025 |
| SUNDAY_THURSDAY | USDJPY | 353 | +0.033 | 1.40 | +0.042 | +0.024 | +0.009 |
| RSI2_ADX2 | BTCUSD | 165 | +0.061 | 1.33 | +0.040 | +0.069 | +0.058 |
| ORB15_RANGE | US100 | 647 | +0.031 | 1.03 | +0.034 | +0.029 | +0.003 |
| SUNDAY_THURSDAY | BTCUSD | 267 | +0.024 | 0.74 | +0.013 | +0.029 | +0.021 |
| TURTLE | XAGUSD | 77 | +0.068 | 0.34 | +0.124 | +0.013 | +0.026 |

(For ETH the A/B columns are 2018-06/2023 and 07/2023-2026.) All of them are long-only or long-biased rules on
markets that rose over the window (ETH, BTC, US100, yen crosses): with t under 2, market drift explains them as
well as any edge. Their claimed markets: Turtle "crypto" and RSI2_ADX2 "BTC/ETH" do lean positive on crypto
only, which matches the claim's direction, but nowhere near proof.

Per rule:
- **FRIDAY_RUSH:** gold +0.006 R (t 0.41), 0 for the claim; negative on 16 of 18 symbols.
- **OPEN_830:** the statistic is TRUE on FTMO bars (US100: 82.4 % back to the 08:30 open when below, 79.7 %
  when above; US500 82.6 / 78.7 %; US30 83.0 / 81.3 %), yet the trade loses on all 18 symbols (US100 -0.052 R,
  US30 -0.097 R): when price first runs the other way it hits a stop of the same size before coming back.
- **TURTLE:** negative on 14 of 18 FTMO symbols, BTCUSD +0.139 R (t 0.63), ETH +0.793 R (t 1.92).
- **ORB15_RANGE:** negative on 17 of 18 (US30 at 0.000); US100 +0.031 R (t 1.03, 0.003 R with costs x2). The +316 % in the
  post (2022-2026) does not show on FTMO US100 2021-09/2026-11.
- **GOTOBI_6 / GOTOBI_8:** USDJPY -0.038 / -0.003 R; negative on all 17 symbols traded (the post's own out-of-sample
  also rejected it).
- **MONDAY_GAP:** 15 of 18 negative; US100 +0.064 (t 0.72), US500 +0.105 (t 1.26) but negative in 2021-2023.
- **RSI2_ADX2:** negative on 13 of 18; positive only on BTC, ETH, gold, US100, yen pairs (drift markets).
- **SUNDAY_THURSDAY:** near zero everywhere (9 of 18 negative, best t 1.52).

Artifacts noted, verdicts unchanged: GOTOBI on XAGUSD/USOIL enters in the 23:00-01:00 server window where these
markets are closed or at rollover spread (win rate 11-19 %); UKOIL has no bar then (0 trades). US100/US500/UKOIL/
BTCUSD FTMO M1 start in 2021-09, so their period A is shorter.

YouTube subtitles were rate-limited twice (Agent-Reach paused the channel for an hour): no rule came from YouTube;
the video titles found ("I backtested the 100 most-viewed strategies", "10 viral strategies, only 1 made money on
every market") were not read.

## Why the bot does not make money: what the sources say, checked against our own numbers

| What X / Reddit say | Source | The bot's own measure (memory / vault) |
|---|---|---|
| Costs decide more than the signal; frequency multiplies them | r/algotrading "100+ strategies, 700 versions" (ML edge 13.2 %/yr gross, 2.4 % at 10 bp); "commission bill bigger than the account" (MNQ +65 % gross, -26 % net); FX system "edge real, commission kills it" | entries are worth about +0.02 R before costs, costs about 0.11 R of the stop (2026-11-14); 235 000 validated trades -0.142 R, the same trades at random weeks -0.136 R (2026-11-30) |
| Raw ICT/SMC rules have no edge; the "edge" is discretion | r/InnerCircleTraders, 5 ICT concepts coded: 2 of 20 green after fees; "12 famous strategies" all lose after costs on BTC/ETH | SMC_ICT_BEST -0.2 R/trade on 14 964 trades, 14 of 14 half-years negative; 476 real FTMO trades from the MT5 journals -0.154 R |
| A high hit rate is not an edge | X @TritonTrades 84 %; r/FuturesTrading gap fill 77 %; SPY/QQQ gap-down buys -30 % in 10 years | OPEN_830: the 82 % is real on FTMO bars, the trade still loses on 18 of 18 symbols (this study) |
| Results depend on the years picked | NQ 15-min ORB -99 % 2016-2020, +316 % 2022-2026; gold algo "works" only in the 2022-26 uptrend | SMC_ICT_BEST's +115 % was tuned 9 times on Jul-Dec 2025; London breakout gold +3 639 $ on 2026, -2 000 $ on 2020-2023 |
| Many tries → some look good by luck | X @Ryomenex "1 000 strategies, 50 pass, 49 are luck"; X @pyquantnews 355 strategies, OOS Sharpe -33 % (mean) | 31 650 trials counted: a strategy now needs t about 5.8 to pass; best of 396 pairs t 2.28 |
| Long-only results are often market drift | r/algotrading "my best algo has been buy and hold"; "SPY dip rule" edge 84 % overnight | long gold + indices without filter is the best "rule" since 2013 (Sharpe 0.56) = drift; this study's 9 "positive" pairs are all on rising markets |
| Live loses what the backtest assumed (fills, latency, manual meddling) | "the signal was right, the fill killed it"; "backtest clean, live bled" | paper entered ~25 s after live; JUAN live winners closed by hand from MT5 mobile (~530 $ missed); restarts stop live |
| "AI bots" on X are screenshots, not evidence | X Grok/Claude bot posts ($120 → $3 958, 102 of 103 trades won) | none gives a rule; ignore |

What the same sources say does survive for retail: carry as a diversified basket (not single FX pairs), buy and
hold / index drift, slow trend on crypto, and edges in small illiquid markets that do not scale. None of these is
an intraday rule on FTMO CFDs.

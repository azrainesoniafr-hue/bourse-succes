# Edge campaign, family 1: daily trend following, multi-asset: pre-registration (2026-12-23)

Status: ACCEPTED as proposed (owner, 2026-12-23, commit a9184ca). Nothing below changed; the last section, added with the
code and before any bar was read, says how the code reads what the plan left open. Families 2 to 4 wait for the owner's word.

## Request
Owner, 2026-12-23: one simple standard model (Donchian D1 or TSMOM 20-60 days, ATR volatility sizing, nothing specific to a
symbol) on a diversified FTMO universe, real costs measured first, plan committed before any data is read, one pass,
gross and net, then the validator's 13 criteria unchanged. No real gross edge = rejected for good, nothing optimised.

## What this project already knows (disclosed, none of it chosen again)
- 2026-11-07, D1 2013-2026, about 9 instruments: trend alone Sharpe 0.18, TSMOM 12 months 0.16, net. Rejected.
- 2026-12-06, Turtle 20/10 on the 18 bot symbols: negative on 14. Donchian 20/10 on H4 and TREND_BREAKOUT_D1 (20 days +
  SMA200): negative on average. 55-day channels were only run on H1 and H4 bars.
- So the new question is breadth: 47 instruments in 6 classes. 16 were in earlier trend tests (15 bot symbols and
  ETH); 31 never were: 7 indices were read once, for IBS, and 24 instruments were never read at all.

## Universe: 47 instruments, by FTMO's own folders, none picked or dropped on a result
| Class | Instruments |
|---|---|
| FX (7) | the USD majors: EURUSD, GBPUSD, AUDUSD, NZDUSD, USDCAD, USDCHF, USDJPY |
| Indices (13) | US30, US100, US500, US2000, GER40, UK100, FRA40, EU50, SPN35, N25, JP225, AUS200, HK50 |
| Metals (5) | XAUUSD, XAGUSD, XPTUSD, XPDUSD, XCUUSD |
| Energy (4) | USOIL, UKOIL, NATGAS, HEATOIL |
| Agriculture (7) | COCOA, COFFEE, CORN, SOYBEAN, WHEAT, COTTON, SUGAR |
| Crypto (11) | FTMO's folder "Crypto I": BTC, ETH, LTC, XRP, ADA, DASH, DOT, BCH, SOL, AVA, ETC |

Left out: FX crosses and metals in EUR or AUD (made of the ones above), exotics, DXY, "Crypto II", stocks (family 2).
FTMO lists the coins that survived: crypto results lean favourable, and are shown apart.

## Rule: Turtle System 2, the 1983 Turtles' slow system (one setting)
- D1 bars, server clock, 2018-01-01 to 2026-12-22. Dropped everywhere: Saturday and Sunday bars, bars without a range.
- Flat, at a close above the highest high of the 55 previous days: buy the next open. Below the lowest low: sell it.
- Out at the next open after a close beyond the 20-day extreme the other way.
- Protective stop 2 ATR(20) (Wilder, known at the signal) from the entry, filled at the stop, or at the open if worse.
- One position per instrument, long and short, no pyramiding, no filter. No entry when the next bar is more than 5
  calendar days away. Trades still open at the end are closed at the last close.
- 1 R = 2 ATR(20): every trade risks the same amount, which is the ATR sizing.

Why this one: the published setting that trades least, so the one costs hurt least per trade, and one this project never
ran on daily bars. No other lookback, exit, stop, side or subset is run, whatever the result.

## Portfolio
Weekly P&L in R, open trades marked at the week's last close. Each class = mean of its instruments with enough bars (75);
portfolio = mean of the classes present. 13 indices or 11 coins therefore weigh as much as 4 energies.

## Costs: measured 2026-12-23 (`measure_costs.py`, 14 days of ticks, and FTMO's official table for commissions and swaps)
- Spread: once per round trip, the mean of the day's first 15 minutes (orders go at the daily open).
- Slippage: the whole-day median spread, per round trip. An assumption: this account has no usable fill record.
- Commission: FTMO's table. Forex 5 $ a lot, metals and HEATOIL, NATGAS 0.0014 %, crypto 0.065 %, indices, oil, agriculture 0.
- Swap: every calendar night. The table's long and short are split into a markup, constant in % of the price, and a carry,
  which follows the policy-rate gap of the time (`config/policy_rates.csv`), as the bot's `swap_amount` does. Crypto:
  30 % a year on both sides.
- Spreads in % of the price, constant over the years.

In basis points of the price (1 bp = 0.01 %); swap in % of the price a year, minus = paid.

| Class | Instrument | Spread, first 15 min | Slippage (day median) | Commission | Swap long | Swap short |
|---|---|---|---|---|---|---|
| FX | EURUSD | 3.0 | 0.1 | 0.5 | -2.7 | +0.1 |
| FX | GBPUSD | 8.8 | 0.2 | 0.4 | -1.5 | -1.3 |
| FX | AUDUSD | 5.8 | 0.5 | 0.8 | -1.7 | -3.5 |
| FX | NZDUSD | 11.1 | 0.9 | 0.9 | -3.3 | +0.1 |
| FX | USDCAD | 6.1 | 0.3 | 0.5 | +0.3 | -3.5 |
| FX | USDCHF | 15.1 | 0.6 | 0.5 | +1.0 | -6.8 |
| FX | USDJPY | 5.1 | 0.2 | 0.5 | +0.6 | -4.7 |
| Indices | US30.cash | 0.6 | 0.5 | 0.0 | -9.3 | +0.4 |
| Indices | US100.cash | 0.7 | 0.6 | 0.0 | -9.1 | +0.1 |
| Indices | US500.cash | 0.8 | 0.8 | 0.0 | -8.5 | -0.5 |
| Indices | US2000.cash | 4.7 | 3.9 | 0.0 | -9.1 | +0.0 |
| Indices | GER40.cash | 1.4 | 0.7 | 0.0 | -7.1 | -0.7 |
| Indices | UK100.cash | 5.3 | 1.6 | 0.0 | -9.1 | +0.3 |
| Indices | FRA40.cash | 2.0 | 1.9 | 0.0 | -7.1 | -0.7 |
| Indices | EU50.cash | 2.1 | 2.3 | 0.0 | -7.1 | -0.7 |
| Indices | SPN35.cash | 2.8 | 2.8 | 0.0 | -7.1 | -0.7 |
| Indices | N25.cash | 5.3 | 5.3 | 0.0 | -3.4 | +0.4 |
| Indices | JP225.cash | 3.1 | 1.6 | 0.0 | -5.7 | -2.3 |
| Indices | AUS200.cash | 1.3 | 1.1 | 0.0 | -10.1 | +0.5 |
| Indices | HK50.cash | 2.9 | 3.0 | 0.0 | -9.0 | +0.3 |
| Metals | XAUUSD | 1.5 | 1.3 | 0.1 | -7.6 | -4.3 |
| Metals | XAGUSD | 11.4 | 10.1 | 0.1 | -10.4 | -1.5 |
| Metals | XPTUSD | 58.9 | 53.3 | 0.1 | -13.4 | -9.4 |
| Metals | XPDUSD | 88.3 | 78.9 | 0.1 | -16.7 | -7.6 |
| Metals | XCUUSD | 11.9 | 11.6 | 0.1 | -10.8 | +1.3 |
| Energy | USOIL.cash | 9.0 | 9.1 | 0.0 | +1.2 | -10.5 |
| Energy | UKOIL.cash | 7.9 | 7.5 | 0.0 | +9.9 | -48.2 |
| Energy | NATGAS.cash | 178.9 | 173.0 | 0.1 | +43.3 | -192.7 |
| Energy | HEATOIL.c | 112.9 | 103.6 | 0.1 | +0.9 | -9.2 |
| Agriculture | COCOA.c | 35.5 | 29.9 | 0.0 | -12.5 | +1.7 |
| Agriculture | COFFEE.c | 11.2 | 10.4 | 0.0 | +2.5 | -15.8 |
| Agriculture | CORN.c | 23.7 | 22.0 | 0.0 | -19.3 | +3.2 |
| Agriculture | SOYBEAN.c | 17.1 | 15.9 | 0.0 | -10.1 | +1.1 |
| Agriculture | WHEAT.c | 35.7 | 30.7 | 0.0 | -15.8 | +2.4 |
| Agriculture | COTTON.c | 51.3 | 45.8 | 0.0 | -25.7 | +4.7 |
| Agriculture | SUGAR.c | 73.3 | 69.2 | 0.0 | -18.7 | +3.2 |
| Crypto | BTCUSD | 0.3 | 0.2 | 6.5 | -30.0 | -30.0 |
| Crypto | ETHUSD | 4.0 | 4.0 | 6.5 | -30.0 | -30.0 |
| Crypto | LTCUSD | 35.5 | 35.1 | 6.5 | -30.0 | -30.0 |
| Crypto | XRPUSD | 19.5 | 19.5 | 6.5 | -30.0 | -30.0 |
| Crypto | ADAUSD | 23.8 | 23.7 | 6.5 | -30.0 | -30.0 |
| Crypto | DASHUSD | 7.9 | 6.9 | 6.5 | -30.0 | -30.0 |
| Crypto | DOTUSD | 39.8 | 40.0 | 6.5 | -30.0 | -30.0 |
| Crypto | BCHUSD | 33.4 | 32.9 | 6.5 | -30.0 | -30.0 |
| Crypto | SOLUSD | 5.1 | 5.0 | 6.5 | -30.0 | -30.0 |
| Crypto | AVAUSD | 46.9 | 52.3 | 6.5 | -30.0 | -30.0 |
| Crypto | ETCUSD | 10.5 | 10.2 | 6.5 | -30.0 | -30.0 |

### What swap already says, before any test
On the 15 instruments whose bars this project had already read, a position of 1 R = 2 ATR(20) moves about 5.5 R a year
(sd) and pays a swap markup of 1.6 R a year (median; 5.2 R on BTC). **An instrument needs a gross Sharpe of about 0.28
only to pay its swap (0.96 on BTC)**, and diversifying does not dilute that cost while it dilutes the risk: the portfolio's
bar is higher. A trade held 30 nights pays 0.15 R on average, against 0.04 R for its spread, slippage and commission.
A gross edge can therefore be real and still not be tradable at FTMO: this is the most likely outcome after "no edge".

## Verdict, in three gates
**Gate 1, a real gross edge: all four, else REJECTED for good.**
1. t of the weekly gross P&L >= 2.0;
2. gross > 0 both before and from 2024-10-17 (the house's in/out-of-sample date; nothing is fitted before it);
3. better than drift: p < 0.05 against the same trades, same side and length, each moved by a random whole number of
   weeks on its own instrument (1 000 draws);
4. gross > 0 in at least 4 of the 6 classes.

**Gate 2, tradable at FTMO: all three.**
1. t of the weekly net P&L >= 2.0; 2. net > 0 from 2024-10-17; 3. net > 0 with spread and slippage doubled.
Gate 1 without gate 2 = "real edge, eaten by FTMO's costs": not traded, but it opens family 4.

**Gate 3, the validator's 13 criteria, unchanged**, on the portfolio's trades with the validator's own functions
(`validation.rs`): in-sample Sharpe and p, monthly walk-forward and its p, Deflated Sharpe at today's 59 068 trials + 1,
years, without the best 5, random entries, stop +/- 20 %, FTMO breach and loss at 1, 0.5 and 0.25 %. Shuffled prices
and the forward test only if the others pass, as in the nightly run. Approval needs all 13: nothing less is presented as one.

Shown, never used for a verdict: each class and instrument, each year, long and short, the 31 instruments new to trend
tests apart, the account under the house rule (3 positions, correlation 0.70), and the share of trades a 10 000 $ account can
size (0.01 lot over 1 % is refused).

## Known before the run
- Power, 8.7 years: gate 1's t >= 2.0 is reached 2 % of the time with no edge, 30 % with a true gross Sharpe of 0.5, 58 %
  with 0.75, 83 % with 1.0. A real but modest edge can fail; the rejection stands anyway.
- **Criterion 5 is out of reach of this family.** Deflated Sharpe 0.95 at 59 069 trials needs t about 5.9, a net Sharpe of 2.0
  over 8.7 years. If gates 1 and 2 pass, the honest result is "edge confirmed, not approved".
- The house rule (3 positions at once) cannot hold a diversified trend portfolio. Trading one would need more, smaller
  positions: the owner's decision, not proposed here.
- Not modelled: index dividends, rolls of the energy and agriculture CFDs.

## Run, once the owner agrees
1. Commit the Rust tool with its tests. 2. Read the 47 daily histories slowly, with the paper's bridge watched (reading new
histories in a row cut paper's bars for some minutes on 2026-12-23). 3. One pass. 4. RESULTS_FAMILY1.md, then stop.

## Read by the code (`rust/src/bin/trend_family1.rs`), written before any bar was read
- Flat at a close: also on the day a stop was hit or the position sold at the open. A reversal needs that close to break out.
- An instrument joins its class the week of its 76th bar. A week counts as from 2024-10-17 when its Monday does.
- Spread, slippage and commission are booked at the entry. The bot's refusal of costs over 15 % of the stop is not applied.
- Carry: base minus quote policy rate for FX; for the rest, minus the rate of the instrument's own currency (Hong Kong
  dollar as the US dollar, its peg), which for the bot's US indices, metals and oil is `swap_amount`'s dollar rate.
- Random weeks: same side, same number of bars, same kind of price at the exit (open or close), no stop; R = 2 ATR there.
- Gate 3: each trade at 1 %, not weighted by class. Walk-forward: each month simulated from flat and closed at its end, as
  the validator does. Random entries: the same 1 000 draws, on the mean net R a trade. Stop at 1.6 and 2.4 ATR: both
  positive (no target to move). FTMO paths: closed trades by exit day.
- Checked on synthetic prices first: an independent pandas version finds the same trades (largest gap 3e-13 R) and the same
  gate 1 and 2 figures; random walks give a gross t of +0.33 and a rejection, an injected trend passes gates 1 and 2.
- `costs.rs`: `policy_rate` made public, nothing else. The validator, its criteria and every strategy file are untouched.

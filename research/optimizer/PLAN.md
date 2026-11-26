# Entry, stop and target optimiser (written before any run, 2026-11-26)

Owner, 2026-11-26: "il faudrait créer qqch qui optimise l'entrée, sl et tp (cherche s'ils en parlent dans les json
envoyés). Pas un truc à la va vite." Never touch an existing strategy; a copy carries "Chalom" in its name. Nothing
here changes live or paper. Nothing is pushed.

## What is already known (this plan must not redo it)
- **Exits study of 2026-11-09** (`research/regime_orderflow`, part B): 270 exit settings (stop x0.5-x2, target 1-3 R /
  own / none, breakeven or trailing at 1 R, time exit) on 17 bot strategies x 8 symbols, chosen on 2020-02/2023 with
  neighbour smoothing, read on 08/2023-10/2026. Verdict by its rule: no help (42 pairs better, 29 worse, sign p 0.077).
  Part of the gain of wider stops is mechanical (costs fixed in price weigh less in R); "no target" earns the drift.
- **Chalom S (2026-11-25)**: a close-based stop does not help the research rules.
- **Discord exports** (six channels, read again 2026-11-26 for this question; authors not named):
  - optimise one parameter at a time, apart from the core edge; keep the middle of a range that works, never the best
    point; the response curve must be smooth and keep its shape year by year; neighbours must work too;
  - run the same search on scrambled data or random entries; walk forward; never re-test the final setting on the
    out-of-sample data again and again (it becomes in-sample);
  - "selection transfer": 432 settings tuned on 2000-12, the best one made 29.7 % a year on 2013-26 against 50.8 %
    for the original rules, rank correlation of settings between eras -0.21; another member: Spearman -0.30 between
    pre- and post-2020, "picking a config is regime luck";
  - count every trial; MAE tells how far trades go against you before working (stop placement);
  - a limit order filled at a bar's low is optimistic; a strategy entering on closes is safe on 1-minute bars;
  - trailing beats a fixed target for long-tail systems; for dip buying, stops often hurt.

## What is new here
1. **Entry** is optimised for the first time: two limit pullbacks and a one-bar confirmation.
2. **Rolling walk-forward selection**: choose on 24 months, trade the next 6, move by 6. The out-of-sample record is the
   test segments put end to end. 11-09 had one split.
3. **Selection transfer** measured in every window (Spearman of settings, training vs the following test).
4. **Every validation strategy on the 18 live symbols**, JUAN_SWING_FIB (live) included (absent from 11-09), on the
   validator's own trades and costs, commission included.
5. **A tool, not a one-off study**: `backend/strategy_validation/optimizer.py`; once the nightly validation is wired to
   it, each pair's verdict sits next to its validation.

## Entries and data
- Trades of `StrategyValidator._simulate` (signal bar, side, the strategy's stop and target price levels) on the
  validator's M15 bars before FORWARD_START; trades of the excluded period (HistData 2023 gap) are left out and its bars
  are unusable. Fill bar = the bar after the signal, as the validator.
- One position at a time: an entry filled at or before the previous trade's exit bar is dropped. Signals the strategy
  skipped while its own trade was open cannot be recovered: a bias against shorter exits, stated.

## Settings (the strategy's own marked *)
- **E entry**: E0* market at the fill bar's open. E1 limit 0.25 of the stop distance better than that price, valid 4 bars
  (1 hour); E2 the same at 0.5. E3 confirmation: the fill bar must close in the trade's direction, then market at the
  next open. Under E1-E3 the stop and target keep the strategy's price levels (same invalidation, better or later
  price); a trade whose fill is already at or beyond a level is skipped; a limit is cancelled once the target level
  trades before it fills.
- **S stop distance** from the fill: x {0.75, 1*, 1.25, 1.5, 2} of the distance to the strategy's stop level.
- **T target**: {own level*, 1 R, 1.5 R, 2 R, 3 R}, R = the setting's stop distance. Never "none" (11-09).
- **M management**, decided on closed bars, active from the next bar: {none*, stop to the fill once the best price
  reached 1 R, stop trailing 1 R behind the best price once it reached 1 R}.
- Holding cap: the validator's (longest trade held, 16 to 2 880 bars), out at the last close.
- Full space 4 x 5 x 5 x 3 = 300 settings; a pair evaluates only those its search visits.

## Fills and costs (conservative on purpose)
- Bars are bid, costs per side = half of (spread + slippage) as `validator._replay`; commission round trip converted
  to price (`commission_per_lot / pip value per price unit`), at each trade's price.
- A buy limit fills only on a bar whose low is at least spread + slippage below it (a sell limit: high above), filled at
  the limit plus the market entry cost. On the fill bar of a limit the stop counts, the target does not.
- The stop wins a bar that holds both; a bar opening beyond the stop fills at its open; the target fills at its level.
- R of a trade = (side x (exit - fill) - exit cost - commission) / the setting's stop distance (the bot sizes on it).
- **Objective: R per signal** = sum of R of the trades taken / signals offered (an unfilled limit, a skipped or dropped
  entry counts 0), so fewer trades cannot look better by themselves.

## Selection in each training window
- Training signals stop the holding cap plus 5 bars before the window's end, so every training trade is closed before
  the test segment starts (added while coding, before any run: a trade open at the boundary would be judged on test bars).
- Sequential, one axis at a time, order S, T, M, E, starting from the strategy's own setting.
- Ordered values (S; T's 1-3 R) are scored by the mean of themselves and their neighbours on the axis (a plateau, not
  a peak); the own target, M and E by their own score.
- A value replaces the current one only if: its score beats the current one's by at least 0.02 R per signal; it beats it
  in at least 2/3 of the window's half-years holding 10 signals or more; it takes at least 30 trades.
  Otherwise the current value stays. One setting per window.

## Walk-forward
- Windows from the first bar: train 24 calendar months, test the next 6, step 6; test segments never overlap.
- Out-of-sample record: each test segment traded with the setting chosen on its own training window.
- Default record: the strategy's own setting on the same segments and signals.

## Diagnostics (description)
- Selection transfer: in each window the 25 S x T settings (E0, no management) scored on training and on test,
  Spearman rho, mean over windows with 30 test signals or more.
- One axis at a time around the own setting, whole history and year by year (the shape of the response).

## Verdict per strategy x symbol: "candidate" only if all hold
- V1 at least 100 signals in the test segments and at least 4 segments.
- V2 the optimised record beats the default one: mean difference of R per signal > 0, one-sided p < 0.05 by bootstrap
  of calendar months (1 000 draws). Across the pairs of one night, Benjamini-Hochberg at q 0.10 on these p-values
  (about 400 pairs: some 20 would pass p < 0.05 by chance).
- V3 the optimised record's mean > 0, and still > 0 with costs x 1.5.
- V4 mean selection-transfer rho > 0.
- V5 the optimised record beats the default in at least 60 % of the segments where their settings differ.
- V6 random entries: the last chosen setting on the entries moved by a random whole number of weeks (same weekday,
  clock time, side, stop and target distances, 200 draws) reaches its observed test mean in under 5 % of draws.
- Otherwise: "keep the strategy's own entry, stop and target". A candidate would use the last window's setting.

## What a candidate does
Nothing changes in live or paper. The owner may ask for a copy strategy named with "Chalom" and that setting; it then
goes through the validation and the forward test like any strategy, with these trials counted (`RESEARCH_TRIALS` grows
by the distinct settings evaluated that night, written in each result).

## Checks before reading any result (`backend/tests`)
- The own setting replays exactly as `validator._replay` (commission 0) on the same trades.
- A limit never fills unless the price traded through it by spread + slippage; never on a bar after its 4.
- Breakeven and trailing never move the stop against the trade, nor before 1 R.
- No selection reads a bar after its training window (window k's setting is unchanged when later data is removed).
- Random entries on random-walk prices: mean R per signal near minus the costs.

## What could make a result wrong (to attack at the end)
M15 bars hide the order inside a bar (stop wins ties); limit fills judged on bid bars; signals skipped while a trade
was open cannot be recovered; the 9 FTMO symbols have 4 years (4 test segments at most); HistData 2023 gap; costs fixed
in points in old years for indices; ~400 pairs judged at once (BH); the one-position rule at a segment's start uses the
same setting's previous trade.

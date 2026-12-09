# Validation vs live: the bars each one hands a strategy (2026-12-09)

`window_replay.py`, Q1 2024, one symbol per strategy (the contract test's). Every bar the validator's own loop asks is
asked twice: as the validator does (whole prefix, its precomputed columns), then as live does (last closed bars,
columns computed on them). The research rules run in paper only and are asked with paper's 24 000 M15 bars.
Results: `results_2024q1.json`.

**50 strategies, 4 618 validation signals: 4 617 identical** (side, entry, stop, target), 0 errors on the live side.
No signal on either side in the quarter: ICT_KILLZONE_JUDAS, MOMENTUM_CROSS_ASSET, ORB_LONDON_OPEN, QNN_REGIME.
Not asked: the M1-only rules (`M1_ONLY`, never asked by the validation) and MACRO_NEWS_SNIPER (needs a news history).

## Differences

- **PAUL_COT_FUNDAMENTAL, real.** Its weekly proxy takes every 6th H4 bar from the frame's first bar
  (`paul_cot_strategy.py:159`). Live's 499 closed bars end on a sample (498 = 83 x 6); the validator's grid starts at
  the history start, so its last weekly point lags 0 to 5 H4 bars and its weekly RSI and MACD differ. One episode:
  live SELL from 2024-02-28 11:45, validator HOLD (16 rows, because the replay puts the daily counters back after each
  live question, so live repeats it). With the validator's runtime frames cut to live's window
  (`_slice_named_dataframe_until` patched in a scratch script, nothing in the repo changed): 1 of 1 identical, 0 rows
  differ.
- **RSI, rounding.** 2024-03-26 10:00 SELL in validation only: `rsi_now` = `rsi_prev` = 74.64 and `rsi_now < rsi_prev`
  flips on a 1e-10 difference from where each EWM starts. A floating tie, not a data gap.
- A first pass gave the research rules live's 299 M15 bars: PROP_NR7 11 signals vs 0. An artifact of the replay
  (paper hands them 24 000 bars); rerun with paper's bars: 11 of 11.

Limits: one quarter and one symbol per strategy; the live-side instance keeps its own state from its own calls only.

## Fix applied (owner's yes, 2026-12-09)

The validator (`_slice_named_dataframe_until`) and BacktestEngine (`_slice_timeframe_until`, basket frames) now hand
every other timeframe live's last closed bars only (runtime count minus the forming bar). Replay with that code:
PAUL_COT_FUNDAMENTAL 1 of 1 identical, RSI unchanged (its tie is on the M15 RSI), JUAN_SWING_FIB 46 of 46.

Exception: QNN_REGIME keeps the whole H4 prefix in the validator. Its validation prediction cache is keyed on the H4
length (`qnn_regime_strategy.py:258`), so a fixed 499-bar window gave every bar the same prediction (the contract test
caught it). Its validation differs from live for another reason anyway: the model is trained once, on the first slice
the run sees, where live retrains it every day on its 499 H4 bars. Not measured here (no QNN signal in Q1 2024).

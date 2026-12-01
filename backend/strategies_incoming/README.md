# strategies_incoming

Drop one JSON sheet per strategy here; `strategy_lab.ingest.ingest_folder()` reads every `*.json`:

- **refused** -> `refused/` with a `.why.txt`: invalid sheet, no stop or no target, fixed risk-reward target
  (`"rr"`, or stop and target both in ATR), a series read from a later bar.
- **to_clarify** -> registered, never tested, until a new version answers the questions listed in its registry file.
- **candidate** -> registered and runnable as `LAB_<NAME>`.

Processed sheets move to `done/`.

## Format

```json
{
  "name": "ASIA_RANGE_BREAK",
  "source": "https://example.org/where-the-idea-comes-from",
  "idea": "Asian session ranges are set by thin liquidity; London's volume breaks them and keeps going.",
  "rules": {
    "series": {
      "close":   {"fn": "price", "of": "close"},
      "range_hi": {"fn": "window_high", "start": "03:00", "end": "09:00"},
      "range_lo": {"fn": "window_low",  "start": "03:00", "end": "09:00"},
      "atr":     {"fn": "atr", "n": 14},
      "trend":   {"fn": "ema", "of": "close", "n": "$trend_n", "tf": "H4"}
    },
    "long":  [["close", "crosses_above", "range_hi"], ["close", ">", "trend"]],
    "short": [["close", "crosses_below", "range_lo"], ["close", "<", "trend"]],
    "hours": [["09:00", "13:00"]],
    "max_per_day": 1,
    "stop":   {"long": "range_lo", "short": "range_hi"},
    "target": {"atr": "atr", "mult": "$target_atr"},
    "open_questions": []
  },
  "parameters": {
    "trend_n":    {"min": 20, "max": 100, "step": 20, "default": 60,
                   "justification": "trend filter from about 3 to 17 days of H4 bars"},
    "target_atr": {"min": 1.0, "max": 3.0, "step": 0.5, "default": 2.0,
                   "justification": "a London move of one to three average ranges"}
  },
  "markets": ["EURUSD", "GBPUSD"],
  "timeframes": ["M15", "H4"]
}
```

- Times are on the **server clock** (New York + 7 h): London 08:00 = 10:00, New York 09:30 = 16:30.
- `series` functions: `price`, `ema`, `sma`, `rsi`, `atr`, `adx`, `highest`, `lowest` (with `n`), `window_high` and
  `window_low` (today's range between `start` and `end`, known once the window has closed). `tf` is M15, H1, H4 or
  D1: a higher timeframe gives its last closed bar. `shift: k` is the value k bars earlier, never a later one.
- Conditions are `[a, op, b]` with `>`, `<`, `>=`, `<=`, `crosses_above`, `crosses_below`; `a` and `b` are series,
  numbers or `"$parameter"`. All conditions of a side must hold.
- `stop` and `target`: a market level (`{"long": series, "short": series}`) or `{"atr": series, "mult": x}`; both in
  ATR is a fixed risk-reward and is refused. `exit_after_bars` is a time exit: paper only, live refuses it.
- At most 6 parameters, each with min, max, step, default (the sheet's own setting) and a justification; each one
  must be used, and every `"$name"` declared.
- Anything the vocabulary cannot say goes in `open_questions`: the sheet then waits as to_clarify.

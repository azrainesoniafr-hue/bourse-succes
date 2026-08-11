# Optimizations Applied

## 1. Anti Look-Ahead Bias

**`smc_ict_liquidity_strategy.py`**
```python
df_m15 = df_m15.iloc[:index_m15+1]  # Slice avant index
df_h4 = df_h4[df_h4.index < signal_time_m15]  # H4 fermées AVANT M15
df_m5 = df_m5[df_m5.index < signal_time_m15]  # M5 avant M15
```

**`mtf_analysis.py`**
```python
analyze_h4_bias(df_h4, indicators, signal_time_m15=...)  # Timestamp check
df_h4 = df_h4[df_h4.index < signal_time_m15]  # Filter
```

## 2. Performance

**`economic_calendar.py`**
```python
_events_by_currency = {}  # Index par devise (O(1) lookup)
_high_impact_events = []  # Pre-filtered
# can_trade_now(): utilise index au lieu de loop sur tous les events
```

## Test

```bash
python backend/test_lookahead_bias.py --symbol EURUSD --bars 2000
```

Alpha decay < 10% = Clean | > 15% = More work needed

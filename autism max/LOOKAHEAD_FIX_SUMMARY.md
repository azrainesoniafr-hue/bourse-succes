# Look-Ahead Bias - Corrections

## ✅ Fixes Appliqués

### 1. `smc_ict_liquidity_strategy.py`
- Slice M15 jusqu'à `index_m15` seulement
- Filter H4: `df_h4[df_h4.index < signal_time_m15]`
- Filter M5: `df_m5[df_m5.index < signal_time_m15]`

### 2. `mtf_analysis.py`
- `analyze_h4_bias()`: nouveau param `signal_time_m15`
- Filter H4 avant utilisation
- `validate_m15_signal()`: passe timestamp à H4 analysis

### 3. `economic_calendar.py` (Optimization)
- Index par currency: `_events_by_currency` (O(1) lookup)
- Pre-filter high impact: `_high_impact_events`
- `can_trade_now()` utilise index au lieu de loop

### 4. `FTMO_SMC_ICT_BEST.py`
- `calculate_indicators()`: param `max_index`
- Rolling avec `min_periods`

## Test

```bash
python backend/test_lookahead_bias.py --symbol EURUSD --bars 2000
```

Alpha decay < 10% = OK | > 15% = More fixes needed

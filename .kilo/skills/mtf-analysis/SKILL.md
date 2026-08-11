---
name: mtf-analysis
description: Multi-TimeFrame analysis — H4/M15/M5 confirmation hierarchy
---

# Multi-TimeFrame (MTF) Analysis Skill

## Hiérarchie de validation

```
H4 (direction) → M15 (setup) → M5 (timing)
```

### H4 : Tendance générale & Bias directionnel
- MA Fast vs MA Slow → bull/bear bias
- Position du prix vs Order Blocks H4
- Indifférence au bruit du M15/M5
- **Ne JAMAIS prendre un trade contre le H4 unless CHOCH confirmé**

### M15 : Setup & Confirmation
- Indique si le trade est aligné avec H4
- Permet d'attendre le bon spot sans rush
- Élimine les faux signaux du M5

### M5 : Timing & Entrée précise
- Confirmation finale avant entrée
- SL exact basé sur structure locale
- Ratio risque/récompense optimal

## Score d'alignment MTF

Le système utilise un score sur 3 :
- H4 aligné avec direction → +1 à +2 points
- M15 confirm → +1 point
- M5 trigger → +1 point

### Seuils de validation
- Score ≥ 2 : trade qualifié
- Score = 1 : trade possible mais avec prudence
- Score = 0 : NE PAS TRADER

## Fichiers clés
- `backend/mitnick-mtf_analysis.py` — classe MTFAnalysis
  - `analyze_h4_bias()` — analyse H4
  - `analyze_m15_confirmation()` — confirmation M15
  - `get_m5_timing()` — timing M5
- `backend/mt5_indicators.py` — indicateurs multi-timeframe

## Bugs fixes importants
- ✅ FIX: Timestamp validation — only use H4 CLOSED before M15 signal time
- Éviter lookahead bias en filtrant les bougies futures

## Configuration MTF
```python
MTF_CONFIG = {
    "h4_lookback": 50,
    "m15_lookback": 100,
    "m5_lookback": 200,
    "min_score_to_trade": 2
}
```
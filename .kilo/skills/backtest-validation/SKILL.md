---
name: backtest-validation
description: Backtesting & strategy validation — walk-forward, out-of-sample, metrics
---

# Backtest & Strategy Validation Skill

## Architecture

### Scripts de backtest principaux
- `backend/run_all_strategies_backtest.py` — backtest multi-stratégie
- `backend/run_all_strategies_backtest_1y_advanced.py` — backtest 1 an, advanced
- `backend/backtest_walk_forward.py` — walk-forward analysis
- `backend/mitnick_backtest_walk_forward.py` — variante walk-forward

### Validation Engine
- `backend/strategy_validation/validation_engine.py` — moteur de validation
- `backend/strategy_validation/validator.py` — validateur individuel
- `backend/strategy_validation/validation_scheduler.py` — scheduling

### Workflow de validation
1. **In-sample** : optimisation des paramètres sur une période
2. **Out-of-sample** : test sur une période NON vue pendant l'optimisation
3. **Walk-forward** : répétition in/out sur plusieurs fenêtres
4. ** Métriques à vérifier** :
   - Sharpe Ratio (≥ 1.5 minimum)
   - Max Drawdown (≤ 20% preferable, ≤ 30% acceptable)
   - Win rate (≥ 40% preferable)
   - Profit Factor (≥ 1.5)
   - R² (stabilité des rendements)

### Données de backtest
- Dossier : `backtest-data/`
- Format : CSV ou HDF5
- Symbols : EURUSD, GBPUSD, USDJPY, XAUUSD, US30, etc.
- Timeframes : M5, M15, H1, H4, D1

### MT5 Mock pour tests
- `backend/mt5_mock.py` — mock déterministe avec seed fixe
- `clear_cache()` pour runs fraîche
- Prix mean-reverting pour cohérence

### NE PAS valider une stratégie si :
- Le backtest montre un drawdown > 30%
- Le Sharpe ratio < 1.0
- Il y a des signaux sur la période out-of-sample qui sont très différents de in-sample
- Le nombre de trades est trop faible (< 30) pour être statistiquement significatif

### Scripts de test complémentaires
- `backend/test_walk_forward.py`
- `backend/test_calcs.py`
- `backend/mitnick-test_*.py` — tests spécifiques
---
name: ftmo-rules
description: FTMO Challenge rules — drawdown limits, consistency, daily loss, profit target
---

# FTMO Rules Skill

## Règles FTMO Challenge

### Drawdown limits (CRITIQUES)
| Phase | Max Drawdown |
|-------|-------------|
| Challenge | 10% du capital initial |
| Verification | 5% du capital initial |
| Funded | 10% du pic (trailing) |

### Daily Loss Limit
- **5% max par jour** sur le compte
- Arrête le trading si atteint

### Profit Target
- **10%** sur le challenge (ex: $10k account → $11k target)
- **5%** sur la vérification

### Règles de consistency
- Maximum 1 position par instrument
- Pas de martingale ou grid
- Pas de overnight holdings (selon règles de l'instrument)
- Max 5% risk per trade

## Implémentations dans le bot

### mitnick-risk_manager_dynamic.py
- Applique les règles FTMO au sizing
- Calcule le drawdown actuel vs limite
- Stop automatique si daily loss atteint

### risk_manager.py
- `MAX_DRAWDOWN_PCT = 0.10` (10%)
- `DAILY_LOSS_LIMIT_PCT = 0.05` (5%)
- `PROFIT_TARGET_PCT = 0.10` (10%)

## Règles à coder pour tout nouveau paramètre

### NEVER sans confirmation explicite
1. Augmenter le drawdown max au-delà de 10%
2. Augmenter le risk per trade au-delà de 1%
3. Désactiver le daily loss stop
4. Contourner les règles de consistency

## Fichiers clés
- `backend/trading/risk_manager.py` — gestion du risque avec règles FTMO
- `backend/mitnick-risk_manager_dynamic.py` — version dynamic
- `backend/config/settings.py` — paramètres risque configurables

## Alertes Telegram (FTMO)
- Quand drawdown atteint 50% du max → Alerte danger
- Quand daily loss atteint 80% → Warning
- Quand profit target atteint → Celebration

## Configuration account type
```python
# FTMO Account types
ACCOUNT_TYPES = {
    "ftmo_10k": {"balance": 10000, "target": 11000, "max_dd": 1000},
    "ftmo_25k": {"balance": 25000, "target": 27500, "max_dd": 2500},
    "ftmo_50k": {"balance": 50000, "target": 55000, "max_dd": 5000},
    "ftmo_100k": {"balance": 100000, "target": 110000, "max_dd": 10000}
}
```
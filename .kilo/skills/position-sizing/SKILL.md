---
name: position-sizing
description: Position sizing — Kelly criterion, fixed fraction, ATR-based, risk per trade
---

# Position Sizing Skill

## Méthodes de sizing

### 1. Fixed Fractional (RECOMMANDÉ)
```
risk_amount = account × risk_percent
position_size = risk_amount / (entry - SL)
```

```python
def calculate_position_size(
    account_balance: float,
    risk_percent: float,       # 0.5% à 1%
    entry_price: float,
    stop_loss: float,
    pip_value: float           # dépend du symbole
) -> float:
    risk_amount = account_balance * risk_percent
    pips_risk = abs(entry_price - stop_loss) / pip_size
    lot_size = risk_amount / (pips_risk * pip_value)
    return lot_size
```

### 2. ATR-Based Sizing
```
SL = entry ± (ATR_14 × multiplier)
risk = account × risk_percent
lot = risk / (ATR_pips × pip_value)
```

Multipliers par volatilité :
- Low volatility : multiplier = 1.5
- Normal : multiplier = 2.0
- High volatility : multiplier = 2.5 à 3.0

### 3. Kelly Criterion (avancé)
```
Kelly% = W - (1-W)/R
W = win rate
R = avg win / avg loss

Use 25% à 50% du Kelly pour risk management
```

## Config par symbole (RR optimisés)

| Symbol | RR Min | Pip Value ($/pip) | Volatility |
|---------|--------|-------------------|------------|
| EURUSD | 2.5 | $10/lot | Normal |
| GBPUSD | 2.5 | $10/lot | Normal |
| USDJPY | 3.0 | $9/lot | High |
| XAUUSD | 2.5 | $10/lot | Very High |
| US30 | 4.0 | $10/lot | Very High |

## Pip values par symbole (standard lot = 100,000)
```
EURUSD: 1 pip = $10
GBPUSD: 1 pip = $10
USDJPY: 1 pip = ~$9.5 (varie)
XAUUSD: 1 pip = $10 (per 1 lot of 100 oz)
```

## Logique de risk dinamique

### mitnick-risk_manager_dynamic.py
```python
def calculate_adaptive_risk(
    account_balance: float,
    equity: float,
    current_drawdown: float,
    win_rate: float,
    avg_win: float,
    avg_loss: float
) -> float:
    # Si drawdown élevé → réduire le risk
    # Si win rate fort → augmenter légèrement
    # Kelly avec safety buffer (25% du Kelly)
```

## Limites hard-codées

```python
# risk_manager.py
MIN_LOT_SIZE = 0.01
MAX_LOT_SIZE = 1.0
MAX_RISK_PERCENT = 0.01  # 1% max (FTMO rules)
DEFAULT_RISK_PER_TRADE = 0.005  # 0.5% par défaut
```

## Règles de sizing pour FTMO

- Max 1% risk per trade (FTMO rule)
- Max 5% total risk on all positions
- Never risk more than you can afford to lose

## Fichiers clés
- `backend/trading/risk_manager.py` — calcul du sizing
- `backend/mitnick-risk_manager_dynamic.py` — version adaptive
- `backend/trading/trade_executor.py` — exécution avec sizing calculé
- `backend/indicators/atr.py` — ATR pour SL sizing
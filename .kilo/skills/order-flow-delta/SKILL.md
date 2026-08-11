---
name: order-flow-delta
description: Order Flow & Delta — buy/sell pressure, absorption, imbalance tracking
---

# Order Flow & Delta Skill

## Concepts

### Delta
- Différence entre buy volume et sell volume
- Delta positif = pression acheteuse
- Delta négatif = pression vendeuse
- Seuil minimum : 300 (configurable par `delta_threshold`)

### Niveaux de force
- **Weak** : |delta| < threshold
- **Moderate** : threshold ≤ |delta| < threshold × 1.5
- **Strong** : |delta| ≥ threshold × 1.5

### Absorption
- Quand le prix ne bouge pas malgré un delta fort
- Indique potentiel de reversal
- Fichiers : `backend/order_flow/absorption_detector.py`

### Imbalance (FVG)
- Zones où delta est extrême dans une direction
- Indique déséquilibre institutionnel
- Fichier : `backend/order_flow/imbalance_tracker.py`

## Implémentations

### delta_calculator.py (PRINCIPAL)
```python
class DeltaCalculator:
    def calculate(symbol, timeframe='M15', bars=5) -> Dict:
        # Returns: delta, buy_volume, sell_volume, strength,
        #          buy_pressure_ratio, sell_pressure_ratio

    def calculate_from_candles(df, bars=5) -> Dict:
        # Fallback pour backtest (sans ticks MT5)
        # Approximation basée sur close vs open et volume

    def is_delta_sustained(symbol, timeframe='M15', min_bars=3) -> bool:
        # Vérifie si delta positif est soutenu
```

### Méthode de calcul candle-based
- Bougie haussière (close > open) :
  - buy_volume += volume × (0.5 + body_ratio × 0.5)
  - sell_volume += volume × (0.5 - body_ratio × 0.5)
- Bougie baissière : inverse

## Utilisation pour filtrer les signaux
- Delta > 0 ET score MTF ≥ 2 → Confirmer BUY
- Delta < 0 ET score MTF ≥ 2 → Confirmer SELL
- Delta faible OU score MTF < 2 → WAIT

## Fichiers clés
- `backend/order_flow/delta_calculator.py`
- `backend/order_flow/tick_data_manager.py`
- `backend/order_flow/absorption_detector.py`
- `backend/order_flow/imbalance_tracker.py`
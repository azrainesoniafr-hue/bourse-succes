---
name: correlation-management
description: Multi-asset correlation — max correlation limits, cross-pair risk, portfolio balance
---

# Correlation Management Skill

## Concepts

### Corrélation des paires forex
- Corrélation positive : EURUSD ↑ = GBPUSD ↑
- Corrélation négative : EURUSD ↑ = USDCHF ↓
- Corrélation nulle : pas de relation

### Pourquoi c'est important
- 2 positions positivement corrélées = risque amplifié
- Si les 2 vont contre toi = double perte
- Limiter la corrélation = diversification réelle

## Limites implémentées

### docker-compose.yml (actuel)
```yaml
MAX_CORRELATION: 0.7
```

### correlation_manager.py
```python
MAX_CORRELATION = 0.7  # Max correlation between open positions

def check_correlation(new_position_symbol: str) -> Tuple[bool, str]:
    # Vérifie si la nouvelle position n'excède pas le seuil de corrélation
```

## Matrice de corrélation (pairs principaux)

| Pair | EURUSD | GBPUSD | USDJPY | XAUUSD | US30 |
|------|--------|--------|--------|--------|------|
| EURUSD | 1.0 | 0.85 | -0.20 | 0.10 | 0.15 |
| GBPUSD | 0.85 | 1.0 | -0.15 | 0.05 | 0.20 |
| USDJPY | -0.20 | -0.15 | 1.0 | 0.30 | -0.10 |

### Règles de corrélation
- 2 positions avec corr > 0.7 → NON (sauf override utilisateur)
- 3+ positions avec même direction → NON
- Corrélation négative forte → OK (hedging naturel)

## Multi-asset correlation (mitnick)

```python
# mitnick-multi_asset_correlation.py
class MultiAssetCorrelation:
    def calculate_correlation_matrix(self, symbols: List[str]) -> pd.DataFrame
    def get_pair_correlation(self, symbol1: str, symbol2: str) -> float
    def is_correlation_safe(self, positions: List[Position]) -> bool
```

## Vérifications avant nouvelle position

1. Lister les positions ouvertes
2. Calculer corrélation avec nouvelle position
3. Si corrélation > seuil ET direction similaire → BLOQUER
4. Si corrélation > seuil ET direction opposée → OK (hedging)

## Limites par account size

| Account | Max Positions | Max Corr |
|---------|---------------|----------|
| $10k | 3 | 0.7 |
| $25k | 5 | 0.7 |
| $50k | 7 | 0.7 |
| $100k | 10 | 0.7 |

## Fichiers clés
- `backend/correlation_manager.py`
- `backend/mitnick-multi_asset_correlation.py`
- `backend/trading/risk_manager.py` — intégration avec limites risk
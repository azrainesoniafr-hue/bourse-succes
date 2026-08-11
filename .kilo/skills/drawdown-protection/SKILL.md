---
name: drawdown-protection
description: Drawdown management — max DD limits, trailing drawdown, recovery plans
---

# Drawdown Protection Skill

## Concepts

### Max Drawdown (absolu)
- Perte max depuis le capital de départ
- Règle FTMO : 10% pour challenge, 5% pour vérification
- Ne JAMAIS dépasser ce seuil

### Trailing Drawdown (après target atteint)
- Pour comptes funded : 10% du high water mark
- Si equity = $11,000 et drawdown 10% = $990
- Pas de trading si equity < $10,010

### Daily Drawdown
- Perte max sur une journée civile
- FTMO : 5% par jour max
- Reset à minuit UTC

## Implémentations

### risk_manager.py — Protection intégrée
```python
class RiskManager:
    def check_drawdown_limits(self, equity: float, balance: float) -> bool:
        """Vérifie si drawdown est dans les limites"""

    def get_max_risk_for_account(self, balance: float, equity: float) -> float:
        """Calcule le risk max autorisé basé sur le drawdown"""

    def is_trading_allowed(self) -> bool:
        """Vérifie si trading est autorisé selon drawdown"""
```

### mitnick-risk_manager_dynamic.py
- Applique les règles de manière dynamique
- Ajuste le risk selon le drawdown restant
- Proactive protection : alerte AVANT d'atteindre la limite

## Niveaux de drawdown

| Niveau | % du max | Action |
|--------|----------|--------|
| GREEN | 0-50% | Trading normal |
| YELLOW | 50-80% | Réduire taille, watch |
| ORANGE | 80-95% | Taille min, pas de trades risqués |
| RED | 95-100% | STOP trading immediat |

## Recovery plans

### Quand drawdown est à 5-10%
1. Revoir les setups — seulement les meilleurs
2. Réduire taille à 50% du normal
3. Augmenter RR minimum à 3.0
4. Pas de trades contre le H4

### Quand drawdown est à 10%+
- STOP immediat
- Analyser les pertes
- Ne pas reprendre avant analyse complète
- Si account funded : contacter FTMO

## Fichiers clés
- `backend/trading/risk_manager.py`
- `backend/mitnick-risk_manager_dynamic.py`
- `backend/mitnick-realtime_monitor.py` — monitoring en temps réel

## Alertes Telegram
- 50% du max → INFO "Drawdown monitor"
- 75% du max → WARNING "Drawdown warning"
- 90% du max → DANGER "Approaching limit"
- 100% du max → CRITICAL "STOP TRADING"
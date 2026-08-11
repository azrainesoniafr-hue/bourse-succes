---
name: market-sessions
description: Forex market sessions — London, NY, Asia, overlap times, volatility patterns
---

# Forex Market Sessions Skill

## Sessions principales (UTC)

| Session | Ouverture | Clôture | Volatilité |
|---------|-----------|---------|------------|
| Sydney | 22:00 | 07:00 | Faible |
| Tokyo | 00:00 | 09:00 | Modérée |
| London | 08:00 | 17:00 | **Élevée** |
| New York | 13:00 | 22:00 | **Très élevée** |

## Overlaps critiques

### London-NY Overlap (13:00-17:00 UTC)
- Meilleure volatilité de la journée
- Pairs forex : EURUSD, GBPUSD, USDJPY
- Meilleurs setups : cassantes, ranges break

### London Session (08:00-12:00 UTC)
- Haute volatilité sur GBP et EUR
- Sessions de cassantes (London Breakout)
- Meilleures pour biais directionnel

## Règles de trading par session

### Session active (market open)
- Trading autorisé
- Watch for setups from session high/low

### Session fermée
```python
# mitnick-forex_market_hours.py
def is_forex_market_open(check_time=None) -> Tuple[bool, str]:
    # Closes: Friday 22:00 UTC
    # Closed: Saturday all day
    # Opens: Sunday 22:00 UTC, then Monday-Friday
```

### Best trading windows
1. **London Open (08:00-10:00 UTC)** : Direction de la journée
2. **London-NY Overlap (13:00-17:00 UTC)** : Meilleures cassantes
3. **NY Open (13:00-15:00 UTC)** : Volatilité max USD

## Jours à éviter
- Pas de trading le vendredi après 17:00 UTC
- Pas de trading le samedi/dimanche (market fermé)
- High impact news days → éviter ou réduire taille

## Fichiers clés
- `backend/mitnick-forex_market_hours.py` — vérif ouverture/fermeture
- `backend/mitnick-economic_calendar.py` — news à risque

## Configuration recommandée
```python
TRADING_WINDOWS = {
    "london_open": {"start": "08:00", "end": "10:00", "timezone": "UTC"},
    "overlap": {"start": "13:00", "end": "17:00", "timezone": "UTC"},
    "ny_open": {"start": "13:00", "end": "15:00", "timezone": "UTC"}
}
```
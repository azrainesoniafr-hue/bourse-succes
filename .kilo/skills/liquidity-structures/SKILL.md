---
name: liquidity-structures
description: Liquidity structures — sweeps, break of structure, order blocks, displacement
---

# Liquidity Structures Skill

## Types de liquidité

### Highs/Lows journaliers
- Points de liquidité évidents
- Sweep = dépassement pour chasser les stops
- Clusters de 3+ = zones de liquidité majeures

### Order Blocks (vus aussi dans ICT-SMC)
- Zones de liquidation d'ordres stop
- OB haussier sous le prix
- OB baissier au-dessus du prix

### Breaker Blocks (BB)
- Ancien support/résistance devenu liquide après cassure
- Prix retourne chercher cette zone après le sweep

### Equal Highs/Lows
- Double top/bottom = liquidité
- Sweep au-delà pour chasser les stops

## SL sur zones de liquidité (PRINCIPAL)

La stratégie utilise les clusters de liquidity pour placer le SL :

1. Identifier cluster de 3+ highs (pour SELL) ou 3+ lows (pour BUY)
2. SL sous le cluster (buffer ATR × 0.3)
3. Entrée après confirmation (M5, FVG, delta)

```python
# Formule du buffer
buffer = ATR_20 × 0.3

# Pour BUY :
SL = cluster_low - buffer

# Pour SELL :
SL = cluster_high + buffer
```

## Displacement
- Mouvement rapide qui chasse la liquidité
- Crée des FVG (Fair Value Gaps)
- Ratio minimal : mouvement > 70% du range de la bougie

## Fichiers clés
- `backend/order_block_detector.py` — détection OB et BB
- `backend/smc_ict_liquidity_strategy.py` — stratégie avec SL sur liquidité
- `backend/mitnick-signal_validator.py` — validation des setups

## Règles de validation
1. Sweep de liquidité identifié ? → Attendre retour
2. Cluster de 3+ highs/lows ? → Identifier zone SL
3. Displacement après sweep ? → Setup valide
4. Prix dans discount/premium ? → Qualité du trade
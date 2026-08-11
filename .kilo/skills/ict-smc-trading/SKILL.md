---
name: ict-smc-trading
description: ICT (Inner Circle Trader) & SMC (Smart Money Concepts) — concepts, patterns, OH/OB/FVG/Displacement
---

# ICT & SMC Trading Skill

## Concepts fondamentaux ICT/SMC

### Order Blocks (OB)
- Zones où une institution a fait exécuter de gros ordres
- OB haussier = dernière bougie baissière avant un mouvement haussier significatif
- OB baissier = dernière bougie haussière avant un mouvement baissier significatif
- Utilisation : SL sous/au-dessus OB + entrée après confirmation

### Fair Value Gaps (FVG)
- Zones de déséquilibre créées par un displacement (mouvement rapide)
- 3 types : Imbalance, Displacement, Massive
- FVG = target d'entrée ou target de prix

### Inducement Structures (ISE)
- Liquidity grabs / Stop hunts
- Fausses cassantes de high/low récents
- Clusters de 3+ highs/lows = zone de liquidité

### Trade Structures
- BOS (Break of Structure) : cassure de la tendance
- CHOCH (Change of Character) : changement de polarité
- MMS (Market Maker Swap) zones

### Discount/Premium Zones
- Premium Zone : zone de vente (prix cher)
- Discount Zone : zone d'achat (prix pas cher)
- Définies par Fibonacci 38.2%, 61.8%

## Stratégies implémentées

### smc_ict_liquidity_strategy.py (PRINCIPALE)
- SL sur zones de liquidité (cluster 3 lows/highs)
- Buffer ATR × 0.3 pour éviter faux breakouts
- RR optimisés par symbole (2.5 à 4.0)
- Résultats : +461% sur 6 mois, +224% Avril-Mai 2025

### Configs symboles
| Symbol | RR | Direction |
|--------|----|----------|
| XAUUSD | 2.5 | BUY+SELL |
| EURUSD | 2.5 | BUY+SELL |
| GBPUSD | 2.5 | BUY+SELL |
| USDJPY | 3.0 | BUY+SELL |
| GBPJPY | 2.5 | BUY+SELL |
| EURJPY | 3.0 | BUY+SELL |
| US100 | 4.0 | BUY+SELL |
| US500 | 2.5 | BUY+SELL |

## Règles de validation
1. Chercher FVG sur timeframe M15/M5 avant entrée
2. Vérifier OB sur H4 pour direction
3. Confirmer displacement (mouvement > 70% du range)
4. SL sous le cluster de liquidité le plus proche
5. RR minimum 2.5:1

## Fichiers clés
- `backend/smc_ict_liquidity_strategy.py` — stratégie SMC/ICT
- `backend/mitnick-signal_validator.py` — validation signaux
- `backend/order_block_detector.py` — détection OB
- `backend/indicators/premium_discount.py` — zones premium/discount
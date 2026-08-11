---
name: all-trading-skills
description: Tous les skills trading forex combinés — ICT/SMC, MTF, order flow, liquidity, sessions, FTMO, DD protection, correlation, sizing, telegram, replay TV
---

# TOUS LES SKILLS TRADING FOREX

Charge les skills individuellement depuis les fichiers `.md` adjacents :
- `ict-smc-trading.md`
- `mtf-analysis.md`
- `order-flow-delta.md`
- `liquidity-structures.md`
- `market-sessions.md`
- `ftmo-rules.md`
- `drawdown-protection.md`
- `correlation-management.md`
- `position-sizing.md`
- `telegram-alerts.md`
- `replay-tv.md`
- `trading-risk-safety.md`

Ou voir ci-dessous le résumé consolidé.

---

# ICT/SMC

## Concepts ICT/SMC
- Order Blocks (OB) : dernière bougie baissière avant mouvement haussier, et inverse
- Fair Value Gaps (FVG) : déséquilibre créé par displacement rapide
- Liquidity Sweeps : hautes/basses récentes = zones de stops à chasser
- Premium/Discount : zones de prix "cher" vs "pas cher" (Fib 38.2/61.8%)
- Killzones : NY AM (7-10h NYC), NY PM (13-16h NYC), London (7-11h UK)
- OTE : Optimal Trade Entry (62-79% du mouvement)

## Stratégies disponibles (25)
| Stratégie | Indicateurs |
|-----------|------------|
| SMC_ICT_LIQUIDITY | MA20/50 + ATR + OB + BOS + CHoCH + Fib |
| SMC_ICT_BEST / BOOST | MA20/50 + ATR + OB + BOS + CHoCH + Fib |
| TRADING_SASHA | OB + FVG + EQH/EQL + Killzones + P/D + OTE 62-79% |
| KILLZONE_ORDER_BLOCK | Killzones + OB + H4 EMA200 |
| ICT_SILVER_BULLET | EMA200 + Swing H/L + FVG + OB + MSS + DoL |
| LIQUIDITY_SWEEP_REVERSAL | PDH/PDL + EQH/EQL + FVG + Sweeps |
| ICT_KILLZONE_JUDAS | Killzones + PDH/PDL + FVG + OTE + MSS + H4 EMA50 |
| VWAP_INSTITUTIONAL_REVERSAL | VWAP + ±1σ/±2σ/±2.5σ + H4 EMA50 |
| VolumeProfile_FTMO | POC + VAH (70%) + VAL (70%) + H4 EMA50 |
| BB_SQUEEZE_SCALPING | BB(20,2) + RSI(14) + H4 EMA20 |
| PEPIJN_PYRAMID | H4 BOS + H1 FVG/OB + M5 CHoCH + Fib 50/61.8/78.6% |
| + 14 autres | |

## Fichiers clés
- `backend/smc_ict_liquidity_strategy.py` — stratégie principale (461% backtest 6 mois)
- `backend/mitnick-signal_validator.py` — validation signaux
- `backend/order_block_detector.py` — détection OB
- `backend/indicators/premium_discount.py` — zones premium/discount

---

# MTF ANALYSIS (H4 → M15 → M5)

## Hiérarchie
```
H4 = direction (bias)    → ne JAMAIS trader contre H4
M15 = setup confirm     → valid signal ou wait
M5 = timing entrée      → SL précis, RR optimal
```

## Score d'alignment (0-3)
- Score ≥ 2 : trade qualifié
- Score = 1 : prudence
- Score = 0 : NE PAS TRADER

## Fichier : `backend/mitnick-mtf_analysis.py`
- `analyze_h4_bias()` — bias directionnel H4
- `analyze_m15_confirmation()` — setup M15
- `get_m5_timing()` — timing entrée M5
- ✅ FIX : only use H4 CLOSED before M15 signal time (pas de lookahead)

---

# ORDER FLOW & DELTA

## Delta Calculator
```python
DeltaCalculator.calculate(symbol, timeframe='M15', bars=5)
# Returns: delta, buy_volume, sell_volume, strength,
#           buy_pressure_ratio, sell_pressure_ratio

DeltaCalculator.calculate_from_candles(df, bars=5)
# Fallback pour backtest (sans ticks MT5)
```

## Seuils
- Weak : |delta| < threshold
- Moderate : threshold ≤ |delta| < threshold × 1.5
- Strong : |delta| ≥ threshold × 1.5

## Filtrage signaux
- Delta > 0 + score MTF ≥ 2 → Confirmer BUY
- Delta < 0 + score MTF ≥ 2 → Confirmer SELL
- Delta faible OU score < 2 → WAIT

## Fichiers
- `backend/order_flow/delta_calculator.py`
- `backend/order_flow/absorption_detector.py`
- `backend/order_flow/imbalance_tracker.py`

---

# LIQUIDITY STRUCTURES

## SL sur zones de liquidité (PRINCIPAL)
1. Identifier cluster de 3+ highs (SELL) ou lows (BUY)
2. SL sous le cluster : `SL = cluster_low - (ATR × 0.3)`
3. Entrée après confirmation M5 + FVG + delta

## Types
- Highs/Lows journaliers (PDH/PDL)
- Equal Highs/Lows (EQH/EQL)
- Order Blocks comme zones de liquidité
- Breaker Blocks (ancien support devenu liquide)

## Fichiers
- `backend/order_block_detector.py`
- `backend/smc_ict_liquidity_strategy.py`

---

# MARKET SESSIONS (Forex)

## Sessions UTC
| Session | Ouverture | Clôture | Volatilité |
|---------|-----------|---------|------------|
| London | 08:00 | 17:00 | Haute |
| NY | 13:00 | 22:00 | Très haute |
| Overlap L/NY | 13:00 | 17:00 | MAX |

## Règles
- Market ouvert : Sunday 22:00 → Friday 22:00 UTC
- Friday 17:00+ : pas de trading (risk management)
- Saturday/Sunday : market fermé
- Killzones : NY AM (7-10h NYC), NY PM (13-16h NYC)

## Fichier : `backend/mitnick-forex_market_hours.py`

---

# FTMO RULES

## Limites critiques
| Phase | Max Drawdown | Daily Loss | Profit Target |
|-------|-------------|------------|---------------|
| Challenge | 10% | 5% | 10% |
| Verification | 5% | 5% | 5% |
| Funded | 10% trailing | 5% | 5%/month |

## Règles consistency
- Max 1 position par instrument
- Pas de martingale/grid
- Max 1% risk per trade

## NE PAS modifier sans confirmation
- drawdown max
- daily loss limit
- risk per trade au-delà de 1%

## Fichiers
- `backend/trading/risk_manager.py`
- `backend/mitnick-risk_manager_dynamic.py`

---

# DRAWDOWN PROTECTION

## Niveaux de drawdown
| Niveau | % du max | Action |
|--------|----------|--------|
| GREEN | 0-50% | Trading normal |
| YELLOW | 50-80% | Réduire taille |
| ORANGE | 80-95% | Taille min, pas de trades risqués |
| RED | >95% | STOP TRADING |

## Fichier : `backend/trading/risk_manager.py`

---

# CORRELATION MANAGEMENT

## Limites
- `MAX_CORRELATION = 0.7` (docker-compose.yml)
- 2 positions avec corr > 0.7 ET direction similaire → BLOQUER
- Corrélation négative → OK (hedging naturel)

## Fichiers
- `backend/correlation_manager.py`
- `backend/mitnick-multi_asset_correlation.py`

---

# POSITION SIZING

## Fixed Fractional
```
risk_amount = account × risk_percent
position_size = risk_amount / ((entry - SL) × pip_value)
```

## ATR-Based
```
SL = entry ± (ATR_14 × multiplier)
multiplier : 1.5 (low vol) à 3.0 (high vol)
```

## Pip values (standard lot = 100k)
- EURUSD/GBPUSD : $10/pip
- USDJPY : ~$9.5/pip
- XAUUSD : $10/pip (100 oz)

## Fichiers
- `backend/trading/risk_manager.py`
- `backend/mitnick-risk_manager_dynamic.py`
- `backend/indicators/atr.py`

---

# TELEGRAM ALERTS

## Triggers
| Event | Level | Message |
|-------|-------|---------|
| Signal exécuté | INFO | Signal complet avec SL/TP |
| DD > 50% max | WARNING | "Monitor de près" |
| DD > 80% max | DANGER | "Approaching limit" |
| DD > limite | CRITICAL | "STOP TRADING" |
| Profit target | SUCCESS | "Target atteint!" |

## Fichier : `backend/mitnick-telegram_service.py`

---

# REPLAY TV

## Pages clés
- `frontend/src/pages/ReplayTV.jsx` (864 lignes) — liste signaux, filtres, sélection
- `frontend/src/components/TradingChart.jsx` (2078 lignes) — chart, playback, NanoGPT
- `frontend/src/replayMode.js` — global state PAPER/LIVE

## STRATEGY_VISIBILITY — 25 stratégies
 Voir le mapping complet dans `skills/replay-tv.md`

## Indicateurs disponibles
MAFast, MASlow, BOS, CHoCH, FVG, OB, EQH, EQL, Sweep, Sessions, ATR, PremiumDiscount, JudasLevels, VWAP, BB, VolumeProfile, FibLevels, Killzones, QWI, RegimeVol, RSIMulti

## Backend
`GET /live/candles/{symbol}` retourne : MA20/MA50, VWAP, Bollinger Bands (20,2), Volume Profile (POC/VAH/VAL)

---

# TRADING RISK SAFETY (OBLIGATOIRE)

## Règles absolues
1. Ne JAMAIS modifier secrets.env, .env, backend/.env sans confirmation
2. Ne JAMAIS augmenter risque sans justification explicite
3. Lire TOUS les fichiers liés avant modification financière
4. Si USE_REAL_MT5=true → doubler prudence
5. TodoWrite dès 3+ étapes

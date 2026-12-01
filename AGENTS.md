# AGENTS.md — Consignes projet (bot-emergeant-maine-DEC-rentable)

## Contexte
Bot de trading MT5 (FastAPI backend + React frontend + MongoDB + pont MT5).
Code financier en production potentielle → **argent réel en jeu**.

## Configuration Claude Opus 4.6 (MAX PERFORMANCE)
- Raisonnement complet activé — ne jamais bâcler par impatience
- Qualité > Vitesse — toujours
- WebSearch / WebFetch si une info est incertaine
- Explorer le codebase en profondeur avec le task agent (explore) quand complexe
- Lire TOUS les fichiers liés avant modification critique

## Règles dures — Ne JAMAIS violer
1. **Ne jamais** modifier `secrets.env`, `.env`, `backend/.env` sans confirmation explicite.
2. **Ne jamais** pousser vers le remote git sans demande explicite.
3. **Ne jamais** augmenter le risque (`DEFAULT_RISK_PER_TRADE`, `MAX_POSITIONS`, leverage, lot size) sans confirmation explicite + justification.
4. Avant de toucher `FTMO_SMC_ICT_BEST.py`, `STRATEGY_CONFIG_SAVED.json` ou les scripts d'optimisation : lire et expliquer ce qui va changer.
5. Mode de trading : vérifier `USE_REAL_MT5` — si `true`, être encore plus prudent.

## Workflow systématique
- Planifier avec TodoWrite dès qu'il y a ≥ 3 étapes.
- Pour les changements non triviaux : lancer les tests après modification, dans un conteneur isolé (`docker run --rm --network none -e USE_REAL_MT5=false` sur l'image backend, `python -m pytest tests -q` depuis `backend/`), jamais dans le conteneur qui trade.
- Pour juger une stratégie : la validation (`POST /api/strategy-validation/run`, avec `{"strategies": [...], "symbols": [...]}` en option ; suivi par `GET /api/strategy-validation/status`). Elle tourne aussi chaque nuit à 02:00 UTC.
- Ne jamais redémarrer le backend pendant une validation (elle est coupée), et un redémarrage arrête le live, qui ne repart pas seul.
- Docker : `docker compose ps`, `docker logs trading-bot-backend --tail 30`, `curl http://localhost:8000/health`.

Les anciennes commandes slash (`/test-all`, `/backtest-all`, etc.) étaient dans `.kilo/`, supprimé le 2026-12-01 : elles n'existent plus.

## Skills actifs (16 total)

### Trading & Risk (5)
- `trading-risk-safety` — OBLIGATOIRE pour tout code financier
- `ftmo-rules` — règles FTMO challenge/verification
- `drawdown-protection` — limites drawdown, trailing DD, recovery
- `position-sizing` — Kelly, fixed fraction, ATR-based sizing
- `correlation-management` — max corrélation 0.7, multi-asset

### Strategies ICT/SMC (3)
- `ict-smc-trading` — Order Blocks, FVG, Displacement, Premium/Discount
- `liquidity-structures` — Sweeps, BOS, clusters, breaker blocks
- `order-flow-delta` — Buy/sell pressure, absorption, imbalance

### Analysis (2)
- `mtf-analysis` — H4→M15→M5 validation hierarchy
- `market-sessions` — London/NY/Asia sessions, overlaps

### Frontend & Visuals
- `replay-tv` — 25 stratégies mappées, 21 indicateurs, TradingChart + NanoGPT

### Operations (5)
- `telegram-alerts` — Signal alerts, risk warnings, drawdown alerts
- `docker-devops` — Docker, gestion services
- `api-design` — FastAPI routes, MongoDB patterns
- `python-engineering` — types, Pydantic, pytest
- `typescript-react` — strict mode React
- `backtest-validation` — walk-forward, out-of-sample validation

### Consolidated
- `all-trading-skills` — tous les skills forex consolidés en un seul fichier

## Langue
L'utilisateur parle français. Répondre en français par défaut. Code/commentaires en anglais si c'est la convention existante.

## Style de réponse
- Direct, technique, concis
- Référencer les fichiers avec `path:line`
- Ne pas flatter, ne pas meubler
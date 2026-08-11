---
name: max-perf
description: Active le mode performance maximale pour Opus 4.7 — tout allowed, qualité max, recherche web complète
---

# Skill: Max Performance — Opus 4.7

## Activation
Ce skill active le mode max performance pour Opus 4.7 sur ce projet bot-emergeant-maine-DEC-rentable.

## Règles
1. **Qualité > Vitesse** — Jamais bâcler, toujours raisonner profondément.
2. **WebSearch / WebFetch** — Si une info est incertaine, chercher immédiatement.
3. **Task agent (explore)** — Pour tout code complexe, explorer avant de répondre.
4. **TodoWrite** — Structurer tout travail ≥ 3 étapes.
5. **Bash/Edit/Read** — Tout allowed, fluide, sans confirmation.
6. **Contexte riche** — Ne pas nettoyer les anciens outputs (prune: false).

## Projet actuel
- Bot de trading MT5 (FastAPI + React + MongoDB + pont MT5)
- Code financier en production potentielle → argent réel en jeu
- Ne JAMAIS modifier les paramètres de risque sans confirmation explicite
- Vérifier `USE_REAL_MT5` avant tout changement de stratégie
- Backtester après tout changement (run_all_strategies_backtest.py)

## Résumé technique
- Model: `ecomagent/claude-opus-4-7`
- Timeout: 600s (10 min par appel)
- Compaction: auto=true, prune=false
- Toutes permissions: allow
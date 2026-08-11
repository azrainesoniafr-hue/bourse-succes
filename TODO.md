# TODO

## Étape 1
- [x] Implémenter une normalisation robuste `strategy_name_norm` dans `backend/api/routes/live_trading_routes.py`.

## Étape 2
- [x] Modifier `GET /live/signal-logs` pour inclure `strategy_name_norm` par log.

## Étape 3
- [x] Modifier `GET /live/signal-logs/stats` pour agréger `by_strategy` sur `strategy_name_norm`.

## Étape 4
- [ ] Vérifier rapidement la conformité (format de réponse) et lancer/tests manuels si possible.



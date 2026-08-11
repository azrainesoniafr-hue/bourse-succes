---
name: api-design
description: FastAPI routes, MongoDB, REST patterns — conception d'API robuste
---

# API Design Skill

## Routes FastAPI du projet

### Structure
```
backend/api/routes/
  mt5_routes.py         — connexion MT5, account info
  live_trading_routes.py — exécution orders live
  paper_trading_routes.py — mode paper trading
  backtest_routes.py    — lancement backtests
  validation_routes.py   — stratégie validation
  optimization_routes.py — optimisation paramètres
  settings_routes.py    — configuration
  user_settings_routes.py — settings utilisateur
  portfolio_routes.py   — portfolio, métriques
  economic_calendar_routes.py — calendrier économique
  strategy_routes.py    — gestion stratégies
```

### Patterns REST
- `GET /api/mt5/status` — santé MT5
- `POST /api/trading/order` — envoyer un ordre
- `GET /api/backtest/{strategy_id}` — résultat backtest
- `POST /api/validation/run` — lancer validation

### MongoDB
- Database : `msi_meta5_db`
- Collections : `positions`, `trades`, `signals`, `settings`, `backtest_results`, `validation_results`
- Connexion : `backend/database/connection.py`
- Repositories : `backend/database/repositories/`

### Validation
- Request bodies avec Pydantic models (`backend/models/api_models.py`)
- Responses cohérentes avec codes HTTP standard
- Error handling avec `TradingError`

### MT5 Bridge
- URL : `http://host.docker.internal:5000` (Docker) ou `http://localhost:5000` (local)
- Timeout : 5s (configurable)
- Endpoints bridge : connexion MT5, account info, exécution orders
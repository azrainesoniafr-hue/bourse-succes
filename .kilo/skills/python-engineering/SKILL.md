---
name: python-engineering
description: Python engineering best practices — FastAPI, Pydantic, pytest, type safety
---

# Python Engineering Skill

## Standards de qualité

### Type Safety (OBLIGATOIRE)
- Utiliser `from __future__ import annotations` ou `TYPE_CHECKING` pour éviter les cycles d'import
- Annotations de type sur **tous** les paramètres, retours, et attributs de classe
- Éviter `Any` — c'est un échec de typage, pas une solution
- Utiliser `pydantic` pour les modèles de données (settings, API models)

### Structure de module
```
backend/
  config/         # settings.py, logging_config.py
  api/
    routes/       # un fichier par route group
    __init__.py
  models/          # pydantic models, dataclasses
  database/
    repositories/ # un fichier par collection
  trading/        # engines, executors, risk managers
  backtesting/    # engines, data providers
  strategy_validation/
  indicators/
  order_flow/
```

### Pydantic models
```python
from pydantic import BaseModel, Field
from typing import Optional

class TradeSignal(BaseModel):
    symbol: str
    direction: Literal["BUY", "SELL"]
    entry_price: float
    stop_loss: float
    take_profit: float
    risk_percent: float = Field(..., ge=0.1, le=5.0)
    confidence: float = Field(..., ge=0.0, le=1.0)
```

### Gestion des exceptions
```python
class TradingError(Exception):
    """Base exception for trading operations."""
    pass

class InsufficientMarginError(TradingError):
    pass

# Dans les routes FastAPI :
try:
    result = execute_trade(signal)
except InsufficientMarginError:
    raise HTTPException(status_code=400, detail="Marge insuffisante")
```

### Logging structuré
```python
import logging
logger = logging.getLogger(__name__)

# Format : timestamp, level, module, message, context
logger.info("Trade executed", extra={
    "symbol": symbol,
    "direction": direction,
    "volume": volume,
    "ticket": ticket
})
```

### Tests
- Un fichier `test_*.py` par module principal
- `pytest.ini` à la racine — configurer `testpaths = backend`
- Mock MT5 avec `mt5_mock.py` — ne jamais mocker ce qu'on teste
- Fixtures pour les scénarios de risque (margin call, correlation breach)

### FastAPI routes
- Préfixe `/api` via `settings.api_prefix`
- Validation avec Pydantic models
- Error handling cohérent avec `TradingError`
- CORS configuré via `settings.cors_origins`
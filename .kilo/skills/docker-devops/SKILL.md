---
name: docker-devops
description: Docker, Docker Compose, CI/CD — gestion des services trading
---

# Docker & DevOps Skill

## Services Docker

### Architecture actuelle (docker-compose.yml)
```
mongodb (port 27017)
  → backend (port 8000) — FastAPI
  → frontend (port 3000) — React
```

### Commandes de gestion
```bash
STANDARD-LAUNCH.bat    # docker-compose up -d
STANDARD-STOP.bat      # docker-compose down
rebuild-backend.bat    # rebuild + restart backend
```

### Variables d'environnement critiques
- `USE_REAL_MT5=true` → trading réel via pont MT5
- `USE_REAL_MT5=false` → mock MT5 (développement)
- `DEFAULT_RISK_PER_TRADE=0.5`
- `MAX_POSITIONS=5`
- `BRIDGE_URL=http://host.docker.internal:5000`

### Volumes persistés
- `mongodb_data:/data/db` — données MongoDB
- `./backend:/app` — code backend (hot-reload via uvicorn)
- `./backend/logs:/app/logs` — logs
- `./backtest-data:/backtest-data:ro` — données backtest
- `./FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro` — stratégie

### Secrets
- **NE JAMAIS** mettre de secrets dans `docker-compose.yml`
- Tous les credentials → `secrets.env`
- `backend/.env` → overrides locaux optionnels

### Rebuild backend (pas de cache)
```bash
docker-compose build --no-cache backend
docker-compose up -d backend
```

### Logs
```bash
docker logs trading-bot-backend --tail 100 -f
docker logs trading-bot-mongodb --tail 50 -f
```
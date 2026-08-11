---
description: Check Docker services health status
agent: code
model: ecomagent/claude-opus-4.6
---
Check health of all Docker services.

Run: `docker-compose ps` to list all containers with their status.
Then run: `docker logs trading-bot-backend --tail 30` and `docker logs trading-bot-mongodb --tail 20` to check recent logs.

Report:
- Container names and status (running/exited)
- Any errors in recent logs
- Whether the backend API is responding at localhost:8000
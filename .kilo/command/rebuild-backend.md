---
description: Build image Docker backend (no cache, clean rebuild)
agent: code
model: ecomagent/claude-opus-4.6
---
Rebuild the backend Docker image without using cache.
This is the correct way to force a complete rebuild when dependencies or Dockerfile change.

Run: `docker-compose build --no-cache backend && docker-compose up -d backend`

Report success/failure with final container status.
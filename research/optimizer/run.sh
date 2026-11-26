#!/bin/bash
# usage: run.sh NAME|NAME@SYMBOL ... — the bot image, code and data read-only, no network, no DB, no broker, 1.5 GB,
# low CPU priority (the nightly validation may be running). Mounts as docker-compose.yml does: backend/FTMO_SMC_ICT_BEST.py
# is an empty file, compose mounts the root copy over it.
R="C:/Users/sasha/Desktop/urus-perf/mikado_kelocks_caramel_cecemel_bot_emergeant_maine_DEC_rentable/bot-emergeant-maine-DEC-rentable"
MSYS_NO_PATHCONV=1 docker run --rm --memory 1500m --memory-swap 1500m --cpus 1 --cpu-shares 128 --network none \
  -v "$R/backend:/app:ro" -v "$R/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro" -v "$R/backtest-data:/backtest-data:ro" \
  -v "$R/research/optimizer:/work" --tmpfs /app/logs -e PYTHONDONTWRITEBYTECODE=1 -e USE_REAL_MT5=false \
  -e LIVE_TRADING_ENABLED=false -e DRY_RUN=true -e BRIDGE_URL=http://127.0.0.1:9 -e MONGODB_URL=mongodb://127.0.0.1:9 \
  -e TELEGRAM_BOT_TOKEN= -e HF_HUB_OFFLINE=1 -w /work bot-emergeant-maine-dec-rentable-backend python -I /work/run.py "$@"

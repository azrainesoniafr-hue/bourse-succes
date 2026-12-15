"""Phase 1 of the Rust wiring end to end, isolated: the real ValidationEngine.run_all (its Python lanes) on a few
pairs against a throwaway MongoDB, then its Rust shadow pass with the real backend/bin/botcore. Exit 0 when every
pair is identical. Nothing of the bot's database is read or written.

    docker network create --internal shadow_e2e
    docker run -d --rm --name shadow_mongo --network shadow_e2e --memory 600m mongo:7 --wiredTigerCacheSizeGB 0.25
    docker run --rm --network shadow_e2e --memory 2500m --tmpfs /app/logs -e USE_REAL_MT5=false \
        -e BACKTEST_DATA_PATH=/backtest-data -e MONGO_E2E=mongodb://shadow_mongo:27017 \
        -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro \
        -v <repo>/FTMO_SMC_ICT_BEST.py:/app/FTMO_SMC_ICT_BEST.py:ro -v <repo>/research/rust_port:/rp:ro -w /app \
        bot-emergeant-maine-dec-rentable-backend python /rp/phase1_e2e.py RSI_STRATEGY,TJR_STRATEGY EURUSD,XAUUSD
    docker stop shadow_mongo; docker network rm shadow_e2e
"""
import asyncio
import os
import sys

sys.path.insert(0, "/app")

from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

from database import run_state  # noqa: E402
from strategy_validation import rust_shadow  # noqa: E402
from strategy_validation.validation_engine import ValidationEngine  # noqa: E402


async def main() -> int:
    strategies, symbols = sys.argv[1].split(","), sys.argv[2].split(",")
    client = AsyncIOMotorClient(os.environ["MONGO_E2E"])
    await client.drop_database("shadow_e2e")
    db = client["shadow_e2e"]
    print("mode:", await rust_shadow.engine_mode(db))
    await ValidationEngine().run_all(db, strategies, symbols)
    summary = await run_state.load(db, rust_shadow.SHADOW_KEY)
    print("summary:", summary)
    async for d in db[rust_shadow.COLLECTION].find({}, {"strategy_name": 1, "symbol": 1, "shadow": 1, "_id": 0}):
        print(d["strategy_name"], d["symbol"], d["shadow"])
    async for d in db["strategy_validations"].find({}, {"strategy_name": 1, "symbol": 1, "tests": 1, "_id": 0}):
        t = d["tests"]
        print("python", d["strategy_name"], d["symbol"], t.get("in_sample_trades"), t.get("in_sample_sharpe"),
              t.get("approved"))
    return 0 if summary and summary["identical"] == len(strategies) * len(symbols) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

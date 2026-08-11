"""
Test the actual get_paper_signals function from the running backend.
This simulates the exact same call that the API router makes.
"""
import asyncio
import sys
sys.path.insert(0, '/app')

from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorClient
from config.settings import get_settings

async def test():
    settings = get_settings()
    print(f"MongoDB URL: {settings.mongodb_url}")
    print(f"DB name: {settings.mongodb_database}")

    client = AsyncIOMotorClient(settings.mongodb_url)
    db = client[settings.mongodb_database]

    # Test 1: Direct DB query (like the route does internally)
    account_id = "PAPER_MovingAverage_20260505195150"
    hours = 0
    limit = 10

    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    query = {
        "account_id": account_id,
        "is_paper": True,
    }
    if hours > 0:
        query["timestamp"] = {"$gte": cutoff.isoformat()}

    print(f"\nDirect DB query: {query}")
    cursor = db["paper_signal_logs"].find(query, {"_id": 0}).sort("timestamp", -1).limit(limit)
    logs = await cursor.to_list(length=limit)
    print(f"Direct DB result: {len(logs)} logs")
    for l in logs[:5]:
        print(f"  signal={l.get('signal')} executed={l.get('executed')} is_paper={l.get('is_paper')}")

    # Test 2: Check engine.get_account
    from paper_trading.paper_engine import paper_engine
    account = await paper_engine.get_account(db, account_id)
    print(f"\nengine.get_account({account_id}): {account is not None} - {account}")

    # Test 3: Check paper_monitor
    from paper_trading.paper_monitor import paper_monitor
    print(f"\npaper_monitor type: {type(paper_monitor)}")
    print(f"paper_monitor has _log_paper_signal: {hasattr(paper_monitor, '_log_paper_signal')}")

    # Test 4: Call the route handler function directly
    from api.routes.paper_trading_routes import get_paper_signals
    from unittest.mock import MagicMock

    # Mock Depends(get_database) — just pass db directly
    class FakeDepends:
        def __init__(self, db):
            self.db = db
        def __call__(self):
            return self.db

    # Override db parameter
    result = await get_paper_signals(
        account_id=account_id,
        hours=hours,
        limit=limit,
        symbol_filter="",
        signal_filter="",
        db=db
    )
    print(f"\nget_paper_signals result: {result}")

asyncio.run(test())
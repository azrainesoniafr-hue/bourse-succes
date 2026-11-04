#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
MongoDB Migration: Rename GAMMA_SCALPING → BB_SQUEEZE_SCALPING

This migration updates all references to the old strategy name in:
  - paper_positions.strategy
  - paper_trades.strategy  
  - paper_accounts.strategy
  - paper_signal_logs.strategy_name

Run this ONCE after deploying the code changes.

Usage:
  python -m migrations.rename_gamma_to_bb_squeeze
  
Or from Docker:
  docker exec -it bot-emergeant-backend python -m migrations.rename_gamma_to_bb_squeeze
"""

import asyncio
import os
from motor.motor_asyncio import AsyncIOMotorClient

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://mongodb:27017")
DB_NAME = os.environ.get("MONGO_DB", "msi_meta5_db")

OLD_NAME = "GAMMA_SCALPING"
NEW_NAME = "BB_SQUEEZE_SCALPING"


async def run_migration():
    print(f"Connecting to MongoDB: {MONGO_URI}")
    client = AsyncIOMotorClient(MONGO_URI)
    db = client[DB_NAME]

    # Collections to update
    updates = [
        ("paper_positions", "strategy"),
        ("paper_trades", "strategy"),
        ("paper_accounts", "strategy"),
        ("paper_signal_logs", "strategy_name"),
    ]

    total_updated = 0

    for collection_name, field_name in updates:
        print(f"\n[{collection_name}] Updating field '{field_name}'...")

        result = await db[collection_name].update_many(
            {field_name: OLD_NAME},
            {"$set": {field_name: NEW_NAME}}
        )

        count = result.modified_count
        total_updated += count
        print(f"  → Updated {count} document(s)")

    print(f"\n✅ Migration complete. Total documents updated: {total_updated}")
    print(f"  Old name: {OLD_NAME}")
    print(f"  New name: {NEW_NAME}")

    client.close()


if __name__ == "__main__":
    asyncio.run(run_migration())

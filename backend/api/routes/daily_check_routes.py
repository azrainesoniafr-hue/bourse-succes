"""The daily consistency check (trading/daily_check.py): its latest result, and a run on demand (no Telegram)."""
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from database.connection import get_database
from trading import daily_check

router = APIRouter(prefix="/checks", tags=["checks"])


@router.get("/latest")
async def latest_check(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    doc = None if db is None else await db[daily_check.COLLECTION].find_one({}, {"_id": 0}, sort=[("at", -1)])
    return {"check": doc, "running": daily_check.is_running()}


@router.post("/run")
async def run_check(background_tasks: BackgroundTasks, db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    if db is None:
        return {"status": "no_database"}
    if daily_check.is_running():
        return {"status": "running"}
    background_tasks.add_task(daily_check.run, db, False)
    return {"status": "started"}

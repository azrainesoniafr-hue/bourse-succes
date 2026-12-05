"""What a long run (validation, strategy lab) was asked, kept in user_settings so the next startup can resume it from
what it saved. Cleared when the run ends by itself or the owner stops it, never by a shutdown (Docker stopped, PC off,
backend restarted): that is how the startup knows a run was cut."""
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


async def save(db, key: str, value: Dict[str, Any]) -> None:
    if db is None:
        return
    try:
        await db.user_settings.update_one({"key": key}, {"$set": {"key": key, "value": value}}, upsert=True)
    except Exception as e:   # the run goes on; only its resume after a restart is lost
        logger.warning(f"[run_state] {key} not saved: {e}")


async def load(db, key: str) -> Optional[Dict[str, Any]]:
    if db is None:
        return None
    doc = await db.user_settings.find_one({"key": key})
    return (doc or {}).get("value")


async def clear(db, key: str) -> None:
    if db is None:
        return
    try:
        await db.user_settings.delete_one({"key": key})
    except Exception as e:
        logger.warning(f"[run_state] {key} not cleared: {e}")

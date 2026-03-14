"""
User-specific settings routes (indicator toggles, etc.).
"""
from fastapi import APIRouter, Depends
from typing import Optional, Dict, Any

from config.logging_config import get_logger
from database.connection import get_database
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = get_logger("user_settings")
router = APIRouter(prefix="/user", tags=["User Settings"])

# Default indicator settings
_DEFAULT_INDICATOR_SETTINGS = {
    "showMAFast": True,
    "showMASlow": True,
    "showBOS": True,
    "showCHoCH": True,
    "showFVG": True,
    "showOB": True,
    "showEQH": True,
    "showEQL": True,
    "showSessions": False,
}

# In-memory fallback
_indicator_settings: Dict[str, Any] = dict(_DEFAULT_INDICATOR_SETTINGS)


@router.get("/indicator-settings")
async def get_indicator_settings(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Return the user's chart indicator visibility settings."""
    global _indicator_settings

    if db is not None:
        try:
            doc = await db.user_settings.find_one({"key": "indicator_settings"})
            if doc and "value" in doc:
                _indicator_settings = {**_DEFAULT_INDICATOR_SETTINGS, **doc["value"]}
        except Exception:
            pass

    return {"success": True, "settings": _indicator_settings}


@router.post("/indicator-settings")
async def save_indicator_settings(
    body: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Persist the user's chart indicator visibility settings."""
    global _indicator_settings
    _indicator_settings = {**_DEFAULT_INDICATOR_SETTINGS, **body}

    if db is not None:
        try:
            await db.user_settings.update_one(
                {"key": "indicator_settings"},
                {"$set": {"key": "indicator_settings", "value": _indicator_settings}},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"Error saving indicator settings: {e}")

    return {"success": True}

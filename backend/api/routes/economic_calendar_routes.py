"""
Economic calendar routes — proxies ForexFactory calendar data.
"""
from fastapi import APIRouter
from typing import List, Dict, Any
import aiohttp
from datetime import datetime

from config.logging_config import get_logger

logger = get_logger("economic_calendar")
router = APIRouter(prefix="/economic-calendar", tags=["Economic Calendar"])

CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


@router.get("/events")
async def get_calendar_events():
    """
    Fetch this week's economic calendar events from ForexFactory.
    Returns events with currency, date, impact, title, previous, forecast, actual.
    """
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(CALENDAR_URL, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    logger.warning(f"Calendar API returned {resp.status}")
                    return {"success": False, "events": [], "error": f"API returned {resp.status}"}

                raw_events: List[Dict[str, Any]] = await resp.json()

        # Normalize field names to what the frontend expects
        events = []
        for ev in raw_events:
            events.append({
                "title": ev.get("title", ""),
                "currency": ev.get("country", ""),
                "date": ev.get("date", ""),
                "impact": ev.get("impact", "Low"),
                "previous": ev.get("previous", ""),
                "forecast": ev.get("forecast", ""),
                "actual": ev.get("actual", ""),
            })

        return {"success": True, "events": events}

    except aiohttp.ClientError as e:
        logger.error(f"Network error fetching calendar: {e}")
        return {"success": False, "events": [], "error": str(e)}
    except Exception as e:
        logger.error(f"Error fetching economic calendar: {e}")
        return {"success": False, "events": [], "error": str(e)}
